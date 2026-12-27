# Changelog

## 1.3.0 - 2026-12-27

**Added**

- **Hard-Surface Tubular & Chamfer Auto-Seam (`hard_surface_seams.py`, `mesh_analysis.py`, `api.py`):**
  - New `HYBRID_HS` ("Hard-Surface Hybrid") `seam_method` combining quad-ring tubular spine detection, curvature/concavity-weighted longitudinal Dijkstra routing, closed genus-1 torus transverse cuts, chamfer/bevel chain grouping, and VSA clustering.
  - Added `hard_surface_tubular` (`True`) and `respect_sharp_edges` (`False`, reading `mesh.attributes["sharp_edge"]` / `!bm_edge.smooth` portably across Blender 4.2–5.3).
- **Physical Texel Density Equalizer (`texel_density.py`, `operators/texel.py`, `operators/batch.py`, `api.py`):**
  - Exact `px/m` and `px/cm` density measurement and scaling (`td_mode`: `RELATIVE` / `TARGET_PX_M`, `td_unit`, `td_target_px_m`, `allow_udim_overflow`), preserving exact physical density without stretching underflow layouts or shrinking overflowing tiles.
  - New `intelligent_uv.get_texel_density` (**Get TD**) and `intelligent_uv.set_texel_density` (**Set TD**) operators with Edit Mode face/island selection support.
  - Added `linked_td_policy` (`FIRST_INSTANCE`, `MAX_SCALE_INSTANCE`, `ACTIVE_INSTANCE`, `AVERAGE_INSTANCES`) for linked mesh datablocks in batch mode.
- **Pure-Python/NumPy Bitmask Concave Packer (`packer.py`, `orientation.py`, `uv_executor.py`, `udim.py`):**
  - `uint64` scanline bitmask packer (`pack_engine`: `AUTO`, `BLENDER`, `BITMASK`; `pack_grid_size`: `256`, `512`, `1024`) with conservative sub-cell rasterization, native hole-filling inside concave islands, separable 1D margin dilation, multi-angle pre-orientation (`candidate_pack_angles`), and `respect_pinned_uvs` canvas pre-marking.
- **Trimsheet, Strip Straightening & UDIM Parity (`trimsheet.py`, `straighten.py`, `udim.py`, `operators/trim.py`, `ui.py`):**
  - Trimsheet band list (`IntelligentUV_TrimBandItem`), stdlib SVG/JSON import (`intelligent_uv.load_trimsheet_svg`), band add/remove operators, and `intelligent_uv.fit_to_trimsheet` (`FIT`, `TILE_U`, `TILE_V`, `RADIAL`, `PACK_INSIDE_TRIM`).
  - Arc-length strip straightening mode (`straighten_mode`: `GRID` / `TRIM_STRIP`) with `align_boundary_edges` for tapered and curved quad strips.
  - UDIM `MaterialTileRule` (`PIN_TILE`, `GROUP_TOGETHER`, `ISOLATE` via `udim_material_rules`), `udim_auto_spill`, and cross-tile texel density parity pre-pack + uniform safety rescale when `preserve_scale=True`.
- **CI Workflow (`.github/workflows/ci.yml`):** dynamic discovery of all `tests/test_*.py` suites alongside `smoke_test.py` and `pipeline_test.py`.

**Fixed**

- **Anisotropic Object Scale TD Bug (`texel_density.py`, `mesh_analysis.py`):** replaced `max(|scale|)^2` with vectorized exact per-face world-space areas (`compute_world_face_areas`), eliminating density errors on non-uniformly scaled meshes such as `(1, 1, 10)`.

## 1.2.2 - 2026-12-16

**Improved**

- Torus topology unwrap: smooth-surface planner routing and boundary-cut completion. Organic Torus 48x24 (SLIM): mean angle error 21.0 -> 3.38 deg (Smart UV Project: 7.18 deg), max 30.1 -> 12.0 deg, coverage 34.4% -> 84.5%, 2 islands, 0 flipped faces. Suzanne 7.17 -> 4.52 deg, bevelled prop 3.83 -> 3.24 deg.
- New suite tests/test_torus_topology_unwrap.py (5 checks).

## 1.2.1 - 2026-12-15

**Fixed**

- **Checker & Stretch Map hardening (`checker.py`, `operators/check.py`):**
  - Preserved and restored both `DATA`-linked and `OBJECT`-linked material slots (`iuv_checker_obj_backup`) across linked duplicates without corrupting shared mesh slots.
  - Replaced invalid `mesh.materials.remove(...)` with `mesh.materials.pop(index=-1)` and padded missing slots before assignment.
  - Protected single-user materials with `use_fake_user = True` while Checker is active (restored on disable) so materials survive `.blend` save/reload.
  - Saved and restored previous `color_attributes.active_color` around Stretch Map toggles, deduplicated linked meshes in `toggle_stretch_overlay`, and handled Edit Mode cleanly.
  - Flushed Edit Mode geometry via `obj.update_from_editmode()` before `Check Mesh` and batch `global_target_density`.
- **Unwrap, Recovery, Orientation & Distortion hardening (`api.py`, `recovery.py`, `distortion.py`, `orientation.py`, `uv_executor.py`, `mesh_analysis.py`, `operators/external.py`):**
  - `_reunwrap_island` now uses isolated BMesh face selection inside Edit Mode so prior vertex/edge selections never leak into unrelated islands.
  - `_repair_accepted` compares global `flipped_after < flipped_before` and guards zero-distortion baselines.
  - Added `math.isfinite` guards across `recovery.py`, `distortion.py`, and `orientation.py`, clamped `_segment_sets_cross` grid traversal to indexed bounds, and made `world_up_angle` scale-invariant with world-space area weighting.
  - Enforced exact `respect_pinned_uvs=True` preservation (`0.00` delta) across all post-unwrap passes (`straighten`, `texel_density`, `orientation`, `pack`, `apply_target_coverage`).
  - Allowed disconnected-quad meshes (0 shared interior edges with valid boundary edges, such as modular panels/decals/foliage cards) to unwrap cleanly instead of blocking analysis.
  - Preserved `margin` in Blender 4.2 SLIM fallback cascade, flushed Edit Mode on `_edit_mode` exit, and pushed an explicit undo step when modal RizomUV finishes.
