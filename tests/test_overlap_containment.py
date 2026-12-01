# -*- coding: utf-8 -*-
"""Regression suite B3: UV island overlap detection including nested containment.

Verifies `DistortionAnalyzer.find_real_overlaps`, `_island_boundary_segments_bulk`,
`_segment_sets_cross`, and `_point_in_boundary` on deterministic Blender meshes:
  1. Nested containment without crossing edges is detected (`find_real_overlaps`).
  2. Multi-face 2x2 outer island strips interior edges in bulk boundary extraction
     and still detects nested containment.
  3. Adjacent (edge-touching) and disjoint islands produce zero overlaps.
  4. Concave U-shaped outer island with an inner island in its open pocket
     generates a bbox candidate (`find_overlaps`) but clears containment
     (even ray-crossing parity -> 0 real overlaps).
  5. Properly crossing edges are detected.
  6. An island flush against the outer border (touching along a shared seam)
     is NOT flagged, while a 0.01-gap island in the same spot stays contained.
  7. S5 regression: overlap with no proper border crossing is still reported.
     Two identical stacked islands (shared area 0.16 UV^2), a quad nested and
     flush against the container's bottom border (0.09 UV^2) and a pair
     shifted by half an island so every mutual contact is a vertex on a border
     (0.08 UV^2) all share positive area, so `find_real_overlaps` must list
     them. Border contact alone (zero shared area) must stay clear.

Usage:
    blender --factory-startup --background --python tests/test_overlap_containment.py

Last line: RISULTATO passati=X falliti=Y totale=N
"""

import importlib
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PACKAGE = os.path.basename(ROOT)
sys.path.insert(0, os.path.dirname(ROOT))

import bmesh  # noqa: E402
import bpy  # noqa: E402


def _drop(obj):
    if obj is None:
        return
    mesh = getattr(obj, "data", None)
    try:
        if obj.name in bpy.data.objects:
            bpy.data.objects.remove(obj, do_unlink=True)
    except Exception:
        pass
    if mesh is not None:
        try:
            if mesh.users == 0 and mesh.name in bpy.data.meshes:
                bpy.data.meshes.remove(mesh)
        except Exception:
            pass


def _build_uv_split_region(name, uv_a, uv_b, uv_other, uv_name="SmartUV"):
    """One island that is NOT a single UV patch, plus one unrelated quad.

    A planner region is not a UV patch: relief cuts add seams inside it and the
    two UV pieces stay in the same island record, joined by 3D edges whose two
    sides carry different UVs. That is the shape the boundary extraction has to
    keep closed.
    """
    mesh = bpy.data.meshes.new(name + "_mesh")
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)

    bm = bmesh.new()
    uv_layer = bm.loops.layers.uv.new(uv_name)

    bottom = [bm.verts.new((float(i), 0.0, 0.0)) for i in range(3)]
    top = [bm.verts.new((float(i), 1.0, 0.0)) for i in range(3)]
    face_a = bm.faces.new([bottom[0], bottom[1], top[1], top[0]])
    face_b = bm.faces.new([bottom[1], bottom[2], top[2], top[1]])
    for face, quad in ((face_a, uv_a), (face_b, uv_b)):
        u0, v0, u1, v1 = quad
        coords = ((u0, v0), (u1, v0), (u1, v1), (u0, v1))
        for loop, (u, v) in zip(face.loops, coords):
            loop[uv_layer].uv = (float(u), float(v))

    u0, v0, u1, v1 = uv_other
    coords = ((u0, v0), (u1, v0), (u1, v1), (u0, v1))
    verts = [bm.verts.new((float(u), float(v), 0.5)) for u, v in coords]
    face_c = bm.faces.new(verts)
    for loop, (u, v) in zip(face_c.loops, coords):
        loop[uv_layer].uv = (float(u), float(v))

    bm.normal_update()
    bm.to_mesh(mesh)
    bm.free()

    uv = mesh.uv_layers.get(uv_name)
    if uv is not None:
        mesh.uv_layers.active = uv
    mesh.update()
    return obj


