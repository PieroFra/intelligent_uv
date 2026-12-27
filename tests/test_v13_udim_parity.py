# -*- coding: utf-8 -*-
"""
Integration tests for v1.3 UDIM rules, cross-tile TD parity, and packer routing:
  - udim.parse_material_tile_rules & udim.assign_with_rules (PIN_TILE, GROUP_TOGETHER, ISOLATE, auto_spill)
  - udim.pack_per_tile preserve_scale=True (pre-pack d* + post-pack parity, straddle=0) vs False
  - headless udim._shelf_pack_tile, MinimalUVExecutor.pack_islands pack_engine='BITMASK' and 'AUTO' fallback
"""

import importlib
import json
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
    for mat in list(bpy.data.materials):
        if mat.users == 0:
            bpy.data.materials.remove(mat)


def _link_bmesh(name, bm, mat_names=None, uv_name="SmartUV"):
    bm.normal_update()
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    mesh.validate()
    mesh.update()
    if mat_names:
        for mn in mat_names:
            mesh.materials.append(bpy.data.materials.new(mn))
    if uv_name in mesh.uv_layers:
        mesh.uv_layers.active = mesh.uv_layers[uv_name]
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    bpy.context.view_layer.update()
    return obj


def _poly_area_2d(pts):
    acc = 0.0
    n = len(pts)
    for i in range(n):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % n]
        acc += x0 * y1 - x1 * y0
    return 0.5 * abs(acc)


def _straddle_count(mesh, uv_layer):
    count = 0
    for poly in mesh.polygons:
        pts = [(float(uv_layer.data[li].uv.x), float(uv_layer.data[li].uv.y)) for li in poly.loop_indices]
        us = {int(math.floor(u)) for u, _ in pts}
        vs = {int(math.floor(v)) for _, v in pts}
        if len(us) > 1 or len(vs) > 1:
            count += 1
    return count


def _overlaps(obj, uv_name, isl):
    det = module("distortion").DistortionAnalyzer.find_real_overlaps_detailed(
        obj.data, obj.data.uv_layers[uv_name], isl
    )
    return len(det.get("overlaps", []) or [])


def test_parse_material_tile_rules_and_assign_with_rules():
    udim = module("udim")

    # Parse array JSON, dict JSON, and invalid inputs
    arr_rules = udim.parse_material_tile_rules(json.dumps([
        {"material": "Wood", "action": "PIN_TILE", "tile": 1003},
        {"material": "MetalA", "action": "GROUP_TOGETHER", "group": "Metals", "tile": 1001},
    ]))
    assert len(arr_rules) == 2
    assert arr_rules[0].material == "Wood" and arr_rules[0].action == "PIN_TILE" and arr_rules[0].tile == 1003

    dict_rules = udim.parse_material_tile_rules(json.dumps({
        "Glass": {"action": "ISOLATE"},
        "Trim": 1004,
    }))
    assert len(dict_rules) == 2
    assert dict_rules[0].action == "ISOLATE"
    assert dict_rules[1].action == "PIN_TILE" and dict_rules[1].tile == 1004
    assert udim.parse_material_tile_rules("") == []
    assert udim.parse_material_tile_rules("{bad json") == []

    # Real 4-material mesh
    _purge()
    bm = bmesh.new()
    for idx in range(4):
        x0 = float(idx * 2)
        v0 = bm.verts.new((x0, 0.0, 0.0))
        v1 = bm.verts.new((x0 + 1.0, 0.0, 0.0))
        v2 = bm.verts.new((x0 + 1.0, 1.0, 0.0))
        v3 = bm.verts.new((x0, 1.0, 0.0))
        f = bm.faces.new((v0, v1, v2, v3))
        f.material_index = idx
    uv_lay = bm.loops.layers.uv.new("SmartUV")
    for f in bm.faces:
        for loop in f.loops:
            loop[uv_lay].uv = (loop.vert.co.x * 0.1, loop.vert.co.y * 0.1)

    obj = _link_bmesh("RulesObj", bm, mat_names=["Wood", "MetalA", "MetalB", "Glass"])
    mat_an = module("material_analysis").MaterialAnalyzer.analyze(obj)
    isl_an = module("island_extraction").IslandExtractor.analyze(
        obj, settings=SimpleNamespace(uv_layer_name="SmartUV")
    )

    rules = udim.parse_material_tile_rules([
        {"material": "Wood", "action": "PIN_TILE", "tile": 1003},
        {"material": "MetalA", "action": "GROUP_TOGETHER", "group": "Metals", "tile": 1001},
        {"material": "MetalB", "action": "GROUP_TOGETHER", "group": "Metals", "tile": 1001},
        {"material": "Glass", "action": "ISOLATE"},
    ])
    assign = udim.assign_with_rules(isl_an, mat_an, rules, max_tiles=10, auto_spill=False)
    id_by_face = {rec["faces"][0]: rec["id"] for rec in isl_an.islands}
    wood_id = id_by_face[0]
    metala_id = id_by_face[1]
    metalb_id = id_by_face[2]
    glass_id = id_by_face[3]
    assert assign[wood_id] == (2, 0), f"Wood should pin to 1003 (2,0), got {assign[wood_id]}"
    assert assign[metala_id] == assign[metalb_id], (
        f"MetalA & MetalB should share tile, got {assign[metala_id]} vs {assign[metalb_id]}"
    )
    assert assign[glass_id] not in (assign[wood_id], assign[metala_id]), (
        f"Glass should isolate on unique tile, got {assign[glass_id]}"
    )

    # Test auto_spill when 2 large islands share one tile (area 0.6 + 0.6 > 0.78)
    _purge()
    bm2 = bmesh.new()
    for idx in range(2):
        x0 = float(idx * 2)
        v0 = bm2.verts.new((x0, 0.0, 0.0))
        v1 = bm2.verts.new((x0 + 1.0, 0.0, 0.0))
        v2 = bm2.verts.new((x0 + 1.0, 1.0, 0.0))
        v3 = bm2.verts.new((x0, 1.0, 0.0))
        f = bm2.faces.new((v0, v1, v2, v3))
        f.material_index = 0
    uv2 = bm2.loops.layers.uv.new("SmartUV")
    for f in bm2.faces:
        for loop, uv in zip(f.loops, ((0.0, 0.0), (0.8, 0.0), (0.8, 0.75), (0.0, 0.75))):
            loop[uv2].uv = uv
    obj2 = _link_bmesh("SpillObj", bm2, mat_names=["SharedMat"])
    mat2 = module("material_analysis").MaterialAnalyzer.analyze(obj2)
    isl2 = module("island_extraction").IslandExtractor.analyze(
        obj2, settings=SimpleNamespace(uv_layer_name="SmartUV")
    )
    spill_rules = udim.parse_material_tile_rules([{"material": "SharedMat", "action": "PIN_TILE", "tile": 1001}])
    assign2 = udim.assign_with_rules(isl2, mat2, spill_rules, max_tiles=10, auto_spill=True, target_fill=0.78)
    assert len(set(assign2.values())) == 2, f"Expected auto_spill onto 2 tiles, got {assign2}"


