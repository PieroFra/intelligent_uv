# -*- coding: utf-8 -*-
"""
Unit & integration tests for v1.3 hard-surface seam engine & mesh analysis:
  - mesh_analysis.compute_world_face_areas (non-uniform scale, quads, n-gons)
  - mesh_analysis.MeshAnalyzer._read_sharp_edges / sharp_edges
  - hard_surface_seams.detect_tubular_rings & plan_hard_surface_seams
    (bent pipe 90, closed torus genus=1, chamfered box, respect_sharp_edges)
"""

import importlib
import math
import os
import sys
import traceback
from types import SimpleNamespace

import bmesh
import bpy
from mathutils import Vector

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


def _link_bmesh(name, bm, scale=(1.0, 1.0, 1.0)):
    bm.normal_update()
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    mesh.validate()
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    obj.scale = scale
    bpy.context.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    bpy.context.view_layer.update()
    return obj


def _bmesh_world_areas(obj):
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bmesh.ops.transform(bm, matrix=obj.matrix_world, verts=list(bm.verts))
    bm.faces.ensure_lookup_table()
    areas = [float(f.calc_area()) for f in bm.faces]
    bm.free()
    return areas


def _unwrap_with_seams(obj, is_seam, uv_name="TestUV"):
    module("seam_marking").SeamMarker.mark_real_seams(obj.data, is_seam)
    layer = module("uv_executor").MinimalUVExecutor.ensure_uv_layer(obj.data, uv_name)
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    bpy.ops.object.mode_set(mode='EDIT')
    bpy.ops.mesh.select_all(action='SELECT')
    bpy.ops.uv.unwrap(method='ANGLE_BASED', margin=0.01)
    bpy.ops.object.mode_set(mode='OBJECT')
    return layer


def test_world_face_areas_nonuniform_and_ngon():
    _purge()
    ma_mod = module("mesh_analysis")

    # 1. Non-uniform (1, 1, 10) cube: Z faces = 4.0, X/Y faces = 40.0
    bpy.ops.mesh.primitive_cube_add(size=2.0)
    cube = bpy.context.active_object
    cube.scale = (1.0, 1.0, 10.0)
    bpy.context.view_layer.update()

    got_cube = ma_mod.compute_world_face_areas(cube.data, cube.matrix_world)
    ref_cube = _bmesh_world_areas(cube)
    assert len(got_cube) == len(ref_cube) == 6
    for g, r in zip(got_cube, ref_cube):
        assert abs(g - r) < 1e-5, f"Cube area mismatch: got={g}, ref={r}"
    assert abs(min(got_cube) - 4.0) < 1e-4 and abs(max(got_cube) - 40.0) < 1e-4

    # 2. Mixed quad + pentagon n-gon with non-uniform scale (2.0, 3.0, 0.5)
    bm = bmesh.new()
    # Quad in XY
    q0 = bm.verts.new((0.0, 0.0, 0.0))
    q1 = bm.verts.new((2.0, 0.0, 0.0))
    q2 = bm.verts.new((2.0, 1.0, 0.0))
    q3 = bm.verts.new((0.0, 1.0, 0.0))
    bm.faces.new((q0, q1, q2, q3))
    # Pentagon adjacent along (0,1)-(2,1)
    p2 = bm.verts.new((2.5, 2.0, 0.0))
    p3 = bm.verts.new((1.0, 3.0, 0.0))
    p4 = bm.verts.new((-0.5, 2.0, 0.0))
    bm.faces.new((q3, q2, p2, p3, p4))

    ngon_obj = _link_bmesh("QuadAndNGon", bm, scale=(2.0, 3.0, 0.5))
    got_ngon = ma_mod.compute_world_face_areas(ngon_obj.data, ngon_obj.matrix_world)
    ref_ngon = _bmesh_world_areas(ngon_obj)
    assert len(got_ngon) == 2
    for g, r in zip(got_ngon, ref_ngon):
        assert abs(g - r) < 1e-5, f"N-gon area mismatch: got={g}, ref={r}"


