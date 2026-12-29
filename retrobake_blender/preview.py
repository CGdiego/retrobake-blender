import bpy


_PREVIEW_MATERIAL_TAG = "retrobake_preview_material"
_PREVIEW_GROUP_TAG = "retrobake_preview_group"
_PREVIEW_IMAGE_TAG = "retrobake_bayer_size"
_OBJECT_SLOT_TAG = "retrobake_preview_slot"
_OBJECT_SOURCE_TAG = "retrobake_preview_source"
_OBJECT_LINK_TAG = "retrobake_preview_original_link"


def _require_socket(node, name, output=False):
    sockets = node.outputs if output else node.inputs
    matches = [socket for socket in sockets if socket.name == name and socket.enabled]
    if len(matches) != 1:
        direction = "output" if output else "input"
        detail = [
            (socket.name, socket.bl_idname, socket.enabled) for socket in sockets
        ]
        message = (
            f"RetroBake expected one enabled {direction} socket named {name!r} "
            f"on {node.bl_idname}; found {len(matches)}. Sockets: {detail}"
        )
        print(f"[RetroBake] ERROR: {message}")
        raise RuntimeError(message)
    return matches[0]


def _socket_matches_mix_type(socket, data_type):
    if data_type == "RGBA":
        return (
            socket.type == "RGBA"
            and socket.bl_idname == "NodeSocketColor"
        )
    if data_type == "FLOAT":
        return (
            socket.type in {"VALUE", "FLOAT"}
            and socket.bl_idname in {"NodeSocketFloat", "NodeSocketFloatFactor"}
        )
    return False


def _require_mix_socket(node, name, data_type, output=False):
    identifiers = {
        ("Factor", "FLOAT", False): "Factor_Float",
        ("A", "RGBA", False): "A_Color",
        ("B", "RGBA", False): "B_Color",
        ("Result", "RGBA", True): "Result_Color",
    }
    expected_identifier = identifiers.get((name, data_type, output))
    if expected_identifier is None:
        raise ValueError(
            f"Unsupported ShaderNodeMix socket request: "
            f"{name!r}, {data_type}, output={output}"
        )

    sockets = node.outputs if output else node.inputs
    matches = [
        socket
        for socket in sockets
        if socket.identifier == expected_identifier
        and socket.name == name
        and socket.enabled
        and _socket_matches_mix_type(socket, data_type)
    ]
    if len(matches) != 1:
        direction = "output" if output else "input"
        detail = [
            (
                socket.name,
                socket.identifier,
                socket.type,
                socket.bl_idname,
                socket.enabled,
            )
            for socket in sockets
        ]
        message = (
            f"RetroBake could not uniquely resolve the enabled {data_type} "
            f"{direction} socket {name!r} ({expected_identifier}) "
            f"on ShaderNodeMix. "
            f"Sockets: {detail}"
        )
        print(f"[RetroBake] ERROR: {message}")
        raise RuntimeError(message)
    return matches[0]


def _new_math(tree, operation, label):
    node = tree.nodes.new("ShaderNodeMath")
    node.operation = operation
    node.label = label
    return node


def _make_bayer_matrix(size):
    if size not in {2, 4, 8}:
        raise ValueError(f"Unsupported Bayer matrix size: {size}")

    matrix = [[0]]
    while len(matrix) < size:
        current_size = len(matrix)
        expanded = [[0] * (current_size * 2) for _ in range(current_size * 2)]
        for y in range(current_size):
            for x in range(current_size):
                value = matrix[y][x] * 4
                expanded[y][x] = value
                expanded[y][x + current_size] = value + 2
                expanded[y + current_size][x] = value + 3
                expanded[y + current_size][x + current_size] = value + 1
        matrix = expanded
    return matrix


