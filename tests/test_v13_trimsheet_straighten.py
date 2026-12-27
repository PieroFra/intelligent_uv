# -*- coding: utf-8 -*-
"""
Unit & integration tests for v1.3 straighten TRIM_STRIP, align_boundary_edges,
and trimsheet engine (SVG/JSON I/O and FIT/TILE_U/TILE_V/RADIAL/PACK_INSIDE_TRIM).
"""

import importlib
import math
import os
import sys
import tempfile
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


def _link_bmesh(name, bm, uv_name="SmartUV"):
    bm.normal_update()
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    mesh.validate()
    mesh.update()
    if uv_name in mesh.uv_layers:
        mesh.uv_layers.active = mesh.uv_layers[uv_name]
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    return obj


def _islands(obj, uv_name="SmartUV"):
    return module("island_extraction").IslandExtractor.analyze(
        obj, settings=SimpleNamespace(uv_layer_name=uv_name)
    )


def _island_uv_bounds(mesh, uv_layer, faces):
    us, vs = [], []
    for fidx in faces:
        for li in mesh.polygons[fidx].loop_indices:
            us.append(float(uv_layer.data[li].uv.x))
            vs.append(float(uv_layer.data[li].uv.y))
    return min(us), min(vs), max(us), max(vs)


def test_trim_strip_tapered_straighten_vs_grid():
    _purge()
    bm = bmesh.new()
    n_quads = 8
    cols = []
    for i in range(n_quads + 1):
        t = i / float(n_quads)
        x = t * 4.0
        half_w = 0.5 * (0.5 + 0.5 * t)  # 0.5 -> 1.0 (2.0x taper > 1.35x)
        z = 0.25 * math.sin(t * math.pi)
        cols.append((bm.verts.new((x, -half_w, z)), bm.verts.new((x, half_w, z))))
    for i in range(n_quads):
        b0, t0 = cols[i]
        b1, t1 = cols[i + 1]
        bm.faces.new((b0, b1, t1, t0))

    uv_lay = bm.loops.layers.uv.new("SmartUV")
    for f in bm.faces:
        for loop in f.loops:
            loop[uv_lay].uv = (loop.vert.co.x * 0.15, loop.vert.co.y * 0.15 + 0.5)

    obj = _link_bmesh("TaperedStrip", bm)
    mesh = obj.data
    uv_layer = mesh.uv_layers["SmartUV"]
    isl = _islands(obj)
    assert len(isl.islands) == 1

    st = module("straighten")
    res_grid = st.straighten_islands(mesh, uv_layer, isl, mode='GRID')
    assert res_grid.ok and res_grid.straightened_count == 0 and res_grid.skipped_count == 1, (
        f"Expected GRID mode to skip >1.25x tapered strip, got {res_grid.straightened_count}/{res_grid.skipped_count}"
    )

    res_trim = st.straighten_islands(mesh, uv_layer, isl, mode='TRIM_STRIP')
    assert res_trim.ok and res_trim.straightened_count == 1 and res_trim.skipped_count == 0, (
        f"Expected TRIM_STRIP to rectify tapered strip, got {res_trim.straightened_count}/{res_trim.skipped_count}"
    )

    # Every quad should now be axis-aligned with constant V rows
    for poly in mesh.polygons:
        u_vals = {round(float(uv_layer.data[li].uv.x), 5) for li in poly.loop_indices}
        v_vals = {round(float(uv_layer.data[li].uv.y), 5) for li in poly.loop_indices}
        assert len(u_vals) == 2 and len(v_vals) == 2, f"Non-rectangular quad {poly.index}: u={u_vals} v={v_vals}"

    overlaps = module("distortion").DistortionAnalyzer.find_real_overlaps_detailed(mesh, uv_layer, isl)
    assert len(overlaps.get("overlaps", [])) == 0


