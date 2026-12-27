# -*- coding: utf-8 -*-
"""
Reproducible v1.3 UV Benchmark for Intelligent UV (Blender-only Native pipeline).

Run headless via Blender:
    blender --background --factory-startup --python tools/benchmark_v13.py

Covers the 7 v1.3 benchmark scenarios (before/after regression yardstick):
  1. bent_pipe_90              - 90-deg bent quad pipe (r=0.25, segs=16, steps=16)
  2. t_junction_pipe           - Manifold quad T-junction tubular mesh
  3. chamfered_box             - Beveled hard-surface box (2 segments, >=35 deg)
  4. nonuniform_cube_1_1_10    - Unapplied scale (1, 1, 10) world-space TD spread
  5. concave_hole_pack         - C-shaped island + small island inside cavity pack
  6. tapered_strip_straighten  - Tapered quad strip (>1.35x) straighten_islands
  7. unbalanced_udim_80_20     - 2-material 80/20 area split UDIM layout
"""

import importlib
import json
import math
import os
import sys
import tempfile
import time
from types import SimpleNamespace

import bmesh
import bpy
from mathutils import Matrix, Vector

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(ROOT))
PACKAGE = os.path.basename(ROOT)


def _mod(name):
    return importlib.import_module(PACKAGE + "." + name)


def _clear_scene():
    bpy.ops.object.select_all(action='SELECT')
    bpy.ops.object.delete(use_global=False)
    for mesh in list(bpy.data.meshes):
        if mesh.users == 0:
            bpy.data.meshes.remove(mesh)
    for mat in list(bpy.data.materials):
        if mat.users == 0:
            bpy.data.materials.remove(mat)


def _link_bmesh(name, bm):
    bm.normal_update()
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    mesh.validate()
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    return obj


def _make_bent_pipe_90(radius=0.25, segments=16, bend_steps=16, bend_radius=1.0):
    _clear_scene()
    bm = bmesh.new()
    rings = []
    for step in range(bend_steps + 1):
        theta = (math.pi * 0.5) * (step / float(bend_steps))
        cx = bend_radius * (1.0 - math.cos(theta))
        cz = bend_radius * math.sin(theta)
        # Radial frame in XZ plane
        radial = Vector((-math.cos(theta), 0.0, math.sin(theta)))
        side = Vector((0.0, 1.0, 0.0))
        ring = []
        for seg in range(segments):
            phi = (2.0 * math.pi) * (seg / float(segments))
            pt = Vector((cx, 0.0, cz)) + radial * (radius * math.cos(phi)) + side * (radius * math.sin(phi))
            ring.append(bm.verts.new(pt))
        rings.append(ring)

    for step in range(bend_steps):
        r0 = rings[step]
        r1 = rings[step + 1]
        for seg in range(segments):
            nxt = (seg + 1) % segments
            bm.faces.new((r0[seg], r0[nxt], r1[nxt], r1[seg]))

    return _link_bmesh("BentPipe90", bm)


def _make_t_junction_pipe(arm_len=1.2, branch_segs=6, radius=0.25):
    """Manifold all-quad T-junction tubular mesh (zero non-manifold edges)."""
    _clear_scene()
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=2.0 * float(radius))
    bm.faces.ensure_lookup_table()

    axes = [Vector((-1.0, 0.0, 0.0)), Vector((1.0, 0.0, 0.0)), Vector((0.0, 0.0, 1.0))]
    port_loops = []
    to_del = []
    for ax in axes:
        f = max(bm.faces, key=lambda x: x.normal.dot(ax))
        port_loops.append((ax, list(f.edges)))
        to_del.append(f)
    bmesh.ops.delete(bm, geom=to_del, context='FACES_ONLY')

    step_len = float(arm_len) / float(branch_segs)
    for ax, edges in port_loops:
        cur_edges = edges
        for _ in range(branch_segs):
            ret = bmesh.ops.extrude_edge_only(bm, edges=cur_edges)
            verts = [g for g in ret["geom"] if isinstance(g, bmesh.types.BMVert)]
            new_edges = [
                g for g in ret["geom"]
                if isinstance(g, bmesh.types.BMEdge) and g.is_boundary
            ]
            bmesh.ops.translate(bm, verts=verts, vec=ax * step_len)
            cur_edges = new_edges

    bmesh.ops.recalc_face_normals(bm, faces=list(bm.faces))
    obj = _link_bmesh("TJunctionPipe", bm)
    mod = obj.modifiers.new(name="Subsurf", type='SUBSURF')
    mod.levels = 1
    mod.render_levels = 1
    bpy.ops.object.modifier_apply(modifier=mod.name)
    return obj


