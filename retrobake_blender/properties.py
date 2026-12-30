import bpy
from bpy.props import (
    BoolProperty,
    EnumProperty,
    FloatProperty,
    IntProperty,
    PointerProperty,
    StringProperty,
)
from bpy.types import PropertyGroup


_RESOLUTION_UPDATE_GUARD = set()


def _update_resolution(settings, changed_axis):
    if not settings.preview_aspect_lock:
        return

    pointer = settings.as_pointer()
    if pointer in _RESOLUTION_UPDATE_GUARD:
        return

    _RESOLUTION_UPDATE_GUARD.add(pointer)
    try:
        aspect = max(settings.preview_aspect_ratio, 0.0001)
        if changed_axis == "x":
            settings.preview_resolution_y = max(
                1, round(settings.preview_resolution_x / aspect)
            )
        else:
            settings.preview_resolution_x = max(
                1, round(settings.preview_resolution_y * aspect)
            )
    finally:
        _RESOLUTION_UPDATE_GUARD.remove(pointer)


def _update_resolution_x(settings, _context):
    _update_resolution(settings, "x")


def _update_resolution_y(settings, _context):
    _update_resolution(settings, "y")


def _capture_aspect_ratio(settings, _context):
    if settings.preview_aspect_lock:
        settings.preview_aspect_ratio = (
            settings.preview_resolution_x / max(settings.preview_resolution_y, 1)
        )


class RetroBakeSettings(PropertyGroup):
    bake_output_path: StringProperty(
        name="Output Folder",
        description="Folder for lossless PNG bake outputs; // paths are relative to the saved blend file",
        default="//retro_output/",
        subtype="DIR_PATH",
        options={"PATH_SUPPORTS_BLEND_RELATIVE"},
    )
    bake_resolution_x: IntProperty(
        name="Bake Width",
        description="Horizontal resolution of baked images",
        default=256,
        min=4,
        max=16384,
    )
    bake_resolution_y: IntProperty(
        name="Bake Height",
        description="Vertical resolution of baked images",
        default=256,
        min=4,
        max=16384,
    )
    bake_samples: IntProperty(
        name="Cycles Samples",
        description="Temporary Cycles sample count used for this bake",
        default=16,
        min=1,
        max=4096,
    )
    bake_margin: IntProperty(
        name="UV Margin",
        description="Pixels to extend baked results beyond UV islands",
        default=16,
        min=0,
        max=32767,
    )
    bake_base_color: BoolProperty(name="Base Color", default=True)
    bake_ao: BoolProperty(name="Ambient Occlusion", default=True)
    bake_pointiness: BoolProperty(name="Pointiness", default=False)
    bake_lighting: BoolProperty(name="Baked Lighting", default=False)
    bake_emission: BoolProperty(name="Emission", default=False)
    bake_roughness: BoolProperty(name="Roughness", default=False)
    bake_metallic: BoolProperty(name="Metallic", default=False)
    bake_alpha: BoolProperty(name="Alpha", default=False)
    bake_normal: BoolProperty(name="Normal", default=False)
    postprocess_filter: EnumProperty(
        name="Downsample Filter",
        description="Sampling method used to resize baked maps",
        items=(
            ("NEAREST", "Nearest", "Use the nearest source texel"),
            ("AREA", "Area / Box", "Average source texels covered by each output pixel"),
        ),
        default="AREA",
    )
    postprocess_dilation_pixels: IntProperty(
        name="Dilation Pixels",
        description="Expand island colors into transparent gutters after downsampling",
        default=2,
        min=0,
        max=256,
    )
    postprocess_input_path: StringProperty(
        name="Input Folder Override",
        description="Optional source folder; blank uses the Stage 2 output folder",
        default="",
        subtype="DIR_PATH",
        options={"PATH_SUPPORTS_BLEND_RELATIVE"},
    )
    postprocess_output_path: StringProperty(
        name="Output Folder Override",
        description="Optional processed output folder; blank creates processed/ inside the input folder",
        default="",
        subtype="DIR_PATH",
        options={"PATH_SUPPORTS_BLEND_RELATIVE"},
    )
    export_output_path: StringProperty(
        name="Export Folder",
        description="Folder for the exported glTF or GLB file",
        default="//retro_output/export/",
        subtype="DIR_PATH",
        options={"PATH_SUPPORTS_BLEND_RELATIVE"},
    )
    export_filename: StringProperty(
        name="Export Name",
        description="File name without the .glb or .gltf extension",
        default="RetroBake_Export",
    )
    export_format: EnumProperty(
        name="Format",
        description="Choose a binary GLB or separate glTF, binary, and texture files",
        items=(
            ("GLB", "GLB", "Single binary file with textures packed inside"),
            (
                "GLTF_SEPARATE",
                "glTF Separate",
                "JSON glTF with separate binary and texture files",
            ),
        ),
        default="GLB",
    )
    export_apply_modifiers: BoolProperty(
        name="Apply Modifiers",
        description="Apply mesh modifiers during export; shape keys may not be preserved",
        default=False,
    )
    export_selected_only: BoolProperty(
        name="Selected Objects Only",
        description="Export selected mesh objects only; when off, export all scene meshes",
        default=True,
    )
    export_use_alpha: BoolProperty(
        name="Use Alpha Map",
        description="Connect the baked Alpha map; leave off for opaque props",
        default=False,
    )

    preview_resolution_x: IntProperty(
        name="Pixel Width",
        description="Horizontal cells in the snapped UV preview grid",
        default=64,
        min=1,
        max=16384,
        update=_update_resolution_x,
    )
    preview_resolution_y: IntProperty(
        name="Pixel Height",
        description="Vertical cells in the snapped UV preview grid",
        default=64,
        min=1,
        max=16384,
        update=_update_resolution_y,
    )
    preview_aspect_lock: BoolProperty(
        name="Lock Aspect Ratio",
        description="Keep the current width-to-height ratio when editing either grid dimension",
        default=False,
        update=_capture_aspect_ratio,
    )
    preview_aspect_ratio: FloatProperty(
        name="Stored Preview Aspect Ratio",
        default=1.0,
        min=0.00001,
        options={"HIDDEN"},
    )
    preview_posterize_levels: IntProperty(
        name="Posterize Levels",
        description="Number of quantization levels per RGB channel",
        default=8,
        min=2,
        max=256,
    )
    preview_bayer_size: EnumProperty(
        name="Bayer Pattern",
        description="Ordered dithering matrix size, aligned to the snapped pixel grid",
        items=(
            ("2", "2 x 2", "Use a 2 by 2 Bayer matrix"),
            ("4", "4 x 4", "Use a 4 by 4 Bayer matrix"),
            ("8", "8 x 8", "Use an 8 by 8 Bayer matrix"),
        ),
        default="4",
    )
    preview_dither_strength: FloatProperty(
        name="Dither Strength",
        description="Blend from neutral rounding to the selected ordered Bayer matrix",
        default=0.65,
        min=0.0,
        max=1.0,
        subtype="FACTOR",
    )


CLASSES = (RetroBakeSettings,)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    bpy.types.Scene.retro_bake = PointerProperty(type=RetroBakeSettings)


def unregister():
    del bpy.types.Scene.retro_bake
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
