# pylint: disable=invalid-name
"""Intelligent UV Mapping — physical texel density operators (Get/Set TD)."""

import math

import bmesh
import bpy

from .. import texel_density
from ..island_extraction import IslandExtractor
from ..margins import MarginCalculator
from ..uv_executor import MinimalUVExecutor
from ..validation import ContextGuard


def _resolve_uv_layer(mesh, settings):
    """Returns the target UV layer on `mesh` if present, else active or first."""
    uv_layers = getattr(mesh, "uv_layers", None)
    if uv_layers is None or len(uv_layers) == 0:
        return None
    target_name = str(getattr(settings, "uv_layer_name", "SmartUV") or "SmartUV")
    layer = uv_layers.get(target_name) if hasattr(uv_layers, "get") else None
    if layer is not None:
        return layer
    active = getattr(uv_layers, "active", None)
    if active is not None:
        return active
    return uv_layers[0]


def _selected_faces_in_edit_mode(obj):
    """Returns selected face indices from Edit Mode BMesh, or None if all/none."""
    mesh = getattr(obj, "data", None)
    if mesh is None or getattr(obj, "mode", 'OBJECT') != 'EDIT':
        return None
    try:
        bm = bmesh.from_edit_mesh(mesh)
        bm.faces.ensure_lookup_table()
        selected = [f.index for f in bm.faces if f.select]
        if selected and len(selected) < len(bm.faces):
            return selected
    except Exception:
        pass
    return None


def _unit_scale(context):
    scene = getattr(context, "scene", None)
    unit_settings = getattr(scene, "unit_settings", None) if scene is not None else None
    try:
        scale = float(getattr(unit_settings, "scale_length", 1.0) or 1.0)
    except (TypeError, ValueError):
        scale = 1.0
    return scale if scale > 1e-9 else 1.0


class IntelligentUV_OT_GetTexelDensity(bpy.types.Operator):
    """Samples the physical texel density of the active mesh or selected faces."""

    bl_idname = "intelligent_uv.get_texel_density"
    bl_label = "Get TD"
    bl_description = (
        "Measure the area-weighted texel density of the active mesh (or "
        "selected faces in Edit Mode) and store it in Target Texel Density"
    )
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        scene = getattr(context, "scene", None)
        settings = getattr(scene, "intelligent_uv_settings", None) if scene is not None else None
        obj = ContextGuard.get_context_object(context)
        return (
            settings is not None
            and obj is not None
            and getattr(obj, "type", None) == 'MESH'
            and getattr(obj, "data", None) is not None
            and len(getattr(obj.data, "polygons", ())) > 0
        )

    def execute(self, context):
        obj = ContextGuard.get_context_object(context)
        if obj is None or getattr(obj, "type", None) != 'MESH' or obj.data is None:
            self.report({'ERROR'}, "Select a mesh object first.")
            return {'CANCELLED'}

        settings = context.scene.intelligent_uv_settings
        was_edit = (getattr(obj, "mode", 'OBJECT') == 'EDIT')
        selected_faces = _selected_faces_in_edit_mode(obj) if was_edit else None

        if was_edit:
            if hasattr(obj, "update_from_editmode"):
                try:
                    obj.update_from_editmode()
                except Exception:
                    pass
            try:
                with bpy.context.temp_override(object=obj, active_object=obj):
                    bpy.ops.object.mode_set(mode='OBJECT')
            except Exception as exc:
                self.report({'ERROR'}, f"Unable to switch to Object Mode: {exc}")
                return {'CANCELLED'}

        try:
            uv_layer = _resolve_uv_layer(obj.data, settings)
            if uv_layer is None:
                self.report({'WARNING'}, "No UV layer found on active mesh.")
                return {'CANCELLED'}

            res_px = MarginCalculator.get_texture_resolution(settings)
            unit = str(getattr(settings, "td_unit", "PX_M") or "PX_M").upper()
            u_scale = _unit_scale(context)

            td = texel_density.measure_texel_density_px_m(
                obj,
                uv_layer,
                selected_faces,
                res_px,
                unit_scale=u_scale,
                unit=unit,
            )
        finally:
            if was_edit:
                try:
                    with bpy.context.temp_override(object=obj, active_object=obj):
                        bpy.ops.object.mode_set(mode='EDIT')
                except Exception:
                    pass

        if not math.isfinite(td) or td <= 0.0:
            self.report(
                {'WARNING'},
                "Measured texel density is 0 (missing or collapsed UVs).",
            )
            return {'CANCELLED'}

        settings.td_target_px_m = float(max(1.0, min(65536.0, td)))
        unit_label = "px/cm" if unit == 'PX_CM' else "px/m"
        self.report(
            {'INFO'},
            f"Sampled texel density: {td:.1f} {unit_label} @ {res_px}px ({uv_layer.name}).",
        )
        return {'FINISHED'}


