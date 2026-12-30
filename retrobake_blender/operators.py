import traceback

import bpy
from bpy.types import Operator

from .bake import bake_selected
from .export import export_selected
from .postprocess import postprocess_baked_maps
from .preview import create_preview_for_object, restore_source_material


class RETROBAKE_OT_create_preview(Operator):
    bl_idname = "retrobake.create_preview"
    bl_label = "Create Preview Variant"
    bl_description = (
        "Create a separate material copy with snapped UVs, posterization, and Bayer dithering"
    )
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        try:
            preview = create_preview_for_object(
                context.active_object,
                context.scene.retro_bake,
            )
        except Exception as exc:
            traceback.print_exc()
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}

        self.report({"INFO"}, f"Created preview material: {preview.name}")
        return {"FINISHED"}


class RETROBAKE_OT_restore_material(Operator):
    bl_idname = "retrobake.restore_material"
    bl_label = "Restore Source Material"
    bl_description = "Restore the original material assignment for this object"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        try:
            source = restore_source_material(context.active_object)
        except Exception as exc:
            traceback.print_exc()
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}

        self.report({"INFO"}, f"Restored material: {source.name}")
        return {"FINISHED"}


class RETROBAKE_OT_bake_selected(Operator):
    bl_idname = "retrobake.bake_selected"
    bl_label = "Bake Selected Objects"
    bl_description = "Bake selected channels to non-destructive PNG outputs"
    bl_options = {"REGISTER", "UNDO"}

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT" and any(
            obj.type == "MESH" for obj in context.selected_objects
        )

    def execute(self, context):
        try:
            paths = bake_selected(context, context.scene.retro_bake)
        except Exception as exc:
            traceback.print_exc()
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}

        self.report({"INFO"}, f"Baked {len(paths)} PNG file(s).")
        return {"FINISHED"}


class RETROBAKE_OT_postprocess_baked_maps(Operator):
    bl_idname = "retrobake.postprocess_baked_maps"
    bl_label = "Post-Process Baked Maps"
    bl_description = (
        "Downsample, posterize color maps, and dilate baked PNGs into a "
        "separate processed folder"
    )
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        try:
            paths = postprocess_baked_maps(context.scene.retro_bake)
        except Exception as exc:
            traceback.print_exc()
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}

        self.report({"INFO"}, f"Post-processed {len(paths)} PNG file(s).")
        return {"FINISHED"}


class RETROBAKE_OT_export_gltf(Operator):
    bl_idname = "retrobake.export_gltf"
    bl_label = "Export Retro GLB / glTF"
    bl_description = (
        "Export temporary non-destructive mesh copies with processed RetroBake textures"
    )
    bl_options = {"REGISTER"}

    @classmethod
    def poll(cls, context):
        return context.mode == "OBJECT" and any(
            obj.type == "MESH"
            for obj in (
                context.selected_objects
                if context.scene.retro_bake.export_selected_only
                else context.scene.objects
            )
        )

    def execute(self, context):
        try:
            filepath = export_selected(context, context.scene.retro_bake)
        except Exception as exc:
            traceback.print_exc()
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}

        self.report({"INFO"}, f"Exported: {filepath}")
        return {"FINISHED"}


CLASSES = (
    RETROBAKE_OT_create_preview,
    RETROBAKE_OT_restore_material,
    RETROBAKE_OT_bake_selected,
    RETROBAKE_OT_postprocess_baked_maps,
    RETROBAKE_OT_export_gltf,
)


def register():
    for cls in CLASSES:
        bpy.utils.register_class(cls)


def unregister():
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)
