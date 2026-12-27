# -*- coding: utf-8 -*-
"""
Unit & integration tests for v1.3 bitmask concave packer & orientation angles:
  - C-shaped concave hole filling (hole_filled=True, overlaps=0)
  - Sub-cell tiny island (< 1/512) conservative rasterization (no collapse/overlap)
  - respect_pinned_uvs=True (bit-exact pinned island preservation)
  - preserve_scale=False vs preserve_scale=True (overflow returns ok=False + warning)
  - Arbitrary sub-box packing for Trimsheet support
  - orientation.candidate_pack_angles across NONE/AXIS_ALIGNED/CARDINAL/ANY
"""

import importlib
import math
import os
import sys
import traceback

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


def _make_uv_quads_mesh(name, quad_uv_rects, uv_name="SmartUV"):
    """Builds a mesh of disjoint XY quads whose UV coords equal `quad_uv_rects`."""
    bm = bmesh.new()
    for idx, (u0, v0, u1, v1) in enumerate(quad_uv_rects):
        z = float(idx) * 0.1
        v_0 = bm.verts.new((u0, v0, z))
        v_1 = bm.verts.new((u1, v0, z))
        v_2 = bm.verts.new((u1, v1, z))
        v_3 = bm.verts.new((u0, v1, z))
        bm.faces.new((v_0, v_1, v_2, v_3))
    uv_lay = bm.loops.layers.uv.new(uv_name)
    for f, rect in zip(bm.faces, quad_uv_rects):
        u0, v0, u1, v1 = rect
        coords = ((u0, v0), (u1, v0), (u1, v1), (u0, v1))
        for loop, uv in zip(f.loops, coords):
            loop[uv_lay].uv = uv
    bm.normal_update()
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    mesh.validate()
    mesh.update()
    mesh.uv_layers.active = mesh.uv_layers[uv_name]
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    return obj


def _islands(obj, uv_name="SmartUV"):
    from types import SimpleNamespace
    return module("island_extraction").IslandExtractor.analyze(
        obj, settings=SimpleNamespace(uv_layer_name=uv_name)
    )


def _overlaps(obj, uv_name, island_res):
    det = module("distortion").DistortionAnalyzer.find_real_overlaps_detailed(
        obj.data, obj.data.uv_layers[uv_name], island_res
    )
    return len(det.get("overlaps", []) or [])


def test_concave_c_frame_hole_filling():
    _purge()
    bm = bmesh.new()
    # C-shaped concave frame of 7 unit quads in [0,3]x[0,3], cavity [1,3]x[1,2]
    c_cells = [(0, 0), (1, 0), (2, 0), (0, 1), (0, 2), (1, 2), (2, 2)]
    for gx, gy in c_cells:
        v0 = bm.verts.new((float(gx), float(gy), 0.0))
        v1 = bm.verts.new((float(gx + 1), float(gy), 0.0))
        v2 = bm.verts.new((float(gx + 1), float(gy + 1), 0.0))
        v3 = bm.verts.new((float(gx), float(gy + 1), 0.0))
        bm.faces.new((v0, v1, v2, v3))
    bmesh.ops.remove_doubles(bm, verts=list(bm.verts), dist=1e-5)

    # Separate 0.6x0.6 quad outside at [4.0, 4.6]x[0.0, 0.6]
    s0 = bm.verts.new((4.0, 0.0, 0.0))
    s1 = bm.verts.new((4.6, 0.0, 0.0))
    s2 = bm.verts.new((4.6, 0.6, 0.0))
    s3 = bm.verts.new((4.0, 0.6, 0.0))
    bm.faces.new((s0, s1, s2, s3))

    uv_lay = bm.loops.layers.uv.new("SmartUV")
    for f in bm.faces:
        for loop in f.loops:
            loop[uv_lay].uv = (loop.vert.co.x, loop.vert.co.y)

    mesh = bpy.data.meshes.new("CFrameMesh")
    bm.to_mesh(mesh)
    bm.free()
    mesh.validate()
    mesh.update()
    mesh.uv_layers.active = mesh.uv_layers["SmartUV"]
    obj = bpy.data.objects.new("CFrameObj", mesh)
    bpy.context.collection.objects.link(obj)

    isl_before = _islands(obj)
    assert len(isl_before.islands) == 2

    res = module("packer").bitmask_pack_islands(
        mesh, mesh.uv_layers["SmartUV"], isl_before.islands,
        margin_uv=0.01, rotation_mode="ANY", respect_pinned_uvs=False,
        preserve_scale=False, grid_size=512,
    )
    assert res.ok is True, f"bitmask pack failed: {res.warnings}"

    isl_after = _islands(obj)
    assert _overlaps(obj, "SmartUV", isl_after) == 0

    uv_layer = mesh.uv_layers["SmartUV"]
    c_pts = [
        (float(uv_layer.data[li].uv.x), float(uv_layer.data[li].uv.y))
        for fidx in range(7) for li in mesh.polygons[fidx].loop_indices
    ]
    s_pts = [
        (float(uv_layer.data[li].uv.x), float(uv_layer.data[li].uv.y))
        for li in mesh.polygons[7].loop_indices
    ]
    c_box = (min(p[0] for p in c_pts), min(p[1] for p in c_pts),
             max(p[0] for p in c_pts), max(p[1] for p in c_pts))
    s_cx = sum(p[0] for p in s_pts) / len(s_pts)
    s_cy = sum(p[1] for p in s_pts) / len(s_pts)
    hole_filled = (c_box[0] < s_cx < c_box[2]) and (c_box[1] < s_cy < c_box[3])
    assert hole_filled, f"Expected small island inside C-frame bbox {c_box}, got ({s_cx}, {s_cy})"


