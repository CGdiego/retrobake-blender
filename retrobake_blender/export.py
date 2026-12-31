import os
import re
from array import array
from pathlib import Path

import bpy
import bmesh


_TEXTURES = (
    ("base_color", "sRGB", "Base Color"),
    ("roughness", "Non-Color", "Roughness"),
    ("metallic", "Non-Color", "Metallic"),
    ("emission", "sRGB", "Emission Color"),
    ("alpha", "Non-Color", "Alpha"),
    ("normal", "Non-Color", "Normal"),
)


def _log(message):
    print(f"[RetroBake] {message}")


def _absolute_folder(path, label):
    if not path.strip():
        raise RuntimeError(f"Set an export {label} folder.")
    if path.startswith("//") and not bpy.data.filepath:
        raise RuntimeError(
            f"Save the .blend file before using the //-relative export {label} folder."
        )
    folder = bpy.path.abspath(path)
    if not os.path.isabs(folder):
        raise RuntimeError(f"Export {label} folder is not absolute: {folder!r}")
    return os.path.normpath(folder)


def _resolve_input_folders(settings):
    raw_folder = _absolute_folder(settings.bake_output_path, "source")
    input_path = settings.postprocess_input_path.strip()
    processed_input_folder = _absolute_folder(
        input_path if input_path else settings.bake_output_path,
        "processed input",
    )
    processed_path = settings.postprocess_output_path.strip()
    processed_folder = (
        _absolute_folder(processed_path, "processed")
        if processed_path
        else os.path.join(processed_input_folder, "processed")
    )
    return raw_folder, processed_folder


def _resolved_path(path):
    return Path(path).resolve(strict=False)


def _same_path(first, second):
    return _resolved_path(first) == _resolved_path(second)


def _safe_stem(value):
    stem = os.path.splitext(os.path.basename(value.strip()))[0]
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", stem).strip("._")
    if not stem or stem in {".", ".."}:
        raise RuntimeError("Enter a valid export file name.")
    return stem


def _safe_object_stem(value):
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("._")
    return stem or "Object"


def _texture_path(stem, texture, raw_folder, processed_folder):
    filename = f"{stem}_{texture}.png"
    processed = os.path.join(processed_folder, filename)
    raw = os.path.join(raw_folder, filename)
    if os.path.isfile(processed):
        _log(f"Using processed texture: {processed}")
        return processed
    if os.path.isfile(raw):
        _log(
            f"WARNING: Processed texture is missing; falling back to raw Stage 2 "
            f"texture: {raw}"
        )
        return raw
    _log(f"WARNING: No processed or raw texture found for {filename}.")
    return None


def _load_image(filepath, colorspace, images, image_cache):
    cached = image_cache.get(filepath)
    if cached is not None:
        return cached
    try:
        image = bpy.data.images.load(filepath, check_existing=False)
    except (RuntimeError, OSError, TypeError, ValueError) as exc:
        raise RuntimeError(f"Could not load export texture {filepath!r}: {exc}") from exc
    images.append(image)
    image_cache[filepath] = image
    try:
        image.colorspace_settings.name = colorspace
    except (RuntimeError, TypeError, ValueError) as exc:
        raise RuntimeError(
            f"Could not set export texture {image.name!r} to {colorspace}: {exc}"
        ) from exc
    if image.colorspace_settings.name != colorspace:
        raise RuntimeError(
            f"Export texture {image.name!r} resolved to "
            f"{image.colorspace_settings.name!r}, expected {colorspace!r}."
        )
    image.alpha_mode = "STRAIGHT"
    return image


def _image_has_nonblack_rgb(image):
    channels = image.channels
    if channels < 1:
        raise RuntimeError(f"Export texture {image.name!r} has no pixel channels.")
    values = array("f", [0.0]) * (
        image.size[0] * image.size[1] * channels
    )
    image.pixels.foreach_get(values)
    rgb_channels = 1 if channels <= 2 else 3
    return any(
        any(values[offset + channel] != 0.0 for channel in range(rgb_channels))
        for offset in range(0, len(values), channels)
    )


def _enabled_input(node, name):
    socket = node.inputs.get(name)
    if socket is None or not socket.enabled:
        return None
    return socket


def _make_texture_node(tree, image, label):
    node = tree.nodes.new("ShaderNodeTexImage")
    node.label = label
    node.image = image
    node.interpolation = "Closest"
    node.extension = "REPEAT"
    return node


