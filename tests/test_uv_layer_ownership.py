# -*- coding: utf-8 -*-
"""Headless verification of R5: UV layer ownership, presets, preview, and cleanup.

Run via Blender:
    blender --background --factory-startup --python tests/test_uv_layer_ownership.py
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


def _make_cube(name="CubeOwnership", with_uv_name="UVMap"):
    bpy.ops.mesh.primitive_cube_add(size=2.0, calc_uvs=False)
    obj = bpy.context.object or bpy.context.view_layer.objects.active
    obj.name = name
    for e in obj.data.edges:
        e.use_seam = False
    for layer in list(obj.data.uv_layers):
        obj.data.uv_layers.remove(layer)
    if with_uv_name:
        uv = obj.data.uv_layers.new(name=with_uv_name)
        for i, d in enumerate(uv.data):
            d.uv = (0.125 + 0.01 * (i % 4), 0.25)
        obj.data.uv_layers.active = uv
    for item in list(bpy.context.view_layer.objects):
        if item is not None:
            item.select_set(item is obj)
    bpy.context.view_layer.objects.active = obj
    return obj


def test_inplace_overwrite_with_backup():
    _addon()
    api = importlib.import_module(PACKAGE + ".api")
    _wipe()

    obj = _make_cube("CubeInPlace", with_uv_name="UVMap")
    orig_uvs = [tuple(float(c) for c in d.uv) for d in obj.data.uv_layers["UVMap"].data]

    s = api.default_settings()
    s.uv_layer_name = "UVMap"
    s.uv_layer_mode = 'IN_PLACE'
    s.backup_uv_layer = True
    res = api.run_pipeline(obj, settings=s)
    assert res["ok"] is True, res["errors"]
    assert res["uv_layer"] == "UVMap", res["uv_layer"]

    names = set(obj.data.uv_layers.keys())
    assert "UVMap" in names and "UVMap_backup" in names, names
    assert "SmartUV" not in names, names
    backed_uvs = [
        tuple(float(c) for c in d.uv)
        for d in obj.data.uv_layers["UVMap_backup"].data
    ]
    assert backed_uvs == orig_uvs
    assert not any("No existing UV layer to back up" in w for w in res["warnings"])


def test_missing_name_creates_without_backup_warning():
    _addon()
    api = importlib.import_module(PACKAGE + ".api")
    _wipe()

    obj = _make_cube("CubeMissing", with_uv_name="UVMap")
    s = api.default_settings()
    s.uv_layer_name = "CustomUV"
    s.uv_layer_mode = 'IN_PLACE'
    s.backup_uv_layer = True
    res = api.run_pipeline(obj, settings=s)
    assert res["ok"] is True, res["errors"]
    assert res["uv_layer"] == "CustomUV"
    names = set(obj.data.uv_layers.keys())
    assert names == {"UVMap", "CustomUV"}, names
    assert not any("No existing UV layer to back up" in w for w in res["warnings"]), (
        res["warnings"]
    )


def test_create_new_unique_and_choice_enum():
    _addon()
    api = importlib.import_module(PACKAGE + ".api")
    props_mod = importlib.import_module(PACKAGE + ".properties")
    _wipe()

    # No active mesh: _uv_layer_items must still return ['__NEW__']
    settings = bpy.context.scene.intelligent_uv_settings
    no_mesh_items = props_mod._uv_layer_items(settings, None)
    assert [it[0] for it in no_mesh_items] == ['__NEW__'], no_mesh_items

    obj = _make_cube("CubeCreateNew", with_uv_name="UVMap")
    obj.data.uv_layers.new(name="SmartUV")
    orig_smart = [tuple(float(c) for c in d.uv) for d in obj.data.uv_layers["SmartUV"].data]

    # Dynamic enum exposes existing layers + '__NEW__' (and excludes *_backup)
    obj.data.uv_layers.new(name="UVMap_backup")
    mesh_items = [it[0] for it in props_mod._uv_layer_items(settings, bpy.context)]
    assert "UVMap" in mesh_items and "SmartUV" in mesh_items and "__NEW__" in mesh_items
    assert "UVMap_backup" not in mesh_items

    settings.uv_layer_choice = 'UVMap'
    assert settings.uv_layer_name == "UVMap"
    assert settings.uv_layer_mode == 'IN_PLACE'

    settings.uv_layer_choice = '__NEW__'
    assert settings.uv_layer_mode == 'CREATE_NEW'
    settings.uv_layer_name = "SmartUV"

    s = api.default_settings()
    s.uv_layer_name = "SmartUV"
    s.uv_layer_mode = 'CREATE_NEW'
    s.backup_uv_layer = True
    res = api.run_pipeline(obj, settings=s)
    assert res["ok"] is True, res["errors"]
    assert res["uv_layer"] == "SmartUV.001", res["uv_layer"]
    assert "SmartUV.001" in obj.data.uv_layers
    assert res["fill"] is not None and res["distortion"] is not None
    after_smart = [tuple(float(c) for c in d.uv) for d in obj.data.uv_layers["SmartUV"].data]
    assert after_smart == orig_smart, "CREATE_NEW mutated existing SmartUV"
    assert not any("No existing UV layer to back up" in w for w in res["warnings"])


def test_failed_run_cleanup_removes_created_layer():
    _addon()
    api = importlib.import_module(PACKAGE + ".api")
    uv_exec = importlib.import_module(PACKAGE + ".uv_executor").MinimalUVExecutor
    _wipe()

    obj = _make_cube("CubeFailCleanup", with_uv_name="UVMap")
    obj.data.uv_layers.active_index = 0

    s = api.default_settings()
    s.uv_layer_name = "EphemeralUV"
    s.uv_layer_mode = 'CREATE_NEW'

    orig_pack = uv_exec.pack_islands
    try:
        def _boom(*args, **kwargs):
            del args, kwargs
            raise RuntimeError("injected pack failure")

        uv_exec.pack_islands = classmethod(lambda cls, *a, **k: _boom(*a, **k))
        res = api.run_pipeline(obj, settings=s)
    finally:
        uv_exec.pack_islands = orig_pack

    assert res["ok"] is False
    assert "EphemeralUV" not in obj.data.uv_layers, list(obj.data.uv_layers.keys())
    assert list(obj.data.uv_layers.keys()) == ["UVMap"]
    assert obj.data.uv_layers.active_index == 0


def test_preview_apply_and_discard_with_create_new():
    _addon()
    _wipe()

    obj = _make_cube("CubePreview", with_uv_name="UVMap")
    settings = bpy.context.scene.intelligent_uv_settings
    settings.uv_layer_name = "SmartUV"
    settings.uv_layer_mode = 'CREATE_NEW'
    settings.dry_run = False

    # 1. Preview -> Discard deletes newly created SmartUV
    res = bpy.ops.intelligent_uv.preview()
    assert res == {'FINISHED'}, res
    assert "SmartUV" in obj.data.uv_layers, list(obj.data.uv_layers.keys())
    res_disc = bpy.ops.intelligent_uv.discard_preview()
    assert res_disc == {'FINISHED'}, res_disc
    assert "SmartUV" not in obj.data.uv_layers, list(obj.data.uv_layers.keys())
    assert list(obj.data.uv_layers.keys()) == ["UVMap"]
    assert all(not e.use_seam for e in obj.data.edges)

    # 2. Preview -> Apply keeps SmartUV.001 when SmartUV already exists
    obj.data.uv_layers.new(name="SmartUV")
    res2 = bpy.ops.intelligent_uv.preview()
    assert res2 == {'FINISHED'}, res2
    assert "SmartUV.001" in obj.data.uv_layers, list(obj.data.uv_layers.keys())
    res_app = bpy.ops.intelligent_uv.apply_preview()
    assert res_app == {'FINISHED'}, res_app
    assert "SmartUV.001" in obj.data.uv_layers


def test_preset_round_trip_ownership_keys():
    _addon()
    presets_mod = importlib.import_module(PACKAGE + ".presets")
    _wipe()

    settings = bpy.context.scene.intelligent_uv_settings
    for key in ("backup_uv_layer", "uv_layer_name", "uv_layer_mode"):
        assert key in presets_mod.PRESET_KEYS, f"Missing preset key {key}"

    settings.backup_uv_layer = False
    settings.uv_layer_name = "GameUV"
    settings.uv_layer_mode = 'CREATE_NEW'

    snap = presets_mod.collect_current_values(settings)
    assert snap["backup_uv_layer"] is False
    assert snap["uv_layer_name"] == "GameUV"
    assert snap["uv_layer_mode"] == 'CREATE_NEW'

    # Built-in preset resets absent ownership keys to RNA defaults
    presets_mod.apply_values(settings, presets_mod.BUILTIN_PRESETS["Hard Surface"])
    assert settings.backup_uv_layer is True
    assert settings.uv_layer_name == "SmartUV"
    assert settings.uv_layer_mode == 'IN_PLACE'

    # Re-applying snapshot restores custom ownership settings
    presets_mod.apply_values(settings, snap)
    assert settings.backup_uv_layer is False
    assert settings.uv_layer_name == "GameUV"
    assert settings.uv_layer_mode == 'CREATE_NEW'


def test_dry_run_create_new_reports_resolved_name():
    _addon()
    api = importlib.import_module(PACKAGE + ".api")
    _wipe()

    obj = _make_cube("CubeDryRunNew", with_uv_name="SmartUV")
    s = api.default_settings()
    s.uv_layer_name = "SmartUV"
    s.uv_layer_mode = 'CREATE_NEW'
    s.dry_run = True

    res = api.run_pipeline(obj, settings=s)
    assert res["ok"] is True, res
    assert res["method"] == "dry_run", res
    assert res["uv_layer"] == "SmartUV.001", res["uv_layer"]
    assert list(obj.data.uv_layers.keys()) == ["SmartUV"]
    assert all(not e.use_seam for e in obj.data.edges)


TESTS = [
    test_inplace_overwrite_with_backup,
    test_missing_name_creates_without_backup_warning,
    test_create_new_unique_and_choice_enum,
    test_failed_run_cleanup_removes_created_layer,
    test_preview_apply_and_discard_with_create_new,
    test_preset_round_trip_ownership_keys,
    test_dry_run_create_new_reports_resolved_name,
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
