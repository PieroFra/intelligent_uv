# -*- coding: utf-8 -*-
"""v1.2.0 REAL-WORLD STRESS TEST â€” 24 messy production workflows.

Adversarial harness over the v1.2.0 sources. Nothing in the add-on is
modified: every probe builds disposable objects in the running scene and
drives the real code paths headless (api.run_pipeline, the Run operator,
checker, stretch map, orientation, distortion, relief cuts, UDIM, SLIM).

Run:
  "C:\\Program Files\\Blender Foundation\\Blender 5.2\\blender.exe" ^
      --factory-startup --background ^
      --python tests\\test_real_world_stress_v120.py

Subset while iterating (env var, name fragment):
  set IUV_STRESS_FILTER=pinned

Output contract: one `CHECK <name> PASS <detail>` / `CHECK <name> FAIL` line
per probe, a FAILURE SUMMARY block with the first line of every failure, and
the project verdict line `RISULTATO passati=X falliti=Y totale=N`.
"""

import importlib
import math
import os
import sys
import traceback

import bpy
from mathutils import Vector

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PACKAGE = os.path.basename(ROOT)
sys.path.insert(0, os.path.dirname(ROOT))


def module(name):
    return importlib.import_module(PACKAGE + "." + name)


# =============================================================================
# Scene helpers
# =============================================================================

def _purge_scene():
    """Empty scene: no objects, no orphan meshes/materials/checker images."""
    try:
        run_cls = module("operators.run").IntelligentUV_OT_Run
        run_cls._busy = False
        run_cls._timer = None
        run_cls._state = None
    except Exception:
        pass

    try:
        if bpy.context.mode != 'OBJECT':
            bpy.ops.object.mode_set(mode='OBJECT')
    except Exception:
        pass

    for obj in list(bpy.data.objects):
        try:
            bpy.data.objects.remove(obj, do_unlink=True)
        except Exception:
            pass
    for mesh in list(bpy.data.meshes):
        try:
            bpy.data.meshes.remove(mesh)
        except Exception:
            pass
    for mat in list(bpy.data.materials):
        try:
            bpy.data.materials.remove(mat)
        except Exception:
            pass
    for img in list(bpy.data.images):
        if img.name.startswith("IUV_CheckerImg_"):
            try:
                bpy.data.images.remove(img)
            except Exception:
                pass
    for coll in list(bpy.data.collections):
        try:
            if coll.users == 0:
                bpy.data.collections.remove(coll)
        except Exception:
            pass


def _remove(obj):
    mesh = getattr(obj, "data", None)
    try:
        if obj is not None:
            bpy.data.objects.remove(obj, do_unlink=True)
    except Exception:
        pass
    try:
        if mesh is not None and getattr(mesh, "users", 1) == 0:
            bpy.data.meshes.remove(mesh)
    except Exception:
        pass


def _activate(obj):
    view_layer = bpy.context.view_layer
    for other in list(bpy.context.selected_objects):
        try:
            other.select_set(False)
        except Exception:
            pass
    try:
        view_layer.objects.active = obj
        obj.select_set(True)
    except Exception:
        pass


def _mesh_object(name, verts, faces, edges=None):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(
        [tuple(float(c) for c in v) for v in verts],
        [tuple(int(i) for i in e) for e in (edges or [])],
        [tuple(int(i) for i in f) for f in faces],
    )
    mesh.validate(verbose=False)
    mesh.update()
    obj = bpy.data.objects.new(name + "Obj", mesh)
    bpy.context.collection.objects.link(obj)
    return obj


def _grid(n=3, span=2.0, origin=(0.0, 0.0, 0.0), name="IUVStress_Grid"):
    """n x n quad sheet in XY, CCW seen from +Z, no UV layer."""
    ox, oy, oz = origin
    verts = []
    for i in range(n + 1):
        for j in range(n + 1):
            verts.append((
                ox - span / 2.0 + span * i / n,
                oy - span / 2.0 + span * j / n,
                oz,
            ))
    faces = []
    for i in range(n):
        for j in range(n):
            v00 = i * (n + 1) + j
            v10 = (i + 1) * (n + 1) + j
            v11 = (i + 1) * (n + 1) + j + 1
            v01 = i * (n + 1) + j + 1
            faces.append((v00, v10, v11, v01))
    return _mesh_object(name, verts, faces)


def _cube(size=2.0, location=(0.0, 0.0, 0.0), name=None):
    bpy.ops.mesh.primitive_cube_add(size=size, location=location)
    obj = bpy.context.object
    assert obj is not None and obj.type == 'MESH'
    if name:
        obj.name = name
        obj.data.name = name + "Mesh"
    return obj


def _sphere(location=(0.0, 0.0, 0.0), segments=32, rings=16):
    bpy.ops.mesh.primitive_uv_sphere_add(
        segments=segments, ring_count=rings, location=location)
    obj = bpy.context.object
    assert obj is not None and obj.type == 'MESH'
    return obj


def _torus(location=(0.0, 0.0, 0.0)):
    bpy.ops.mesh.primitive_torus_add(
        major_segments=24, minor_segments=12, location=location)
    obj = bpy.context.object
    assert obj is not None and obj.type == 'MESH'
    return obj


