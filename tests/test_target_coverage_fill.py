# -*- coding: utf-8 -*-
"""Headless verification of R3: target_coverage drives real UV fill.

Run via Blender:
    blender --background --factory-startup --python tests/test_target_coverage_fill.py
"""

import importlib
import os
import re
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


def _select_only(obj):
    for item in list(bpy.context.view_layer.objects):
        if item is not None:
            item.select_set(False)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj


def _parse_reported_fill(msg):
    m = re.search(r"fill\s+(\d+(?:\.\d+)?)%", msg)
    assert m, f"Reported fill percentage missing from message: {msg!r}"
    assert "bbox scale" in msg.lower(), f"bbox scale missing from message: {msg!r}"
    return float(m.group(1)) / 100.0


def _assert_unit_bounds(mesh, uv_name):
    layer = mesh.uv_layers.get(uv_name)
    assert layer is not None
    for d in layer.data:
        u, v = float(d.uv[0]), float(d.uv[1])
        assert -1e-6 <= u <= 1.0 + 1e-6 and -1e-6 <= v <= 1.0 + 1e-6, (
            f"UV out of [0, 1] bounds: ({u}, {v})"
        )


def test_reachable_fill_within_two_points():
    _addon()
    api = importlib.import_module(PACKAGE + ".api")
    uv_exec = importlib.import_module(PACKAGE + ".uv_executor").MinimalUVExecutor
    dist_mod = importlib.import_module(PACKAGE + ".distortion").DistortionAnalyzer
    ie_mod = importlib.import_module(PACKAGE + ".island_extraction").IslandExtractor
    _wipe()

    # Build a 2x2 quad grid whose 4 faces occupy a square [0.25, 0.75]^2 (fill = 0.25)
    mesh = bpy.data.meshes.new("ReachableGridMesh")
    verts = [
        (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (2.0, 0.0, 0.0),
        (0.0, 1.0, 0.0), (1.0, 1.0, 0.0), (2.0, 1.0, 0.0),
        (0.0, 2.0, 0.0), (1.0, 2.0, 0.0), (2.0, 2.0, 0.0),
    ]
    faces = [[0, 1, 4, 3], [1, 2, 5, 4], [3, 4, 7, 6], [4, 5, 8, 7]]
    mesh.from_pydata(verts, [], faces)
    mesh.update()

    uv = mesh.uv_layers.new(name="SmartUV")
    mesh.uv_layers.active = uv
    for poly in mesh.polygons:
        for li in poly.loop_indices:
            vi = mesh.loops[li].vertex_index
            co = mesh.vertices[vi].co
            uv.data[li].uv = (0.25 + 0.25 * co.x, 0.25 + 0.25 * co.y)
    mesh.update()

    obj = bpy.data.objects.new("ReachableGrid", mesh)
    bpy.context.scene.collection.objects.link(obj)
    _select_only(obj)

    settings = api.default_settings()
    settings.target_coverage = 0.80
    ia = ie_mod.analyze(obj, settings=settings)
    ok, msg = uv_exec.apply_target_coverage(obj.data, uv, settings, island_analysis=ia)
    assert ok is True, msg
    _assert_unit_bounds(obj.data, "SmartUV")

    fill = dist_mod.measure_fill(obj.data, uv, ia)
    reported_fill = _parse_reported_fill(msg)
    assert abs(reported_fill - fill["coverage"]) <= 0.02, (msg, fill)
    assert abs(fill["coverage"] - 0.80) <= 0.02, (msg, fill)


def test_pipeline_three_meshes_bounds_and_honest_fill():
    _addon()
    api = importlib.import_module(PACKAGE + ".api")
    dist_mod = importlib.import_module(PACKAGE + ".distortion").DistortionAnalyzer
    ie_mod = importlib.import_module(PACKAGE + ".island_extraction").IslandExtractor
    uv_exec = importlib.import_module(PACKAGE + ".uv_executor").MinimalUVExecutor

    specs = [
        ("Cube", lambda: bpy.ops.mesh.primitive_cube_add(size=2.0, calc_uvs=False)),
        ("Cylinder", lambda: bpy.ops.mesh.primitive_cylinder_add(vertices=24, radius=1.0, depth=2.0, calc_uvs=False)),
        ("Grid", lambda: bpy.ops.mesh.primitive_grid_add(x_subdivisions=4, y_subdivisions=4, size=2.0, calc_uvs=False)),
    ]

    for name, spawn in specs:
        _wipe()
        spawn()
        obj = bpy.context.object or bpy.context.view_layer.objects.active
        obj.name = name
        for e in obj.data.edges:
            e.use_seam = False
        _select_only(obj)

        settings = api.default_settings()
        settings.target_coverage = 0.95
        res = api.run_pipeline(obj, settings=settings)
        assert res["ok"] is True, f"{name} failed: {res['errors']}"
        _assert_unit_bounds(obj.data, res["uv_layer"])

        fill = res["fill"]
        assert fill is not None
        # Re-run apply_target_coverage directly with 3-arg backward-compat call
        uv = obj.data.uv_layers.get(res["uv_layer"])
        ok, msg = uv_exec.apply_target_coverage(obj.data, uv, settings)
        assert ok is True, msg
        _assert_unit_bounds(obj.data, res["uv_layer"])

        ia = ie_mod.analyze(obj, settings=settings)
        after_fill = dist_mod.measure_fill(obj.data, uv, ia)
        reported_fill = _parse_reported_fill(msg)
        assert abs(reported_fill - after_fill["coverage"]) <= 0.02, (name, msg, after_fill)
        if after_fill["coverage"] < 0.93:
            assert "95%" in msg and "clamped" in msg.lower(), (name, msg)


TESTS = [
    test_reachable_fill_within_two_points,
    test_pipeline_three_meshes_bounds_and_honest_fill,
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
