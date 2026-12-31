import os
import re
import traceback

import bpy

from .preview import _PREVIEW_MATERIAL_TAG


_CHANNELS = (
    ("Base Color", "bake_base_color", "base_color", "DIFFUSE", "COLOR", "sRGB"),
    ("Ambient Occlusion", "bake_ao", "ambient_occlusion", "AO", None, "Non-Color"),
    ("Pointiness", "bake_pointiness", "pointiness", "EMIT", "POINTINESS", "Non-Color"),
    ("Baked Lighting", "bake_lighting", "baked_lighting", "DIFFUSE", "LIGHTING", "sRGB"),
    ("Emission", "bake_emission", "emission", "EMIT", None, "sRGB"),
    ("Roughness", "bake_roughness", "roughness", "EMIT", "ROUGHNESS", "Non-Color"),
    ("Metallic", "bake_metallic", "metallic", "EMIT", "METALLIC", "Non-Color"),
    ("Alpha", "bake_alpha", "alpha", "EMIT", "ALPHA", "Non-Color"),
    ("Normal", "bake_normal", "normal", "NORMAL", None, "Non-Color"),
)


def _log(message):
    print(f"[RetroBake] {message}")


def _safe_filename(value):
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", value).strip("._")
    return cleaned or "Object"


def _resolve_output_directory(path):
    if not path.strip():
        raise RuntimeError("Set a RetroBake output folder before baking.")
    if path.startswith("//") and not bpy.data.filepath:
        raise RuntimeError(
            "Save the .blend file before using a //-relative RetroBake output folder."
        )

    directory = bpy.path.abspath(path)
    if not os.path.isabs(directory):
        raise RuntimeError(f"RetroBake output folder is not absolute: {directory!r}")
    try:
        os.makedirs(directory, exist_ok=True)
    except OSError as exc:
        raise RuntimeError(
            f"Could not create RetroBake output folder {directory!r}: {exc}"
        ) from exc
    return directory


def _validate_png_colorspace(image, colorspace):
    if colorspace not in {"sRGB", "Non-Color"}:
        raise ValueError(f"Unsupported RetroBake output color space: {colorspace}")
    try:
        image.colorspace_settings.name = colorspace
    except (TypeError, ValueError, RuntimeError) as exc:
        raise RuntimeError(
            f"Could not set {image.name!r} to {colorspace}: {exc}"
        ) from exc
    if image.colorspace_settings.name != colorspace:
        raise RuntimeError(
            f"{image.name!r} resolved to color space "
            f"{image.colorspace_settings.name!r}, expected {colorspace!r}."
        )


def _new_bake_image(obj, channel_name, width, height, colorspace):
    image = bpy.data.images.new(
        f"RetroBake {obj.name} {channel_name}",
        width=width,
        height=height,
        alpha=True,
        float_buffer=True,
        is_data=colorspace == "Non-Color",
    )
    try:
        _validate_png_colorspace(image, colorspace)
    except Exception:
        bpy.data.images.remove(image)
        raise
    return image


def _active_material_output(node_tree):
    outputs = [
        node
        for node in node_tree.nodes
        if node.type == "OUTPUT_MATERIAL" and node.is_active_output
    ]
    if len(outputs) == 1:
        return outputs[0]
    if not outputs:
        outputs = [
            node for node in node_tree.nodes if node.type == "OUTPUT_MATERIAL"
        ]
    if len(outputs) != 1:
        raise RuntimeError(
            "A temporary bake material must have exactly one active "
            "Material Output node."
        )
    return outputs[0]


def _find_principled(material):
    if not material.use_nodes or material.node_tree is None:
        raise RuntimeError(f"Material {material.name!r} does not use nodes.")
    tree = material.node_tree
    output = _active_material_output(tree)
    surface = output.inputs.get("Surface")
    linked_principled = []
    if surface is not None:
        for link in tree.links:
            if link.to_socket == surface and link.from_node.type == "BSDF_PRINCIPLED":
                linked_principled.append(link.from_node)
    if len(linked_principled) == 1:
        return linked_principled[0]

    principled_nodes = [
        node for node in tree.nodes if node.type == "BSDF_PRINCIPLED"
    ]
    if len(principled_nodes) == 1:
        return principled_nodes[0]
    if not principled_nodes:
        raise RuntimeError(
            f"Material {material.name!r} has no Principled BSDF for this bake."
        )
    raise RuntimeError(
        f"Material {material.name!r} has multiple Principled BSDF nodes; "
        "connect exactly one directly to the active Material Output before "
        "baking this channel."
    )