- **Torus & closed smooth-surface topology unwrap (`api.py`):**
  - Routed smooth closed surfaces (`max(angles) < CurvatureEstimator.HARD_EDGE_FLOOR_DEG` with `auto_parameters=True`, after the `break_angle < 12.0` uniform-dihedral check) to the seam planner + `RegionSplitter` instead of shattering into VSA micro-clusters (`32x16` Torus: `116 -> 2` islands, `3.17°` mean distortion, `78.4%` UV coverage, `4x` faster).
  - Added post-split and post-symmetry `seam_topology.complete_analysis_boundary_cuts` completion so open half-torus tubes receive longitudinal cuts into clean topological disks (`Organic Torus 48x24` SLIM: mean angle distortion `20.76° -> 3.38°` vs Smart UV `7.18°`, max `70.13° -> 12.01°`, UV coverage `53.3% -> 84.5%`, `0` flipped faces, `0` overlaps).

**Tests & Benchmarks**

- Added `tests/test_real_world_stress_v120.py` (`13/13` real-world production stress tests + quantitative BEFORE/AFTER benchmark vs Blender Smart UV Project).
- Added `tests/test_torus_topology_unwrap.py` (`5/5` checks covering `48x24` SLIM and `32x16` AUTO torus unwraps, non-symmetric split completion, closed-torus `seam_topology` contract, and native-token hygiene).
- Full regression: **341/341 checks pass across 59 suites** (`0` failures).

## 1.2.0 - 2026-12-14

**Added**

- **SLIM (`MINIMUM_STRETCH`) Unwrap Solver** (`uv_executor.py`, `properties.py`, `presets.py`, `api.py`, `ui.py`): new `unwrap_method` (`AUTO`, `ANGLE_BASED`, `CONFORMAL`, `MINIMUM_STRETCH`), `unwrap_no_flip` (`True`), `slim_iterations` (`10`), and `use_subsurf_data` (`False`) controls; `"Organic"` preset uses `MINIMUM_STRETCH` with automatic cascading `try/except` fallback to `ANGLE_BASED` on Blender 4.2 LTS.
- **1-Click Checker Material Toggle & Viewport Stretch Overlay** (`checker.py`, `operators/check.py`, `ui.py`): pure-`bpy` `COLOR_GRID` / `UV_GRID` checker matching `texture_resolution_mode` with exact JSON backup/restore of original material slots and per-polygon `material_index` (deduplicated across linked mesh datablocks), plus `IUV_Stretch_Map` corner color attribute toggle.
- **Flipped UV / Intra-Island Self-Fold Detection & Auto-Repair** (`distortion.py`, `recovery.py`, `api.py`, `ui.py`): signed 2D shoelace winding check (`detect_flipped_faces`) reported in `DistortionResult` and Sidebar *Last Run Summary*; relief-cut recovery prioritizes flipped islands with local `no_flip=True` re-unwrap and rollback protection.
- **World Z-Up / Gravity Align Orientation, Pack Rotation Mode & Respect Pinned UVs** (`orientation.py`, `uv_executor.py`, `properties.py`, `presets.py`, `api.py`, `ui.py`): `orient_mode` (`MIN_AREA`, `WORLD_Z_UP`, `NONE`) using a world-space 3D-to-UV Jacobian (accurate under rotation and non-uniform scale), `pack_rotation_mode` (`ANY`, `CARDINAL`, `AXIS_ALIGNED`, `NONE`), and `respect_pinned_uvs` (`pin=True, pin_method='LOCKED'` with 4.2 fallback).

**Fixed**

- `uv_executor.py`: `MinimalUVExecutor._edit_mode` activates `obj` on `view_layer` (restoring previous active in `finally`) and `execute_unwrap` steps out of Edit Mode before `ensure_uv_layer` so programmatic calls from Edit Mode or on non-active objects succeed cleanly.
- `api.py`: `_reunwrap_island` re-fetches `uv_layer` after Edit/Object mode switches to prevent stale CustomData references and safely handles Edit Mode entry.

**Tests**

- Added 5 new suites: `tests/test_slim_unwrap.py` (11), `tests/test_checker.py` (6), `tests/test_flipped_uv.py` (5), `tests/test_orient_pack.py` (13), and `tests/test_v120_bug_hunt.py` (22).
- Full regression: `323/323` checks pass across `57` suites on Blender `5.2.0 LTS`, UI probe `102` labels IT/EN `flagged=0` (`0` errors), and `G3_NATIVE OK`.

## 1.1.0 - 2026-12-12

**Added**

- Sidebar **Last Run Summary** card in `ui.py` (`api.LAST_RUN_SUMMARY`): displays the latest unwrapped object, target UV layer, island count, UV fill percentage (with multi-tile count on UDIM layouts), and verified overlap count right under the action buttons.
- Proactive `8/8 UV layers full: free a slot first` alert in the Sidebar (`ui.py`) whenever creating a new target UV layer or UV backup would exceed Blender's 8-UV-map limit.

**Fixed**