def test_sharp_edges_extraction():
    _purge()
    ma_mod = module("mesh_analysis")

    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=2.0)
    bm.edges.ensure_lookup_table()
    expected = {0, 3, 7, 10}
    for e in bm.edges:
        e.smooth = e.index not in expected

    obj = _link_bmesh("SharpCube", bm)
    res = ma_mod.MeshAnalyzer.analyze(obj.data)
    assert res.ok
    assert res.sharp_edges == expected, f"Expected {expected}, got {res.sharp_edges}"

    # Verify fallback when attributes are missing (simulated via proxy object)
    proxy_mesh = SimpleNamespace(
        vertices=obj.data.vertices,
        edges=obj.data.edges,
        polygons=obj.data.polygons,
        loops=obj.data.loops,
        attributes=None,
    )
    # Without bmesh-compatible bpy.types.Mesh, _read_sharp_edges fails safely to empty set
    assert isinstance(ma_mod.MeshAnalyzer._read_sharp_edges(proxy_mesh, len(obj.data.edges)), set)


def test_bent_pipe_90_tubular_seams():
    _purge()
    bm = bmesh.new()
    radius = 0.25
    segments = 16
    bend_steps = 16
    bend_radius = 1.0
    rings = []
    for step in range(bend_steps + 1):
        theta = (math.pi * 0.5) * (step / float(bend_steps))
        cx = bend_radius * (1.0 - math.cos(theta))
        cz = bend_radius * math.sin(theta)
        radial = Vector((-math.cos(theta), 0.0, math.sin(theta)))
        side = Vector((0.0, 1.0, 0.0))
        ring = []
        for seg in range(segments):
            phi = (2.0 * math.pi) * (seg / float(segments))
            pt = Vector((cx, 0.0, cz)) + radial * (radius * math.cos(phi)) + side * (radius * math.sin(phi))
            ring.append(bm.verts.new(pt))
        rings.append(ring)
    for step in range(bend_steps):
        for seg in range(segments):
            nxt = (seg + 1) % segments
            bm.faces.new((rings[step][seg], rings[step][nxt], rings[step + 1][nxt], rings[step + 1][seg]))

    obj = _link_bmesh("BentPipe90", bm)
    ma = module("mesh_analysis").MeshAnalyzer.analyze(obj.data)
    mat = module("material_analysis").MaterialAnalyzer.analyze(obj)
    hs = module("hard_surface_seams")

    tub = hs.detect_tubular_rings(ma)
    assert len(tub["segments"]) == 1, f"Expected 1 tubular segment, got {len(tub['segments'])}"
    assert tub["segments"][0]["is_closed_torus"] is False

    settings = SimpleNamespace(
        separate_by_material=True,
        respect_sharp_edges=False,
        hard_surface_tubular=True,
        merge_max_cone_angle=60.0,
    )
    plan = hs.plan_hard_surface_seams(ma, mat, settings)
    assert plan.ok
    assert len(plan.seam_edges) == bend_steps, (
        f"Expected {bend_steps} longitudinal seam edges, got {len(plan.seam_edges)}"
    )

    uv_layer = _unwrap_with_seams(obj, plan.is_seam)
    islands = module("island_extraction").IslandExtractor.analyze(
        obj, settings=SimpleNamespace(uv_layer_name=uv_layer.name)
    )
    assert islands.ok and len(islands.islands) == 1, f"Expected 1 island, got {len(islands.islands)}"
    overlaps = module("distortion").DistortionAnalyzer.find_real_overlaps_detailed(
        obj.data, uv_layer, islands
    )
    assert len(overlaps.get("overlaps", [])) == 0


def test_torus_closed_ring_seams():
    _purge()
    bpy.ops.mesh.primitive_torus_add(major_segments=24, minor_segments=12)
    obj = bpy.context.active_object

    ma = module("mesh_analysis").MeshAnalyzer.analyze(obj.data)
    mat = module("material_analysis").MaterialAnalyzer.analyze(obj)
    hs = module("hard_surface_seams")

    tub = hs.detect_tubular_rings(ma)
    assert len(tub["segments"]) == 1, f"Expected 1 torus segment, got {len(tub['segments'])}"
    assert tub["segments"][0]["is_closed_torus"] is True

    settings = SimpleNamespace(
        separate_by_material=False,
        respect_sharp_edges=False,
        hard_surface_tubular=True,
        merge_max_cone_angle=60.0,
    )
    plan = hs.plan_hard_surface_seams(ma, mat, settings)
    assert plan.ok
    # Transverse loop (12 edges) + longitudinal loop (24 edges) = 36 edges
    assert len(plan.seam_edges) >= 36, f"Expected >= 36 torus seam edges, got {len(plan.seam_edges)}"

    uv_layer = _unwrap_with_seams(obj, plan.is_seam)
    islands = module("island_extraction").IslandExtractor.analyze(
        obj, settings=SimpleNamespace(uv_layer_name=uv_layer.name)
    )
    assert islands.ok and len(islands.islands) == 1, f"Expected 1 unwrapped torus island, got {len(islands.islands)}"
    overlaps = module("distortion").DistortionAnalyzer.find_real_overlaps_detailed(
        obj.data, uv_layer, islands
    )
    assert len(overlaps.get("overlaps", [])) == 0


