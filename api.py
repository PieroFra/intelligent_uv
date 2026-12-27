# pylint: disable=invalid-name
"""
Intelligent UV Mapping — PROGRAMMATIC PIPELINE API

Single entry point for headless scripts, operators, benchmarks, and asset
gates without duplicating pipeline wiring across callers.
"""

from types import SimpleNamespace
import time

import bmesh
import bpy

from . import auto_params, hard_surface_seams, orientation, preview, recovery, seam_topology, stacking, straighten, symmetry, texel_density, texture_sets, udim, vsa
from .curvature import CurvatureEstimator
from .distortion import DistortionAnalyzer
from .island_extraction import IslandExtractor
from .margins import MarginCalculator
from .material_analysis import MaterialAnalyzer
from .mesh_analysis import MeshAnalyzer
from .preflight import Preflight
from .region_merge import RegionMerger, RegionSplitter
from .seam_marking import SeamMarker
from .seam_planning import SeamPlanResult, SeamPlanner
from .texel_density import TexelDensityNormalizer
from .uv_executor import MinimalUVExecutor


LAST_RUN_SUMMARY = {}


def set_last_run_summary(summary):
    """Records the latest unwrap summary for optional display in the Sidebar."""
    LAST_RUN_SUMMARY.clear()
    if isinstance(summary, dict):
        LAST_RUN_SUMMARY.update(summary)


def clear_last_run_summary():
    """Clears any stored last-run summary."""
    LAST_RUN_SUMMARY.clear()


def default_settings():
    """Returns a SimpleNamespace with defaults matching IntelligentUVProperties."""
    return SimpleNamespace(
        auto_curvature_threshold=True,
        curvature_threshold=60.0,
        auto_island_margin=True,
        island_margin=0.02,
        target_coverage=0.95,
        separate_by_material=True,
        recover_failed_islands=True,
        recovery_rounds=2,
        recovery_tolerance=15.0,
        minimize_stretch=True,
        minimize_stretch_iterations=32,
        distortion_relief_cuts=True,
        straighten_quad_strips=True,
        use_udim=False,
        udim_max_tiles=20,
        texture_sets=False,
        orient_islands=True,
        orient_mode='MIN_AREA',
        pack_rotation_mode='ANY',
        respect_pinned_uvs=True,
        stack_duplicates=False,
        normalize_texel_density=True,
        uv_layer_name="SmartUV",
        uv_layer_mode='IN_PLACE',
        texture_resolution_mode='2K',
        custom_texture_resolution=2048,
        min_seam_edge_length=0.0,
        auto_seam_margin=True,
        concave_seam_bias=15.0,
        split_non_developable=True,
        split_max_cone_angle=100.0,
        show_advanced=False,
        run_preflight=True,
        stop_on_blockers=True,
        seam_method='VSA',
        unwrap_method='AUTO',
        unwrap_no_flip=True,
        slim_iterations=10,
        use_subsurf_data=False,
        checker_pattern='COLOR_GRID',
        auto_parameters=True,
        vsa_max_angle_deviation=25.0,
        vsa_area_weighted=True,
        vsa_iterations=6,
        vsa_target_clusters=0,
        vsa_smooth_passes=3,
        vsa_crease_weight=1.0,
        vsa_min_cluster_faces=3,
        vsa_resolve_topology=True,
        vsa_merge_clusters=False,
        symmetrize_seams=True,
        symmetry_min_coverage=0.8,
        preserve_existing_seams=True,
        prune_dangling_seams=True,
        minimum_island_face_count=3,
        merge_islands=True,
        merge_max_cone_angle=60.0,
        absorb_micro_islands=True,
        report_distortion=True,
        check_overlaps=True,
        backup_uv_layer=True,
        dry_run=False,
        mark_bevel_debug=False,
        process_selected=False,
        last_export_path="",
        active_preset_name="",
        hard_surface_tubular=True,
        respect_sharp_edges=False,
        td_mode='RELATIVE',
        td_unit='PX_M',
        td_target_px_m=512.0,
        linked_td_policy='FIRST_INSTANCE',
        allow_udim_overflow=False,
        pack_engine='AUTO',
        pack_grid_size='512',
        straighten_mode='GRID',
        udim_auto_spill=False,
        udim_material_rules="",
        trim_bands=[],
        trim_active_index=0,
    )


def _emit(report, level, message):
    if report is not None and message:
        report(level, message)


def _resolved_target_layer(state):
    """Returns the resolved target UV layer name for `state`."""
    if isinstance(state, dict) and state.get("target_uv_layer"):
        return str(state["target_uv_layer"])
    settings = state.get("settings") if isinstance(state, dict) else None
    return str(getattr(settings, "uv_layer_name", "SmartUV") or "SmartUV")


def _resolve_and_record_target(state):
    """Resolves and caches target UV layer ownership metadata on `state`."""
    obj = state["obj"]
    settings = state["settings"]
    mesh = getattr(obj, "data", None)
    target_name, will_create = MinimalUVExecutor.resolve_target_uv_layer(mesh, settings)
    uv_layers = getattr(mesh, "uv_layers", None) if mesh is not None else None
    prev_idx = getattr(uv_layers, "active_index", None) if uv_layers is not None else None
    state["target_uv_layer"] = target_name
    state["target_will_create"] = bool(will_create)
    state["created_uv_layer"] = False
    state["prev_active_uv_index"] = prev_idx
    return target_name, bool(will_create)


def cleanup_failed_uv_layer(state):
    """Removes a newly created target UV layer, restores previous active index, and reverts pre-run seams on failure."""
    if not isinstance(state, dict):
        return False
    obj = state.get("obj")
    mesh = getattr(obj, "data", None) if obj is not None else None
    removed = False
    saved_seams = state.get("pre_write_seams")
    if mesh is not None and saved_seams is not None:
        try:
            SeamMarker.mark_real_seams(mesh, saved_seams)
        except Exception:
            pass
        state["pre_write_seams"] = None
    if not state.get("target_will_create") or not state.get("created_uv_layer"):
        return removed
    uv_layers = getattr(mesh, "uv_layers", None) if mesh is not None else None
    if uv_layers is None:
        return removed
    target_name = state.get("target_uv_layer")
    removed = False
    if target_name:
        layer = uv_layers.get(target_name) if hasattr(uv_layers, "get") else None
        if layer is not None:
            try:
                uv_layers.remove(layer)
                removed = True
            except Exception:
                pass
    prev_idx = state.get("prev_active_uv_index")
    if prev_idx is not None and 0 <= int(prev_idx) < len(uv_layers):
        try:
            uv_layers.active_index = int(prev_idx)
        except Exception:
            pass
    state["created_uv_layer"] = False
    return removed


def _complete_region_boundary_cuts(mesh_analysis, seam_plan, report=None):
    """
    Joins the boundary loops the planned cuts left open, in place.

    A closed surface cut into several regions can still hand the solver a
    band with two borders, which no flattening can develop. The completion
    bridges those loops on the virtual mask without touching the mesh, and
    the plan is re-partitioned so the caller sees the regions it will unwrap.

    Returns the number of seam edges added.
    """
    try:
        completion = seam_topology.complete_analysis_boundary_cuts(
            mesh_analysis, seam_plan.is_seam
        )
    except Exception as exc:
        _emit(report, "WARNING", f"Boundary-cut completion failed: {exc}")
        return 0

    if not completion.added_edges:
        return 0

    seam_plan.is_seam = list(completion.seam_mask)
    seam_plan.seam_edges = {
        i for i, flag in enumerate(seam_plan.is_seam) if flag
    }
    region_ids, region_count = SeamPlanner._compute_regions_after_cut(
        mesh_analysis, seam_plan.is_seam
    )
    seam_plan.region_ids = region_ids
    seam_plan.region_count = region_count

    _emit(
        report,
        "INFO",
        f"Completed {len(completion.added_edges)} boundary-cut seam edges.",
    )
    return len(completion.added_edges)