- Silent data loss at Blender's 8-UV-layer cap (`api.prepare_write`, `uv_executor.backup_uv_layer`): when `backup_uv_layer=True` and the mesh already holds 8 UV layers without an existing `<name>_backup`, `prepare_write` now aborts cleanly with an explicit error before overwriting the existing UV layer or marking seams.
- Leftover seams on failed runs (`api.prepare_write`, `api.cleanup_failed_uv_layer`): `prepare_write` verifies UV layer capacity up front and snapshots `pre_write_seams`, restoring pre-run edge seams if the subsequent unwrap fails.
- Misleading error message at the 8-UV-layer limit in `MinimalUVExecutor.ensure_uv_layer` (`uv_executor.py`): `uv_layers.new()` returning `None` now raises a clear `"Mesh already has the maximum of 8 UV layers"` error instead of `"exists but could not be made active"`.
- Multi-object non-destructive Preview (`operators/preview_ops.py`, `operators/batch.py`, `ui.py`): with `All Selected Objects` (`process_selected=True`), `Preview` now captures backups across every unique selected mesh, restores the original active object at the end of the batch, and `Apply` / `Discard` plus the Sidebar `Preview waiting` banner track all pending meshes in the View Layer even if the active object changes.
- `Unwrap` and `Preview` `poll()` (`operators/run.py`, `operators/preview_ops.py`) now stay enabled when `All Selected Objects` is active and at least one selected object is a Mesh, even if the active object is an Empty, Armature, or `None`.
- Native Blender Extensions manifest (`build_extension_native.ps1`) now scopes `permissions.files` to `"Save user presets"`, matching the removal of `manual_io.py` from the Blender-only artifact.

**Tests**

- Added `tests/test_v110_guards_and_preview.py` (4/4 checks covering 8-UV-layer data-loss guard, zero leftover seams on failed `CREATE_NEW`, multi-object `Preview -> Discard` + active object restore, and non-mesh active object batch execution + `LAST_RUN_SUMMARY`).

## 1.0.0 - 2026-12-05

**Added**

- Single programmatic entry point (`api.py`) with `default_settings()` and `run_pipeline(obj, settings=None, context=None, report=None, global_density=None) -> dict`. Both `operators/run.py` (`NativePipelineMixin`) and `tools/benchmark_uv.py` now share this core instead of duplicating pipeline wiring.
- Single-material UDIM support in `udim.py`: `assign_balanced()` distributes islands across tiles by UV area, and `pack_per_tile()` packs each tile independently into `[0, 1]^2` (with a pure-Python 2D shelf-packer fallback when `bpy.ops.uv.pack_islands` is unavailable headless) and equalizes cross-tile texel density before applying integer tile offsets.
- Explicit UV layer ownership controls in `properties.py`, `ui.py`, and `presets.py`: `uv_layer_choice` enumerates existing UV layers on the active mesh plus `+ Create New...`, and `uv_layer_mode` (`IN_PLACE` vs `CREATE_NEW`) sets whether to overwrite in place (with backup) or create a unique layer (`SmartUV.001`, etc.). Added `backup_uv_layer`, `uv_layer_name`, and `uv_layer_mode` to `PRESET_KEYS`.
- Failed-run cleanup: if a run fails after creating a new UV layer in `CREATE_NEW` mode (or for a missing layer name), `cleanup_failed_uv_layer` removes the partial layer and restores the previous `active_index`.
- Duplicate-copy detection in `__init__.py` (`_find_other_loaded_copy()`): `register()` scans `sys.modules` by package folder and add-on name without touching `bpy.data.scenes` and prints a restart warning naming the conflicting directory.

**Changed**

- `MinimalUVExecutor.apply_target_coverage` (`uv_executor.py`) now measures real polygon UV area fill inside `[0, 1]^2` and iterates uniform scaling (up to 4 refinement passes, clamped strictly inside `[pad, 1 - pad]`) toward `target_coverage`, reporting both actual measured fill and `bbox_scale` instead of claiming bounding-box scaling reached 95% coverage.
- `BatchQueueMixin` (`operators/batch.py`) deduplicates selected objects by mesh datablock pointer rather than `obj.name`, computes `texel_density.global_target_density` over unique meshes, warns when linked duplicates share a mesh with differing non-uniform `obj.scale`, and reports both object and unique mesh counts (`N objects, M meshes`).
- `DistortionAnalyzer.analyze` (`distortion.py`) sets `ok = False` and `partial = True` whenever `nonfinite_faces > 0`, while keeping finite sub-metrics readable in `api.py` and `operators/native.py` alongside the non-finite exclusion warning.
- `DistortionAnalyzer.measure_fill` (`distortion.py`) reports per-tile coverage as the headline `"coverage"` (`coverage_per_tile`) and stores the multi-tile sum in `"coverage_sum"`.
- `DistortionAnalyzer.find_real_overlaps_detailed` enforces boundary/corner admissibility (`_is_admissible_boundary`, degree-2 interior probes) and verifies positive 2D triangle intersection area (`_islands_share_uv_area`), counting rejected/inadmissible candidates separately in `discarded`.
- Preview capture/apply/discard (`preview.py`, `operators/preview_ops.py`) stores the resolved target layer and `created_by_preview` flag on the mesh so `Apply` and `Discard` operate on the exact layer created or written by that preview.
- CI workflow (`.github/workflows/ci.yml`) now runs all 51 headless suites in `tests/` across Blender `4.2.23` and `5.2.3` (`ubuntu-latest` + `windows-latest`), plus `package` and `native-gate`.

**Fixed**

- Mirrored copies of symmetric and asymmetric islands in `stacking.py`: `_corner_candidates` now swaps `s_prev` and `s_next` when `direction == -1`, and `_island_corner_assignment` uses bounded backtracking instead of stopping greedily on the first ambiguous face corner.
- `udim.assign_by_material` no longer drops materials past `udim_max_tiles` (which previously left excess islands unpacked and overlapping in tile 1001); excess material groups now wrap onto `0 .. max_tiles - 1` so every island is packed cleanly.
- `api.run_native_pipeline` refreshes `state["island_analysis"]` after packing, UDIM offsetting, and coverage scaling before running `build_final_report`, so overlap detection checks final UV bounding boxes instead of stale pre-pack coordinates, and `island_extraction._uv_area_and_stats` skips non-finite UV loops.
- `api.run_pipeline(..., dry_run=True)` returns the resolved target UV layer name (`SmartUV.001` in `CREATE_NEW` mode) rather than the unresolved base name.
- `tests/test_native_uv_baseline.py` switches `pack_islands` from `margin_method='FRACTION'` (which hangs Blender 5.2.0 LTS on a 6-island cube) to `margin_method='SCALED'`.
- `udim.pack_per_tile` and `texture_sets.pack_per_material` temporarily disable `tool_settings.use_uv_select_sync` and isolate tile/material faces directly in `bmesh` face mode without upward vertex selection flush (replacing stale Object-mode `mesh.polygons` selection counts and headless-failing `uv.select_all` calls).
- `symmetry.apply` now protects `material_analysis.material_boundary_edges` when `separate_by_material` is enabled, so mirroring seams on meshes with asymmetric material slots never removes a material cut and merges two materials into one island.