def _source_channel_socket(material, channel):
    if channel == "POINTINESS":
        if not material.use_nodes:
            material.use_nodes = True
        if material.node_tree is None:
            raise RuntimeError(
                f"Could not create nodes for {material.name!r} Pointiness bake."
            )
        geometry = material.node_tree.nodes.new("ShaderNodeNewGeometry")
        geometry.label = "RetroBake Temporary Pointiness Source"
        pointiness = geometry.outputs.get("Pointiness")
        if pointiness is None or not pointiness.is_output:
            raise RuntimeError(
                "Blender did not provide a Geometry Pointiness output "
                "for the temporary bake material."
            )
        return pointiness

    principled = _find_principled(material)
    socket_name = {
        "ROUGHNESS": "Roughness",
        "METALLIC": "Metallic",
        "ALPHA": "Alpha",
    }.get(channel)
    if socket_name is None:
        raise ValueError(f"Unsupported extracted bake channel: {channel}")
    socket = principled.inputs.get(socket_name)
    if socket is None or not socket.enabled:
        raise RuntimeError(
            f"Material {material.name!r} has no enabled {socket_name!r} "
            "Principled BSDF input."
        )
    return socket


def _make_emission_output(material, source_socket):
    tree = material.node_tree
    output = _active_material_output(tree)
    surface = output.inputs.get("Surface")
    if surface is None:
        raise RuntimeError(
            f"Material {material.name!r} output has no Surface input."
        )

    for link in list(tree.links):
        if link.to_socket == surface:
            tree.links.remove(link)

    emission = tree.nodes.new("ShaderNodeEmission")
    emission.label = "RetroBake Temporary Bake Output"
    emission.location = (output.location.x - 260, output.location.y)
    color = emission.inputs.get("Color")
    strength = emission.inputs.get("Strength")
    shader = emission.outputs.get("Emission")
    if color is None or strength is None or shader is None:
        raise RuntimeError(
            "Blender did not provide the expected Emission Color, Strength, "
            "and Emission sockets."
        )
    strength.default_value = 1.0
    if source_socket.is_output:
        output_socket = source_socket
    else:
        source_links = list(source_socket.links)
        if source_links:
            output_socket = source_links[0].from_socket
            if not output_socket.is_output:
                raise RuntimeError(
                    "The linked temporary bake source is not an output socket."
                )
        else:
            try:
                value = source_socket.default_value
            except AttributeError as exc:
                raise RuntimeError(
                    f"Unlinked bake source {source_socket.name!r} has no "
                    "default value."
                ) from exc

            if isinstance(value, (int, float)):
                value = (float(value),) * 3 + (1.0,)
            else:
                try:
                    value = tuple(float(component) for component in value)
                except (TypeError, ValueError) as exc:
                    raise RuntimeError(
                        f"Unsupported default value for bake source "
                        f"{source_socket.name!r}."
                    ) from exc
                if len(value) == 3:
                    value += (1.0,)
                if len(value) != 4:
                    raise RuntimeError(
                        f"Expected a scalar or color default for bake source "
                        f"{source_socket.name!r}; got {len(value)} components."
                    )
            color.default_value = value
            output_socket = None

    if output_socket is not None:
        tree.links.new(output_socket, color)
    tree.links.new(shader, surface)


def _set_active_image_node(material, image):
    if not material.use_nodes:
        material.use_nodes = True
    tree = material.node_tree
    if tree is None:
        raise RuntimeError(f"Could not create nodes for {material.name!r}.")

    image_node = tree.nodes.new("ShaderNodeTexImage")
    image_node.name = "RetroBake Temporary Bake Target"
    image_node.label = "RetroBake Temporary Bake Target"
    image_node.image = image
    image_node.interpolation = "Closest"
    for node in tree.nodes:
        node.select = False
    image_node.select = True
    tree.nodes.active = image_node


def _slot_snapshot(obj):
    if not obj.material_slots:
        raise RuntimeError(
            f"Object {obj.name!r} has no material slots for image baking."
        )
    return [(slot.link, slot.material) for slot in obj.material_slots]