def _build_islands_mesh(name, island_quads, uv_name="SmartUV"):
    """Build a single Mesh object with disconnected 3D islands and exact UVs.

    Within each island, adjacent quads sharing UV corner coordinates share the
    same Blender vertices/edges so bulk boundary extraction strips interior edges.
    """
    mesh = bpy.data.meshes.new(name + "_mesh")
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)

    bm = bmesh.new()
    uv_layer = bm.loops.layers.uv.new(uv_name)

    for island_idx, quads in enumerate(island_quads):
        z = float(island_idx) * 0.5
        vert_cache = {}

        def get_vert(u, v):
            key = (round(float(u), 6), round(float(v), 6))
            vert = vert_cache.get(key)
            if vert is None:
                vert = bm.verts.new((float(u), float(v), z))
                vert_cache[key] = vert
            return vert

        for u0, v0, u1, v1 in quads:
            coords = ((u0, v0), (u1, v0), (u1, v1), (u0, v1))
            verts = [get_vert(u, v) for u, v in coords]
            face = bm.faces.new(verts)
            for loop, (u, v) in zip(face.loops, coords):
                loop[uv_layer].uv = (float(u), float(v))

    bm.normal_update()
    bm.to_mesh(mesh)
    bm.free()

    uv = mesh.uv_layers.get(uv_name)
    if uv is not None:
        mesh.uv_layers.active = uv
    mesh.update()
    return obj


def _extract_bulk_segments(distortion_cls, mesh, uv_layer, island_record):
    utils = importlib.import_module(PACKAGE + ".utils")
    loop_count = len(mesh.loops)
    face_count = len(mesh.polygons)
    uv_flat = utils.read_all_uvs(uv_layer, loop_count)
    ranges = utils.bulk_loop_ranges(mesh, face_count)
    loop_edge = utils.bulk_loop_attribute(mesh, "edge_index", loop_count)
    assert uv_flat is not None and ranges is not None and loop_edge is not None, (
        "Bulk mesh/UV arrays unavailable in Blender"
    )
    return distortion_cls._island_boundary_segments_bulk(
        island_record["faces"], ranges, loop_edge, uv_flat, loop_count
    )


def check_nested_containment_detected(mods):
    DistortionAnalyzer = mods["distortion"].DistortionAnalyzer
    IslandExtractor = mods["island_extraction"].IslandExtractor
    MinimalUVExecutor = mods["uv_executor"].MinimalUVExecutor

    obj = _build_islands_mesh(
        "b3_nested_containment",
        [
            [(0.1, 0.1, 0.9, 0.9)],  # outer (area 0.64 -> id=0)
            [(0.3, 0.3, 0.7, 0.7)],  # inner (area 0.16 -> id=1)
        ],
    )
    try:
        ia = IslandExtractor.analyze(obj)
        assert ia.ok and ia.island_count == 2, f"Expected 2 islands, got {ia.island_count}"
        uv_layer = MinimalUVExecutor.get_uv_layer(obj.data, "SmartUV")

        candidates = DistortionAnalyzer.find_overlaps(ia)
        assert candidates == [(0, 1)], f"Expected bbox candidate [(0, 1)], got {candidates}"

        seg_0 = _extract_bulk_segments(DistortionAnalyzer, obj.data, uv_layer, ia.islands[0])
        seg_1 = _extract_bulk_segments(DistortionAnalyzer, obj.data, uv_layer, ia.islands[1])
        assert DistortionAnalyzer._segment_sets_cross(seg_0, seg_1) is False, (
            "Nested non-touching quads must not report crossing segments"
        )

        result = DistortionAnalyzer.find_real_overlaps(obj.data, uv_layer, ia)
        assert result == ([(0, 1)], 1, False), f"Expected ([(0, 1)], 1, False), got {result}"
        return "nested containment detected without crossing edges"
    finally:
        _drop(obj)