def _empty(name="IUVStress_Empty"):
    obj = bpy.data.objects.new(name, None)
    bpy.context.collection.objects.link(obj)
    return obj


def _camera(name="IUVStress_Cam"):
    data = bpy.data.cameras.new(name + "Data")
    obj = bpy.data.objects.new(name, data)
    bpy.context.collection.objects.link(obj)
    return obj


def _material(name):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    return mat


# =============================================================================
# UV helpers
# =============================================================================

def _flat_uv_layer(mesh, name="SmartUV"):
    """UVs equal to the object-space (x, y) of each loop."""
    layer = mesh.uv_layers.new(name=name)
    for li in range(len(mesh.loops)):
        co = mesh.vertices[mesh.loops[li].vertex_index].co
        layer.data[li].uv = (float(co.x), float(co.y))
    return layer


def _uv_layer(mesh, name="SmartUV"):
    layer = mesh.uv_layers.get(name)
    assert layer is not None, "UV layer %r missing (have %r)" % (
        name, [l.name for l in mesh.uv_layers])
    return layer


def _uv_snapshot(mesh, name="SmartUV"):
    layer = mesh.uv_layers.get(name)
    if layer is None:
        return None
    return [(float(d.uv[0]), float(d.uv[1])) for d in layer.data]


def _uv_delta(a, b):
    if a is None or b is None or len(a) != len(b):
        return float("inf")
    return max(
        max(abs(p[0] - q[0]), abs(p[1] - q[1])) for p, q in zip(a, b)
    )


def _pin_snapshot(mesh, name="SmartUV"):
    layer = mesh.uv_layers.get(name)
    if layer is None:
        return {}
    pinned = {}
    for poly in mesh.polygons:
        for li in poly.loop_indices:
            if bool(getattr(layer.data[li], "pin_uv", False)):
                pinned[int(li)] = tuple(float(c) for c in layer.data[li].uv)
    return pinned


def _pin_delta(mesh, snapshot, name="SmartUV"):
    layer = mesh.uv_layers.get(name)
    if layer is None or not snapshot:
        return float("inf")
    worst = 0.0
    for li, before in snapshot.items():
        after = layer.data[li].uv
        worst = max(worst, abs(float(after[0]) - before[0]),
                    abs(float(after[1]) - before[1]))
    return worst


def _uv_area(mesh, name="SmartUV"):
    layer = mesh.uv_layers.get(name)
    if layer is None:
        return 0.0
    total = 0.0
    for poly in mesh.polygons:
        pts = [tuple(layer.data[li].uv) for li in poly.loop_indices]
        area2 = 0.0
        for i in range(len(pts)):
            x1, y1 = pts[i]
            x2, y2 = pts[(i + 1) % len(pts)]
            area2 += x1 * y2 - x2 * y1
        total += abs(area2) * 0.5
    return total


def _uv_tiles(mesh, name="SmartUV"):
    """Set of (tile_u, tile_v) plus a hard range/NaN verdict."""
    layer = _uv_layer(mesh, name)
    tiles = set()
    for d in layer.data:
        u, v = float(d.uv[0]), float(d.uv[1])
        if not (math.isfinite(u) and math.isfinite(v)):
            return tiles, "non-finite UV (%r, %r)" % (u, v)
        if u < -1e-6 or v < -1e-6:
            return tiles, "UV outside the positive tile range (%r, %r)" % (u, v)
        tu, tv = int(math.floor(u)), int(math.floor(v))
        if tu > 9 or tv > 9:
            return tiles, "UV beyond 10x10 tiles (%r, %r)" % (u, v)
        tiles.add((tu, tv))
    return tiles, ""


# =============================================================================
# Settings / pipeline helpers
# =============================================================================

def _settings(**overrides):
    """SimpleNamespace from api.default_settings() with production defaults."""
    settings = module("api").default_settings()
    for key, value in overrides.items():
        setattr(settings, key, value)
    return settings


def _run(obj, settings=None, **overrides):
    """Runs api.run_pipeline and keeps the emitted log on the result."""
    api = module("api")
    if settings is None:
        settings = _settings(**overrides)
    log = []

    def _report(level, message):
        if message:
            log.append("%s: %s" % (level, message))

    result = api.run_pipeline(obj, settings=settings, report=_report)
    result["_log"] = log
    return result


def _scene_settings(**overrides):
    """Resets the registered PropertyGroup to the values this suite relies on."""
    settings = bpy.context.scene.intelligent_uv_settings
    settings.process_selected = False
    settings.run_preflight = True
    settings.stop_on_blockers = True
    settings.normalize_texel_density = True
    settings.orient_islands = True
    settings.orient_mode = 'MIN_AREA'
    settings.pack_rotation_mode = 'ANY'
    settings.respect_pinned_uvs = True
    settings.unwrap_method = 'AUTO'
    settings.unwrap_no_flip = True
    settings.slim_iterations = 10
    settings.use_subsurf_data = False
    settings.uv_layer_mode = 'IN_PLACE'
    settings.uv_layer_name = "SmartUV"
    settings.backup_uv_layer = True
    settings.use_udim = False
    settings.texture_sets = False
    settings.recovery_rounds = 2
    settings.distortion_relief_cuts = True
    settings.recover_failed_islands = True
    settings.dry_run = False
    settings.checker_pattern = 'COLOR_GRID'
    settings.texture_resolution_mode = '2K'
    for key, value in overrides.items():
        setattr(settings, key, value)
    return settings


