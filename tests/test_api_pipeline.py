# -*- coding: utf-8 -*-
"""Headless verification of api.py (R7 single programmatic entry point).

Run via Blender:
    blender --background --factory-startup --python tests/test_api_pipeline.py
"""

import importlib
import math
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


def _api():
    return importlib.import_module(PACKAGE + ".api")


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


def _make_cube(name="Cube"):
    bpy.ops.mesh.primitive_cube_add(size=2.0, location=(0.0, 0.0, 0.0), calc_uvs=False)
    obj = bpy.context.object or bpy.context.view_layer.objects.active
    obj.name = name
    for e in obj.data.edges:
        e.use_seam = False
    for layer in list(obj.data.uv_layers):
        obj.data.uv_layers.remove(layer)
    _select_only(obj)
    return obj


def _make_sphere(name="Sphere"):
    bpy.ops.mesh.primitive_uv_sphere_add(segments=16, ring_count=8, radius=1.0, calc_uvs=False)
    obj = bpy.context.object or bpy.context.view_layer.objects.active
    obj.name = name
    for e in obj.data.edges:
        e.use_seam = False
    for layer in list(obj.data.uv_layers):
        obj.data.uv_layers.remove(layer)
    _select_only(obj)
    return obj


def _uv_bounds(mesh, uv_name):
    layer = mesh.uv_layers.get(uv_name)
    assert layer is not None, f"Missing UV layer '{uv_name}'"
    us = [float(d.uv[0]) for d in layer.data]
    vs = [float(d.uv[1]) for d in layer.data]
    return (round(min(us), 4), round(min(vs), 4), round(max(us), 4), round(max(vs), 4))


def test_default_settings_match_properties():
    _addon()
    api = _api()
    defaults = api.default_settings()
    scene_settings = bpy.context.scene.intelligent_uv_settings

    for prop in scene_settings.bl_rna.properties:
        ident = prop.identifier
        if ident in ("rna_type", "name") or prop.is_readonly or prop.type == 'COLLECTION':
            continue
        if "rizom" in ident or ident in ("keep_temp_files", "link_optimize", "link_keep_open", "uv_layer_choice"):
            continue
        assert hasattr(defaults, ident), f"default_settings() missing '{ident}'"
        d_val = getattr(defaults, ident)
        s_val = getattr(scene_settings, ident)
        if isinstance(d_val, float):
            assert math.isclose(d_val, float(s_val), rel_tol=1e-6, abs_tol=1e-6), (
                f"Default mismatch on '{ident}': {d_val!r} vs {s_val!r}"
            )
        else:
            assert d_val == s_val, (
                f"Default mismatch on '{ident}': {d_val!r} vs {s_val!r}"
            )


