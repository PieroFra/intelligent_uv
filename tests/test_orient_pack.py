# -*- coding: utf-8 -*-
"""Module 4 v1.2.0 — World Z-Up orientation, pack rotation modes, pinned UVs.

Run via Blender:
    blender --background --factory-startup --python tests/test_orient_pack.py

Covers:
- default settings, RNA enum items, and PRESET_KEYS for the three new keys,
- old preset JSON missing the new keys still applies cleanly (resets to
  defaults),
- world_up_angle on a vertical wall quad whose UVs are rotated 90 / 180
  degrees computes the exact angle that brings World +Z upright to UV +V, and
  after orienting, vertices with higher Z have higher V,
- orient_mode='WORLD_Z_UP' + pack_rotation_mode='NONE' through api.run_pipeline
  preserves upright +Z -> +V orientation on a vertical box,
- orient_mode='NONE' leaves UV orientation untouched,
- pack_rotation_mode 'ANY' / 'CARDINAL' / 'AXIS_ALIGNED' / 'NONE' map to the
  documented packer keywords, run cleanly through the real pipeline, and shed
  unsupported keywords tier by tier on older builds,
- respect_pinned_uvs=True passes pin / pin_method='LOCKED' and degrades
  cleanly when the build lacks them.
"""

import importlib
import math
import os
import sys
import traceback
from types import SimpleNamespace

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


def _orientation():
    return importlib.import_module(PACKAGE + ".orientation")


def _executor():
    return importlib.import_module(PACKAGE + ".uv_executor").MinimalUVExecutor


def _presets():
    return importlib.import_module(PACKAGE + ".presets")


def _settings():
    return bpy.context.scene.intelligent_uv_settings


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


def _make_vertical_wall(name="Wall", uv_mapper=None):
    """
    A 2x2 quad wall in the XZ plane (normal horizontal), UVs from `uv_mapper`.

    `uv_mapper(x, z)` returns the (u, v) assigned to the vertex at world
    (x, 0, z). Default is the identity mapping (u = x, v = z), which already
    has World +Z reading as +V.
    """
    if uv_mapper is None:
        uv_mapper = lambda x, z: (x, z)  # noqa: E731

    verts = [(-1.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 0.0, 2.0), (-1.0, 0.0, 2.0)]
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], [(0, 1, 2, 3)])
    mesh.update()
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    _select_only(obj)

    uv = mesh.uv_layers.new(name="UVMap")
    for li in range(len(mesh.loops)):
        co = mesh.vertices[mesh.loops[li].vertex_index].co
        u, v = uv_mapper(co.x, co.z)
        uv.data[li].uv = (u, v)
    return obj, mesh, uv


def _make_vertical_box(name="VerticalBox", size=2.0, height=2.0):
    """A box taller than wide: side walls are vertical, caps horizontal."""
    bpy.ops.mesh.primitive_cube_add(size=size, calc_uvs=False)
    obj = bpy.context.object or bpy.context.view_layer.objects.active
    obj.name = name
    obj.scale = (size / (2.0 * height), size / (2.0 * height), 1.0)
    try:
        with bpy.context.temp_override(object=obj, active_object=obj):
            bpy.ops.object.transform_apply(scale=True)
    except (TypeError, RuntimeError):
        obj.scale = (1.0, 1.0, 1.0)
    for poly in obj.data.polygons:
        poly.use_smooth = False
    for e in obj.data.edges:
        e.use_seam = False
    for layer in list(obj.data.uv_layers):
        obj.data.uv_layers.remove(layer)
    _select_only(obj)
    return obj


def _stub_islands(faces_per_island):
    return SimpleNamespace(
        islands=[
            {"id": i, "faces": list(faces)}
            for i, faces in enumerate(faces_per_island)
        ]
    )