def _verify_bayer_buffer(image, size, expected_values, phase, report=True):
    expected_float_count = size * size * 4
    if len(image.pixels) != expected_float_count:
        message = (
            f"Bayer image {image.name!r} has {len(image.pixels)} pixel floats "
            f"after {phase}; expected {expected_float_count}."
        )
        if report:
            print(f"[RetroBake] ERROR: {message}")
        raise RuntimeError(message)

    actual_values = [0.0] * expected_float_count
    image.pixels.foreach_get(actual_values)
    rgb_values = (
        actual_values[0::4]
        + actual_values[1::4]
        + actual_values[2::4]
    )
    minimum = min(rgb_values)
    maximum = max(rgb_values)
    expected_minimum = 0.5 / (size * size)
    expected_maximum = 1.0 - expected_minimum
    tolerance = 1e-6

    if maximum - minimum <= tolerance:
        message = (
            f"Bayer image {image.name!r} has no threshold variation after "
            f"{phase}: min={minimum:.8f}, max={maximum:.8f}."
        )
        if report:
            print(f"[RetroBake] ERROR: {message}")
        raise RuntimeError(message)

    if (
        abs(minimum - expected_minimum) > tolerance
        or abs(maximum - expected_maximum) > tolerance
        or any(
            abs(actual - expected) > tolerance
            for actual, expected in zip(actual_values, expected_values)
        )
    ):
        message = (
            f"Bayer image {image.name!r} buffer mismatch after {phase}: "
            f"min={minimum:.8f}, max={maximum:.8f}."
        )
        if report:
            print(f"[RetroBake] ERROR: {message}")
        raise RuntimeError(message)

    return minimum, maximum


def _get_bayer_image(size):
    if size not in {2, 4, 8}:
        raise ValueError(f"Unsupported Bayer matrix size: {size}")

    matrix = _make_bayer_matrix(size)
    values = []
    denominator = size * size
    for row in matrix:
        for rank in row:
            threshold = (rank + 0.5) / denominator
            values.extend((threshold, threshold, threshold, 1.0))

    expected_float_count = size * size * 4
    if len(values) != expected_float_count or any(
        value < 0.0 or value > 1.0 for value in values
    ):
        raise RuntimeError(
            f"Invalid Bayer buffer for {size}x{size}: expected "
            f"{expected_float_count} floats in [0, 1], got {len(values)}."
        )

    image = next(
        (
            candidate
            for candidate in bpy.data.images
            if candidate.get(_PREVIEW_IMAGE_TAG) == size
        ),
        None,
    )
    if image is not None and image.source not in {"GENERATED", "FILE"}:
        message = (
            f"Tagged Bayer image {image.name!r} has unsupported source "
            f"{image.source!r}; refusing to overwrite it."
        )
        print(f"[RetroBake] ERROR: {message}")
        raise RuntimeError(message)

    if image is not None and image.source == "FILE":
        internal_packed = (
            image.packed_file is not None
            and not image.filepath
            and not image.filepath_raw
        )
        if not internal_packed:
            message = (
                f"Tagged Bayer image {image.name!r} is externally backed; "
                "refusing to overwrite it."
            )
            print(f"[RetroBake] ERROR: {message}")
            raise RuntimeError(message)

    if (
        image is not None
        and tuple(image.size) == (size, size)
        and image.colorspace_settings.name == "Non-Color"
        and image.packed_file is not None
    ):
        try:
            minimum, maximum = _verify_bayer_buffer(
                image, size, values, "packed-image reuse", report=False
            )
        except (RuntimeError, TypeError, ValueError):
            pass
        else:
            packed = image.packed_file is not None
            print(
                f"[RetroBake] Bayer {size}x{size} ready: "
                f"min={minimum:.8f}, max={maximum:.8f}, "
                f"packed={packed}, source={image.source!r}"
            )
            return image

    if image is not None and image.packed_file is not None:
        if image.users == 0:
            bpy.data.images.remove(image)
        image = None

    if image is None:
        image = bpy.data.images.new(
            f"RetroBake Bayer {size}x{size}",
            width=size,
            height=size,
            alpha=True,
            float_buffer=True,
            is_data=True,
        )

    if tuple(image.size) != (size, size):
        image.scale(size, size)

    try:
        image.generated_type = "BLANK"
        image.colorspace_settings.name = "Non-Color"
    except (TypeError, ValueError, RuntimeError) as exc:
        message = (
            f"Could not configure generated Bayer image {image.name!r}: {exc}"
        )
        print(f"[RetroBake] ERROR: {message}")
        raise RuntimeError(message) from exc
    if image.colorspace_settings.name != "Non-Color":
        message = (
            f"Bayer image {image.name!r} resolved to color space "
            f"{image.colorspace_settings.name!r}, not 'Non-Color'."
        )
        print(f"[RetroBake] ERROR: {message}")
        raise RuntimeError(message)

    image.pixels[:] = values
    _verify_bayer_buffer(image, size, values, "pixel write")
    image.update()
    minimum, maximum = _verify_bayer_buffer(
        image, size, values, "image update"
    )

    if not image.is_dirty:
        image.pixels[0] = values[0] * 0.5
        image.pixels[0] = values[0]
        minimum, maximum = _verify_bayer_buffer(
            image, size, values, "dirty-buffer update"
        )
    if not image.is_dirty:
        message = (
            f"Bayer image {image.name!r} did not become dirty after its pixel "
            "buffer was rewritten; refusing to pack stale data."
        )
        print(f"[RetroBake] ERROR: {message}")
        raise RuntimeError(message)

    image[_PREVIEW_IMAGE_TAG] = size
    try:
        if image.is_dirty or image.packed_file is None:
            image.pack()
    except (RuntimeError, TypeError, ValueError) as exc:
        message = f"Could not pack Bayer image {image.name!r}: {exc}"
        print(f"[RetroBake] ERROR: {message}")
        raise RuntimeError(message) from exc

    minimum, maximum = _verify_bayer_buffer(image, size, values, "image pack")
    packed = image.packed_file is not None
    print(
        f"[RetroBake] Bayer {size}x{size} ready: "
        f"min={minimum:.8f}, max={maximum:.8f}, "
        f"packed={packed}, source={image.source!r}"
    )
    if not packed:
        message = (
            f"Bayer image {image.name!r} still has no packed file after "
            "image.pack(); refusing to use an image that may not persist."
        )
        print(f"[RetroBake] ERROR: {message}")
        raise RuntimeError(message)
    return image


