# -*- coding: utf-8 -*-
"""Flipped UV / intra-island self-fold detection and auto-repair (Module 3).

A face whose UV polygon winds the opposite way around from its 3D face has a
negative signed shoelace area: it renders mirrored, and the previous metrics
could not see it, because a reflection preserves interior angles and absolute
area. This suite verifies:

- a clean unwrapped layout reports zero flipped faces;
- mirroring `u -> -u` on specific faces is detected with the exact face
  count, both on the RNA mesh path and on the bmesh path;
- `run_relief_cuts` repairs an island with artificially flipped UVs: the fold
  recedes without corrupting the rest of the layout;
- `run_pipeline` on a curved capsule mesh runs cleanly and propagates the
  flipped count into the pipeline report and the Last Run Summary;
- `DistortionResult` stays backward compatible: new fields default to zero
  and every existing attribute is untouched.

Usage:
    blender --factory-startup --background --python tests/test_flipped_uv.py

Last line: RISULTATO passati=X falliti=Y totale=N
"""

import importlib
import math
import os
import sys
import traceback
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PACKAGE = os.path.basename(ROOT)
sys.path.insert(0, os.path.dirname(ROOT))

import bmesh  # noqa: E402
import bpy  # noqa: E402

RESULTS = []


def module(name):
    return importlib.import_module(PACKAGE + "." + name)


def _drop(obj):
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


def _quad_mesh(name, uv_quads):
    """One disconnected 3D quad per UV quad: each face is its own island."""
    verts = []
    faces = []
    for index in range(len(uv_quads)):
        base = len(verts)
        z = float(index)
        verts.extend([
            (0.0, 0.0, z), (1.0, 0.0, z), (1.0, 1.0, z), (0.0, 1.0, z),
        ])
        faces.append([base, base + 1, base + 2, base + 3])

    mesh = bpy.data.meshes.new(name + "_mesh")
    mesh.from_pydata(verts, [], faces)
    mesh.update()

    uv = mesh.uv_layers.new(name="SmartUV")
    for poly in mesh.polygons:
        for k, li in enumerate(poly.loop_indices):
            uv.data[li].uv = uv_quads[poly.index][k]
    mesh.uv_layers.active = uv
    mesh.update()

    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


CLEAN_QUADS = (
    [(0.05, 0.05), (0.45, 0.05), (0.45, 0.45), (0.05, 0.45)],
    [(0.55, 0.05), (0.95, 0.05), (0.95, 0.45), (0.55, 0.45)],
    [(0.05, 0.55), (0.45, 0.55), (0.45, 0.95), (0.05, 0.95)],
    [(0.55, 0.55), (0.95, 0.55), (0.95, 0.95), (0.55, 0.95)],
)


def _mirror_u(obj, face_indices):
    """Inverts the u coordinate of the given faces: u -> -u."""
    uv = obj.data.uv_layers.get("SmartUV")
    assert uv is not None, "UV layer missing before mirroring"
    for fidx in face_indices:
        poly = obj.data.polygons[fidx]
        for li in poly.loop_indices:
            u, v = uv.data[li].uv
            uv.data[li].uv = (-u, v)
    obj.data.update()


def _flipped_indices(obj):
    uv = obj.data.uv_layers.get("SmartUV")
    assert uv is not None, "UV layer missing while measuring"
    return module("distortion").detect_flipped_faces(obj.data, uv)


def _analyze(obj):
    uv = obj.data.uv_layers.get("SmartUV")
    assert uv is not None, "UV layer missing for analysis"
    mesh_analysis = module("mesh_analysis").MeshAnalyzer.analyze(obj.data)
    return module("distortion").DistortionAnalyzer.analyze(
        obj.data, uv, mesh_analysis
    )


def test_clean_layout_has_no_flipped_faces():
    obj = _quad_mesh("iuv_flipped_clean", CLEAN_QUADS)
    try:
        assert _flipped_indices(obj) == [], (
            "Clean layout flagged as flipped: %s" % repr(_flipped_indices(obj))
        )
        result = _analyze(obj)
        assert result.ok, "Clean layout did not measure as ok"
        assert result.flipped_faces == 0, (
            "Clean layout reports flipped_faces=%s" % result.flipped_faces
        )
        assert result.flipped_face_indices == (), (
            "Clean layout reports flipped_face_indices=%s"
            % repr(result.flipped_face_indices)
        )
    finally:
        _drop(obj)


