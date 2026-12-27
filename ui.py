# pylint: disable=invalid-name
"""
Intelligent UV Mapping — UI PANEL

Sidebar panel.
"""

import os

import bpy

from . import api as _api
from . import capabilities
from . import preview as _preview

from .operators import (
    IntelligentUV_OT_ApplyPreview,
    IntelligentUV_OT_Check,
    IntelligentUV_OT_DiscardPreview,
    IntelligentUV_OT_Preview,
    IntelligentUV_OT_Diagnose,
    IntelligentUV_OT_GetTexelDensity,
    IntelligentUV_OT_ResetState,
    IntelligentUV_OT_MarkSeams,
    IntelligentUV_OT_Run,
    IntelligentUV_OT_SetTexelDensity,
    IntelligentUV_OT_ToggleChecker,
    IntelligentUV_OT_ToggleStretchMap,
    IntelligentUV_OT_AddTrimBand,
    IntelligentUV_OT_RemoveTrimBand,
    IntelligentUV_OT_LoadTrimsheetSVG,
    IntelligentUV_OT_FitToTrimsheet,
    draw_active_trim_band,
)
from .manual_io import (
    IntelligentUV_OT_ExportFBX,
    IntelligentUV_OT_ImportFBX,
    IntelligentUV_OT_ImportLast,
    last_import_candidate,
)
from .presets import (
    IntelligentUV_MT_Presets,
    IntelligentUV_OT_DeletePreset,
    IntelligentUV_OT_SavePreset,
)


# =============================================================================
# 14. UI PANEL
# =============================================================================

class _EnglishLayout:
    """Layout proxy that keeps labels untranslated.

    Almost every label in this panel is a technical term (VSA, UDIM, cone
    angle, texel density): translating them renames the controls and the
    docs stop matching what the user reads on screen. The proxy forwards
    everything to the real layout and only adds ``translate=False`` to the
    string-carrying calls, so call sites stay plain ``row.operator(...)``.
    """

    __slots__ = ("_layout",)

    def __init__(self, layout):
        object.__setattr__(self, "_layout", layout)

    def __getattr__(self, name):
        return getattr(self._layout, name)

    def __setattr__(self, name, value):
        setattr(self._layout, name, value)

    def _child(self, name, *args, **kwargs):
        method = getattr(self._layout, name)
        return _EnglishLayout(method(*args, **kwargs))

    def _text(self, name, *args, **kwargs):
        kwargs.setdefault("translate", False)
        method = getattr(self._layout, name)
        try:
            return method(*args, **kwargs)
        except TypeError:
            # Older layouts may lack the `translate` keyword.
            kwargs.pop("translate", None)
            return method(*args, **kwargs)

    def row(self, *args, **kwargs):
        return self._child("row", *args, **kwargs)

    def column(self, *args, **kwargs):
        return self._child("column", *args, **kwargs)

    def box(self, *args, **kwargs):
        return self._child("box", *args, **kwargs)

    def split(self, *args, **kwargs):
        return self._child("split", *args, **kwargs)

    def grid_flow(self, *args, **kwargs):
        return self._child("grid_flow", *args, **kwargs)

    def column_flow(self, *args, **kwargs):
        return self._child("column_flow", *args, **kwargs)

    def menu_pie(self, *args, **kwargs):
        return self._child("menu_pie", *args, **kwargs)

    def label(self, *args, **kwargs):
        return self._text("label", *args, **kwargs)

    def prop(self, *args, **kwargs):
        if (
            "text" not in kwargs
            and not kwargs.get("icon_only", False)
            and len(args) >= 2
        ):
            try:
                kwargs["text"] = args[0].bl_rna.properties[args[1]].name
            except Exception:
                pass
        return self._text("prop", *args, **kwargs)

    def operator(self, *args, **kwargs):
        return self._text("operator", *args, **kwargs)

    def menu(self, *args, **kwargs):
        return self._text("menu", *args, **kwargs)

    def prop_enum(self, *args, **kwargs):
        return self._text("prop_enum", *args, **kwargs)

    def prop_menu_enum(self, *args, **kwargs):
        return self._text("prop_menu_enum", *args, **kwargs)

    def props_enum(self, *args, **kwargs):
        return self._text("props_enum", *args, **kwargs)

    def prop_search(self, *args, **kwargs):
        return self._text("prop_search", *args, **kwargs)

    def operator_menu_enum(self, *args, **kwargs):
        return self._text("operator_menu_enum", *args, **kwargs)

    def popover(self, *args, **kwargs):
        return self._text("popover", *args, **kwargs)


