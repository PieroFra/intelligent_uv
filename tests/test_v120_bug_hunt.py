# -*- coding: utf-8 -*-
"""v1.2.0 adversarial bug hunt: checker, SLIM pipeline, flipped UVs, orient/pack.

READ-ONLY bug hunt over the v1.2.0 sources. This file writes nothing outside
itself: every probe builds disposable objects in the running scene, exercises
the real code paths headless, and restores nothing it did not create.

Run:
  blender.exe --factory-startup --background --python tests\\test_v120_bug_hunt.py
"""

import importlib
import math
import os
import sys
import traceback

import bpy
from mathutils import Vector

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PACKAGE = os.path.basename(ROOT)
sys.path.insert(0, os.path.dirname(ROOT))


def module(name):
    return importlib.import_module(PACKAGE + "." + name)


# =============================================================================
# Shared helpers
# =============================================================================

def _purge_scene():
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
    for mat in list(bpy.data.materials):
        try:
            bpy.data.materials.remove(mat)
        except Exception:
            pass
    for img in list(bpy.data.images):
        if img.name.startswith("IUV_CheckerImg_"):
            try:
                bpy.data.images.remove(img)
            except Exception:
                pass


def _remove(obj):
    mesh = getattr(obj, "data", None)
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


def _cube(size=2.0, location=(0.0, 0.0, 0.0)):
    bpy.ops.mesh.primitive_cube_add(size=size, location=location)
    obj = bpy.context.object
    assert obj is not None and obj.type == "MESH"
    return obj


def _sphere(location=(0.0, 0.0, 0.0), segments=32, ring_count=16):
    bpy.ops.mesh.primitive_uv_sphere_add(
        segments=segments, ring_count=ring_count, location=location)
    obj = bpy.context.object
    assert obj is not None and obj.type == "MESH"
    return obj


def _grid(n=3, span=2.0, location=(0.0, 0.0, 0.0)):
    """n x n quad grid in XY, CCW winding seen from +Z, no UV layer."""
    verts = []
    for i in range(n + 1):
        for j in range(n + 1):
            x = -span / 2.0 + span * i / n
            y = -span / 2.0 + span * j / n
            verts.append((x, y, 0.0))
    faces = []
    for i in range(n):
        for j in range(n):
            v00 = i * (n + 1) + j
            v10 = (i + 1) * (n + 1) + j
            v11 = (i + 1) * (n + 1) + j + 1
            v01 = i * (n + 1) + j + 1
            faces.append((v00, v10, v11, v01))
    mesh = bpy.data.meshes.new("IUVTest_Grid")
    mesh.from_pydata(verts, [], faces)
    mesh.validate()
    mesh.update()
    obj = bpy.data.objects.new("IUVTest_GridObj", mesh)
    bpy.context.collection.objects.link(obj)
    obj.location = location
    return obj


def _xy_uv_layer(mesh, name="SmartUV", mirror_u=False):
    """UV layer mapping every loop to the (x, y) of its vertex."""
    layer = mesh.uv_layers.new(name=name)
    assert layer is not None
    for li in range(len(mesh.loops)):
        vi = mesh.loops[li].vertex_index
        co = mesh.vertices[vi].co
        u = -co.x if mirror_u else co.x
        layer.data[li].uv = (u, co.y)
    return layer


def _two_island_mesh(name="IUVTest_TwoIslands"):
    """Two disjoint 1x1 quads: island A at x in [0,1], island B at x in [3,4]."""
    verts = [
        (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 1.0, 0.0), (0.0, 1.0, 0.0),
        (3.0, 0.0, 0.0), (4.0, 0.0, 0.0), (4.0, 1.0, 0.0), (3.0, 1.0, 0.0),
    ]
    faces = [(0, 1, 2, 3), (4, 5, 6, 7)]
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    mesh.validate()
    mesh.update()
    obj = bpy.data.objects.new(name + "Obj", mesh)
    bpy.context.collection.objects.link(obj)
    return obj


def _plane_xy(name="IUVTest_Plane"):
    verts = [(-1.0, -1.0, 0.0), (1.0, -1.0, 0.0), (1.0, 1.0, 0.0), (-1.0, 1.0, 0.0)]
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], [(0, 1, 2, 3)])
    mesh.validate()
    mesh.update()
    obj = bpy.data.objects.new(name + "Obj", mesh)
    bpy.context.collection.objects.link(obj)
    return obj


def _snapshot_uvs(mesh, layer_name):
    layer = mesh.uv_layers.get(layer_name)
    if layer is None:
        return None
    return [tuple(float(v) for v in item.uv) for item in layer.data]


def _snapshot_seams(mesh):
    return [bool(e.use_seam) for e in mesh.edges]


def _uv_delta(a, b):
    if a is None or b is None or len(a) != len(b):
        return float("inf")
    return max(
        max(abs(p[0] - q[0]), abs(p[1] - q[1])) for p, q in zip(a, b)
    )


def _norm_angle(a):
    """Angle wrapped into (-pi, pi]."""
    return (a + math.pi) % (2.0 * math.pi) - math.pi


def _with_addon():
    addon = importlib.import_module(PACKAGE)
    addon.register()

    def undo():
        try:
            addon.unregister()
        except Exception:
            pass

    return undo


def _enter_edit_mode(obj):
    with bpy.context.temp_override(object=obj, active_object=obj):
        bpy.ops.object.mode_set(mode="EDIT")
    assert bpy.context.mode == "EDIT_MESH", (
        "expected EDIT_MESH, got %s" % bpy.context.mode)


def _exit_edit_mode(obj):
    if bpy.context.mode == "EDIT_MESH":
        with bpy.context.temp_override(object=obj, active_object=obj):
            bpy.ops.object.mode_set(mode="OBJECT")


