# -*- coding: utf-8 -*-
"""
Gate 2 Empirical Challenger regression probes for v1.3.0:
  1. Bitmask packer respects `time_budget_s` and scales cleanly on multi-island batches
     (including tiny sub-cell islands < 1/grid_size).
  2. Connected mesh (torus) under HYBRID_HS + BITMASK + RELATIVE/TARGET_PX_M
     segments UV islands properly and packs with 0 real overlaps.
  3. Compound hard-surface mesh under HYBRID_HS + BITMASK + TARGET_PX_M +
     allow_udim_overflow=True avoids silent multi-tile UV straddling.
  4. Trimsheet SVG loader handles <g transform="translate(...)"> and rejects/normalizes
     percentage width/height without viewBox.
"""

import importlib
import math
import os
import sys
import tempfile
import time
import traceback

import bmesh
import bpy
from mathutils import Matrix, Vector

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(ROOT))
PACKAGE = os.path.basename(ROOT)


def module(name):
    return importlib.import_module(PACKAGE + "." + name)


def _purge():
    if bpy.context.active_object and getattr(bpy.context.active_object, "mode", 'OBJECT') != 'OBJECT':
        try:
            bpy.ops.object.mode_set(mode='OBJECT')
        except Exception:
            pass
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    for mesh in list(bpy.data.meshes):
        if mesh.users == 0:
            bpy.data.meshes.remove(mesh)