_QUICK_GUIDE_LINES = (
    "Check Mesh - validates the mesh before anything is unwrapped.",
    "Unwrap / Preview - full run on the scene, or a dry run on the mesh.",
    "RizomUV Auto - batch hand-off, waits for the islands to come back.",
    "RizomUV Live Link - keeps the session open and syncs both ways.",
    "RizomUV Lua Script - drives RizomUV headless, no GUI needed.",
)

_LICENSE_LINES = (
    "Free software released under the GNU GPL v3.0 or later.",
    "You are free to use, study, share, and modify it.",
    "No warranty: use it at your own risk.",
)


class IntelligentUV_OT_ShowInfo(bpy.types.Operator):
    """Popup with author, license, and documentation links."""

    bl_idname = "intelligent_uv.show_info"
    bl_label = "License & Credits"
    bl_description = "Show add-on author, license, and documentation links"
    bl_options = {'INTERNAL'}

    def invoke(self, context, event):
        return context.window_manager.invoke_popup(self, width=520)

    def execute(self, context):
        return {'FINISHED'}

    def draw(self, context):
        from pathlib import Path

        layout = _EnglishLayout(self.layout)

        try:
            from . import bl_info as _bl_info
            version = ".".join(str(n) for n in _bl_info.get("version", ()))
        except Exception:
            version = "?"

        layout.label(text=f"Intelligent UV Mapping v{version}", icon='UV')
        layout.label(text="Author: Pierfrancesco Diodato", icon='USER')

        row = layout.row(align=True)
        row.operator(
            "wm.url_open", text="GitHub Repository", icon='URL',
        ).url = "https://github.com/PieroFra/intelligent_uv"
        row.operator(
            "wm.url_open", text="Full GPL-3.0 License", icon='URL',
        ).url = "https://www.gnu.org/licenses/gpl-3.0.html"

        box = layout.box()
        box.label(text="Quick Guide", icon='TEXT')
        for line in _QUICK_GUIDE_LINES:
            box.label(text=line)

        box = layout.box()
        box.label(text="License: GPL-3.0-or-later", icon='INFO')
        for line in _LICENSE_LINES:
            box.label(text=line)

        root = Path(__file__).resolve().parent
        local = layout.row(align=True)
        for fname in ("README.md", "CHANGELOG.md", "LICENSE"):
            path = root.joinpath(fname)
            if path.is_file():
                local.operator(
                    "wm.url_open", text=fname, icon='FILEBROWSER',
                ).url = path.as_uri()