**Tests**

- `TOTALE_SUITE passati=260 falliti=0 totale=260 suite=51` on Blender 5.2.0 LTS (`smoke_test.py` 14/14, `pipeline_test.py` 13/13, `test_version_consistency.py` 4/4).
- New and updated regression suites: `tests/test_api_pipeline.py` (5/5), `tests/test_batch_mesh_identity.py` (2/2), `tests/test_duplicate_copy_warning.py` (2/2), `tests/test_overlap_admissibility.py` (4/4), `tests/test_target_coverage_fill.py` (2/2), `tests/test_texture_sets.py` (3/3), `tests/test_udim_single_material.py` (4/4), `tests/test_uv_layer_ownership.py` (7/7), plus mirrored asymmetric trapezoid coverage in `tests/test_stacking_geometry.py` (5/5).

## 0.40.1 - 2026-12-03

**Changed**

- Removed the Discord profile link from the License & Credits popup.
- Added `support = "https://github.com/PieroFra/intelligent_uv/issues"` to
  `blender_manifest.toml`.
- Simplified `register()` and `unregister()` in `__init__.py` to register and
  unregister classes and `Scene.intelligent_uv_settings` directly without
  iterating over `bpy.data.scenes` or maintaining custom reload bookkeeping.

## 0.40.0 - 2026-12-01

**Fixed**

- A second `register()` no longer frees the scene `PropertyGroup` while a live
  handle still points at it: Blender crashed with `EXCEPTION_ACCESS_VIOLATION`
  when a batch held `scene.intelligent_uv_settings` across the call. The
  pointer, its class and its recorded registration are now kept when they
  already match, and cleared by `unregister()`.
- The "another copy of the add-on is still loaded" guard now fires: it compared
  `bl_idname`, while Blender registers Python classes under their RNA
  identifier, so the restart notice was never printed and two versions could
  mix silently.
- `unregister()` clears `_registered_classes` instead of leaving 18 entries that
  the next `register()` tries to unregister again.
- Preview discard/apply no longer claims the mesh is "back as it was" when only
  part of the restore succeeded, and the exact backup layer is deleted only when
  everything came back.
- A failed FBX import leaves no extra UV layer, no renamed layer and no emptied
  selection; a failed import-last is side-effect free.
- Export FBX refuses a mesh with no faces (or no vertices) before writing a file
  and before launching the external editor.
- Quad-strip straightening no longer fails on every run: the operator passed a
  two-argument report callback where `straighten.py` calls it with one, so the
  pass always ended in `TypeError` and reported "failed".
- `ContextGuard` warnings (hidden object, not in the view layer, active
  modifiers) are reported instead of being swallowed.
- `AutoParameters` states when the [12, 50] clamp replaced the Otsu estimate
  instead of presenting the clamp as a measurement (same `clamped` field as the
  curvature estimator).
- An island plan returned by the merger is adopted only when its mask lengths
  match the plan; otherwise the seams planned before the merge are kept, with a
  warning, instead of writing a partial seam set and reporting success.
- UDIM coverage is reported per tile: `measure_fill` exposes `tiles` and
  `coverage_per_tile` and the operator prints "54.0% ... (per tile over 3
  tiles)" instead of summing tiles into "162.0% of the UV square covered".
- `find_real_overlaps` reports the overlaps it used to miss (islands stacked
  exactly on top of each other, nested flush on a border, vertex-on-edge
  shifts) using an interior probe instead of a border vertex.
- Interior UV seams inside one island record no longer open its outline: the
  boundary extraction keeps one copy per side, so the even-odd probe stops
  answering at random. That random answer was the source of four "genuine
  overlaps" on a relief-cuts layout whose real intersection is 0.0 UV².
- `DistortionAnalyzer.analyze` refuses non-finite UV or vertex data instead of
  reporting `ok=True` with "Texel density spread 0.0%" and `nan` bounds.
- `Preflight` reports a blocker when the mesh analysis failed instead of
  answering "Mesh is clean: nothing found that would spoil the unwrap."
- `stacking` no longer tears the islands it stacks: face and corner matching is
  geometric, the post-copy check is independent (UV continuity and per-face
  shape, with rollback) instead of re-reading what it just wrote, and the island
  signature carries shape, so a flat 2x1 and a 90° folded pair stop being
  "identical".
- `texel_density` converts the world-space target to mesh-local areas, so two
  objects with different object scale stop receiving 4x different densities, and
  it declares the islands whose scale hit the 0.05..20 clamp instead of
  claiming a clean normalisation.
- `uv_executor` and `recovery` judge "unsolved islands" against the median
  density instead of an absolute ratio, so a large-scale mesh is no longer
  reported as "unwrap failed to solve 1 of 1 island".
- `straighten` skips tapered quad grids instead of forcing one cell size on
  them: area dispersion on a tapered strip went from 1.0 to 6.04.
- `SeamPlanner.plan` is idempotent: planning again on a mesh that already
  carries the planned seams returns the same set (551 seams / 114 regions on
  Suzanne, was 584 / 122 on the second run). The seed is no longer pruned before
  the planner's own cuts.