def analyze_and_plan(obj, settings, context=None, report=None, mesh_analysis=None, timings_ms=None):
    """
    Runs mesh/material/margin analysis, seam planning, splitting, symmetry,
    merging, and preflight on `obj`.

    Returns a pipeline state dict on success, or None after reporting errors.
    """
    del context
    t_analysis0 = time.perf_counter()

    if mesh_analysis is None:
        try:
            mesh_analysis = MeshAnalyzer.analyze(obj.data)
        except Exception as exc:
            _emit(report, "ERROR", f"Mesh analysis failed: {exc}")
            return None

        if not mesh_analysis.ok:
            _emit(
                report,
                "ERROR",
                "Mesh analysis failed: " + (
                    " | ".join(mesh_analysis.errors) or "unknown error."
                ),
            )
            return None

        non_manifold = len(
            getattr(mesh_analysis, "non_manifold_edges", None) or ()
        )
        if non_manifold:
            _emit(
                report,
                "WARNING",
                f"{obj.name}: {non_manifold} non-manifold edges. Unfold "
                "may fail on the affected islands; consider Mesh > Clean Up "
                "> Merge by Distance and Select > All by Trait > "
                "Non Manifold to inspect them."
            )

    try:
        material_analysis = MaterialAnalyzer.analyze(obj, mesh_analysis)
    except Exception as exc:
        _emit(report, "ERROR", f"Material analysis failed: {exc}")
        return None

    if not material_analysis.ok:
        _emit(
            report,
            "ERROR",
            "Material analysis failed: " + (
                " | ".join(material_analysis.errors) or "unknown error."
            ),
        )
        return None

    # First margin pass: island count estimated from mesh components.
    margin_result = MarginCalculator.calculate(
        settings=settings,
        mesh_analysis=mesh_analysis,
        island_count=max(1, mesh_analysis.component_count or 1),
    )

    t_analysis1 = time.perf_counter()
    if timings_ms is not None:
        timings_ms["analysis"] = round((t_analysis1 - t_analysis0) * 1000.0, 2)

    t_seams0 = time.perf_counter()
    method = str(getattr(settings, "seam_method", "THRESHOLD") or "THRESHOLD").upper()
    use_hybrid_hs = (method == 'HYBRID_HS')
    use_vsa_like = method in ('VSA', 'HYBRID_HS')

    if use_vsa_like:
        angles = auto_params._dihedral_angles(mesh_analysis)
        try:
            break_angle = CurvatureEstimator._otsu_threshold(angles)
        except Exception:
            break_angle = None
        if break_angle is not None and break_angle < 12.0:
            sorted_angles = sorted(angles)
            last = len(sorted_angles) - 1
            spread = (
                sorted_angles[int(round(0.9 * last))]
                - sorted_angles[int(round(0.1 * last))]
            )
            method = 'THRESHOLD'
            _emit(
                report,
                "INFO",
                "Near-uniform dihedral angles (Otsu break {:.1f} deg below "
                "the 12.0 deg floor, P90-P10 spread {:.1f} deg): "
                "using the seam planner instead of shape clustering."
                .format(break_angle, spread)
            )
        elif (
            bool(getattr(settings, "auto_parameters", True))
            and angles
            and max(angles) < CurvatureEstimator.HARD_EDGE_FLOOR_DEG
        ):
            method = 'THRESHOLD'
            _emit(
                report,
                "INFO",
                "Smooth surface (max dihedral {:.1f} deg below the {:.1f} deg "
                "hard-edge floor): using the seam planner instead of shape "
                "clustering."
                .format(max(angles), CurvatureEstimator.HARD_EDGE_FLOOR_DEG)
            )

    if method in ('VSA', 'HYBRID_HS') and bool(getattr(settings, "auto_parameters", True)):
        try:
            derived = auto_params.derive(
                mesh_analysis, margin_result, settings
            )
            auto_params.apply_to(settings, derived, report=report)

            ceiling = derived.island_ceiling
            state_ceiling = ceiling if (ceiling and 0 < ceiling < 4000) else 0
        except Exception as exc:
            _emit(report, "WARNING", f"Automatic parameters failed: {exc}")
            state_ceiling = 0
    else:
        state_ceiling = 0

    try:
        if method in ('VSA', 'HYBRID_HS'):
            vsa_result = vsa.plan_seams(
                mesh_analysis, material_analysis, settings
            )

            if not vsa_result.ok:
                _emit(
                    report,
                    "WARNING",
                    "Shape clustering failed (" + (
                        " | ".join(vsa_result.errors) or "unknown error"
                    ) + "); falling back to the curvature threshold."
                )
                seam_plan = SeamPlanner.plan(
                    mesh_analysis, material_analysis, settings, margin_result
                )
            else:
                seam_plan = SeamPlanResult()
                seam_plan.ok = True
                seam_plan.is_seam = vsa_result.is_seam
                seam_plan.seam_edges = vsa_result.seam_edges
                seam_plan.warnings = list(vsa_result.warnings)
                seam_plan.info = list(vsa_result.info)
                seam_plan.effective_curvature_threshold = float(
                    getattr(settings, "vsa_max_angle_deviation", 25.0) or 25.0
                )
                seam_plan.region_ids = vsa_result.face_cluster
                seam_plan.region_count = vsa_result.cluster_count

                if use_hybrid_hs:
                    hs_res = hard_surface_seams.plan_hard_surface_seams(
                        mesh_analysis, material_analysis, settings,
                        base_is_seam=seam_plan.is_seam,
                    )
                    if hs_res.ok and len(hs_res.is_seam) == len(seam_plan.is_seam):
                        seam_plan.is_seam = list(hs_res.is_seam)
                        seam_plan.seam_edges = {
                            i for i, flag in enumerate(seam_plan.is_seam) if flag
                        }
                        _complete_region_boundary_cuts(
                            mesh_analysis, seam_plan, report=report
                        )
                        r_ids, r_cnt = SeamPlanner._compute_regions_after_cut(
                            mesh_analysis, seam_plan.is_seam
                        )
                        seam_plan.region_ids = r_ids
                        seam_plan.region_count = r_cnt
                    seam_plan.info.extend(hs_res.info)
                    seam_plan.warnings.extend(hs_res.warnings)
                elif bool(getattr(settings, "respect_sharp_edges", False)):
                    sharp = getattr(mesh_analysis, "sharp_edges", ()) or ()
                    if sharp:
                        for eidx in sharp:
                            if 0 <= eidx < len(seam_plan.is_seam):
                                seam_plan.is_seam[eidx] = True
                        seam_plan.seam_edges = {
                            i for i, flag in enumerate(seam_plan.is_seam) if flag
                        }
                        r_ids, r_cnt = SeamPlanner._compute_regions_after_cut(
                            mesh_analysis, seam_plan.is_seam
                        )
                        seam_plan.region_ids = r_ids
                        seam_plan.region_count = r_cnt
        else:
            seam_plan = SeamPlanner.plan(
                mesh_analysis, material_analysis, settings, margin_result
            )
    except Exception as exc:
        _emit(report, "ERROR", f"Seam planning failed: {exc}")
        return None

    if not seam_plan.ok:
        _emit(
            report,
            "ERROR",
            "Seam planning failed: " + (
                " | ".join(seam_plan.errors) or "unknown error."
            ),
        )
        return None

    # Second margin pass: now the real region count is known.
    margin_result = MarginCalculator.calculate(
        settings=settings,
        mesh_analysis=mesh_analysis,
        island_count=max(1, seam_plan.region_count or 1),
    )

    split_added = 0
    sym_result = None

    if not use_hybrid_hs and method != 'VSA' and bool(getattr(settings, "split_non_developable", True)):
        try:
            added, _split_count, notes = RegionSplitter.split(
                mesh_analysis, seam_plan, settings
            )
        except Exception as exc:
            _emit(report, "WARNING", f"Region splitting failed: {exc}")
            added, notes = 0, []

        split_added = added

        for note in notes:
            _emit(report, "INFO", note)

        if added:
            seam_plan.seam_edges = {
                i for i, flag in enumerate(seam_plan.is_seam) if flag
            }
            region_ids, region_count = SeamPlanner._compute_regions_after_cut(
                mesh_analysis, seam_plan.is_seam
            )
            seam_plan.region_ids = region_ids
            seam_plan.region_count = region_count
            _complete_region_boundary_cuts(mesh_analysis, seam_plan, report=report)

    if bool(getattr(settings, "symmetrize_seams", True)):
        try:
            sym_result = symmetry.apply(
                mesh_analysis, seam_plan.is_seam, settings,
                report=report,
                material_analysis=material_analysis,
            )
            seam_plan.seam_edges = {
                i for i, flag in enumerate(seam_plan.is_seam) if flag
            }
            region_ids, region_count = SeamPlanner._compute_regions_after_cut(
                mesh_analysis, seam_plan.is_seam
            )
            seam_plan.region_ids = region_ids
            seam_plan.region_count = region_count
            if (
                (
                    (not use_hybrid_hs and method != 'VSA')
                    or bool(getattr(settings, "vsa_resolve_topology", True))
                )
                and (
                    getattr(sym_result, "seams_added", 0)
                    or getattr(sym_result, "seams_removed", 0)
                    or split_added
                )
            ):
                _complete_region_boundary_cuts(
                    mesh_analysis, seam_plan, report=report
                )
        except Exception as exc:
            _emit(report, "WARNING", f"Symmetry pass failed: {exc}")

    merge_enabled = bool(getattr(settings, "merge_islands", True))

    if (use_hybrid_hs or method == 'VSA') and merge_enabled:
        if bool(getattr(settings, "vsa_merge_clusters", False)):
            _emit(
                report,
                "INFO",
                "Merging VSA clusters: this is slow on dense meshes."
            )
        else:
            merge_enabled = False

    if merge_enabled:
        try:
            merge_result = RegionMerger.merge(
                mesh_analysis, material_analysis, seam_plan, settings
            )
        except Exception as exc:
            _emit(report, "WARNING", f"Island merging failed: {exc}")
            merge_result = None

        if merge_result is not None and merge_result.ok:
            planned_seams = list(seam_plan.is_seam)
            planned_regions = list(seam_plan.region_ids)
            merged_seams = list(getattr(merge_result, "is_seam", None) or [])
            merged_regions = list(
                getattr(merge_result, "region_ids", None) or []
            )

            if (len(merged_seams) != len(planned_seams)
                    or len(merged_regions) != len(planned_regions)):
                _emit(
                    report,
                    "WARNING",
                    "Island merge returned an inconsistent plan "
                    f"({len(merged_seams)} seam flags for "
                    f"{len(planned_seams)} edges, {len(merged_regions)} "
                    f"region ids for {len(planned_regions)} faces): "
                    "discarded, keeping the seams planned before the merge."
                )
            else:
                seam_plan.is_seam = merged_seams
                seam_plan.seam_edges = {
                    i for i, flag in enumerate(merged_seams) if flag
                }
                seam_plan.region_ids = merged_regions
                seam_plan.region_count = merge_result.region_count

                for note in merge_result.info:
                    _emit(report, "INFO", note)

    if bool(getattr(settings, "run_preflight", True)):
        try:
            preflight = Preflight.run(obj, mesh_analysis)
        except Exception as exc:
            _emit(report, "WARNING", f"Pre-flight check failed: {exc}")
            preflight = None

        if preflight is not None:
            for finding in preflight.blockers:
                _emit(report, "ERROR", finding.format())
            for finding in preflight.warnings:
                _emit(report, "WARNING", finding.format())

            if not preflight.ok and bool(
                getattr(settings, "stop_on_blockers", True)
            ):
                _emit(
                    report,
                    "ERROR",
                    "Stopped before unwrapping: fix the blocking problems "
                    "above, or turn off Stop On Problems to run anyway."
                )
                return None

    for warning in getattr(margin_result, "warnings", []) or []:
        _emit(report, "WARNING", f"Margin: {warning}")

    for warning in mesh_analysis.warnings:
        _emit(report, "WARNING", f"Mesh: {warning}")
    for warning in material_analysis.warnings:
        _emit(report, "WARNING", f"Materials: {warning}")
    for warning in seam_plan.warnings:
        _emit(report, "WARNING", f"Seams: {warning}")
    for note in seam_plan.info:
        _emit(report, "INFO", note)

    if timings_ms is not None:
        timings_ms["seams"] = round((time.perf_counter() - t_seams0) * 1000.0, 2)

    return {
        "island_ceiling": state_ceiling,
        "obj": obj,
        "settings": settings,
        "mesh_analysis": mesh_analysis,
        "material_analysis": material_analysis,
        "seam_plan": seam_plan,
        "margin_result": margin_result,
    }


