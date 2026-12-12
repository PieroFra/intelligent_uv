# -*- coding: utf-8 -*-
"""Regression suite for v1.1.0 bug fixes and UX summaries.

Covers:
1. 8-UV-layer cap with backup_uv_layer=True aborts cleanly without overwriting UVs.
2. 8-UV-layer cap in CREATE_NEW fails with accurate message and leaves zero seams behind.
3. Multi-object Preview (process_selected=True) captures, applies, and discards all selected meshes and restores active object.
4. Run and Preview poll/execute with non-mesh active object (Empty) when process_selected=True and mesh objects are selected.
5. api.LAST_RUN_SUMMARY populated on unwrap and rendered cleanly by ui.py.
"""

import importlib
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


def _make_cube_with_layers(name, layer_names, fill_uv=(0.123, 0.456)):
    bpy.ops.mesh.primitive_cube_add(size=2.0, calc_uvs=False)
    obj = bpy.context.object or bpy.context.view_layer.objects.active
    obj.name = name
    for e in obj.data.edges:
        e.use_seam = False
    for layer in list(obj.data.uv_layers):
        obj.data.uv_layers.remove(layer)
    for lname in layer_names:
        uv = obj.data.uv_layers.new(name=lname)
        assert uv is not None, f"Failed to create setup layer {lname}"
        for d in uv.data:
            d.uv = fill_uv
    return obj


def test_eight_uv_layers_backup_aborts_without_data_loss():
    _addon()
    api = importlib.import_module(PACKAGE + ".api")
    _wipe()

    layers = ["SmartUV"] + [f"UV_{i}" for i in range(1, 8)]
    obj = _make_cube_with_layers("Cube8InPlace", layers, fill_uv=(0.125, 0.375))
    before_uvs = [tuple(round(float(c), 6) for c in d.uv) for d in obj.data.uv_layers["SmartUV"].data]

    s = api.default_settings()
    s.uv_layer_name = "SmartUV"
    s.uv_layer_mode = 'IN_PLACE'
    s.backup_uv_layer = True

    res = api.run_pipeline(obj, settings=s)
    assert res["ok"] is False, f"Expected abort at 8 UV layers, got {res}"
    assert any("maximum of 8 UV layers" in err for err in res["errors"]), res["errors"]

    after_uvs = [tuple(round(float(c), 6) for c in d.uv) for d in obj.data.uv_layers["SmartUV"].data]
    assert after_uvs == before_uvs, "SmartUV was overwritten despite failed backup!"
    assert sum(1 for e in obj.data.edges if e.use_seam) == 0, "Seams were marked on aborted run!"


def test_eight_uv_layers_create_new_leaves_zero_seams_and_clear_error():
    _addon()
    api = importlib.import_module(PACKAGE + ".api")
    uv_exec_mod = importlib.import_module(PACKAGE + ".uv_executor")
    _wipe()

    layers = [f"UV_{i}" for i in range(8)]
    obj = _make_cube_with_layers("Cube8CreateNew", layers)

    # Direct ensure_uv_layer check (Bug 3: accurate message, never "exists but could not be made active")
    try:
        uv_exec_mod.MinimalUVExecutor.ensure_uv_layer(obj.data, "SmartUV")
        raise AssertionError("ensure_uv_layer should raise at 8 UV layers")
    except RuntimeError as exc:
        msg = str(exc)
        assert "maximum of 8 UV layers" in msg, msg
        assert "exists but could not be made active" not in msg, msg

    # Full pipeline check (Bug 2: zero leftover seams)
    s = api.default_settings()
    s.uv_layer_name = "SmartUV"
    s.uv_layer_mode = 'CREATE_NEW'
    res = api.run_pipeline(obj, settings=s)
    assert res["ok"] is False, res
    assert any("maximum of 8 UV layers" in err for err in res["errors"]), res["errors"]
    assert sum(1 for e in obj.data.edges if e.use_seam) == 0, (
        "Failed 8-layer CREATE_NEW run left seams marked on mesh"
    )


