import os
import traceback

import bpy
import numpy as np

from .preview import _make_bayer_matrix


_MAP_TYPES = (
    ("_base_color", "color", "sRGB"),
    ("_baked_lighting", "color", "sRGB"),
    ("_emission", "color", "sRGB"),
    ("_ambient_occlusion", "data", "Non-Color"),
    ("_pointiness", "data", "Non-Color"),
    ("_roughness", "data", "Non-Color"),
    ("_metallic", "data", "Non-Color"),
    ("_alpha", "data", "Non-Color"),
    ("_normal", "normal", "Non-Color"),
)


def _log(message):
    print(f"[RetroBake] {message}")


def _absolute_folder(path, label):
    if not path.strip():
        raise RuntimeError(f"Set a {label} folder before post-processing.")
    if path.startswith("//") and not bpy.data.filepath:
        raise RuntimeError(
            f"Save the .blend file before using the //-relative {label} folder."
        )
    folder = bpy.path.abspath(path)
    if not os.path.isabs(folder):
        raise RuntimeError(f"{label} folder is not an absolute path: {folder!r}")
    return os.path.normpath(folder)


def _resolve_folders(settings):
    input_path = settings.postprocess_input_path.strip()
    if not input_path:
        input_path = settings.bake_output_path
    input_folder = _absolute_folder(input_path, "input")
    if not os.path.isdir(input_folder):
        raise RuntimeError(f"Bake input folder does not exist: {input_folder!r}")

    output_path = settings.postprocess_output_path.strip()
    output_folder = (
        _absolute_folder(output_path, "output")
        if output_path
        else os.path.join(input_folder, "processed")
    )
    if os.path.normcase(os.path.realpath(input_folder)) == os.path.normcase(
        os.path.realpath(output_folder)
    ):
        raise RuntimeError(
            "Processed outputs must use a separate folder so raw bake PNGs "
            "are never overwritten."
        )
    try:
        os.makedirs(output_folder, exist_ok=True)
    except OSError as exc:
        raise RuntimeError(
            f"Could not create processed output folder {output_folder!r}: {exc}"
        ) from exc
    return input_folder, output_folder


def _map_type(filepath):
    name = os.path.basename(filepath).lower()
    if not name.endswith(".png"):
        return None
    for suffix, map_type, colorspace in _MAP_TYPES:
        if name.endswith(suffix + ".png"):
            return map_type, colorspace
    return None


def _find_baked_pngs(input_folder):
    try:
        files = sorted(
            os.path.join(input_folder, filename)
            for filename in os.listdir(input_folder)
            if _map_type(filename) is not None
            and os.path.isfile(os.path.join(input_folder, filename))
        )
    except OSError as exc:
        raise RuntimeError(
            f"Could not list bake input folder {input_folder!r}: {exc}"
        ) from exc
    if not files:
        raise RuntimeError(
            f"No recognized Stage 2 baked PNGs found in {input_folder!r}."
        )
    return files


def _read_pixel_values(image):
    width, height = image.size
    channels = image.channels
    if width < 1 or height < 1 or channels < 1 or channels > 4:
        raise RuntimeError(
            f"Unsupported image buffer for {image.name!r}: "
            f"{width}x{height}, {channels} channel(s)."
        )
    pixels = np.empty(width * height * channels, dtype=np.float32)
    image.pixels.foreach_get(pixels)
    return pixels.reshape((height, width, channels))


