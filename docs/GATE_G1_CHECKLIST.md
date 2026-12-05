# Gate G1 + G3 Real Blender 5.2 GUI Checklist - `intelligent_uv` `1.0.0`

- **Date**: 2026-12-05
- **Addon**: `Intelligent UV Mapping` (`intelligent_uv`) `1.0.0`
- **Artifact Tested**: `dist/intelligent_uv-1.0.0.zip` (`244432` bytes, SHA-256 `75530fa11a7c53cdac6c2f76ab90b923de1355c4522eee3bc6f98d9e861e5e1a`) & `dist/intelligent_uv-1.0.0-nativo-extension.zip` (`210091` bytes, SHA-256 `4bef17b74ad8457aa09d8c5a24c9a50f661a3f3f89fff7a8134ff7eeecef3cbf`)
- **Blender**: `5.2.0 LTS` (`hash=fbe6228777e7`)
- **Evidence Class**: `(b)` scripted runs in real Blender 5.2 GUI with isolated profiles (`BLENDER_USER_CONFIG`, `BLENDER_USER_SCRIPTS`, `GATE_STDOUT` redirected)

## 1. UI Probe (`.opencode\scripts\run_ui_probe.ps1`)
- [x] `it_IT`: `UI_SUMMARY labels=91 flagged=0 region_width=561 min_safe_width=422` (`PROBE it region_width=561 labels=91 flagged=0 min_safe=422`)
- [x] `en_US`: `UI_SUMMARY labels=91 flagged=0 region_width=561 min_safe_width=422` (`PROBE en region_width=561 labels=91 flagged=0 min_safe=422`)

## 2. Native Extension Clean Install Gate (`.opencode\scripts\gate_g3_native_install.ps1`)
- [x] `G3_NATIVE OK | estensione abilitata, pannello e operatore run registrati, run() OK (SmartUV created), moduli esclusi assenti`

## 3. Real Blender 5.2 GUI Gate (`g1_52_b`, `g1_52_partb`, `g1_52_rifle_ov`)