def test_bitmask_respects_time_budget_and_subcell():
    _purge()
    packer = module("packer")

    bm = bmesh.new()
    n_islands = 15
    for i in range(n_islands):
        ox = (i % 5) * 0.08
        oy = (i // 5) * 0.08
        size = 0.0002 if i >= n_islands - 3 else 0.02
        v0 = bm.verts.new((ox, oy, 0.0))
        v1 = bm.verts.new((ox + size, oy, 0.0))
        v2 = bm.verts.new((ox, oy + size, 0.0))
        bm.faces.new((v0, v1, v2))

    mesh = bpy.data.meshes.new("BitmaskBudgetTest")
    bm.to_mesh(mesh)
    bm.free()

    uv_layer = mesh.uv_layers.new(name="SmartUV")
    for poly in mesh.polygons:
        for li in poly.loop_indices:
            co = mesh.vertices[mesh.loops[li].vertex_index].co
            uv_layer.data[li].uv = (co.x, co.y)

    records = [{"id": i, "faces": [i]} for i in range(n_islands)]
    t0 = time.perf_counter()
    res = packer.bitmask_pack_islands(
        mesh, uv_layer, records,
        margin_uv=0.002,
        rotation_mode='ANY',
        grid_size=512,
        preserve_scale=False,
        time_budget_s=0.25,
    )
    wall = time.perf_counter() - t0
    assert res.ok is True, f"Bitmask pack failed: {res.warnings}"
    assert res.packed_islands == n_islands
    assert wall <= 3.0, (
        f"Bitmask packer ignored time_budget_s=0.25 on {n_islands} islands: took {wall:.2f}s"
    )


def test_torus_hybrid_hs_bitmask_zero_overlaps():
    _purge()
    api = module("api")
    bpy.ops.mesh.primitive_torus_add(major_segments=24, minor_segments=12)
    obj = bpy.context.active_object

    s = api.default_settings()
    s.seam_method = 'HYBRID_HS'
    s.pack_engine = 'BITMASK'
    s.td_mode = 'RELATIVE'

    res = api.run_pipeline(obj, s)
    assert res["ok"] is True, f"Pipeline failed: {res.get('errors')}"
    overlaps = (res.get("overlaps") or {}).get("real", 0)
    assert overlaps == 0, (
        f"Expected 0 real overlaps on Torus HYBRID_HS + BITMASK, got {overlaps} "
        f"(warnings={res.get('warnings')})"
    )


def test_compound_hs_target_px_m_udim_overflow_no_straddle():
    _purge()
    api = module("api")
    uv_executor = module("uv_executor")

    bm = bmesh.new()
    ring_segs = 12
    radius = 0.25
    prev_ring = None
    for step in range(9):
        ang = (step / 8.0) * (math.pi * 0.5)
        cx = math.sin(ang) * 1.2
        cz = 1.2 - math.cos(ang) * 1.2
        rot = Matrix.Rotation(ang, 4, 'Y')
        ring = []
        for k in range(ring_segs):
            a = 2.0 * math.pi * k / ring_segs
            local = Vector((0.0, math.cos(a) * radius, math.sin(a) * radius))
            p = Vector((cx, 0.0, cz)) + (rot @ local)
            ring.append(bm.verts.new(p))
        if prev_ring is not None:
            for k in range(ring_segs):
                k2 = (k + 1) % ring_segs
                bm.faces.new((prev_ring[k], prev_ring[k2], ring[k2], ring[k]))
        prev_ring = ring

    ret = bmesh.ops.create_cube(bm, size=1.4, matrix=Matrix.Translation((3.0, 0.0, 0.0)))
    cube_edges = list({e for v in ret["verts"] for e in v.link_edges})
    bmesh.ops.bevel(bm, geom=cube_edges, offset=0.12, segments=2, affect='EDGES')
    bmesh.ops.create_cone(
        bm, cap_ends=True, cap_tris=False, segments=24,
        radius1=0.7, radius2=0.7, depth=0.3,
        matrix=Matrix.Translation((-2.0, 0.0, 0.0)),
    )
    v_a = bm.verts.new((0.0, 3.0, 0.0))
    v_b = bm.verts.new((0.4, 3.0, 0.0))
    v_c = bm.verts.new((0.2, 3.35, 0.0))
    bm.faces.new((v_a, v_b, v_c))

    mesh = bpy.data.meshes.new("CompoundHS")
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new("CompoundHS", mesh)
    bpy.context.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)

    s = api.default_settings()
    s.seam_method = 'HYBRID_HS'
    s.pack_engine = 'BITMASK'
    s.td_mode = 'TARGET_PX_M'
    s.td_target_px_m = 1024.0
    s.texture_resolution_mode = '2K'
    s.allow_udim_overflow = True

    res = api.run_pipeline(obj, s)
    assert res["ok"] is True, f"Pipeline failed: {res.get('errors')}"
    overlaps = (res.get("overlaps") or {}).get("real", 0)
    assert overlaps == 0, f"Expected 0 real overlaps on CompoundHS, got {overlaps}"

    uv_layer = mesh.uv_layers.get(res["uv_layer"])
    assert uv_layer is not None

    # 1. Per-face strict containment inside a single UDIM tile
    for poly in mesh.polygons:
        pts = [(uv_layer.data[li].uv.x, uv_layer.data[li].uv.y) for li in poly.loop_indices]
        mnu, mxu = min(p[0] for p in pts), max(p[0] for p in pts)
        mnv, mxv = min(p[1] for p in pts), max(p[1] for p in pts)
        tu = int(math.floor(mnu + 1e-5))
        tv = int(math.floor(mnv + 1e-5))
        assert tu >= 0 and tv >= 0, f"Negative tile for face {poly.index}: ({mnu}, {mnv})"
        assert (
            mnu >= tu - 1e-5 and mxu <= tu + 1.0 + 1e-5
            and mnv >= tv - 1e-5 and mxv <= tv + 1.0 + 1e-5
        ), f"Face {poly.index} straddles tile ({tu}, {tv}): u=[{mnu}, {mxu}], v=[{mnv}, {mxv}]"

    # 2. Per UV-connected island strict containment inside a single UDIM tile
    uv_islands = uv_executor.MinimalUVExecutor._extract_uv_connected_islands(mesh, uv_layer)
    assert len(uv_islands) >= 4, f"Expected multiple UV islands, got {len(uv_islands)}"
    straddling = []
    for rec in uv_islands:
        pts = [
            (uv_layer.data[li].uv.x, uv_layer.data[li].uv.y)
            for fi in rec["faces"] for li in mesh.polygons[fi].loop_indices
        ]
        mnu, mxu = min(p[0] for p in pts), max(p[0] for p in pts)
        mnv, mxv = min(p[1] for p in pts), max(p[1] for p in pts)
        tu = int(math.floor(mnu + 1e-5))
        tv = int(math.floor(mnv + 1e-5))
        if (
            tu < 0 or tv < 0
            or mnu < tu - 1e-5 or mxu > tu + 1.0 + 1e-5
            or mnv < tv - 1e-5 or mxv > tv + 1.0 + 1e-5
        ):
            straddling.append((rec["id"], (mnu, mxu), (mnv, mxv)))

    assert not straddling, f"UDIM tile straddling UV islands detected: {straddling[:5]}"