def _rgba_pixels(
    image,
    expected_colorspace,
    initial_colorspace,
    unpremultiply=True,
):
    # Assign once before acquiring the buffer; changing it afterward can reload
    # float-backed images with different pixel values.
    try:
        image.colorspace_settings.name = expected_colorspace
    except (TypeError, ValueError, RuntimeError) as exc:
        raise RuntimeError(
            f"Could not set {image.name!r} to {expected_colorspace}: {exc}"
        ) from exc
    if image.colorspace_settings.name != expected_colorspace:
        raise RuntimeError(
            f"{image.name!r} uses {image.colorspace_settings.name!r}, "
            f"not {expected_colorspace!r}."
        )

    pixels = _read_pixel_values(image)

    channels = pixels.shape[2]
    rgba = np.ones((*pixels.shape[:2], 4), dtype=np.float64)
    if channels == 1:
        rgba[..., :3] = pixels[..., :1]
    elif channels == 2:
        rgba[..., :3] = pixels[..., :1]
        rgba[..., 3] = pixels[..., 1]
    elif channels == 3:
        rgba[..., :3] = pixels
    else:
        rgba[:] = pixels

    metadata = {
        "depth": image.depth,
        "channels": image.channels,
        "is_float": image.is_float,
        "initial_colorspace": initial_colorspace,
    }
    if unpremultiply and image.alpha_mode == "PREMUL":
        np.divide(
            rgba[..., :3],
            rgba[..., 3, None],
            out=rgba[..., :3],
            where=rgba[..., 3, None] > 1e-8,
        )
        rgba[..., :3][rgba[..., 3] <= 1e-8] = 0.0
    return rgba, metadata


def _linear_to_srgb_pixels(linear):
    linear = np.clip(linear, 0.0, 1.0)
    low = linear * 12.92
    high = 1.055 * np.power(np.maximum(linear, 0.0), 1.0 / 2.4) - 0.055
    return np.where(linear <= 0.0031308, low, high)


def _resample_nearest(pixels, target_width, target_height):
    source_height, source_width = pixels.shape[:2]
    source_x = np.minimum(
        ((np.arange(target_width) + 0.5) * source_width / target_width).astype(
            np.intp
        ),
        source_width - 1,
    )
    source_y = np.minimum(
        ((np.arange(target_height) + 0.5) * source_height / target_height).astype(
            np.intp
        ),
        source_height - 1,
    )
    return pixels[source_y[:, None], source_x[None, :], :]


def _resample_area_axis(pixels, target_size, axis):
    source_size = pixels.shape[axis]
    if source_size == target_size:
        return pixels

    moved = np.moveaxis(pixels, axis, 0)
    output = np.empty((target_size, *moved.shape[1:]), dtype=np.float64)
    scale = source_size / target_size
    weight_shape = (-1,) + (1,) * (moved.ndim - 1)
    for target_index in range(target_size):
        start = target_index * scale
        end = (target_index + 1) * scale
        first_source = int(np.floor(start))
        last_source = min(int(np.ceil(end)), source_size)
        source_indices = np.arange(first_source, last_source)
        overlaps = np.minimum(end, source_indices + 1) - np.maximum(
            start, source_indices
        )
        output[target_index] = np.sum(
            moved[source_indices] * overlaps.reshape(weight_shape), axis=0
        ) / (end - start)
    return np.moveaxis(output, 0, axis)


def _resample_area(pixels, target_width, target_height):
    resized = _resample_area_axis(pixels, target_width, axis=1)
    return _resample_area_axis(resized, target_height, axis=0)


def _downsample_rgba(pixels, target_width, target_height, filter_mode):
    premultiplied = pixels.copy()
    premultiplied[..., :3] *= premultiplied[..., 3, None]
    if filter_mode == "NEAREST":
        resized = _resample_nearest(
            premultiplied, target_width, target_height
        )
    elif filter_mode == "AREA":
        resized = _resample_area(premultiplied, target_width, target_height)
    else:
        raise ValueError(f"Unsupported downsample filter: {filter_mode!r}")

    alpha = np.clip(resized[..., 3], 0.0, 1.0)
    rgb = np.zeros_like(resized[..., :3])
    np.divide(
        resized[..., :3],
        alpha[..., None],
        out=rgb,
        where=alpha[..., None] > 1e-8,
    )
    return np.concatenate((rgb, alpha[..., None]), axis=2)


