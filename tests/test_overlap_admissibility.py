# -*- coding: utf-8 -*-
"""Headless verification of R8: self-consistent quality & overlap admissibility.

Run via Blender:
    blender --background --factory-startup --python tests/test_overlap_admissibility.py
"""

import importlib
import math
import os
import sys
import traceback
from types import SimpleNamespace

import bmesh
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


def test_mixed_finite_nonfinite_pipeline_reporting():
    _addon()
    api = importlib.import_module(PACKAGE + ".api")
    mesh_mod = importlib.import_module(PACKAGE + ".mesh_analysis")
    mat_mod = importlib.import_module(PACKAGE + ".material_analysis")
    seam_mod = importlib.import_module(PACKAGE + ".seam_planning")
    margin_mod = importlib.import_module(PACKAGE + ".margins")
    _wipe()

    mesh = bpy.data.meshes.new("MixedNonFiniteMesh")
    verts = [
        (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 1.0, 0.0), (0.0, 1.0, 0.0),
        (2.0, 0.0, 0.0), (3.0, 0.0, 0.0), (3.0, 1.0, 0.0), (2.0, 1.0, 0.0),
        (4.0, 0.0, 0.0), (5.0, 0.0, 0.0), (5.0, 1.0, 0.0), (4.0, 1.0, 0.0),
    ]
    faces = [[0, 1, 2, 3], [4, 5, 6, 7], [8, 9, 10, 11]]
    mesh.from_pydata(verts, [], faces)
    mesh.update()

    uv = mesh.uv_layers.new(name="SmartUV")
    mesh.uv_layers.active = uv
    quads = [
        [(0.05, 0.05), (0.45, 0.05), (0.45, 0.45), (0.05, 0.45)],
        [(0.55, 0.05), (0.95, 0.05), (0.95, 0.45), (0.55, 0.45)],
        [(float("nan"), 0.55), (0.45, 0.55), (0.45, 0.95), (0.05, 0.95)],
    ]
    for poly in mesh.polygons:
        for k, li in enumerate(poly.loop_indices):
            uv.data[li].uv = quads[poly.index][k]
    mesh.update()

    obj = bpy.data.objects.new("MixedNonFinite", mesh)
    bpy.context.scene.collection.objects.link(obj)
    settings = api.default_settings()
    settings.minimize_stretch = False
    settings.normalize_texel_density = False
    settings.orient_islands = False
    settings.target_coverage = 0.95

    ma = mesh_mod.MeshAnalyzer.analyze(obj.data)
    mata = mat_mod.MaterialAnalyzer.analyze(obj, ma)
    plan = seam_mod.SeamPlanner.plan(ma, mata, settings)
    margin_res = margin_mod.MarginCalculator.calculate(settings, ma, 3)

    state = {
        "obj": obj,
        "settings": settings,
        "mesh_analysis": ma,
        "material_analysis": mata,
        "seam_plan": plan,
        "margin_result": margin_res,
    }
    captured = []
    ok = api.run_native_pipeline(
        state, context=bpy.context,
        report=lambda lvl, msg: captured.append((lvl, msg)),
        skip_unwrap=True,
    )
    assert ok is True
    dist = state.get("distortion_result")
    assert dist is not None
    assert dist["ok"] is False
    assert dist["partial"] is True
    assert dist["nonfinite_faces"] == 1
    assert math.isfinite(dist["density_deviation"])
    assert any("non-finite" in msg.lower() for lvl, msg in captured if lvl == "WARNING")
    assert any("Packing —" in msg for _lvl, msg in captured)


def test_inadmissible_open_boundary_rejected_and_counted():
    _addon()
    dist_mod = importlib.import_module(PACKAGE + ".distortion")
    ie_mod = importlib.import_module(PACKAGE + ".island_extraction")
    _wipe()

    mesh = bpy.data.meshes.new("OpenBoundaryMesh")
    obj = bpy.data.objects.new("OpenBoundaryObj", mesh)
    bpy.context.scene.collection.objects.link(obj)

    bm = bmesh.new()
    uv_layer = bm.loops.layers.uv.new("SmartUV")

    # Island 0: closed square [0.1, 0.5]^2
    v0 = [bm.verts.new((u, v, 0.0)) for u, v in ((0.1, 0.1), (0.5, 0.1), (0.5, 0.5), (0.1, 0.5))]
    f0 = bm.faces.new(v0)
    for loop, pt in zip(f0.loops, ((0.1, 0.1), (0.5, 0.1), (0.5, 0.5), (0.1, 0.5))):
        loop[uv_layer].uv = pt

    # Island 1: 3 faces sharing one non-manifold 3D edge (a0, a1), so bulk
    # boundary extraction drops the count==3 edge and leaves an open boundary.
    a0 = bm.verts.new((0.2, 0.2, 1.0))
    a1 = bm.verts.new((0.4, 0.2, 1.0))
    a2 = bm.verts.new((0.4, 0.4, 1.0))
    a3 = bm.verts.new((0.2, 0.4, 1.0))
    a4 = bm.verts.new((0.3, 0.45, 1.5))
    f1 = bm.faces.new([a0, a1, a2])
    f2 = bm.faces.new([a1, a0, a3])
    f3 = bm.faces.new([a0, a1, a4])
    for loop, pt in zip(f1.loops, ((0.2, 0.2), (0.4, 0.2), (0.4, 0.4))):
        loop[uv_layer].uv = pt
    for loop, pt in zip(f2.loops, ((0.4, 0.2), (0.2, 0.2), (0.2, 0.4))):
        loop[uv_layer].uv = pt
    for loop, pt in zip(f3.loops, ((0.2, 0.2), (0.4, 0.2), (0.3, 0.45))):
        loop[uv_layer].uv = pt

    bm.normal_update()
    bm.to_mesh(mesh)
    bm.free()

    ia = ie_mod.IslandExtractor.analyze(obj)
    assert ia.ok and ia.island_count == 2
    uv = mesh.uv_layers["SmartUV"]
    detail = dist_mod.DistortionAnalyzer.find_real_overlaps_detailed(mesh, uv, ia)
    assert detail["checked"] == 1
    assert detail["discarded"] == 1, detail
    assert detail["overlaps"] == [], detail