def _assert_ok(result, label):
    assert result is not None, "%s: no result" % label
    assert result.get("ok") is True, (
        "%s: pipeline returned ok=False\n  errors=%r\n  warnings=%r\n  log_tail=%r"
        % (label, result.get("errors"), result.get("warnings")[-6:],
           (result.get("_log") or [])[-12:])
    )


CRASH_MARKERS = (
    "Traceback",
    "ZeroDivisionError",
    "division by zero",
    "IndexError",
    "AttributeError",
    "KeyError",
    "TypeError",
    "ValueError",
    "RuntimeError",
    "ReferenceError",
    "RecursionError",
    "overflow",
    "cannot convert float NaN",
    "NaN",
    "Inf",
)


def _assert_no_crash_errors(result, label):
    errors = [str(e) for e in (result.get("errors") or [])]
    for text in errors:
        for marker in CRASH_MARKERS:
            assert marker not in text, (
                "%s: internal exception leaked into the result: %r" % (label, text)
            )


def _assert_finite_uvs(mesh, name="SmartUV", label=""):
    layer = _uv_layer(mesh, name)
    bad = []
    for i, data in enumerate(layer.data):
        u, v = float(data.uv[0]), float(data.uv[1])
        if not (math.isfinite(u) and math.isfinite(v)):
            bad.append((i, u, v))
            if len(bad) >= 5:
                break
    assert not bad, "%s: non-finite UV loops in %r: %r" % (label, name, bad)
    return len(layer.data)


def _finite_numbers(node, path="result", out=None):
    """Collects every non-finite float found in a nested dict/list structure."""
    if out is None:
        out = []
    if isinstance(node, dict):
        for key, value in node.items():
            if isinstance(key, str) and key.startswith("_"):
                continue
            _finite_numbers(value, "%s.%s" % (path, key), out)
    elif isinstance(node, (list, tuple)):
        for i, value in enumerate(node[:64]):
            _finite_numbers(value, "%s[%d]" % (path, i), out)
    elif isinstance(node, float):
        if not math.isfinite(node):
            out.append((path, node))
    return out


def _assert_finite_result(result, label):
    bad = _finite_numbers({
        "fill": result.get("fill"),
        "distortion": result.get("distortion"),
        "overlaps": result.get("overlaps"),
    })
    assert not bad, "%s: non-finite metric(s) %r" % (label, bad)


def _distortion_after(obj, name="SmartUV"):
    """Independent flipped-face measurement on the final layer."""
    distortion = module("distortion")
    layer = obj.data.uv_layers.get(name)
    if layer is None:
        return None
    return distortion.detect_flipped_faces(obj.data, layer)


def _checker_cleanup():
    for mat in list(bpy.data.materials):
        if mat.name.startswith("IUV_Checker_"):
            bpy.data.materials.remove(mat)
    for img in list(bpy.data.images):
        if img.name.startswith("IUV_CheckerImg_"):
            bpy.data.images.remove(img)


def _material_names(mesh):
    return [mat.name if mat is not None else None for mat in mesh.materials]


def _material_indices(mesh):
    return [int(poly.material_index) for poly in mesh.polygons]


def _checker_leftovers():
    """Checker datablocks still alive, with their user counts."""
    mats = [
        (m.name, int(m.users)) for m in bpy.data.materials
        if m.name.startswith("IUV_Checker_")
    ]
    imgs = [
        (i.name, int(i.users)) for i in bpy.data.images
        if i.name.startswith("IUV_CheckerImg_")
    ]
    return mats, imgs


# =============================================================================
# Messy production meshes
# =============================================================================

def _junk_mesh():
    """
    Everything a messy production mesh brings at once:

    - a 2x2 open sheet (boundary edges)
    - a closed cube with two triangular fins on shared edges (edges used by
      3 faces: non-manifold)
    - a floating internal quad inside the cube (internal face)
    - a T-junction: a vertex sits in the middle of a neighbouring edge
    - loose vertices and a loose edge (no face)
    """
    verts = []
    faces = []

    # Open 2x2 sheet at z=0, verts 0..8.
    for i in range(3):
        for j in range(3):
            verts.append((float(i), float(j), 0.0))
    faces.extend([
        (0, 3, 4, 1), (1, 4, 5, 2), (3, 6, 7, 4), (4, 7, 8, 5),
    ])

    # Cube from (4,0,0) to (5,1,1), verts 9..16.
    verts.extend([
        (4.0, 0.0, 0.0), (5.0, 0.0, 0.0), (5.0, 1.0, 0.0), (4.0, 1.0, 0.0),
        (4.0, 0.0, 1.0), (5.0, 0.0, 1.0), (5.0, 1.0, 1.0), (4.0, 1.0, 1.0),
    ])
    faces.extend([
        (9, 10, 11, 12), (13, 16, 15, 14), (9, 10, 14, 13),
        (10, 11, 15, 14), (11, 12, 16, 15), (12, 9, 13, 16),
    ])

    # Two fins sharing existing cube edges -> non-manifold (3 faces per edge).
    verts.extend([(4.5, -0.6, 0.5), (5.6, 0.5, 0.5)])
    faces.extend([(9, 10, 17), (10, 11, 18)])

    # Internal floating quad inside the cube.
    verts.extend([
        (4.2, 0.2, 0.4), (4.8, 0.2, 0.4), (4.8, 0.8, 0.4), (4.2, 0.8, 0.4),
    ])
    faces.append((19, 20, 21, 22))

    # T-junction strip: vertex 27 lies on the interior of edge 23-24.
    verts.extend([
        (8.0, 0.0, 0.0), (10.0, 0.0, 0.0), (10.0, 2.0, 0.0), (8.0, 2.0, 0.0),
        (9.0, 0.0, 0.0), (9.0, -1.0, 0.0), (8.0, -1.0, 0.0),
    ])
    faces.extend([(23, 24, 25, 26), (23, 27, 28, 29)])

    # Loose vertices 30, 31 and loose edge 31-32.
    verts.extend([(20.0, 20.0, 20.0), (21.0, 20.0, 20.0), (22.0, 20.0, 20.0)])

    return _mesh_object("IUVStress_Junk", verts, faces, edges=[(31, 32)])