def test_trimsheet_svg_group_transform_and_percent_units():
    trimsheet = module("trimsheet")
    with tempfile.TemporaryDirectory() as tmp:
        svg_g = os.path.join(tmp, "group_translate.svg")
        with open(svg_g, "w", encoding="utf-8") as fh:
            fh.write(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1000 1000">'
                '<g transform="translate(100, 200)">'
                '<rect id="shifted" x="0" y="0" width="200" height="100" />'
                '</g>'
                '</svg>'
            )
        bands = trimsheet.load_trimsheet_svg(svg_g)
        assert len(bands) == 1
        b = bands[0]
        assert abs(b.u0 - 0.1) < 1e-4 and abs(b.u1 - 0.3) < 1e-4, (
            f"Expected <g translate(100,200)> u in [0.1, 0.3], got [{b.u0}, {b.u1}]"
        )
        assert abs(b.v0 - 0.7) < 1e-4 and abs(b.v1 - 0.8) < 1e-4, (
            f"Expected <g translate(100,200)> v in [0.7, 0.8], got [{b.v0}, {b.v1}]"
        )

        svg_pct = os.path.join(tmp, "pct_no_viewbox.svg")
        with open(svg_pct, "w", encoding="utf-8") as fh:
            fh.write(
                '<svg xmlns="http://www.w3.org/2000/svg" width="100%" height="100%">'
                '<rect id="band1" x="0" y="0" width="50" height="25" />'
                '</svg>'
            )
        bands_pct = trimsheet.load_trimsheet_svg(svg_pct)
        # Must NOT parse "100%" as 100px (which would yield u1 == 0.5); falls back cleanly to >=1024 user space
        assert len(bands_pct) == 1
        assert abs(bands_pct[0].u1 - 0.5) > 0.1, (
            f"Percentage width='100%' was misparsed as 100px: {bands_pct[0]}"
        )
        assert abs(bands_pct[0].u1 - (50.0 / 1024.0)) < 1e-4, (
            f"Unexpected fallback scale for % width/height: {bands_pct[0]}"
        )


TESTS = (
    test_bitmask_respects_time_budget_and_subcell,
    test_torus_hybrid_hs_bitmask_zero_overlaps,
    test_compound_hs_target_px_m_udim_overflow_no_straddle,
    test_trimsheet_svg_group_transform_and_percent_units,
)


if __name__ == "__main__":
    addon = importlib.import_module(PACKAGE)
    addon.register()
    passed = 0
    failed = 0
    try:
        for test in TESTS:
            try:
                test()
                print(f"CHECK {test.__name__} PASS", flush=True)
                passed += 1
            except Exception:
                print(f"CHECK {test.__name__} FAIL", flush=True)
                failed += 1
                traceback.print_exc()
        _purge()
    finally:
        try:
            addon.unregister()
        except Exception:
            pass
    print(f"RISULTATO passati={passed} falliti={failed} totale={len(TESTS)}", flush=True)
    sys.exit(1 if failed else 0)
