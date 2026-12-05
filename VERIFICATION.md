# Verification Record: Intelligent UV Mapping

Release verification records, newest first. Every number below is read from a
real log, hash file or verdict line, and each one names its source.

## 1.0.0 - 2026-12-05

| Item | Value | Source |
|---|---|---|
| ZIP (GitHub edition) | `dist/intelligent_uv-1.0.0.zip` (244315 bytes), 49 files (45 `.py`, 4 docs), folder `intelligent_uv/` | `dist/intelligent_uv-1.0.0.files.txt` |
| SHA-256 | `b914f1235074f5665d64f97d4b8d8e6b555af6cb61664b6c5cf8a58eb6ac2ab4` | `dist/intelligent_uv-1.0.0.sha256` |
| ZIP (Native, Blender Extensions edition) | `dist/intelligent_uv-1.0.0-nativo-extension.zip` (209972 bytes), 0 `rizomuv` entries | `dist/intelligent_uv-1.0.0-nativo-extension.zip` |
| SHA-256 (native) | `a00fc201eba3df20adaf27590173b203023ed590d01946af3a42c1d7f864f213` | `dist/intelligent_uv-1.0.0-nativo-extension.sha256` |
| UI Probe (`.opencode\scripts\run_ui_probe.ps1`) | `UI_SUMMARY labels=91 flagged=0 region_width=561 min_safe_width=422` (`it_IT` and `en_US`) | `%TEMP%\opencode\iuv_gui\ui_report.txt` |
| G3 Native Install Gate (`.opencode\scripts\gate_g3_native_install.ps1`) | `G3_NATIVE OK \| estensione abilitata, pannello e operatore run registrati, run() OK (SmartUV created), moduli esclusi assenti` | `gate_g3_native_install.ps1` |
| G1 Real Blender 5.2 GUI Gate | `bolt_action_rifle_7_62` (7/7 meshes, 19,985 faces, `check`, `diagnose`, `preview`/`discard_preview`, `run` with `0` inter-island overlaps), `showcase_pro.blend` (`PROP_Meccanico`, `PROP_CapsulaCurva` 3-tile UDIM `straddle=0`, multi-object + linked-dup batch `3 objects, 2 meshes`), `FortyCubes` 3-tile UDIM (`90.0%` fill, `straddle=0`, `uv.select_overlap()=0`), `use_uv_select_sync` preserved (`True` to `True`), `addon_disable` to `addon_enable` lifecycle `FINISHED`; intra-island `uv.select_overlap()` folds recorded in `docs/GATE_G1_CHECKLIST.md` | `docs/GATE_G1_CHECKLIST.md`, `%TEMP%\opencode\intelligent_uv_gui\` |

## 0.40.0 - 2026-12-01

| Item | Value | Source |
|---|---|---|
| ZIP (GitHub edition) | `dist/intelligent_uv-0.40.0.zip` (232797 bytes), 48 entries, 0 duplicates, folder `intelligent_uv/` | `package_release.ps1` PACKAGE/ZIP lines; entry list re-read with `System.IO.Compression` |
| SHA-256 | `1c6cb584fed0b1b361da6e1e42cf16a07756799a49b099f68ed5b51bdccd1bf1` | `dist/intelligent_uv-0.40.0.sha256`, recomputed match |
| ZIP (Native, Blender Extensions edition) | `dist/intelligent_uv-0.40.0-nativo-extension.zip` (198317 bytes), 44 entries, manifest and `__init__.py` at the root, 0 `rizomuv` entries | `build_extension_native.ps1` `EXTENSION_NATIVE_OK` line, rebuilt with `blender --command extension build` and TOML-parsed |
| SHA-256 (native) | `8d6a53fcad614dcba558c298378ca763fb0542bee73b762e74f2a03947269b6e` | sidecar `.sha256`, recomputed match |
| Automated suites | `TOTALE_RELEASE passati=204 falliti=0 totale=204 suite=43` on Blender 5.2.0 LTS | `.opencode/tests/release_0.40.0_all.txt`, one RISULTATO line per suite |
| Gate | `VERDICT_VERIFIED | VERIFY_OK | passed=14 | failed=0 | diff=2 | index=UPDATED | build=SKIPPED | task=rel-040 | run=20261202001157-085cddc0 | verdict_file=MATCH` | `verify.ps1 -TaskTag rel-040 -MaxDiffLines 900` |
| Version guard | manifest == `bl_info` == CHANGELOG heading == README badge and release tags, 4/4 | `tests/test_version_consistency.py` |
| Blender Extensions | **not uploaded for 0.40.0**; the 0.39.0 entry is still `Awaiting Review` | owner decision, 2026-12-01 |

The 29 defects behind this version are listed in `CHANGELOG.md` under 0.40.0;
each one was reproduced before the patch and now has a regression check.

## 0.36.0 - historical record

The 0.36.x ZIPs named below are no longer in `dist/` (the folder is gitignored and
holds only the current release); their sizes and hashes are the record, and the files
can be rebuilt from the tag with `package_release.ps1`.

### Release Artifact (GitHub edition)

| Item | Value |
|---|---|
| ZIP | `dist/intelligent_uv-0.36.0.zip` (236990 bytes) |
| SHA-256 | `d62457832b7e242ab4db284c3356b2f8353af91faf4c7d777c4183ee42b01936` |
| Hash check | value in `dist/intelligent_uv-0.36.0.sha256` |
| Files | 56 total: 52 `.py` (33 root modules + 10 in `operators/` + 9 in `tests/`) + 4 docs (`LICENSE`, `README.md`, `CHANGELOG.md`, `THIRD_PARTY.md`) |
| File list | `dist/intelligent_uv-0.36.0.files.txt` (header: `bl_info.version (0, 36, 0)`, `generated 2026-11-08T21:18:12+01:00 deterministic build`) |

The `dist/` directory is gitignored on purpose: no binary artifacts are
versioned in the repository.

### Native Extension Artifact (Blender Extensions edition)

| Item | Value |
|---|---|
| ZIP | `dist/intelligent_uv-0.36.0-nativo-extension.zip` (213688 bytes) |
| SHA-256 | `9dd0ccc55c23a93e13e4c1849f468e53eb6691ea29470b347579128fbf594f33` (matches `dist/intelligent_uv-0.36.0-nativo-extension.sha256`; the staging variant `dist/intelligent_uv-0.36.0-nativo.zip` has a different hash, `2a1ff221c4cd...e7fad`, and is not the published artifact) |
| Published as | Blender Extensions 0.36.0, status **Awaiting Review**, requested permissions: **Files** only |
| Files | 54 ZIP entries total: 53 payload files (49 `.py` + 4 docs) plus `blender_manifest.toml` — `rizomuv_bridge.py`, `rizomuv_link.py` and `rizomuv_script.py` are physically absent (file list: `dist/intelligent_uv-0.36.0-nativo.files.txt`) |

### Automated Headless Suites (Blender 5.2.0 LTS, build `fbe6228777e7`)

**Smoke suite** (`.opencode/tests/test_out.txt`, run 2026-11-08 21:05):

```
RISULTATO passati=14 falliti=0 totale=14
```

**Regression suite** (`.opencode/verdict.txt`, task `iuv-0360-regression-1108-a`,
run `20261108210226-c5be38f2`):

```
VERIFY_OK | passed=60 | failed=0 | diff=45 | index=UPDATED | build=SKIPPED
```

**UI probe** (`%TEMP%/opencode/iuv_gui/ui_report.txt`, run 2026-11-08 19:51,
labels measured with `blf.dimensions`):

```
UI_SUMMARY labels=88 flagged=0 region_width=561 min_safe_width=422
```

Identical result on `it_IT` and `en_US` (`PROBE it ... labels=88 flagged=0`,
`PROBE en ... labels=88 flagged=0`): the panel labels are drawn in English in
code, so the layout metric is the same in both interface languages.

### Clean Install of the Native Extension (gate G3)

**PASS for the 0.36.0 native artifact**: the gate script
`.opencode/scripts/gate_g3_native_install.ps1` installed
`dist/intelligent_uv-0.36.0-nativo-extension.zip` (SHA-256
`9dd0ccc55c23a93e13e4c1849f468e53eb6691ea29470b347579128fbf594f33`) on a
clean Blender profile; its verdict line is `G3_NATIVE OK` (last line of the
gate run).

### Carried Evidence from 0.35.1

The following proofs were produced against the v0.35.1 artifact and are NOT
re-certified for 0.36.0; they document behavior of the shared pipeline code
that was verified interactively in that cycle:

- Clean install from the v0.35.1 GitHub ZIP (2026-10-25): 7 automated steps,
  0 failures, `bl_info["version"] (0, 35, 1)`.
- Release audit: secrets and PII at HEAD and over full history (2026-10-25):
  0 credential hits, PII only in commit metadata.
- Interactive desktop session with RizomUV 2025.0.117 (2026-10-25): Live Link,
  Lua Script and Auto round trips, face match 100% on `Suzanne` (500/500,
  1968 loops) and `G2TestCube` (6/6, 24 loops).
- Pipeline suite 13/13 (2026-10-25, `.opencode/tests/pipeline_out.txt`).

Re-running these against 0.36.0 is pending and required before claiming the
corresponding gates for this release.

### Gate Summary

| Gate | Verdict |
|---|---|
| G1 smoke + regression on 0.36.0 | **PASS**, 2026-11-08 (14/14 smoke, 68/0 regression, task `iuv-robust-regression-1108-a`, run `20261108215801-bc565270`) |
| G3 clean install of the native extension | **PASS**, `G3_NATIVE OK` on `dist/intelligent_uv-0.36.3-nativo-extension.zip` (SHA-256 `b0b278016c0adb9e7142315a9fb23a30cb225b924cd6d36efe9cb9c85a1345ec`, 2026-11-26, zero `ExternalEngine` / `rizomuv_*` residues in ZIP) |
| G2 RizomUV round trip on 0.36.3 (`feat/0.37-gate-catchup`) | **PASS**, 2026-11-26, Blender 5.2 + RizomUV 2025.0.117 (Link mode): `Suzanne` 500/500 faces, 1968/1968 loops, 0 unmatched; `Cube` 6/6 faces, 24/24 loops, 0 unmatched; all UVs finite in `[0,1]`, `unfold_failed_islands = 0` |
| B3/B4 regression + Native baseline (2026-11-26, Blender 5.2) | **PASS**: `run_tests.ps1` 14/14, `test_native_uv_baseline.py` 3/3, `run_ui_probe.ps1` 88/0 (`flagged=0`), `test_overlap_containment.py` 5/5, `test_curvature_otsu.py` 9/9, `test_auto_params.py` 11/11 |
| Curvature clamp reporting (2026-12-01, Blender 5.2.0 LTS) | **PASS**: full regression `run_tests.ps1` over all 30 suites → `RISULTATO passati=138 falliti=0 totale=138`; smoke 14/14; pipeline 13/13; `verify.ps1 -TaskTag precommit-clamp -Suites test_curvature_otsu.py,test_auto_params.py,test_operators_diagnose_preview.py,test_presets.py` → `VERIFY_OK \| passed=35 \| failed=0 \| index=UPDATED \| run=20261201135147-110466b9`. Two checks added: `test_curvature_otsu.py` 9/9 → 10/10 and `test_operators_diagnose_preview.py` → 13/13 |
| Global bug hunt, 29 fixes (2026-12-01, Blender 5.2.0 LTS) | **PASS**: full regression `run_tests.ps1` over all 42 suites → `RISULTATO passati=200 falliti=0 totale=200`; smoke 14/14; pipeline 13/13; `verify.ps1 -TaskTag fix-globale-29 -MaxDiffLines 400 -Suites test_curvature_otsu.py,test_ops_plumbing.py,test_overlap_containment.py,test_relief_cuts.py,test_presets.py,test_stacking_geometry.py,test_seam_planner_idempotence.py,test_ui_widgets.py` → `VERIFY_OK \| passed=44 \| failed=0 \| index=UPDATED \| run=20261201195448-4c02beab`; `run_ui_probe.ps1` → `UI_SUMMARY labels=91 flagged=0 region_width=561 min_safe_width=422`. 12 suites added (46 checks) plus 16 checks in existing suites. Inventory and reproductions: `_esperimenti/HUNT_GLOBAL_2026-12-01.md` |
| Pipeline suite on 0.36.0 | **NOT RE-RUN** (0.35.1 evidence: 13/13, 2026-10-25) |
| G1 Native pipeline on the Poly Haven CC0 asset `bolt_action_rifle_7_62` | **PASS**, 2026-11-27, Blender 5.2.0 LTS headless, Native mode (`use_rizomuv=False`): 7/7 mesh objects completed (19,985 faces, 930 islands), 0 verified overlapping island pairs, 0 collapsed islands, 0 errors, 26 warnings (disconnected components, island-count ceiling, loose packing), coverage 27.4-58.7% per mesh (mean 47.0%), TD spread 3.7% mean, angle error 0.52 deg mean / 52.44 deg max, total runtime 6.8 s. Layout PNG and JSON report in `C:\Users\checc\Desktop\IntelligentUV_GateG1\`. Note: `DistortionAnalyzer.find_real_overlaps` flagged 563 pairs through its containment branch; pixel-level mask intersection at 1024² showed 0 real overlaps for all flagged pairs on the body mesh (full attribution run) and across all meshes — the point-in-boundary test misreads outlines that touch along seams. Known diagnostic false positive, layout itself is overlap-free. |
