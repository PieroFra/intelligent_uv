# -*- coding: utf-8 -*-
"""Regression tests for RizomUVBridge.prepare() mid-failure cleanup."""

import importlib
import os
import sys
import traceback

import bpy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(ROOT))
PACKAGE = os.path.basename(ROOT)


def _remove(obj):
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


def _select_only(obj):
    for other in bpy.context.view_layer.objects:
        other.select_set(False)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj


def _make_cube(name, loc=(0.0, 0.0, 0.0)):
    bpy.ops.mesh.primitive_cube_add(size=2.0, location=loc)
    obj = bpy.context.active_object
    obj.name = name
    return obj


def _run_mid_prepare_failure_check(via_execute):
    addon = importlib.import_module(PACKAGE)
    bridge_mod = importlib.import_module(PACKAGE + ".rizomuv_bridge")
    executor_mod = importlib.import_module(PACKAGE + ".uv_executor")
    margins_mod = importlib.import_module(PACKAGE + ".margins")

    addon.register()
    cube_a = None
    cube_b = None
    created_exports = []

    orig_unwrap = executor_mod.MinimalUVExecutor.execute_unwrap
    orig_export = bridge_mod.RizomUVBridge.export_object_fbx
    orig_lua = bridge_mod.build_lua_script

    try:
        cube_a = _make_cube("CubeA", (0.0, 0.0, 0.0))
        cube_b = _make_cube("CubeB", (4.0, 0.0, 0.0))
        _select_only(cube_b)

        settings = bpy.context.scene.intelligent_uv_settings
        settings.rizomuv_path = bpy.app.binary_path
        settings.keep_temp_files = False

        margin_result = margins_mod.MarginResult()
        margin_result.ok = True
        margin_result.margin_uv = 0.004
        margin_result.margin_px = 4
        margin_result.texture_resolution = 1024

        def fake_unwrap(**kwargs):
            del kwargs
            return {"method": "unwrap"}

        def fake_export(cls, obj, export_path):
            del cls
            for other in bpy.context.view_layer.objects:
                other.select_set(other == obj)
            bpy.context.view_layer.objects.active = obj
            with open(export_path, "wb") as fh:
                fh.write(b"fake_fbx")
            created_exports.append(export_path)

        def boom_lua(**kwargs):
            del kwargs
            raise RuntimeError("simulated lua failure")

        executor_mod.MinimalUVExecutor.execute_unwrap = staticmethod(fake_unwrap)
        bridge_mod.RizomUVBridge.export_object_fbx = classmethod(fake_export)
        bridge_mod.build_lua_script = boom_lua

        is_seam = [False] * len(cube_a.data.edges)
        raised = False
        try:
            if via_execute:
                bridge_mod.RizomUVBridge.execute(
                    cube_a, settings, is_seam, margin_result
                )
            else:
                bridge_mod.RizomUVBridge.prepare(
                    cube_a, settings, is_seam, margin_result
                )
        except RuntimeError as exc:
            raised = True
            assert "simulated lua failure" in str(exc), (
                f"Eccezione inattesa: {exc!r}")

        assert raised, "Il fallimento simulato in build_lua_script non ha sollevato"
        assert len(created_exports) == 1 and os.path.isfile(created_exports[0]), (
            "Il file export di prova doveva restare su disco su failed=True")

        sel_after = sorted(
            o.name for o in bpy.context.view_layer.objects if o.select_get()
        )
        assert sel_after == ["CubeB"], (
            f"Selezione non ripristinata dopo fallimento mid-prepare: {sel_after!r}")
    finally:
        executor_mod.MinimalUVExecutor.execute_unwrap = orig_unwrap
        bridge_mod.RizomUVBridge.export_object_fbx = orig_export
        bridge_mod.build_lua_script = orig_lua
        for p in created_exports:
            try:
                if os.path.isfile(p):
                    os.remove(p)
            except OSError:
                pass
        _remove(cube_a)
        _remove(cube_b)
        try:
            addon.unregister()
        except Exception:
            pass


def test_execute_restores_selection_on_mid_prepare_failure():
    _run_mid_prepare_failure_check(via_execute=True)
    return "execute() mid-prepare failure restores selection"


def test_prepare_restores_selection_on_mid_failure():
    _run_mid_prepare_failure_check(via_execute=False)
    return "prepare() mid-failure restores selection"


if __name__ == "__main__":
    tests = (
        test_execute_restores_selection_on_mid_prepare_failure,
        test_prepare_restores_selection_on_mid_failure,
    )
    passed = failed = 0
    for test in tests:
        try:
            detail = test()
            passed += 1
            print(f"CHECK {test.__name__} PASS {detail}")
        except Exception:
            failed += 1
            traceback.print_exc()
    print(f"RISULTATO passati={passed} falliti={failed} totale={len(tests)}")
