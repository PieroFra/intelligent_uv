# -*- coding: utf-8 -*-
"""Headless verification of R4: UDIM for single-material meshes + per-tile packing.

Run via Blender:
    blender --background --factory-startup --python tests/test_udim_single_material.py
"""

import importlib
import math
import os
import sys
import traceback

import bpy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(ROOT))
PACKAGE = os.path.basename(ROOT)


def _addon():
    mod = importlib.import_module(PACKAGE)
    if not hasattr(bpy.types.Scene, "intelligent_uv_settings"):
        mod.register()
    return mod


def _wipe():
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
        if mesh.users == 0:
            try:
                bpy.data.meshes.remove(mesh)
            except Exception:
                pass
    try:
        bpy.context.view_layer.update()
    except Exception:
        pass


def _make_40_island_single_material_mesh(name="Islands40"):
    """Builds 40 disconnected 2-quad rectangular pieces (80 faces, 40 islands)."""
    verts = []
    faces = []
    for i in range(40):
        base = len(verts)
        x0 = float((i % 8) * 3)
        y0 = float((i // 8) * 3)
        w = 0.7 + 0.08 * (i % 5)
        h = 0.8 + 0.06 * (i % 4)
        verts.extend([
            (x0, y0, 0.0),
            (x0 + w, y0, 0.0),
            (x0 + 2.0 * w, y0, 0.0),
            (x0, y0 + h, 0.0),
            (x0 + w, y0 + h, 0.0),
            (x0 + 2.0 * w, y0 + h, 0.0),
        ])
        faces.append([base, base + 1, base + 4, base + 3])
        faces.append([base + 1, base + 2, base + 5, base + 4])

    mesh = bpy.data.meshes.new(name + "_mesh")
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    mat = bpy.data.materials.new(name + "_Mat")
    mesh.materials.append(mat)
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    for item in list(bpy.context.view_layer.objects):
        if item is not None:
            item.select_set(item is obj)
    bpy.context.view_layer.objects.active = obj
    return obj


def _assert_tile_strictly_contained(mesh, uv_name):
    layer = mesh.uv_layers.get(uv_name)
    assert layer is not None
    tiles_seen = set()
    for poly in mesh.polygons:
        pts = [tuple(float(c) for c in layer.data[li].uv) for li in poly.loop_indices]
        min_u = min(p[0] for p in pts)
        max_u = max(p[0] for p in pts)
        min_v = min(p[1] for p in pts)
        max_v = max(p[1] for p in pts)
        tu = int(math.floor(min_u + 1e-6))
        tv = int(math.floor(min_v + 1e-6))
        assert tu >= 0 and tv >= 0, f"Negative tile for face {poly.index}: {pts}"
        assert (
            min_u >= tu - 1e-5 and max_u <= tu + 1.0 + 1e-5
            and min_v >= tv - 1e-5 and max_v <= tv + 1.0 + 1e-5
        ), f"Face {poly.index} straddles tile ({tu}, {tv}): {pts}"
        tiles_seen.add((tu, tv))
    return sorted(tiles_seen)


def test_single_material_40_islands_3_udim_tiles():
    _addon()
    api = importlib.import_module(PACKAGE + ".api")
    _wipe()

    # Single-tile baseline
    obj_base = _make_40_island_single_material_mesh("Baseline40")
    s_base = api.default_settings()
    s_base.use_udim = False
    res_base = api.run_pipeline(obj_base, settings=s_base)
    assert res_base["ok"] is True, res_base["errors"]
    baseline_fill = res_base["fill"]["coverage_per_tile"]

    # 3-tile UDIM run (two runs to verify determinism)
    tile_maps = []
    per_tile_fills = []
    for run_idx in range(2):
        _wipe()
        obj = _make_40_island_single_material_mesh(f"UDIM40_{run_idx}")
        s_udim = api.default_settings()
        s_udim.use_udim = True
        s_udim.udim_max_tiles = 3
        res = api.run_pipeline(obj, settings=s_udim)
        assert res["ok"] is True, res["errors"]
        assert res["overlaps"]["real"] == 0, res["overlaps"]

        fill = res["fill"]
        assert fill is not None
        assert fill["tiles"] == 3, f"Expected 3 UDIM tiles, got {fill['tiles']}"
        assert fill["tiles"] <= s_udim.udim_max_tiles
        assert abs(fill["coverage"] - fill["coverage_per_tile"]) < 1e-9
        assert abs(fill["coverage_sum"] - fill["coverage_per_tile"] * 3) < 1e-6

        tiles = _assert_tile_strictly_contained(obj.data, res["uv_layer"])
        assert tiles == [(0, 0), (1, 0), (2, 0)], f"Expected 1001..1003, got {tiles}"
        assert fill["coverage_sum"] >= baseline_fill * 2.5, (
            f"Total UDIM UV fill {fill['coverage_sum']:.4f} should gain >= 2.5x over "
            f"single-tile baseline {baseline_fill:.4f}"
        )
        assert fill["coverage_per_tile"] >= baseline_fill - 0.05, (
            f"Per-tile fill {fill['coverage_per_tile']:.4f} too low vs baseline {baseline_fill:.4f}"
        )

        # Record per-face tile assignment to check determinism
        layer = obj.data.uv_layers[res["uv_layer"]]
        face_tiles = tuple(
            int(math.floor(layer.data[p.loop_start].uv[0]))
            for p in obj.data.polygons
        )
        tile_maps.append(face_tiles)
        per_tile_fills.append(round(fill["coverage_per_tile"], 4))

    assert tile_maps[0] == tile_maps[1], "UDIM single-material assignment is non-deterministic"
    assert per_tile_fills[0] == per_tile_fills[1], per_tile_fills

    # Without cross-tile texel-density equalization, per-tile fill meets/exceeds baseline
    _wipe()
    obj_free = _make_40_island_single_material_mesh("UDIM40_FreeScale")
    s_free = api.default_settings()
    s_free.use_udim = True
    s_free.udim_max_tiles = 3
    s_free.normalize_texel_density = False
    res_free = api.run_pipeline(obj_free, settings=s_free)
    assert res_free["ok"] is True, res_free["errors"]
    assert res_free["overlaps"]["real"] == 0, res_free["overlaps"]
    assert res_free["fill"]["tiles"] == 3
    _assert_tile_strictly_contained(obj_free.data, res_free["uv_layer"])
    assert res_free["fill"]["coverage_per_tile"] >= baseline_fill - 1e-4, (
        f"Unconstrained per-tile fill {res_free['fill']['coverage_per_tile']:.4f} "
        f"< baseline {baseline_fill:.4f}"
    )


def test_udim_material_mode_and_shelf_fallback():
    _addon()
    udim = importlib.import_module(PACKAGE + ".udim")
    ie = importlib.import_module(PACKAGE + ".island_extraction").IslandExtractor
    mat_mod = importlib.import_module(PACKAGE + ".material_analysis").MaterialAnalyzer
    api = importlib.import_module(PACKAGE + ".api")
    _wipe()

    # Multi-material cube keeps mode == "material"
    bpy.ops.mesh.primitive_cube_add(size=2.0)
    obj = bpy.context.object or bpy.context.view_layer.objects.active
    for i in range(3):
        obj.data.materials.append(bpy.data.materials.new(f"M{i}"))
    for fidx, poly in enumerate(obj.data.polygons):
        poly.material_index = fidx // 2
    uv = obj.data.uv_layers.new(name="SmartUV")
    obj.data.uv_layers.active = uv
    for poly in obj.data.polygons:
        for k, li in enumerate(poly.loop_indices):
            uv.data[li].uv = ((0.1, 0.1), (0.3, 0.1), (0.3, 0.3), (0.1, 0.3))[k]

    ma = mat_mod.analyze(obj)
    ia = ie.analyze(obj, settings=api.default_settings(), material_analysis=ma,
                    region_ids=[p.material_index for p in obj.data.polygons])
    s = api.default_settings()
    s.use_udim = True
    s.udim_max_tiles = 3
    res = udim.apply(obj.data, uv, ia, ma, s, obj=obj, margin_uv=0.005, preserve_scale=True)
    assert res.mode == "material", res.mode
    assert res.tiles == 3
    assert res.tile_numbers() == [1001, 1002, 1003]
    assert sum(res.per_tile_counts.values()) == len(ia.islands)

    # Pure-Python shelf packer fallback works standalone
    _wipe()
    obj40 = _make_40_island_single_material_mesh("ShelfFallback40")
    uv40 = obj40.data.uv_layers.new(name="SmartUV")
    obj40.data.uv_layers.active = uv40
    for poly in obj40.data.polygons:
        for k, li in enumerate(poly.loop_indices):
            uv40.data[li].uv = ((0.0, 0.0), (0.2, 0.0), (0.2, 0.2), (0.0, 0.2))[k]
    ia40 = ie.analyze(obj40, settings=api.default_settings())
    assignments = udim.assign_balanced(ia40, max_tiles=3)
    assert len(set(assignments.values())) == 3
    udim._shelf_pack_tile(obj40.data, uv40, ia40.islands[:14], 0.005)
    for poly in obj40.data.polygons[:14]:
        for li in poly.loop_indices:
            u, v = uv40.data[li].uv
            assert math.isfinite(u) and math.isfinite(v)


def test_multi_material_udim_capped_wraps_all_materials():
    _addon()
    api = importlib.import_module(PACKAGE + ".api")
    _wipe()

    bpy.ops.mesh.primitive_cube_add(size=2.0)
    obj = bpy.context.object or bpy.context.view_layer.objects.active
    for i in range(4):
        obj.data.materials.append(bpy.data.materials.new(f"CapMat{i}"))
    for idx, poly in enumerate(obj.data.polygons):
        poly.material_index = idx % 4

    s = api.default_settings()
    s.use_udim = True
    s.udim_max_tiles = 3
    res = api.run_pipeline(obj, settings=s)
    assert res["ok"] is True, res["errors"]
    assert res["fill"]["tiles"] == 3, res["fill"]
    assert res["overlaps"]["real"] == 0, res["overlaps"]
    tiles = _assert_tile_strictly_contained(obj.data, res["uv_layer"])
    assert tiles == [(0, 0), (1, 0), (2, 0)], tiles


def test_single_material_40_cubes_240_islands_zero_overlaps():
    """40 disconnected single-material cubes (240 faces/islands) over 3 UDIM tiles."""
    _addon()
    api = importlib.import_module(PACKAGE + ".api")
    _wipe()

    verts = []
    faces = []
    cube_verts = [
        (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 1.0, 0.0), (0.0, 1.0, 0.0),
        (0.0, 0.0, 1.0), (1.0, 0.0, 1.0), (1.0, 1.0, 1.0), (0.0, 1.0, 1.0),
    ]
    cube_faces = [
        [0, 3, 2, 1], [4, 5, 6, 7],
        [0, 1, 5, 4], [1, 2, 6, 5],
        [2, 3, 7, 6], [3, 0, 4, 7],
    ]
    for i in range(40):
        base = len(verts)
        ox = float((i % 8) * 3)
        oy = float((i // 8) * 3)
        for vx, vy, vz in cube_verts:
            verts.append((ox + vx, oy + vy, vz))
        for cf in cube_faces:
            faces.append([base + k for k in cf])

    mesh = bpy.data.meshes.new("Cubes40_mesh")
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    mesh.materials.append(bpy.data.materials.new("Cubes40_Mat"))
    obj = bpy.data.objects.new("Cubes40", mesh)
    bpy.context.scene.collection.objects.link(obj)
    for item in list(bpy.context.view_layer.objects):
        if item is not None:
            item.select_set(item is obj)
    bpy.context.view_layer.objects.active = obj

    s = api.default_settings()
    s.use_udim = True
    s.udim_max_tiles = 3
    res = api.run_pipeline(obj, settings=s)
    assert res["ok"] is True, res["errors"]
    assert res["fill"] is not None
    assert 2 <= res["fill"]["tiles"] <= 3, res["fill"]
    assert res["overlaps"]["real"] == 0, res["overlaps"]
    tiles = _assert_tile_strictly_contained(obj.data, res["uv_layer"])
    assert len(tiles) == res["fill"]["tiles"], tiles


TESTS = [
    test_single_material_40_islands_3_udim_tiles,
    test_udim_material_mode_and_shelf_fallback,
    test_multi_material_udim_capped_wraps_all_materials,
    test_single_material_40_cubes_240_islands_zero_overlaps,
]


if __name__ == "__main__":
    passed = failed = 0
    for fn in TESTS:
        try:
            fn()
            passed += 1
            print(f"CHECK {fn.__name__} PASS")
        except Exception as exc:
            failed += 1
            print(f"CHECK {fn.__name__} FAIL {type(exc).__name__}: {exc}")
            traceback.print_exc()
    print(f"RISULTATO passati={passed} falliti={failed} totale={len(TESTS)}")
