# pylint: disable=invalid-name
"""Intelligent UV Mapping — trimsheet band list, SVG/JSON loader, and fitter."""

import os

import bpy

from .. import trimsheet
from ..island_extraction import IslandExtractor
from ..margins import MarginCalculator
from ..uv_executor import MinimalUVExecutor
from ..validation import ContextGuard


def _prop_no_translate(layout, data, propname, **kwargs):
    kwargs.setdefault("translate", False)
    try:
        layout.prop(data, propname, **kwargs)
    except TypeError:
        kwargs.pop("translate", None)
        layout.prop(data, propname, **kwargs)


def _label_no_translate(layout, text, **kwargs):
    kwargs.setdefault("translate", False)
    try:
        layout.label(text=text, **kwargs)
    except TypeError:
        kwargs.pop("translate", None)
        layout.label(text=text, **kwargs)


class INTELLIGENT_UV_UL_trim_bands(bpy.types.UIList):
    """UIList displaying user-defined trimsheet bands."""

    bl_idname = "INTELLIGENT_UV_UL_trim_bands"

    def draw_item(
        self,
        context,
        layout,
        data,
        item,
        icon,
        active_data,
        active_propname,
        index=0,
    ):
        del context, data, icon, active_data, active_propname, index
        if self.layout_type in {'DEFAULT', 'COMPACT'}:
            row = layout.row(align=True)
            _prop_no_translate(row, item, "name", text="", emboss=False, icon='UV_SYNC_SELECT')
            sub = row.row(align=True)
            sub.scale_x = 0.75
            _prop_no_translate(sub, item, "mode", text="", emboss=False)
        elif self.layout_type == 'GRID':
            layout.alignment = 'CENTER'
            _label_no_translate(layout, str(getattr(item, "name", "Band")), icon='UV_SYNC_SELECT')


def draw_active_trim_band(layout, settings):
    """Draws detail fields for the currently selected trimsheet band."""
    bands = getattr(settings, "trim_bands", None)
    if not bands:
        return
    idx = int(getattr(settings, "trim_active_index", 0) or 0)
    if not (0 <= idx < len(bands)):
        return
    band = bands[idx]
    col = layout.column(align=True)
    row_u = col.row(align=True)
    _prop_no_translate(row_u, band, "u0", text="U0")
    _prop_no_translate(row_u, band, "u1", text="U1")
    row_v = col.row(align=True)
    _prop_no_translate(row_v, band, "v0", text="V0")
    _prop_no_translate(row_v, band, "v1", text="V1")
    row_opt = col.row(align=True)
    _prop_no_translate(row_opt, band, "orientation", text="")
    _prop_no_translate(row_opt, band, "tag", text="")
    _prop_no_translate(col, band, "padding_px", text="Pad (px)")


class IntelligentUV_OT_AddTrimBand(bpy.types.Operator):
    """Adds a trimsheet band rectangle to the trimsheet list."""

    bl_idname = "intelligent_uv.add_trim_band"
    bl_label = "Add Trim Band"
    bl_description = "Add a new trimsheet band rectangle"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        scene = getattr(context, "scene", None)
        return bool(scene) and hasattr(scene, "intelligent_uv_settings")

    def execute(self, context):
        settings = context.scene.intelligent_uv_settings
        item = settings.trim_bands.add()
        idx = len(settings.trim_bands) - 1
        item.name = f"Band_{idx + 1}"
        v0 = max(0.0, min(0.75, 0.25 * (idx % 4)))
        v1 = min(1.0, v0 + 0.25)
        item.u0 = 0.0
        item.v0 = v0
        item.u1 = 1.0
        item.v1 = v1
        settings.trim_active_index = idx
        return {'FINISHED'}


class IntelligentUV_OT_RemoveTrimBand(bpy.types.Operator):
    """Removes the active trimsheet band from the list."""

    bl_idname = "intelligent_uv.remove_trim_band"
    bl_label = "Remove Trim Band"
    bl_description = "Remove the selected trimsheet band"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        scene = getattr(context, "scene", None)
        settings = getattr(scene, "intelligent_uv_settings", None) if scene is not None else None
        return settings is not None and len(getattr(settings, "trim_bands", ())) > 0

    def execute(self, context):
        settings = context.scene.intelligent_uv_settings
        bands = settings.trim_bands
        if len(bands) == 0:
            return {'CANCELLED'}
        idx = max(0, min(len(bands) - 1, int(settings.trim_active_index)))
        bands.remove(idx)
        settings.trim_active_index = max(0, min(idx, len(bands) - 1))
        return {'FINISHED'}