def check_nested_multiface_interior_edges_stripped(mods):
    DistortionAnalyzer = mods["distortion"].DistortionAnalyzer
    IslandExtractor = mods["island_extraction"].IslandExtractor
    MinimalUVExecutor = mods["uv_executor"].MinimalUVExecutor

    outer_2x2 = [
        (0.1, 0.1, 0.5, 0.5),
        (0.5, 0.1, 0.9, 0.5),
        (0.1, 0.5, 0.5, 0.9),
        (0.5, 0.5, 0.9, 0.9),
    ]
    inner_quad = [(0.15, 0.15, 0.45, 0.45)]
    obj = _build_islands_mesh("b3_nested_multiface", [outer_2x2, inner_quad])
    try:
        ia = IslandExtractor.analyze(obj)
        assert ia.ok and ia.island_count == 2, f"Expected 2 islands, got {ia.island_count}"
        uv_layer = MinimalUVExecutor.get_uv_layer(obj.data, "SmartUV")

        seg_0 = _extract_bulk_segments(DistortionAnalyzer, obj.data, uv_layer, ia.islands[0])
        seg_1 = _extract_bulk_segments(DistortionAnalyzer, obj.data, uv_layer, ia.islands[1])
        assert len(seg_0) == 8, f"Expected 8 perimeter segments (4 interior stripped), got {len(seg_0)}"
        assert DistortionAnalyzer._segment_sets_cross(seg_0, seg_1) is False, (
            "Inner quad inside bottom-left cell must not cross outer perimeter"
        )

        result = DistortionAnalyzer.find_real_overlaps(obj.data, uv_layer, ia)
        assert result == ([(0, 1)], 1, False), f"Expected ([(0, 1)], 1, False), got {result}"
        return f"outer_segs={len(seg_0)} (interior stripped), overlap={result[0]}"
    finally:
        _drop(obj)


def check_uv_split_region_not_an_overlap(mods):
    DistortionAnalyzer = mods["distortion"].DistortionAnalyzer
    IslandExtractor = mods["island_extraction"].IslandExtractor
    MinimalUVExecutor = mods["uv_executor"].MinimalUVExecutor

    # A planning region cut in two UV pieces is not an overlap. Before the
    # boundary extraction kept one copy per side of an interior seam, the
    # island outline stayed open, the even-odd probe answered at random and
    # this case was reported as "genuine overlap" — the same failure that made
    # tests/test_relief_cuts.py red in the field.
    obj = _build_uv_split_region(
        "b3_uv_split_region",
        (0.10, 0.10, 0.45, 0.45),
        (0.55, 0.55, 0.90, 0.90),
        (0.26, 0.74, 0.44, 0.92),
    )
    try:
        ia = IslandExtractor.analyze(obj)
        assert ia.ok and ia.island_count == 2, f"Expected 2 islands, got {ia.island_count}"
        uv_layer = MinimalUVExecutor.get_uv_layer(obj.data, "SmartUV")

        candidates = DistortionAnalyzer.find_overlaps(ia)
        assert candidates == [(0, 1)], f"Expected bbox candidate [(0, 1)], got {candidates}"

        result = DistortionAnalyzer.find_real_overlaps(obj.data, uv_layer, ia)
        assert result == ([], 1, False), (
            f"island with two UV pieces reported an overlap that does not exist: {result}"
        )
        return "region with two UV pieces does not fake an overlap"
    finally:
        _drop(obj)


def check_adjacent_non_overlapping(mods):
    DistortionAnalyzer = mods["distortion"].DistortionAnalyzer
    IslandExtractor = mods["island_extraction"].IslandExtractor
    MinimalUVExecutor = mods["uv_executor"].MinimalUVExecutor

    obj = _build_islands_mesh(
        "b3_adjacent_disjoint",
        [
            [(0.1, 0.1, 0.4, 0.4)],
            [(0.4, 0.1, 0.7, 0.4)],   # touches u=0.4
            [(0.75, 0.1, 0.95, 0.4)],  # disjoint
        ],
    )
    try:
        ia = IslandExtractor.analyze(obj)
        assert ia.ok and ia.island_count == 3, f"Expected 3 islands, got {ia.island_count}"
        uv_layer = MinimalUVExecutor.get_uv_layer(obj.data, "SmartUV")

        result = DistortionAnalyzer.find_real_overlaps(obj.data, uv_layer, ia)
        assert result == ([], 0, False), f"Expected ([], 0, False), got {result}"
        return "3 adjacent/disjoint quads -> 0 overlaps"
    finally:
        _drop(obj)