- `symmetry.apply` reports what it removes and restores the topology cuts the
  mirroring dropped (15 on Suzanne): the message names added, removed and
  restored seams, and `plan.seam_edges` is derived from `is_seam` so it cannot
  fall out of step.
- Presets: applying a preset resets the keys it does not carry (Hard Surface
  after Game Asset 1K produced 40 clusters instead of 220), `auto_parameters` is
  part of the preset so the automatic derivation stops overwriting the preset's
  own VSA numbers, and a saved preset keeps the 11 settings it used to drop
  (`symmetrize_seams`, `orient_islands`, `stack_duplicates`, `use_udim`, …).
- `distortion_relief_cuts`, `straighten_quad_strips` and `rizomuv_args` are
  reachable from the panel: two UV-rewriting passes were always on with no
  control anywhere.

**Changed**

- `CurvatureEstimator.estimate` now says when the range clamp replaced the
  statistical threshold: the result carries `clamped` (`""`, `"min"`, `"max"`)
  and the message reads e.g. `Auto curvature: 15.0 degrees (otsu, raised to the
  15.0 degree floor, 15660 edges, range 0.0-52.9)`. Before, a mesh whose Otsu
  split landed below 15 degrees (11.0 on a 7.8k-face organic mesh, 6.0 on the
  same mesh subdivided once more) reported a threshold of 15 with no sign that
  the number was no longer the estimate. The diagnostic operator repeats the
  caveat (`operators/diagnose.py`). Regression coverage:
  `tests/test_curvature_otsu.py::test_soglia_sotto_il_floor_dichiarata` and
  `tests/test_operators_diagnose_preview.py::test_curvature_clamp_note`.
- `tests/test_overlap_containment.py` carried a check whose geometry was wrong
  (`check_touching_border_not_overlap` compared an island that sat *inside* the
  outer outline, 0.09 UV² shared, while its comment said outside): it now uses
  an adjacent island that shares 0 UV².

**Tests**

- `TOTALE_RELEASE passati=204 falliti=0 totale=204 suite=43` on Blender 5.2.0
  LTS, one `RISULTATO` line per suite. Release gate:
  `VERDICT_VERIFIED | VERIFY_OK | passed=14 | failed=0 | diff=2 |
  index=UPDATED | task=rel-040 | run=20261202001157-085cddc0 |
  verdict_file=MATCH`.
- `tests/test_version_consistency.py` (4 checks) keeps `bl_info`, the manifest,
  the CHANGELOG heading and the README badge on the same version.

## 0.39.0 - Relief cuts, quad-strip straightening, overlap false-positive fix, clean Native ZIP

**Added**

- Distortion-guided relief cuts: regions whose UV layout pinches get an extra
  cut on the highest-distortion path, with reproducible benchmark tooling
  (`tools/benchmark_uv.py`).
- Quad-strip UV island straightening in the Native pipeline.

**Fixed**

- Overlap detection no longer flags islands that merely touch along shared
  borders or seams: the containment probe of `DistortionAnalyzer` now reads
  on-boundary points as outside, while true containment (strictly interior)
  and edge-crossing overlaps stay detected. On the G1 rifle asset the raw
  overlap count drops from 59,363 false pairs to 0 at region granularity.
  Regression coverage added in `tests/test_overlap_containment.py` (7 checks).

**Changed**

- The Native (Blender Extensions) edition ships a clean Blender-only ZIP with
  no RizomUV residues and `EXTERNAL_ENGINE_ENABLED = False`.
- Verified on Blender 5.2: full test suite green, native build, clean-install
  gate G3 and full packaging all pass.

## 0.36.3 - Planar cut for smooth regions instead of the angular mosaic fallback

- `RegionSplitter.split` now closes smooth regions (regions with
  `max_angle < 30 degrees`) with a clean planar cut on the region mid-plane.
  The previous angular fallback was cutting one segment at a time, producing a
  mosaic-like fragmentation on spheres and other curved surfaces; the planar
  cut yields one coherent seam per region.
- `test_default_pipeline_sphere.py` asserts are tightened: the smooth-sphere
  pipeline must now produce 1 to 4 islands and 1 to 64 seam edges, and fails
  outside those bounds.
- No other functional changes: seam marking, UV execution and the RizomUV
  bridge are untouched.

## 0.36.2 - Packaging cleanup: no debug scripts, native edition without tests

- Packaging only. Removed a temporary debug script that had leaked into the
  0.36.0/0.36.1 packages, and excluded the `tests/` folder from the native
  (Blender Extensions) edition, which now ships runtime files only.
- No functional changes: the RizomUV modules remain excluded from the native
  edition with `EXTERNAL_ENGINE_ENABLED = False`, and the full GitHub edition
  is unchanged.

## 0.36.1 - Unwrap-failure reporting, texture set UV coordinates, defensive Otsu and a larger test suite

**Fixed**

- Unwraps that Blender leaves unsolved are now detected and reported instead
  of passing silently.
- Texture sets now report UV coordinates inside the tile they belong to.
- VSA clustering falls back to the seam planner on meshes with uniform
  dihedral angles, where clustering yields no usable islands.
- The Otsu threshold is now defensive (no crash on degenerate inputs), and
  the threshold is no longer clamped on smooth meshes.

**Changed**

- Test suite grew from 9 to 29 suite files with **passed=146, failed=0**
  (task `iuv-tests-full-1112-d`, run `20261112233741-2c298558`, 2026-11-12).

## 0.36.0 - Hardened _EnglishLayout proxy, dedicated Italian UI & Credits test suite, and aligned verification records

**Fixed**

- `_EnglishLayout` (`ui.py`), the translator proxy that keeps the panel in
  English, now also intercepts `grid_flow`, `column_flow` and `menu_pie` (the
  row/children factories used by the batch queue and the popup), the six extra
  text-adding methods (`label`, `text`-style calls across pop operators,
  warnings, quick guide rows and links), and guards the `icon_only` call paths
  so no technical term escapes translation on non-English Blender settings.