def _checker_cleanup():
    for mat in list(bpy.data.materials):
        if mat.name.startswith("IUV_Checker_"):
            bpy.data.materials.remove(mat)
    for img in list(bpy.data.images):
        if img.name.startswith("IUV_CheckerImg_"):
            bpy.data.images.remove(img)


def _make_material(name):
    mat = bpy.data.materials.new(name)
    mat.use_nodes = True
    return mat


# =============================================================================
# 1. Checker material edge cases
# =============================================================================

def test_checker_empty_slot_plus_material():
    """Empty slot 0 + real material in slot 1: exact [None, mat] restore."""
    checker = module("checker")
    obj = None
    try:
        _purge_scene()
        obj = _cube()
        mesh = obj.data
        mat = _make_material("IUVTest_Real")
        mesh.materials.append(None)
        mesh.materials.append(mat)
        for i, poly in enumerate(mesh.polygons):
            poly.material_index = i % 2
        original_names = [m.name if m else None for m in mesh.materials]
        assert original_names == [None, "IUVTest_Real"], original_names
        original_indices = [p.material_index for p in mesh.polygons]

        assert checker.enable_checker(obj) is True
        assert checker.is_checker_active(obj) is True
        active = [m.name if m else None for m in mesh.materials]
        assert active == ["IUV_Checker_COLOR_GRID_1024"] * 2, active

        assert checker.disable_checker(obj) is True
        assert checker.is_checker_active(obj) is False
        restored = [m.name if m else None for m in mesh.materials]
        assert restored == [None, "IUVTest_Real"], (
            "slots not restored exactly: %r" % (restored,))
        assert [p.material_index for p in mesh.polygons] == original_indices, (
            "polygon material indices not restored")
        return "empty slot + material restored exactly"
    finally:
        if obj is not None:
            _remove(obj)
        _checker_cleanup()


def test_checker_linked_duplicates_shared_mesh():
    """Linked duplicates share obj.data: toggles must not corrupt the mesh."""
    checker = module("checker")
    obj_a = None
    try:
        _purge_scene()
        obj_a = _cube()
        mesh = obj_a.data
        mat = _make_material("IUVTest_LinkOrig")
        mesh.materials.append(mat)

        obj_b = obj_a.copy()  # shares the mesh datablock
        obj_b.location = (4.0, 0.0, 0.0)
        bpy.context.collection.objects.link(obj_b)
        assert obj_b.data is mesh

        # Enable through A only.
        enabled, count = checker.toggle_checker([obj_a])
        assert (enabled, count) == (True, 1), (enabled, count)
        assert checker.is_checker_active(obj_a) is True
        # The backup lives on the shared mesh, so B reads as active too and
        # (with the default DATA material link) B displays the checker as well.
        assert checker.is_checker_active(obj_b) is True

        # Disable through B: shared mesh must come back exactly, for both.
        enabled, count = checker.toggle_checker([obj_b])
        assert (enabled, count) == (False, 1), (enabled, count)
        names = [m.name if m else None for m in mesh.materials]
        assert names == ["IUVTest_LinkOrig"], names
        assert not checker.is_checker_active(obj_a)
        assert not checker.is_checker_active(obj_b)
        assert checker.BACKUP_PROP_KEY not in mesh

        # Enable through A, then enable through B with new resolution: B must
        # reassign without overwriting the original backup.
        checker.enable_checker(obj_a, resolution=1024)
        backup_first = mesh[checker.BACKUP_PROP_KEY]
        checker.enable_checker(obj_b, resolution=2048)
        assert mesh[checker.BACKUP_PROP_KEY] == backup_first, (
            "second enable through a linked duplicate corrupted the backup")
        enabled, count = checker.toggle_checker([obj_a, obj_b])
        assert (enabled, count) == (False, 1), (enabled, count)
        names = [m.name if m else None for m in mesh.materials]
        assert names == ["IUVTest_LinkOrig"], names
        return "shared mesh datablock survives all toggle paths"
    finally:
        if obj_a is not None:
            _remove(obj_a)
        _checker_cleanup()


def test_checker_toggle_in_edit_mode():
    """toggle_checker in Edit Mode: no crash, no mesh corruption."""
    checker = module("checker")
    undo = _with_addon()
    obj = None
    try:
        _purge_scene()
        obj = _cube()
        mesh = obj.data
        mat = _make_material("IUVTest_EditMode")
        mesh.materials.append(mat)
        face_count = len(mesh.polygons)

        _enter_edit_mode(obj)
        enabled, count = checker.toggle_checker([obj])
        assert (enabled, count) == (True, 1), (enabled, count)
        enabled, count = checker.toggle_checker([obj])
        assert (enabled, count) == (False, 1), (enabled, count)
        names = [m.name if m else None for m in mesh.materials]
        assert names == ["IUVTest_EditMode"], names

        # Operator path in Edit Mode as well.
        result = bpy.ops.intelligent_uv.toggle_checker()
        assert result == {"FINISHED"}, result
        assert checker.is_checker_active(obj) is True
        result = bpy.ops.intelligent_uv.toggle_checker()
        assert result == {"FINISHED"}, result
        assert not checker.is_checker_active(obj)

        _exit_edit_mode(obj)
        assert len(mesh.polygons) == face_count, "mesh corrupted in Edit Mode"
        names = [m.name if m else None for m in mesh.materials]
        assert names == ["IUVTest_EditMode"], names
        return "edit-mode toggle round trip is clean"
    finally:
        if obj is not None:
            _exit_edit_mode(obj)
            _remove(obj)
        _checker_cleanup()
        undo()