def _add_interface_socket(
    tree,
    name,
    in_out,
    socket_type,
    default=None,
    minimum=None,
    maximum=None,
):
    socket = tree.interface.new_socket(
        name=name,
        in_out=in_out,
        socket_type=socket_type,
    )
    if default is not None:
        socket.default_value = default
    if minimum is not None:
        socket.min_value = minimum
    if maximum is not None:
        socket.max_value = maximum
    return socket


def _math_with_value(tree, operation, label, source, value):
    node = _new_math(tree, operation, label)
    tree.links.new(source, node.inputs[0])
    if isinstance(value, (int, float)):
        node.inputs[1].default_value = value
    else:
        tree.links.new(value, node.inputs[1])
    return node.outputs[0]


def _select_by_mask(tree, label, mask, when_true, when_false):
    true_value = _math_with_value(
        tree, "MULTIPLY", f"{label}: True branch", when_true, mask
    )
    one_minus_node = _new_math(tree, "SUBTRACT", f"{label}: Invert mask")
    one_minus_node.inputs[0].default_value = 1.0
    tree.links.new(mask, one_minus_node.inputs[1])
    false_value = _math_with_value(
        tree,
        "MULTIPLY",
        f"{label}: False branch",
        when_false,
        one_minus_node.outputs[0],
    )
    return _math_with_value(
        tree, "ADD", f"{label}: Select branch", true_value, false_value
    )


def _linear_to_srgb(tree, source, label):
    linear = _clamp_range(tree, source, label, 0.0, 1.0)
    threshold = _math_with_value(
        tree, "LESS_THAN", f"{label}: Linear segment", linear, 0.0031308
    )

    low = _math_with_value(tree, "MULTIPLY", f"{label}: Linear transfer", linear, 12.92)
    exponent = _math_with_value(
        tree, "POWER", f"{label}: sRGB exponent", linear, 1.0 / 2.4
    )
    high_scaled = _math_with_value(
        tree, "MULTIPLY", f"{label}: sRGB scale", exponent, 1.055
    )
    high = _math_with_value(
        tree, "SUBTRACT", f"{label}: sRGB offset", high_scaled, 0.055
    )
    return _select_by_mask(tree, f"{label}: Linear to sRGB", threshold, low, high)