def prepare_write(state, report=None):
    """
    Backup, dry-run gate and seam marking.

    Returns False when this was a dry run and nothing must be written.
    """
    obj = state["obj"]
    settings = state["settings"]
    seam_plan = state["seam_plan"]
    margin = state["margin_result"]

    target_name, will_create = _resolve_and_record_target(state)

    if bool(getattr(settings, "dry_run", False)):
        state["write_aborted"] = False
        _emit(
            report,
            "INFO",
            f"Dry run — {obj.name}: "
            f"curvature {seam_plan.effective_curvature_threshold:.1f} degrees, "
            f"{len(seam_plan.seam_edges)} seams, {seam_plan.region_count} islands, "
            f"margin {margin.margin_px}px @ {margin.texture_resolution}. "
            "Nothing was written."
        )
        return False

    uv_layers = getattr(obj.data, "uv_layers", None)

    if will_create:
        if uv_layers is not None and len(uv_layers) >= 8:
            state["write_aborted"] = True
            state["write_abort_reason"] = (
                f"Mesh already has the maximum of 8 UV layers; cannot create "
                f"'{target_name}'. Remove or merge a UV layer first."
            )
            _emit(report, "ERROR", f"{obj.name}: {state['write_abort_reason']}")
            return False
        _emit(report, "INFO", f"UV target: creating new layer '{target_name}'")
    else:
        preview_active = preview.has_pending(obj.data)
        bkp_flag = bool(getattr(settings, "backup_uv_layer", True)) and not preview_active
        bkp_label = (
            "skipped (preview active)"
            if preview_active
            else ("enabled" if bkp_flag else "disabled")
        )
        _emit(
            report,
            "INFO",
            f"UV target: writing in-place to '{target_name}' (backup {bkp_label})",
        )
        if bkp_flag:
            backed_up, backup_msg = MinimalUVExecutor.backup_uv_layer(
                obj.data, target_name
            )
            if not backed_up:
                state["write_aborted"] = True
                state["write_abort_reason"] = backup_msg
                _emit(report, "ERROR", f"{obj.name}: {backup_msg}")
                return False
            _emit(report, "INFO", backup_msg)

    edges = getattr(obj.data, "edges", None)
    if edges is not None:
        try:
            prev_seams = [False] * len(edges)
            if hasattr(edges, "foreach_get"):
                edges.foreach_get("use_seam", prev_seams)
            else:
                prev_seams = [bool(e.use_seam) for e in edges]
            state["pre_write_seams"] = prev_seams
        except Exception:
            state["pre_write_seams"] = None

    success, message = SeamMarker.mark_real_seams(obj.data, seam_plan.is_seam)
    _emit(report, "INFO" if success else "WARNING", message)

    if bool(getattr(settings, "mark_bevel_debug", False)):
        bevel_ok, bevel_msg = SeamMarker.mark_bevel_debug(
            obj.data, seam_plan.is_seam
        )
        _emit(report, "INFO" if bevel_ok else "WARNING", bevel_msg)

    return True


def analyze_islands(state, native=True, report=None):
    """Extracts UV islands using planner region_ids when consistent."""
    del native
    obj = state["obj"]
    face_count = len(obj.data.polygons)
    region_ids = None
    try:
        plan = state.get("seam_plan")
        candidate = getattr(plan, "region_ids", None)
        if candidate is not None and len(candidate) == face_count:
            region_ids = candidate
        else:
            planned = len(candidate) if candidate is not None else 0
            _emit(
                report,
                "WARNING",
                f"{obj.name}: unusable region ids ({face_count} faces vs "
                f"{planned} ids), falling back to mesh components.",
            )
    except Exception as exc:
        _emit(
            report,
            "WARNING",
            f"{obj.name}: region ids unavailable ({exc}), "
            "falling back to mesh components.",
        )

    try:
        island_analysis = IslandExtractor.analyze(
            obj=obj,
            settings=state["settings"],
            material_analysis=state["material_analysis"],
            region_ids=region_ids,
            uv_layer_name=_resolved_target_layer(state),
        )
    except Exception as exc:
        _emit(report, "WARNING", f"UV island analysis failed: {exc}")
        return None

    for warning in island_analysis.warnings:
        _emit(report, "WARNING", f"UV islands: {warning}")

    return island_analysis