def _make_chamfered_box():
    """Hard-surface box with 2-segment bevels keeping >= 35 deg dihedral steps."""
    _clear_scene()
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=2.0)
    bm.edges.ensure_lookup_table()
    bmesh.ops.bevel(
        bm,
        geom=list(bm.edges),
        offset=0.22,
        offset_type='OFFSET',
        segments=2,
        profile=0.15,
        affect='EDGES',
    )
    return _link_bmesh("ChamferedBox", bm)


def _make_nonuniform_cube():
    _clear_scene()
    bpy.ops.mesh.primitive_cube_add(size=2.0)
    obj = bpy.context.active_object
    obj.name = "NonUniformCube"
    obj.scale = (1.0, 1.0, 10.0)
    bpy.context.view_layer.update()
    return obj


def _make_concave_hole_pack():
    """
    Two disjoint planar islands:
      - Island 0: C-shaped concave frame of 7 unit quads in [0,3]x[0,3],
        leaving an open cavity [1,3]x[1,2] inside its bounding box.
      - Island 1: small 0.6x0.6 quad outside at [4.0,4.6]x[0.0,0.6].
    """
    _clear_scene()
    bm = bmesh.new()
    c_cells = [
        (0, 0), (1, 0), (2, 0),
        (0, 1),
        (0, 2), (1, 2), (2, 2),
    ]
    c_faces = []
    for gx, gy in c_cells:
        v0 = bm.verts.new((float(gx), float(gy), 0.0))
        v1 = bm.verts.new((float(gx + 1), float(gy), 0.0))
        v2 = bm.verts.new((float(gx + 1), float(gy + 1), 0.0))
        v3 = bm.verts.new((float(gx), float(gy + 1), 0.0))
        c_faces.append(bm.faces.new((v0, v1, v2, v3)))
    bmesh.ops.remove_doubles(bm, verts=list(bm.verts), dist=1e-5)

    # Small separate quad
    s0 = bm.verts.new((4.0, 0.0, 0.0))
    s1 = bm.verts.new((4.6, 0.0, 0.0))
    s2 = bm.verts.new((4.6, 0.6, 0.0))
    s3 = bm.verts.new((4.0, 0.6, 0.0))
    small_face = bm.faces.new((s0, s1, s2, s3))

    uv_lay = bm.loops.layers.uv.new("SmartUV")
    for f in bm.faces:
        for loop in f.loops:
            loop[uv_lay].uv = (loop.vert.co.x, loop.vert.co.y)

    obj = _link_bmesh("ConcaveHolePack", bm)
    obj.data.uv_layers.active = obj.data.uv_layers["SmartUV"]
    return obj


def _make_tapered_strip(n_quads=8, length=4.0, w_start=0.5, w_end=1.0):
    """Tapered quad strip with end-to-end width ratio = 2.0x (> 1.35x)."""
    _clear_scene()
    bm = bmesh.new()
    cols = []
    for i in range(n_quads + 1):
        t = i / float(n_quads)
        x = t * length
        half_w = 0.5 * (w_start + (w_end - w_start) * t)
        # Slight curve in Z so unwrap produces realistic curved/tapered UVs
        z = 0.3 * math.sin(t * math.pi)
        v_bot = bm.verts.new((x, -half_w, z))
        v_top = bm.verts.new((x, half_w, z))
        cols.append((v_bot, v_top))
    for i in range(n_quads):
        b0, t0 = cols[i]
        b1, t1 = cols[i + 1]
        bm.faces.new((b0, b1, t1, t0))
    return _link_bmesh("TaperedStrip", bm)


