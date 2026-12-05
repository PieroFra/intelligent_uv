# -*- coding: utf-8 -*-
"""Headless verification of R6: batch queue deduplication by mesh datablock.

Run via Blender:
    blender --background --factory-startup --python tests/test_batch_mesh_identity.py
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


def _reset_settings():
    s = bpy.context.scene.intelligent_uv_settings
    for prop in s.bl_rna.properties:
        if prop.identifier in ("rna_type", "name") or prop.is_readonly or prop.type == 'COLLECTION':
            continue
        try:
            setattr(s, prop.identifier, prop.default)
        except Exception:
            pass
    s.use_rizomuv = False
    s.process_selected = True
    return s


class _CaptureReport:
    def __init__(self, run_cls):
        self.run_cls = run_cls
        self.original = run_cls._report
        self.messages = []

    def __enter__(self):
        def _cap(op_self, msg_type, message):
            if message:
                self.messages.append((str(msg_type), str(message)))
        self.run_cls._report = _cap
        return self

    def __exit__(self, *args):
        self.run_cls._report = self.original
        return False


def test_linked_duplicates_unwrapped_once_per_unique_mesh():
    addon = _addon()
    uv_exec_mod = importlib.import_module(PACKAGE + ".uv_executor")
    texel_mod = importlib.import_module(PACKAGE + ".texel_density")
    _wipe()
    settings = _reset_settings()

    bpy.ops.mesh.primitive_cube_add(size=2.0, location=(0.0, 0.0, 0.0), calc_uvs=False)
    obj_a = bpy.context.object or bpy.context.view_layer.objects.active
    obj_a.name = "Linked_A"
    for e in obj_a.data.edges:
        e.use_seam = False

    obj_b = bpy.data.objects.new("Linked_B", obj_a.data)
    obj_b.location = (4.0, 0.0, 0.0)
    bpy.context.scene.collection.objects.link(obj_b)

    obj_c = bpy.data.objects.new("Linked_C", obj_a.data)
    obj_c.location = (8.0, 0.0, 0.0)
    bpy.context.scene.collection.objects.link(obj_c)

    bpy.ops.mesh.primitive_cylinder_add(vertices=12, radius=1.0, depth=2.0, location=(0.0, 4.0, 0.0), calc_uvs=False)
    obj_d = bpy.context.object or bpy.context.view_layer.objects.active
    obj_d.name = "Distinct_Cyl"
    for e in obj_d.data.edges:
        e.use_seam = False

    for obj in list(bpy.context.view_layer.objects):
        if obj is not None:
            obj.select_set(obj in (obj_a, obj_b, obj_c, obj_d))
    bpy.context.view_layer.objects.active = obj_a

    # Check global_target_density dedupes linked datablocks too
    gtd = texel_mod.global_target_density([obj_a, obj_b, obj_c, obj_d])
    assert gtd["ok"] is True
    assert gtd["objects"] == 2 and gtd["meshes"] == 2, gtd

    unwrapped_ptrs = []
    orig_exec = uv_exec_mod.MinimalUVExecutor.execute_unwrap.__func__

    @classmethod
    def _counting_unwrap(cls, obj, settings, margin_uv, use_seams=True, **kwargs):
        unwrapped_ptrs.append(obj.data.as_pointer())
        return orig_exec(cls, obj, settings, margin_uv, use_seams=use_seams, **kwargs)

    uv_exec_mod.MinimalUVExecutor.execute_unwrap = _counting_unwrap
    try:
        with _CaptureReport(addon.IntelligentUV_OT_Run) as cap:
            res = bpy.ops.intelligent_uv.run()
    finally:
        uv_exec_mod.MinimalUVExecutor.execute_unwrap = classmethod(orig_exec)

    assert res == {'FINISHED'}, res
    assert len(set(unwrapped_ptrs)) == 2, f"Expected 2 unique meshes unwrapped, got {unwrapped_ptrs}"
    assert len(unwrapped_ptrs) == 2, (
        f"Expected execute_unwrap called once per unique mesh (2), got {len(unwrapped_ptrs)}: {unwrapped_ptrs}"
    )

    uv_name = settings.uv_layer_name
    uv_a = [tuple(d.uv) for d in obj_a.data.uv_layers[uv_name].data]
    uv_b = [tuple(d.uv) for d in obj_b.data.uv_layers[uv_name].data]
    uv_c = [tuple(d.uv) for d in obj_c.data.uv_layers[uv_name].data]
    assert uv_a == uv_b == uv_c and len(uv_a) > 0

    texts = [msg for _lvl, msg in cap.messages]
    assert any("4 objects (2 unique meshes)" in t for t in texts), texts
    assert any("4 objects, 2 meshes" in t for t in texts), texts
    assert any("2 unique meshes" in t and "Global texel density target" in t for t in texts), texts


def test_only_linked_duplicates_skip_global_density_and_warn_scale():
    addon = _addon()
    _wipe()
    settings = _reset_settings()

    bpy.ops.mesh.primitive_cube_add(size=2.0, location=(0.0, 0.0, 0.0), calc_uvs=False)
    obj_a = bpy.context.object or bpy.context.view_layer.objects.active
    obj_a.name = "Inst_1"
    obj_a.scale = (1.0, 1.0, 1.0)
    for e in obj_a.data.edges:
        e.use_seam = False

    obj_b = bpy.data.objects.new("Inst_2", obj_a.data)
    obj_b.scale = (2.5, 1.0, 1.0)  # differing non-uniform scale
    bpy.context.scene.collection.objects.link(obj_b)

    obj_c = bpy.data.objects.new("Inst_3", obj_a.data)
    obj_c.scale = (1.0, 1.0, 1.0)
    bpy.context.scene.collection.objects.link(obj_c)

    bpy.context.view_layer.update()
    for obj in list(bpy.context.view_layer.objects):
        if obj is not None:
            obj.select_set(obj in (obj_a, obj_b, obj_c))
    bpy.context.view_layer.objects.active = obj_a
    bpy.context.view_layer.update()

    with _CaptureReport(addon.IntelligentUV_OT_Run) as cap:
        res = bpy.ops.intelligent_uv.run()

    assert res == {'FINISHED'}, res
    texts = [msg for _lvl, msg in cap.messages]
    warnings = [msg for lvl, msg in cap.messages if "WARNING" in lvl]
    assert any("3 objects (1 unique meshes)" in t for t in texts), texts
    assert any("3 objects, 1 meshes" in t for t in texts), texts
    assert not any("Global texel density target" in t for t in texts), texts
    assert any("differing non-uniform object scales" in w for w in warnings), warnings


TESTS = [
    test_linked_duplicates_unwrapped_once_per_unique_mesh,
    test_only_linked_duplicates_skip_global_density_and_warn_scale,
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