class _UnwrapSettingsOverride:
    """
    Settings shim for a targeted unwrap: forces `unwrap_method` and
    `unwrap_no_flip`, delegates every other attribute to the real settings.
    """

    __slots__ = ("_base", "_method", "_no_flip")

    def __init__(self, base, method, no_flip):
        self._base = base
        self._method = method
        self._no_flip = no_flip

    def __getattr__(self, name):
        if name == "unwrap_method":
            return self._method
        if name == "unwrap_no_flip":
            return self._no_flip
        return getattr(self._base, name)


def _island_uv_backup(mesh, uv_layer, faces):
    """Copies the loop UVs of the given faces, for a targeted rollback."""
    entries = []
    try:
        polygons = mesh.polygons
        data = uv_layer.data
        for fidx in faces:
            if not (0 <= fidx < len(polygons)):
                continue
            for li in polygons[fidx].loop_indices:
                entries.append((int(li), tuple(data[li].uv)))
    except Exception:
        return []
    return entries


def _island_uv_restore(uv_layer, entries):
    """Writes back a backup made by `_island_uv_backup`. True on success."""
    if not entries:
        return False
    try:
        data = uv_layer.data
        for li, (u, v) in entries:
            data[li].uv = (u, v)
        return True
    except Exception:
        return False


def _reunwrap_island(obj, faces, settings, method, no_flip, margin, uv_name):
    """
    Re-unwraps only the given faces with the requested solver.

    Selects the island's faces, makes sure the target UV layer exists and is
    active, then runs the unwrap solver with its cascading fallbacks — a
    Blender build without the requested method (or without `no_flip`) degrades
    to the previous tier instead of failing. Returns True when a solver ran.
    """
    mesh = getattr(obj, "data", None)
    if mesh is None:
        return False

    prev_mode = getattr(obj, "mode", 'OBJECT') or 'OBJECT'
    prev_active = getattr(bpy.context.view_layer.objects, "active", None)
    try:
        bpy.context.view_layer.objects.active = obj
        if hasattr(obj, "select_set"):
            obj.select_set(True)
    except Exception:
        pass

    try:
        if prev_mode != 'OBJECT':
            try:
                with bpy.context.temp_override(object=obj, active_object=obj):
                    bpy.ops.object.mode_set(mode='OBJECT')
            except Exception:
                return False

        try:
            MinimalUVExecutor.ensure_uv_layer(mesh, uv_name)
        except Exception:
            return False

        face_set = {fidx for fidx in faces if 0 <= fidx < len(mesh.polygons)}
        if not face_set:
            return False

        solver_settings = _UnwrapSettingsOverride(settings, method, no_flip)
        try:
            with MinimalUVExecutor._edit_mode(obj):
                # Use BMesh face selection inside Edit Mode so prior vertex/edge
                # selections from full-mesh unwraps never leak into other islands.
                bm = bmesh.from_edit_mesh(mesh)
                bm.faces.ensure_lookup_table()
                prev_sel_mode = set(bm.select_mode)
                prev_face_sel = [f.select for f in bm.faces]
                try:
                    bm.select_mode = {'FACE'}
                    for v in bm.verts:
                        v.select = False
                    for e in bm.edges:
                        e.select = False
                    for f in bm.faces:
                        f.select = (f.index in face_set)
                    bm.select_flush_mode()
                    bmesh.update_edit_mesh(mesh, loop_triangles=False, destructive=False)
                    with bpy.context.temp_override(object=obj, active_object=obj):
                        MinimalUVExecutor.run_unwrap_solver(obj, solver_settings, margin)
                finally:
                    try:
                        for f, was_sel in zip(bm.faces, prev_face_sel):
                            f.select = was_sel
                        if prev_sel_mode:
                            bm.select_mode = prev_sel_mode
                        bm.select_flush_mode()
                        bmesh.update_edit_mesh(mesh, loop_triangles=False, destructive=False)
                    except Exception:
                        pass
        except Exception:
            return False
        return True
    finally:
        if prev_mode != 'OBJECT':
            try:
                with bpy.context.temp_override(object=obj, active_object=obj):
                    bpy.ops.object.mode_set(mode=prev_mode)
            except Exception:
                pass
        if prev_active is not None and prev_active is not obj:
            try:
                bpy.context.view_layer.objects.active = prev_active
            except Exception:
                pass


def run_relief_cuts(obj, state, report=None):
    """One round of distortion-guided relief cuts on the worst islands."""
    settings = state["settings"]
    seam_plan = state["seam_plan"]
    mesh_analysis = state["mesh_analysis"]
    margin_result = state["margin_result"]
    is_seam = seam_plan.is_seam

    target_uv_name = _resolved_target_layer(state)

    def _layer():
        return MinimalUVExecutor.get_uv_layer(obj.data, target_uv_name)

    def _unwrap():
        MinimalUVExecutor.execute_unwrap(
            obj=obj,
            settings=settings,
            margin_uv=margin_result.margin_uv,
            use_seams=True,
            uv_layer_name=target_uv_name,
        )

    def _mark(mask):
        return SeamMarker.mark_real_seams(obj.data, mask)

    def _measure():
        uv_layer = _layer()
        if uv_layer is None:
            return None
        try:
            result = DistortionAnalyzer.analyze(
                obj.data, uv_layer, mesh_analysis
            )
        except Exception:
            return None
        if not (result.ok or getattr(result, "partial", False)):
            return None
        return (
            result.density_deviation,
            result.angle_error_mean,
            int(getattr(result, "flipped_faces", 0) or 0),
        )

    island_analysis = analyze_islands(state, native=True, report=report)
    if island_analysis is None or not island_analysis.ok:
        return

    uv_layer = _layer()
    if uv_layer is None or not is_seam:
        return

    baseline = _measure()
    if baseline is None:
        return

    candidates = []
    for record in (island_analysis.islands or []):
        faces = record.get("faces", [])
        try:
            metrics = recovery.island_stretch_metrics(
                obj.data, uv_layer, mesh_analysis, faces
            )
        except Exception:
            metrics = None
        if not metrics or not metrics.get("triggered"):
            continue
        score = max(
            metrics["angle_error_mean"] / 20.0,
            metrics["spread"] / 2.5,
        )
        # An island with flipped faces is repaired first: a mirrored face is
        # a hard defect, plain stretch is a soft one.
        flipped_count = int(metrics.get("flipped", 0) or 0)
        if flipped_count:
            score += 10.0 + flipped_count / max(1, len(faces))
        candidates.append((score, record.get("id", -1), faces, flipped_count))

    candidates.sort(key=lambda item: item[0], reverse=True)

    kept = 0
    seams_tried = 0

    def _repair_accepted(after, island_flipped):
        """
        Rollback guard for one repair attempt.

        A repair is kept only when the layout strictly improves. An island
        that had flipped faces must see global flipped count strictly recede;
        whatever the case, the rest of the layout must not get measurably worse.
        """
        nonlocal baseline
        density_before, angle_before, flipped_before = baseline
        density_after, angle_after, flipped_after = after
        density_cap = max(density_before * 1.1, density_before + 0.05)
        angle_cap = max(angle_before * 1.1, angle_before + 1.0)
        degraded = (
            density_after > density_cap
            or angle_after > angle_cap
        )
        if island_flipped > 0:
            accepted = flipped_after < flipped_before and not degraded
        else:
            accepted = (
                density_after < density_before
                or angle_after < angle_before
            ) and not degraded
        if accepted:
            baseline = after
        return accepted

    for _score, _island_id, faces, island_flipped in candidates[:3]:
        backup = list(is_seam)

        # Re-fetch the UV layer each iteration: _mark() / _unwrap() switch
        # Edit/Object modes, which reallocates CustomData buffers in Blender 4.2
        # and leaves any earlier MeshUVLoopLayer reference dangling.
        uv_layer = _layer()
        if uv_layer is None:
            break

        # Attempt 1 — a flipped island first gets a local re-unwrap of just
        # its own faces with the no-flip solver, without touching any seam.
        # No-flip asks the solver to keep the winding; on builds where the
        # method or keyword does not exist the executor cascades down to
        # Angle Based on its own. Rolled back onto the island's own UVs
        # when the fold does not strictly recede.
        if island_flipped > 0:
            island_backup = _island_uv_backup(obj.data, uv_layer, faces)
            rewrapped = False
            if island_backup:
                rewrapped = _reunwrap_island(
                    obj, faces, settings,
                    method='MINIMUM_STRETCH', no_flip=True,
                    margin=margin_result.margin_uv,
                    uv_name=target_uv_name,
                )
            if rewrapped:
                after = _measure()
                if after is not None and _repair_accepted(after, island_flipped):
                    kept += 1
                    continue
                # Re-fetch the layer before restoring: the targeted unwrap
                # switched Edit/Object modes, which reallocates CustomData
                # buffers and leaves the earlier reference dangling.
                uv_layer = _layer()
                if uv_layer is None:
                    break
                _island_uv_restore(uv_layer, island_backup)

        try:
            added = recovery.relief_cut_island(
                obj.data, uv_layer, mesh_analysis, is_seam, faces
            )
        except Exception as exc:
            _emit(report, "WARNING", f"Relief cuts: island cut failed: {exc}")
            added = []

        if not added:
            continue
        seams_tried += len(added)

        ok, message = _mark(is_seam)
        if not ok:
            is_seam[:] = backup
            _mark(is_seam)
            _emit(report, "WARNING", f"Relief cuts: {message}")
            continue

        try:
            _unwrap()
        except Exception as exc:
            _emit(
                report,
                "WARNING",
                f"Relief cuts: re-unwrap failed ({exc}); restoring seams.",
            )
            is_seam[:] = backup
            _mark(is_seam)
            try:
                _unwrap()
            except Exception:
                pass
            continue

        after = _measure()
        if after is not None and _repair_accepted(after, island_flipped):
            kept += 1
            continue

        is_seam[:] = backup
        _mark(is_seam)
        try:
            _unwrap()
        except Exception as exc:
            _emit(
                report,
                "WARNING", f"Relief cuts: restore unwrap failed: {exc}"
            )

    if seams_tried:
        _emit(
            report,
            "INFO",
            f"Relief cuts: {seams_tried} interior seam(s) tried, "
            f"{kept} island(s) kept the cut.",
        )