def test_subcell_tiny_island_conservative_rasterization():
    _purge()
    # Tiny island < 1/512 (~0.00195) overlapping normal island at (0, 0)
    obj = _make_uv_quads_mesh(
        "SubCellTiny",
        [
            (0.0, 0.0, 0.5, 0.5),
            (0.0, 0.0, 0.0005, 0.0005),
        ],
    )
    mesh = obj.data
    uv_layer = mesh.uv_layers["SmartUV"]
    isl_before = _islands(obj)
    res = module("packer").bitmask_pack_islands(
        mesh, uv_layer, isl_before.islands,
        margin_uv=0.005, rotation_mode="NONE", respect_pinned_uvs=False,
        preserve_scale=True, grid_size=512,
    )
    assert res.ok is True, f"Sub-cell pack failed: {res.warnings}"

    # Tiny island must retain non-zero UV span and zero overlaps
    tiny_pts = [(float(uv_layer.data[li].uv.x), float(uv_layer.data[li].uv.y))
                for li in mesh.polygons[1].loop_indices]
    span_u = max(p[0] for p in tiny_pts) - min(p[0] for p in tiny_pts)
    span_v = max(p[1] for p in tiny_pts) - min(p[1] for p in tiny_pts)
    assert span_u > 1e-4 and span_v > 1e-4, f"Tiny island collapsed: {(span_u, span_v)}"
    isl_after = _islands(obj)
    assert _overlaps(obj, "SmartUV", isl_after) == 0


def test_respect_pinned_uvs_bit_exact():
    _purge()
    obj = _make_uv_quads_mesh(
        "PinnedPack",
        [
            (0.1, 0.1, 0.4, 0.4),
            (2.0, 0.0, 2.3, 0.3),
        ],
    )
    mesh = obj.data
    uv_layer = mesh.uv_layers["SmartUV"]
    pinned_loops = set(mesh.polygons[0].loop_indices)
    for li in range(len(mesh.loops)):
        uv_layer.data[li].pin_uv = (li in pinned_loops)
    pinned_before = [
        (float(uv_layer.data[li].uv.x), float(uv_layer.data[li].uv.y))
        for li in mesh.polygons[0].loop_indices
    ]

    isl_before = _islands(obj)
    res = module("packer").bitmask_pack_islands(
        mesh, uv_layer, isl_before.islands,
        margin_uv=0.01, rotation_mode="ANY", respect_pinned_uvs=True,
        preserve_scale=True, grid_size=512,
    )
    assert res.ok is True, f"Pinned pack failed: {res.warnings}"

    pinned_after = [
        (float(uv_layer.data[li].uv.x), float(uv_layer.data[li].uv.y))
        for li in mesh.polygons[0].loop_indices
    ]
    assert pinned_before == pinned_after, f"Pinned UVs moved: {pinned_before} -> {pinned_after}"

    unpinned_after = [
        (float(uv_layer.data[li].uv.x), float(uv_layer.data[li].uv.y))
        for li in mesh.polygons[1].loop_indices
    ]
    assert all(0.0 <= u <= 1.0 and 0.0 <= v <= 1.0 for u, v in unpinned_after), (
        f"Unpinned island outside [0,1]^2: {unpinned_after}"
    )
    isl_after = _islands(obj)
    assert _overlaps(obj, "SmartUV", isl_after) == 0