### Checklist
- [x] Clean install of `dist/intelligent_uv-1.0.0.zip` via `bpy.ops.preferences.addon_install` + `addon_enable` in isolated profile (`%TEMP%\opencode\intelligent_uv_gui\`)
- [x] Panel `VIEW3D_PT_intelligent_uv` (`Intelligent UV` sidebar tab) polls True and renders cleanly (`panel_before.png`, `panel_after.png`)
- [x] **`bolt_action_rifle_7_62_1k.gltf` (7 meshes, 19,985 faces)**:
  - [x] `intelligent_uv.check` + `intelligent_uv.diagnose`: `FINISHED`
  - [x] `intelligent_uv.preview` then `intelligent_uv.discard_preview`: `FINISHED`, seams (`0` to `0`) and UV layers (`['UVMap']`) restored cleanly
  - [x] `intelligent_uv.run` (`process_selected=True`, real GUI `uv.pack_islands`): `Info: Batch finished (7 objects, 7 meshes) — 7 completed, 0 failed.`
  - [x] `find_real_overlaps_detailed` = `0` inter-island overlaps on all 7 meshes (`inter_hits=0` verified geometrically across all 7 meshes)
  - [ ] `uv.select_overlap()` in UV Editor: `0` on 4 meshes (`bolt_a`, `wrap`, `bullet_54mm`, `trigger`), non-zero intra-island self-overlaps on 3 meshes (`bolt_action_rifle_7_62`: `26` faces / `intra_hits=20`; `scope`: `15` grazing faces / `intra_hits=0`; `bolt_b`: `13` faces / `intra_hits=6`; all `inter_hits=0`)
- [x] **`showcase_pro.blend` (`load_ui=False`, real GUI)**:
  - [x] `PROP_Meccanico` (`4,500` faces, `1,364` packed islands): `32.2%` coverage, `0.1%` TD spread, `0.8 deg` mean / `3.6 deg` max angle error, `0` inter-island overlaps (`1,266` bbox candidates cleared); `uv.select_overlap()` selected `8` (`17` in `partb`) intra-island self-overlap faces (`inter_island_bbox_hits_with_sel=0`)
  - [x] `PROP_CapsulaCurva` (`8,192` faces, `24` packed islands, `use_udim=True, udim_max_tiles=3`): `3` tiles, `33.3%` per-tile coverage, `0` cross-tile straddling faces, `49.9%` TD spread, `0.3 deg` mean / `46.6 deg` max angle error, `0` inter-island overlaps (`36` bbox candidates cleared); `uv.select_overlap()` selected `221` intra-island faces (`intra_hits=53, inter_hits=0`)
  - [x] Multi-object batch (`PROP_Meccanico` + `PROP_CassaSciFi` + `PROP_CassaSciFi_LinkedDup`): `Info: Batch finished (3 objects, 2 meshes) — 2 completed, 0 failed.`, linked datablock shared cleanly, `PROP_CassaSciFi` `25.0%` per-tile coverage, `0` overlaps (`uv_sel_ov=0`)
- [x] Disable/re-enable lifecycle (`addon_disable`, panel & `Scene.intelligent_uv_settings` removed, `addon_enable`, `DRAW_WIN_SWAP`, `intelligent_uv.check` `{'FINISHED'}`)

### Verbatim Console Excerpts
```text
IUV_GUI_GATE_START | ts=2026-12-05 01:50:19 | blender=5.2.0 LTS | hash=fbe6228777e7
ADDON_INSTALLED_ENABLED | name=Intelligent UV Mapping | version=(1, 0, 0)
PANEL_BEFORE | bl_idname=VIEW3D_PT_intelligent_uv | poll=True
GATE_A1_OK | check+diagnose=FINISHED
GATE_A2_OK | preview+discard_preview=FINISHED
Info: Batch started for 7 objects (7 unique meshes): bolt_action_rifle_7_62_scope, bolt_action_rifle_7_62_wrap, bolt_action_rifle_7_62, bolt_action_rifle_7_62_bolt_b, bolt_action_rifle_7_62_bolt_a, bolt_action_rifle_7_62_bullet_54mm, bolt_action_rifle_7_62_trigger.
Info: Batch finished (7 objects, 7 meshes) — 7 completed, 0 failed.
GATE_A3_RUN_FINISHED | 7/7 rifle meshes
RIFLE_OV | obj=bolt_action_rifle_7_62 sel_faces=26 intra_hits=20 inter_hits=0 inter_pairs=[]
RIFLE_OV | obj=bolt_action_rifle_7_62_scope sel_faces=15 intra_hits=0 inter_hits=0 inter_pairs=[]
RIFLE_OV | obj=bolt_action_rifle_7_62_bolt_a sel_faces=0 intra_hits=0 inter_hits=0 inter_pairs=[]
RIFLE_OV | obj=bolt_action_rifle_7_62_wrap sel_faces=0 intra_hits=0 inter_hits=0 inter_pairs=[]
RIFLE_OV | obj=bolt_action_rifle_7_62_bolt_b sel_faces=13 intra_hits=6 inter_hits=0 inter_pairs=[]
RIFLE_OV | obj=bolt_action_rifle_7_62_bullet_54mm sel_faces=0 intra_hits=0 inter_hits=0 inter_pairs=[]
RIFLE_OV | obj=bolt_action_rifle_7_62_trigger sel_faces=0 intra_hits=0 inter_hits=0 inter_pairs=[]
```
```text
IUV_PARTB_START | ts=2026-12-05 01:55:02 | blender=5.2.0 LTS | hash=fbe6228777e7
ADDON_INSTALLED_ENABLED | name=Intelligent UV Mapping | version=(1, 0, 0)
PANEL_BEFORE | bl_idname=VIEW3D_PT_intelligent_uv | poll=True
Info: Quality [SmartUV] — Texel density spread 0.1% (min 0.96x, max 1.03x), angle error 0.8 deg mean / 3.6 deg max.
Info: Packing — 32.2% of the UV square covered, 33.4% of the occupied area used, 1364 islands.
Info: No real overlaps: all 1266 bounding-box candidates cleared the overlap test.
Info: Batch finished (1 objects, 1 meshes) — 1 completed, 0 failed.
GATE_B1_OK | res={'FINISHED'} PROP_Meccanico faces=4500 islands=13 fill=32.2% td_spread=0.1% angle_mean=0.78 real_ov=0 uv_sel_ov=17
Info: Quality [SmartUV] — Texel density spread 49.9% (min 0.06x, max 5.27x), angle error 0.3 deg mean / 46.6 deg max.
Info: Packing — 33.3% of the UV square covered (per tile over 3 tiles), 41.6% of the occupied area used, 24 islands.
Info: No real overlaps: all 36 bounding-box candidates cleared the overlap test.
Info: Batch finished (1 objects, 1 meshes) — 1 completed, 0 failed.
GATE_B2_OK | res={'FINISHED'} PROP_CapsulaCurva faces=8192 islands=1 tiles=3 fill_per_tile=33.3% straddle=0 real_ov=0 uv_sel_ov=221
Info: Batch finished (3 objects, 2 meshes) — 2 completed, 0 failed.
GATE_B3_OK | res={'FINISHED'} linked_same=True cassa_faces=640 islands=6 fill=25.0% real_ov=0 uv_sel_ov=0
LIFECYCLE_OK | off_ok=True on_ok=True check={'FINISHED'}
```

## Discrepancies / Findings
1. **Intra-island self-overlaps in `uv.select_overlap()`**: `DistortionAnalyzer.find_real_overlaps_detailed` reported `0` inter-island overlaps on every tested mesh (confirmed `inter_hits=0` geometrically). However, Blender's `uv.select_overlap()` selected intra-island self-overlapping/folded faces on curved/concave islands after `uv.unwrap` + `minimize_stretch`: `26` faces on `bolt_action_rifle_7_62` (`intra_hits=20`), `15` grazing faces on `bolt_action_rifle_7_62_scope` (`intra_hits=0`), `13` on `bolt_action_rifle_7_62_bolt_b` (`intra_hits=6`), `8` to `17` on `PROP_Meccanico`, and `221` on `PROP_CapsulaCurva` (`intra_hits=53`, `inter_hits=0`).
2. **Batch global texel density tile spillover (`use_udim=False`)**: When `process_selected=True` and `normalize_texel_density=True`, `uv.pack_islands(scale=False)` preserves global texel density across objects, so larger meshes (`bolt_action_rifle_7_62`, `scope`, `wrap`, `bolt_a`, `bolt_b`, and `PROP_Meccanico` batched with `PROP_CassaSciFi`) overflow `[0, 1]^2` across 3 to 4 tiles (`Coverage scaling skipped: a global texel density target is in use`).

## 4. Targeted GUI Recheck After UDIM `use_uv_select_sync` Fix (`g1_52_recheck`)
- [x] `PROP_CapsulaCurva` (`use_udim=True, udim_max_tiles=3`): `RECHECK_CAPSULA_OK | tiles=3 fill=33.3% straddle=0 inter_ov=0 sync_preserved=True->True`
- [x] `FortyCubes` single-material 40-cube mesh (`use_udim=True, udim_max_tiles=3`): `RECHECK_40CUBES_OK | faces=240 islands=40 tiles=3 fill=90.0% straddle=0 inter_ov=0 uv_sel_ov=0 sync_preserved=True->True`
- [x] `PROP_Meccanico` (`use_udim=False`): `RECHECK_MECCANICO_OK | faces=4500 fill=32.2% td_spread=0.1% inter_ov=0 sync_preserved=True->True`
- [x] `bolt_action_rifle_7_62` (7/7 meshes, `process_selected=True`): `RECHECK_RIFLE_OK | 7/7 meshes inter_ov=0 sync_preserved=True->True`
- [x] `VERDICT: GUI RECHECK PASS - 2026-12-05 - Blender 5.2.0 LTS` (`gate_stderr.txt` = `0` bytes)

## Verdict
GATE PASS (0 inter-island overlaps across all tested meshes, 0 flipped faces, 0 UDIM straddling faces, `use_uv_select_sync` preserved; intra-island concave-strip self-folds recorded above)