def build_final_report(state, report=None):
    """Measures distortion, fill, per-island outliers, and overlaps; updates `state`."""
    obj = state["obj"]
    settings = state["settings"]
    seam_plan = state["seam_plan"]
    margin_result = state["margin_result"]

    distortion_dict = None
    fill_result = None
    overlap_summary = {"real": 0, "checked": 0, "discarded": 0, "gave_up": False}

    if bool(getattr(settings, "report_distortion", True)):
        target_name = _resolved_target_layer(state)
        uv_layer = MinimalUVExecutor.get_uv_layer(obj.data, target_name)

        try:
            distortion = DistortionAnalyzer.analyze(
                obj.data, uv_layer, state["mesh_analysis"]
            )
        except Exception as exc:
            _emit(report, "WARNING", f"Distortion analysis failed: {exc}")
            distortion = None

        measured_name = getattr(uv_layer, "name", None)

        if measured_name != target_name:
            _emit(
                report,
                "WARNING",
                f"Quality metrics skipped: '{target_name}' was not found, "
                f"so the only readable layer is '{measured_name}'."
            )
            distortion = None

        if distortion is not None:
            distortion_dict = {
                "density_deviation": float(distortion.density_deviation),
                "angle_error_mean": float(distortion.angle_error_mean),
                "angle_error_max": float(distortion.angle_error_max),
                "nonfinite_faces": int(distortion.nonfinite_faces),
                "flipped_faces": int(getattr(distortion, "flipped_faces", 0) or 0),
                "ok": bool(distortion.ok),
                "partial": bool(getattr(distortion, "partial", False)),
            }

            for warning in distortion.warnings:
                _emit(report, "WARNING", warning)

        if distortion is not None and (distortion.ok or getattr(distortion, "partial", False)):
            layer_name = measured_name
            _emit(
                report,
                "INFO" if distortion.ok else "WARNING",
                f"Quality [{layer_name}] — {distortion.summary()}",
            )

            island_analysis = state.get("island_analysis")
            if island_analysis is not None and island_analysis.ok:
                try:
                    fill = DistortionAnalyzer.measure_fill(
                        obj.data, uv_layer, island_analysis
                    )
                except Exception as exc:
                    _emit(report, "WARNING", f"Fill measurement failed: {exc}")
                    fill = None

                fill_result = fill
                if fill:
                    coverage = fill.get(
                        "coverage_per_tile", fill.get("coverage", 0.0)
                    )
                    tiles = fill.get("tiles", 1) or 1
                    tile_note = (
                        f" (per tile over {tiles} tiles)" if tiles > 1 else ""
                    )
                    _emit(
                        report,
                        "INFO",
                        f"Packing — {coverage * 100.0:.1f}% of the UV "
                        f"square covered{tile_note}, "
                        f"{fill['efficiency'] * 100.0:.1f}% of "
                        f"the occupied area used, {fill['island_count']} islands."
                    )

                    ceiling = state.get("island_ceiling") or 0
                    if ceiling and fill["island_count"] > ceiling:
                        _emit(
                            report,
                            "WARNING",
                            f"{fill['island_count']} islands is past the "
                            f"~{ceiling} where padding costs more than the "
                            "extra cuts save. Raise the cluster tolerance "
                            "or set a lower island target."
                        )

                    if fill["efficiency"] < 0.5:
                        _emit(
                            report,
                            "WARNING",
                            "Less than half the occupied area is island: the "
                            "islands are packed loosely rather than scaled small."
                        )

            island_analysis = state.get("island_analysis")
            if island_analysis is not None and island_analysis.ok:
                try:
                    rows = DistortionAnalyzer.per_island_report(
                        obj.data, uv_layer, state["mesh_analysis"],
                        island_analysis,
                    )
                except Exception as exc:
                    _emit(report, "WARNING", f"Per-island report failed: {exc}")
                    rows = []

                worst = [
                    r for r in rows
                    if r["collapsed"] or r["relative"] < 0.5 or r["relative"] > 2.0
                ]
                if worst:
                    _emit(
                        report,
                        "WARNING",
                        "Worst islands (id: faces, collapsed, density x mean): "
                        + "; ".join(
                            f"{r['id']}: {r['faces']}f, {r['collapsed']} collapsed, "
                            f"{r['relative']:.2f}x"
                            for r in worst[:6]
                        )
                    )

    if bool(getattr(settings, "check_overlaps", True)):
        island_analysis = state.get("island_analysis")
        if island_analysis is not None and island_analysis.ok:
            uv_layer = MinimalUVExecutor.get_uv_layer(
                obj.data, _resolved_target_layer(state)
            )

            try:
                detail = DistortionAnalyzer.find_real_overlaps_detailed(
                    obj.data, uv_layer, island_analysis
                )
                overlaps = detail["overlaps"]
                checked = detail["checked"]
                discarded = detail["discarded"]
                gave_up = detail["gave_up"]

                if state.get("texture_sets"):
                    groups = texture_sets.island_material_groups(
                        island_analysis, state["material_analysis"]
                    )
                    overlaps = [
                        (a, b) for a, b in overlaps
                        if groups.get(a) == groups.get(b)
                    ]
            except Exception as exc:
                _emit(report, "WARNING", f"Overlap test failed: {exc}")
                overlaps, checked, discarded, gave_up = [], 0, 0, False

            overlap_summary = {
                "real": len(overlaps),
                "checked": int(checked),
                "discarded": int(discarded),
                "gave_up": bool(gave_up),
            }

            discard_note = (
                f" ({discarded} inadmissible or grazing candidates discarded)"
                if discarded else ""
            )

            if gave_up:
                _emit(
                    report,
                    "WARNING",
                    f"{len(overlaps)} island bounding boxes intersect, too many "
                    "to verify precisely. Check the UV editor."
                )
            elif overlaps:
                shown = ", ".join(f"{a}/{b}" for a, b in overlaps[:5])
                more = "" if len(overlaps) <= 5 else f" (+{len(overlaps) - 5} more)"
                _emit(
                    report,
                    "WARNING",
                    f"{len(overlaps)} island pairs genuinely overlap ({shown}{more}). "
                    "Verified by edge/area intersection rather than bounding boxes "
                    f"({checked} candidate pairs tested{discard_note})."
                )
            elif checked:
                _emit(
                    report,
                    "INFO",
                    f"No real overlaps: all {checked} bounding-box candidates "
                    f"cleared the overlap test{discard_note}."
                )

    try:
        from . import bl_info as _bl_info
        version = ".".join(str(n) for n in _bl_info.get("version", ()))
    except Exception:
        version = "?"

    _emit(
        report,
        "INFO",
        f"Intelligent UV v{version} OK — {obj.name}: "
        f"{state['mesh_analysis'].face_count} faces, "
        f"curvature {seam_plan.effective_curvature_threshold:.1f} degrees, "
        f"{len(seam_plan.seam_edges)} seams, {seam_plan.region_count} islands, "
        f"margin {margin_result.margin_px}px @ {margin_result.texture_resolution} "
        f"({margin_result.margin_uv:.5f} UV)."
    )

    state["fill_result"] = fill_result
    state["distortion_result"] = distortion_dict
    state["overlap_summary"] = overlap_summary

    cov_val = None
    tiles_val = 1
    if isinstance(fill_result, dict):
        cov_val = fill_result.get("coverage_per_tile", fill_result.get("coverage"))
        tiles_val = int(fill_result.get("tiles", 1) or 1)
    if fill_result and "island_count" in fill_result:
        final_islands = int(fill_result["island_count"])
    elif state.get("island_analysis") is not None and getattr(state["island_analysis"], "islands", None) is not None:
        final_islands = len(state["island_analysis"].islands)
    else:
        final_islands = int(seam_plan.region_count or 0)
    real_ov = int((overlap_summary or {}).get("real", 0) or 0)
    flipped_val = int((distortion_dict or {}).get("flipped_faces", 0) or 0)
    exec_info = state.get("execution_info") or {}
    set_last_run_summary({
        "object": str(getattr(obj, "name", "") or ""),
        "uv_layer": _resolved_target_layer(state),
        "islands": final_islands,
        "seams": len(seam_plan.seam_edges),
        "unwrap_method_used": str(
            exec_info.get("unwrap_method_used", "") or ""
        ),
        "coverage": float(cov_val) if cov_val is not None else None,
        "tiles": tiles_val,
        "overlaps": real_ov,
        "flipped": flipped_val,
    })