**Added**

- Pipeline suite: the 13th check `pipeline_english_ui_and_credits` is now a
  dedicated Italian UI and Credits suite: it draws the main panel and the
  License & Credits popup on a spy layout with an Italian language set and
  asserts `translate=False` on every text call.
- `VERIFICATION.md`: the release verification record for the packaged ZIP
  (artifact hashes, clean-install results, suite outcomes).

**Changed**

- Verification counts aligned across README, CHANGELOG and VERIFICATION:
  smoke 14/14, regression suite 68/0 on 0.36.0 (task
  `iuv-robust-regression-1108-a`, run `20261108215801-bc565270`;
  the pipeline suite was not re-run on 0.36.0),
  and the UI probe reporting 88 unique static labels measured with
  `blf.dimensions` (flagged=0) in Italian and English.

## 0.35.0 - UDIM tiles verified, seam pinning verified, global texel density across a batch, RizomUV bridge verified

All four feature items tracked in `ROADMAP.md` section 8.2 (F1, F2, F3, F4)
are verified now. F2 is closed: the headless bridge contract passes, and the
operator verified the automated bridge in a real desktop session on Blender
5.2.0 LTS with RizomUV 2025.0.117 in all three modes (Auto, Live Link, Lua
Script) on 2026-10-25.

**Added**

- Pipeline suite grew from 7 to 13 checks with six new cases:
  `pipeline_udim_multi_tile`, `pipeline_seam_preservation`,
  `pipeline_edit_mode_guard`, `pipeline_global_texel_density`,
  `pipeline_link_bridge_contract`, `pipeline_english_ui_and_credits`.
- Global texel density across a batch: `texel_density.normalize(...,
  target_density=None)`, `texel_density.world_area()` and
  `texel_density.global_target_density()`; `operators/batch.py::_init_batch(queue,
  context=None)` computes `self._global_density`, and `operators/native.py`
  passes it to the normalization and skips coverage scaling while it is active
  (scaling each object on its own would rescale every object).
- New **License & Credits** button in the main panel (`intelligent_uv.show_info`,
  `ui.py`): popup with the author (Pierfrancesco Diodato), the licence
  (GPL-3.0-or-later), a quick guide, one-click links to the GitHub repository,
  the Discord profile and the full GPL-3.0 text, and openers for the local
  README.md, CHANGELOG.md and LICENSE files.
- The panel is drawn fully in English whatever the Blender language:
  `_EnglishLayout` (`ui.py`) wraps the layout so technical terms are never
  part-translated, which was producing mixed-language labels on non-English
  setups.
- Live Link options exposed in the panel: under **Advanced > Tools**, inside
  the **RizomUV Bridge (Windows)** box, **Optimize in RizomUV** (`link_optimize`,
  on by default) and **Keep RizomUV Open** (`link_keep_open`, off by default),
  beside the mode selector and the Live Link availability probe.

**Verified** (headless, Blender 5.2.0 LTS, build hash `fbe6228777e7`)

- F1 UDIM/multi-tile: `pipeline_udim_multi_tile` PASS. 3 tiles (1001, 1002,
  1003), 6 faces over 3 material groups, every face inside its assigned tile,
  no tile collision, determinism drift `0.00e+00` on re-run.
- F3 seam pinning: `pipeline_seam_preservation` PASS (2/2 seams preserved
  after unwrap, UVs finished) and `pipeline_edit_mode_guard` PASS (operator
  invoked in Edit Mode returns to OBJECT without exceptions, 12 seams marked).
- F4 global texel density: `pipeline_global_texel_density` PASS. World area
  6.000 vs 24.000, target 0.041667 (max_area 24.000), density reached 0.0417
  on both objects; the local non-global densities were 0.1085 vs 0.0271, about
  4x apart, which is the spread the global target removes.
- F2 RizomUV automated bridge: `pipeline_link_bridge_contract` PASS plus the
  operator's desktop verification of 2026-10-25 on Blender 5.2.0 LTS with
  RizomUV 2025.0.117: **Live Link** through the official `RizomUVLink` socket
  API, **Lua Script** through the `-cfi` launch (which executes `ZomQuit` at
  the end of the generated script in desktop sessions, or is stopped at
  `rizomuv_timeout` if headless), and **Auto** picking the live link first and
  falling back to the script engine. In the panel, the probe
  `ensure_link_on_path` now runs before the availability check, so the "Live
  link available" label (or the reason shown instead) reflects the real state
  of `rizomuv_path`.
- UI probe: **86 panel labels measured
  with `blf.dimensions`, flagged=0** in Italian and English; screenshots kept in
  the local temporary folder.
- Suites: pipeline **13/13**, smoke **14/14** in the headless runs. Full
  verification green for this entry.

**Known limits**

- F2 evidence classes: the headless contract check verifies the contract only
  (`unavailable_reason()` non-empty, `prepare()` rejects cleanly with
  `RuntimeError` when the link module is missing, `_build_steps` produces the
  expected 6 steps with 5 `Set` calls (UsePixelUnit True, Scaling.Mode 0), and
  `link_optimize=False` drops the `optimize` step); the real round trip in all
  three modes is the operator's class (c) desktop verification of 2026-10-25
  recorded above. Together they close F2, marked **PASS (desktop + headless
  contract)** in `ROADMAP.md` section 8.2.
- The suites run on primitives and synthetic multi-material setups, not on the
  gate asset; G1 stays open (`ROADMAP.md` section 3).

## 0.34.0 - Registration is idempotent; face reads portable; overlap checked per region; author and licence recorded

This is the baseline `bl_info` declares. Two limits apply to this entry, and
both are deliberate:

- There is **no 0.18.0 to 0.33.0 history in this file**; the repository begins
  with a single import commit of 0.34.0. Nothing about that span is written here
  because nothing about it can be read from the tree.