def _build_80_20_mesh(uv_scale_mat0=0.1, uv_scale_mat1=0.5):
    """Creates 80%/20% 3D area 2-material mesh with mismatched initial UV scales."""
    bm = bmesh.new()
    # Mat 0: 4x2m quad panel (area = 8.0)
    v0 = bm.verts.new((0.0, 0.0, 0.0))
    v1 = bm.verts.new((4.0, 0.0, 0.0))
    v2 = bm.verts.new((4.0, 2.0, 0.0))
    v3 = bm.verts.new((0.0, 2.0, 0.0))
    f0 = bm.faces.new((v0, v1, v2, v3))
    f0.material_index = 0
    # Mat 1: 2x1m quad panel (area = 2.0)
    w0 = bm.verts.new((6.0, 0.0, 0.0))
    w1 = bm.verts.new((8.0, 0.0, 0.0))
    w2 = bm.verts.new((8.0, 1.0, 0.0))
    w3 = bm.verts.new((6.0, 1.0, 0.0))
    f1 = bm.faces.new((w0, w1, w2, w3))
    f1.material_index = 1

    uv_lay = bm.loops.layers.uv.new("SmartUV")
    for loop in f0.loops:
        loop[uv_lay].uv = (loop.vert.co.x * uv_scale_mat0, loop.vert.co.y * uv_scale_mat0)
    for loop in f1.loops:
        loop[uv_lay].uv = ((loop.vert.co.x - 6.0) * uv_scale_mat1, loop.vert.co.y * uv_scale_mat1)

    return _link_bmesh("UDIM80_20", bm, mat_names=["Mat80", "Mat20"])