def _build_export_material(
    source,
    raw_folder,
    processed_folder,
    use_alpha,
    materials,
    images,
    image_cache,
):
    material = bpy.data.materials.new(f"RetroBake Export {source.name}")
    materials.append(material)
    material.use_nodes = True
    tree = material.node_tree
    tree.nodes.clear()

    output = tree.nodes.new("ShaderNodeOutputMaterial")
    principled = tree.nodes.new("ShaderNodeBsdfPrincipled")
    tree.links.new(principled.outputs["BSDF"], output.inputs["Surface"])
    wired_count = 0
    normal_map_wired = False

    for texture_name, colorspace, socket_name in _TEXTURES:
        if texture_name == "alpha" and not use_alpha:
            continue
        if texture_name == "normal":
            socket = _enabled_input(principled, "Normal")
        else:
            socket = _enabled_input(principled, socket_name)
        if socket is None:
            if texture_name in {"roughness", "metallic", "alpha", "normal"}:
                _log(
                    f"Material {material.name!r} has no enabled {socket_name!r} "
                    "input; skipping that texture."
                )
                continue
            raise RuntimeError(
                f"Blender's Principled BSDF has no enabled {socket_name!r} input."
            )

        filepath = _texture_path(
            _safe_object_stem(source.name),
            texture_name,
            raw_folder,
            processed_folder,
        )
        if filepath is None:
            continue
        image = _load_image(filepath, colorspace, images, image_cache)
        if texture_name == "emission" and not _image_has_nonblack_rgb(image):
            _log(
                f"Skipping emissive texture {filepath}: RGB is zero everywhere."
            )
            continue
        texture_node = _make_texture_node(tree, image, texture_name)

        if texture_name == "normal":
            normal_map = tree.nodes.new("ShaderNodeNormalMap")
            normal_map.space = "TANGENT"
            tree.links.new(texture_node.outputs["Color"], normal_map.inputs["Color"])
            tree.links.new(normal_map.outputs["Normal"], socket)
            normal_map_wired = True
        else:
            tree.links.new(texture_node.outputs["Color"], socket)
            if texture_name == "emission":
                strength = _enabled_input(principled, "Emission Strength")
                if strength is not None:
                    strength.default_value = 1.0
        wired_count += 1

    mesh = source.data
    if wired_count and (not mesh.uv_layers or mesh.uv_layers.active is None):
        raise RuntimeError(
            f"Object {source.name!r} has export textures but no active UV map."
        )
    return material, wired_count, normal_map_wired


def _duplicate_for_export(source, scene, objects, meshes):
    duplicate = source.copy()
    objects.append(duplicate)
    mesh = source.data.copy()
    meshes.append(mesh)
    duplicate.data = mesh
    world_matrix = source.matrix_world.copy()
    duplicate.parent = None
    duplicate.matrix_world = world_matrix
    duplicate.hide_viewport = False
    scene.collection.objects.link(duplicate)
    duplicate.hide_set(False)
    mesh.materials.clear()
    return duplicate


def _free_datablock_name(prefix, name, collection):
    candidate = f"{prefix} {name}"
    suffix = 1
    while collection.get(candidate) is not None:
        candidate = f"{prefix} {name}.{suffix:03d}"
        suffix += 1
    return candidate


def _temporarily_swap_names(object_names, mesh_names, duplicates):
    for source, name in object_names:
        source.name = _free_datablock_name(
            "RetroBake Source", name, bpy.data.objects
        )
    for mesh, name in mesh_names:
        mesh.name = _free_datablock_name(
            "RetroBake Source Mesh", name, bpy.data.meshes
        )

    for (source, name), duplicate in zip(object_names, duplicates):
        duplicate.name = name
        duplicate.data.name = next(
            name for candidate, name in mesh_names if candidate is source.data
        )