- Work that `README.md` describes for this version without a test or a log
  behind it (the island-grouping and post-unwrap timings, the nested-island
  containment fix, the Otsu crease-threshold fix) is recorded in `ROADMAP.md`
  section 2 as **reported, not reproduced**. It is not repeated here as a
  released change until Phase 1 reproduces or refutes it.

**Fixed**

- `register()` is now callable more than once in the same session. The guard
  looked for registered classes under `cls.__name__`, but operators are
  registered under `bl_idname`, so the second call failed part-way and left the
  scene without `Scene.intelligent_uv_settings`. The module now records what it
  registered (`_registered_classes`), removes that list before registering
  again, looks each class up under the name Blender actually uses
  (`_registered_name`) and detaches the Scene pointer before the
  `PropertyGroup` behind it is replaced. Scene settings are snapshotted before
  the pointer is dropped and written back after it is re-attached.
- Face centres and normals are now read portably across Blender 4.2 and 5.2.
  Both were read behind a `hasattr(value, "__iter__")` guard that a
  `mathutils.Vector` does not satisfy on every build (5.2 reports none), and
  the guard failed silently: the analysis kept its all-zero default centres and
  a `(0, 1, 0)` fallback normal per face without a word. With every centre at
  the origin, symmetry detection hashed all faces into a single bucket and
  degraded to comparing every pair, and the seam planner's concave-edge
  preference had no position to work with. The reads are now indexed
  (`value[0..2]`) inside `try/except`, and each pass appends one aggregated
  warning naming how many of the mesh's faces could not be read.
- Overlap verification on the external path now runs at seam-region
  granularity instead of mesh-component granularity. `_analyze_islands`
  validates the planner's per-face `region_ids` against the polygon count and
  uses them whatever the path, since they survive the RizomUV round trip; it
  warns explicitly when it has to fall back to mesh components. Component
  outlines merged unrelated seam regions into a single polygon, which made the
  candidate and containment check of the overlap test meaningless on
  multi-component meshes.

**Changed**

- `bl_info["author"]` is `Pierfrancesco Diodato` instead of the placeholder
  `"Your Name"`.
- Distribution terms are recorded instead of assumed: `LICENSE` states
  GPL-3.0-or-later, `THIRD_PARTY.md` inventories what comes from elsewhere (two
  development scripts carried over from the sibling ACTD project, and
  `RizomUVLink`, MIT and **not vendored**), and `README.md` carries a *License &
  attribution* section pointing at both. The licence states the terms of
  distribution; it is not proof of title over every line, and `THIRD_PARTY.md`
  says so itself.

**Verification**

- Smoke suite (headless): **14 checks, 14 passed, 0 failed** on
  Blender 5.2.0 LTS (hash `fbe6228777e7`, built 2026-07-14), unchanged by the
  fixes in this entry. The `doppio_register` and `re-register` checks are the
  ones that exercise the registration fix.
- Pipeline suite (headless), same build:
  **7 checks, 7 passed, 0 failed**: three negative paths (no active object,
  non-mesh object, empty mesh) plus the native pipeline on cube, cylinder and
  sphere, with UV-range, density and angle assertions.
- Scope of the two suites: the smoke suite covers compilation, import,
  `bl_info`, registration and re-registration, the Scene pointer,
  class/operator/property counts, the panel and unregister; the pipeline suite
  covers the native pipeline on primitives only. Neither executes the
  external/RizomUV path, and neither runs on the gate asset.
- Release gates are **not** closed by these suites. G1 and G3 have dated
  headless exploratory runs (2026-10-23) that are non-gate by the project rule;
  G2 needs an interactive desktop session with RizomUV. The evidence and the
  remaining work are listed in `ROADMAP.md` §3.1.

**Formal gate closure**

- **G2 PASS (2026-10-23, RizomUV 2025.0.117, match 500/500).** Manual round
  trip on Suzanne (Blender GUI + RizomUV): Export & Open, unfold and pack in
  RizomUV, save, Import UV from FBX: layer `SmartUV`, 500/500 faces matched,
  1968 loops written, 0 unmatched, backup layer `SmartUV_backup` created.
  Class (c) verdict, registered in `ROADMAP.md` §3/§3.1.