def test_api_matches_operator_on_cube_and_sphere():
    _addon()
    api = _api()
    island_mod = importlib.import_module(PACKAGE + ".island_extraction")

    for maker in (_make_cube, _make_sphere):
        _wipe()
        obj_api = maker("Obj_API")
        op_mesh_copy = obj_api.data.copy()
        op_mesh_copy.use_fake_user = True

        # Verify standalone default_settings() (no Scene pointer touched)
        res_standalone = api.run_pipeline(obj_api, settings=api.default_settings())
        assert res_standalone["ok"] is True, f"Standalone API failed: {res_standalone}"

        _wipe()
        mesh_a = op_mesh_copy.copy()
        mesh_a.use_fake_user = False
        obj_api = bpy.data.objects.new("Obj_API_RNA", mesh_a)
        bpy.context.scene.collection.objects.link(obj_api)
        _select_only(obj_api)

        op_settings = bpy.context.scene.intelligent_uv_settings
        for prop in op_settings.bl_rna.properties:
            if prop.identifier in ("rna_type", "name") or prop.is_readonly or prop.type == 'COLLECTION':
                continue
            try:
                setattr(op_settings, prop.identifier, prop.default)
            except Exception:
                pass
        op_settings.use_rizomuv = False
        res_api = api.run_pipeline(obj_api, settings=op_settings)
        assert res_api["ok"] is True, f"API failed: {res_api}"
        assert res_api["method"] in ("unwrap", "smart_project"), res_api["method"]
        assert res_api["faces"] == len(obj_api.data.polygons)
        assert res_api["seams"] == sum(1 for e in obj_api.data.edges if e.use_seam)
        assert res_api["islands"] >= 1
        assert res_api["fill"] is not None
        assert res_api["distortion"] is not None
        assert set(res_api["overlaps"].keys()) >= {"real", "checked", "discarded", "gave_up"}
        assert set(res_api["timings_ms"].keys()) >= {"analysis", "seams", "unwrap", "postprocess", "total"}
        assert res_api["timings_ms"]["total"] >= 0.0

        uv_exec = importlib.import_module(PACKAGE + ".uv_executor").MinimalUVExecutor
        api_bounds = _uv_bounds(obj_api.data, res_api["uv_layer"])
        api_seams = res_api["seams"]
        api_islands = res_api["islands"]
        _u1, api_islands_uv = uv_exec._count_unsolved_islands(
            obj_api.data, obj_api.data.uv_layers.get(res_api["uv_layer"])
        )

        # Keep a fresh copy before _wipe removes meshes
        mesh_b = op_mesh_copy.copy()
        mesh_b.use_fake_user = True
        op_mesh_copy.use_fake_user = False
        _wipe()
        mesh_b.use_fake_user = False
        obj_op = bpy.data.objects.new("Obj_OP", mesh_b)
        bpy.context.scene.collection.objects.link(obj_op)
        _select_only(obj_op)
        for prop in op_settings.bl_rna.properties:
            if prop.identifier in ("rna_type", "name") or prop.is_readonly or prop.type == 'COLLECTION':
                continue
            try:
                setattr(op_settings, prop.identifier, prop.default)
            except Exception:
                pass
        op_settings.use_rizomuv = False
        op_res = bpy.ops.intelligent_uv.run()
        assert op_res == {'FINISHED'}, f"Operator failed: {op_res}"

        op_seams = sum(1 for e in obj_op.data.edges if e.use_seam)
        _u2, op_islands_uv = uv_exec._count_unsolved_islands(
            obj_op.data, obj_op.data.uv_layers.get(res_api["uv_layer"])
        )
        op_bounds = _uv_bounds(obj_op.data, res_api["uv_layer"])

        assert api_islands_uv == op_islands_uv, f"Island mismatch: {api_islands_uv} vs {op_islands_uv}"
        assert api_islands >= 1
        assert api_seams == op_seams, f"Seam mismatch: {api_seams} vs {op_seams}"
        for b in (api_bounds, op_bounds):
            assert 0.0 <= b[0] < b[2] <= 1.0 and 0.0 <= b[1] < b[3] <= 1.0, f"Out of [0,1]: {b}"
        api_span = max(api_bounds[2] - api_bounds[0], api_bounds[3] - api_bounds[1])
        op_span = max(op_bounds[2] - op_bounds[0], op_bounds[3] - op_bounds[1])
        assert abs(api_span - op_span) <= 1e-3, f"UV span mismatch: {api_bounds} vs {op_bounds}"


def test_dry_run_leaves_mesh_untouched():
    _addon()
    api = _api()
    _wipe()
    obj = _make_cube("DryRunCube")
    settings = api.default_settings()
    settings.dry_run = True

    res = api.run_pipeline(obj, settings=settings)
    assert res["ok"] is True, res
    assert res["method"] == "dry_run", res
    assert res["fill"] is None
    assert res["distortion"] is None
    assert len(obj.data.uv_layers) == 0, "dry_run must not create UV layers"
    assert sum(1 for e in obj.data.edges if e.use_seam) == 0, "dry_run must not mark seams"


def test_negative_paths():
    _addon()
    api = _api()
    _wipe()

    res_none = api.run_pipeline(None)
    assert res_none["ok"] is False and res_none["method"] == "blocked"
    assert len(res_none["errors"]) > 0

    empty_obj = bpy.data.objects.new("EmptyObj", None)
    bpy.context.scene.collection.objects.link(empty_obj)
    res_empty_obj = api.run_pipeline(empty_obj)
    assert res_empty_obj["ok"] is False and res_empty_obj["method"] == "blocked"
    assert len(res_empty_obj["errors"]) > 0

    empty_mesh = bpy.data.meshes.new("EmptyMeshData")
    mesh_obj = bpy.data.objects.new("EmptyMeshObj", empty_mesh)
    bpy.context.scene.collection.objects.link(mesh_obj)
    res_empty_mesh = api.run_pipeline(mesh_obj)
    assert res_empty_mesh["ok"] is False and res_empty_mesh["method"] == "blocked"
    assert len(res_empty_mesh["errors"]) > 0


def test_api_native_regex_clean():
    api_path = os.path.join(ROOT, "api.py")
    with open(api_path, "r", encoding="utf-8") as fh:
        text = fh.read()
    pattern = re.compile(r"rizom|subprocess|external editor|\.exe\b|open_in_rizom|use_rizom", re.IGNORECASE)
    match = pattern.search(text)
    assert match is None, f"Forbidden native extension token found in api.py: {match.group(0)!r}"


TESTS = [
    test_default_settings_match_properties,
    test_api_matches_operator_on_cube_and_sphere,
    test_dry_run_leaves_mesh_untouched,
    test_negative_paths,
    test_api_native_regex_clean,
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
