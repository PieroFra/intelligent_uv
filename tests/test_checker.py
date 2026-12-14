# -*- coding: utf-8 -*-
"""Tests for checker.py: checker material toggle and stretch overlay."""

import importlib
import json
import os
import sys
import traceback

import bpy

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PACKAGE = os.path.basename(ROOT)
sys.path.insert(0, os.path.dirname(ROOT))


def module(name):
    return importlib.import_module(PACKAGE + "." + name)


def _remove(obj):
    try:
        mesh = getattr(obj, "data", None)
    except Exception:
        mesh = None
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


def _cube():
    bpy.ops.mesh.primitive_cube_add(size=2.0, location=(0.0, 0.0, 0.0))
    obj = bpy.context.object
    assert obj is not None and obj.type == "MESH", "Test cube not created"
    return obj


def _cleanup_checker_data():
    for mat in list(bpy.data.materials):
        if mat.name.startswith("IUV_Checker_"):
            bpy.data.materials.remove(mat)
    for img in list(bpy.data.images):
        if img.name.startswith("IUV_CheckerImg_"):
            bpy.data.images.remove(img)


def _select_only(obj):
    for _other in bpy.context.view_layer.objects:
        try:
            _other.select_set(False)
        except Exception:
            pass
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj


def _make_material(name):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    return mat


def _with_addon():
    """Registers the add-on and returns an unregister callable."""
    addon = importlib.import_module(PACKAGE)
    addon.register()

    def undo():
        try:
            addon.unregister()
        except Exception:
            pass

    return undo


def test_zero_material_round_trip():
    """Enable/disable on a mesh with 0 materials restores 0 slots cleanly."""
    checker = module("checker")
    obj = None
    try:
        obj = _cube()
        mesh = obj.data
        assert len(mesh.materials) == 0, "Cube should start with no materials"

        assert checker.enable_checker(obj) is True, "enable_checker failed"
        assert checker.is_checker_active(obj) is True, "Checker not active"
        assert len(mesh.materials) == 1, "Expected exactly 1 checker slot"
        assert mesh.materials[0].name.startswith("IUV_Checker_"), (
            "Slot material is not a checker material: %s" % mesh.materials[0].name)

        backup = json.loads(mesh[checker.BACKUP_PROP_KEY])
        assert backup["slots"] == [], "Backup should record 0 original slots"
        assert len(backup["indices"]) == len(mesh.polygons), (
            "Backup should record one material_index per polygon")

        assert checker.disable_checker(obj) is True, "disable_checker failed"
        assert checker.is_checker_active(obj) is False, "Backup key still present"
        assert len(mesh.materials) == 0, (
            "Expected 0 slots after restore, got %d" % len(mesh.materials))
        assert all(p.material_index == 0 for p in mesh.polygons), (
            "Polygon material indices not restored")
        return "zero-material round trip restores 0 slots"
    finally:
        if obj is not None:
            _remove(obj)
        _cleanup_checker_data()


def test_multi_material_restore():
    """Multi-material mesh restores exact slots and polygon material indices."""
    checker = module("checker")
    obj = None
    try:
        obj = _cube()
        mesh = obj.data
        mat_a = _make_material("IUVTest_MatA")
        mat_b = _make_material("IUVTest_MatB")
        mesh.materials.append(mat_a)
        mesh.materials.append(mat_b)
        original_indices = [i % 2 for i in range(len(mesh.polygons))]
        for poly, index in zip(mesh.polygons, original_indices):
            poly.material_index = index

        assert checker.enable_checker(obj) is True
        for mat in mesh.materials:
            assert mat is not None and mat.name.startswith("IUV_Checker_"), (
                "Not every slot holds the checker material")

        assert checker.disable_checker(obj) is True
        names = [m.name if m else None for m in mesh.materials]
        assert names == ["IUVTest_MatA", "IUVTest_MatB"], (
            "Slot materials not restored exactly: %r" % (names,))
        restored = [p.material_index for p in mesh.polygons]
        assert restored == original_indices, (
            "Polygon material indices not restored: %r" % (restored,))
        return "multi-material slots and polygon indices restored exactly"
    finally:
        if obj is not None:
            _remove(obj)
        for mat in ("IUVTest_MatA", "IUVTest_MatB"):
            existing = bpy.data.materials.get(mat)
            if existing is not None:
                bpy.data.materials.remove(existing)
        _cleanup_checker_data()


def test_reenable_does_not_overwrite_backup():
    """Re-enabling with a different resolution/pattern keeps the original backup."""
    checker = module("checker")
    obj = None
    try:
        obj = _cube()
        mesh = obj.data
        mesh.materials.append(_make_material("IUVTest_Orig"))

        assert checker.enable_checker(obj, resolution=1024, pattern='COLOR_GRID')
        backup_first = mesh[checker.BACKUP_PROP_KEY]

        assert checker.enable_checker(obj, resolution=2048, pattern='UV_GRID'), (
            "Re-enable with new resolution/pattern failed")
        assert mesh[checker.BACKUP_PROP_KEY] == backup_first, (
            "Re-enable overwrote the original backup")
        active_names = [m.name if m else "" for m in mesh.materials]
        assert all("UV_GRID_2048" in name for name in active_names), (
            "Slots not switched to the new checker material: %r" % (active_names,))

        assert checker.disable_checker(obj) is True
        names = [m.name if m else None for m in mesh.materials]
        assert names == ["IUVTest_Orig"], (
            "Original material not restored after re-enable: %r" % (names,))
        return "re-enable swaps the checker but preserves the original backup"
    finally:
        if obj is not None:
            _remove(obj)
        existing = bpy.data.materials.get("IUVTest_Orig")
        if existing is not None:
            bpy.data.materials.remove(existing)
        _cleanup_checker_data()


