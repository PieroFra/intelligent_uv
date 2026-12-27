# -*- coding: utf-8 -*-
"""
Integration tests for v1.3 physical texel density (px/m & px/cm),
non-uniform world-space TD normalization, linked-mesh instance policies,
and TARGET_PX_M pipeline underflow/overflow/UDIM-spill behavior.
"""

import importlib
import math
import os
import sys
import traceback
from types import SimpleNamespace

import bmesh
import bpy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(ROOT))
PACKAGE = os.path.basename(ROOT)


def module(name):
    return importlib.import_module(PACKAGE + "." + name)


def _purge():
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    for mesh in list(bpy.data.meshes):
        if mesh.users == 0:
            bpy.data.meshes.remove(mesh)


def _link_bmesh(name, bm, scale=(1.0, 1.0, 1.0), uv_name="SmartUV"):
    bm.normal_update()
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    mesh.validate()
    mesh.update()
    if uv_name in mesh.uv_layers:
        mesh.uv_layers.active = mesh.uv_layers[uv_name]
    obj = bpy.data.objects.new(name, mesh)
    obj.scale = scale
    bpy.context.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    bpy.context.view_layer.update()
    return obj


def _make_multi_island_grid(name, rects_xy, scale=(1.0, 1.0, 1.0), uv_scales=None):
    """Builds disjoint XY quads with optional per-island UV scale distortion."""
    bm = bmesh.new()
    for idx, (x0, y0, x1, y1) in enumerate(rects_xy):
        z = float(idx) * 0.2
        v0 = bm.verts.new((x0, y0, z))
        v1 = bm.verts.new((x1, y0, z))
        v2 = bm.verts.new((x1, y1, z))
        v3 = bm.verts.new((x0, y1, z))
        bm.faces.new((v0, v1, v2, v3))
    bm.faces.ensure_lookup_table()
    uv_lay = bm.loops.layers.uv.new("SmartUV")
    for idx, f in enumerate(bm.faces):
        sc = uv_scales[idx] if uv_scales else 1.0
        for loop in f.loops:
            loop[uv_lay].uv = (loop.vert.co.x * sc, loop.vert.co.y * sc)
    return _link_bmesh(name, bm, scale=scale)


def _straddle_count(mesh, uv_layer):
    count = 0
    for poly in mesh.polygons:
        pts = [(float(uv_layer.data[li].uv.x), float(uv_layer.data[li].uv.y)) for li in poly.loop_indices]
        us = {int(math.floor(u)) for u, _ in pts}
        vs = {int(math.floor(v)) for _, v in pts}
        if len(us) > 1 or len(vs) > 1:
            count += 1
    return count


def test_nonuniform_1_1_10_world_td_parity():
    _purge()
    td_mod = module("texel_density")
    api = module("api")

    # 1. Direct TexelDensityNormalizer.normalize on non-uniform (1, 1, 10) multi-island mesh:
    # Island 0 lies in XY (unaffected by Z scale), Island 1 lies in XZ (10x Z scale).
    bm = bmesh.new()
    # XY quad 2x2 (world area = 4.0)
    a0 = bm.verts.new((0.0, 0.0, 0.0))
    a1 = bm.verts.new((2.0, 0.0, 0.0))
    a2 = bm.verts.new((2.0, 2.0, 0.0))
    a3 = bm.verts.new((0.0, 2.0, 0.0))
    bm.faces.new((a0, a1, a2, a3))
    # XZ quad 2x2 (world area = 2 * 20 = 40.0)
    b0 = bm.verts.new((4.0, 0.0, 0.0))
    b1 = bm.verts.new((6.0, 0.0, 0.0))
    b2 = bm.verts.new((6.0, 0.0, 2.0))
    b3 = bm.verts.new((4.0, 0.0, 2.0))
    bm.faces.new((b0, b1, b2, b3))

    bm.faces.ensure_lookup_table()
    uv_lay = bm.loops.layers.uv.new("SmartUV")
    for li, uv in zip(bm.faces[0].loops, ((0, 0), (0.2, 0), (0.2, 0.2), (0, 0.2))):
        li[uv_lay].uv = uv
    for li, uv in zip(bm.faces[1].loops, ((0.3, 0), (0.5, 0), (0.5, 0.2), (0.3, 0.2))):
        li[uv_lay].uv = uv

    obj = _link_bmesh("AnisoTwoIslands", bm, scale=(1.0, 1.0, 10.0))
    ma = module("mesh_analysis").MeshAnalyzer.analyze(obj.data)
    isl = module("island_extraction").IslandExtractor.analyze(
        obj, settings=SimpleNamespace(uv_layer_name="SmartUV")
    )
    res = td_mod.TexelDensityNormalizer.normalize(obj, isl, ma, uv_layer_name="SmartUV")
    assert res["ok"] is True

    uv_layer = obj.data.uv_layers["SmartUV"]
    td0 = td_mod.measure_texel_density_px_m(obj, uv_layer, [0], 2048.0)
    td1 = td_mod.measure_texel_density_px_m(obj, uv_layer, [1], 2048.0)
    spread = abs(td0 - td1) / (0.5 * (td0 + td1))
    assert spread < 0.01, f"Expected near-zero world TD spread after normalize, got {spread:.4f} ({td0} vs {td1})"

    # 2. Full api.run_native_pipeline on (1, 1, 10) cube with stop_on_blockers=False
    _purge()
    bpy.ops.mesh.primitive_cube_add(size=2.0)
    cube = bpy.context.active_object
    cube.scale = (1.0, 1.0, 10.0)
    bpy.context.view_layer.update()

    settings = api.default_settings()
    settings.stop_on_blockers = False
    settings.normalize_texel_density = True
    state = api.analyze_and_plan(cube, settings, context=bpy.context)
    assert state is not None and not state.get("blocked")
    assert api.prepare_write(state) is True
    assert api.run_native_pipeline(state, context=bpy.context) is True

    cube_uv = cube.data.uv_layers["SmartUV"]
    face_tds = [
        td_mod.measure_texel_density_px_m(cube, cube_uv, [fidx], 2048.0)
        for fidx in range(len(cube.data.polygons))
    ]
    mean_td = sum(face_tds) / len(face_tds)
    pipe_spread = (max(face_tds) - min(face_tds)) / mean_td
    assert pipe_spread < 0.02, f"Expected <2% world TD spread on (1,1,10) cube, got {pipe_spread:.4f} ({face_tds})"