def test_rifle_asset_overlap_agreement():
    gltf_path = os.path.join(
        ROOT, "_esperimenti", "assets", "bolt_action_rifle_7_62", "bolt_action_rifle_7_62_1k.gltf"
    )
    if not os.path.isfile(gltf_path):
        return  # Skip gracefully if optional asset is absent on CI

    _addon()
    api = importlib.import_module(PACKAGE + ".api")
    dist_mod = importlib.import_module(PACKAGE + ".distortion")
    ie_mod = importlib.import_module(PACKAGE + ".island_extraction")
    _wipe()

    bpy.ops.import_scene.gltf(filepath=gltf_path)
    meshes = [o for o in bpy.data.objects if o.type == 'MESH']
    assert len(meshes) == 7, f"Expected 7 rifle meshes, got {len(meshes)}"

    for obj in meshes:
        res = api.run_pipeline(obj, settings=api.default_settings())
        assert res["ok"] is True, f"Rifle mesh {obj.name} failed: {res['errors']}"
        ov = res["overlaps"]
        assert ov["real"] == 0, f"Unexpected false-positive overlap on {obj.name}: {ov}"

        # Independently check against exact triangle intersection on all bbox candidates
        ia = ie_mod.IslandExtractor.analyze(obj, settings=SimpleNamespace(uv_layer_name=res["uv_layer"]))
        uv_layer = obj.data.uv_layers.get(res["uv_layer"])
        detail = dist_mod.DistortionAnalyzer.find_real_overlaps_detailed(obj.data, uv_layer, ia)
        assert len(detail["overlaps"]) == ov["real"] == 0


def test_post_pack_overlap_detection_not_stale():
    _addon()
    api = importlib.import_module(PACKAGE + ".api")
    mesh_mod = importlib.import_module(PACKAGE + ".mesh_analysis")
    mat_mod = importlib.import_module(PACKAGE + ".material_analysis")
    seam_mod = importlib.import_module(PACKAGE + ".seam_planning")
    margin_mod = importlib.import_module(PACKAGE + ".margins")
    uv_exec = importlib.import_module(PACKAGE + ".uv_executor").MinimalUVExecutor
    _wipe()

    # Two separated UV islands before post-process; monkeypatched pack_islands
    # moves island 1 onto island 0 so only refreshed island bboxes catch it.
    mesh = bpy.data.meshes.new("PostPackOverlapMesh")
    verts = [
        (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 1.0, 0.0), (0.0, 1.0, 0.0),
        (3.0, 0.0, 0.0), (4.0, 0.0, 0.0), (4.0, 1.0, 0.0), (3.0, 1.0, 0.0),
    ]
    mesh.from_pydata(verts, [], [[0, 1, 2, 3], [4, 5, 6, 7]])
    mesh.update()
    uv = mesh.uv_layers.new(name="SmartUV")
    mesh.uv_layers.active = uv
    for li, pt in zip(mesh.polygons[0].loop_indices, ((0.05, 0.05), (0.45, 0.05), (0.45, 0.45), (0.05, 0.45))):
        uv.data[li].uv = pt
    for li, pt in zip(mesh.polygons[1].loop_indices, ((0.55, 0.05), (0.95, 0.05), (0.95, 0.45), (0.55, 0.45))):
        uv.data[li].uv = pt
    mesh.update()

    obj = bpy.data.objects.new("PostPackOverlap", mesh)
    bpy.context.scene.collection.objects.link(obj)
    settings = api.default_settings()
    settings.minimize_stretch = False
    settings.normalize_texel_density = False
    settings.orient_islands = False

    ma = mesh_mod.MeshAnalyzer.analyze(obj.data)
    mata = mat_mod.MaterialAnalyzer.analyze(obj, ma)
    plan = seam_mod.SeamPlanner.plan(ma, mata, settings)
    margin_res = margin_mod.MarginCalculator.calculate(settings, ma, 2)
    state = {
        "obj": obj,
        "settings": settings,
        "mesh_analysis": ma,
        "material_analysis": mata,
        "seam_plan": plan,
        "margin_result": margin_res,
    }

    orig_pack = uv_exec.pack_islands
    try:
        def _collide(cls, target_obj, *_args, **_kwargs):
            lay = target_obj.data.uv_layers["SmartUV"]
            for li, pt in zip(target_obj.data.polygons[1].loop_indices, ((0.05, 0.05), (0.45, 0.05), (0.45, 0.45), (0.05, 0.45))):
                lay.data[li].uv = pt
            return True, "collided"

        uv_exec.pack_islands = classmethod(_collide)
        ok = api.run_native_pipeline(state, context=bpy.context, skip_unwrap=True)
        assert ok is True
        assert state["overlap_summary"]["real"] == 1, state["overlap_summary"]
    finally:
        uv_exec.pack_islands = orig_pack


TESTS = [
    test_mixed_finite_nonfinite_pipeline_reporting,
    test_inadmissible_open_boundary_rejected_and_counted,
    test_rifle_asset_overlap_agreement,
    test_post_pack_overlap_detection_not_stale,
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