def test_toggle_checker_multi_object():
    """toggle_checker round trip over several objects."""
    checker = module("checker")
    objs = []
    try:
        for i in range(2):
            obj = _cube()
            obj.location = (i * 4.0, 0.0, 0.0)
            objs.append(obj)

        enabled, count = checker.toggle_checker(objs)
        assert enabled is True and count == 2, (
            "Expected enable on 2 meshes, got (%r, %d)" % (enabled, count))
        assert all(checker.is_checker_active(o) for o in objs), (
            "Checker not active on every mesh after enable")

        enabled, count = checker.toggle_checker(objs)
        assert enabled is False and count == 2, (
            "Expected disable on 2 meshes, got (%r, %d)" % (enabled, count))
        assert not any(checker.is_checker_active(o) for o in objs), (
            "Backup keys left behind after disable")
        return "multi-object toggle round trip"
    finally:
        for obj in objs:
            _remove(obj)
        _cleanup_checker_data()


def test_stretch_overlay_round_trip():
    """Stretch attribute apply/clear on a UV-unwrapped mesh, and no-UV handling."""
    checker = module("checker")
    obj = None
    no_uv = None
    try:
        obj = _cube()
        mesh = obj.data
        mesh.uv_layers.new(name="UVMap")
        assert len(mesh.uv_layers) >= 1, "UV layer not created"

        assert checker.apply_stretch_color_attribute(obj) is True, (
            "apply_stretch_color_attribute failed on a UV mesh")
        attr = mesh.color_attributes.get(checker.STRETCH_ATTR_NAME)
        assert attr is not None, "Stretch attribute missing after apply"
        assert mesh.color_attributes.active_color is not None, (
            "No active color attribute after apply")
        for item in attr.data:
            for c in item.color:
                assert 0.0 <= float(c) <= 1.0, "Color value out of range: %r" % (c,)

        assert checker.clear_stretch_color_attribute(obj) is True, (
            "clear_stretch_color_attribute failed")
        assert mesh.color_attributes.get(checker.STRETCH_ATTR_NAME) is None, (
            "Stretch attribute still present after clear")

        enabled, count = checker.toggle_stretch_overlay([obj])
        assert enabled is True and count == 1, (
            "toggle_stretch_overlay enable failed: (%r, %d)" % (enabled, count))
        enabled, count = checker.toggle_stretch_overlay([obj])
        assert enabled is False and count == 1, (
            "toggle_stretch_overlay disable failed: (%r, %d)" % (enabled, count))

        no_uv = _cube()
        for layer in list(no_uv.data.uv_layers):
            no_uv.data.uv_layers.remove(layer)
        assert len(no_uv.data.uv_layers) == 0, "Could not strip UV layers"
        assert checker.apply_stretch_color_attribute(no_uv) is False, (
            "apply should fail gracefully on a mesh without UVs")
        enabled, count = checker.toggle_stretch_overlay([no_uv])
        assert enabled is True and count == 0, (
            "toggle on a no-UV mesh should enable nothing: (%r, %d)" % (enabled, count))
        return "stretch overlay round trip and no-UV handling"
    finally:
        if obj is not None:
            _remove(obj)
        if no_uv is not None:
            _remove(no_uv)
        _cleanup_checker_data()


def test_operators_execute():
    """Both operators run through bpy.ops and toggle their state."""
    undo = _with_addon()
    checker = module("checker")
    obj = None
    try:
        obj = _cube()
        obj.data.uv_layers.new(name="UVMap")
        _select_only(obj)

        result = bpy.ops.intelligent_uv.toggle_checker()
        assert result == {'FINISHED'}, "toggle_checker did not finish: %r" % (result,)
        assert checker.is_checker_active(obj), "Operator did not enable the checker"

        result = bpy.ops.intelligent_uv.toggle_checker()
        assert result == {'FINISHED'}
        assert not checker.is_checker_active(obj), "Operator did not disable the checker"

        result = bpy.ops.intelligent_uv.toggle_stretch_map()
        assert result == {'FINISHED'}, "toggle_stretch_map did not finish: %r" % (result,)
        attr = obj.data.color_attributes.get(checker.STRETCH_ATTR_NAME)
        assert attr is not None, "Operator did not create the stretch attribute"

        result = bpy.ops.intelligent_uv.toggle_stretch_map()
        assert result == {'FINISHED'}
        attr = obj.data.color_attributes.get(checker.STRETCH_ATTR_NAME)
        assert attr is None, "Operator did not remove the stretch attribute"
        return "both operators execute through bpy.ops"
    finally:
        if obj is not None:
            _remove(obj)
        _cleanup_checker_data()
        undo()


if __name__ == "__main__":
    passed = 0
    failed = 0
    tests = (
        test_zero_material_round_trip,
        test_multi_material_restore,
        test_reenable_does_not_overwrite_backup,
        test_toggle_checker_multi_object,
        test_stretch_overlay_round_trip,
        test_operators_execute,
    )
    for test in tests:
        try:
            detail = test()
            passed += 1
            print("CHECK %s PASS %s" % (test.__name__, detail or ""))
        except Exception:
            failed += 1
            traceback.print_exc()
    print("RISULTATO passati=%d falliti=%d totale=%d" % (
        passed, failed, len(tests)))