def _restore_source_names(object_names, mesh_names, duplicates, duplicate_meshes):
    errors = []
    for mesh in duplicate_meshes:
        try:
            if mesh.name in bpy.data.meshes:
                mesh.name = _free_datablock_name(
                    "RetroBake Export Mesh", mesh.name, bpy.data.meshes
                )
        except (ReferenceError, RuntimeError) as exc:
            errors.append(f"temporary mesh {mesh.name!r}: {exc}")
    for duplicate in duplicates:
        try:
            if duplicate.name in bpy.data.objects:
                duplicate.name = _free_datablock_name(
                    "RetroBake Export Object", duplicate.name, bpy.data.objects
                )
        except (ReferenceError, RuntimeError) as exc:
            errors.append(f"temporary object {duplicate.name!r}: {exc}")
    for mesh, name in mesh_names:
        try:
            mesh.name = name
        except (ReferenceError, RuntimeError) as exc:
            errors.append(f"source mesh {name!r}: {exc}")
    for source, name in object_names:
        try:
            source.name = name
        except (ReferenceError, RuntimeError) as exc:
            errors.append(f"source object {name!r}: {exc}")
    if errors:
        raise RuntimeError(
            "Could not fully restore export names: " + "; ".join(errors)
        )


def _triangulate_ngons(mesh):
    ngons = [polygon for polygon in mesh.polygons if polygon.loop_total > 4]
    if not ngons:
        return 0

    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bmesh.ops.triangulate(
            bm,
            faces=[face for face in bm.faces if len(face.verts) > 4],
            quad_method="BEAUTY",
            ngon_method="BEAUTY",
        )
        bm.to_mesh(mesh)
        mesh.update()
    finally:
        bm.free()
    return len(ngons)


def _restore_selection(context, old_selected, old_active, temporary_objects):
    for obj in tuple(context.view_layer.objects):
        if obj.select_get():
            obj.select_set(False)
    for obj in old_selected:
        if obj.name in context.view_layer.objects:
            obj.select_set(True)
    if old_active is not None and old_active.name in context.view_layer.objects:
        context.view_layer.objects.active = old_active
    elif context.view_layer.objects.active in temporary_objects:
        context.view_layer.objects.active = None


def _remove_temporary_data(objects, meshes, materials, images):
    errors = []
    for obj in reversed(objects):
        try:
            if obj.name in bpy.data.objects:
                bpy.data.objects.remove(obj, do_unlink=True)
        except (ReferenceError, RuntimeError) as exc:
            errors.append(f"object {obj.name!r}: {exc}")
    for mesh in reversed(meshes):
        try:
            if mesh.users == 0:
                bpy.data.meshes.remove(mesh)
        except (ReferenceError, RuntimeError) as exc:
            errors.append(f"mesh {mesh.name!r}: {exc}")
    for material in reversed(materials):
        try:
            if material.users == 0:
                bpy.data.materials.remove(material)
        except (ReferenceError, RuntimeError) as exc:
            errors.append(f"material {material.name!r}: {exc}")
    for image in reversed(images):
        try:
            if image.users == 0:
                bpy.data.images.remove(image)
        except (ReferenceError, RuntimeError) as exc:
            errors.append(f"image {image.name!r}: {exc}")
    if errors:
        raise RuntimeError(
            "Could not remove all temporary export datablocks: "
            + "; ".join(errors)
        )