def _make_unbalanced_udim_80_20():
    """
    2-material mesh with 80% / 20% 3D surface area split across disjoint islands:
      - Material 0 (80%): 2x4 quad panel (area = 8.0)
      - Material 1 (20%): 1x2 quad panel (area = 2.0)
    """
    _clear_scene()
    bm = bmesh.new()

    # Big panel: 2x4 subdivided 2x4 -> 8 quads, area = 8.0, material 0
    for ix in range(4):
        for iy in range(2):
            v0 = bm.verts.new((float(ix), float(iy), 0.0))
            v1 = bm.verts.new((float(ix + 1), float(iy), 0.0))
            v2 = bm.verts.new((float(ix + 1), float(iy + 1), 0.0))
            v3 = bm.verts.new((float(ix), float(iy + 1), 0.0))
            f = bm.faces.new((v0, v1, v2, v3))
            f.material_index = 0
    bmesh.ops.remove_doubles(bm, verts=list(bm.verts), dist=1e-5)

    # Small panel: 1x2 -> 2 quads, area = 2.0, material 1 (offset in X)
    small_verts = []
    for ix in range(2):
        for iy in range(1):
            v0 = bm.verts.new((6.0 + float(ix), float(iy), 0.0))
            v1 = bm.verts.new((6.0 + float(ix + 1), float(iy), 0.0))
            v2 = bm.verts.new((6.0 + float(ix + 1), float(iy + 1), 0.0))
            v3 = bm.verts.new((6.0 + float(ix), float(iy + 1), 0.0))
            f = bm.faces.new((v0, v1, v2, v3))
            f.material_index = 1
            small_verts.extend((v0, v1, v2, v3))
    bmesh.ops.remove_doubles(bm, verts=small_verts, dist=1e-5)

    obj = _link_bmesh("UnbalancedUDIM_80_20", bm)
    mat_a = bpy.data.materials.new("Mat_80pct")
    mat_b = bpy.data.materials.new("Mat_20pct")
    obj.data.materials.append(mat_a)
    obj.data.materials.append(mat_b)
    return obj


def _poly_area_2d(pts):
    acc = 0.0
    n = len(pts)
    for i in range(n):
        x0, y0 = pts[i]
        x1, y1 = pts[(i + 1) % n]
        acc += x0 * y1 - x1 * y0
    return 0.5 * abs(acc)


def _world_face_area(obj, poly):
    mat = obj.matrix_world
    verts = obj.data.vertices
    pts = [mat @ verts[int(vi)].co for vi in poly.vertices]
    if len(pts) < 3:
        return 0.0
    total = 0.0
    p0 = pts[0]
    for k in range(1, len(pts) - 1):
        total += 0.5 * (pts[k] - p0).cross(pts[k + 1] - p0).length
    return total


def _island_max_aspect(obj, uv_name, island_res):
    mesh = obj.data
    uv_layer = mesh.uv_layers.get(uv_name)
    if uv_layer is None:
        return 0.0
    max_aspect = 0.0
    for rec in getattr(island_res, "islands", []) or []:
        min_u = min_v = float("inf")
        max_u = max_v = -float("inf")
        for fidx in rec.get("faces", []):
            poly = mesh.polygons[fidx]
            for li in poly.loop_indices:
                u, v = uv_layer.data[li].uv
                min_u = min(min_u, float(u))
                max_u = max(max_u, float(u))
                min_v = min(min_v, float(v))
                max_v = max(max_v, float(v))
        if min_u < float("inf"):
            w = max(1e-9, max_u - min_u)
            h = max(1e-9, max_v - min_v)
            max_aspect = max(max_aspect, max(w / h, h / w))
    return round(max_aspect, 3)


def _measure_world_td_stats(obj, uv_name, tex_res=2048.0):
    mesh = obj.data
    uv_layer = mesh.uv_layers.get(uv_name)
    if uv_layer is None:
        return {"spread_pct": 0.0, "min_px_per_m": 0.0, "max_px_per_m": 0.0, "mean_px_per_m": 0.0}
    tds = []
    for poly in mesh.polygons:
        a3d = _world_face_area(obj, poly)
        pts = [(float(uv_layer.data[li].uv.x), float(uv_layer.data[li].uv.y)) for li in poly.loop_indices]
        auv = _poly_area_2d(pts)
        if a3d > 1e-12 and auv > 1e-12:
            tds.append(math.sqrt(auv / a3d) * tex_res)
    if not tds:
        return {"spread_pct": 0.0, "min_px_per_m": 0.0, "max_px_per_m": 0.0, "mean_px_per_m": 0.0}
    mean_td = sum(tds) / len(tds)
    min_td = min(tds)
    max_td = max(tds)
    spread = ((max_td - min_td) / mean_td * 100.0) if mean_td > 1e-12 else 0.0
    return {
        "spread_pct": round(spread, 2),
        "min_px_per_m": round(min_td, 2),
        "max_px_per_m": round(max_td, 2),
        "mean_px_per_m": round(mean_td, 2),
    }