def _pearson(xs, ys):
    n = len(xs)
    if n < 2:
        return 0.0
    mx = sum(xs) / n
    my = sum(ys) / n
    cov = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    vx = sum((x - mx) ** 2 for x in xs)
    vy = sum((y - my) ** 2 for y in ys)
    if vx <= 1e-18 or vy <= 1e-18:
        return 0.0
    return cov / math.sqrt(vx * vy)


def _side_wall_zv_correlation(obj, uv_name):
    """
    Pearson correlation between world Z and UV V over the side-wall loops.

    Side walls are the faces whose normal is horizontal; on them a World Z-Up
    layout must put higher vertices at higher V.
    """
    mesh = obj.data
    uv = mesh.uv_layers.get(uv_name)
    if uv is None:
        return None
    corrs = []
    for poly in mesh.polygons:
        if abs(poly.normal.z) > 0.5:
            continue
        f_zs = []
        f_vs = []
        for li in poly.loop_indices:
            f_zs.append(mesh.vertices[mesh.loops[li].vertex_index].co.z)
            f_vs.append(float(uv.data[li].uv[1]))
        if len(f_zs) >= 2:
            corrs.append(_pearson(f_zs, f_vs))
    if not corrs:
        return None
    return min(corrs)


# ---------------------------------------------------------------------------
# Settings, RNA, presets
# ---------------------------------------------------------------------------

def test_default_settings_and_rna():
    _addon()
    api = _api()
    defaults = api.default_settings()
    assert defaults.orient_mode == 'MIN_AREA'
    assert defaults.pack_rotation_mode == 'ANY'
    assert defaults.respect_pinned_uvs is True

    settings = _settings()
    assert settings.orient_mode == 'MIN_AREA'
    assert settings.pack_rotation_mode == 'ANY'
    assert settings.respect_pinned_uvs is True

    orient_items = {
        item.identifier
        for item in settings.bl_rna.properties['orient_mode'].enum_items
    }
    assert orient_items == {'MIN_AREA', 'WORLD_Z_UP', 'NONE'}, (
        f"Unexpected orient_mode items: {orient_items}"
    )
    rotation_items = {
        item.identifier
        for item in settings.bl_rna.properties['pack_rotation_mode'].enum_items
    }
    assert rotation_items == {
        'ANY', 'CARDINAL', 'AXIS_ALIGNED', 'NONE'
    }, f"Unexpected pack_rotation_mode items: {rotation_items}"


def test_preset_keys_declared():
    presets = _presets()
    for key in ("orient_mode", "pack_rotation_mode", "respect_pinned_uvs"):
        assert key in presets.PRESET_KEYS, f"'{key}' missing from PRESET_KEYS"


def test_old_preset_json_missing_new_keys_applies_cleanly():
    """A preset written before v1.2.0 must still apply, resetting the new keys."""
    _addon()
    presets = _presets()
    settings = _settings()

    settings.orient_mode = 'WORLD_Z_UP'
    settings.pack_rotation_mode = 'NONE'
    settings.respect_pinned_uvs = False

    old_preset = {
        "seam_method": 'VSA',
        "vsa_max_angle_deviation": 30.0,
        "target_coverage": 0.95,
    }
    applied, skipped = presets.apply_values(settings, old_preset)
    assert applied == 3, f"applied={applied}, skipped={skipped}"
    assert skipped == []
    assert settings.seam_method == 'VSA'
    # The absent keys fall back to the RNA defaults instead of leaking.
    assert settings.orient_mode == 'MIN_AREA'
    assert settings.pack_rotation_mode == 'ANY'
    assert settings.respect_pinned_uvs is True


# ---------------------------------------------------------------------------
# world_up_angle
# ---------------------------------------------------------------------------