def _srgb_to_linear(tree, source, label):
    srgb = _clamp_range(tree, source, label, 0.0, 1.0)
    threshold = _math_with_value(
        tree, "LESS_THAN", f"{label}: Linear segment", srgb, 0.04045
    )

    low = _math_with_value(tree, "DIVIDE", f"{label}: Linear transfer", srgb, 12.92)
    offset = _math_with_value(tree, "ADD", f"{label}: sRGB offset", srgb, 0.055)
    scaled = _math_with_value(tree, "DIVIDE", f"{label}: sRGB scale", offset, 1.055)
    nonnegative_scaled = _math_with_value(
        tree, "MAXIMUM", f"{label}: Power base clamp", scaled, 0.0
    )
    high = _math_with_value(
        tree, "POWER", f"{label}: Linear exponent", nonnegative_scaled, 2.4
    )
    return _select_by_mask(tree, f"{label}: sRGB to Linear", threshold, low, high)


def _clamp_range(tree, source, label, minimum, maximum):
    clamped_low = _math_with_value(
        tree, "MAXIMUM", f"{label}: Clamp minimum", source, minimum
    )
    return _math_with_value(
        tree, "MINIMUM", f"{label}: Clamp maximum", clamped_low, maximum
    )


def _add_quantized_channel(tree, source, level_count, dither_offset, label):
    perceptual_source = _linear_to_srgb(tree, source, label)

    normalized_dither = _new_math(tree, "DIVIDE", f"{label}: Scale Bayer by step")
    tree.links.new(dither_offset, normalized_dither.inputs[0])
    tree.links.new(level_count, normalized_dither.inputs[1])

    dithered_srgb = _new_math(tree, "ADD", f"{label}: Apply Bayer in sRGB")
    tree.links.new(perceptual_source, dithered_srgb.inputs[0])
    tree.links.new(normalized_dither.outputs[0], dithered_srgb.inputs[1])
    clamped_srgb = _clamp_range(
        tree, dithered_srgb.outputs[0], f"{label}: Dithered sRGB", 0.0, 1.0
    )

    scale = _new_math(tree, "MULTIPLY", f"{label} * Levels")
    tree.links.new(clamped_srgb, scale.inputs[0])
    tree.links.new(level_count, scale.inputs[1])

    round_value = _new_math(tree, "ADD", f"{label} + 0.5")
    tree.links.new(scale.outputs[0], round_value.inputs[0])
    round_value.inputs[1].default_value = 0.5

    floor_value = _new_math(tree, "FLOOR", f"Quantize {label}")
    tree.links.new(round_value.outputs[0], floor_value.inputs[0])

    normalized = _new_math(tree, "DIVIDE", f"Normalize {label}")
    tree.links.new(floor_value.outputs[0], normalized.inputs[0])
    tree.links.new(level_count, normalized.inputs[1])

    clamp_low = _new_math(tree, "MAXIMUM", f"Clamp {label} minimum")
    tree.links.new(normalized.outputs[0], clamp_low.inputs[0])
    clamp_low.inputs[1].default_value = 0.0

    clamp_high = _new_math(tree, "MINIMUM", f"Clamp {label} maximum")
    tree.links.new(clamp_low.outputs[0], clamp_high.inputs[0])
    clamp_high.inputs[1].default_value = 1.0
    return _srgb_to_linear(tree, clamp_high.outputs[0], label)