def test_detect_exact_flipped_count():
    # Mirror faces 1 and 2: exactly those must be reported, on both paths.
    flipped_in = [1, 2]
    obj = _quad_mesh("iuv_flipped_exact", CLEAN_QUADS)
    try:
        _mirror_u(obj, flipped_in)

        detected = _flipped_indices(obj)
        assert sorted(detected) == flipped_in, (
            "Expected faces %s flipped, got %s"
            % (repr(flipped_in), repr(detected))
        )

        result = _analyze(obj)
        assert result.flipped_faces == len(flipped_in), (
            "Analyzer counted %s flipped faces, expected %s"
            % (result.flipped_faces, len(flipped_in))
        )
        assert sorted(result.flipped_face_indices) == flipped_in, (
            "Analyzer flipped_face_indices %s, expected %s"
            % (repr(result.flipped_face_indices), repr(flipped_in))
        )
        # The mirrored faces keep their absolute area, so the layout still
        # measures as ok: the flipped count is the only witness.
        assert result.ok, "Mirrored layout lost its measurement"

        # bmesh path: same mesh through bmesh must report the same faces.
        bm = bmesh.new()
        bm.from_mesh(obj.data)
        uv_layer = bm.loops.layers.uv.active
        assert uv_layer is not None, "bmesh UV layer missing"
        bm_flipped = module("distortion").detect_flipped_faces(bm, uv_layer)
        assert sorted(bm_flipped) == flipped_in, (
            "bmesh path reported %s, expected %s"
            % (repr(bm_flipped), repr(flipped_in))
        )
        bm.free()
    finally:
        _drop(obj)


def test_backward_compatible_result():
    obj = _quad_mesh("iuv_flipped_compat", CLEAN_QUADS)
    try:
        result = module("distortion").DistortionResult()
        assert result.flipped_faces == 0, (
            "Default DistortionResult.flipped_faces is %s" % result.flipped_faces
        )
        assert result.flipped_face_indices == (), (
            "Default DistortionResult.flipped_face_indices is %s"
            % repr(result.flipped_face_indices)
        )
        assert result.summary(), "summary() failed on a default result"

        result = _analyze(obj)
        for attr in (
            "ok", "warnings", "density_min", "density_max", "density_mean",
            "density_deviation", "angle_error_mean", "angle_error_max",
            "faces_measured", "degenerate_faces", "overlapping_pairs",
            "nonfinite_faces", "partial",
        ):
            assert hasattr(result, attr), (
                "DistortionResult lost attribute '%s'" % attr
            )
        assert isinstance(result.flipped_faces, int), (
            "flipped_faces is not an int"
        )
        assert result.summary(), "summary() failed on a measured result"
    finally:
        _drop(obj)


def _grid_with_flipped_uvs(name):
    """One-island grid, unwrapped, with a few UVs deliberately mirrored."""
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    bpy.ops.mesh.primitive_grid_add(
        x_subdivisions=6, y_subdivisions=6, size=2.0, location=(0.0, 0.0, 0.0)
    )
    obj = bpy.context.object
    assert obj is not None and obj.type == "MESH", "Test grid not created"

    settings = bpy.context.scene.intelligent_uv_settings
    module("uv_executor").MinimalUVExecutor.execute_unwrap(
        obj=obj, settings=settings, margin_uv=0.01,
        use_seams=False, uv_layer_name="SmartUV",
    )

    face_count = len(obj.data.polygons)
    flipped_in = [i for i in range(face_count) if i % 7 == 3]
    assert flipped_in, "No faces chosen for mirroring"
    _mirror_u(obj, flipped_in)
    return obj, settings, flipped_in