def check_concave_u_pocket_outside_outline(mods):
    DistortionAnalyzer = mods["distortion"].DistortionAnalyzer
    IslandExtractor = mods["island_extraction"].IslandExtractor
    MinimalUVExecutor = mods["uv_executor"].MinimalUVExecutor

    # 5-quad U-shape inside [0.1, 0.9]^2 with open pocket [0.35, 0.65] x [0.35, 0.9]
    u_shape = [
        (0.1, 0.1, 0.35, 0.35),
        (0.35, 0.1, 0.65, 0.35),
        (0.65, 0.1, 0.9, 0.35),
        (0.1, 0.35, 0.35, 0.9),
        (0.65, 0.35, 0.9, 0.9),
    ]
    pocket_quad = [(0.4, 0.45, 0.6, 0.75)]
    obj = _build_islands_mesh("b3_concave_u_pocket", [u_shape, pocket_quad])
    try:
        ia = IslandExtractor.analyze(obj)
        assert ia.ok and ia.island_count == 2, f"Expected 2 islands, got {ia.island_count}"
        uv_layer = MinimalUVExecutor.get_uv_layer(obj.data, "SmartUV")

        candidates = DistortionAnalyzer.find_overlaps(ia)
        assert candidates == [(0, 1)], f"Expected bbox candidate [(0, 1)], got {candidates}"

        result = DistortionAnalyzer.find_real_overlaps(obj.data, uv_layer, ia)
        assert result == ([], 1, False), f"Expected ([], 1, False), got {result}"
        return "U-pocket candidate checked=1, real_overlaps=0 (even ray parity)"
    finally:
        _drop(obj)


def check_crossing_edges_detected(mods):
    DistortionAnalyzer = mods["distortion"].DistortionAnalyzer
    IslandExtractor = mods["island_extraction"].IslandExtractor
    MinimalUVExecutor = mods["uv_executor"].MinimalUVExecutor

    obj = _build_islands_mesh(
        "b3_crossing",
        [
            [(0.1, 0.1, 0.5, 0.5)],
            [(0.3, 0.3, 0.7, 0.7)],
        ],
    )
    try:
        ia = IslandExtractor.analyze(obj)
        assert ia.ok and ia.island_count == 2, f"Expected 2 islands, got {ia.island_count}"
        uv_layer = MinimalUVExecutor.get_uv_layer(obj.data, "SmartUV")

        result = DistortionAnalyzer.find_real_overlaps(obj.data, uv_layer, ia)
        assert result == ([(0, 1)], 1, False), f"Expected ([(0, 1)], 1, False), got {result}"
        return "crossing quads detected"
    finally:
        _drop(obj)


def check_touching_border_not_overlap(mods):
    DistortionAnalyzer = mods["distortion"].DistortionAnalyzer
    IslandExtractor = mods["island_extraction"].IslandExtractor
    MinimalUVExecutor = mods["uv_executor"].MinimalUVExecutor

    # Neighbour quad flush against the outer square's RIGHT border, entirely
    # outside it: the two share the segment (0.5, 0.1)-(0.5, 0.4) but the
    # shared region has zero area, because every point of the neighbour with
    # 0.5 < u <= 0.8 is outside the outer square [0.1, 0.5] x [0.1, 0.5].
    # Touching along a shared seam is packing, not overlap.
    #
    # The previous geometry here was (0.1,0.1)-(0.7,0.7) with an "inner" quad
    # (0.2,0.1)-(0.5,0.4) whose comment claimed "its area lies outside the
    # outer outline". That is false: the quad spans u 0.2..0.5 and v 0.1..0.4,
    # both strictly inside the outer square, so the two shapes share the area
    # 0.3 * 0.3 = 0.09 UV^2 and the check was freezing the S5 bug.
    obj = _build_islands_mesh(
        "b3_touching_border",
        [
            [(0.1, 0.1, 0.5, 0.5)],
            [(0.5, 0.1, 0.8, 0.4)],  # left edge on the outer border (u=0.5)
        ],
    )
    try:
        ia = IslandExtractor.analyze(obj)
        assert ia.ok and ia.island_count == 2, f"Expected 2 islands, got {ia.island_count}"
        uv_layer = MinimalUVExecutor.get_uv_layer(obj.data, "SmartUV")

        candidates = DistortionAnalyzer.find_overlaps(ia)
        assert candidates == [], (
            f"Two boxes that only touch on u=0.5 cannot be a bbox candidate, got {candidates}"
        )

        seg_0 = _extract_bulk_segments(DistortionAnalyzer, obj.data, uv_layer, ia.islands[0])
        probe = (0.5, 0.1)  # shared corner: on the border of both islands
        assert DistortionAnalyzer._point_on_boundary(probe, seg_0) is True, (
            "Probe on the shared border must be recognized as on-boundary"
        )
        assert DistortionAnalyzer._point_in_boundary(probe, seg_0) is False, (
            "On-boundary probe must read as outside (touching is not containment)"
        )
        assert DistortionAnalyzer._point_in_boundary((0.3, 0.3), seg_0) is True, (
            "Strictly interior point must still read as inside"
        )

        result = DistortionAnalyzer.find_real_overlaps(obj.data, uv_layer, ia)
        assert result == ([], 0, False), f"Expected ([], 0, False), got {result}"
        return "external quad flush on the border cleared (no candidate), checked=0"
    finally:
        _drop(obj)