def test_world_up_angle_on_rotated_wall():
    _addon()
    orientation = _orientation()

    # Identity mapping: World +Z already reads as +V, angle 0.
    _obj, mesh, uv = _make_vertical_wall()
    angle = orientation.world_up_angle(mesh, uv, [0])
    assert abs(angle) < 1e-6, f"identity wall angle {angle}"

    # UVs rotated 90 degrees: World +Z reads as +U, the fix is +90 degrees.
    _obj, mesh, uv = _make_vertical_wall(uv_mapper=lambda x, z: (z, -x))
    angle = orientation.world_up_angle(mesh, uv, [0])
    assert abs(angle - math.pi / 2.0) < 1e-6, f"90-degree wall angle {angle}"

    # UVs rotated 180 degrees: World +Z reads as -V, the fix is 180 degrees.
    _obj, mesh, uv = _make_vertical_wall(uv_mapper=lambda x, z: (-x, -z))
    angle = orientation.world_up_angle(mesh, uv, [0])
    assert abs(abs(angle) - math.pi) < 1e-6, f"180-degree wall angle {angle}"

    # After orienting, higher world Z must mean higher V.
    analysis = _stub_islands([[0]])
    result = orientation.orient_islands(
        mesh, uv, analysis, mode='WORLD_Z_UP'
    )
    assert result.rotated == 1, f"rotated={result.rotated}"
    zs, vs = [], []
    for li in range(len(mesh.loops)):
        zs.append(mesh.vertices[mesh.loops[li].vertex_index].co.z)
        vs.append(float(uv.data[li].uv[1]))
    corr = _pearson(zs, vs)
    assert corr > 0.999, f"Z-V correlation after orient: {corr}"
    _wipe()


def test_world_up_angle_horizontal_and_degenerate_faces():
    _addon()
    orientation = _orientation()

    # A floor (normal parallel to +Z) has no in-plane up direction.
    mesh = bpy.data.meshes.new("Floor")
    mesh.from_pydata(
        [(-1, -1, 0), (1, -1, 0), (1, 1, 0), (-1, 1, 0)], [], [(0, 1, 2, 3)]
    )
    mesh.update()
    obj = bpy.data.objects.new("Floor", mesh)
    bpy.context.collection.objects.link(obj)
    _select_only(obj)
    uv = mesh.uv_layers.new(name="UVMap")
    for li in range(len(mesh.loops)):
        co = mesh.vertices[mesh.loops[li].vertex_index].co
        uv.data[li].uv = (co.x, co.y)

    assert orientation.world_up_angle(mesh, uv, [0]) == 0.0

    # Empty and out-of-range inputs degrade to 0.0 instead of raising.
    assert orientation.world_up_angle(mesh, uv, []) == 0.0
    assert orientation.world_up_angle(mesh, uv, [99]) == 0.0
    assert orientation.world_up_angle(mesh, None, [0]) == 0.0
    _wipe()


def test_orient_mode_none_leaves_uvs_untouched():
    _addon()
    orientation = _orientation()

    _obj, mesh, uv = _make_vertical_wall(uv_mapper=lambda x, z: (z, -x))
    before = [tuple(uv.data[li].uv) for li in range(len(mesh.loops))]

    result = orientation.orient_islands(
        mesh, uv, _stub_islands([[0]]), mode='NONE'
    )
    after = [tuple(uv.data[li].uv) for li in range(len(mesh.loops))]
    assert after == before, "orient_mode='NONE' moved UVs"
    assert result.islands == 0 and result.rotated == 0
    _wipe()


def test_orient_min_area_default_backward_compatible():
    """Calling orient_islands without `mode` keeps the v1.1 min-area behaviour."""
    _addon()
    orientation = _orientation()

    # A 45-degree-sheared wall: min-area orientation should straighten it.
    cos45 = sin45 = math.cos(math.pi / 4.0)
    _obj, mesh, uv = _make_vertical_wall(
        uv_mapper=lambda x, z: (x * cos45 - z * sin45, x * sin45 + z * cos45)
    )
    result = orientation.orient_islands(mesh, uv, _stub_islands([[0]]))
    assert result.islands == 1
    assert result.rotated == 1, f"rotated={result.rotated}"
    assert result.improvement >= 0.499, f"improvement={result.improvement}"
    _wipe()