def test_align_boundary_edges():
    _purge()
    st = module("straighten")

    # 1. Pentagon/triangulated quad rotated by 6 deg (within +-10 deg) -> aligned
    bm = bmesh.new()
    v0 = bm.verts.new((0.0, 0.0, 0.0))
    v1 = bm.verts.new((1.0, 0.0, 0.0))
    v2 = bm.verts.new((1.0, 1.0, 0.0))
    v3 = bm.verts.new((0.0, 1.0, 0.0))
    bm.faces.new((v0, v1, v2))
    bm.faces.new((v0, v2, v3))

    theta = math.radians(6.0)
    c, s = math.cos(theta), math.sin(theta)
    uv_lay = bm.loops.layers.uv.new("SmartUV")
    for f in bm.faces:
        for loop in f.loops:
            x, y = loop.vert.co.x, loop.vert.co.y
            loop[uv_lay].uv = (x * c - y * s, x * s + y * c)

    obj = _link_bmesh("RotatedTriQuad", bm)
    mesh = obj.data
    uv_layer = mesh.uv_layers["SmartUV"]
    faces = [0, 1]
    changed = st.align_boundary_edges(mesh, uv_layer, faces, max_angle_deg=10.0)
    assert changed is True, "Expected align_boundary_edges to align 6-deg tilted boundary edges"

    # Bottom edge (v0->v1) should now be horizontal (dV ~ 0)
    p0 = uv_layer.data[mesh.polygons[0].loop_indices[0]].uv
    p1 = uv_layer.data[mesh.polygons[0].loop_indices[1]].uv
    assert abs(p1.y - p0.y) < 1e-4, f"Expected aligned horizontal edge, got dV={abs(p1.y - p0.y)}"

    # 2. Island rotated 25 deg (> 10 deg) -> untouched
    bm2 = bmesh.new()
    a0 = bm2.verts.new((0.0, 0.0, 0.0))
    a1 = bm2.verts.new((1.0, 0.0, 0.0))
    a2 = bm2.verts.new((0.8, 1.0, 0.0))
    a3 = bm2.verts.new((0.1, 0.9, 0.0))
    bm2.faces.new((a0, a1, a2))
    bm2.faces.new((a0, a2, a3))
    theta2 = math.radians(25.0)
    c2, s2 = math.cos(theta2), math.sin(theta2)
    uv_lay2 = bm2.loops.layers.uv.new("SmartUV")
    for f in bm2.faces:
        for loop in f.loops:
            x, y = loop.vert.co.x, loop.vert.co.y
            loop[uv_lay2].uv = (x * c2 - y * s2, x * s2 + y * c2)
    obj2 = _link_bmesh("SteepTilted", bm2)
    assert st.align_boundary_edges(obj2.data, obj2.data.uv_layers["SmartUV"], [0, 1], max_angle_deg=10.0) is False


def test_trimsheet_svg_and_json_roundtrip():
    ts = module("trimsheet")
    svg_content = """<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1024 1024">
  <rect id="TopBevel" x="0" y="0" width="1024" height="256" data-mode="TILE_U" data-orientation="HORIZONTAL" data-padding="8" data-tag="BEVEL" />
  <rect id="MidPanel" x="0" y="256" width="512" height="512" data-mode="FIT" data-orientation="AUTO" data-padding="4" data-tag="PANEL" />
  <rect id="DecalBox" x="512" y="512" width="512" height="512" data-mode="PACK_INSIDE_TRIM" data-padding="6" data-tag="BOLT" />
</svg>
"""
    with tempfile.TemporaryDirectory() as tmpdir:
        svg_path = os.path.join(tmpdir, "test_trim.svg")
        json_path = os.path.join(tmpdir, "test_trim.json")
        with open(svg_path, "w", encoding="utf-8") as fh:
            fh.write(svg_content)

        bands = ts.load_trimsheet_svg(svg_path)
        assert len(bands) == 3, f"Expected 3 SVG bands, got {len(bands)}"

        # Top SVG y=0..256 flips to UV v0=0.75, v1=1.0
        b0 = bands[0]
        assert b0.name == "TopBevel" and b0.mode == "TILE_U" and b0.orientation == "HORIZONTAL"
        assert b0.padding_px == 8 and b0.tag == "BEVEL"
        assert abs(b0.u0 - 0.0) < 1e-6 and abs(b0.u1 - 1.0) < 1e-6
        assert abs(b0.v0 - 0.75) < 1e-6 and abs(b0.v1 - 1.0) < 1e-6

        b2 = bands[2]
        assert b2.name == "DecalBox" and b2.mode == "PACK_INSIDE_TRIM" and b2.tag == "BOLT"
        assert abs(b2.u0 - 0.5) < 1e-6 and abs(b2.v0 - 0.0) < 1e-6

        ok, _msg = ts.save_trimsheet_json(json_path, bands)
        assert ok is True
        reloaded = ts.load_trimsheet_json(json_path)
        assert len(reloaded) == 3
        for a, b in zip(bands, reloaded):
            assert a == b, f"JSON round-trip mismatch: {a} != {b}"