def export_selected(context, settings):
    if context.mode != "OBJECT":
        raise RuntimeError("Switch to Object Mode before exporting.")

    scene = context.scene
    source_objects = (
        list(context.selected_objects)
        if settings.export_selected_only
        else list(scene.objects)
    )
    sources = [obj for obj in source_objects if obj.type == "MESH"]
    if not sources:
        raise RuntimeError("Select at least one mesh object to export.")

    raw_folder, processed_folder = _resolve_input_folders(settings)
    output_folder = _absolute_folder(settings.export_output_path, "output")
    for protected in (raw_folder, processed_folder):
        if _same_path(output_folder, protected):
            raise RuntimeError(
                "The export folder cannot be the raw or processed texture folder "
                "because separate glTF exports write texture files into it."
            )

    try:
        os.makedirs(output_folder, exist_ok=True)
    except OSError as exc:
        raise RuntimeError(
            f"Could not create export folder {output_folder!r}: {exc}"
        ) from exc

    stem = _safe_stem(settings.export_filename)
    export_format = settings.export_format
    extension = ".glb" if export_format == "GLB" else ".gltf"
    filepath = os.path.join(output_folder, stem + extension)
    texture_directory = ""
    texture_output_folder = _resolved_path(
        os.path.join(output_folder, texture_directory)
    )
    for protected in (raw_folder, processed_folder):
        if texture_output_folder == _resolved_path(protected):
            raise RuntimeError(
                "The glTF texture output folder resolves to the raw or processed "
                "texture folder; choose a dedicated export folder."
            )

    exporter = getattr(bpy.ops.export_scene, "gltf", None)
    if exporter is None:
        raise RuntimeError(
            "The glTF 2.0 exporter is unavailable. Enable Blender's glTF "
            "exporter extension and try again."
        )
    arguments = {
        "filepath": filepath,
        "check_existing": False,
        "export_format": export_format,
        "export_image_format": "AUTO",
        "export_materials": "EXPORT",
        "export_animations": False,
        "export_apply": settings.export_apply_modifiers,
        "export_texture_dir": texture_directory,
        "export_tangents": False,
        "use_selection": True,
    }
    supported = {
        prop.identifier for prop in exporter.get_rna_type().properties
    }
    missing_arguments = set(arguments) - supported
    if missing_arguments:
        raise RuntimeError(
            "This Blender glTF exporter is missing required options: "
            + ", ".join(sorted(missing_arguments))
        )

    old_selected = list(context.selected_objects)
    old_active = context.view_layer.objects.active
    temporary_objects = []
    temporary_meshes = []
    temporary_materials = []
    temporary_images = []
    image_cache = {}
    total_textures = 0
    normal_map_wired = False
    object_names = [(source, source.name) for source in sources]
    mesh_names = []
    for source in sources:
        if not any(mesh is source.data for mesh, _name in mesh_names):
            mesh_names.append((source.data, source.data.name))
    try:
        for source in sources:
            duplicate = _duplicate_for_export(
                source, scene, temporary_objects, temporary_meshes
            )
            material, wired_count, has_normal_map = _build_export_material(
                source,
                raw_folder,
                processed_folder,
                settings.export_use_alpha,
                temporary_materials,
                temporary_images,
                image_cache,
            )
            duplicate.data.materials.append(material)
            for polygon in duplicate.data.polygons:
                polygon.material_index = 0
            total_textures += wired_count
            normal_map_wired = normal_map_wired or has_normal_map

        if total_textures == 0:
            raise RuntimeError(
                "No recognized Stage 3 processed maps or Stage 2 raw fallback "
                "maps were found for the export objects."
            )

        for texture_path in image_cache:
            target_path = texture_output_folder / os.path.basename(texture_path)
            if target_path == _resolved_path(texture_path):
                raise RuntimeError(
                    f"glTF texture output would overwrite source texture "
                    f"{texture_path!r}; choose a dedicated export folder."
                )

        if normal_map_wired:
            arguments["export_tangents"] = True
            for duplicate in temporary_objects:
                triangulated = _triangulate_ngons(duplicate.data)
                if triangulated:
                    _log(
                        f"Triangulated {triangulated} n-gon(s) on temporary "
                        f"export mesh {duplicate.name!r} for tangent export."
                    )
            _log(
                "Tangent export enabled for the normal-mapped export materials."
            )

        _temporarily_swap_names(object_names, mesh_names, temporary_objects)

        for obj in tuple(context.view_layer.objects):
            if obj.select_get():
                obj.select_set(False)
        for obj in temporary_objects:
            obj.select_set(True)
        context.view_layer.objects.active = temporary_objects[0]

        _log(
            f"Exporting {len(temporary_objects)} mesh object(s) as "
            f"{export_format} to {filepath}; textures will be written to "
            f"{texture_output_folder}; {total_textures} texture(s) wired."
        )
        result = exporter(**arguments)
        if "FINISHED" not in result:
            raise RuntimeError(f"Blender glTF exporter did not finish: {result!r}")
        if not os.path.isfile(filepath):
            raise RuntimeError(
                f"Blender reported a successful export but no file exists at "
                f"{filepath!r}."
            )
        _log(f"Export complete: {filepath}")
        return filepath
    except Exception:
        _log(f"ERROR: glTF export to {filepath!r} failed.")
        raise
    finally:
        try:
            _restore_selection(
                context, old_selected, old_active, temporary_objects
            )
        finally:
            try:
                _restore_source_names(
                    object_names,
                    mesh_names,
                    temporary_objects,
                    temporary_meshes,
                )
            finally:
                _remove_temporary_data(
                    temporary_objects,
                    temporary_meshes,
                    temporary_materials,
                    temporary_images,
                )