def test_measure_and_apply_target_td_pxm_and_pxcm():
    _purge()
    td_mod = module("texel_density")
    obj = _make_multi_island_grid("UnitQuad", [(0.0, 0.0, 2.0, 2.0)], uv_scales=[0.5])
    # 2x2m quad (world_area=4.0), UV [0,1]^2 (uv_area=1.0) -> 2048 * sqrt(1/4) = 1024 px/m
    mesh = obj.data
    uv_layer = mesh.uv_layers["SmartUV"]
    td_m = td_mod.measure_texel_density_px_m(obj, uv_layer, [0], 2048.0, unit_scale=1.0, unit='PX_M')
    td_cm = td_mod.measure_texel_density_px_m(obj, uv_layer, [0], 2048.0, unit_scale=1.0, unit='PX_CM')
    td_scaled = td_mod.measure_texel_density_px_m(obj, uv_layer, [0], 2048.0, unit_scale=0.01, unit='PX_M')
    assert abs(td_m - 1024.0) < 0.5, f"Expected 1024 px/m, got {td_m}"
    assert abs(td_cm - 10.24) < 0.01, f"Expected 10.24 px/cm, got {td_cm}"
    assert abs(td_scaled - 102400.0) < 5.0, f"Expected 102400 px/m at unit_scale=0.01, got {td_scaled}"

    isl = module("island_extraction").IslandExtractor.analyze(
        obj, settings=SimpleNamespace(uv_layer_name="SmartUV")
    )
    res_m = td_mod.apply_target_td_px_m(obj, isl, target_td=512.0, resolution_px=2048, unit='PX_M')
    assert res_m["ok"] is True and res_m["scaled_islands"] == 1
    got_m = td_mod.measure_texel_density_px_m(obj, uv_layer, [0], 2048.0, unit='PX_M')
    assert abs(got_m - 512.0) < 0.5, f"Expected 512 px/m after apply, got {got_m}"

    res_cm = td_mod.apply_target_td_px_m(obj, isl, target_td=2.56, resolution_px=2048, unit='PX_CM')
    assert res_cm["ok"] is True
    got_cm = td_mod.measure_texel_density_px_m(obj, uv_layer, [0], 2048.0, unit='PX_CM')
    assert abs(got_cm - 2.56) < 0.01, f"Expected 2.56 px/cm after apply, got {got_cm}"


def test_global_target_density_linked_policies():
    _purge()
    td_mod = module("texel_density")

    bpy.ops.mesh.primitive_cube_add(size=2.0)
    obj_a = bpy.context.active_object
    obj_a.name = "LinkedA"
    obj_a.scale = (1.0, 1.0, 1.0)  # area = 24

    obj_b = bpy.data.objects.new("LinkedB", obj_a.data)
    obj_b.scale = (2.0, 2.0, 2.0)  # area = 96
    bpy.context.collection.objects.link(obj_b)

    obj_c = bpy.data.objects.new("LinkedC", obj_a.data)
    obj_c.scale = (3.0, 3.0, 3.0)  # area = 216
    bpy.context.collection.objects.link(obj_c)

    bpy.context.view_layer.objects.active = obj_b
    bpy.context.view_layer.update()
    objs = [obj_a, obj_b, obj_c]

    expected_areas = {
        "FIRST_INSTANCE": 24.0,
        "MAX_SCALE_INSTANCE": 216.0,
        "ACTIVE_INSTANCE": 96.0,
        "AVERAGE_INSTANCES": (24.0 + 96.0 + 216.0) / 3.0,
    }
    for policy, exp_area in expected_areas.items():
        res = td_mod.global_target_density(objs, coverage=0.95, policy=policy)
        assert res["ok"] is True and res["meshes"] == 1
        assert abs(res["max_area"] - exp_area) < 1e-3, (
            f"Policy {policy}: expected max_area={exp_area}, got {res['max_area']}"
        )
        assert abs(res["target_density"] - (0.95 / exp_area)) < 1e-6