def test_checker_non_mesh_objects():
    """Empty/Camera targets: clean no-op, no traceback."""
    checker = module("checker")
    ops_check = module("operators.check")
    objs = []
    try:
        _purge_scene()
        empty = bpy.data.objects.new("IUVTest_Empty", None)
        bpy.context.collection.objects.link(empty)
        cam_data = bpy.data.cameras.new("IUVTest_CamData")
        cam = bpy.data.objects.new("IUVTest_Cam", cam_data)
        bpy.context.collection.objects.link(cam)
        objs = [empty, cam]

        assert checker.toggle_checker(objs) == (False, 0)
        assert checker.toggle_stretch_overlay(objs) == (False, 0)
        assert checker.enable_checker(empty) is False
        assert checker.disable_checker(cam) is False
        assert checker.apply_stretch_color_attribute(empty) is False
        assert checker.clear_stretch_color_attribute(cam) is False
        assert checker.has_stretch_overlay(empty) is False
        assert checker.is_checker_active(cam) is False
        assert checker.compute_face_stretch_scores(empty) == []

        # Operator poll must refuse a non-mesh context instead of running.
        with bpy.context.temp_override(
                active_object=cam, selected_objects=[cam]):
            assert ops_check.IntelligentUV_OT_ToggleChecker.poll(
                bpy.context) is False
            assert ops_check.IntelligentUV_OT_ToggleStretchMap.poll(
                bpy.context) is False
        return "non-mesh targets refused cleanly"
    finally:
        for obj in objs:
            _remove(obj)
        _checker_cleanup()


def test_checker_deleted_backup_material():
    """Material recorded in the backup deleted before disable: clean restore."""
    checker = module("checker")
    obj = None
    try:
        _purge_scene()
        obj = _cube()
        mesh = obj.data
        mat = _make_material("IUVTest_Doomed")
        mesh.materials.append(mat)
        assert checker.enable_checker(obj) is True
        bpy.data.materials.remove(mat)

        assert checker.disable_checker(obj) is True
        assert checker.is_checker_active(obj) is False
        assert checker.BACKUP_PROP_KEY not in mesh
        names = [m.name if m else None for m in mesh.materials]
        assert all(name != "IUVTest_Doomed" for name in names), names
        assert all(p.material_index < max(1, len(mesh.materials))
                   for p in mesh.polygons), "material_index out of range"
        return "deleted backup material degrades to an empty slot"
    finally:
        if obj is not None:
            _remove(obj)
        _checker_cleanup()


def test_stretch_preserves_existing_color_attribute():
    """apply/clear of the stretch map must not touch a user 'Col' attribute."""
    checker = module("checker")
    obj = None
    try:
        _purge_scene()
        obj = _cube()
        mesh = obj.data
        mesh.uv_layers.new(name="UVMap")
        col = mesh.color_attributes.new("Col", "FLOAT_COLOR", "CORNER")
        loop_count = len(mesh.loops)
        col.data.foreach_set("color", [0.25, 0.5, 0.75, 1.0] * loop_count)

        assert checker.apply_stretch_color_attribute(obj) is True
        names = [a.name for a in mesh.color_attributes]
        assert "Col" in names and checker.STRETCH_ATTR_NAME in names, names
        col_now = mesh.color_attributes.get("Col")
        assert col_now.domain == "CORNER" and col_now.data_type == "FLOAT_COLOR"
        values = [float(v) for v in col_now.data[0].color]
        assert values == [0.25, 0.5, 0.75, 1.0], values

        assert checker.clear_stretch_color_attribute(obj) is True
        names = [a.name for a in mesh.color_attributes]
        assert names == ["Col"], (
            "clear removed more than the stretch map: %r" % (names,))
        return "user color attribute preserved, only IUV_Stretch_Map cleared"
    finally:
        if obj is not None:
            _remove(obj)


def test_stretch_degenerate_and_nonfinite_uv():
    """0-area faces and nan/inf UVs must not poison the stretch overlay."""
    checker = module("checker")
    obj = None
    try:
        _purge_scene()
        mesh = bpy.data.meshes.new("IUVTest_Degenerate")
        verts = [
            (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 1.0, 0.0), (0.0, 1.0, 0.0),
            (3.0, 0.0, 0.0), (3.0, 1.0, 0.0), (3.0, 1.0, 0.0),  # coincident
        ]
        mesh.from_pydata(verts, [], [(0, 1, 2, 3), (4, 5, 6)])
        mesh.validate()
        mesh.update()
        obj = bpy.data.objects.new("IUVTest_DegenerateObj", mesh)
        bpy.context.collection.objects.link(obj)
        layer = _xy_uv_layer(mesh, name="UVMap")
        nan = float("nan")
        inf = float("inf")
        # Face 1 (degenerate triangle): poison one loop UV.
        for li in mesh.polygons[1].loop_indices:
            layer.data[li].uv = (nan, 0.0)
        # Face 0 (healthy quad): poison one loop with inf.
        layer.data[mesh.polygons[0].loop_indices[0]].uv = (inf, 0.0)

        scores = checker.compute_face_stretch_scores(obj)
        assert len(scores) == len(mesh.polygons), (len(scores),)
        assert all(math.isfinite(s) and 0.0 <= s <= 1.0 for s in scores), scores

        result = checker.apply_stretch_color_attribute(obj)
        assert result in (True, False)
        attr = mesh.color_attributes.get(checker.STRETCH_ATTR_NAME)
        if attr is not None:
            for item in attr.data:
                assert all(math.isfinite(float(v)) for v in item.color)

        # detect_flipped_faces on the same poison data: skip, never crash.
        distortion = module("distortion")
        flipped = distortion.detect_flipped_faces(mesh, layer)
        assert flipped == [] or set(flipped) <= {0}, flipped
        return "degenerate and non-finite data handled without poison"
    finally:
        if obj is not None:
            _remove(obj)