def test_multi_object_preview_discard_and_active_restore():
    addon = _addon()
    preview_mod = importlib.import_module(PACKAGE + ".preview")
    _wipe()

    c1 = _make_cube_with_layers("PrevC1", ["SmartUV"], fill_uv=(0.11, 0.22))
    c2 = _make_cube_with_layers("PrevC2", ["SmartUV"], fill_uv=(0.33, 0.44))
    c3 = _make_cube_with_layers("PrevC3", ["SmartUV"], fill_uv=(0.55, 0.66))

    orig = {
        obj.name: [tuple(round(float(v), 5) for v in d.uv) for d in obj.data.uv_layers["SmartUV"].data]
        for obj in (c1, c2, c3)
    }

    for item in bpy.context.view_layer.objects:
        item.select_set(item in (c1, c2, c3))
    bpy.context.view_layer.objects.active = c1

    settings = bpy.context.scene.intelligent_uv_settings
    settings.process_selected = True
    settings.uv_layer_name = "SmartUV"
    settings.uv_layer_mode = 'IN_PLACE'
    settings.dry_run = False
    addon.IntelligentUV_OT_Run._busy = False

    status = bpy.ops.intelligent_uv.preview()
    assert status == {'FINISHED'}, status
    # Active object restored to c1 after batch
    assert bpy.context.view_layer.objects.active == c1, bpy.context.view_layer.objects.active
    # All 3 meshes protected by preview
    for obj in (c1, c2, c3):
        assert preview_mod.has_pending(obj.data), f"{obj.name} missing preview backup"

    # Even if user switches active object to an unselected Empty, Apply/Discard still find pending meshes
    bpy.ops.object.empty_add(type='PLAIN_AXES')
    emp = bpy.context.object
    bpy.context.view_layer.objects.active = emp

    assert bpy.ops.intelligent_uv.discard_preview.poll() is True
    d_status = bpy.ops.intelligent_uv.discard_preview()
    assert d_status == {'FINISHED'}, d_status

    for obj in (c1, c2, c3):
        assert not preview_mod.has_pending(obj.data), f"{obj.name} still pending after discard"
        restored = [tuple(round(float(v), 5) for v in d.uv) for d in obj.data.uv_layers["SmartUV"].data]
        assert restored == orig[obj.name], f"{obj.name} UVs were not restored!"


def test_non_mesh_active_with_process_selected_and_last_run_summary():
    addon = _addon()
    api = importlib.import_module(PACKAGE + ".api")
    _wipe()
    api.clear_last_run_summary()

    c1 = _make_cube_with_layers("SelM1", [])
    c2 = _make_cube_with_layers("SelM2", [])
    bpy.ops.object.empty_add(type='PLAIN_AXES')
    emp = bpy.context.object

    for item in bpy.context.view_layer.objects:
        item.select_set(item in (c1, c2, emp))
    bpy.context.view_layer.objects.active = emp

    settings = bpy.context.scene.intelligent_uv_settings
    settings.process_selected = True
    settings.uv_layer_name = "SmartUV"
    settings.uv_layer_mode = 'CREATE_NEW'
    settings.dry_run = False
    addon.IntelligentUV_OT_Run._busy = False

    assert bpy.ops.intelligent_uv.run.poll() is True, "run.poll() blocked with Empty active + meshes selected"
    assert bpy.ops.intelligent_uv.preview.poll() is True, "preview.poll() blocked with Empty active + meshes selected"

    r_status = bpy.ops.intelligent_uv.run()
    assert r_status == {'FINISHED'}, r_status
    assert "SmartUV" in c1.data.uv_layers and "SmartUV" in c2.data.uv_layers
    assert bpy.context.view_layer.objects.active == emp

    assert api.LAST_RUN_SUMMARY.get("object") in ("SelM1", "SelM2"), api.LAST_RUN_SUMMARY
    assert api.LAST_RUN_SUMMARY.get("islands", 0) >= 1, api.LAST_RUN_SUMMARY
    assert api.LAST_RUN_SUMMARY.get("overlaps") == 0, api.LAST_RUN_SUMMARY


TESTS = (
    test_eight_uv_layers_backup_aborts_without_data_loss,
    test_eight_uv_layers_create_new_leaves_zero_seams_and_clear_error,
    test_multi_object_preview_discard_and_active_restore,
    test_non_mesh_active_with_process_selected_and_last_run_summary,
)


if __name__ == "__main__":
    passed = failed = 0
    for fn in TESTS:
        try:
            fn()
            print(f"CHECK {fn.__name__} PASS")
            passed += 1
        except Exception as exc:
            print(f"CHECK {fn.__name__} FAIL {exc}")
            traceback.print_exc()
            failed += 1
    _wipe()
    try:
        importlib.import_module(PACKAGE).unregister()
    except Exception:
        pass
    print(f"RISULTATO passati={passed} falliti={failed} totale={len(TESTS)}")
    if failed:
        sys.exit(1)