def check_stacked_identical_is_overlap(mods):
    DistortionAnalyzer = mods["distortion"].DistortionAnalyzer
    IslandExtractor = mods["island_extraction"].IslandExtractor
    MinimalUVExecutor = mods["uv_executor"].MinimalUVExecutor

    # Two islands on the same UV quad (0.2,0.2)-(0.6,0.6): shared area is
    # 0.4 * 0.4 = 0.16 UV^2, i.e. 100% of either island. Every border segment
    # of one is collinear with a border segment of the other, so no pair of
    # edges properly crosses: only an interior probe can see the overlap.
    obj = _build_islands_mesh(
        "b3_stacked_identical",
        [
            [(0.2, 0.2, 0.6, 0.6)],
            [(0.2, 0.2, 0.6, 0.6)],
        ],
    )
    try:
        ia = IslandExtractor.analyze(obj)
        assert ia.ok and ia.island_count == 2, f"Expected 2 islands, got {ia.island_count}"
        uv_layer = MinimalUVExecutor.get_uv_layer(obj.data, "SmartUV")

        candidates = DistortionAnalyzer.find_overlaps(ia)
        assert candidates == [(0, 1)], f"Expected bbox candidate [(0, 1)], got {candidates}"

        seg_0 = _extract_bulk_segments(DistortionAnalyzer, obj.data, uv_layer, ia.islands[0])
        seg_1 = _extract_bulk_segments(DistortionAnalyzer, obj.data, uv_layer, ia.islands[1])
        assert DistortionAnalyzer._segment_sets_cross(seg_0, seg_1) is False, (
            "Identical stacked outlines share every edge, so no strict crossing exists"
        )

        result = DistortionAnalyzer.find_real_overlaps(obj.data, uv_layer, ia)
        assert result == ([(0, 1)], 1, False), (
            f"100%-overlapping islands (0.16 UV^2 shared) not reported: {result}"
        )
        return "stacked identical islands detected (shared area 0.16 UV^2)"
    finally:
        _drop(obj)


def check_stacked_multiface_identical_is_overlap(mods):
    DistortionAnalyzer = mods["distortion"].DistortionAnalyzer
    IslandExtractor = mods["island_extraction"].IslandExtractor
    MinimalUVExecutor = mods["uv_executor"].MinimalUVExecutor

    # Same failure as above on a multi-face island, where the outline comes
    # out of the bulk extractor in face order rather than running around the
    # border: the probe cannot rely on list adjacency. Shared area 0.64 UV^2.
    grid = [
        (0.1, 0.1, 0.5, 0.5),
        (0.5, 0.1, 0.9, 0.5),
        (0.1, 0.5, 0.5, 0.9),
        (0.5, 0.5, 0.9, 0.9),
    ]
    obj = _build_islands_mesh("b3_stacked_multiface", [grid, list(grid)])
    try:
        ia = IslandExtractor.analyze(obj)
        assert ia.ok and ia.island_count == 2, f"Expected 2 islands, got {ia.island_count}"
        uv_layer = MinimalUVExecutor.get_uv_layer(obj.data, "SmartUV")

        result = DistortionAnalyzer.find_real_overlaps(obj.data, uv_layer, ia)
        assert result == ([(0, 1)], 1, False), (
            f"stacked identical 2x2 islands (0.64 UV^2 shared) not reported: {result}"
        )
        return "stacked identical multi-face islands detected (shared area 0.64 UV^2)"
    finally:
        _drop(obj)


