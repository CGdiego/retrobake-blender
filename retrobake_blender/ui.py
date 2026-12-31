import bpy
from bpy.types import Panel


class VIEW3D_PT_retrobake_preview(Panel):
    bl_label = "Viewport Preview"
    bl_idname = "VIEW3D_PT_retrobake_preview"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "RetroBake"
    bl_order = 0

    def draw(self, context):
        layout = self.layout
        settings = context.scene.retro_bake
        obj = context.active_object

        if obj is None:
            layout.label(text="Select an object to begin.", icon="INFO")
            return

        layout.prop(settings, "preview_aspect_lock")
        row = layout.row(align=True)
        row.prop(settings, "preview_resolution_x")
        row.prop(settings, "preview_resolution_y")
        layout.prop(settings, "preview_posterize_levels")
        layout.prop(settings, "preview_bayer_size")
        layout.prop(settings, "preview_dither_strength")

        layout.separator()
        layout.operator("retrobake.create_preview", icon="SHADING_TEXTURE")
        restore_row = layout.row()
        restore_row.enabled = bool(
            obj.get("retrobake_preview_slot") is not None
        )
        restore_row.operator("retrobake.restore_material", icon="LOOP_BACK")
        layout.label(
            text="Select an Image Texture node to choose the preview source.",
            icon="INFO",
        )
        layout.label(
            text="Edit group inputs in the Shader Editor; restore to reapply settings.",
            icon="INFO",
        )


class VIEW3D_PT_retrobake_baking(Panel):
    bl_label = "Cycles Baking"
    bl_idname = "VIEW3D_PT_retrobake_baking"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "RetroBake"
    bl_order = 1

    @classmethod
    def poll(cls, context):
        return context.active_object is not None

    def draw(self, context):
        layout = self.layout
        settings = context.scene.retro_bake

        layout.prop(settings, "bake_output_path")
        row = layout.row(align=True)
        row.prop(settings, "bake_resolution_x")
        row.prop(settings, "bake_resolution_y")
        row = layout.row(align=True)
        row.prop(settings, "bake_samples")
        row.prop(settings, "bake_margin")

        channels = layout.box()
        channels.label(text="Bake Channels")
        row = channels.row(align=True)
        row.prop(settings, "bake_base_color")
        row.prop(settings, "bake_ao")
        row = channels.row(align=True)
        row.prop(settings, "bake_pointiness")
        row.prop(settings, "bake_lighting")
        row = channels.row(align=True)
        row.prop(settings, "bake_emission")
        row.prop(settings, "bake_roughness")
        row = channels.row(align=True)
        row.prop(settings, "bake_metallic")
        row.prop(settings, "bake_alpha")
        channels.prop(settings, "bake_normal")
        layout.operator("retrobake.bake_selected", icon="RENDER_STILL")


class VIEW3D_PT_retrobake_postprocess(Panel):
    bl_label = "Post-Processing"
    bl_idname = "VIEW3D_PT_retrobake_postprocess"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "RetroBake"
    bl_order = 2

    def draw(self, context):
        layout = self.layout
        settings = context.scene.retro_bake

        layout.label(
            text="Blank input uses the Stage 2 output folder.",
            icon="INFO",
        )
        layout.prop(settings, "postprocess_input_path", text="Input")
        layout.prop(settings, "postprocess_output_path", text="Output")
        layout.prop(settings, "postprocess_filter", text="Filter")
        layout.prop(settings, "postprocess_dilation_pixels")
        layout.operator(
            "retrobake.postprocess_baked_maps",
            icon="IMAGE_DATA",
        )


class VIEW3D_PT_retrobake_export(Panel):
    bl_label = "Export"
    bl_idname = "VIEW3D_PT_retrobake_export"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "RetroBake"
    bl_order = 3

    def draw(self, context):
        layout = self.layout
        settings = context.scene.retro_bake

        layout.prop(settings, "export_output_path", text="Folder")
        layout.prop(settings, "export_filename", text="Name")
        layout.prop(settings, "export_format")
        layout.prop(settings, "export_apply_modifiers")
        layout.prop(settings, "export_selected_only")
        layout.prop(settings, "export_use_alpha")
        layout.operator("retrobake.export_gltf", icon="EXPORT")


CLASSES = (
    VIEW3D_PT_retrobake_preview,
    VIEW3D_PT_retrobake_baking,
    VIEW3D_PT_retrobake_postprocess,
    VIEW3D_PT_retrobake_export,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