def _run_pipeline_case(obj, settings_overrides=None):
    api = _mod("api")
    settings = api.default_settings()
    if settings_overrides:
        for k, v in settings_overrides.items():
            setattr(settings, k, v)
    t0 = time.perf_counter()
    res = api.run_pipeline(obj, settings=settings, context=bpy.context)
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)

    uv_name = res.get("uv_layer", getattr(settings, "uv_layer_name", "SmartUV"))
    island_res = _mod("island_extraction").IslandExtractor.analyze(
        obj, settings=SimpleNamespace(uv_layer_name=uv_name)
    )
    islands = getattr(island_res, "islands", []) or []
    micro_islands = sum(1 for r in islands if int(r.get("face_count", len(r.get("faces", ())))) <= 4)
    fill = res.get("fill") or {}
    dist = res.get("distortion") or {}
    overlaps = res.get("overlaps") or {}
    coverage = fill.get("coverage_per_tile", fill.get("coverage", 0.0)) or 0.0
    return {
        "ok": bool(res.get("ok")),
        "faces": int(res.get("faces", len(obj.data.polygons))),
        "islands": len(islands),
        "micro_islands": micro_islands,
        "coverage_pct": round(float(coverage) * 100.0, 2),
        "td_spread_pct": round(float(dist.get("density_deviation", 0.0)) * 100.0, 2),
        "angle_mean_deg": round(float(dist.get("angle_error_mean", 0.0)), 2),
        "angle_max_deg": round(float(dist.get("angle_error_max", 0.0)), 2),
        "max_aspect": _island_max_aspect(obj, uv_name, island_res),
        "overlaps": int(overlaps.get("real", 0)),
        "time_ms": elapsed_ms,
        "raw": res,
        "island_res": island_res,
    }


def bench_bent_pipe_90(overrides=None):
    obj = _make_bent_pipe_90()
    r = _run_pipeline_case(obj, overrides)
    return {
        "faces": r["faces"],
        "islands": r["islands"],
        "angle_mean_deg": r["angle_mean_deg"],
        "angle_max_deg": r["angle_max_deg"],
        "max_aspect": r["max_aspect"],
        "coverage_pct": r["coverage_pct"],
        "overlaps": r["overlaps"],
        "time_ms": r["time_ms"],
    }


def bench_t_junction_pipe(overrides=None):
    obj = _make_t_junction_pipe()
    r = _run_pipeline_case(obj, overrides)
    return {
        "faces": r["faces"],
        "islands": r["islands"],
        "angle_mean_deg": r["angle_mean_deg"],
        "angle_max_deg": r["angle_max_deg"],
        "coverage_pct": r["coverage_pct"],
        "overlaps": r["overlaps"],
        "time_ms": r["time_ms"],
    }


def bench_chamfered_box(overrides=None):
    obj = _make_chamfered_box()
    r = _run_pipeline_case(obj, overrides)
    return {
        "faces": r["faces"],
        "islands": r["islands"],
        "micro_islands": r["micro_islands"],
        "angle_mean_deg": r["angle_mean_deg"],
        "angle_max_deg": r["angle_max_deg"],
        "coverage_pct": r["coverage_pct"],
        "overlaps": r["overlaps"],
        "time_ms": r["time_ms"],
    }


def bench_nonuniform_cube_1_1_10(overrides=None):
    obj = _make_nonuniform_cube()
    opts = {
        "normalize_texel_density": True,
        "stop_on_blockers": False,
    }
    if overrides:
        opts.update(overrides)
    r = _run_pipeline_case(obj, opts)
    w_td = _measure_world_td_stats(obj, "SmartUV", tex_res=2048.0)
    return {
        "ok": r["ok"],
        "faces": r["faces"],
        "islands": r["islands"],
        "coverage_pct": r["coverage_pct"],
        "reported_td_spread_pct": r["td_spread_pct"],
        "world_td_spread_pct": w_td["spread_pct"],
        "world_td_min_px_m": w_td["min_px_per_m"],
        "world_td_max_px_m": w_td["max_px_per_m"],
        "world_td_mean_px_m": w_td["mean_px_per_m"],
        "time_ms": r["time_ms"],
    }