def check_nested_flush_bottom_is_overlap(mods):
    DistortionAnalyzer = mods["distortion"].DistortionAnalyzer
    IslandExtractor = mods["island_extraction"].IslandExtractor
    MinimalUVExecutor = mods["uv_executor"].MinimalUVExecutor

    # Quad (0.2,0.1)-(0.5,0.4) inside the square (0.1,0.1)-(0.7,0.7), flush
    # against its bottom border. u 0.2..0.5 is inside 0.1..0.7 and v 0.1..0.4
    # is inside 0.1..0.7, so the shared area is 0.3 * 0.3 = 0.09 UV^2: the
    # inner island carries no area outside the outer one, it is swallowed.
    obj = _build_islands_mesh(
        "b3_nested_flush_bottom",
        [
            [(0.1, 0.1, 0.7, 0.7)],
            [(0.2, 0.1, 0.5, 0.4)],  # bottom edge on the outer border (v=0.1)
        ],
    )
    try:
        ia = IslandExtractor.analyze(obj)
        assert ia.ok and ia.island_count == 2, f"Expected 2 islands, got {ia.island_count}"
        uv_layer = MinimalUVExecutor.get_uv_layer(obj.data, "SmartUV")

        candidates = DistortionAnalyzer.find_overlaps(ia)
        assert candidates == [(0, 1)], f"Expected bbox candidate [(0, 1)], got {candidates}"

        result = DistortionAnalyzer.find_real_overlaps(obj.data, uv_layer, ia)
        assert result == ([(0, 1)], 1, False), (
            f"nested quad flush on the border (0.09 UV^2 shared) not reported: {result}"
        )
        return "nested flush-bottom quad detected (shared area 0.09 UV^2)"
    finally:
        _drop(obj)


def check_vertex_on_edge_is_overlap(mods):
    DistortionAnalyzer = mods["distortion"].DistortionAnalyzer
    IslandExtractor = mods["island_extraction"].IslandExtractor
    MinimalUVExecutor = mods["uv_executor"].MinimalUVExecutor

    # Second quad shifted by half its width: (0.2,0.2)-(0.6,0.6) and
    # (0.4,0.2)-(0.8,0.6). The shared region is u 0.4..0.6, v 0.2..0.6, i.e.
    # 0.2 * 0.4 = 0.08 UV^2. No edge properly crosses (the touching points
    # (0.6,0.2) and (0.4,0.6) are endpoints of one outline and interior points
    # of the other) and no vertex of one lies strictly inside the other, so
    # the only honest test is an interior probe.
    obj = _build_islands_mesh(
        "b3_vertex_on_edge",
        [
            [(0.2, 0.2, 0.6, 0.6)],
            [(0.4, 0.2, 0.8, 0.6)],
        ],
    )
    try:
        ia = IslandExtractor.analyze(obj)
        assert ia.ok and ia.island_count == 2, f"Expected 2 islands, got {ia.island_count}"
        uv_layer = MinimalUVExecutor.get_uv_layer(obj.data, "SmartUV")

        seg_0 = _extract_bulk_segments(DistortionAnalyzer, obj.data, uv_layer, ia.islands[0])
        seg_1 = _extract_bulk_segments(DistortionAnalyzer, obj.data, uv_layer, ia.islands[1])
        assert DistortionAnalyzer._segment_sets_cross(seg_0, seg_1) is False, (
            "Half-shifted quads only touch, they never properly cross"
        )
        for vertex in ((0.4, 0.2), (0.6, 0.2), (0.4, 0.6), (0.6, 0.6)):
            assert DistortionAnalyzer._point_in_boundary(vertex, seg_0) is False, (
                f"Vertex {vertex} must not read as strictly inside the first quad"
            )

        result = DistortionAnalyzer.find_real_overlaps(obj.data, uv_layer, ia)
        assert result == ([(0, 1)], 1, False), (
            f"half-shifted quads (0.08 UV^2 shared) not reported: {result}"
        )
        return "vertex-on-edge shifted quads detected (shared area 0.08 UV^2)"
    finally:
        _drop(obj)