class VIEW3D_PT_IntelligentUV(bpy.types.Panel):
    """Main panel in the 3D View N sidebar."""

    bl_idname = "VIEW3D_PT_intelligent_uv"
    bl_label = "Intelligent UV"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "Intelligent UV"

    @classmethod
    def poll(cls, context):
        scene = getattr(context, "scene", None)
        return bool(scene) and hasattr(scene, "intelligent_uv_settings")

    def draw(self, context):
        layout = _EnglishLayout(self.layout)
        settings = context.scene.intelligent_uv_settings

        try:
            from . import bl_info as _bl_info
            version = ".".join(str(n) for n in _bl_info.get("version", ()))
        except Exception:
            version = "?"

        # Presets first and the Run button right under them: on most assets
        # that is the entire interaction, and burying it under thirty tuning
        # controls is what makes a tool feel like it needs a manual.
        row = layout.row(align=True)
        row.menu(
            IntelligentUV_MT_Presets.bl_idname,
            text=settings.active_preset_name or "Preset",
            icon='PRESET',
        )
        row.operator(IntelligentUV_OT_SavePreset.bl_idname, text="", icon='ADD')
        if settings.active_preset_name:
            row.operator(
                IntelligentUV_OT_DeletePreset.bl_idname, text="", icon='REMOVE'
            ).preset_name = settings.active_preset_name

        pending_objs = []
        seen_meshes = set()
        candidates = []
        obj = getattr(context, "active_object", None)
        if obj is not None:
            candidates.append(obj)
        for sel in (getattr(context, "selected_objects", None) or ()):
            if sel is not None:
                candidates.append(sel)
        vl = getattr(context, "view_layer", None)
        vl_objs = getattr(vl, "objects", None) if vl is not None else None
        if vl_objs is not None:
            try:
                for item in vl_objs:
                    if item is not None:
                        candidates.append(item)
            except Exception:
                pass
        for item in candidates:
            try:
                if getattr(item, "type", None) != 'MESH' or item.data is None:
                    continue
                ptr = item.data.as_pointer() if hasattr(item.data, "as_pointer") else id(item.data)
            except Exception:
                continue
            if ptr in seen_meshes:
                continue
            seen_meshes.add(ptr)
            if _preview.has_pending(item.data):
                pending_objs.append(item)

        if pending_objs:
            # While a preview is waiting, deciding on it is the only sensible
            # next action, so nothing else competes for attention.
            box_pending = layout.box()
            box_pending.alert = True
            if len(pending_objs) == 1:
                pending_text = f"Preview waiting: {pending_objs[0].name}"
            else:
                pending_text = f"Preview waiting ({len(pending_objs)} meshes)"
            box_pending.label(text=pending_text, icon='INFO')
            row = box_pending.row(align=True)
            row.scale_y = 1.4
            row.operator(
                IntelligentUV_OT_ApplyPreview.bl_idname, text="Apply",
                icon='CHECKMARK',
            )
            row.operator(
                IntelligentUV_OT_DiscardPreview.bl_idname, text="Discard",
                icon='CANCEL',
            )
        else:
            col = layout.column(align=True)
            col.scale_y = 1.4
            col.operator(IntelligentUV_OT_Run.bl_idname, text="Unwrap", icon='UV')
            col.scale_y = 1.0
            col.operator(
                IntelligentUV_OT_Preview.bl_idname, text="Preview", icon='HIDE_OFF'
            )

        row = layout.row(align=True)
        row.operator(IntelligentUV_OT_Check.bl_idname, icon='CHECKMARK')
        row.prop(settings, "dry_run", toggle=True, icon='HIDE_OFF')

        summary = _api.LAST_RUN_SUMMARY
        if summary and summary.get("object"):
            box_last = layout.box()
            ov = int(summary.get("overlaps", 0) or 0)
            flipped = int(summary.get("flipped", 0) or 0)
            cov = summary.get("coverage")
            tiles = int(summary.get("tiles", 1) or 1)
            cov_txt = f"{cov * 100.0:.1f}%" if cov is not None else "n/a"
            if tiles > 1 and cov is not None:
                cov_txt += f" ({tiles} tiles)"
            icon_last = 'ERROR' if (ov > 0 or flipped > 0) else 'CHECKMARK'
            box_last.label(
                text=f"Last: {summary['object']} [{summary.get('uv_layer', 'SmartUV')}]",
                icon=icon_last,
            )
            last_line = (
                f"{summary.get('islands', 0)} islands · {cov_txt} fill · {ov} overlaps"
            )
            if flipped > 0:
                last_line += f" · {flipped} flipped"
            box_last.label(text=last_line)

        if IntelligentUV_OT_Run._busy:
            warn = layout.row()
            warn.alert = True
            warn.operator(IntelligentUV_OT_ResetState.bl_idname, icon='LOOP_BACK')

        if settings.dry_run:
            info = layout.row()
            info.alert = True
            info.label(text="Dry Run: nothing will be written", icon='INFO')

        # The three controls that actually change the result on most meshes.
        box = layout.box()
        box.label(text="Layout", icon='UV')
        col = box.column(align=True)
        col.prop(settings, "texture_resolution_mode", text="Tex Size")
        if settings.texture_resolution_mode == 'CUSTOM':
            col.prop(settings, "custom_texture_resolution", text="Pixels")

        if settings.seam_method in ('VSA', 'HYBRID_HS'):
            col.prop(settings, "vsa_target_clusters", text="Target Islands")
            sub = col.row()
            sub.enabled = settings.vsa_target_clusters == 0
            sub.prop(settings, "vsa_max_angle_deviation", text="Detail")
        else:
            col.prop(settings, "curvature_threshold", text="Detail")

        col.prop(settings, "unwrap_method", text="Unwrap")
        if settings.unwrap_method in {'AUTO', 'MINIMUM_STRETCH'}:
            col.prop(settings, "unwrap_no_flip")
            col.prop(settings, "slim_iterations", text="SLIM Steps")

        col.prop(settings, "process_selected", text="All Selected Objects")

        # RizomUV round trip: export, work by hand, import.
        box_io = layout.box()
        box_io.label(text="External Editor", icon='FILE_REFRESH')
        col = box_io.column(align=True)
        col.prop(settings, "rizomuv_path", text="")
        row = col.row(align=True)
        row.scale_y = 1.2
        row.operator(
            IntelligentUV_OT_ExportFBX.bl_idname, text="Export & Open",
            icon='EXPORT',
        )
        pending = last_import_candidate(settings)
        sub = row.row(align=True)
        sub.enabled = bool(pending)
        sub.operator(
            IntelligentUV_OT_ImportLast.bl_idname, text="Import", icon='IMPORT'
        )
        if pending:
            col.label(text=os.path.basename(pending), icon='FILE_TICK')
        col.operator(
            IntelligentUV_OT_ImportFBX.bl_idname, text="Import from...",
            icon='FILEBROWSER',
        )

        layout.separator()
        row = layout.row()
        row.operator(
            IntelligentUV_OT_ShowInfo.bl_idname,
            text="License & Credits", icon='INFO',
        )
        sub = row.row()
        sub.alignment = 'RIGHT'
        sub.label(text=f"v{version}")

        layout.prop(
            settings, "show_advanced",
            icon='TRIA_DOWN' if settings.show_advanced else 'TRIA_RIGHT',
            emboss=False,
        )

        if settings.show_advanced:
            self._draw_advanced(layout, settings)

    def _draw_advanced(self, layout, settings):
        """Everything that has a sensible default and rarely needs changing."""
        box = layout.box()
        box.label(text="Seams", icon='EDGESEL')
        col = box.column(align=True)
        col.prop(settings, "seam_method", text="Method")

        if settings.seam_method in ('VSA', 'HYBRID_HS'):
            col.prop(settings, "auto_parameters")
            sub = col.column(align=True)
            sub.enabled = not settings.auto_parameters
            sub.prop(settings, "vsa_iterations", text="Refine")
            sub.prop(settings, "vsa_smooth_passes", text="Smooth Borders")
            sub.prop(settings, "vsa_crease_weight", text="Hide in Creases")
            sub.prop(settings, "vsa_min_cluster_faces", text="Min Faces")
            col.prop(settings, "vsa_area_weighted")
            col.prop(settings, "vsa_resolve_topology")
            col.prop(settings, "vsa_merge_clusters")
            col.prop(settings, "hard_surface_tubular")
        else:
            col.prop(settings, "auto_curvature_threshold")
            col.prop(settings, "concave_seam_bias", text="Prefer Concave")
            col.prop(settings, "split_non_developable")
            if settings.split_non_developable:
                col.prop(settings, "split_max_cone_angle", text="Wrap Limit")
            col.prop(settings, "merge_islands")
            if settings.merge_islands:
                col.prop(settings, "merge_max_cone_angle", text="Flatness")
                col.prop(settings, "absorb_micro_islands")
                col.prop(settings, "minimum_island_face_count", text="Min Faces")
            col.prop(settings, "auto_seam_margin")
            if not settings.auto_seam_margin:
                col.prop(settings, "min_seam_edge_length", text="Min Edge Length")

        col.separator()
        col.prop(settings, "respect_sharp_edges")
        col.prop(settings, "symmetrize_seams")
        if settings.symmetrize_seams:
            col.prop(settings, "symmetry_min_coverage", text="Threshold")
        col.prop(settings, "preserve_existing_seams")
        col.prop(settings, "separate_by_material")
        col.prop(settings, "prune_dangling_seams")

        box = layout.box()
        box.label(text="Result", icon='CHECKMARK')
        col = box.column(align=True)
        col.prop(settings, "run_preflight")
        if settings.run_preflight:
            col.prop(settings, "stop_on_blockers")
        col.prop(settings, "recover_failed_islands")
        if settings.recover_failed_islands:
            row = col.row(align=True)
            row.prop(settings, "recovery_rounds", text="Rounds")
            row.prop(settings, "recovery_tolerance", text="Tolerance")
        col.prop(settings, "minimize_stretch")
        if settings.minimize_stretch:
            col.prop(settings, "minimize_stretch_iterations", text="Iterations")
        # Both rewrite the UVs after unwrapping (operators/native.py) and both
        # default to True, so without a field there is no way to turn them off.
        col.prop(settings, "distortion_relief_cuts", text="Relief Cuts")
        col.prop(settings, "straighten_quad_strips", text="Straighten Strips")
        if settings.straighten_quad_strips:
            col.prop(settings, "straighten_mode", text="Strip Mode")
        col.prop(settings, "use_subsurf_data")
        col.prop(settings, "texture_sets")
        col.prop(settings, "use_udim")
        if settings.use_udim:
            col.prop(settings, "udim_max_tiles", text="Max Tiles")
            col.prop(settings, "udim_auto_spill")
            col.prop(settings, "udim_material_rules", text="Tile Rules")
        col.prop(settings, "orient_islands")
        if settings.orient_islands:
            col.prop(settings, "orient_mode", text="Orient To")
        col.prop(settings, "pack_engine", text="Pack Engine")
        if settings.pack_engine != 'BLENDER':
            col.prop(settings, "pack_grid_size", text="Pack Grid")
        col.prop(settings, "pack_rotation_mode", text="Pack Rotate")
        col.prop(settings, "respect_pinned_uvs")
        col.prop(settings, "stack_duplicates")
        col.prop(settings, "normalize_texel_density")
        col.prop(settings, "td_mode", text="TD Mode")
        if settings.td_mode == 'TARGET_PX_M':
            row_td = col.row(align=True)
            row_td.prop(settings, "td_target_px_m", text="Target TD")
            row_td.prop(settings, "td_unit", text="")
            row_td_ops = col.row(align=True)
            row_td_ops.operator(
                IntelligentUV_OT_GetTexelDensity.bl_idname,
                text="Get TD", icon='EYEDROPPER',
            )
            row_td_ops.operator(
                IntelligentUV_OT_SetTexelDensity.bl_idname,
                text="Set TD", icon='CHECKMARK',
            )
            col.prop(settings, "allow_udim_overflow")
        col.prop(settings, "linked_td_policy", text="Linked TD")
        col.prop(settings, "auto_island_margin")
        if not settings.auto_island_margin:
            col.prop(settings, "island_margin", text="Margin")
        col.prop(settings, "target_coverage", text="Coverage")
        col.prop(settings, "uv_layer_choice", text="Target UV")
        col.prop(settings, "uv_layer_mode", text="Mode")
        col.prop(settings, "uv_layer_name", text="UV Layer")
        col.prop(settings, "backup_uv_layer")
        ctx = getattr(bpy, "context", None)
        active_obj = getattr(ctx, "active_object", None) if ctx is not None else None
        try:
            is_mesh = active_obj is not None and getattr(active_obj, "type", None) == 'MESH'
            active_mesh = getattr(active_obj, "data", None) if is_mesh else None
        except ReferenceError:
            active_mesh = None
        if active_mesh is not None:
            from .uv_executor import MinimalUVExecutor
            resolved_name, will_create = MinimalUVExecutor.resolve_target_uv_layer(
                active_mesh, settings
            )
            uv_count = len(getattr(active_mesh, "uv_layers", ()) or ())
            uv_layers_coll = getattr(active_mesh, "uv_layers", None)
            bkp_exists = (
                uv_layers_coll is not None
                and hasattr(uv_layers_coll, "get")
                and uv_layers_coll.get(f"{resolved_name}_backup") is not None
            )
            needs_slot = will_create or (
                bool(settings.backup_uv_layer) and not bkp_exists
            )
            if will_create:
                target_label = f"Target: create '{resolved_name}'"
            else:
                bkp_note = "backup" if settings.backup_uv_layer else "no backup"
                target_label = f"Target: overwrite '{resolved_name}' ({bkp_note})"
            col.label(text=target_label, icon='GROUP_UVS')
            if uv_count >= 8 and needs_slot:
                warn_uv = col.row()
                warn_uv.alert = True
                warn_uv.label(text="8/8 UV layers full: free a slot first", icon='ERROR')
        else:
            base_name = (settings.uv_layer_name or "SmartUV").strip() or "SmartUV"
            if settings.uv_layer_mode == 'CREATE_NEW':
                target_label = f"Target: create '{base_name}'"
            else:
                bkp_note = "backup" if settings.backup_uv_layer else "no backup"
                target_label = f"Target: '{base_name}' ({bkp_note})"
            col.label(text=target_label, icon='GROUP_UVS')
        col.prop(settings, "report_distortion")
        col.prop(settings, "check_overlaps")

        box = layout.box()
        box.label(text="Trimsheet", icon='SNAP_GRID')
        row = box.row()
        row.template_list(
            "INTELLIGENT_UV_UL_trim_bands",
            "",
            settings,
            "trim_bands",
            settings,
            "trim_active_index",
            rows=3,
        )
        col_list = row.column(align=True)
        col_list.operator(IntelligentUV_OT_AddTrimBand.bl_idname, text="", icon='ADD')
        col_list.operator(IntelligentUV_OT_RemoveTrimBand.bl_idname, text="", icon='REMOVE')
        draw_active_trim_band(box, settings)
        row_trim_ops = box.row(align=True)
        row_trim_ops.operator(
            IntelligentUV_OT_LoadTrimsheetSVG.bl_idname,
            text="Load SVG/JSON", icon='FILEBROWSER',
        )
        row_trim_ops.operator(
            IntelligentUV_OT_FitToTrimsheet.bl_idname,
            text="Fit Trim", icon='UV_SYNC_SELECT',
        )

        box = layout.box()
        box.label(text="Tools", icon='TOOL_SETTINGS')
        col = box.column(align=True)
        col.operator(IntelligentUV_OT_MarkSeams.bl_idname, icon='EDGESEL')
        col.prop(settings, "mark_bevel_debug")
        col.operator(IntelligentUV_OT_Diagnose.bl_idname, icon='CONSOLE')

        row_qa = col.row(align=True)
        row_qa.operator(
            IntelligentUV_OT_ToggleChecker.bl_idname,
            text="Checker", icon='TEXTURE',
        )
        row_qa.operator(
            IntelligentUV_OT_ToggleStretchMap.bl_idname,
            text="Stretch Map", icon='MOD_UVPROJECT',
        )
        col.prop(settings, "checker_pattern", text="Checker Grid")

        col.separator()
        col.prop(settings, "use_rizomuv")
        if settings.use_rizomuv:
            if not capabilities.EXTERNAL_ENGINE_ENABLED:
                # Blender-only edition: no external engine, no bridge import.
                note = col.box()
                note.label(text="External engine unavailable", icon='INFO')
                note.label(text="Blender-only build: no external engine.")
            else:
                warn = col.box()
                warn.label(text="RizomUV Bridge (Windows)", icon='INFO')
                warn.prop(settings, "rizomuv_engine_mode", text="Mode")
                from .rizomuv_link import (
                    ensure_link_on_path as _link_probe,
                    is_available as _link_available,
                    unavailable_reason as _link_reason,
                )
                # The probe is the only place that puts <install>\RizomUVLink on
                # sys.path, so it has to run before the availability check.
                _link_probe(getattr(settings, "rizomuv_path", "") or None)
                r = warn.row()
                if _link_available():
                    r.label(text="Live link available", icon='CHECKMARK')
                else:
                    r.label(text=_link_reason()[:120], icon='INFO')
                warn.prop(settings, "link_optimize")
                warn.prop(settings, "link_keep_open")
                warn.prop(settings, "rizomuv_timeout", text="Timeout (s)")
                # The description tells the user to put an extra headless flag
                # here when RizomUV opens a window, so the field has to exist.
                warn.prop(settings, "rizomuv_args", text="Args")
                warn.prop(settings, "keep_temp_files")
