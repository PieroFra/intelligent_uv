# POSTS: Intelligent UV Mapping 1.0.0

Drafts for external channels. Facts come from the v1.0.0 codebase and test
logs. Feedback points to the GitHub Issues tracker.

---

## Draft 1: Reddit (r/blender, flair "Free Tools & Assets")

### Title (95 chars)

Intelligent UV Mapping 1.0: curvature and VSA seam planning, UDIMs, and non-destructive preview

### Body

I took my UV add-on from 0.40.x to 1.0.0 this week after fixing the places
where the old behavior lied to the user.

The add-on plans seams directly from your mesh before Blender unwraps it. You
can use Variational Shape Approximation (grow near-flat face clusters and cut
along their borders, weighted by area and pulled into creases) or an automatic
Otsu curvature threshold on dihedral angles. Hand-placed seams stay intact,
closed cylindrical bands are opened along a shortest path, and mirrored models
get symmetric seams and stackable islands.

Here is what changed for 1.0.0:

- Target Coverage now drives actual UV area fill inside the 0 to 1 square
  instead of only scaling the bounding box and reporting a target it never
  reached.
- UDIM packing now works on single-material meshes by splitting islands across
  tiles by area and packing each tile individually, while multi-material UDIM
  wraps cleanly when materials exceed the tile cap.
- UV layer ownership is explicit: pick an existing layer to overwrite (with
  automatic backup) or create a new unique layer, and failed runs remove any
  layer they created instead of leaving orphans behind.
- Preview captures both your seams and your previous UV layer before running,
  so Apply keeps the result and Discard restores the exact state on the exact
  layer that preview targeted.
- Batch runs deduplicate by mesh datablock rather than object name, so linked
  duplicates unwrap once instead of getting processed multiple times.
- Mirrored copies of symmetric and asymmetric islands stack properly, and
  distortion and overlap reports no longer contradict each other when non-finite
  faces or grazing seam borders appear.

There is also a headless Python entry point (`api.py`) for batch scripts, and
a Blender-only native build with zero external process code alongside the full
GitHub build (which adds optional RizomUV export/import and bridge modes on
Windows). Tested on Blender 5.2 LTS (260 checks across 51 test suites) and
targeted at Blender 4.2 LTS and up.

If you also rig or animate in Blender, I maintain four other free GPL add-ons
under the same project: bbone_to_bones for converting B-Bone segments into real
deform bones, CTRL_DEF for building control rigs on DEF skeletons, A.C.T.D. for
bulk Copy Transforms constraints, and FlexForge for procedural muscle
deformation.

GitHub repo and issue tracker are in my comment below. Tell me what breaks on
your production meshes.

### Comment to paste right after publishing (links live here only)

Repo: https://github.com/PieroFra/intelligent_uv
v1.0.0 release (ZIPs + checksums): https://github.com/PieroFra/intelligent_uv/releases/tag/v1.0.0
Issues and bug reports: https://github.com/PieroFra/intelligent_uv/issues

The four sibling GPL-3.0-or-later add-ons mentioned above:
- bbone_to_bones: https://github.com/PieroFra/bbone-to-bones
- CTRL_DEF: https://github.com/PieroFra/def-controller-auto
- A.C.T.D.: https://github.com/PieroFra/auto-copy-transforms-def
- FlexForge: https://github.com/PieroFra/FlexForge

---

## Superhive listing

Not pursued: distribution stays free on Blender Extensions and GitHub;
selling is out of scope.
