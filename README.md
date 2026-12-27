# Intelligent UV Mapping: Blender Add-on

[![Blender](https://img.shields.io/badge/Blender-4.2%20LTS%20%E2%80%94%205.2%2B-blueviolet)](https://www.blender.org)
[![Version](https://img.shields.io/badge/version-1.3.0-brightgreen)](https://github.com/PieroFra/intelligent_uv/releases/tag/v1.3.0)
[![License](https://img.shields.io/badge/License-GPL--3.0--or--later-blue)](LICENSE)
[![XERJ Corpus Hub contributor](https://hub.xerj.org/contributors/PieroFra/badge.svg)](https://hub.xerj.org/contributors/PieroFra)
[![Downloads](https://img.shields.io/github/downloads/PieroFra/intelligent_uv/total?label=downloads)](https://github.com/PieroFra/intelligent_uv/releases)

Automated UV unwrapping for Blender: curvature-driven and hard-surface seam
planning, island merging, physical `px/m` texel density equalization, bitmask
concave packing, trimsheet fitting, and an optional bridge to RizomUV.

Version 1.3.0 · targets Blender 4.2+ · tested against Blender 5.2 LTS  
Author: Pierfrancesco Diodato · License: GPL-3.0-or-later

## Quick Install

- **Recommended Blender Version:** **Blender 5.2 LTS** (tested locally) · **Minimum:** **Blender 4.2 LTS** (`blender_manifest.toml`).

1. Download **`intelligent_uv-1.3.0.zip`** (full edition with optional RizomUV bridge) or **`intelligent_uv-1.3.0-nativo-extension.zip`** (Blender-only native edition) from the [v1.3.0 GitHub Release](https://github.com/PieroFra/intelligent_uv/releases/tag/v1.3.0).
2. In Blender, open **Edit > Preferences > Add-ons > Install from Disk...** (legacy ZIP) or **Edit > Preferences > Get Extensions > Install from Disk...** (native extension ZIP).
3. Enable **Intelligent UV Mapping** and open **3D Viewport > Sidebar (`N`) > Intelligent UV**.
4. **Reinstall note:** restart Blender before overwriting an active install so `Scene.intelligent_uv_settings` is never live during reload.

## Short Demo

https://github.com/user-attachments/assets/c66db9fe-29cb-4989-8cb7-426010e7efd8

[Download the v1.3.0 Release](https://github.com/PieroFra/intelligent_uv/releases/tag/v1.3.0) · Credits: *Damaged Helmet* by `theblueturtle_` (CC-BY 4.0)

## Concrete Example of the Result

| Asset / Run (Blender 5.2 LTS) | Input | Result (`SmartUV` layer) |
|---|---|---|
| `PROP_Meccanico` (`showcase_pro.blend`) | 4,500 faces, existing UV layer | `13` islands, `0` overlaps; `Preview -> Discard` restores exact `5,544` seams with zero orphan backup layers |
| `PROP_CapsulaCurva` (`showcase_pro.blend`) | 8,192 faces, `UDIM` (`max_tiles=3`) | Packed across UDIM tiles with `0` inter-island overlaps |
| `bolt_action_rifle_7_62_1k.gltf` | 7 meshes (`All Selected Objects`) | `7/7` meshes unwrapped (`SmartUV` created), `0` overlaps |

## Release & Publication Status

| Channel | Status |
|---|---|
| **Blender Extensions** | [`v1.2.2`](https://extensions.blender.org/add-ons/intelligent-uv/) native edition on [extensions.blender.org](https://extensions.blender.org/add-ons/intelligent-uv/) (`v1.3.0` in progress on `dev`) |
| **GitHub Release** | [`v1.3.0`](https://github.com/PieroFra/intelligent_uv/releases/tag/v1.3.0) (`intelligent_uv-1.3.0.zip` full edition with optional RizomUV + `intelligent_uv-1.3.0-nativo-extension.zip`) |
| **Previous Validated Release** | `v1.2.2` — `341/341` checks pass across `59` suites on Blender `5.2+` (SLIM `11/11`, Checker `6/6`, Flipped UV `5/5`, World Z-Up & Pack `13/13`, Bug Hunt `22/22`, Real-World Stress `13/13`, Torus Topology `5/5`, smoke `14/14`, pipeline `13/13`, UI probe `102` labels `flagged=0`, `G3_NATIVE OK`) |

---

### What's New in 1.3.0

- **Hard-Surface Tubular & Chamfer Auto-Seams (`HYBRID_HS`):** quad-ring tubular spine extraction, concavity/bend-weighted longitudinal seam routing, chamfer strip grouping, and optional `Respect Sharp Edges` seeding (`hard_surface_seams.py`).
- **Physical Texel Density (`px/m`, `px/cm`) & Anisotropy Fix:** exact world-space per-face areas (`compute_world_face_areas`), **Get TD** / **Set TD** operators (`operators/texel.py`), `Linked Mesh TD Policy`, and automatic UDIM spill on target-TD overflow (`allow_udim_overflow`).
- **Pure-NumPy Bitmask Concave Packer (`packer.py`):** `uint64` scanline raster packing (`256`/`512`/`1024`) with native hole-filling inside concave shells, multi-angle pre-orientation, and pinned-UV locking (`pack_engine`: `AUTO` / `BLENDER` / `BITMASK`).
- **Trimsheet Fitting, `TRIM_STRIP` Straightening & UDIM Rules (`trimsheet.py`, `operators/trim.py`, `straighten.py`, `udim.py`):** SVG/JSON trim band import, `FIT` / `TILE_U` / `TILE_V` / `RADIAL` / `PACK_INSIDE_TRIM` hotspot matching, arc-length strip rectification (`TRIM_STRIP`), `udim_material_rules` (`PIN_TILE`, `GROUP_TOGETHER`, `ISOLATE`), and cross-tile texel density parity.

### What's New in 1.2.0

- **SLIM (`MINIMUM_STRETCH`) Unwrap Solver:** choose `AUTO`, `ANGLE_BASED`, `CONFORMAL`, or `MINIMUM_STRETCH` (Blender 4.3+ with automatic fallback to `ANGLE_BASED` on Blender 4.2 LTS), plus `Prevent Flipped UVs`, `SLIM Iterations`, and `Use Subsurf Data`.
- **1-Click Checker Material & Stretch Map QA:** toggle a resolution-matched `COLOR_GRID` / `UV_GRID` checker with exact restoration of original material slots and polygon material indices, plus a viewport `IUV_Stretch_Map` color attribute overlay.
- **Flipped UV / Self-Fold Detection & Auto-Repair:** detects inverted UV winding per face, reports it in the Sidebar *Last Run Summary*, and automatically repairs folded islands via `no_flip` re-unwrap and relief cuts.
- **World Z-Up Orientation, Pack Rotation & Pin Lock:** align islands upright to World `+Z` (`orient_mode = WORLD_Z_UP`), control packing rotation (`ANY`, `CARDINAL`, `AXIS_ALIGNED`, `NONE`), and lock user-pinned UV islands (`respect_pinned_uvs`).

### Feedback & Reviews

If Intelligent UV Mapping saves time in your pipeline, leaving a quick rating or review on [Blender Extensions](https://extensions.blender.org/add-ons/intelligent-uv/) or reporting issues on [GitHub Issues](https://github.com/PieroFra/intelligent_uv/issues) helps prioritize upcoming features.

### Editions & What Changed in 1.1.0

Two editions are built from the same source. The full edition, which carries
the optional RizomUV integration, is distributed through GitHub Releases
(v1.3.0); it is not distributed on Blender Extensions for this version. The
native edition for Blender Extensions (1.3.0, built by
`.opencode/scripts/build_extension_native.ps1`)
physically excludes `rizomuv_bridge.py`, `rizomuv_link.py`,
`rizomuv_script.py` and `manual_io.py` from the package, strips every
RizomUV mention from the UI, comments and docstrings, ships `capabilities.py`
with `EXTERNAL_ENGINE_ENABLED = False` baked into the artifact, and fails the
build unless a forensic scan of every `.py` and `.toml` inside the ZIP finds
zero occurrences of RizomUV, `subprocess` or external-launcher references. The
external engine is absent, not merely disabled.

In **1.1.0**, added a compact **Last Run Summary** card (`islands · fill · overlaps`)
and an `8/8 UV layers full` guard in the Sidebar, made non-destructive **Preview**
protect every selected mesh in batch mode (`All Selected Objects`) with automatic
active-object restore and view-layer-wide `Apply`/`Discard`, guarded Blender's
8-UV-layer cap against silent in-place overwrite or leftover seams on failed runs,
and enabled `Unwrap`/`Preview` when `All Selected Objects` is active even if the
active object is an Empty or Armature. The full history is in [CHANGELOG.md](CHANGELOG.md).

---

## What It Does

- **One-click unwrap with a non-destructive preview.** A single button runs the
  whole pipeline: analysis, seam planning, unwrap, packing and the quality
  report. Preview keeps the result pending until you Apply or Discard it, and
  Discard restores both the hand-placed seams and the previous UV layer
  exactly.
- **Shape clustering (VSA) and curvature seams.** Faces grow into clusters whose
  normals stay within a tolerance of the cluster's running, area-weighted
  average, so seams follow the real structure of the surface instead of a raw
  angle threshold. Creases are preferred, material boundaries count, and
  regions that cannot flatten are opened along a shortest path.
- **Distortion-guided relief cuts.** When a region's UV layout pinches, the
  pipeline adds one extra cut on the highest-distortion path instead of
  shipping a folded island; a reproducible benchmark (`tools/benchmark_uv.py`,
  development tooling, not shipped in the add-on) measures the layout quality
  across releases.
- **Quad-strip island straightening.** Quad strips come out of the Native
  pipeline aligned instead of staggered, so the layout reads cleanly on
  hard-surface assets.
- **Overlap detection without the false positives.** Islands that merely touch
  along a shared border or a seam are no longer flagged; true containment and
  edge-crossing overlaps stay detected.
- **Seam pinning in Edit Mode.** Seams placed by hand survive the pipeline
  instead of being overwritten, and the operators are guarded against being
  invoked in Edit Mode.
- **Global texel density across multi-object batches.** A batch of objects at
  different scales shares one world-space density target computed from the
  total area, so every object ends at the same density instead of each getting
  its own.

- **Texture sets and UDIM multi-tile packing.** Give each material its own
  image on the shared 0-1 space, or spread the layout across UDIM tiles (1001,
  1002, 1003...) in one continuous UV space. Tile assignment is verified
  collision-free and deterministic across re-runs.
- **Four ways to work with RizomUV** (optional; the three automated ones are
  Windows-only):
  - **Manual Export & Open / Import** writes the FBX, lets you unfold, pack and
    save in RizomUV by hand, then reads the UVs back. It needs no external
    library and works on every platform.
  - **Live Link** drives RizomUV through its official Python API
    (`RizomUVLink`) over a local socket, one command per modal tick, so
    Blender stays responsive while RizomUV works.
  - **Lua Script** writes a Lua script and launches RizomUV with it, for
    installs without the Python API.
  - **Auto** uses the Live Link when available and falls back to the Lua
    Script engine otherwise.

---

## Installation

Install the release ZIP (`intelligent_uv-1.3.0.zip`, attached to the v1.3.0
release on the GitHub releases page) through **Edit > Preferences > Add-ons >
Install from Disk**, or copy the `intelligent_uv` folder into your Blender
`scripts/addons` directory. The panel appears in the 3D View sidebar (N) under the
**Intelligent UV** tab.

**Reinstalling requires restarting Blender.** The settings live in a
`PropertyGroup` that `Scene.intelligent_uv_settings` points at; reloading the
modules would leave that RNA pointer dangling, which crashes Blender instead
of raising an error.

---

## Quick Start

Select a mesh object, press **N** in the 3D View and open the **Intelligent UV**
tab. The whole workflow is in that panel:

1. **Check Mesh**: reads the mesh and reports what would spoil the unwrap, each
   finding with what to do about it. It changes nothing, so it is safe to run
   first and safe to run again.
2. **Unwrap / Preview**: **Unwrap** (`Run Intelligent UV`) runs the full
   pipeline: preflight, seam planning, unwrap, packing and the quality report.
   **Preview** runs the same pipeline but keeps the result pending until you
   press **Apply** or **Discard**; while a preview waits, the panel offers only
   those two buttons.
3. **RizomUV bridge / manual round trip** (optional, full edition only; the
   Blender Extensions edition is Blender-only and has no External Editor box).
   The **External Editor** box holds the RizomUV path, **Export & Open** (writes the FBX, with the
   planned seams traveling inside it as island borders, then launches RizomUV),
   **Import** (reads the UVs back from whichever of the two expected files is
   newer, no dialog) and **Import from...** (file browser for any other
   location). To automate the trip instead, enable **Automated RizomUV** under
   **Advanced > Tools**, inside the **RizomUV Bridge (Windows)** box, choose a
   **Mode** (**Auto**, **Live Link** or **Lua Script**) and set **Optimize in
   RizomUV** and **Keep RizomUV Open** as you prefer.
4. **License & Credits**: the button at the bottom of the panel opens the
   author, the licence, a quick guide and links to the GitHub repository, the
   full GPL-3.0 text and the local README, CHANGELOG and LICENSE files.

The default view holds the preset menu, **Unwrap**, **Preview**, **Check
Mesh**, **Dry Run**, the **Layout** box (**Tex Size**, **Target Islands** with
**Detail** below it, **All Selected Objects**), the **External Editor** box
(path, **Export & Open**, **Import**, **Import from...**) and the **License &
Credits** button with the version. Everything else sits behind **Advanced** at
the bottom of the panel; the defaults and the presets are meant to cover most
assets, and those parameters are there for the assets they do not.

---

## RizomUV Integration: How to Choose the Right Mode

RizomUV (Rizom-Lab) is optional and the add-on works fully without it. All four
modes below were verified on Windows with RizomUV 2025.0.117; the automated
ones are Windows-only.

| Mode | What it does | When to use it |
|---|---|---|
| **Manual Round Trip** (`Export & Open` to `Import` / `Import from...`) | Exports `<name>_uv.fbx` with the planned seams already cut (they travel as UV island borders, because the FBX format has no seam flag) and opens it in RizomUV for hand work. **Import** reads the UVs back onto the `SmartUV` layer, saving the previous one in `SmartUV_backup`. | Works on every platform with no extra setup, and it is the easiest way to diagnose. This is the default behaviour. |
| **Automated: Live Link** | Drives RizomUV 2025+ through its official Python API (`RizomUVLink`) over a local socket, step by step (`Load` to `Set` to `Unfold` to `Optimize` to `Pack` to `Save`), one command per modal tick so Blender stays responsive while RizomUV works. Options: **Optimize in RizomUV** and **Keep RizomUV Open**. | One click, watched all the way. Windows only; RizomUV's Python API (`RizomUVLink`, included in the install) must be present. |
| **Automated: Lua Script** | Generates a `.lua` script ending in `ZomQuit({})` and launches RizomUV with `rizomuv.exe -cfi <script.lua>`. In an interactive desktop session the script runs end to end (`ZomLoad` → `ZomSet` → `ZomPack` → `ZomSave` → `ZomQuit`) and the process exits with code 0. In a headless or blocked session, where RizomUV never initialises its graphics window, `ZomQuit` is not reached and the modal timer stops the process at **Timeout (s)** (`rizomuv_timeout`), keeping the native unwrap already stored on the mesh. | Installations of RizomUV whose version ships without the `RizomUVLink` Python API. |
| **Automated: Auto** | Uses the Live Link automatically when it is available and falls back to the Lua Script engine otherwise. | The recommended setting. Enable **Automated RizomUV** under **Advanced > Tools**, inside the **RizomUV Bridge (Windows)** box. |

The automated modes live behind the **Automated RizomUV** toggle, which is off
by default: the manual round trip leaves the external process entirely alone,
so a RizomUV crash cannot affect Blender.

---

## Advanced Controls Guide

Everything on the default panel has a sensible default. The sections below sit
behind **Advanced** at the bottom of the panel, for the assets where the
defaults do not fit.

- **Seams**: pick the seam **Method**. Shape Clustering (VSA) grows faces into
  clusters whose normals stay within a tolerance and cuts along the borders,
  with controls for refinement (**Refine**, **Smooth Borders**, **Hide in
  Creases**, **Min Faces**). Curvature uses an angle threshold with **Prefer
  Concave** (seams hide in valleys instead of showing on ridges),
  **Split Wrapped Regions** with a **Wrap Limit** (it opens closed shapes such
  as cylinders along a shortest path), and island merging with **Flatness**,
  **Absorb Micro Islands** and **Min Faces**. Both methods share **Symmetrize
  Seams** (the two halves of a symmetric model are cut identically), **Preserve
  Existing Seams** (hand-placed seams are never overwritten), **Separate by
  Material** and **Prune Dangling Seams**.
- **Result**: how the output is measured and laid out. **Run Preflight** with
  **Stop on Blockers** diagnoses the mesh before touching anything, and
  **Recover Failed Islands** re-cuts islands the solver could not flatten, on
  their own and without touching their neighbours. **Minimize Stretch** relaxes
  the interior of each island after the unwrap. For multi-material assets,
  **Texture Sets (per Material)** gives each material its own image addressed
  by the same 0-1 UV coordinates, which is what real-time engines want, since
  they draw one material at a time; **UDIM Tiles** instead spreads the layout
  across tiles 1001, 1002, 1003... in one continuous space with **Max Tiles**,
  which is what Substance and film renderers address natively. Then **Orient
  Islands** (islands are rotated before packing), **Stack Duplicates**
  (repeated parts share one patch of texture), **Normalize Texel Density**, the
  island **Margin**, **Coverage**, the **Backup UV Layer** with its **UV Layer**
  name, the distortion report and the overlap check.
- **Tools**: **Mark Seams** (only the seam planning step), **Diagnose Mesh API**
  (which mesh APIs this Blender build exposes, which topology path succeeded
  and where the pipeline would break; output goes to the System Console and to
  an `IntelligentUV_Diagnostic` text block), and the **RizomUV Bridge
  (Windows)** box: **Mode**, a live availability check for the Python API,
  **Optimize in RizomUV**, **Keep RizomUV Open**, **Timeout (s)** and **Keep
  Temp Files**.

---

## Verification & Status

- Full headless suite (1.2.2): **341/341 passing checks across 59 suites** on
  Blender 5.2.0 LTS (`RISULTATO passati=341 falliti=0 totale=341`),
  including SLIM **11/11**, Checker **6/6**, Flipped UV **5/5**, World Z-Up & Pack **13/13**, v1.2.0 bug hunt **22/22**, Real-World Stress **13/13**, Torus Topology **5/5**, smoke **14/14**, pipeline **13/13**, and version consistency **4/4**.
- UI probe (1.2.2): **102 unique static labels measured with `blf.dimensions`
  (flagged=0)** in Italian and English (`UI_SUMMARY labels=102 flagged=0
  region_width=561 min_safe_width=422`).
- **G1 Blender 5.2 GUI gate, 2026-12-05**: clean install lifecycle and real
  Blender 5.2 GUI runs on `bolt_action_rifle_7_62_1k.gltf` (7/7 meshes, 19,985
  faces), `PROP_Meccanico`, `PROP_CapsulaCurva` (3-tile UDIM, 0 straddling
  faces), and a multi-object linked-duplicate batch (`3 objects, 2 meshes`),
  closing with 0 inter-island overlaps and 0 flipped faces (`docs/GATE_G1_CHECKLIST.md`,
  `VERIFICATION.md`).
- **G2 PASS, 2026-10-23**: manual RizomUV round trip on Suzanne with RizomUV
  2025.0.117, 500/500 faces matched, 1968 loops written.
- **Native-edition gate (G3)**: `gate_g3_native_install.ps1` installs the
  native (Blender Extensions) ZIP on a clean profile and asserts the extension
  enables, the panel and the run operator register, and no `rizomuv_*` module
  is present (`G3_NATIVE OK` on 1.2.2). Since 0.39.0 the native build itself
  also refuses to produce a ZIP unless a forensic scan of every `.py` and `.toml`
  inside it finds zero occurrences of RizomUV, `subprocess`, external-editor or
  external-launcher references.
- **RizomUV automated bridge, 2026-10-25**: the operator exercised **Auto**,
  **Live Link** and **Lua Script** in a real desktop session on Blender 5.2.0
  LTS with RizomUV 2025.0.117, with the headless `pipeline_link_bridge_contract`
  check passing alongside it.

Dates, evidence classes and log paths for everything listed here are in
`VERIFICATION.md`, `docs/GATE_G1_CHECKLIST.md`, and `ROADMAP.md` sections 3, 8,
and 10.

## Tests

The test suite is headless: it runs inside Blender 5.2 with no external
dependencies (only `bpy`, `bmesh`, `mathutils` and `numpy`, which ship with
Blender). Run it from the repository root with:

```
powershell -NoProfile -ExecutionPolicy Bypass -File .opencode\scripts\run_tests.ps1
```

Current state: **341 passing checks across 59 suites** (full regression of
2026-12-16 on Blender 5.2.0 LTS, `RISULTATO passati=341 falliti=0 totale=341`; smoke
14/14, pipeline 13/13, v1.2.0 bug hunt 22/22, real-world stress 13/13, torus topology 5/5, version guard 4/4). The suite covers registration,
properties, the seam pipeline, UV layout, `api.py`, UDIM packing, UV layer
ownership, validation and the diagnostic operators; RizomUV integration
remains uncovered headless because it needs the external program installed.

---

## Known limitations

- **RizomUV is optional, and the Live Link, Lua Script and Auto modes are
  Windows-only.** Rizom-Lab's library ships as a Windows wheel, so macOS and
  Linux keep the manual Export & Open / Import round trip, which needs no
  external library. The manual round trip (G2, 500/500 faces matched) and the
  automated bridge in all three modes were verified on Windows with RizomUV
  2025.0.117.
- **Only Blender 5.2.0 LTS is covered by the logs here.** 4.2.0 is the minimum
  declared in `bl_info` and the code carries fallbacks for the differences
  between the two, but that version has not been exercised.
- **Numbers quoted in this document are development measurements.** Timings and
  island counts in the notes below come from runs on specific meshes while the
  features were written; the test suite does not reproduce them, so read them
  as reports rather than as guarantees.

---

## Pipeline

```
ContextGuard          validate object, mode, mesh data
      |
MeshAnalyzer          areas, normals, edge lengths, edge->face connectivity
      |               (bmesh first; falls back to direct attrs, then vertex pairs)
MaterialAnalyzer      material groups + material-boundary edges
      |
MarginCalculator      texture resolution -> margin px -> margin UV -> seam margin
      |
CurvatureEstimator    automatic threshold via Otsu on dihedral angles
      |
SeamPlanner           seam candidates = curvature + material boundaries
      |
RegionMerger          dissolve seams whose merged island stays flat enough
      |
SeamMarker            write edge.use_seam (verified by read-back)
      |
   +--+--------------------------+
   |                             |
MinimalUVExecutor           RizomUVBridge
uv.unwrap (honours seams)   pre-unwrap -> FBX -> Lua -> poll -> copy UVs back
   |                             |
IslandExtractor             (RizomUV packs internally)
   |
TexelDensityNormalizer      scale islands to a uniform density
   |
pack_islands + coverage
   |
DistortionAnalyzer          density spread, angular error, overlap check
```

---

## Module Map

| File | Responsibility |
|---|---|
| `api.py` | Single programmatic entry point shared by operators and headless benchmarks |
| `utils.py` | Version-tolerant mesh API helpers, shared geometry maths, UV editor context override |
| `properties.py` | Every user setting, as one `PropertyGroup` |
| `validation.py` | `ValidationResult`, `ContextGuard` |
| `mesh_analysis.py` | Topology and geometry: vectorized `foreach_get` first, then bmesh, then two fallbacks |
| `material_analysis.py` | Material groups, material-boundary edges |
| `margins.py` | Single source of truth for margins (native engine and RizomUV agree) |
| `curvature.py` | Otsu threshold estimation, with degenerate-case handling |
| `seam_planning.py` | Seam candidates and post-cut region computation |
| `hard_surface_seams.py` | Quad-ring tubular spine routing, chamfer grouping, and hybrid hard-surface seams |
| `region_merge.py` | Normal-cone merging and splitting of non-developable regions |
| `distortion.py` | Texel density spread, angular error, bbox overlap detection |
| `seam_marking.py` | `edge.use_seam` writing with read-back verification |
| `uv_executor.py` | Unwrap, pack (native + bitmask dispatch), coverage scaling, UV layer backup |
| `packer.py` | Pure-Python/NumPy `uint64` bitmask concave packer with hole-filling |
| `straighten.py` | Quad-grid (`GRID`) and arc-length strip (`TRIM_STRIP`) UV straightening |
| `trimsheet.py` | Trimsheet band data model, SVG/JSON I/O, and hotspot fitting |
| `island_extraction.py` | Per-island faces, UV area, centroid, bbox, dominant material |
| `texel_density.py` | Relative normalization and physical `px/m` / `px/cm` texel density equalizer |
| `manual_io.py` | Manual FBX export/import, for round-tripping UVs by hand |
| `rizomuv_link.py` | Live link through RizomUV's official Python API (Windows) |
| `rizomuv_bridge.py` | Phased external engine: `prepare` / `launch` / `finalize` / `cleanup` |
| `operators/base.py` | `IntelligentUVBaseOperator`: the shared analysis pipeline |
| `operators/run.py` | Modal Run operator (unwrap, texel density, packing, reporting) |
| `operators/seams.py` | Seam-only operator |
| `operators/texel.py` | Physical texel density operators (**Get TD**, **Set TD**) |
| `operators/trim.py` | Trimsheet `UIList`, band add/remove, SVG/JSON loader, and fit operator |
| `operators/diagnose.py` | Mesh API diagnostic operator |
| `presets.py` | Named setting bundles stored as JSON, plus the preset menu |
| `ui.py` | Sidebar panel |


The full development diary (design decisions, stability and performance notes, diagnostics history) lives in [ARCHITECTURE.md](ARCHITECTURE.md).

---

## License & Credits

**Author:** Pierfrancesco Diodato.

`intelligent_uv` is released under the **GNU General Public License, version 3 or
later** (GPL-3.0-or-later). Copyright (C) 2026 Pierfrancesco Diodato.

The full licence text is in [LICENSE](LICENSE). The **License & Credits** button
at the bottom of the panel (`intelligent_uv.show_info`) opens the same
information from inside Blender: version, author, licence, a quick guide, and
links to the GitHub repository (https://github.com/PieroFra/intelligent_uv), the
full GPL-3.0 text and the local README.md, CHANGELOG.md and LICENSE files.

What comes from elsewhere, and what does not:

- **Two local development scripts** (`blender_bridge.py`, `bridge_call.py`) are
  byte-for-byte identical to the same-named files in the sibling `ACTD` project
  and are carried here under the same GPL-3.0-or-later terms. They are tooling
  used while working on this repository, not part of the add-on: they exist only
  in the untracked local working tree, nothing in the package imports them, and
  they are excluded from the release archive.
- **RizomUVLink** (MIT, Rizom-Lab) is **not vendored**. No copy of it, no wheel
  and no binary is in this repository. `rizomuv_link.py` imports it lazily from
  the RizomUV installation on your machine, where the MIT notice travels with it;
  it stays under Rizom-Lab's own MIT licence and is not covered by this project's
  GPL-3.0-or-later. RizomUV itself is commercial software from Rizom-Lab and is
  not distributed with this add-on.
- Runtime dependencies are otherwise only what Blender ships: `bpy`, `bmesh`,
  `mathutils` and `numpy` (bundled with Blender).

[THIRD_PARTY.md](THIRD_PARTY.md) records the evidence behind each statement above
(sizes, SHA-256 digests, usage paths), separates what the owner declares from
what an inspection of this tree can verify, and names what the audit does not
establish. It is a factual record, not a legal opinion.

Developed with AI assistance under the author's direction, review, and responsibility.

## Support / Report a Bug

For bug reports or feature requests, use GitHub Issues at
https://github.com/PieroFra/intelligent_uv/issues. Please open issues with
clear reproduction steps.