# ---------------------------------------------------------------------------
# pack_islands keyword mapping (deterministic, no real operator involved)
# ---------------------------------------------------------------------------

def _patched_pack(recorder, reject=()):
    def fake(**kwargs):
        recorder.append(dict(kwargs))
        for key in reject:
            if key in kwargs:
                raise TypeError(f"unsupported keyword: {key}")
        return {'FINISHED'}
    return fake


def test_pack_rotation_mode_keyword_mapping():
    _addon()
    executor = _executor()
    bpy.ops.mesh.primitive_cube_add(size=1.0, calc_uvs=False)
    obj = bpy.context.object or bpy.context.view_layer.objects.active
    _select_only(obj)

    expected = {
        'ANY': (True, 'ANY'),
        'CARDINAL': (True, 'CARDINAL'),
        'AXIS_ALIGNED': (True, 'AXIS_ALIGNED'),
    }
    for mode, (rotate, rotate_method) in expected.items():
        calls = []
        original = executor._call_pack_islands
        executor._call_pack_islands = staticmethod(_patched_pack(calls))
        try:
            ok, _msg = executor.pack_islands(
                obj, 0.02,
                pack_rotation_mode=mode, respect_pinned_uvs=True,
            )
        finally:
            executor._call_pack_islands = original
        assert ok, f"{mode}: pack failed"
        assert len(calls) == 1, f"{mode}: {len(calls)} attempts"
        kwargs = calls[0]
        assert kwargs['rotate'] is rotate, f"{mode}: rotate={kwargs['rotate']}"
        if rotate:
            assert kwargs['rotate_method'] == rotate_method, (
                f"{mode}: rotate_method={kwargs.get('rotate_method')}"
            )
        else:
            assert 'rotate_method' not in kwargs
        assert kwargs['pin'] is True and kwargs['pin_method'] == 'LOCKED'

    # 'NONE' locks rotation outright: no rotate_method, pin kept.
    calls = []
    original = executor._call_pack_islands
    executor._call_pack_islands = staticmethod(_patched_pack(calls))
    try:
        ok, _msg = executor.pack_islands(
            obj, 0.02,
            pack_rotation_mode='NONE', respect_pinned_uvs=True,
        )
    finally:
        executor._call_pack_islands = original
    assert ok
    assert calls[0]['rotate'] is False
    assert 'rotate_method' not in calls[0]
    assert calls[0]['pin'] is True and calls[0]['pin_method'] == 'LOCKED'

    # respect_pinned_uvs=False sends no pin keywords at all.
    calls = []
    original = executor._call_pack_islands
    executor._call_pack_islands = staticmethod(_patched_pack(calls))
    try:
        ok, _msg = executor.pack_islands(
            obj, 0.02,
            pack_rotation_mode='ANY', respect_pinned_uvs=False,
        )
    finally:
        executor._call_pack_islands = original
    assert ok
    assert 'pin' not in calls[0] and 'pin_method' not in calls[0]

    _wipe()


def test_pack_fallback_sheds_unsupported_keywords():
    _addon()
    executor = _executor()
    bpy.ops.mesh.primitive_cube_add(size=1.0, calc_uvs=False)
    obj = bpy.context.object or bpy.context.view_layer.objects.active
    _select_only(obj)

    # A build that rejects every new keyword degrades to the bare essentials
    # one tier at a time instead of failing the pack.
    calls = []
    original = executor._call_pack_islands
    executor._call_pack_islands = staticmethod(_patched_pack(
        calls,
        reject=('pin_method', 'pin', 'rotate_method', 'shape_method'),
    ))
    try:
        ok, msg = executor.pack_islands(
            obj, 0.02,
            pack_rotation_mode='CARDINAL', respect_pinned_uvs=True,
        )
    finally:
        executor._call_pack_islands = original

    assert ok, f"fallback pack failed: {msg}"
    assert calls[0]['pin_method'] == 'LOCKED', "full signature tried first"
    assert 'pin_method' not in calls[1], "pin_method shed first"
    assert 'pin' not in calls[2], "pin shed second"
    assert 'rotate_method' not in calls[3] and 'shape_method' not in calls[3]
    assert calls[3]['rotate'] is True, "rotation kept through the fallback"
    _wipe()