def bench_concave_hole_pack(pack_engine="AUTO"):
    obj = _make_concave_hole_pack()
    executor = _mod("uv_executor").MinimalUVExecutor
    t0 = time.perf_counter()
    ok, msg = executor.pack_islands(
        obj, 0.01, preserve_scale=False, uv_layer_name="SmartUV",
        pack_rotation_mode="ANY", respect_pinned_uvs=False,
        pack_engine=pack_engine,
    )
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    mesh = obj.data
    uv_layer = mesh.uv_layers["SmartUV"]
    island_res = _mod("island_extraction").IslandExtractor.analyze(
        obj, settings=SimpleNamespace(uv_layer_name="SmartUV")
    )
    fill = _mod("distortion").DistortionAnalyzer.measure_fill(
        mesh, uv_layer, island_res
    ) or {}
    overlap_det = _mod("distortion").DistortionAnalyzer.find_real_overlaps_detailed(
        mesh, uv_layer, island_res
    )
    overlaps = len(overlap_det.get("overlaps", []) or [])

    # Check whether the 1-face small island (face 7) landed inside the 7-face C-island's UV bbox
    c_u, c_v = [], []
    s_u, s_v = [], []
    for fidx, poly in enumerate(mesh.polygons):
        pts = [(float(uv_layer.data[li].uv.x), float(uv_layer.data[li].uv.y)) for li in poly.loop_indices]
        if fidx < 7:
            c_u.extend(p[0] for p in pts)
            c_v.extend(p[1] for p in pts)
        else:
            s_u.extend(p[0] for p in pts)
            s_v.extend(p[1] for p in pts)
    c_box = (min(c_u), min(c_v), max(c_u), max(c_v))
    s_cx = sum(s_u) / len(s_u)
    s_cy = sum(s_v) / len(s_v)
    hole_filled = (
        c_box[0] < s_cx < c_box[2] and c_box[1] < s_cy < c_box[3]
    )
    return {
        "ok": bool(ok),
        "pack_engine": pack_engine,
        "message": msg,
        "coverage_pct": round(float(fill.get("coverage", 0.0)) * 100.0, 2),
        "efficiency_pct": round(float(fill.get("efficiency", 0.0)) * 100.0, 2),
        "hole_filled": bool(hole_filled),
        "overlaps": overlaps,
        "time_ms": elapsed_ms,
    }


def bench_tapered_strip_straighten(mode="GRID"):
    obj = _make_tapered_strip()
    api = _mod("api")
    settings = api.default_settings()
    settings.straighten_quad_strips = False
    api.run_pipeline(obj, settings=settings, context=bpy.context)

    uv_layer = obj.data.uv_layers["SmartUV"]
    island_res = _mod("island_extraction").IslandExtractor.analyze(
        obj, settings=SimpleNamespace(uv_layer_name="SmartUV")
    )
    t0 = time.perf_counter()
    s_res = _mod("straighten").straighten_islands(obj.data, uv_layer, island_res, mode=mode)
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    fill = _mod("distortion").DistortionAnalyzer.measure_fill(
        obj.data, uv_layer, island_res
    ) or {}
    return {
        "ok": bool(getattr(s_res, "ok", False)),
        "mode": mode,
        "rectified_count": int(getattr(s_res, "straightened_count", 0)),
        "skipped_count": int(getattr(s_res, "skipped_count", 0)),
        "uv_bbox_efficiency_pct": round(float(fill.get("efficiency", 0.0)) * 100.0, 2),
        "warnings": list(getattr(s_res, "warnings", []) or []),
        "time_ms": elapsed_ms,
    }