def _posterize_color(pixels, settings):
    size = int(settings.preview_bayer_size)
    matrix = np.asarray(_make_bayer_matrix(size), dtype=np.float64)
    thresholds = (matrix + 0.5) / (size * size)
    height, width = pixels.shape[:2]
    y = np.arange(height) % size
    x = np.arange(width) % size
    centered_threshold = thresholds[y[:, None], x[None, :]] - 0.5

    levels = int(settings.preview_posterize_levels)
    intervals = max(levels - 1, 1)
    dither_offset = (
        centered_threshold
        * float(settings.preview_dither_strength)
        / intervals
    )
    # These are encoded sRGB PNG values from Image.pixels, so quantize them
    # directly in sRGB; Stage 1's conversions are for shader-linear samples.
    dithered = np.clip(
        pixels[..., :3] + dither_offset[..., None], 0.0, 1.0
    )
    pixels[..., :3] = (
        np.floor(dithered * intervals + 0.5) / intervals
    )
    return pixels


def _mean_opaque_rgb(pixels):
    opaque = pixels[..., 3] >= 0.99
    if not np.any(opaque):
        return "n/a"
    mean = np.mean(pixels[..., :3][opaque], axis=0)
    return ",".join(f"{component:.4f}" for component in mean)


def _dilate_alpha_gutters(pixels, radius):
    if radius <= 0:
        return pixels
    rgb = pixels[..., :3].copy()
    valid = pixels[..., 3] >= (1.0 / 255.0)
    height, width = valid.shape

    for _step in range(radius):
        padded_rgb = np.pad(rgb, ((1, 1), (1, 1), (0, 0)), mode="constant")
        padded_valid = np.pad(valid, ((1, 1), (1, 1)), mode="constant")
        next_rgb = rgb.copy()
        next_valid = valid.copy()
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                if dx == 0 and dy == 0:
                    continue
                neighbor = padded_rgb[
                    1 + dy : 1 + dy + height,
                    1 + dx : 1 + dx + width,
                ]
                neighbor_valid = padded_valid[
                    1 + dy : 1 + dy + height,
                    1 + dx : 1 + dx + width,
                ]
                fill = (~next_valid) & neighbor_valid
                next_rgb[fill] = neighbor[fill]
                next_valid[fill] = True

        if np.array_equal(next_valid, valid):
            break
        rgb = next_rgb
        valid = next_valid

    result = pixels.copy()
    result[..., :3] = rgb
    return result


def _normalize_normals(pixels):
    vectors = pixels[..., :3] * 2.0 - 1.0
    lengths = np.linalg.norm(vectors, axis=2)
    valid = (lengths > 1e-8) & (pixels[..., 3] > 1e-8)
    normalized = np.zeros_like(vectors)
    np.divide(
        vectors,
        lengths[..., None],
        out=normalized,
        where=valid[..., None],
    )
    encoded = normalized * 0.5 + 0.5
    encoded[~valid] = (0.5, 0.5, 1.0)
    pixels[..., :3] = encoded
    return pixels


def _save_processed_png(filepath, pixels, colorspace):
    height, width = pixels.shape[:2]
    image = bpy.data.images.new(
        f"RetroBake Processed {os.path.basename(filepath)}",
        width=width,
        height=height,
        alpha=True,
        # Keep encoded sRGB samples in a byte buffer so saving in that same
        # colorspace does not treat them as linear float values.
        float_buffer=False,
        is_data=colorspace == "Non-Color",
    )
    saved_image = None
    try:
        image.colorspace_settings.name = colorspace
        if image.colorspace_settings.name != colorspace:
            raise RuntimeError(
                f"Output image resolved to {image.colorspace_settings.name!r}, "
                f"not {colorspace!r}."
            )
        image.alpha_mode = "STRAIGHT"
        image.pixels.foreach_set(
            np.asarray(np.clip(pixels, 0.0, 1.0), dtype=np.float32).ravel()
        )
        image.filepath_raw = filepath
        image.file_format = "PNG"
        try:
            image.save()
        except (RuntimeError, OSError, TypeError, ValueError) as exc:
            raise RuntimeError(
                f"Could not save processed PNG {filepath!r}: {exc}"
            ) from exc
        if not os.path.isfile(filepath):
            raise RuntimeError(
                f"Blender reported a save but no PNG exists at {filepath!r}."
            )
        saved_image = bpy.data.images.load(filepath, check_existing=False)
        saved_rgba, saved_metadata = _rgba_pixels(
            saved_image,
            "Non-Color",
            saved_image.colorspace_settings.name,
            unpremultiply=False,
        )
        return _mean_opaque_rgb(saved_rgba), saved_metadata
    finally:
        if saved_image is not None:
            bpy.data.images.remove(saved_image)
        bpy.data.images.remove(image)


