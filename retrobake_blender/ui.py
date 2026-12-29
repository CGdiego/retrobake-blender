import bpy
from bpy.types import Panel


class VIEW3D_PT_retrobake(Panel):
    bl_label = "RetroBake"
    bl_idname = "VIEW3D_PT_retrobake"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "RetroBake"

    def draw(self, context):
        layout = self.layout
        settings = context.scene.retro_bake
        obj = context.active_object

        layout.label(text="Stage 1: viewport preview")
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
        layout.operator("retrobake.restore_material", icon="LOOP_BACK")
        layout.label(
            text="Select an Image Texture node to choose the preview source.",
            icon="INFO",
        )
        layout.label(
            text="Edit group inputs in the Shader Editor; restore to reapply settings.",
            icon="INFO",
        )


CLASSES = (VIEW3D_PT_retrobake,)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