def test_real_pack_with_pinned_keywords_runs():
    """The real operator path with pin/pin_method must not crash (or must
    degrade cleanly through the cascade) on this Blender build."""
    _addon()
    executor = _executor()
    api = _api()
    obj = _make_vertical_box()

    settings = api.default_settings()
    executor.execute_unwrap(
        obj=obj, settings=settings, margin_uv=0.02,
        use_seams=False, uv_layer_name="PackProbe",
    )
    ok, msg = executor.pack_islands(
        obj, 0.02,
        pack_rotation_mode='NONE', respect_pinned_uvs=True,
    )
    assert ok, f"real pack failed: {msg}"
    _wipe()


# ---------------------------------------------------------------------------
# Full pipeline
# ---------------------------------------------------------------------------

def test_pipeline_world_z_up_locked_rotation_preserves_upright():
    _addon()
    api = _api()
    settings = _settings()
    settings.orient_mode = 'WORLD_Z_UP'
    settings.pack_rotation_mode = 'NONE'
    settings.respect_pinned_uvs = True

    obj = _make_vertical_box()
    result = api.run_pipeline(obj, settings)
    assert result["ok"] is True, (
        f"pipeline failed: {result['errors'][:3]} / {result['warnings'][:3]}"
    )
    corr = _side_wall_zv_correlation(obj, result["uv_layer"])
    assert corr is not None, "no side-wall loops found"
    assert corr > 0.8, (
        f"World Z-Up lost through the pipeline: Z-V correlation {corr:.3f}"
    )
    _wipe()


def test_pipeline_orient_mode_none_leaves_orientation():
    _addon()
    api = _api()
    settings = _settings()
    settings.orient_mode = 'NONE'
    settings.pack_rotation_mode = 'ANY'

    obj = _make_vertical_box()
    result = api.run_pipeline(obj, settings)
    assert result["ok"] is True, f"errors: {result['errors'][:3]}"
    # Nothing to assert numerically beyond "it ran": the guarantee is that the
    # orientation stage never touches the UVs, covered directly above.
    _wipe()


def test_pipeline_all_pack_rotation_modes_run_cleanly():
    _addon()
    api = _api()
    settings = _settings()
    settings.orient_mode = 'MIN_AREA'
    settings.respect_pinned_uvs = True

    for mode in ('ANY', 'CARDINAL', 'AXIS_ALIGNED', 'NONE'):
        settings.pack_rotation_mode = mode
        obj = _make_vertical_box()
        result = api.run_pipeline(obj, settings)
        assert result["ok"] is True, (
            f"{mode}: pipeline failed: {result['errors'][:3]}"
        )
        _wipe()


TESTS = [
    test_default_settings_and_rna,
    test_preset_keys_declared,
    test_old_preset_json_missing_new_keys_applies_cleanly,
    test_world_up_angle_on_rotated_wall,
    test_world_up_angle_horizontal_and_degenerate_faces,
    test_orient_mode_none_leaves_uvs_untouched,
    test_orient_min_area_default_backward_compatible,
    test_pack_rotation_mode_keyword_mapping,
    test_pack_fallback_sheds_unsupported_keywords,
    test_real_pack_with_pinned_keywords_runs,
    test_pipeline_world_z_up_locked_rotation_preserves_upright,
    test_pipeline_orient_mode_none_leaves_orientation,
    test_pipeline_all_pack_rotation_modes_run_cleanly,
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