def bench_unbalanced_udim_80_20(overrides=None):
    obj = _make_unbalanced_udim_80_20()
    opts = {
        "use_udim": True,
        "udim_mode": "BY_MATERIAL",
        "normalize_texel_density": True,
        "texture_sets": False,
    }
    if overrides:
        opts.update(overrides)
    r = _run_pipeline_case(obj, opts)
    mesh = obj.data
    uv_layer = mesh.uv_layers["SmartUV"]
    tile_uv_areas = {}
    tile_3d_areas = {}
    straddle_count = 0

    for poly in mesh.polygons:
        pts = [(float(uv_layer.data[li].uv.x), float(uv_layer.data[li].uv.y)) for li in poly.loop_indices]
        tiles_u = {int(math.floor(u)) for u, _ in pts}
        tiles_v = {int(math.floor(v)) for _, v in pts}
        if len(tiles_u) > 1 or len(tiles_v) > 1:
            straddle_count += 1
        cx = sum(u for u, _ in pts) / len(pts)
        cy = sum(v for _, v in pts) / len(pts)
        tu = int(math.floor(cx))
        tv = int(math.floor(cy))
        tnum = 1001 + tu + tv * 10
        tile_uv_areas[tnum] = tile_uv_areas.get(tnum, 0.0) + _poly_area_2d(pts)
        tile_3d_areas[tnum] = tile_3d_areas.get(tnum, 0.0) + _world_face_area(obj, poly)

    tile_tds = {}
    for tnum, auv in tile_uv_areas.items():
        a3d = tile_3d_areas.get(tnum, 0.0)
        if a3d > 1e-12 and auv > 1e-12:
            tile_tds[tnum] = math.sqrt(auv / a3d) * 2048.0

    td_ratio = (max(tile_tds.values()) / min(tile_tds.values())) if len(tile_tds) >= 2 else 1.0
    return {
        "faces": r["faces"],
        "islands": r["islands"],
        "tiles": len(tile_uv_areas),
        "tile_1001_coverage_pct": round(tile_uv_areas.get(1001, 0.0) * 100.0, 2),
        "tile_1002_coverage_pct": round(tile_uv_areas.get(1002, 0.0) * 100.0, 2),
        "tile_tds_px_m": {str(k): round(v, 2) for k, v in sorted(tile_tds.items())},
        "cross_tile_td_ratio": round(td_ratio, 4),
        "straddle_count": straddle_count,
        "time_ms": r["time_ms"],
    }


def main():
    addon = importlib.import_module(PACKAGE)
    addon.register()

    report = {
        "blender_version": bpy.app.version_string,
        # Default / v1.2-compatible pipeline modes
        "bent_pipe_90": bench_bent_pipe_90(),
        "t_junction_pipe": bench_t_junction_pipe(),
        "chamfered_box": bench_chamfered_box(),
        "nonuniform_cube_1_1_10": bench_nonuniform_cube_1_1_10(),
        "concave_hole_pack": bench_concave_hole_pack("AUTO"),
        "tapered_strip_straighten": bench_tapered_strip_straighten("GRID"),
        "unbalanced_udim_80_20": bench_unbalanced_udim_80_20(),
        # v1.3 feature modes
        "v13_bent_pipe_90_hybrid_hs": bench_bent_pipe_90({"seam_method": "HYBRID_HS"}),
        "v13_t_junction_pipe_hybrid_hs": bench_t_junction_pipe({"seam_method": "HYBRID_HS"}),
        "v13_chamfered_box_hybrid_hs": bench_chamfered_box({"seam_method": "HYBRID_HS"}),
        "v13_nonuniform_cube_target_pxm": bench_nonuniform_cube_1_1_10({
            "td_mode": "TARGET_PX_M", "td_target_px_m": 256.0, "allow_udim_overflow": True,
        }),
        "v13_concave_hole_pack_bitmask": bench_concave_hole_pack("BITMASK"),
        "v13_tapered_strip_trim_strip": bench_tapered_strip_straighten("TRIM_STRIP"),
        "v13_unbalanced_udim_auto_spill": bench_unbalanced_udim_80_20({"udim_auto_spill": True}),
    }

    for k, v in report.items():
        if k == "blender_version":
            continue
        print(f"V13_BENCH {k} | {json.dumps(v, sort_keys=True)}")

    out_path = os.path.join(tempfile.gettempdir(), "intelligent_uv_benchmark_v13.json")
    with open(out_path, "w", encoding="utf-8") as fh:
        json.dump(report, fh, indent=2)
    print(f"BENCHMARK_V13_OK | json={out_path}")


if __name__ == "__main__":
    main()