class IntelligentUV_OT_SetTexelDensity(bpy.types.Operator):
    """Scales UV islands to Target Texel Density (px/m or px/cm)."""

    bl_idname = "intelligent_uv.set_texel_density"
    bl_label = "Set TD"
    bl_description = (
        "Scale selected UV islands (or all islands in Object Mode) to match "
        "Target Texel Density"
    )
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        scene = getattr(context, "scene", None)
        settings = getattr(scene, "intelligent_uv_settings", None) if scene is not None else None
        obj = ContextGuard.get_context_object(context)
        return (
            settings is not None
            and obj is not None
            and getattr(obj, "type", None) == 'MESH'
            and getattr(obj, "data", None) is not None
            and len(getattr(obj.data, "polygons", ())) > 0
        )

    def execute(self, context):
        obj = ContextGuard.get_context_object(context)
        if obj is None or getattr(obj, "type", None) != 'MESH' or obj.data is None:
            self.report({'ERROR'}, "Select a mesh object first.")
            return {'CANCELLED'}

        settings = context.scene.intelligent_uv_settings
        was_edit = (getattr(obj, "mode", 'OBJECT') == 'EDIT')
        selected_faces = _selected_faces_in_edit_mode(obj) if was_edit else None

        if was_edit:
            if hasattr(obj, "update_from_editmode"):
                try:
                    obj.update_from_editmode()
                except Exception:
                    pass
            try:
                with bpy.context.temp_override(object=obj, active_object=obj):
                    bpy.ops.object.mode_set(mode='OBJECT')
            except Exception as exc:
                self.report({'ERROR'}, f"Unable to switch to Object Mode: {exc}")
                return {'CANCELLED'}

        try:
            uv_layer = _resolve_uv_layer(obj.data, settings)
            if uv_layer is None:
                self.report({'ERROR'}, "No UV layer found on active mesh.")
                return {'CANCELLED'}

            uv_name = uv_layer.name
            MinimalUVExecutor.set_active_uv_layer(obj.data.uv_layers, uv_layer)

            island_analysis = IslandExtractor.analyze(
                obj=obj,
                settings=settings,
                uv_layer_name=uv_name,
            )
            if not island_analysis or not getattr(island_analysis, "ok", False):
                self.report({'ERROR'}, "Unable to analyze UV islands.")
                return {'CANCELLED'}

            island_ids = None
            if selected_faces:
                face_map = getattr(island_analysis, "face_island_id", None) or {}
                picked = {face_map[f] for f in selected_faces if f in face_map}
                if picked:
                    island_ids = picked

            res_px = MarginCalculator.get_texture_resolution(settings)
            unit = str(getattr(settings, "td_unit", "PX_M") or "PX_M").upper()
            target_td = float(getattr(settings, "td_target_px_m", 512.0) or 512.0)
            target_cov = float(getattr(settings, "target_coverage", 0.95) or 0.95)
            allow_overflow = bool(getattr(settings, "allow_udim_overflow", False))

            res = texel_density.apply_target_td_px_m(
                obj=obj,
                island_analysis=island_analysis,
                target_td=target_td,
                resolution_px=res_px,
                unit_scale=_unit_scale(context),
                unit=unit,
                uv_layer_name=uv_name,
                target_coverage=target_cov,
                allow_udim_overflow=allow_overflow,
                island_ids=island_ids,
            )
        finally:
            if was_edit:
                try:
                    with bpy.context.temp_override(object=obj, active_object=obj):
                        bpy.ops.object.mode_set(mode='EDIT')
                except Exception:
                    pass

        ok = bool(res.get("ok"))
        overflow = float(res.get("overflow_ratio", 0.0) or 0.0) > 1.0 and not bool(
            getattr(settings, "allow_udim_overflow", False)
        )
        level = {'ERROR'} if not ok else ({'WARNING'} if overflow else {'INFO'})
        self.report(level, res.get("message", "Texel density updated."))
        return {'FINISHED'} if ok else {'CANCELLED'}


TEXEL_CLASSES = (
    IntelligentUV_OT_GetTexelDensity,
    IntelligentUV_OT_SetTexelDensity,
)