def test_fit_islands_to_trimsheet_all_modes():
    ts = module("trimsheet")
    TrimBand = ts.TrimBand

    # Helper to build 1-quad island (with custom width/height) and run fit_islands_to_trimsheet
    def _run_single_band(rect_3d, band, tag="GENERIC"):
        _purge()
        bm = bmesh.new()
        w, h = rect_3d
        v0 = bm.verts.new((0.0, 0.0, 0.0))
        v1 = bm.verts.new((w, 0.0, 0.0))
        v2 = bm.verts.new((w, h, 0.0))
        v3 = bm.verts.new((0.0, h, 0.0))
        bm.faces.new((v0, v1, v2, v3))
        bm.faces.ensure_lookup_table()
        uv_lay = bm.loops.layers.uv.new("SmartUV")
        for loop in bm.faces[0].loops:
            loop[uv_lay].uv = (loop.vert.co.x, loop.vert.co.y)
        obj = _link_bmesh("TrimObj", bm)
        mesh = obj.data
        uv_layer = mesh.uv_layers["SmartUV"]
        isl = _islands(obj)
        isl.islands[0]["tag"] = tag
        res = ts.fit_islands_to_trimsheet(mesh, uv_layer, isl, [band], resolution_px=2048)
        assert res["ok"] is True and res["fitted_islands"] == 1
        return _island_uv_bounds(mesh, uv_layer, [0]), band.padded_rect(2048)

    # FIT
    bounds, pad = _run_single_band((2.0, 1.0), TrimBand("FitBand", 0.0, 0.0, 0.5, 0.25, mode="FIT", padding_px=4))
    assert bounds[0] >= pad[0] - 1e-5 and bounds[1] >= pad[1] - 1e-5
    assert bounds[2] <= pad[2] + 1e-5 and bounds[3] <= pad[3] + 1e-5

    # TILE_U: spans band height [pv0, pv1] and starts at pu0
    bounds, pad = _run_single_band((6.0, 0.5), TrimBand("TileU", 0.0, 0.25, 1.0, 0.5, mode="TILE_U", padding_px=4))
    assert abs(bounds[0] - pad[0]) < 1e-4
    assert abs(bounds[1] - pad[1]) < 1e-4 and abs(bounds[3] - pad[3]) < 1e-4
    assert bounds[2] > pad[2], f"Expected TILE_U wide strip to tile beyond pu1: {bounds}"

    # TILE_V: spans band width [pu0, pu1] and starts at pv0
    bounds, pad = _run_single_band((0.5, 6.0), TrimBand("TileV", 0.0, 0.0, 0.25, 1.0, mode="TILE_V", padding_px=4))
    assert abs(bounds[1] - pad[1]) < 1e-4
    assert abs(bounds[0] - pad[0]) < 1e-4 and abs(bounds[2] - pad[2]) < 1e-4
    assert bounds[3] > pad[3], f"Expected TILE_V tall strip to tile beyond pv1: {bounds}"

    # RADIAL: centered inside band with preserved aspect
    bounds, pad = _run_single_band((1.0, 1.0), TrimBand("Radial", 0.5, 0.5, 1.0, 1.0, mode="RADIAL", padding_px=4))
    cx = 0.5 * (bounds[0] + bounds[2])
    cy = 0.5 * (bounds[1] + bounds[3])
    pcx = 0.5 * (pad[0] + pad[2])
    pcy = 0.5 * (pad[1] + pad[3])
    assert abs(cx - pcx) < 1e-4 and abs(cy - pcy) < 1e-4

    # PACK_INSIDE_TRIM: 2 disjoint islands packed inside band without overlap
    _purge()
    bm = bmesh.new()
    for idx, (x0, y0, x1, y1) in enumerate(((0.0, 0.0, 0.4, 0.4), (1.0, 0.0, 1.4, 0.2))):
        v0 = bm.verts.new((x0, y0, float(idx)))
        v1 = bm.verts.new((x1, y0, float(idx)))
        v2 = bm.verts.new((x1, y1, float(idx)))
        v3 = bm.verts.new((x0, y1, float(idx)))
        bm.faces.new((v0, v1, v2, v3))
    uv_lay = bm.loops.layers.uv.new("SmartUV")
    for f in bm.faces:
        for loop in f.loops:
            loop[uv_lay].uv = (loop.vert.co.x, loop.vert.co.y)
    obj = _link_bmesh("PackTrim", bm)
    mesh = obj.data
    uv_layer = mesh.uv_layers["SmartUV"]
    isl = _islands(obj)
    band_pack = TrimBand("PackBand", 0.5, 0.5, 1.0, 1.0, mode="PACK_INSIDE_TRIM", padding_px=4)
    res = ts.fit_islands_to_trimsheet(mesh, uv_layer, isl, [band_pack], resolution_px=2048)
    assert res["ok"] is True and res["fitted_islands"] == 2
    pad = band_pack.padded_rect(2048)
    for entry in uv_layer.data:
        assert pad[0] - 1e-4 <= entry.uv.x <= pad[2] + 1e-4
        assert pad[1] - 1e-4 <= entry.uv.y <= pad[3] + 1e-4
    overlaps = module("distortion").DistortionAnalyzer.find_real_overlaps_detailed(mesh, uv_layer, isl)
    assert len(overlaps.get("overlaps", [])) == 0


TESTS = (
    test_trim_strip_tapered_straighten_vs_grid,
    test_align_boundary_edges,
    test_trimsheet_svg_and_json_roundtrip,
    test_fit_islands_to_trimsheet_all_modes,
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