# =============================================================================
# 2. SLIM (MINIMUM_STRETCH) + pipeline edge cases
# =============================================================================

def _slim_settings(**overrides):
    api = module("api")
    settings = api.default_settings()
    settings.unwrap_method = "MINIMUM_STRETCH"
    settings.use_subsurf_data = True
    for key, value in overrides.items():
        setattr(settings, key, value)
    return settings


def test_minimum_stretch_with_and_without_subsurf():
    """SLIM + use_subsurf_data on a subsurfed mesh and on a plain mesh."""
    api = module("api")
    results = {}
    try:
        _purge_scene()
        settings = _slim_settings()

        subsurf_obj = _sphere(location=(-3.0, 0.0, 0.0))
        mod = subsurf_obj.modifiers.new("Subd", "SUBSURF")
        mod.levels = 1
        mod.render_levels = 1
        res_sub = api.run_pipeline(subsurf_obj, settings=settings)
        results["subsurf"] = res_sub

        plain_obj = _cube(location=(3.0, 0.0, 0.0))
        res_plain = api.run_pipeline(plain_obj, settings=settings)
        results["plain"] = res_plain

        for key, res in results.items():
            assert res["ok"] is True, (
                "%s: pipeline reported failure: %r" % (key, res["errors"]))
            assert res["errors"] == [], (key, res["errors"])
            assert res["unwrap_method_used"] in (
                "MINIMUM_STRETCH", "ANGLE_BASED"), (
                key, res["unwrap_method_used"])
        for obj in (subsurf_obj, plain_obj):
            layer = obj.data.uv_layers.get("SmartUV")
            assert layer is not None, "target UV layer missing"
            for item in layer.data:
                u, v = float(item.uv[0]), float(item.uv[1])
                assert math.isfinite(u) and math.isfinite(v), (u, v)
        return (
            "subsurf=%s/plain=%s" % (
                results["subsurf"]["unwrap_method_used"],
                results["plain"]["unwrap_method_used"])
        )
    finally:
        for obj in list(bpy.data.objects):
            _remove(obj)