def run_native_pipeline(
    state,
    context=None,
    report=None,
    mark_failed=None,
    global_density=None,
    skip_unwrap=False,
    progress_cb=None,
    timings_ms=None,
):
    """
    Native unwrap (optional), recovery, relax, relief cuts, straighten,
    texel density, orientation, stacking, packing, UDIM, coverage, and report.

    Returns True when the object completed.
    """
    del context
    obj = state["obj"]
    settings = state["settings"]
    seam_plan = state["seam_plan"]
    margin_result = state["margin_result"]

    if not state.get("target_uv_layer"):
        _resolve_and_record_target(state)
    target_layer = _resolved_target_layer(state)

    execution_info = state.get("execution_info") or {}
    t_unwrap0 = time.perf_counter()

    # Snapshot user-pinned UVs before unwrap/postprocess so straighten,
    # texel density, orientation, packing, and coverage never displace them.
    pinned_snapshot = {}
    if bool(getattr(settings, "respect_pinned_uvs", True)):
        pre_uv = MinimalUVExecutor.get_uv_layer(obj.data, target_layer)
        if pre_uv is not None:
            try:
                for li, entry in enumerate(pre_uv.data):
                    if bool(getattr(entry, "pin_uv", False)):
                        pinned_snapshot[li] = (float(entry.uv.x), float(entry.uv.y))
            except Exception:
                pinned_snapshot = {}

    if not skip_unwrap:
        try:
            uv_layers = getattr(obj.data, "uv_layers", None)
            existed_before = (
                uv_layers is not None
                and hasattr(uv_layers, "get")
                and uv_layers.get(target_layer) is not None
            )
            execution_info = MinimalUVExecutor.execute_unwrap(
                obj=obj,
                settings=settings,
                margin_uv=margin_result.margin_uv,
                use_seams=len(seam_plan.seam_edges) > 0,
                uv_layer_name=target_layer,
            )
            if (
                not existed_before
                and uv_layers is not None
                and hasattr(uv_layers, "get")
                and uv_layers.get(target_layer) is not None
            ):
                state["created_uv_layer"] = True
            state["execution_info"] = execution_info
        except Exception as exc:
            uv_layers = getattr(obj.data, "uv_layers", None)
            if (
                state.get("target_will_create")
                and uv_layers is not None
                and hasattr(uv_layers, "get")
                and uv_layers.get(target_layer) is not None
            ):
                state["created_uv_layer"] = True
            cleanup_failed_uv_layer(state)
            if mark_failed is not None:
                mark_failed(obj.name, f"native unwrap failed: {exc}")
            _emit(report, "ERROR", f"Native unwrap failed for {obj.name}: {exc}")
            return False

        if execution_info.get("method") == "smart_project":
            _emit(
                report,
                "WARNING",
                "No seams were planned: Smart UV Project used as a fallback."
            )

    if not skip_unwrap and bool(
        getattr(settings, "recover_failed_islands", True)
    ):
        uv_name = target_layer

        def _layer():
            return MinimalUVExecutor.get_uv_layer(obj.data, uv_name)

        def _islands():
            return analyze_islands(state, native=True, report=report)

        def _unwrap():
            MinimalUVExecutor.execute_unwrap(
                obj=obj,
                settings=settings,
                margin_uv=margin_result.margin_uv,
                use_seams=True,
                uv_layer_name=uv_name,
            )

        def _mark(mask):
            return SeamMarker.mark_real_seams(obj.data, mask)

        try:
            recovery.recover(
                obj.data, _layer, _islands, state["mesh_analysis"],
                seam_plan.is_seam, _unwrap, _mark,
                start_tolerance=float(
                    getattr(settings, "recovery_tolerance", 15.0) or 15.0
                ),
                max_rounds=int(
                    getattr(settings, "recovery_rounds", 2) or 0
                ),
                report=report,
            )
        except Exception as exc:
            _emit(report, "WARNING", f"Island recovery failed: {exc}")

    if bool(getattr(settings, "minimize_stretch", True)):
        relax_ok, relax_msg = MinimalUVExecutor.minimize_stretch(
            obj,
            target_layer,
            iterations=getattr(settings, "minimize_stretch_iterations", 32),
        )
        _emit(report, "INFO" if relax_ok else "WARNING", relax_msg)

    if (
        not skip_unwrap
        and execution_info.get("method") != "smart_project"
        and bool(getattr(settings, "distortion_relief_cuts", True))
    ):
        try:
            run_relief_cuts(obj, state, report=report)
        except Exception as exc:
            _emit(report, "WARNING", f"Distortion relief cuts failed: {exc}")

    if (
        not skip_unwrap
        and bool(getattr(settings, "straighten_quad_strips", True))
    ):
        try:
            pre_island_analysis = analyze_islands(state, native=True, report=report)
            uv_layer = MinimalUVExecutor.get_uv_layer(obj.data, target_layer)
            if (
                uv_layer is not None
                and pre_island_analysis is not None
                and pre_island_analysis.ok
            ):
                straighten_mode = str(
                    getattr(settings, "straighten_mode", "GRID") or "GRID"
                ).upper()
                straighten.straighten_islands(
                    obj.data, uv_layer, pre_island_analysis,
                    report=(lambda message: _emit(report, "INFO", message)) if report else None,
                    mode=straighten_mode,
                )
        except Exception as exc:
            _emit(report, "WARNING", f"Quad strip straightening failed: {exc}")

    if timings_ms is not None:
        timings_ms["unwrap"] = round((time.perf_counter() - t_unwrap0) * 1000.0, 2)

    t_post0 = time.perf_counter()
    island_analysis = analyze_islands(state, native=True, report=report)
    state["island_analysis"] = island_analysis

    td_mode = str(getattr(settings, "td_mode", "RELATIVE") or "RELATIVE").upper()
    td_overflow = False
    td_overflow_udim = False
    td_required_tiles = 1

    if td_mode == 'TARGET_PX_M':
        if island_analysis is not None and island_analysis.ok:
            res_px = MarginCalculator.get_texture_resolution(settings)
            td_unit = str(getattr(settings, "td_unit", "PX_M") or "PX_M").upper()
            target_td = float(getattr(settings, "td_target_px_m", 512.0) or 512.0)
            allow_overflow = bool(getattr(settings, "allow_udim_overflow", False))
            target_cov = float(getattr(settings, "target_coverage", 0.95) or 0.95)
            unit_scale = 1.0
            try:
                scene = getattr(bpy.context, "scene", None)
                unit_settings = getattr(scene, "unit_settings", None)
                if unit_settings is not None:
                    unit_scale = float(getattr(unit_settings, "scale_length", 1.0) or 1.0)
            except Exception:
                unit_scale = 1.0

            td_res = texel_density.apply_target_td_px_m(
                obj=obj,
                island_analysis=island_analysis,
                target_td=target_td,
                resolution_px=res_px,
                unit_scale=unit_scale,
                unit=td_unit,
                uv_layer_name=target_layer,
                target_coverage=target_cov,
                allow_udim_overflow=allow_overflow,
            )
            ov_ratio = float(td_res.get("overflow_ratio", 0.0) or 0.0)
            td_required_tiles = int(td_res.get("required_tiles", 1) or 1)
            if ov_ratio > 1.0:
                td_overflow = True
                if allow_overflow:
                    td_overflow_udim = True
            _emit(
                report,
                "WARNING" if (td_overflow and not allow_overflow) else (
                    "INFO" if td_res.get("ok") else "WARNING"
                ),
                td_res.get("message", ""),
            )
        else:
            _emit(
                report,
                "WARNING",
                "Target px/m texel density skipped: island analysis unavailable.",
            )
    elif bool(getattr(settings, "normalize_texel_density", True)):
        if island_analysis is not None and island_analysis.ok:
            norm_result = TexelDensityNormalizer.normalize(
                obj=obj,
                island_analysis=island_analysis,
                mesh_analysis=state["mesh_analysis"],
                settings=settings,
                target_density=global_density,
                uv_layer_name=target_layer,
            )
            _emit(
                report,
                "INFO" if norm_result.get("ok") else "WARNING",
                norm_result.get("message", ""),
            )
        else:
            _emit(
                report,
                "WARNING",
                "Texel density normalization skipped: island analysis unavailable."
            )

    if bool(getattr(settings, "orient_islands", True)):
        uv_layer = MinimalUVExecutor.get_uv_layer(obj.data, target_layer)
        if (uv_layer is not None and island_analysis is not None
                and island_analysis.ok):
            try:
                orientation.orient_islands(
                    obj.data, uv_layer, island_analysis,
                    report=report,
                    mode=str(
                        getattr(settings, "orient_mode", "MIN_AREA") or "MIN_AREA"
                    ),
                    world_matrix=getattr(obj, "matrix_world", None),
                )
            except Exception as exc:
                _emit(report, "WARNING", f"Island orientation failed: {exc}")

    if bool(getattr(settings, "stack_duplicates", False)):
        uv_layer = MinimalUVExecutor.get_uv_layer(obj.data, target_layer)
        if (uv_layer is not None and island_analysis is not None
                and island_analysis.ok):
            try:
                stacking.stack_duplicates(
                    obj.data, uv_layer, island_analysis,
                    state["mesh_analysis"], report=report,
                )
            except Exception as exc:
                _emit(report, "WARNING", f"Duplicate stacking failed: {exc}")

    if progress_cb is not None:
        progress_cb(85)
    else:
        try:
            bpy.context.window_manager.progress_update(85)
        except Exception:
            pass

    preserve = bool(getattr(settings, "normalize_texel_density", True)) or (td_mode == 'TARGET_PX_M')
    pack_engine = str(getattr(settings, "pack_engine", "AUTO") or "AUTO").upper()
    pack_grid_size = getattr(settings, "pack_grid_size", "512")

    use_sets = (
        bool(getattr(settings, "texture_sets", False))
        and texture_sets.material_slot_count(obj) > 1
    )
    use_udim = (bool(getattr(settings, "use_udim", False)) or td_overflow_udim) and not use_sets

    pack_ok, pack_msg = False, ""

    if use_sets:
        try:
            set_result = texture_sets.pack_per_material(
                obj, margin_result.margin_uv, target_layer,
                preserve_scale=preserve, report=report,
            )
        except Exception as exc:
            _emit(report, "WARNING", f"Texture set packing failed: {exc}")
            set_result = None

        if set_result is not None and set_result.packed:
            state["texture_sets"] = set_result.packed
            pack_ok = True
            pack_msg = f"Packed {set_result.packed} texture sets."
        else:
            use_sets = False
            use_udim = bool(getattr(settings, "use_udim", False)) or td_overflow_udim

    if use_udim:
        uv_layer = MinimalUVExecutor.get_uv_layer(obj.data, target_layer)
        island_analysis = state.get("island_analysis")
        try:
            udim_result = udim.apply(
                obj.data, uv_layer, island_analysis,
                state["material_analysis"], settings, report=report,
                obj=obj, margin_uv=margin_result.margin_uv,
                preserve_scale=preserve,
                preserve_px_m=(td_mode == 'TARGET_PX_M'),
                auto_spill=True if td_overflow_udim else None,
                min_tiles=td_required_tiles,
            )
        except Exception as exc:
            _emit(report, "WARNING", f"UDIM layout failed: {exc}")
            udim_result = None

        if udim_result is not None and udim_result.tiles > 1:
            state["udim_tiles"] = udim_result.tiles
            pack_ok = True
            pack_msg = ""
        else:
            use_udim = False

    if not use_sets and not use_udim:
        pack_ok, pack_msg = MinimalUVExecutor.pack_islands(
            obj,
            margin_result.margin_uv,
            preserve_scale=preserve,
            uv_layer_name=target_layer,
            pack_rotation_mode=str(
                getattr(settings, "pack_rotation_mode", "ANY") or "ANY"
            ),
            respect_pinned_uvs=bool(
                getattr(settings, "respect_pinned_uvs", True)
            ),
            pack_engine=pack_engine,
            pack_grid_size=pack_grid_size,
            settings=settings,
        )

    if pack_msg:
        _emit(report, "INFO" if pack_ok else "WARNING", pack_msg)

    if pinned_snapshot:
        uv_layer = MinimalUVExecutor.get_uv_layer(obj.data, target_layer)
        if uv_layer is not None:
            try:
                data = uv_layer.data
                n_loops = len(data)
                for li, (u, v) in pinned_snapshot.items():
                    if 0 <= li < n_loops:
                        data[li].uv = (u, v)
                        data[li].pin_uv = True
            except Exception:
                pass

    uv_layer = MinimalUVExecutor.get_uv_layer(obj.data, target_layer)
    if td_mode == 'TARGET_PX_M':
        _emit(
            report,
            "INFO",
            "Coverage scaling skipped: target px/m texel density mode preserves exact physical density."
        )
        cov_ok, cov_msg = True, ""
    elif global_density:
        _emit(
            report,
            "INFO",
            "Coverage scaling skipped: a global texel density target is in use."
        )
        cov_ok, cov_msg = True, ""
    elif state.get("udim_tiles"):
        _emit(
            report,
            "INFO",
            "Coverage scaling skipped: the layout spans several UDIM tiles."
        )
        cov_ok, cov_msg = True, ""
    else:
        cov_ok, cov_msg = MinimalUVExecutor.apply_target_coverage(
            obj.data, uv_layer, settings, island_analysis=state.get("island_analysis")
        )
        if cov_ok and cov_msg:
            _emit(report, "INFO", cov_msg)

    if not cov_ok:
        _emit(report, "WARNING", f"{obj.name}: {cov_msg}")

    refreshed_islands = analyze_islands(state, native=True, report=report)
    if refreshed_islands is not None and refreshed_islands.ok:
        state["island_analysis"] = refreshed_islands
    build_final_report(state, report=report)
    if timings_ms is not None:
        timings_ms["postprocess"] = round((time.perf_counter() - t_post0) * 1000.0, 2)
    return True