def _build_uv_snap_group():
    group = bpy.data.node_groups.new("RetroBake UV Snap", "ShaderNodeTree")
    group[_PREVIEW_GROUP_TAG] = True
    try:
        for name, direction, socket_type, default in (
            ("UV", "INPUT", "NodeSocketVector", (0.0, 0.0, 0.0)),
            ("Pixel Width", "INPUT", "NodeSocketFloat", 64.0),
            ("Pixel Height", "INPUT", "NodeSocketFloat", 64.0),
            ("Snapped UV", "OUTPUT", "NodeSocketVector", None),
        ):
            _add_interface_socket(
                group,
                name,
                direction,
                socket_type,
                default=default,
                minimum=1.0 if name.startswith("Pixel ") else None,
                maximum=16384.0 if name.startswith("Pixel ") else None,
            )

        nodes = group.nodes
        group_input = nodes.new("NodeGroupInput")
        group_output = nodes.new("NodeGroupOutput")
        group_input.location = (-700, 100)
        group_output.location = (500, 100)

        separate_uv = nodes.new("ShaderNodeSeparateXYZ")
        separate_uv.location = (-450, -100)
        group.links.new(
            _require_socket(group_input, "UV", output=True),
            _require_socket(separate_uv, "Vector"),
        )

        snapped_axes = []
        for axis, resolution_name, y_position in (
            ("X", "Pixel Width", -100),
            ("Y", "Pixel Height", -300),
        ):
            resolution = _clamp_range(
                group,
                _require_socket(group_input, resolution_name, output=True),
                f"{axis}: Pixel dimension",
                1.0,
                16384.0,
            )
            scaled = _new_math(group, "MULTIPLY", f"{axis}: Scale UV")
            group.links.new(_require_socket(separate_uv, axis, output=True), scaled.inputs[0])
            group.links.new(resolution, scaled.inputs[1])

            floored = _new_math(group, "FLOOR", f"{axis}: Pixel Index")
            group.links.new(scaled.outputs[0], floored.inputs[0])

            centered = _new_math(group, "ADD", f"{axis}: Pixel Center")
            group.links.new(floored.outputs[0], centered.inputs[0])
            centered.inputs[1].default_value = 0.5

            snapped = _new_math(group, "DIVIDE", f"{axis}: Normalize UV")
            group.links.new(centered.outputs[0], snapped.inputs[0])
            group.links.new(resolution, snapped.inputs[1])
            snapped.location = (0, y_position)
            snapped_axes.append(snapped.outputs[0])

        combine_uv = nodes.new("ShaderNodeCombineXYZ")
        combine_uv.location = (250, -100)
        for axis, output in zip(("X", "Y"), snapped_axes):
            group.links.new(output, _require_socket(combine_uv, axis))
        group.links.new(
            _require_socket(combine_uv, "Vector", output=True),
            _require_socket(group_output, "Snapped UV"),
        )
        return group
    except Exception:
        print("[RetroBake] ERROR: Failed while building the UV snap node group.")
        bpy.data.node_groups.remove(group)
        raise