def test_chamfered_box_bands_no_micro_fragmentation():
    _purge()
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=2.0)
    bmesh.ops.bevel(
        bm,
        geom=list(bm.edges),
        offset=0.12,
        offset_type='OFFSET',
        segments=1,
        profile=0.5,
        affect='EDGES',
    )
    obj = _link_bmesh("ChamferBox", bm)

    ma = module("mesh_analysis").MeshAnalyzer.analyze(obj.data)
    mat = module("material_analysis").MaterialAnalyzer.analyze(obj)
    hs = module("hard_surface_seams")

    bands = hs.detect_chamfer_bands(ma, angle_deg=35.0)
    assert len(bands) >= 1, "Expected chamfer bands on 45-deg beveled cube"

    # Seed every chamfer border edge in base_is_seam: plan_hard_surface_seams
    # should drop one side of narrow bands when respect_sharp_edges=False
    # so chamfer faces do not fracture into isolated micro-islands.
    band_faces = {fi for band in bands for fi in band}
    both_borders = [False] * ma.edge_count
    for eidx, flist in enumerate(ma.faces_per_edge):
        if len(flist) == 2 and ((flist[0] in band_faces) ^ (flist[1] in band_faces)):
            both_borders[eidx] = True

    settings = SimpleNamespace(
        separate_by_material=False,
        respect_sharp_edges=False,
        hard_surface_tubular=False,
        merge_max_cone_angle=60.0,
    )
    plan = hs.plan_hard_surface_seams(ma, mat, settings, base_is_seam=both_borders)
    assert plan.ok
    assert len(plan.seam_edges) < sum(both_borders), (
        "Expected chamfer band grouping to drop one border side to prevent micro-island fragmentation"
    )

    uv_layer = _unwrap_with_seams(obj, plan.is_seam)
    islands = module("island_extraction").IslandExtractor.analyze(
        obj, settings=SimpleNamespace(uv_layer_name=uv_layer.name)
    )
    micro = sum(1 for isl in islands.islands if isl.get("face_count", 0) <= 1)
    assert micro == 0, f"Unexpected 1-face chamfer micro-islands: {micro}"


def test_respect_sharp_edges_seeding():
    _purge()
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=2.0)
    bm.edges.ensure_lookup_table()
    marked = {1, 4, 9}
    for e in bm.edges:
        e.smooth = e.index not in marked
    obj = _link_bmesh("SharpSeedBox", bm)

    ma = module("mesh_analysis").MeshAnalyzer.analyze(obj.data)
    mat = module("material_analysis").MaterialAnalyzer.analyze(obj)
    hs = module("hard_surface_seams")

    plan_on = hs.plan_hard_surface_seams(
        ma, mat,
        SimpleNamespace(
            separate_by_material=False,
            respect_sharp_edges=True,
            hard_surface_tubular=False,
        ),
    )
    assert marked.issubset(plan_on.seam_edges), (
        f"Sharp edges {marked} missing from seam_edges {plan_on.seam_edges}"
    )

    plan_off = hs.plan_hard_surface_seams(
        ma, mat,
        SimpleNamespace(
            separate_by_material=False,
            respect_sharp_edges=False,
            hard_surface_tubular=False,
        ),
    )
    assert not (marked & plan_off.seam_edges), "Sharp edges should not seed when respect_sharp_edges=False"


TESTS = (
    test_world_face_areas_nonuniform_and_ngon,
    test_sharp_edges_extraction,
    test_bent_pipe_90_tubular_seams,
    test_torus_closed_ring_seams,
    test_chamfered_box_bands_no_micro_fragmentation,
    test_respect_sharp_edges_seeding,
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