def _restore_material_slots(obj, snapshots):
    for index, (link_mode, material) in enumerate(snapshots):
        slot = obj.material_slots[index]
        slot.link = link_mode
        if link_mode == "OBJECT":
            slot.material = material


def _make_temporary_materials(obj, snapshots, image, channel):
    temporary_materials = []
    try:
        for index, (_link_mode, original) in enumerate(snapshots):
            if original is None:
                temporary = bpy.data.materials.new(
                    f"RetroBake Temporary {obj.name} Slot {index + 1}"
                )
                temporary.use_nodes = True
            else:
                temporary = original.copy()
                temporary.name = f"RetroBake Temporary {original.name}"
            temporary_materials.append(temporary)

            slot = obj.material_slots[index]
            slot.link = "OBJECT"
            slot.material = temporary

            if channel in {"POINTINESS", "ROUGHNESS", "METALLIC", "ALPHA"}:
                source_socket = _source_channel_socket(temporary, channel)
                _make_emission_output(temporary, source_socket)
            _set_active_image_node(temporary, image)
        return temporary_materials
    except Exception:
        _restore_material_slots(obj, snapshots)
        for temporary in temporary_materials:
            if temporary.users == 0:
                bpy.data.materials.remove(temporary)
        raise


def _remove_temporary_materials(materials):
    for material in materials:
        if material.users == 0:
            bpy.data.materials.remove(material)


def _bake_operator_arguments(channel, margin, uv_layer):
    operator = bpy.ops.object.bake
    properties = operator.get_rna_type().properties
    arguments = {
        "type": channel[3],
        "margin": margin,
        "margin_type": "EXTEND",
        "target": "IMAGE_TEXTURES",
        "save_mode": "INTERNAL",
        "use_clear": True,
        "use_selected_to_active": False,
        "uv_layer": uv_layer,
    }

    if channel[4] in {"COLOR", "LIGHTING"}:
        arguments["pass_filter"] = (
            {"COLOR"}
            if channel[4] == "COLOR"
            else {"COLOR", "DIRECT", "INDIRECT"}
        )
    if channel[3] == "NORMAL":
        arguments["normal_space"] = "TANGENT"

    supported = {prop.identifier for prop in properties}
    missing = set(arguments) - supported
    if missing:
        raise RuntimeError(
            "This Blender build is missing required bake operator options: "
            + ", ".join(sorted(missing))
        )
    return arguments


def _configure_scene_bake(scene, margin, previous):
    render_bake = getattr(scene.render, "bake", None)
    if render_bake is None:
        return

    values = {
        "margin": margin,
        "margin_type": "EXTEND",
        "target": "IMAGE_TEXTURES",
        "save_mode": "INTERNAL",
        "use_clear": True,
        "use_selected_to_active": False,
        "normal_space": "TANGENT",
    }
    for name, value in values.items():
        if hasattr(render_bake, name):
            previous[name] = getattr(render_bake, name)
            try:
                setattr(render_bake, name, value)
            except (TypeError, ValueError, RuntimeError) as exc:
                raise RuntimeError(
                    f"Could not configure scene bake setting {name!r}: {exc}"
                ) from exc


def _save_png(image, filepath):
    image.filepath_raw = filepath
    file_format = image.bl_rna.properties.get("file_format")
    if file_format is None:
        raise RuntimeError("Blender Image.file_format is unavailable.")
    formats = {
        item.identifier for item in file_format.enum_items
    }
    if "PNG" not in formats:
        raise RuntimeError("This Blender build does not expose PNG image saving.")
    image.file_format = "PNG"
    try:
        image.save()
    except (RuntimeError, OSError, TypeError, ValueError) as exc:
        raise RuntimeError(
            f"Could not save PNG {filepath!r}: {exc}"
        ) from exc
    if not os.path.isfile(filepath):
        raise RuntimeError(f"Blender reported a save but no PNG exists at {filepath!r}.")