def _process_one(filepath, output_folder, settings):
    map_type, colorspace = _map_type(filepath)
    image = None
    try:
        image = bpy.data.images.load(filepath, check_existing=False)
        initial_colorspace = image.colorspace_settings.name
        pixels, metadata = _rgba_pixels(
            image,
            colorspace,
            initial_colorspace,
        )
        loaded_mean = _mean_opaque_rgb(pixels)
        if map_type == "color" and metadata["is_float"]:
            # Blender 5.3 decodes 16-bit sRGB PNGs into linear float buffers.
            pixels[..., :3] = _linear_to_srgb_pixels(pixels[..., :3])
        encoded_mean = _mean_opaque_rgb(pixels)
        processed = _downsample_rgba(
            pixels,
            int(settings.preview_resolution_x),
            int(settings.preview_resolution_y),
            settings.postprocess_filter,
        )
        if map_type == "color":
            processed = _posterize_color(processed, settings)

        processed = _dilate_alpha_gutters(
            processed, int(settings.postprocess_dilation_pixels)
        )
        if map_type == "normal":
            processed = _normalize_normals(processed)
        processed_mean = _mean_opaque_rgb(processed)

        output_path = os.path.join(output_folder, os.path.basename(filepath))
        if os.path.exists(output_path) and os.path.samefile(filepath, output_path):
            raise RuntimeError(
                f"Processed output {output_path!r} resolves to its raw input; "
                "refusing to overwrite the Stage 2 PNG."
            )
        saved_mean, saved_metadata = _save_processed_png(
            output_path, processed, colorspace
        )
        mean_diagnostic = (
            f"mean RGB opaque loaded_raw={loaded_mean} "
            f"loaded_sRGB={encoded_mean}"
            if map_type == "color"
            else f"mean RGB opaque loaded={loaded_mean}"
        )
        _log(
            f"{os.path.basename(filepath)} ({map_type}): "
            f"input depth={metadata['depth']} channels={metadata['channels']} "
            f"is_float={metadata['is_float']} "
            f"colorspace initial={metadata['initial_colorspace']!r} "
            f"used={colorspace!r}; "
            f"{mean_diagnostic} processed={processed_mean} "
            f"saved={saved_mean} (depth={saved_metadata['depth']} "
            f"is_float={saved_metadata['is_float']} "
            "read as Non-Color); "
            f"output={output_path}"
        )
        return output_path
    except Exception:
        _log(f"ERROR: Post-processing {filepath!r} failed.")
        traceback.print_exc()
        raise
    finally:
        if image is not None:
            bpy.data.images.remove(image)


def postprocess_baked_maps(settings):
    input_folder, output_folder = _resolve_folders(settings)
    files = _find_baked_pngs(input_folder)
    _log(
        f"Starting post-processing of {len(files)} baked PNG(s) "
        f"at {settings.preview_resolution_x}x{settings.preview_resolution_y}; "
        f"output={output_folder}"
    )
    outputs = [
        _process_one(filepath, output_folder, settings) for filepath in files
    ]
    _log(f"Post-processing complete: {len(outputs)} PNG(s) written.")
    return outputs