def _degenerate_mesh():
    """Zero-area tris, coincident verts, a 12-gon and a collapsed quad."""
    verts = []
    faces = []

    # 1. Collinear triangle (zero area), verts 0..2.
    verts.extend([(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (2.0, 0.0, 0.0)])
    faces.append((0, 1, 2))

    # 2. Triangle with two coincident vertices, verts 3..5.
    verts.extend([(4.0, 0.0, 0.0), (4.0, 0.0, 0.0), (4.0, 1.0, 0.0)])
    faces.append((3, 4, 5))

    # 3. Twelve-sided ngon, verts 6..17.
    count = 12
    for i in range(count):
        angle = 2.0 * math.pi * i / count
        verts.append((10.0 + math.cos(angle), math.sin(angle), 0.0))
    faces.append(tuple(range(6, 6 + count)))

    # 4. Quad with a collapsed edge (two coincident corners), verts 18..21.
    verts.extend([(20.0, 0.0, 0.0), (21.0, 0.0, 0.0),
                  (21.0, 0.0, 0.0), (20.0, 1.0, 0.0)])
    faces.append((18, 19, 20, 21))

    # 5. One valid quad so the mesh is not entirely degenerate, verts 22..25.
    verts.extend([(24.0, 0.0, 0.0), (25.0, 0.0, 0.0),
                  (25.0, 1.0, 0.0), (24.0, 1.0, 0.0)])
    faces.append((22, 23, 24, 25))

    return _mesh_object("IUVStress_Degenerate", verts, faces)


def _zero_area_mesh():
    """A mesh whose every face has exactly zero area."""
    verts = [
        (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (2.0, 0.0, 0.0),
        (4.0, 0.0, 0.0), (4.0, 0.0, 0.0), (4.0, 1.0, 0.0),
    ]
    return _mesh_object(
        "IUVStress_ZeroArea", verts, [(0, 1, 2), (3, 4, 5)]
    )


def _micro_mesh():
    """Two quads at 1e-4 scale: the smallest asset anyone actually unwraps."""
    size = 1.0e-4
    verts = [
        (0.0, 0.0, 0.0), (size, 0.0, 0.0), (size, size, 0.0), (0.0, size, 0.0),
        (2.0 * size, 0.0, 0.0), (3.0 * size, 0.0, 0.0),
        (3.0 * size, size, 0.0), (2.0 * size, size, 0.0),
    ]
    return _mesh_object(
        "IUVStress_Micro", verts, [(0, 1, 2, 3), (4, 5, 6, 7)]
    )


def _multi_material_asset():
    """
    Five architectural panels, five slots with slot 2 deliberately empty,
    per-face material_index 0..4.
    """
    verts = []
    faces = []
    for panel in range(5):
        x = panel * 3.0
        base = panel * 4
        verts.extend([
            (x, 0.0, 0.0), (x + 2.0, 0.0, 0.0),
            (x + 2.0, 0.0, 2.0), (x, 0.0, 2.0),
        ])
        faces.append((base, base + 1, base + 2, base + 3))

    obj = _mesh_object("IUVStress_Arch", verts, faces)
    mesh = obj.data
    mesh.materials.append(_material("IUVStress_Mat_A"))
    mesh.materials.append(_material("IUVStress_Mat_B"))
    mesh.materials.append(None)
    mesh.materials.append(_material("IUVStress_Mat_D"))
    mesh.materials.append(_material("IUVStress_Mat_E"))
    for i, poly in enumerate(mesh.polygons):
        poly.material_index = i
    return obj


def _two_island_mesh(name="IUVStress_TwoIslands"):
    """Two disjoint 1x1 quads: island A at x in [0,1], island B at x in [3,4]."""
    verts = [
        (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 1.0, 0.0), (0.0, 1.0, 0.0),
        (3.0, 0.0, 0.0), (4.0, 0.0, 0.0), (4.0, 1.0, 0.0), (3.0, 1.0, 0.0),
    ]
    return _mesh_object(name, verts, [(0, 1, 2, 3), (4, 5, 6, 7)])


def _folded_grid():
    """
    3x3 grid whose pre-existing UVs are deliberately ruined: the left column
    is mirrored in U (folded faces) and the rest is stacked on one square
    (self-overlap inside the island).
    """
    obj = _grid(n=3, span=3.0, origin=(1.5, 1.5, 0.0), name="IUVStress_Folded")
    mesh = obj.data
    layer = _flat_uv_layer(mesh, name="SmartUV")
    for poly in mesh.polygons:
        for li in poly.loop_indices:
            u, v = layer.data[li].uv
            if poly.index in (0, 1, 2):
                layer.data[li].uv = (-float(u), float(v))
            elif poly.index >= 3:
                layer.data[li].uv = (0.1 + 0.3 * (float(u) % 1.0),
                                     0.1 + 0.3 * (float(v) % 1.0))
    return obj


def _udim_row(count=12):
    """`count` disconnected 1x1 quads in a row: one island each."""
    verts = []
    faces = []
    for i in range(count):
        base = i * 4
        x = float(i) * 2.0
        verts.extend([
            (x, 0.0, 0.0), (x + 1.0, 0.0, 0.0),
            (x + 1.0, 1.0, 0.0), (x, 1.0, 0.0),
        ])
        faces.append((base, base + 1, base + 2, base + 3))
    return _mesh_object("IUVStress_UDIM", verts, faces)


# === SPLIT MARKER ===


import time
import bmesh


def _check_finite_uvs(obj, label=""):
    uv_layer = obj.data.uv_layers.active
    assert uv_layer is not None, f"{label}: no active UV layer"
    for li, d in enumerate(uv_layer.data):
        u, v = d.uv.x, d.uv.y
        assert math.isfinite(u) and math.isfinite(v), (
            f"{label}: non-finite UV at loop {li}: ({u}, {v})"
        )


def _measure_uv_stats(obj):
    uv_layer = obj.data.uv_layers.active
    if uv_layer is None:
        return {"avg_dist": 999.0, "max_dist": 999.0, "density_dev": 999.0, "flipped": -1, "coverage": 0.0, "islands": 0}
    ma_mod = module("mesh_analysis")
    dist_mod = module("distortion")
    analysis = ma_mod.MeshAnalyzer.analyze(obj.data)
    res = dist_mod.DistortionAnalyzer.analyze(obj.data, uv_layer, analysis)
    total_uv_area = _uv_area(obj.data, name=uv_layer.name)
    bm = bmesh.new()
    bm.from_mesh(obj.data)
    bm.faces.ensure_lookup_table()
    visited = set()
    islands = 0
    for f in bm.faces:
        if f.index in visited:
            continue
        islands += 1
        stack = [f]
        visited.add(f.index)
        while stack:
            cur = stack.pop()
            for e in cur.edges:
                if e.seam:
                    continue
                for nf in e.link_faces:
                    if nf.index not in visited:
                        visited.add(nf.index)
                        stack.append(nf)
    bm.free()
    return {
        "avg_dist": float(getattr(res, "angle_error_mean", 0.0)),
        "max_dist": float(getattr(res, "angle_error_max", 0.0)),
        "density_dev": float(getattr(res, "density_deviation", 0.0)) * 100.0,
        "flipped": int(getattr(res, "flipped_faces", 0)),
        "coverage": min(1.0, total_uv_area) * 100.0,
        "islands": islands,
    }


def _ensure_registered():
    addon = importlib.import_module(PACKAGE)
    try:
        addon.register()
    except Exception:
        pass
    return addon


def test_01_non_manifold_junk():
    _purge_scene()
    chk = module("checker")
    obj = _junk_mesh()
    _activate(obj)
    for method in ("AUTO", "ANGLE_BASED", "MINIMUM_STRETCH"):
        out = _run(
            obj, unwrap_method=method, unwrap_no_flip=True,
            slim_iterations=5, stop_on_blockers=False,
        )
        assert out is not None and out.get("ok"), f"non_manifold_{method} failed: {out}"
        _check_finite_uvs(obj, f"non_manifold_{method}")
    chk.toggle_checker([obj], pattern="COLOR_GRID")
    chk.toggle_checker([obj], pattern="COLOR_GRID")
    chk.toggle_stretch_overlay([obj])
    chk.toggle_stretch_overlay([obj])
    return "OK (3 solvers + checker/stretch on non-manifold+loose)"


def test_02_negative_and_extreme_scale():
    _purge_scene()
    obj = _grid(n=4, span=2.0, origin=(0, 0, 0), name="IUVStress_NegScale")
    obj.scale = (-1.0, 1.0, 1.0)
    bpy.context.view_layer.update()
    _activate(obj)
    _run(obj, orient_mode="WORLD_Z_UP", unwrap_method="MINIMUM_STRETCH", stop_on_blockers=False)
    _check_finite_uvs(obj, "neg_scale")
    st_neg = _measure_uv_stats(obj)

    obj2 = _grid(n=4, span=2.0, origin=(5, 0, 0), name="IUVStress_ExtremeScale")
    obj2.scale = (0.01, 5.0, 20.0)
    bpy.context.view_layer.update()
    _activate(obj2)
    _run(obj2, orient_mode="WORLD_Z_UP", unwrap_method="MINIMUM_STRETCH", stop_on_blockers=False)
    _check_finite_uvs(obj2, "extreme_scale")
    return f"neg_flipped={st_neg['flipped']} neg_dist={st_neg['avg_dist']:.3f}"


def test_03_degenerate_zero_area_micro():
    _purge_scene()
    for builder, tag in (
        (_degenerate_mesh, "degenerate"),
        (_zero_area_mesh, "zero_area"),
        (_micro_mesh, "micro"),
    ):
        obj = builder()
        _activate(obj)
        _run(obj, unwrap_method="MINIMUM_STRETCH", orient_mode="WORLD_Z_UP", stop_on_blockers=False)
        _check_finite_uvs(obj, tag)
    return "OK (degenerate + zero_area + 1e-4 micro)"


def test_04_multi_material_linked_duplicate_checker():
    _purge_scene()
    chk = module("checker")
    obj1 = _multi_material_asset()
    obj2 = bpy.data.objects.new("IUVStress_Arch_Linked", obj1.data)
    bpy.context.scene.collection.objects.link(obj2)
    orig_slots = [m.name if m else None for m in obj1.data.materials]
    orig_idx = [p.material_index for p in obj1.data.polygons]

    chk.toggle_checker([obj1, obj2], pattern="UV_GRID")
    assert any(m and m.name.startswith("IUV_Checker") for m in obj1.data.materials), "Checker not applied"
    chk.toggle_checker([obj1, obj2], pattern="UV_GRID")
    restored_slots = [m.name if m else None for m in obj1.data.materials]
    restored_idx = [p.material_index for p in obj1.data.polygons]
    assert restored_slots == orig_slots, f"Slots mismatch: {restored_slots} vs {orig_slots}"
    assert restored_idx == orig_idx, f"Poly mat_index mismatch: {restored_idx} vs {orig_idx}"
    return "OK (5 slots incl None + linked dup restored exactly)"


def test_05_eight_uv_layers_cap():
    _purge_scene()
    obj = _cube(size=2.0)
    while len(obj.data.uv_layers) < 8:
        obj.data.uv_layers.new(name=f"UV_{len(obj.data.uv_layers)}")
    assert len(obj.data.uv_layers) == 8
    _run(obj, uv_layer_mode="CREATE_NEW", uv_layer_name="IUV_Overflow")
    assert len(obj.data.uv_layers) <= 8
    _check_finite_uvs(obj, "8_uv_cap")
    return f"OK (layers={len(obj.data.uv_layers)})"


def test_06_pinned_uvs_and_pack_rotation():
    _purge_scene()
    obj = _two_island_mesh()
    _activate(obj)
    uv = obj.data.uv_layers.new(name="PinMap")
    obj.data.uv_layers.active = uv
    pin_coords = [(0.11, 0.12), (0.31, 0.12), (0.31, 0.32), (0.11, 0.32)]
    for i, (u, v) in enumerate(pin_coords):
        uv.data[i].uv = (u, v)
        uv.data[i].pin_uv = True
    for i in range(4, 8):
        uv.data[i].uv = (0.6, 0.6)
        uv.data[i].pin_uv = False
    snap = _pin_snapshot(obj.data, name="PinMap")

    for rot in ("ANY", "CARDINAL", "AXIS_ALIGNED", "NONE"):
        _run(
            obj,
            respect_pinned_uvs=True,
            pack_rotation_mode=rot,
            uv_layer_mode="IN_PLACE",
            uv_layer_name="PinMap",
            preserve_existing_seams=True,
        )
        _check_finite_uvs(obj, f"pin_{rot}")
    delta = _pin_delta(obj.data, snap, name="PinMap")
    assert all(obj.data.uv_layers.active.data[i].pin_uv for i in range(4)), "pin_uv flags lost!"
    assert delta < 1e-4, f"Pinned UVs moved by {delta:.6f} despite respect_pinned_uvs=True!"
    return f"OK (4 pack_rotation modes, pin_delta={delta:.2e})"


def test_07_flipped_uv_detection_and_repair():
    _purge_scene()
    obj = _folded_grid()
    _activate(obj)
    uv = obj.data.uv_layers.active
    # Mirror half the polygons directly in UV space to guarantee flipped faces
    for poly in obj.data.polygons:
        if poly.index % 2 == 0:
            for li in poly.loop_indices:
                u, v = uv.data[li].uv
                uv.data[li].uv = (1.0 - u, v)
    before = _measure_uv_stats(obj)
    assert before["flipped"] > 0, f"Expected flipped faces before repair, got {before}"
    _run(obj, unwrap_method="MINIMUM_STRETCH", unwrap_no_flip=True, uv_layer_mode="IN_PLACE", uv_layer_name=uv.name)
    after = _measure_uv_stats(obj)
    assert after["flipped"] == 0, f"Flipped faces remain after pipeline: {after}"
    return f"flipped {before['flipped']} -> {after['flipped']}, angle_err {before['avg_dist']:.2f} -> {after['avg_dist']:.2f}"


def test_08_multi_object_batch_with_non_mesh():
    _purge_scene()
    chk = module("checker")
    m1 = _cube(size=0.1, location=(0, 0, 0))
    m2 = _sphere(location=(3, 0, 0))
    bpy.ops.mesh.primitive_cylinder_add(radius=5.0, depth=15.0, location=(15, 0, 0))
    m3 = bpy.context.object
    cam = _camera()
    emp = _empty()

    for m in (m1, m2, m3):
        _run(m, unwrap_method="AUTO", normalize_texel_density=True)
        _check_finite_uvs(m, m.name)
    chk.toggle_checker([m1, m2, m3, cam, emp], pattern="COLOR_GRID")
    chk.toggle_checker([m1, m2, m3, cam, emp], pattern="COLOR_GRID")
    chk.toggle_stretch_overlay([m1, m2, m3, cam, emp])
    chk.toggle_stretch_overlay([m1, m2, m3, cam, emp])
    return "OK (0.1m + 2m + 15m + Camera + Empty)"


def test_09_subsurf_slim_organic():
    _purge_scene()
    obj = _torus()
    mod = obj.modifiers.new(name="Subsurf", type="SUBSURF")
    mod.levels = 1
    _activate(obj)
    _run(obj, unwrap_method="MINIMUM_STRETCH", use_subsurf_data=True, slim_iterations=10, unwrap_no_flip=True)
    _check_finite_uvs(obj, "subsurf_slim")
    st = _measure_uv_stats(obj)
    return f"dist={st['avg_dist']:.3f} max={st['max_dist']:.3f} flipped={st['flipped']}"


def test_10_udim_single_and_multi_material():
    _purge_scene()
    obj = _udim_row(count=12)
    _activate(obj)
    _run(obj, use_udim=True, udim_tiles=2)
    _check_finite_uvs(obj, "udim_single")

    obj_m = _multi_material_asset()
    _activate(obj_m)
    _run(obj_m, use_udim=True, udim_mode="PER_MATERIAL")
    _check_finite_uvs(obj_m, "udim_multi_mat")
    return "OK (single-mat 2 tiles + multi-mat UDIM)"


def test_11_start_from_edit_mode_partial_selection():
    _purge_scene()
    obj = _cube(size=2.0)
    _activate(obj)
    bpy.ops.object.mode_set(mode="EDIT")
    bpy.ops.mesh.select_all(action="DESELECT")
    bm = bmesh.from_edit_mesh(obj.data)
    bm.faces.ensure_lookup_table()
    bm.faces[0].select = True
    bmesh.update_edit_mesh(obj.data)

    _run(obj, unwrap_method="MINIMUM_STRETCH")
    _check_finite_uvs(obj, "edit_mode_start")
    return f"OK (end_mode={obj.mode})"


def test_12_checker_stretch_external_delete():
    _purge_scene()
    chk = module("checker")
    obj = _multi_material_asset()
    orig_slots = [m.name if m else None for m in obj.data.materials]
    orig_idx = [p.material_index for p in obj.data.polygons]

    chk.toggle_checker([obj], pattern="COLOR_GRID")
    chk.toggle_stretch_overlay([obj])
    for m in list(bpy.data.materials):
        if m.name.startswith("IUV_Checker"):
            bpy.data.materials.remove(m)
    chk.toggle_checker([obj], pattern="COLOR_GRID")
    chk.toggle_stretch_overlay([obj])
    restored_slots = [m.name if m else None for m in obj.data.materials]
    restored_idx = [p.material_index for p in obj.data.polygons]
    assert restored_slots == orig_slots, f"After external delete slots={restored_slots} vs {orig_slots}"
    assert restored_idx == orig_idx, f"After external delete idx={restored_idx} vs {orig_idx}"
    return "OK (survived external checker mat delete + concurrent stretch)"


def test_13_v121_bug_hunt_regressions():
    """Verifies all v1.2.1 production bug-hunt fixes."""
    _purge_scene()
    chk = module("checker")
    ori = module("orientation")
    # 1. OBJECT-linked material slot + extra slot pop + fake_user preservation
    obj = _cube(size=2.0)
    m_mesh = _material("IUV_MeshMat")
    m_obj = _material("IUV_ObjMat")
    obj.data.materials.append(m_mesh)
    obj.material_slots[0].link = 'OBJECT'
    obj.material_slots[0].material = m_obj
    assert m_mesh.use_fake_user is False and m_obj.use_fake_user is False
    chk.enable_checker(obj, pattern="COLOR_GRID")
    assert m_mesh.use_fake_user is True and m_obj.use_fake_user is True
    # Add an extra slot while checker is active to test materials.pop(index=-1)
    obj.data.materials.append(_material("IUV_ExtraTemp"))
    chk.disable_checker(obj)
    assert len(obj.data.materials) == 1 and obj.data.materials[0] == m_mesh
    assert obj.material_slots[0].material == m_obj
    assert m_mesh.use_fake_user is False and m_obj.use_fake_user is False

    # 2. Stretch Map preserves previous active_color AND works in Edit Mode
    prev_attr = obj.data.color_attributes.new("UserCol", "BYTE_COLOR", "CORNER")
    obj.data.color_attributes.active_color = prev_attr
    _activate(obj)
    bpy.ops.object.mode_set(mode="EDIT")
    enabled, cnt = chk.toggle_stretch_overlay([obj])
    assert enabled and cnt == 1 and obj.mode == "EDIT"
    enabled2, cnt2 = chk.toggle_stretch_overlay([obj])
    assert (not enabled2) and cnt2 == 1 and obj.mode == "EDIT"
    bpy.ops.object.mode_set(mode="OBJECT")
    assert obj.data.color_attributes.active_color is not None
    assert obj.data.color_attributes.active_color.name == "UserCol"

    # 3. world_up_angle returns finite 0.0 on NaN UV input
    uv = obj.data.uv_layers.active
    uv.data[0].uv = (float("nan"), 0.0)
    ang = ori.world_up_angle(obj.data, uv, [0], obj.matrix_world)
    assert math.isfinite(ang)
    return "OK (OBJECT slots, pop, fake_user, active_color+EditMode, NaN world_up)"


def run_benchmark_before_after():
    """Quantitative BEFORE (Blender Smart UV Project) vs AFTER (IUV v1.2.x)."""
    print("\n=== BENCHMARK BEFORE (Blender Smart UV Project) vs AFTER (IUV v1.2.x) ===")
    print(f"{'Scene':<24} | {'Mode':<10} | {'Time(ms)':>8} | {'AvgDist':>7} | {'MaxDist':>7} | {'Flip':>4} | {'Cov%':>5} | {'Isl':>3}")
    print("-" * 88)

    def _bench_case(name, builder, iuv_kwargs):
        _purge_scene()
        obj_b = builder()
        _activate(obj_b)
        t0 = time.perf_counter()
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_all(action="SELECT")
        bpy.ops.uv.smart_project(angle_limit=math.radians(66.0), island_margin=0.02)
        bpy.ops.object.mode_set(mode="OBJECT")
        dt_b = (time.perf_counter() - t0) * 1000.0
        st_b = _measure_uv_stats(obj_b)
        print(
            f"{name:<24} | {'BEFORE':<10} | {dt_b:8.1f} | {st_b['avg_dist']:7.3f} | "
            f"{st_b['max_dist']:7.3f} | {st_b['flipped']:4d} | {st_b['coverage']:5.1f} | {st_b['islands']:3d}"
        )

        _purge_scene()
        obj_a = builder()
        _activate(obj_a)
        t0 = time.perf_counter()
        _run(obj_a, **iuv_kwargs)
        dt_a = (time.perf_counter() - t0) * 1000.0
        st_a = _measure_uv_stats(obj_a)
        print(
            f"{name:<24} | {'AFTER IUV':<10} | {dt_a:8.1f} | {st_a['avg_dist']:7.3f} | "
            f"{st_a['max_dist']:7.3f} | {st_a['flipped']:4d} | {st_a['coverage']:5.1f} | {st_a['islands']:3d}"
        )

    def _organic_torus():
        bpy.ops.mesh.primitive_torus_add(major_segments=48, minor_segments=24)
        return bpy.context.object

    def _bevel_prop():
        obj = _cube(size=2.0)
        mod = obj.modifiers.new("Bevel", "BEVEL")
        mod.width = 0.15
        mod.segments = 3
        bpy.ops.object.modifier_apply(modifier=mod.name)
        return obj

    def _monkey():
        bpy.ops.mesh.primitive_monkey_add(size=2.0)
        return bpy.context.object

    _bench_case("Organic Torus (1152f)", _organic_torus, dict(unwrap_method="MINIMUM_STRETCH", slim_iterations=10, unwrap_no_flip=True))
    _bench_case("Suzanne Head (500f)", _monkey, dict(unwrap_method="MINIMUM_STRETCH", slim_iterations=10, unwrap_no_flip=True))
    _bench_case("Bevelled Prop (HardSurf)", _bevel_prop, dict(unwrap_method="AUTO", orient_mode="WORLD_Z_UP"))
    _bench_case("Arch 5-Mat Wall", _multi_material_asset, dict(unwrap_method="AUTO", orient_mode="WORLD_Z_UP"))


if __name__ == "__main__":
    _ensure_registered()
    tests = [
        test_01_non_manifold_junk,
        test_02_negative_and_extreme_scale,
        test_03_degenerate_zero_area_micro,
        test_04_multi_material_linked_duplicate_checker,
        test_05_eight_uv_layers_cap,
        test_06_pinned_uvs_and_pack_rotation,
        test_07_flipped_uv_detection_and_repair,
        test_08_multi_object_batch_with_non_mesh,
        test_09_subsurf_slim_organic,
        test_10_udim_single_and_multi_material,
        test_11_start_from_edit_mode_partial_selection,
        test_12_checker_stretch_external_delete,
        test_13_v121_bug_hunt_regressions,
    ]
    flt = os.environ.get("IUV_STRESS_FILTER", "").strip().lower()
    passati = 0
    falliti = 0
    failures = []
    for fn in tests:
        if flt and flt not in fn.__name__.lower():
            continue
        try:
            detail = fn()
            print(f"CHECK {fn.__name__} PASS {detail}")
            passati += 1
        except Exception as exc:
            print(f"CHECK {fn.__name__} FAIL {exc!r}")
            traceback.print_exc()
            failures.append((fn.__name__, repr(exc)))
            falliti += 1
    if failures:
        print("\n=== FAILURE SUMMARY ===")
        for n, err in failures:
            print(f"  - {n}: {err}")
    run_benchmark_before_after()
    print(f"\nRISULTATO passati={passati} falliti={falliti} totale={passati + falliti}")
    sys.exit(1 if falliti > 0 else 0)