- **G3 PASS (2026-10-23, Blender 5.2.0 LTS fbe6228777e7, ZIP sha256
  df81d098...93a1.** Clean install lifecycle on a fresh configuration: install,
  restart, enable (Intelligent UV panel populated, Check Mesh clean), disable,
  re-enable, restart, enable, remove: no traceback at any step. Blender 4.2
  LTS branch: NOT EXECUTED (4.2 LTS absent on this machine). Class (c) verdict,
  registered in `ROADMAP.md` §3/§3.1.

## 0.17.2 - Nothing ever lands outside the 0-1 tile

**Fixed**

- UVs overflowing the tile after a RizomUV run: when the layout does not
  fit, RizomUV's packer grows the packing box instead of shrinking the
  islands, and the post-layout scaling that would force a fit
  (`LayoutScalingMode`) is not reachable through the 2025.0 link API
  (rejected in `Global`, absent from the RootGroup/Tile property tables).
  `import_uvs_from_fbx` now checks the copied UVs against the tile and
  uniformly rescales and recentres the layout into it (margins respected,
  island proportions preserved) on every path: live link, Lua script and
  manual FBX import. Verified on a 47k-face production mesh: bounds went
  from U [-0.56, 3.96] to U [0.003, 0.997], zero loops outside.
- Live link startup: when the RizomUV launch wait timed out, the
  half-started instance was left running and every later launch timed out
  as well. The bridge now picks the link port itself, kills the orphaned
  instance on startup failure and tells the user to close other RizomUV
  instances.

**Added**

- Unfold failures are now surfaced: RizomUV reports islands it cannot
  flatten (`BijectionFailedIslandIDs`, typically non-manifold or
  degenerate geometry) through the command payload, not as an error, so
  they used to pass silently. The run report now warns how many islands
  kept their pre-computed UVs.
- Pre-flight mesh-quality warning: after the mesh analysis, the operator
  reports the non-manifold edge count and points to Mesh > Clean Up >
  Merge by Distance and Select > All by Trait > Non Manifold.

## 0.17.1 - Correct RizomUV packing at any texture resolution

**Fixed**

- RizomUV packs were executed with whatever padding, margin and map
  resolution the previous RizomUV session had stored: the `MarginSize`
  passed to `Pack` is a UV-unit value that RizomUV ignores while
  `UsePixelUnit` is on (its factory default), so a 4K target got the
  margins of a 2K session, or none at all. The bridge now writes
  `MapResolution`, `UsePixelUnit`, `PaddingSizePx`, `MarginSizePx` and
  `Scaling.Mode` directly into the document at
  `Lib.Mesh.RootGroup.Properties.Pack` (verified against RizomUV
  2025.0.117) before packing, on both the live-link and the Lua-script
  engine.
- `Scaling.Mode` is now explicitly `0` (OFF): RizomUV no longer
  re-averages island scales during the pack, so the texel-density
  normalization computed by the add-on is preserved instead of being
  silently replaced. (Side effect: RizomUV's density-spread metric in the
  stress test moved from 10.3% to 80.6%; the old number was RizomUV
  overriding our normalization; the new one is comparable to the native
  one and driven by the same degenerate-face outliers.)
- Lua script engine: the generated script now ends the process cleanly
  (`ZomSet` + corrected `ZomPack` parameters; previously it hung until
  killed at the timeout).

## 0.17.0 - Crash-proof RizomUV live link

**Fixed (freeze)**

- Live link commands (`Load`, `Unfold`, `Optimize`, `Pack`, `Save`) now run
  on a worker thread instead of Blender's UI thread. Previously a RizomUV
  crash mid-command left Blender parked forever inside a blocking socket
  call; the modal timeout could only fire *between* commands.
- The bridge finds the RizomUV PID from the link port and watches it on
  every modal tick: if RizomUV dies or is closed mid-run, the failure is
  reported and the native unwrap is kept (no freeze, no zombie wait).
- A single command that exceeds the timeout now kills the hung RizomUV
  process and degrades to the native result.
- ESC and the overall timeout hard-kill the link process (a graceful `Quit`
  would block on a busy app); `Quit` is skipped when the process is already
  gone.

**Added**

- New "Keep RizomUV Open" option: leaves RizomUV running after the run so
  the result can be inspected in its viewport. Off by default (RizomUV is
  closed automatically, and the completion message now says so explicitly).
- Per-step progress messages ("RizomUV: unfolding islands…") so a long run
  shows what it is doing.
- Early warning when the target mesh exceeds 1M faces: RizomUV may take a
  long time or run out of memory.

## 0.16.0 - Stability & performance

**Fixed (crash / hang / data loss)**

- RizomUV bridge: stdout/stderr now go to a log file instead of an undrained
  `subprocess.PIPE`; a full pipe buffer blocked the child process and every
  run died at the timeout. The log is read back on failure and kept with the
  temp files.
- `cancel()` dispatches on the bridge mode; the live-link RizomUV instance is
  no longer left running when a run is cancelled.
- Modal polling failure path returns `FINISHED` instead of `CANCELLED`, so
  Blender no longer discards seams and UVs already written to completed
  objects (UNDO semantics).
- FBX import cleanup no longer lets a `ReferenceError` from a removed object
  mask the real exception.
- Batch queue: objects deleted after the queue was built are reported as
  failed instead of raising `ReferenceError`.
- Overlap test: island outlines only + uniform-grid broad phase + hard
  comparison cap. The previous all-edges O(n·m) test froze Blender for
  minutes on large islands.
- `_segments_intersect`: point contacts (shared endpoints, touching borders)
  are no longer reported as overlaps.

**Performance**

- Bulk `foreach_get`/`foreach_set` for UV backup, coverage scaling, texel
  density normalization, island extraction, distortion analysis, FBX UV
  copy-back, seam marking, material grouping and edit-mode selection.
- Union-find for connected components and post-cut regions (was set
  adjacency + flood fill).
- Queue-driven O(E) dangling-seam pruning (was O(E²)).
- Vectorized numpy dihedral angles in the curvature estimator and the seam
  planner, via `face_normals_np` on the analysis result (scalar fallback
  kept).
- Region merging concatenates face lists in place.

**Added**

- `tests/test_core.py`: 44-check suite for the pure-logic modules, runnable
  outside Blender (`python tests/test_core.py`).
- `tests/e2e_smoke.py`: end-to-end smoke test running inside Blender
  (registration, full pipeline on cube/cylinder/Suzanne/66k-face grid, batch,
  dry run, diagnostics).
- `tests/rizomuv_roundtrip_test.py` and `tests/rizomuv_api_probe.py`: live
  RizomUV round-trip test and API parameter probe.
- `ROADMAP.md`: phased improvement plan.

**RizomUV integration (verified against RizomUV 2025.0.117)**

- Live link command parameters probed empirically and fixed: `Unfold` no
  longer sends `ProcessNonFlats`/`ProcessSelection`, `Pack` no longer sends
  `SpacingSize`; Load/Save use the flat dotted keys from Rizom-Lab's official
  examples; `Quit({})` matches the examples. Full round trip passes with 100%
  face matching.
- The RizomUVLink module bundled in the RizomUV install folder is now added
  to `sys.path` automatically (exe-dir first, then the standard install
  root), so the live link works without manual Python path setup.
- Seam planner: the concave ridge bias can no longer push the effective
  threshold past the mesh's sharpest dihedral angle: a cube (uniform 90°
  edges, 81° fallback threshold, +15° bias) previously got zero seams.