def _build_color_quantize_group(size):
    if size not in {2, 4, 8}:
        raise ValueError(f"Unsupported Bayer matrix size: {size}")

    group = bpy.data.node_groups.new(
        "RetroBake Color Quantize", "ShaderNodeTree"
    )
    group[_PREVIEW_GROUP_TAG] = True
    try:
        for name, direction, socket_type, default in (
            ("Color", "INPUT", "NodeSocketColor", (1.0, 1.0, 1.0, 1.0)),
            ("Alpha", "INPUT", "NodeSocketFloat", 1.0),
            ("Snapped UV", "INPUT", "NodeSocketVector", (0.0, 0.0, 0.0)),
            ("Pixel Width", "INPUT", "NodeSocketFloat", 64.0),
            ("Pixel Height", "INPUT", "NodeSocketFloat", 64.0),
            ("Posterize Levels", "INPUT", "NodeSocketFloat", 8.0),
            ("Dither Strength", "INPUT", "NodeSocketFloat", 0.65),
            ("Color", "OUTPUT", "NodeSocketColor", None),
            ("Alpha", "OUTPUT", "NodeSocketFloat", None),
        ):
            _add_interface_socket(
                group,
                name,
                direction,
                socket_type,
                default=default,
                minimum=(
                    1.0
                    if name in {"Pixel Width", "Pixel Height"}
                    else 2.0
                    if name == "Posterize Levels"
                    else 0.0
                    if name == "Dither Strength"
                    else None
                ),
                maximum=(
                    16384.0
                    if name in {"Pixel Width", "Pixel Height"}
                    else 256.0
                    if name == "Posterize Levels"
                    else 1.0
                    if name == "Dither Strength"
                    else None
                ),
            )

        nodes = group.nodes
        group_input = nodes.new("NodeGroupInput")
        group_output = nodes.new("NodeGroupOutput")
        group_input.location = (-1100, 200)
        group_output.location = (1200, 200)

        snapped_separate = nodes.new("ShaderNodeSeparateXYZ")
        snapped_separate.location = (-850, -350)
        group.links.new(
            _require_socket(group_input, "Snapped UV", output=True),
            _require_socket(snapped_separate, "Vector"),
        )

        pattern_size = float(size)
        pattern_axes = []
        for axis, resolution_name in (
            ("X", "Pixel Width"),
            ("Y", "Pixel Height"),
        ):
            resolution = _clamp_range(
                group,
                _require_socket(group_input, resolution_name, output=True),
                f"{axis}: Pixel dimension",
                1.0,
                16384.0,
            )
            pixel_index = _new_math(group, "MULTIPLY", f"{axis}: Pixel Index")
            group.links.new(
                _require_socket(snapped_separate, axis, output=True),
                pixel_index.inputs[0],
            )
            group.links.new(resolution, pixel_index.inputs[1])

            pattern_coordinate = _new_math(group, "DIVIDE", f"{axis}: Bayer Coordinate")
            group.links.new(pixel_index.outputs[0], pattern_coordinate.inputs[0])
            pattern_coordinate.inputs[1].default_value = pattern_size

            repeat_coordinate = _new_math(group, "FRACT", f"{axis}: Repeat Bayer")
            group.links.new(pattern_coordinate.outputs[0], repeat_coordinate.inputs[0])
            pattern_axes.append(repeat_coordinate.outputs[0])

        pattern_uv = nodes.new("ShaderNodeCombineXYZ")
        pattern_uv.location = (-350, -350)
        for axis, output in zip(("X", "Y"), pattern_axes):
            group.links.new(output, _require_socket(pattern_uv, axis))

        pattern_texture = nodes.new("ShaderNodeTexImage")
        pattern_texture.label = f"Bayer {size}x{size} (Non-Color)"
        pattern_texture.image = _get_bayer_image(size)
        pattern_texture.interpolation = "Closest"
        pattern_texture.extension = "REPEAT"
        pattern_texture.location = (-100, -350)
        group.links.new(
            _require_socket(pattern_uv, "Vector", output=True),
            _require_socket(pattern_texture, "Vector"),
        )

        mix = nodes.new("ShaderNodeMix")
        mix.data_type = "RGBA"
        mix.blend_type = "MIX"
        mix.factor_mode = "UNIFORM"
        mix.location = (150, -350)
        _require_mix_socket(mix, "Factor", "FLOAT")
        mix_a = _require_mix_socket(mix, "A", "RGBA")
        mix_b = _require_mix_socket(mix, "B", "RGBA")
        mix_result = _require_mix_socket(mix, "Result", "RGBA", output=True)
        mix_a.default_value = (0.5, 0.5, 0.5, 1.0)
        group.links.new(
            _clamp_range(
                group,
                _require_socket(group_input, "Dither Strength", output=True),
                "Dither strength",
                0.0,
                1.0,
            ),
            _require_mix_socket(mix, "Factor", "FLOAT"),
        )
        group.links.new(
            _require_socket(pattern_texture, "Color", output=True),
            mix_b,
        )

        separate_pattern = nodes.new("ShaderNodeSeparateColor")
        separate_pattern.mode = "RGB"
        separate_pattern.location = (400, -350)
        group.links.new(mix_result, _require_socket(separate_pattern, "Color"))
        dither_offset = _new_math(group, "SUBTRACT", "Centered Bayer Threshold")
        group.links.new(
            _require_socket(separate_pattern, "Red", output=True),
            dither_offset.inputs[0],
        )
        dither_offset.inputs[1].default_value = 0.5

        posterize_levels = _clamp_range(
            group,
            _require_socket(group_input, "Posterize Levels", output=True),
            "Posterize levels",
            2.0,
            256.0,
        )
        level_count = _new_math(group, "SUBTRACT", "Quantization Intervals")
        group.links.new(
            posterize_levels,
            level_count.inputs[0],
        )
        level_count.inputs[1].default_value = 1.0

        separate_color = nodes.new("ShaderNodeSeparateColor")
        separate_color.mode = "RGB"
        separate_color.location = (-850, 450)
        group.links.new(
            _require_socket(group_input, "Color", output=True),
            _require_socket(separate_color, "Color"),
        )

        combine_color = nodes.new("ShaderNodeCombineColor")
        combine_color.mode = "RGB"
        combine_color.location = (900, 450)
        for channel in ("Red", "Green", "Blue"):
            result = _add_quantized_channel(
                group,
                _require_socket(separate_color, channel, output=True),
                level_count.outputs[0],
                dither_offset.outputs[0],
                channel,
            )
            group.links.new(result, _require_socket(combine_color, channel))
        group.links.new(
            _require_socket(combine_color, "Color", output=True),
            _require_socket(group_output, "Color"),
        )
        group.links.new(
            _require_socket(group_input, "Alpha", output=True),
            _require_socket(group_output, "Alpha"),
        )
        return group
    except Exception:
        print(
            "[RetroBake] ERROR: Failed while building the color quantize node group."
        )
        bpy.data.node_groups.remove(group)
        raise