def check_pocket_flush_not_overlap(mods):
    DistortionAnalyzer = mods["distortion"].DistortionAnalyzer
    IslandExtractor = mods["island_extraction"].IslandExtractor
    MinimalUVExecutor = mods["uv_executor"].MinimalUVExecutor

    # Guard against the opposite error: a quad lying in the U's open pocket,
    # flush against the inner border of the right arm (u=0.65, v 0.45..0.75),
    # is inside the U's bounding box and touches its outline, but its area is
    # outside the U: 0 UV^2 shared. An interior probe must still say "clear".
    u_shape = [
        (0.1, 0.1, 0.35, 0.35),
        (0.35, 0.1, 0.65, 0.35),
        (0.65, 0.1, 0.9, 0.35),
        (0.1, 0.35, 0.35, 0.9),
        (0.65, 0.35, 0.9, 0.9),
    ]
    obj = _build_islands_mesh(
        "b3_pocket_flush",
        [u_shape, [(0.62, 0.45, 0.65, 0.75)]],
    )
    try:
        ia = IslandExtractor.analyze(obj)
        assert ia.ok and ia.island_count == 2, f"Expected 2 islands, got {ia.island_count}"
        uv_layer = MinimalUVExecutor.get_uv_layer(obj.data, "SmartUV")

        candidates = DistortionAnalyzer.find_overlaps(ia)
        assert candidates == [(0, 1)], f"Expected bbox candidate [(0, 1)], got {candidates}"

        result = DistortionAnalyzer.find_real_overlaps(obj.data, uv_layer, ia)
        assert result == ([], 1, False), (
            f"quad in the open pocket (0 UV^2 shared) reported as overlap: {result}"
        )
        return "pocket quad flush on the inner border stays clear, checked=1"
    finally:
        _drop(obj)


def check_near_boundary_containment_kept(mods):
    DistortionAnalyzer = mods["distortion"].DistortionAnalyzer
    IslandExtractor = mods["island_extraction"].IslandExtractor
    MinimalUVExecutor = mods["uv_executor"].MinimalUVExecutor

    # Same spot as the flush case but with a 0.01 gap: the inner quad sits
    # strictly inside the outer outline, so containment must stay detected.
    obj = _build_islands_mesh(
        "b3_near_boundary_containment",
        [
            [(0.1, 0.1, 0.7, 0.7)],
            [(0.2, 0.11, 0.5, 0.4)],
        ],
    )
    try:
        ia = IslandExtractor.analyze(obj)
        assert ia.ok and ia.island_count == 2, f"Expected 2 islands, got {ia.island_count}"
        uv_layer = MinimalUVExecutor.get_uv_layer(obj.data, "SmartUV")

        result = DistortionAnalyzer.find_real_overlaps(obj.data, uv_layer, ia)
        assert result == ([(0, 1)], 1, False), f"Expected ([(0, 1)], 1, False), got {result}"
        return "0.01-gap quad inside outer outline still contained"
    finally:
        _drop(obj)


def main():
    addon = importlib.import_module(PACKAGE)
    addon.register()
    results = []
    try:
        mods = {
            "distortion": importlib.import_module(PACKAGE + ".distortion"),
            "island_extraction": importlib.import_module(PACKAGE + ".island_extraction"),
            "uv_executor": importlib.import_module(PACKAGE + ".uv_executor"),
        }
        checks = [
            ("nested_containment_detected", check_nested_containment_detected),
            ("nested_multiface_interior_edges_stripped", check_nested_multiface_interior_edges_stripped),
            ("adjacent_non_overlapping", check_adjacent_non_overlapping),
            ("concave_u_pocket_outside_outline", check_concave_u_pocket_outside_outline),
            ("crossing_edges_detected", check_crossing_edges_detected),
            ("touching_border_not_overlap", check_touching_border_not_overlap),
            ("near_boundary_containment_kept", check_near_boundary_containment_kept),
            ("stacked_identical_is_overlap", check_stacked_identical_is_overlap),
            ("stacked_multiface_identical_is_overlap", check_stacked_multiface_identical_is_overlap),
            ("nested_flush_bottom_is_overlap", check_nested_flush_bottom_is_overlap),
            ("vertex_on_edge_is_overlap", check_vertex_on_edge_is_overlap),
            ("pocket_flush_not_overlap", check_pocket_flush_not_overlap),
            ("uv_split_region_not_overlap", check_uv_split_region_not_an_overlap),
        ]
        for name, fn in checks:
            try:
                detail = fn(mods)
                results.append((name, True, detail or ""))
            except Exception as exc:
                results.append((name, False, f"{type(exc).__name__}: {exc}"))
    finally:
        addon.unregister()

    for name, ok, detail in results:
        print(f"CHECK {name} {'PASS' if ok else 'FAIL'} {detail}")
    passed = sum(1 for _, ok, _ in results if ok)
    failed = len(results) - passed
    print(f"RISULTATO passati={passed} falliti={failed} totale={len(results)}")


if __name__ == "__main__":
    main()