def test_pack_per_tile_preserve_scale_true_vs_false():
    udim = module("udim")

    # Case A: preserve_scale=True -> cross-tile TD parity (~1.0) and straddle == 0
    _purge()
    obj_a = _build_80_20_mesh()
    mat_a = module("material_analysis").MaterialAnalyzer.analyze(obj_a)
    isl_a = module("island_extraction").IslandExtractor.analyze(
        obj_a, settings=SimpleNamespace(uv_layer_name="SmartUV")
    )
    assign_a = udim.assign_by_material(isl_a, mat_a, max_tiles=10)
    packed_a = udim.pack_per_tile(obj_a, "SmartUV", isl_a, assign_a, 0.01, preserve_scale=True)
    assert packed_a == 2
    udim.offset_islands(obj_a.data, obj_a.data.uv_layers["SmartUV"], isl_a, assign_a)

    uv_a = obj_a.data.uv_layers["SmartUV"]
    assert _straddle_count(obj_a.data, uv_a) == 0
    tds = []
    for fidx in (0, 1):
        poly = obj_a.data.polygons[fidx]
        auv = _poly_area_2d([(float(uv_a.data[li].uv.x), float(uv_a.data[li].uv.y)) for li in poly.loop_indices])
        a3d = float(poly.area)
        tds.append(math.sqrt(auv / a3d))
    ratio_a = max(tds) / min(tds)
    assert ratio_a <= 1.01, f"Expected cross-tile TD parity <= 1.01, got {ratio_a} ({tds})"

    # Case B: preserve_scale=False -> independent per-tile fill, straddle == 0
    _purge()
    obj_b = _build_80_20_mesh()
    mat_b = module("material_analysis").MaterialAnalyzer.analyze(obj_b)
    isl_b = module("island_extraction").IslandExtractor.analyze(
        obj_b, settings=SimpleNamespace(uv_layer_name="SmartUV")
    )
    assign_b = udim.assign_by_material(isl_b, mat_b, max_tiles=10)
    packed_b = udim.pack_per_tile(obj_b, "SmartUV", isl_b, assign_b, 0.01, preserve_scale=False)
    assert packed_b == 2
    udim.offset_islands(obj_b.data, obj_b.data.uv_layers["SmartUV"], isl_b, assign_b)

    uv_b = obj_b.data.uv_layers["SmartUV"]
    assert _straddle_count(obj_b.data, uv_b) == 0
    auv0 = _poly_area_2d([(float(uv_b.data[li].uv.x), float(uv_b.data[li].uv.y)) for li in obj_b.data.polygons[0].loop_indices])
    auv1 = _poly_area_2d([(float(uv_b.data[li].uv.x), float(uv_b.data[li].uv.y)) for li in obj_b.data.polygons[1].loop_indices])
    # Both independent 2:1 rectangles fill ~0.48 of their tile independently (no parity downscale)
    assert auv1 > 0.35, f"Expected tile 1002 independent fill (>0.35), got {auv1} (auv0={auv0})"


def test_headless_shelf_pack_and_executor_bitmask_auto():
    udim = module("udim")
    executor = module("uv_executor").MinimalUVExecutor

    def _make_overlapping_pair(name):
        _purge()
        bm = bmesh.new()
        for idx in range(2):
            v0 = bm.verts.new((0.0, 0.0, float(idx)))
            v1 = bm.verts.new((0.4, 0.0, float(idx)))
            v2 = bm.verts.new((0.4, 0.4, float(idx)))
            v3 = bm.verts.new((0.0, 0.4, float(idx)))
            bm.faces.new((v0, v1, v2, v3))
        uv_lay = bm.loops.layers.uv.new("SmartUV")
        for f in bm.faces:
            for loop in f.loops:
                loop[uv_lay].uv = (loop.vert.co.x, loop.vert.co.y)
        return _link_bmesh(name, bm)

    # 1. udim._shelf_pack_tile directly
    obj1 = _make_overlapping_pair("ShelfTest")
    isl1 = module("island_extraction").IslandExtractor.analyze(
        obj1, settings=SimpleNamespace(uv_layer_name="SmartUV")
    )
    ok_shelf = udim._shelf_pack_tile(
        obj1.data, obj1.data.uv_layers["SmartUV"], isl1.islands, 0.01, preserve_scale=True
    )
    assert ok_shelf is True
    assert _overlaps(obj1, "SmartUV", _islands := module("island_extraction").IslandExtractor.analyze(
        obj1, settings=SimpleNamespace(uv_layer_name="SmartUV")
    )) == 0
    del _islands

    # 2. MinimalUVExecutor.pack_islands(..., pack_engine='BITMASK')
    obj2 = _make_overlapping_pair("BitmaskExecTest")
    ok_bm, msg_bm = executor.pack_islands(
        obj2, 0.01, preserve_scale=False, uv_layer_name="SmartUV",
        pack_engine='BITMASK', pack_grid_size=256,
    )
    assert ok_bm is True and "Bitmask" in msg_bm, f"Expected Bitmask success, got {(ok_bm, msg_bm)}"
    assert _overlaps(obj2, "SmartUV", module("island_extraction").IslandExtractor.analyze(
        obj2, settings=SimpleNamespace(uv_layer_name="SmartUV")
    )) == 0

    # 3. MinimalUVExecutor.pack_islands(..., pack_engine='AUTO') fallback when uv.pack_islands raises RuntimeError
    obj3 = _make_overlapping_pair("AutoFallbackTest")
    orig_call = executor._call_pack_islands
    try:
        executor._call_pack_islands = staticmethod(lambda **_kw: (_ for _ in ()).throw(RuntimeError("No UV editor")))
        ok_auto, msg_auto = executor.pack_islands(
            obj3, 0.01, preserve_scale=False, uv_layer_name="SmartUV",
            pack_engine='AUTO', pack_grid_size=512,
        )
    finally:
        executor._call_pack_islands = orig_call

    assert ok_auto is True and "Bitmask" in msg_auto, f"Expected AUTO->Bitmask fallback, got {(ok_auto, msg_auto)}"
    assert _overlaps(obj3, "SmartUV", module("island_extraction").IslandExtractor.analyze(
        obj3, settings=SimpleNamespace(uv_layer_name="SmartUV")
    )) == 0


TESTS = (
    test_parse_material_tile_rules_and_assign_with_rules,
    test_pack_per_tile_preserve_scale_true_vs_false,
    test_headless_shelf_pack_and_executor_bitmask_auto,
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