class IntelligentUV_OT_LoadTrimsheetSVG(bpy.types.Operator):
    """Loads trimsheet band rectangles from an SVG or JSON file."""

    bl_idname = "intelligent_uv.load_trimsheet_svg"
    bl_label = "Load Trim SVG/JSON"
    bl_description = "Import trimsheet band rectangles from an SVG or JSON file"
    bl_options = {'REGISTER', 'UNDO'}

    filepath: bpy.props.StringProperty(
        name="File Path",
        description="SVG or JSON trimsheet layout file",
        subtype='FILE_PATH',
        default="",
    )
    filter_glob: bpy.props.StringProperty(
        default="*.svg;*.json",
        options={'HIDDEN'},
    )
    clear_existing: bpy.props.BoolProperty(
        name="Replace Existing Bands",
        description="Clear existing trim bands before loading",
        default=True,
    )

    @classmethod
    def poll(cls, context):
        scene = getattr(context, "scene", None)
        return bool(scene) and hasattr(scene, "intelligent_uv_settings")

    def invoke(self, context, event):
        del event
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        path = str(self.filepath or "").strip()
        if not path or not os.path.isfile(path):
            self.report({'ERROR'}, f"Trimsheet file not found: '{path}'.")
            return {'CANCELLED'}

        try:
            if path.lower().endswith(".json"):
                bands = trimsheet.load_trimsheet_json(path)
            else:
                bands = trimsheet.load_trimsheet_svg(path)
        except Exception as exc:
            self.report({'ERROR'}, f"Failed to parse trimsheet '{os.path.basename(path)}': {exc}")
            return {'CANCELLED'}

        if not bands:
            self.report({'WARNING'}, f"No valid trim bands found in '{os.path.basename(path)}'.")
            return {'CANCELLED'}

        settings = context.scene.intelligent_uv_settings
        if self.clear_existing:
            settings.trim_bands.clear()

        for b in bands:
            item = settings.trim_bands.add()
            item.name = b.name
            item.u0 = b.u0
            item.v0 = b.v0
            item.u1 = b.u1
            item.v1 = b.v1
            item.orientation = b.orientation
            item.mode = b.mode
            item.padding_px = int(b.padding_px)
            item.tag = b.tag

        settings.trim_active_index = max(0, len(settings.trim_bands) - 1)
        self.report({'INFO'}, f"Loaded {len(bands)} trim band(s) from '{os.path.basename(path)}'.")
        return {'FINISHED'}


class IntelligentUV_OT_FitToTrimsheet(bpy.types.Operator):
    """Fits UV islands of the active mesh into the defined trimsheet bands."""

    bl_idname = "intelligent_uv.fit_to_trimsheet"
    bl_label = "Fit to Trimsheet"
    bl_description = "Fit UV islands of the active mesh into the defined trimsheet bands"
    bl_options = {'REGISTER', 'UNDO'}

    @classmethod
    def poll(cls, context):
        scene = getattr(context, "scene", None)
        settings = getattr(scene, "intelligent_uv_settings", None) if scene is not None else None
        obj = ContextGuard.get_context_object(context)
        return (
            settings is not None
            and len(getattr(settings, "trim_bands", ())) > 0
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
        if len(settings.trim_bands) == 0:
            self.report({'WARNING'}, "No trim bands defined.")
            return {'CANCELLED'}

        was_edit = (getattr(obj, "mode", 'OBJECT') == 'EDIT')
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
            uv_layers = getattr(obj.data, "uv_layers", None)
            if uv_layers is None or len(uv_layers) == 0:
                self.report({'ERROR'}, "No UV layer found on active mesh.")
                return {'CANCELLED'}

            target_name = str(getattr(settings, "uv_layer_name", "SmartUV") or "SmartUV")
            uv_layer = uv_layers.get(target_name) if hasattr(uv_layers, "get") else None
            if uv_layer is None:
                uv_layer = getattr(uv_layers, "active", None) or uv_layers[0]

            uv_name = uv_layer.name
            MinimalUVExecutor.set_active_uv_layer(uv_layers, uv_layer)

            island_analysis = IslandExtractor.analyze(
                obj=obj,
                settings=settings,
                uv_layer_name=uv_name,
            )
            if not island_analysis or not getattr(island_analysis, "ok", False):
                self.report({'ERROR'}, "Unable to analyze UV islands.")
                return {'CANCELLED'}

            bands = [trimsheet.TrimBand.from_obj(b) for b in settings.trim_bands]
            res_px = MarginCalculator.get_texture_resolution(settings)

            scene = getattr(context, "scene", None)
            unit_settings = getattr(scene, "unit_settings", None) if scene is not None else None
            try:
                u_scale = float(getattr(unit_settings, "scale_length", 1.0) or 1.0)
            except (TypeError, ValueError):
                u_scale = 1.0
            if u_scale <= 1e-9:
                u_scale = 1.0

            target_td = None
            if str(getattr(settings, "td_mode", "RELATIVE") or "RELATIVE").upper() == 'TARGET_PX_M':
                raw_td = float(getattr(settings, "td_target_px_m", 512.0) or 512.0)
                if str(getattr(settings, "td_unit", "PX_M") or "PX_M").upper() == 'PX_CM':
                    raw_td *= 100.0
                target_td = raw_td

            res = trimsheet.fit_islands_to_trimsheet(
                mesh=obj.data,
                uv_layer=uv_layer,
                island_analysis=island_analysis,
                bands=bands,
                resolution_px=res_px,
                target_td_px_m=target_td,
                unit_scale=u_scale,
            )
        finally:
            if was_edit:
                try:
                    with bpy.context.temp_override(object=obj, active_object=obj):
                        bpy.ops.object.mode_set(mode='EDIT')
                except Exception:
                    pass

        for msg in res.get("warnings") or ():
            self.report({'WARNING'}, str(msg))
        for msg in res.get("info") or ():
            self.report({'INFO'}, str(msg))

        return {'FINISHED'} if res.get("ok") else {'CANCELLED'}


TRIM_CLASSES = (
    INTELLIGENT_UV_UL_trim_bands,
    IntelligentUV_OT_AddTrimBand,
    IntelligentUV_OT_RemoveTrimBand,
    IntelligentUV_OT_LoadTrimsheetSVG,
    IntelligentUV_OT_FitToTrimsheet,
)