def test_preserve_scale_true_overflow_vs_false():
    _purge()
    obj = _make_uv_quads_mesh(
        "ScaleOverflow",
        [
            (0.0, 0.0, 0.8, 0.8),
            (1.0, 0.0, 1.8, 0.8),
        ],
    )
    mesh = obj.data
    uv_layer = mesh.uv_layers["SmartUV"]
    isl_before = _islands(obj)

    res_strict = module("packer").bitmask_pack_islands(
        mesh, uv_layer, isl_before.islands,
        margin_uv=0.01, preserve_scale=True,
    )
    assert res_strict.ok is False, "Expected overflow at preserve_scale=True to return ok=False"
    assert len(res_strict.warnings) >= 1, "Expected capacity warning on preserve_scale=True overflow"

    res_fit = module("packer").bitmask_pack_islands(
        mesh, uv_layer, isl_before.islands,
        margin_uv=0.01, preserve_scale=False,
    )
    assert res_fit.ok is True, f"Expected preserve_scale=False to fit: {res_fit.warnings}"
    for entry in uv_layer.data:
        assert -1e-5 <= entry.uv.x <= 1.0 + 1e-5 and -1e-5 <= entry.uv.y <= 1.0 + 1e-5
    isl_after = _islands(obj)
    assert _overlaps(obj, "SmartUV", isl_after) == 0


def test_arbitrary_sub_box_packing():
    _purge()
    obj = _make_uv_quads_mesh(
        "SubBox",
        [
            (0.0, 0.0, 0.4, 0.4),
            (1.0, 0.0, 1.3, 0.2),
            (2.0, 0.0, 2.2, 0.5),
        ],
    )
    mesh = obj.data
    uv_layer = mesh.uv_layers["SmartUV"]
    isl_before = _islands(obj)

    box = (0.25, 0.25, 0.75, 0.75)
    res = module("packer").bitmask_pack_islands(
        mesh, uv_layer, isl_before.islands,
        margin_uv=0.005, rotation_mode="CARDINAL", respect_pinned_uvs=False,
        box=box, preserve_scale=False, grid_size=512,
    )
    assert res.ok is True, f"Sub-box pack failed: {res.warnings}"
    for entry in uv_layer.data:
        assert box[0] - 1e-5 <= entry.uv.x <= box[2] + 1e-5, f"U {entry.uv.x} outside {box}"
        assert box[1] - 1e-5 <= entry.uv.y <= box[3] + 1e-5, f"V {entry.uv.y} outside {box}"
    isl_after = _islands(obj)
    assert _overlaps(obj, "SmartUV", isl_after) == 0


def test_candidate_pack_angles_modes():
    ori = module("orientation")
    pts = [(0.0, 0.0), (2.0, 0.0), (2.0, 1.0), (1.0, 1.0), (1.0, 2.0), (0.0, 2.0)]

    assert ori.candidate_pack_angles(pts, rotation_mode='NONE', concavity=0.5) == [0.0]
    assert ori.candidate_pack_angles(pts, rotation_mode='AXIS_ALIGNED', concavity=0.5) == [0.0, math.pi]
    card = ori.candidate_pack_angles(pts, rotation_mode='CARDINAL', concavity=0.5)
    assert len(card) == 4 and abs(card[1] - 0.5 * math.pi) < 1e-9

    any_concave = ori.candidate_pack_angles(pts, rotation_mode='ANY', concavity=0.55)
    any_rect = ori.candidate_pack_angles(pts, rotation_mode='ANY', concavity=0.95)
    assert len(any_concave) >= 16, f"Expected >= 16 angles for concave (<0.65), got {len(any_concave)}"
    assert 8 <= len(any_rect) <= 9, f"Expected 8-9 angles for convex (>=0.65), got {len(any_rect)}"


TESTS = (
    test_concave_c_frame_hole_filling,
    test_subcell_tiny_island_conservative_rasterization,
    test_respect_pinned_uvs_bit_exact,
    test_preserve_scale_true_overflow_vs_false,
    test_arbitrary_sub_box_packing,
    test_candidate_pack_angles_modes,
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