def test_relief_cuts_repair_flipped_island():
    obj, settings, flipped_in = _grid_with_flipped_uvs("iuv_flipped_repair")
    try:
        before = _flipped_indices(obj)
        assert sorted(before) == flipped_in, (
            "Setup: expected faces %s flipped, got %s"
            % (repr(flipped_in), repr(before))
        )

        mesh_analysis = module("mesh_analysis").MeshAnalyzer.analyze(obj.data)
        assert getattr(mesh_analysis, "ok", False), "Mesh analysis failed"
        material_analysis = module("material_analysis").MaterialAnalyzer.analyze(obj)
        assert getattr(material_analysis, "ok", False), "Material analysis failed"
        seam_plan = module("seam_planning").SeamPlanner.plan(
            mesh_analysis, material_analysis, settings
        )
        assert getattr(seam_plan, "ok", False), "Seam plan failed"

        state = {
            "obj": obj,
            "settings": settings,
            "seam_plan": seam_plan,
            "mesh_analysis": mesh_analysis,
            "material_analysis": material_analysis,
            "margin_result": SimpleNamespace(
                margin_uv=0.01, margin_px=10.24, texture_resolution=1024
            ),
            "target_uv_layer": "SmartUV",
        }

        messages = []
        module("api").run_relief_cuts(
            obj, state, report=lambda level, msg: messages.append(str(msg))
        )

        uv = obj.data.uv_layers.get("SmartUV")
        assert uv is not None, "UV layer lost during repair"
        coords = [tuple(item.uv) for item in uv.data]
        assert len(coords) == len(obj.data.loops), "Loop count changed"
        assert all(math.isfinite(c) for uv_pair in coords for c in uv_pair), (
            "Repair produced non-finite UVs"
        )

        after = _flipped_indices(obj)
        assert len(after) < len(before), (
            "Repair did not reduce the flipped count: before=%s after=%s"
            % (repr(before), repr(after))
        )
        assert not after, (
            "Flipped faces survived the repair: %s" % repr(after)
        )
    finally:
        _drop(obj)


def test_pipeline_capsule_reports_flipped():
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    bpy.ops.mesh.primitive_uv_sphere_add(
        segments=24, ring_count=16, radius=0.5, location=(0.0, 0.0, 0.0)
    )
    obj = bpy.context.object
    assert obj is not None and obj.type == "MESH", "Capsule sphere not created"
    for v in obj.data.vertices:
        if v.co.z > 0.0:
            v.co.z += 0.5
        elif v.co.z < 0.0:
            v.co.z -= 0.5
    obj.data.update()

    module("api").clear_last_run_summary()
    try:
        settings = bpy.context.scene.intelligent_uv_settings
        result = module("api").run_pipeline(obj, settings=settings)
        assert result.get("ok"), "Capsule pipeline failed: %s" % repr(
            result.get("errors")
        )

        distortion = result.get("distortion")
        assert isinstance(distortion, dict), (
            "Pipeline report has no distortion dict"
        )
        assert "flipped_faces" in distortion, (
            "Pipeline distortion dict lacks 'flipped_faces'"
        )
        flipped = int(distortion["flipped_faces"])
        assert flipped >= 0, "Negative flipped count in the pipeline report"

        summary = module("api").LAST_RUN_SUMMARY
        assert "flipped" in summary, "Last Run Summary lacks 'flipped'"
        assert int(summary["flipped"]) == flipped, (
            "Summary flipped %s does not match the report %s"
            % (summary["flipped"], flipped)
        )
    finally:
        module("api").clear_last_run_summary()
        _drop(obj)


def main():
    addon = importlib.import_module(PACKAGE)
    addon.register()
    tests = [
        test_clean_layout_has_no_flipped_faces,
        test_detect_exact_flipped_count,
        test_backward_compatible_result,
        test_relief_cuts_repair_flipped_island,
        test_pipeline_capsule_reports_flipped,
    ]
    try:
        for test in tests:
            try:
                test()
                RESULTS.append({"test": test.__name__, "passed": True})
            except Exception:
                tb = traceback.format_exc()
                RESULTS.append({"test": test.__name__, "passed": False, "error": tb})
                print("".join(tb.strip().splitlines(keepends=True)[-10:]))
    finally:
        addon.unregister()
    passed = sum(result["passed"] for result in RESULTS)
    print(f"RISULTATO passati={passed} falliti={len(RESULTS) - passed} "
          f"totale={len(RESULTS)}")


main()