def _find_image_node(node_tree):
    active = node_tree.nodes.active
    if (
        active is not None
        and active.type == "TEX_IMAGE"
        and active.image is not None
    ):
        return active

    for node in node_tree.nodes:
        if node.type != "TEX_IMAGE" or node.image is None:
            continue
        color_output = node.outputs.get("Color")
        if color_output is not None and color_output.is_linked:
            return node
    raise RuntimeError(
        "Select an Image Texture node with an image connected to a material shader."
    )


def apply_preview_variant(material, settings):
    if not material.use_nodes or material.node_tree is None:
        raise RuntimeError("The working material must use nodes before previewing.")

    node_tree = material.node_tree
    image_node = _find_image_node(node_tree)
    color_output = image_node.outputs.get("Color")
    alpha_output = image_node.outputs.get("Alpha")
    vector_input = image_node.inputs.get("Vector")
    if color_output is None or alpha_output is None or vector_input is None:
        raise RuntimeError(
            "The selected Image Texture is missing a required Color, Alpha, or Vector socket."
        )

    downstream_links = [
        link
        for link in node_tree.links
        if link.from_node == image_node and link.from_socket == color_output
    ]
    alpha_downstream_links = [
        link
        for link in node_tree.links
        if link.from_node == image_node and link.from_socket == alpha_output
    ]
    if not downstream_links:
        raise RuntimeError(
            "The selected Image Texture Color output must already connect to a shader."
        )
    vector_links = [
        link for link in node_tree.links if link.to_node == image_node and link.to_socket == vector_input
    ]
    downstream_sockets = [link.to_socket for link in downstream_links]
    alpha_downstream_sockets = [link.to_socket for link in alpha_downstream_links]

    size = int(settings.preview_bayer_size)
    uv_group = _build_uv_snap_group()
    color_group = _build_color_quantize_group(size)
    uv_group_node = node_tree.nodes.new("ShaderNodeGroup")
    uv_group_node.node_tree = uv_group
    uv_group_node.label = "RetroBake UV Snap"
    uv_group_node[_PREVIEW_GROUP_TAG] = True
    uv_group_node.location = (image_node.location.x - 280, image_node.location.y - 260)

    color_group_node = node_tree.nodes.new("ShaderNodeGroup")
    color_group_node.node_tree = color_group
    color_group_node.label = f"RetroBake Color Quantize - Bayer {size}x{size}"
    color_group_node[_PREVIEW_GROUP_TAG] = True
    color_group_node.location = (image_node.location.x + 280, image_node.location.y)

    uv = node_tree.nodes.new("ShaderNodeTexCoord")
    uv.label = "RetroBake UV Source"
    uv.location = (image_node.location.x - 560, image_node.location.y - 260)
    node_tree.links.new(
        _require_socket(uv, "UV", output=True),
        _require_socket(uv_group_node, "UV"),
    )
    input_defaults = (
        ("Pixel Width", float(settings.preview_resolution_x)),
        ("Pixel Height", float(settings.preview_resolution_y)),
    )
    for name, value in input_defaults:
        _require_socket(uv_group_node, name).default_value = value

    color_input_defaults = (
        ("Pixel Width", float(settings.preview_resolution_x)),
        ("Pixel Height", float(settings.preview_resolution_y)),
        ("Posterize Levels", float(settings.preview_posterize_levels)),
        ("Dither Strength", settings.preview_dither_strength),
    )
    for name, value in color_input_defaults:
        _require_socket(color_group_node, name).default_value = value

    for link in downstream_links:
        node_tree.links.remove(link)
    for link in alpha_downstream_links:
        node_tree.links.remove(link)
    for link in vector_links:
        node_tree.links.remove(link)

    node_tree.links.new(
        _require_socket(uv_group_node, "Snapped UV", output=True),
        vector_input,
    )
    node_tree.links.new(
        color_output,
        _require_socket(color_group_node, "Color"),
    )
    node_tree.links.new(
        alpha_output,
        _require_socket(color_group_node, "Alpha"),
    )
    node_tree.links.new(
        _require_socket(uv_group_node, "Snapped UV", output=True),
        _require_socket(color_group_node, "Snapped UV"),
    )
    image_node.interpolation = "Closest"

    for target_socket in downstream_sockets:
        node_tree.links.new(
            _require_socket(color_group_node, "Color", output=True),
            target_socket,
        )
    for target_socket in alpha_downstream_sockets:
        node_tree.links.new(
            _require_socket(color_group_node, "Alpha", output=True),
            target_socket,
        )

    return uv_group, color_group


