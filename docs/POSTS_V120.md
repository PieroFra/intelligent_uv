# Community Posts — Intelligent UV Mapping v1.2.0

## 1. Reddit (`r/blender`, Flair: `Add-on` / `Resources`)

**Title:**
I updated my free UV add-on (Intelligent UV Mapping v1.2.1) with SLIM unwrap, 1-click Checker/Stretch QA, flipped-UV repair, and World Z-Up packing

**Body:**
Hey everyone,

I just pushed v1.2.1 of **Intelligent UV Mapping**, a free GPL-3.0 add-on I maintain for Blender 4.2 LTS through 5.2+ (zero external dependencies, pure bpy + stdlib).

I originally built it to stop doing repetitive seam-marking and texel density cleanup on game-ready props and organic meshes before baking. In v1.2.0 I focused on the four things that annoyed me most in daily UV prep:

- **SLIM (`MINIMUM_STRETCH`) unwrap solver:** Added an `Unwrap Method` selector (`Auto`, `Angle Based`, `Conformal`, `Minimum Stretch`) with `No Flip`, iteration count, and `Subsurf Data` support. On Blender 4.2 LTS where SLIM is not available, it falls back cleanly to `Angle Based` without breaking scripts or presets.
- **1-click Checker Material & Stretch Map QA:** Two toggles right in the panel. Checker creates/applies a `Color Grid` or `UV Grid` material while backing up your existing material slots and per-face `material_index` in JSON (so toggling it off restores multi-material meshes cleanly, including linked duplicates). Stretch Map writes a temporary `IUV_Stretch_Map` corner color attribute to spot distortion directly in the viewport.
- **Flipped UV / intra-island self-fold detection & auto-repair:** The distortion pass now flags negative-area (flipped) UV faces and prioritizes those islands during recovery using local `no_flip` re-unwrap and relief cuts with rollback if distortion gets worse.
- **World Z-Up orientation, pack rotation & pinned UV lock:** You can orient islands upright in world space (`WORLD_Z_UP`, useful for wood grain, trims, and architectural assets), constrain packing rotation (`Any`, `Cardinal 90°`, `Axis Aligned`, `None`), and lock pinned UVs so your manual work stays untouched.

It also keeps curvature-based VSA clustering, global texel density normalization, single-material and multi-material UDIM packing, and a headless Python API (`api.run_pipeline`).

Quick before/after benchmark vs default Blender Smart UV Project (headless on Blender 5.2+):
- **Organic Torus (1152 faces, SLIM):** mean angle distortion `7.18° -> 3.38°` (-53%, max `30.08° -> 12.01°`), UV coverage `34.4% -> 84.5%`, `2` disk islands, `0` flipped faces.
- **Suzanne (500 faces, SLIM):** mean angle distortion `7.17° -> 4.52°` (-37%), max distortion `69.53° -> 59.27°`, UV coverage `35.9% -> 64.4%`, `0` flipped faces.
- **Bevelled hard-surface prop (World Z-Up):** mean angle distortion `3.83° -> 3.24°`, UV coverage `63.6% -> 75.6%`, `0` flipped faces.
- **Multi-material architectural panels (5 disconnected panels):** UV coverage `53.4% -> 66.7%`, `0.00°` distortion, all 5 slots (including empty slots and OBJECT-linked slots) restored cleanly after Checker toggle.

Links:
- Blender Extensions (free, approved): https://extensions.blender.org/add-ons/intelligent-uv/
- GitHub (source, tests, full edition with optional RizomUV bridge): https://github.com/PieroFra/intelligent_uv

Everything is tested with 341 headless checks across 59 suites (including non-manifold, degenerate, negative-scale, 8-UV-cap, pinned UVs, torus topology, and UDIM stress tests) on Blender 4.2 LTS and 5.2 LTS. If you try it on messy real-world meshes and hit edge cases, let me know here or open an issue on GitHub. Also, if it saves you time, a quick review on Blender Extensions helps a lot since it currently sits at 0 reviews.

---

## 2. Blender Artists (Category 50 — Released Scripts and Themes)

**Title:**
[FREE] Intelligent UV Mapping v1.2.1 - Curvature VSA, SLIM Unwrap, 1-Click Checker/Stretch QA, Flipped-UV Repair & UDIMs (Blender 4.2-5.2+)

**Body:**
Hi everyone,

I am sharing **Intelligent UV Mapping v1.2.1**, a free, open-source (`GPL-3.0-or-later`) UV preparation add-on for **Blender 4.2 LTS through 5.2+**, approved on Blender Extensions with zero external dependencies.

### What is new in v1.2.0
- **SLIM (`MINIMUM_STRETCH`) Unwrap Solver:** Selectable `Auto` / `Angle Based` / `Conformal` / `Minimum Stretch` with `No Flip`, `SLIM Iterations`, and `Use Subsurf Data` (with automatic fallback on Blender 4.2 LTS).
- **1-Click Checker Material & Stretch Map QA:** Toggle a `Color Grid` or `UV Grid` checker material without losing your existing multi-material assignments (backed up and restored via JSON, linked-mesh safe), or toggle a viewport `IUV_Stretch_Map` corner color attribute.
- **Flipped UV & Self-Fold Auto-Repair:** Detects negative-area UV faces and prioritizes affected islands during recovery with local `no_flip` re-unwrap and rollback-protected relief cuts.
- **World Z-Up Orientation, Pack Rotation & Pinned UV Lock:** Align islands to World `+Z` (great for directional textures and architectural assets), restrict pack rotation (`Any`, `Cardinal`, `Axis Aligned`, `None`), and protect pinned UVs.

### Core Pipeline Features
- Curvature-driven VSA shape clustering and smart seam generation (Hard Surface, Organic, Prop, Game Asset presets)
- Global Texel Density normalization and real `target_coverage` fill-ratio scaling
- Single-material and multi-material UDIM packing
- Explicit UV layer ownership with 8-UV-layer safety guards
- Multi-mesh preview, Last Run Summary, and headless Python API (`api.run_pipeline`)
- Optional RizomUV bridge available in the GitHub release edition

### Benchmark (Before: Blender Smart UV Project vs After: Intelligent UV v1.2.1)
- **Organic Torus (1152 faces, SLIM):** mean angle distortion `7.18° -> 3.38°` (-53%), max `30.08° -> 12.01°`, UV coverage `34.4% -> 84.5%`, `2` disk islands, `0` flipped faces.
- **Suzanne (500 faces, SLIM):** mean angle distortion `7.17° -> 4.52°` (-37%), max `69.53° -> 59.27°`, UV coverage `35.9% -> 64.4%`, `0` flipped faces.
- **Bevelled Prop (Hard Surface, World Z-Up):** mean angle distortion `3.83° -> 3.24°`, UV coverage `63.6% -> 75.6%`, `0` flipped faces.
- **Multi-Material Arch Panels (5 disconnected panels):** UV coverage `53.4% -> 66.7%`, `0.00°` distortion.

### Download & Links
- **Blender Extensions (Recommended):** https://extensions.blender.org/add-ons/intelligent-uv/
- **GitHub Repository & Release v1.2.1:** https://github.com/PieroFra/intelligent_uv/releases/tag/v1.2.1

Tested across 59 automated suites (341 headless checks including real-world stress tests) on Blender 4.2 LTS and 5.2 LTS (Windows & Linux CI). Feedback, bug reports on tricky meshes, and reviews on Blender Extensions are very welcome!