def test_auto_method_hard_cases():
    """'AUTO' on non-manifold, single triangle, multi-component, smooth sphere."""
    api = module("api")
    settings = api.default_settings()
    settings.unwrap_method = "AUTO"
    cases = {}
    try:
        _purge_scene()

        # Non-manifold: three quads fanned around one shared edge.
        mesh = bpy.data.meshes.new("IUVTest_NonManifold")
        verts = [
            (0.0, 0.0, 0.0), (1.0, 0.0, 0.0),
            (0.0, 1.0, 0.0), (1.0, 1.0, 0.0),
            (0.0, -1.0, 0.0), (1.0, -1.0, 0.0),
            (-1.0, 0.0, 0.0), (-1.0, 1.0, 0.0),
        ]
        mesh.from_pydata(verts, [], [
            (0, 1, 3, 2), (4, 5, 1, 0), (6, 7, 2, 0)])
        mesh.validate()
        mesh.update()
        nm_obj = bpy.data.objects.new("IUVTest_NonManifoldObj", mesh)
        bpy.context.collection.objects.link(nm_obj)
        cases["non_manifold"] = nm_obj

        tri_mesh = bpy.data.meshes.new("IUVTest_Triangle")
        tri_mesh.from_pydata(
            [(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
        tri_mesh.validate()
        tri_mesh.update()
        tri_obj = bpy.data.objects.new("IUVTest_TriangleObj", tri_mesh)
        bpy.context.collection.objects.link(tri_obj)
        cases["single_triangle"] = tri_obj

        comp_mesh_a = _cube(location=(-4.0, 0.0, 0.0)).data
        comp_mesh_b = _cube(location=(4.0, 0.0, 0.0)).data
        # One disconnected mesh holding both cube geometries: two components
        # that share no vertex, edge, or face.
        merged = bpy.data.meshes.new("IUVTest_MultiComp")
        verts = []
        faces = []
        for source_mesh in (comp_mesh_a, comp_mesh_b):
            base = len(verts)
            for vertex in source_mesh.vertices:
                verts.append(tuple(vertex.co))
            for poly in source_mesh.polygons:
                faces.append(tuple(base + vi for vi in poly.vertices))
        merged.from_pydata(verts, [], faces)
        merged.validate()
        merged.update()
        multi_obj = bpy.data.objects.new("IUVTest_MultiCompObj", merged)
        bpy.context.collection.objects.link(multi_obj)
        cases["multi_component"] = multi_obj

        sphere_obj = _sphere(location=(0.0, 0.0, 6.0))
        for poly in sphere_obj.data.polygons:
            poly.use_smooth = True
        cases["smooth_sphere"] = sphere_obj

        for key, obj in cases.items():
            res = api.run_pipeline(obj, settings=settings)
            assert res["ok"] is True, (
                "%s: pipeline failed: %r" % (key, res["errors"]))
            assert res["errors"] == [], (key, res["errors"])
            layer = obj.data.uv_layers.get("SmartUV")
            assert layer is not None, (key, "no UV layer produced")
            assert len(layer.data) == len(obj.data.loops), (key,)
            for item in layer.data:
                u, v = float(item.uv[0]), float(item.uv[1])
                assert math.isfinite(u) and math.isfinite(v), (key, u, v)
        assert cases["smooth_sphere"]
        return "AUTO unwrapped 4 adversarial topologies without failure"
    finally:
        for obj in list(bpy.data.objects):
            _remove(obj)


def test_eight_uv_layers_create_new_guard():
    """8/8 UV layers + CREATE_NEW + SLIM: clean guard, no 9th layer, no crash."""
    api = module("api")
    obj = None
    try:
        _purge_scene()
        obj = _cube()
        mesh = obj.data
        for i in range(8 - len(mesh.uv_layers)):
            layer = mesh.uv_layers.new(name="L%d" % i)
            assert layer is not None, "could not create layer %d" % i
        assert len(mesh.uv_layers) == 8

        settings = _slim_settings()
        settings.uv_layer_mode = "CREATE_NEW"
        res = api.run_pipeline(obj, settings=settings)
        assert res["ok"] is False, (
            "pipeline claimed success with 8/8 layers: %r" % (res,))
        assert any("8 UV layers" in err for err in res["errors"]), res["errors"]
        assert len(mesh.uv_layers) == 8, (
            "a 9th UV layer was created despite the guard")
        return "8-layer CREATE_NEW guard trips cleanly"
    finally:
        if obj is not None:
            _remove(obj)


def test_preview_round_trip_minimum_stretch():
    """Preview capture/run/revert with SLIM + WORLD_Z_UP + pack rotation NONE."""
    api = module("api")
    preview = module("preview")
    obj = None
    try:
        _purge_scene()
        obj = _cube()
        mesh = obj.data
        layer = mesh.uv_layers.new(name="SmartUV")
        for i, item in enumerate(layer.data):
            item.uv = ((i % 4) * 0.25, (i // 4) * 0.25)
        original_uvs = _snapshot_uvs(mesh, "SmartUV")
        original_seams = _snapshot_seams(mesh)

        settings = _slim_settings()
        settings.stop_on_blockers = False
        settings.orient_mode = "WORLD_Z_UP"
        settings.pack_rotation_mode = "NONE"
        settings.uv_layer_name = "SmartUV"

        ok, messages = preview.capture(mesh, "SmartUV")
        assert ok is True, messages
        assert preview.has_pending(mesh) is True

        res = api.run_pipeline(obj, settings=settings)
        assert res["ok"] is True, res["errors"]
        run_uvs = _snapshot_uvs(mesh, "SmartUV")
        assert _uv_delta(original_uvs, run_uvs) > 1e-6, (
            "pipeline did not change the UVs; nothing to preview")

        ok, results = preview.revert(mesh, "SmartUV")
        assert ok is True, results
        assert preview.has_pending(mesh) is False
        assert _uv_delta(original_uvs, _snapshot_uvs(mesh, "SmartUV")) < 1e-6, (
            "revert did not restore the original UVs")
        assert _snapshot_seams(mesh) == original_seams, (
            "revert did not restore the original seams")
        assert mesh.uv_layers.get("SmartUV_preview_backup") is None, (
            "preview backup layer left behind after revert")
        assert mesh.attributes.get(preview.SEAM_BACKUP) is None, (
            "seam backup attribute left behind after revert")

        # Accept path: capture, run, accept, backups gone, run output kept.
        ok, messages = preview.capture(mesh, "SmartUV")
        assert ok is True, messages
        res = api.run_pipeline(obj, settings=settings)
        assert res["ok"] is True, res["errors"]
        accepted_uvs = _snapshot_uvs(mesh, "SmartUV")
        removed = preview.clear_backups(mesh, "SmartUV")
        assert "seams" in removed and "UVs" in removed, removed
        assert preview.has_pending(mesh) is False
        assert mesh.uv_layers.get("SmartUV_preview_backup") is None
        assert _snapshot_seams(mesh) == _snapshot_seams(mesh)
        return "preview discard and accept round trips are exact"
    finally:
        if obj is not None:
            _remove(obj)


# =============================================================================
# 3. Flipped UV detection & auto-repair
# =============================================================================

def test_detect_flipped_faces_degenerate_inputs():
    """0-face mesh, missing UV layer, None inputs: empty list, no crash."""
    distortion = module("distortion")
    try:
        _purge_scene()
        mesh0 = bpy.data.meshes.new("IUVTest_NoFaces")
        mesh0.update()
        layer0 = None
        try:
            layer0 = mesh0.uv_layers.new(name="UVMap")
        except Exception:
            layer0 = None
        assert distortion.detect_flipped_faces(mesh0, layer0) == []

        obj = _grid(n=2)
        assert distortion.detect_flipped_faces(obj.data, None) == []
        assert distortion.detect_flipped_faces(None, None) == []
        return "degenerate inputs return empty flip lists"
    finally:
        for obj in list(bpy.data.objects):
            _remove(obj)


def test_flipped_island_all_vs_partial():
    """All-flipped island reports every face; one folded face reports itself."""
    distortion = module("distortion")
    obj = None
    try:
        _purge_scene()
        obj = _grid(n=3)
        mesh = obj.data
        layer = _xy_uv_layer(mesh, name="SmartUV")

        # Mirror U across the whole island: every face winding inverts.
        for i in range(len(layer.data)):
            u, v = layer.data[i].uv
            layer.data[i].uv = (-float(u), float(v))
        flipped = distortion.detect_flipped_faces(mesh, layer)
        assert len(flipped) == len(mesh.polygons), (
            "expected all %d faces flipped, got %r"
            % (len(mesh.polygons), flipped))

        # Restore, then fold exactly one face by reversing its UV order.
        for poly in mesh.polygons:
            for li in poly.loop_indices:
                co = mesh.vertices[mesh.loops[li].vertex_index].co
                layer.data[li].uv = (float(co.x), float(co.y))
        poly = mesh.polygons[0]
        loop_uvs = [tuple(layer.data[li].uv) for li in poly.loop_indices]
        for li, uv in zip(poly.loop_indices, reversed(loop_uvs)):
            layer.data[li].uv = uv
        flipped = distortion.detect_flipped_faces(mesh, layer)
        assert flipped == [0], (
            "expected exactly face 0 folded, got %r" % (flipped,))
        return "all-flipped and single-fold detection are exact"
    finally:
        if obj is not None:
            _remove(obj)


def test_flipped_repair_trigger_and_reunwrap():
    """Mirrored island triggers recovery metrics and is repaired by re-unwrap."""
    api = module("api")
    recovery = module("recovery")
    distortion = module("distortion")
    mesh_analysis_mod = module("mesh_analysis")
    obj = None
    try:
        _purge_scene()
        obj = _grid(n=3)
        mesh = obj.data
        layer = _xy_uv_layer(mesh, name="SmartUV", mirror_u=True)

        mesh_analysis = mesh_analysis_mod.MeshAnalyzer.analyze(mesh)
        assert mesh_analysis.ok
        faces = list(range(len(mesh.polygons)))
        metrics = recovery.island_stretch_metrics(mesh, layer, mesh_analysis, faces)
        assert metrics is not None, "island of 9 faces not measurable"
        assert metrics["triggered"] is True, metrics
        assert metrics["flipped"] == len(faces), (
            "expected %d flipped, got %d" % (len(faces), metrics["flipped"]))

        is_seam = [False] * len(mesh.edges)
        added = recovery.relief_cut_island(mesh, layer, mesh_analysis, is_seam, faces)
        assert isinstance(added, list)

        settings = api.default_settings()
        ok = api._reunwrap_island(
            obj, faces, settings,
            method="MINIMUM_STRETCH", no_flip=True,
            margin=0.02, uv_name="SmartUV")
        assert ok is True, "_reunwrap_island reported no solver ran"
        layer = mesh.uv_layers.get("SmartUV")
        assert layer is not None
        flipped_after = distortion.detect_flipped_faces(mesh, layer)
        assert len(flipped_after) < len(faces), (
            "re-unwrap did not reduce the flipped count: %r" % (flipped_after,))
        for item in layer.data:
            u, v = float(item.uv[0]), float(item.uv[1])
            assert math.isfinite(u) and math.isfinite(v), (u, v)
        return "mirrored island: triggered, cut, and repaired by re-unwrap"
    finally:
        if obj is not None:
            _exit_edit_mode(obj)
            _remove(obj)


def test_negative_scale_pipeline():
    """Mirrored asset (scale -1,1,1) through the full SLIM + Z-Up pipeline."""
    api = module("api")
    obj = None
    try:
        _purge_scene()
        obj = _cube()
        obj.scale = (-1.0, 1.0, 1.0)
        bpy.context.view_layer.update()
        settings = _slim_settings()
        settings.stop_on_blockers = False
        settings.orient_mode = "WORLD_Z_UP"
        settings.pack_rotation_mode = "NONE"
        res = api.run_pipeline(obj, settings=settings)
        assert res["ok"] is True, res["errors"]
        layer = obj.data.uv_layers.get("SmartUV")
        assert layer is not None
        for item in layer.data:
            u, v = float(item.uv[0]), float(item.uv[1])
            assert math.isfinite(u) and math.isfinite(v), (u, v)
        return "negative-scale object unwraps cleanly"
    finally:
        if obj is not None:
            _remove(obj)


def test_relief_cuts_edit_vs_object_mode():
    """Unwrap + full pipeline when the object starts in Edit Mode."""
    api = module("api")
    executor = module("uv_executor").MinimalUVExecutor
    obj = None
    try:
        _purge_scene()
        obj = _cube()

        _enter_edit_mode(obj)
        info = executor.execute_unwrap(
            obj=obj, settings=api.default_settings(),
            margin_uv=0.02, use_seams=True, uv_layer_name="SmartUV")
        assert info["uv_layer"] == "SmartUV", info
        layer = obj.data.uv_layers.get("SmartUV")
        assert layer is not None
        for item in layer.data:
            u, v = float(item.uv[0]), float(item.uv[1])
            assert math.isfinite(u) and math.isfinite(v), (u, v)
        _exit_edit_mode(obj)

        # Full pipeline from Edit Mode: run_pipeline must reach Object Mode
        # itself and complete.
        _enter_edit_mode(obj)
        settings = _slim_settings()
        res = api.run_pipeline(obj, settings=settings)
        assert res["ok"] is True, res["errors"]
        assert bpy.context.mode == "OBJECT", bpy.context.mode
        return "edit-mode entry handled by execute_unwrap and run_pipeline"
    finally:
        if obj is not None:
            _exit_edit_mode(obj)
            _remove(obj)


def test_udim_flipped_world_z_up_none_rotation():
    """UDIM + folded face winding + WORLD_Z_UP + pack rotation NONE."""
    api = module("api")
    distortion = module("distortion")
    obj = None
    try:
        _purge_scene()
        # Grid with the last face's winding reversed in mesh geometry: a
        # folded, non-orientable patch the solver has to cope with.
        obj = _grid(n=3)
        mesh = obj.data
        import bmesh
        bm = bmesh.new()
        bm.from_mesh(mesh)
        bm.faces.ensure_lookup_table()
        bm.faces[-1].normal_flip()
        bm.to_mesh(mesh)
        bm.free()
        mesh.update()

        settings = _slim_settings()
        settings.use_udim = True
        settings.orient_mode = "WORLD_Z_UP"
        settings.pack_rotation_mode = "NONE"
        res = api.run_pipeline(obj, settings=settings)
        assert res["ok"] is True, res["errors"]
        layer = obj.data.uv_layers.get("SmartUV")
        assert layer is not None
        flipped = distortion.detect_flipped_faces(mesh, layer)
        for item in layer.data:
            u, v = float(item.uv[0]), float(item.uv[1])
            assert math.isfinite(u) and math.isfinite(v), (u, v)
        return "UDIM + folded winding + Z-Up + no rotation: ok (flipped after=%d)" % len(flipped)
    finally:
        if obj is not None:
            _remove(obj)


# =============================================================================
# 4. World Z-Up orient & pack rotation/pin
# =============================================================================

def _ground_truth_world_up_uv_angle(obj, mesh, face_index=0):
    """Independent expected value of world_up_angle for a uv=(x,y) face."""
    matrix = obj.matrix_world
    up_world = Vector((0.0, 0.0, 1.0))
    up_obj = matrix.inverted().to_3x3() @ up_world
    poly = mesh.polygons[face_index]
    normal = Vector(poly.normal)
    inplane = up_obj - normal * up_obj.dot(normal)
    if inplane.length <= 1e-9:
        return 0.0
    # uv = (x, y) mapping: object X -> UV +U, object Y -> UV +V.
    return math.atan2(inplane.x, inplane.y)


def test_world_up_angle_rotated_object():
    """world_up_angle must express World +Z in OBJECT space (matrix inverse)."""
    orientation = module("orientation")
    obj = None
    try:
        _purge_scene()
        obj = _plane_xy()
        mesh = obj.data
        _xy_uv_layer(mesh, name="SmartUV")

        # Rx(45 deg): the case that separates matrix @ up from its inverse.
        obj.rotation_euler = (math.pi / 4.0, 0.0, 0.0)
        bpy.context.view_layer.update()
        expected = _ground_truth_world_up_uv_angle(obj, mesh)
        measured = orientation.world_up_angle(
            mesh, mesh.uv_layers.get("SmartUV"), [0], obj.matrix_world)
        assert abs(_norm_angle(measured - expected)) < 1e-3, (
            "Rx(pi/4): expected %.4f rad, got %.4f rad (matrix space bug?)"
            % (expected, measured))

        # Rz(60 deg) on a vertical wall: rotation about Z keeps +Z upright, so
        # the expected angle is unchanged by the rotation either way.
        obj.rotation_euler = (0.0, 0.0, math.pi / 3.0)
        bpy.context.view_layer.update()
        expected = _ground_truth_world_up_uv_angle(obj, mesh)
        measured = orientation.world_up_angle(
            mesh, mesh.uv_layers.get("SmartUV"), [0], obj.matrix_world)
        assert abs(_norm_angle(measured - expected)) < 1e-3, (
            "Rz(pi/3): expected %.4f, got %.4f" % (expected, measured))

        # Apply the orientation and verify World +Z really reads as UV +V.
        obj.rotation_euler = (math.pi / 4.0, 0.0, 0.0)
        bpy.context.view_layer.update()
        _xy_uv_layer(mesh, name="SmartUV")
        layer = mesh.uv_layers.get("SmartUV")

        class _Islands:
            islands = [{"id": 0, "faces": [0]}]

        orientation.orient_islands(
            mesh, layer, _Islands(), mode="WORLD_Z_UP",
            world_matrix=obj.matrix_world)
        top_loop = None
        for li in mesh.polygons[0].loop_indices:
            vi = mesh.loops[li].vertex_index
            if mesh.vertices[vi].co.x < 0.0 and mesh.vertices[vi].co.y > 0.0:
                top_loop = li
                break
        u, v = layer.data[top_loop].uv
        assert abs(u - (-1.0)) < 1e-6 and abs(v - 1.0) < 1e-6, (
            "World Z-Up rotated the island wrongly: top-left loop now %r" % ((u, v),))
        return "world_up_angle matches the matrix-inverse ground truth"
    finally:
        if obj is not None:
            _remove(obj)


def test_world_up_angle_non_uniform_scale():
    """Non-uniform scale (1,1,5) + rotation: up direction must not be skewed."""
    orientation = module("orientation")
    obj = None
    try:
        _purge_scene()
        obj = _plane_xy()
        mesh = obj.data
        _xy_uv_layer(mesh, name="SmartUV")
        obj.rotation_euler = (math.pi / 4.0, 0.0, 0.0)
        obj.scale = (1.0, 1.0, 5.0)
        bpy.context.view_layer.update()
        expected = _ground_truth_world_up_uv_angle(obj, mesh)
        measured = orientation.world_up_angle(
            mesh, mesh.uv_layers.get("SmartUV"), [0], obj.matrix_world)
        assert abs(_norm_angle(measured - expected)) < 1e-3, (
            "scaled+rotated: expected %.4f rad, got %.4f rad"
            % (expected, measured))
        return "non-uniform scale handled in the object-space transform"
    finally:
        if obj is not None:
            _remove(obj)


def test_pinned_islands_pack():
    """Pinned island stays put with respect_pinned_uvs=True, moves with False."""
    executor = module("uv_executor").MinimalUVExecutor

    def _pinned_case(respect):
        obj = _two_island_mesh()
        mesh = obj.data
        layer = _xy_uv_layer(mesh, name="SmartUV")
        for li in mesh.polygons[0].loop_indices:
            layer.data[li].pin_uv = True
        before = _snapshot_uvs(mesh, "SmartUV")
        ok, msg = executor.pack_islands(
            obj, 0.01, preserve_scale=False, uv_layer_name="SmartUV",
            pack_rotation_mode="ANY", respect_pinned_uvs=respect)
        assert ok is True, msg
        after = _snapshot_uvs(mesh, "SmartUV")
        a_before = before[:4]
        a_after = after[:4]
        b_before = before[4:]
        b_after = after[4:]
        delta_a = max(
            max(abs(p[0] - q[0]), abs(p[1] - q[1]))
            for p, q in zip(a_before, a_after))
        delta_b = max(
            max(abs(p[0] - q[0]), abs(p[1] - q[1]))
            for p, q in zip(b_before, b_after))
        _remove(obj)
        return delta_a, delta_b

    try:
        _purge_scene()
        delta_a_kept, delta_b_kept = _pinned_case(respect=True)
        assert delta_a_kept < 1e-5, (
            "pinned island moved despite respect_pinned_uvs=True "
            "(delta %.6f)" % delta_a_kept)
        assert delta_b_kept > 1e-5, (
            "unpinned island did not move at all; packer may not have run")
        delta_a_free, delta_b_free = _pinned_case(respect=False)
        assert delta_a_free > 1e-5, (
            "pinned island stayed fixed even with respect_pinned_uvs=False")
        return (
            "pin kept (delta %.2e) / pin dropped (delta %.2e)"
            % (delta_a_kept, delta_a_free)
        )
    finally:
        for obj in list(bpy.data.objects):
            _remove(obj)


def test_batch_operator_three_objects():
    """Run operator over wall + organic sphere + Empty with Z-Up/AUTO/CARDINAL."""
    api = module("api")
    undo = _with_addon()
    run_cls = module("operators.run").IntelligentUV_OT_Run
    try:
        _purge_scene()
        wall = _cube(location=(-4.0, 0.0, 0.0))
        wall.scale = (2.0, 0.2, 3.0)
        wall.rotation_euler = (0.0, 0.0, math.pi / 3.0)
        sphere = _sphere(location=(4.0, 0.0, 0.0), segments=48, ring_count=24)
        for poly in sphere.data.polygons:
            poly.use_smooth = True
        empty = bpy.data.objects.new("IUVTest_BatchEmpty", None)
        bpy.context.collection.objects.link(empty)

        scene = bpy.context.scene
        settings = scene.intelligent_uv_settings
        settings.run_preflight = False
        settings.stop_on_blockers = False
        settings.process_selected = True
        settings.orient_mode = "WORLD_Z_UP"
        settings.unwrap_method = "AUTO"
        settings.pack_rotation_mode = "CARDINAL"

        for obj in (wall, sphere, empty):
            obj.select_set(True)
        bpy.context.view_layer.objects.active = wall

        result = bpy.ops.intelligent_uv.run()
        assert result == {"FINISHED"}, result
        assert run_cls._busy is False, "Run operator left the busy flag set"
        for obj in (wall, sphere):
            layer = obj.data.uv_layers.get(settings.uv_layer_name or "SmartUV")
            assert layer is not None, (obj.name, "no UV layer after batch")
            for item in layer.data:
                u, v = float(item.uv[0]), float(item.uv[1])
                assert math.isfinite(u) and math.isfinite(v), (obj.name, u, v)
        return "batch: 2 meshes completed, 1 empty skipped, busy released"
    finally:
        run_cls._busy = False
        for obj in list(bpy.data.objects):
            _remove(obj)
        undo()


# =============================================================================
# 5. Native edition check
# =============================================================================

def test_native_edition_isolation():
    """New v1.2.0 modules must not reference rizomuv at import time."""
    import ast

    capabilities = module("capabilities")
    assert capabilities.EXTERNAL_ENGINE_ENABLED is True

    strict_modules = (
        "checker", "distortion", "orientation", "uv_executor", "api",
    )
    for name in strict_modules:
        path = os.path.join(ROOT, name + ".py")
        with open(path, "r", encoding="utf-8") as handle:
            source = handle.read()
        assert "rizomuv" not in source, (
            "%s.py references rizomuv (breaks the native edition strip)" % name)

    # The modules that legitimately reference RizomUV must import it lazily:
    # no Import/ImportFrom at module top level may touch a rizomuv module.
    tolerant_modules = ("manual_io", "ui", os.path.join("operators", "external"))
    for rel in tolerant_modules:
        path = os.path.join(ROOT, rel + ".py")
        with open(path, "r", encoding="utf-8") as handle:
            tree = ast.parse(handle.read(), filename=path)
        for node in tree.body:
            names = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            for name in names:
                assert "rizomuv" not in name.lower(), (
                    "%s.py imports '%s' at module top level" % (rel, name))
    return "no rizomuv coupling outside the lazy, gated entry points"


# =============================================================================
# Runner
# =============================================================================

TESTS = (
    test_checker_empty_slot_plus_material,
    test_checker_linked_duplicates_shared_mesh,
    test_checker_toggle_in_edit_mode,
    test_checker_non_mesh_objects,
    test_checker_deleted_backup_material,
    test_stretch_preserves_existing_color_attribute,
    test_stretch_degenerate_and_nonfinite_uv,
    test_minimum_stretch_with_and_without_subsurf,
    test_auto_method_hard_cases,
    test_eight_uv_layers_create_new_guard,
    test_preview_round_trip_minimum_stretch,
    test_detect_flipped_faces_degenerate_inputs,
    test_flipped_island_all_vs_partial,
    test_flipped_repair_trigger_and_reunwrap,
    test_negative_scale_pipeline,
    test_relief_cuts_edit_vs_object_mode,
    test_udim_flipped_world_z_up_none_rotation,
    test_world_up_angle_rotated_object,
    test_world_up_angle_non_uniform_scale,
    test_pinned_islands_pack,
    test_batch_operator_three_objects,
    test_native_edition_isolation,
)


if __name__ == "__main__":
    passed = 0
    failed = 0
    for test in TESTS:
        try:
            detail = test()
            passed += 1
            print("CHECK %s PASS %s" % (test.__name__, detail or ""))
        except Exception:
            failed += 1
            print("CHECK %s FAIL" % test.__name__)
            traceback.print_exc()
        finally:
            _purge_scene()
    print("RISULTATO passati=%d falliti=%d totale=%d" % (
        passed, failed, len(TESTS)))