def _remove_unused_preview_data():
    for material in list(bpy.data.materials):
        if material.get(_PREVIEW_MATERIAL_TAG) and material.users == 0:
            bpy.data.materials.remove(material)

    for group in list(bpy.data.node_groups):
        if group.get(_PREVIEW_GROUP_TAG) and group.users == 0:
            bpy.data.node_groups.remove(group)


def create_preview_for_object(obj, settings):
    if obj is None or not obj.material_slots:
        raise RuntimeError("Select an object with an active material slot.")
    if _OBJECT_SLOT_TAG in obj:
        raise RuntimeError(
            "This object already has a RetroBake preview assignment. Restore it first."
        )

    slot_index = obj.active_material_index
    if slot_index < 0 or slot_index >= len(obj.material_slots):
        raise RuntimeError("The selected object has no active material slot.")
    slot = obj.material_slots[slot_index]
    source = slot.material
    if source is None:
        raise RuntimeError("The active material slot is empty.")
    if source.get(_PREVIEW_MATERIAL_TAG):
        raise RuntimeError(
            "The active material is already a RetroBake preview. Restore its source first."
        )

    _remove_unused_preview_data()
    preview = source.copy()
    preview.name = f"{source.name} RetroBake Preview"
    preview[_PREVIEW_MATERIAL_TAG] = True
    try:
        apply_preview_variant(preview, settings)
        original_link = slot.link
        slot.link = "OBJECT"
        slot.material = preview
    except Exception:
        print("[RetroBake] ERROR: Could not create a preview material variant.")
        bpy.data.materials.remove(preview)
        _remove_unused_preview_data()
        raise

    obj[_OBJECT_SLOT_TAG] = slot_index
    obj[_OBJECT_SOURCE_TAG] = source.name
    obj[_OBJECT_LINK_TAG] = original_link
    return preview


def restore_source_material(obj):
    if obj is None or _OBJECT_SLOT_TAG not in obj:
        raise RuntimeError("The active object has no RetroBake preview to restore.")

    slot_index = int(obj[_OBJECT_SLOT_TAG])
    if slot_index < 0 or slot_index >= len(obj.material_slots):
        raise RuntimeError("The saved RetroBake material slot no longer exists.")
    slot = obj.material_slots[slot_index]
    if slot.material is None or not slot.material.get(_PREVIEW_MATERIAL_TAG):
        raise RuntimeError(
            "The saved material slot no longer contains a RetroBake preview."
        )

    source_name = obj.get(_OBJECT_SOURCE_TAG, "")
    source = bpy.data.materials.get(source_name)
    if source is None:
        raise RuntimeError(
            f"Could not find the original material {source_name!r}; "
            "the preview assignment was left unchanged."
        )
    original_link = obj.get(_OBJECT_LINK_TAG, "DATA")
    if original_link not in {"DATA", "OBJECT"}:
        raise RuntimeError(
            f"Unexpected saved material link mode {original_link!r}; "
            "the preview assignment was left unchanged."
        )

    slot.link = original_link
    if original_link == "OBJECT":
        slot.material = source

    del obj[_OBJECT_SLOT_TAG]
    del obj[_OBJECT_SOURCE_TAG]
    del obj[_OBJECT_LINK_TAG]
    _remove_unused_preview_data()
    return source