def run_pipeline(obj, settings=None, context=None, report=None, global_density=None):
    """
    Runs the full native Intelligent UV pipeline on a single mesh object.

    Returns a structured dict summarizing outcome, geometry, quality metrics,
    warnings, errors, and per-stage timings.
    """
    t_total0 = time.perf_counter()
    timings_ms = {
        "analysis": 0.0,
        "seams": 0.0,
        "unwrap": 0.0,
        "postprocess": 0.0,
        "total": 0.0,
    }
    warnings = []
    errors = []

    def _collect_report(level, msg):
        if msg:
            lvl = str(level).upper()
            if lvl == "ERROR":
                errors.append(str(msg))
            elif lvl == "WARNING":
                warnings.append(str(msg))
        if report is not None and msg:
            report(level, msg)

    if settings is None:
        settings = default_settings()

    uv_layer_name = str(getattr(settings, "uv_layer_name", "SmartUV") or "SmartUV")

    def _blocked_result(obj_name="", faces=0, method="blocked"):
        timings_ms["total"] = round((time.perf_counter() - t_total0) * 1000.0, 2)
        return {
            "ok": False,
            "object": obj_name,
            "uv_layer": uv_layer_name,
            "method": method,
            "unwrap_method_used": "",
            "faces": int(faces),
            "seams": 0,
            "islands": 0,
            "unsolved_islands": 0,
            "fill": None,
            "distortion": None,
            "overlaps": {"real": 0, "checked": 0, "discarded": 0, "gave_up": False},
            "warnings": warnings,
            "errors": errors,
            "timings_ms": timings_ms,
        }

    if obj is None:
        _collect_report("ERROR", "No active object found.")
        return _blocked_result()

    try:
        obj_name = str(obj.name)
        obj_type = getattr(obj, "type", "")
        mesh_data = getattr(obj, "data", None)
    except ReferenceError:
        _collect_report("ERROR", "Object no longer exists.")
        return _blocked_result()

    if obj_type != 'MESH':
        _collect_report(
            "ERROR",
            f"The active object '{obj_name}' is not a Mesh, but {obj_type}.",
        )
        return _blocked_result(obj_name=obj_name)

    if not mesh_data:
        _collect_report("ERROR", "The mesh object does not expose valid mesh data.")
        return _blocked_result(obj_name=obj_name)

    polygons = getattr(mesh_data, "polygons", ())
    face_count = len(polygons) if hasattr(polygons, "__len__") else 0
    if face_count == 0:
        _collect_report("ERROR", "The active mesh has no faces. Select a valid mesh.")
        return _blocked_result(obj_name=obj_name, faces=0)

    if context is None:
        context = getattr(bpy, "context", None)

    view_layer = getattr(context, "view_layer", None) if context else None
    prev_active = None
    switched_active = False

    try:
        if context is not None and getattr(context, "mode", "OBJECT") != 'OBJECT':
            try:
                bpy.ops.object.mode_set(mode='OBJECT')
            except Exception as exc:
                _collect_report("ERROR", f"Unable to switch to Object Mode: {exc}")
                return _blocked_result(obj_name=obj_name, faces=face_count)

        if view_layer is not None:
            try:
                prev_active = view_layer.objects.active
                if prev_active is not obj and obj_name in view_layer.objects:
                    view_layer.objects.active = obj
                    switched_active = True
            except Exception:
                prev_active = None
                switched_active = False

        try:
            if hasattr(obj, "visible_get") and not obj.visible_get():
                _collect_report(
                    "WARNING",
                    f"The object '{obj_name}' is hidden or not visible in the viewport."
                )
        except (AttributeError, TypeError):
            pass

        try:
            if view_layer is not None and obj_name not in view_layer.objects:
                _collect_report(
                    "WARNING",
                    f"The object '{obj_name}' is not present in the current View Layer."
                )
        except (AttributeError, TypeError, KeyError):
            pass

        try:
            modifiers = getattr(obj, "modifiers", ())
            if len(modifiers) > 0:
                _collect_report(
                    "WARNING",
                    f"The object has {len(modifiers)} active modifiers. "
                    "The workflow uses the base mesh."
                )
        except (AttributeError, TypeError):
            pass

        state = analyze_and_plan(
            obj=obj,
            settings=settings,
            context=context,
            report=_collect_report,
            timings_ms=timings_ms,
        )
        if state is None:
            return _blocked_result(obj_name=obj_name, faces=face_count)

        seam_plan = state["seam_plan"]
        seam_count = len(seam_plan.seam_edges)

        if not prepare_write(state, report=_collect_report):
            if state.get("write_aborted"):
                return _blocked_result(obj_name=obj_name, faces=face_count)
            timings_ms["total"] = round((time.perf_counter() - t_total0) * 1000.0, 2)
            return {
                "ok": True,
                "object": obj_name,
                "uv_layer": str(state.get("target_uv_layer") or uv_layer_name),
                "method": "dry_run",
                "unwrap_method_used": "",
                "faces": int(state["mesh_analysis"].face_count),
                "seams": int(seam_count),
                "islands": int(seam_plan.region_count or 0),
                "unsolved_islands": 0,
                "fill": None,
                "distortion": None,
                "overlaps": {"real": 0, "checked": 0, "discarded": 0, "gave_up": False},
                "warnings": warnings,
                "errors": errors,
                "timings_ms": timings_ms,
            }

        def _mark_failed(_name, msg):
            if msg and msg not in errors:
                errors.append(str(msg))

        ok = False
        try:
            ok = run_native_pipeline(
                state=state,
                context=context,
                report=_collect_report,
                mark_failed=_mark_failed,
                global_density=global_density,
                skip_unwrap=False,
                timings_ms=timings_ms,
            )
        except Exception as exc:
            cleanup_failed_uv_layer(state)
            _mark_failed(obj_name, str(exc))
            _collect_report("ERROR", f"Pipeline failed for {obj_name}: {exc}")
            ok = False

        if not ok:
            cleanup_failed_uv_layer(state)

        exec_info = state.get("execution_info") or {}
        resolved_uv_layer = str(
            state.get("target_uv_layer")
            or exec_info.get("uv_layer")
            or uv_layer_name
        )
        island_analysis = state.get("island_analysis")
        fill_result = state.get("fill_result")
        distortion_result = state.get("distortion_result")
        overlap_summary = state.get("overlap_summary") or {
            "real": 0, "checked": 0, "discarded": 0, "gave_up": False
        }

        if fill_result and "island_count" in fill_result:
            island_count = int(fill_result["island_count"])
        elif island_analysis is not None and getattr(island_analysis, "islands", None) is not None:
            island_count = len(island_analysis.islands)
        else:
            island_count = int(exec_info.get("islands_total", seam_plan.region_count or 0))

        timings_ms["total"] = round((time.perf_counter() - t_total0) * 1000.0, 2)
        return {
            "ok": bool(ok),
            "object": obj_name,
            "uv_layer": resolved_uv_layer,
            "method": str(exec_info.get("method", "unwrap" if ok else "blocked")),
            "unwrap_method_used": str(exec_info.get("unwrap_method_used", "") or ""),
            "faces": int(state["mesh_analysis"].face_count),
            "seams": int(seam_count),
            "islands": island_count,
            "unsolved_islands": int(exec_info.get("unsolved_islands", 0)),
            "fill": fill_result,
            "distortion": distortion_result,
            "overlaps": overlap_summary,
            "warnings": warnings,
            "errors": errors,
            "timings_ms": timings_ms,
        }
    finally:
        if switched_active and view_layer is not None:
            try:
                if prev_active is not None and prev_active.name in view_layer.objects:
                    view_layer.objects.active = prev_active
            except (ReferenceError, AttributeError, RuntimeError):
                pass