def test_pipeline_target_pxm_underflow_and_overflow():
    api = module("api")
    td_mod = module("texel_density")

    # 1. Underflow: 1x1m quad at 256 px/m @ 2048px -> uv_area = 0.015625 << 0.95
    _purge()
    obj_u = _make_multi_island_grid("UnderflowQuad", [(0.0, 0.0, 1.0, 1.0)])
    s_u = api.default_settings()
    s_u.td_mode = 'TARGET_PX_M'
    s_u.td_target_px_m = 256.0
    s_u.texture_resolution_mode = '2K'
    s_u.target_coverage = 0.95
    s_u.allow_udim_overflow = False
    state_u = api.analyze_and_plan(obj_u, s_u, context=bpy.context)
    assert api.prepare_write(state_u) is True
    assert api.run_native_pipeline(state_u, context=bpy.context) is True
    assert not state_u.get("udim_tiles")
    got_u = td_mod.measure_texel_density_px_m(obj_u, obj_u.data.uv_layers["SmartUV"], None, 2048.0)
    assert abs(got_u - 256.0) < 1.0, f"Expected exact 256 px/m (coverage skipped), got {got_u}"

    # 2. Overflow with allow_udim_overflow=False: warns "over 1 tile", preserves 1024 px/m
    _purge()
    obj_o = _make_multi_island_grid(
        "OverflowNoSpill",
        [(0.0, 0.0, 2.0, 4.0), (3.0, 0.0, 5.0, 4.0)],  # 2 islands, total 16 m^2
    )
    s_o = api.default_settings()
    s_o.td_mode = 'TARGET_PX_M'
    s_o.td_target_px_m = 1024.0
    s_o.texture_resolution_mode = '2K'
    s_o.allow_udim_overflow = False
    s_o.pack_engine = 'BITMASK'  # avoid Blender shrink on overflow so TD is verifiable
    msgs = []
    state_o = api.analyze_and_plan(obj_o, s_o, context=bpy.context, report=lambda lvl, m: msgs.append((lvl, m)))
    assert api.prepare_write(state_o) is True
    assert api.run_native_pipeline(
        state_o, context=bpy.context, report=lambda lvl, m: msgs.append((lvl, m))
    ) is True
    assert any("over 1 tile" in m for lvl, m in msgs if lvl == "WARNING"), (
        f"Expected 'over 1 tile' overflow warning, got {msgs}"
    )
    assert not state_o.get("udim_tiles")
    got_o = td_mod.measure_texel_density_px_m(obj_o, obj_o.data.uv_layers["SmartUV"], None, 2048.0)
    assert abs(got_o - 1024.0) < 2.0, f"Expected preserved 1024 px/m on overflow, got {got_o}"

    # 3. Overflow with allow_udim_overflow=True (use_udim=False): auto-triggers multi-tile UDIM
    _purge()
    rects = [(float(i * 3), 0.0, float(i * 3) + 1.6, 1.6) for i in range(5)]  # 5 islands * 2.56m^2 = 12.8 m^2 -> 3.2 UV tiles @ 1024 px/m
    obj_s = _make_multi_island_grid("OverflowAutoSpill", rects)
    s_s = api.default_settings()
    s_s.td_mode = 'TARGET_PX_M'
    s_s.td_target_px_m = 1024.0
    s_s.texture_resolution_mode = '2K'
    s_s.use_udim = False
    s_s.allow_udim_overflow = True
    state_s = api.analyze_and_plan(obj_s, s_s, context=bpy.context)
    assert api.prepare_write(state_s) is True
    assert api.run_native_pipeline(state_s, context=bpy.context) is True
    assert (state_s.get("udim_tiles") or 0) > 1, f"Expected auto UDIM spill >1 tiles, got {state_s.get('udim_tiles')}"
    uv_s = obj_s.data.uv_layers["SmartUV"]
    assert _straddle_count(obj_s.data, uv_s) == 0, "Auto-spilled UDIM has tile straddles"
    got_s = td_mod.measure_texel_density_px_m(obj_s, uv_s, None, 2048.0)
    assert abs(got_s - 1024.0) < 2.0, f"Expected preserved 1024 px/m across UDIM spill, got {got_s}"


TESTS = (
    test_nonuniform_1_1_10_world_td_parity,
    test_measure_and_apply_target_td_pxm_and_pxcm,
    test_global_target_density_linked_policies,
    test_pipeline_target_pxm_underflow_and_overflow,
)


if __name__ == "__main__":
    passed = 0
    failed = 0
    for test in TESTS:
        try:
            test()
            print(f"CHECK {test.__name__} PASS")
            passed += 1
        except Exception:
            print(f"CHECK {test.__name__} FAIL")
            failed += 1
            traceback.print_exc()
    _purge()
    print(f"RISULTATO passati={passed} falliti={failed} totale={len(TESTS)}")
    sys.exit(1 if failed else 0)