def _bake_one(context, obj, channel, settings, output_directory):
    uv_layers = getattr(obj.data, "uv_layers", None)
    if uv_layers is None or len(uv_layers) == 0 or uv_layers.active is None:
        raise RuntimeError(
            f"Object {obj.name!r} has no active UV map. Unwrap it before baking."
        )
    snapshots = _slot_snapshot(obj)

    filename = (
        f"{_safe_filename(obj.name)}_{channel[2]}.png"
    )
    filepath = os.path.join(output_directory, filename)
    image = _new_bake_image(
        obj,
        channel[0],
        settings.bake_resolution_x,
        settings.bake_resolution_y,
        channel[5],
    )
    temporary_materials = []
    bake_succeeded = False
    try:
        temporary_materials = _make_temporary_materials(
            obj, snapshots, image, channel[4]
        )
        args = _bake_operator_arguments(
            channel,
            settings.bake_margin,
            uv_layers.active.name,
        )
        if not bpy.ops.object.bake.poll():
            raise RuntimeError(
                f"Blender cannot bake {obj.name!r} in the current context."
            )
        result = bpy.ops.object.bake(**args)
        if "FINISHED" not in result:
            raise RuntimeError(
                f"Blender did not finish baking {channel[0]} for {obj.name!r}."
            )
        bake_succeeded = True
    except Exception:
        _log(f"ERROR: Baking {channel[0]} for {obj.name!r} failed.")
        traceback.print_exc()
        raise
    finally:
        _restore_material_slots(obj, snapshots)
        _remove_temporary_materials(temporary_materials)
        if not bake_succeeded and image.users == 0:
            bpy.data.images.remove(image)

    try:
        _save_png(image, filepath)
    except Exception:
        if image.users == 0:
            bpy.data.images.remove(image)
        raise
    _log(f"Saved {channel[0]} PNG for {obj.name!r}: {filepath}")
    return filepath


def bake_selected(context, settings):
    if context.mode != "OBJECT":
        raise RuntimeError("Switch to Object Mode before baking.")

    objects = [
        obj for obj in context.selected_objects if obj.type == "MESH"
    ]
    if not objects:
        raise RuntimeError("Select at least one mesh object to bake.")
    preview_objects = [
        obj
        for obj in objects
        if any(
            slot.material is not None
            and slot.material.get(_PREVIEW_MATERIAL_TAG)
            for slot in obj.material_slots
        )
    ]
    if preview_objects:
        names = ", ".join(repr(obj.name) for obj in preview_objects)
        raise RuntimeError(
            f"Cannot bake while a RetroBake Preview material is active on "
            f"{names}. Click Restore Source Material before baking."
        )

    channels = [channel for channel in _CHANNELS if getattr(settings, channel[1])]
    if not channels:
        raise RuntimeError("Select at least one bake channel.")

    output_directory = _resolve_output_directory(settings.bake_output_path)
    scene = context.scene
    render = scene.render
    cycles = getattr(scene, "cycles", None)
    if cycles is None or not hasattr(cycles, "samples"):
        raise RuntimeError(
            "Cycles sample settings are unavailable. Enable the Cycles render engine."
        )

    original_engine = render.engine
    original_samples = cycles.samples
    original_bake_settings = {}
    selected_state = [(obj, obj.select_get()) for obj in context.view_layer.objects]
    original_active = context.view_layer.objects.active
    paths = []

    _log(
        f"Starting bake for {len(objects)} object(s), "
        f"{len(channels)} channel(s), output={output_directory}"
    )
    try:
        render.engine = "CYCLES"
        if render.engine != "CYCLES":
            raise RuntimeError("Could not switch the scene to the Cycles render engine.")
        cycles.samples = settings.bake_samples
        _configure_scene_bake(scene, settings.bake_margin, original_bake_settings)

        for obj in objects:
            for other in context.view_layer.objects:
                other.select_set(False)
            obj.select_set(True)
            context.view_layer.objects.active = obj
            for channel in channels:
                paths.append(
                    _bake_one(context, obj, channel, settings, output_directory)
                )
    finally:
        for name, value in original_bake_settings.items():
            setattr(render.bake, name, value)
        cycles.samples = original_samples
        render.engine = original_engine
        for obj, selected in selected_state:
            if obj.name in context.view_layer.objects:
                obj.select_set(selected)
        context.view_layer.objects.active = original_active
        _log("Restored render engine, Cycles samples, bake settings, and selection.")

    _log(f"Bake complete: {len(paths)} PNG file(s).")
    return paths
