# -*- coding: utf-8 -*-
"""Module 1 v1.2.0 — SLIM (MINIMUM_STRETCH) unwrap solver and method control.

Run via Blender:
    blender --background --factory-startup --python tests/test_slim_unwrap.py

Covers:
- default settings and preset round-trip (Organic uses MINIMUM_STRETCH; old
  preset JSON missing the new keys still applies cleanly),
- api.run_pipeline with MINIMUM_STRETCH / ANGLE_BASED / CONFORMAL / AUTO on an
  organic smooth sphere and a hard-surface beveled box,
- valid non-empty UVs with bounded distortion and zero crashes,
- the cascading fallback when an unsupported keyword or method raises
  TypeError / ValueError.
"""

import importlib
import math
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


def _api():
    return importlib.import_module(PACKAGE + ".api")


def _executor():
    return importlib.import_module(PACKAGE + ".uv_executor").MinimalUVExecutor


def _presets():
    return importlib.import_module(PACKAGE + ".presets")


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


def _make_organic_sphere(name="OrganicSphere"):
    bpy.ops.mesh.primitive_uv_sphere_add(
        segments=16, ring_count=8, radius=1.0, calc_uvs=False
    )
    obj = bpy.context.object or bpy.context.view_layer.objects.active
    obj.name = name
    for poly in obj.data.polygons:
        poly.use_smooth = True
    for e in obj.data.edges:
        e.use_seam = False
    for layer in list(obj.data.uv_layers):
        obj.data.uv_layers.remove(layer)
    _select_only(obj)
    return obj


def _make_hard_surface_box(name="HardBox"):
    bpy.ops.mesh.primitive_cube_add(size=2.0, calc_uvs=False)
    obj = bpy.context.object or bpy.context.view_layer.objects.active
    obj.name = name
    modifier = obj.modifiers.new("Bevel", 'BEVEL')
    modifier.width = 0.15
    modifier.segments = 2
    try:
        with bpy.context.temp_override(object=obj, active_object=obj):
            bpy.ops.object.modifier_apply(modifier=modifier.name)
    except (TypeError, RuntimeError):
        # A: older signatures reject the keyword form; drop the modifier and
        # keep the plain cube rather than failing the suite on cosmetics.
        obj.modifiers.remove(modifier)
    for poly in obj.data.polygons:
        poly.use_smooth = False
    for e in obj.data.edges:
        e.use_seam = False
    for layer in list(obj.data.uv_layers):
        obj.data.uv_layers.remove(layer)
    _select_only(obj)
    return obj


def _min_stretch_supported():
    """Whether this Blender build exposes the MINIMUM_STRETCH unwrap method."""
    try:
        rna = bpy.ops.uv.unwrap.get_rna_type()
        # Operator RNA exposes '.properties'; keep '.parameters' as the
        # fallback shape so the probe works across Blender 4.2 / 5.x.
        props = getattr(rna, "properties", None)
        if props is None:
            props = getattr(rna, "parameters", None)
        if props is None:
            return False
        try:
            method_param = props.get('method')
        except AttributeError:
            method_param = None
        if method_param is None and hasattr(props, "__iter__"):
            for item in props:
                if getattr(item, "identifier", None) == 'method':
                    method_param = item
                    break
        if method_param is None:
            return False
        return any(
            item.identifier == 'MINIMUM_STRETCH'
            for item in method_param.enum_items
        )
    except Exception:
        return False


def _uv_layer_valid(obj, uv_name):
    layer = obj.data.uv_layers.get(uv_name)
    if layer is None or len(layer.data) == 0:
        return False
    us = [float(d.uv[0]) for d in layer.data]
    vs = [float(d.uv[1]) for d in layer.data]
    if not all(math.isfinite(u) and math.isfinite(v) for u, v in zip(us, vs)):
        return False
    return (max(us) - min(us)) > 1e-6 and (max(vs) - min(vs)) > 1e-6


def _settings():
    return bpy.context.scene.intelligent_uv_settings


# ---------------------------------------------------------------------------
# Settings and presets
# ---------------------------------------------------------------------------

def test_default_settings_and_rna():
    _addon()
    api = _api()
    defaults = api.default_settings()
    assert defaults.unwrap_method == 'AUTO'
    assert defaults.unwrap_no_flip is True
    assert defaults.slim_iterations == 10
    assert defaults.use_subsurf_data is False

    settings = _settings()
    assert settings.unwrap_method == 'AUTO'
    assert settings.unwrap_no_flip is True
    assert settings.slim_iterations == 10
    assert settings.use_subsurf_data is False

    enum = settings.bl_rna.properties['unwrap_method'].enum_items
    identifiers = {item.identifier for item in enum}
    assert identifiers == {
        'AUTO', 'ANGLE_BASED', 'CONFORMAL', 'MINIMUM_STRETCH'
    }, f"Unexpected unwrap_method items: {identifiers}"


def test_builtin_presets_declare_unwrap_method():
    presets = _presets()
    for key in (
        "unwrap_method", "unwrap_no_flip", "slim_iterations", "use_subsurf_data"
    ):
        assert key in presets.PRESET_KEYS, f"'{key}' missing from PRESET_KEYS"

    organic = presets.BUILTIN_PRESETS["Organic"]
    assert organic["unwrap_method"] == 'MINIMUM_STRETCH'
    assert organic["unwrap_no_flip"] is True
    assert organic["slim_iterations"] == 15

    for name in ("Hard Surface", "Game Asset 1K"):
        values = presets.BUILTIN_PRESETS[name]
        assert values["unwrap_method"] in ('ANGLE_BASED', 'AUTO'), (
            f"{name} declares {values['unwrap_method']!r}"
        )


def test_preset_organic_roundtrip_on_real_settings():
    _addon()
    presets = _presets()
    settings = _settings()

    settings.unwrap_method = 'ANGLE_BASED'
    settings.slim_iterations = 42
    settings.unwrap_no_flip = False

    applied, skipped = presets.apply_values(
        settings, dict(presets.BUILTIN_PRESETS["Organic"])
    )
    assert applied > 0
    assert "unwrap_method" not in skipped
    assert settings.unwrap_method == 'MINIMUM_STRETCH'
    assert settings.unwrap_no_flip is True
    assert settings.slim_iterations == 15


def test_old_preset_json_missing_new_keys_applies_cleanly():
    """A preset written before v1.2.0 must still apply, resetting the new keys."""
    _addon()
    presets = _presets()
    settings = _settings()

    settings.unwrap_method = 'MINIMUM_STRETCH'
    settings.slim_iterations = 55
    settings.unwrap_no_flip = False
    settings.use_subsurf_data = True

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
    assert settings.unwrap_method == 'AUTO'
    assert settings.slim_iterations == 10
    assert settings.unwrap_no_flip is True
    assert settings.use_subsurf_data is False


# ---------------------------------------------------------------------------
# AUTO resolution
# ---------------------------------------------------------------------------

def test_auto_resolution_by_mesh_classification():
    _addon()
    executor = _executor()
    settings = _settings()
    settings.unwrap_method = 'AUTO'

    sphere = _make_organic_sphere()
    method, resolved_auto = executor.resolve_unwrap_method(sphere, settings)
    assert resolved_auto is True
    assert method == 'MINIMUM_STRETCH'

    box = _make_hard_surface_box()
    method, resolved_auto = executor.resolve_unwrap_method(box, settings)
    assert resolved_auto is True
    assert method == 'ANGLE_BASED'

    # Explicit methods pass through untouched.
    for raw in ('ANGLE_BASED', 'CONFORMAL', 'MINIMUM_STRETCH'):
        settings.unwrap_method = raw
        method, resolved_auto = executor.resolve_unwrap_method(sphere, settings)
        assert method == raw and resolved_auto is False

    # Unknown values resolve to the classic solver instead of crashing. RNA
    # refuses to store an unknown identifier, so the read goes through a
    # plain namespace like the settings an external caller could pass.
    from types import SimpleNamespace
    bogus = SimpleNamespace(unwrap_method='BOGUS')
    method, _ = executor.resolve_unwrap_method(sphere, bogus)
    assert method == 'ANGLE_BASED'
    settings.unwrap_method = 'AUTO'

    _wipe()


# ---------------------------------------------------------------------------
# Cascading fallback (deterministic, no real operator involved)
# ---------------------------------------------------------------------------

def test_fallback_sheds_unsupported_slim_keywords():
    _addon()
    executor = _executor()
    settings = _api().default_settings()
    settings.unwrap_method = 'MINIMUM_STRETCH'

    box = _make_hard_surface_box()
    calls = []

    def fake_unwrap(**kwargs):
        calls.append(dict(kwargs))
        if 'no_flip' in kwargs or 'iterations' in kwargs:
            raise TypeError("unsupported keyword")
        return {'FINISHED'}

    original = executor._call_unwrap
    executor._call_unwrap = staticmethod(fake_unwrap)
    try:
        used = executor.run_unwrap_solver(box, settings, 0.02)
    finally:
        executor._call_unwrap = original

    assert used == 'MINIMUM_STRETCH', f"used={used!r}"
    assert len(calls) == 2, f"calls={calls}"
    assert 'no_flip' not in calls[1] and 'iterations' not in calls[1]
    assert calls[1]['method'] == 'MINIMUM_STRETCH'
    _wipe()


def test_fallback_when_slim_method_unavailable():
    _addon()
    executor = _executor()
    settings = _api().default_settings()
    settings.unwrap_method = 'MINIMUM_STRETCH'

    box = _make_hard_surface_box()
    calls = []

    def fake_unwrap(**kwargs):
        calls.append(dict(kwargs))
        if kwargs.get('method') == 'MINIMUM_STRETCH':
            raise TypeError("enum item not found")
        return {'FINISHED'}

    original = executor._call_unwrap
    executor._call_unwrap = staticmethod(fake_unwrap)
    try:
        used = executor.run_unwrap_solver(box, settings, 0.02)
    finally:
        executor._call_unwrap = original

    assert used == 'ANGLE_BASED', f"used={used!r}"
    assert calls[-1]['method'] == 'ANGLE_BASED'
    _wipe()


def test_fallback_when_every_attempt_fails():
    _addon()
    executor = _executor()
    settings = _api().default_settings()
    settings.unwrap_method = 'CONFORMAL'

    box = _make_hard_surface_box()

    def fake_unwrap(**kwargs):
        raise RuntimeError("operator poll failed")

    original = executor._call_unwrap
    executor._call_unwrap = staticmethod(fake_unwrap)
    try:
        try:
            executor.run_unwrap_solver(box, settings, 0.02)
        except RuntimeError:
            pass
        else:
            raise AssertionError("Expected RuntimeError after every attempt failed")
    finally:
        executor._call_unwrap = original
    _wipe()


# ---------------------------------------------------------------------------
# Full pipeline on real meshes
# ---------------------------------------------------------------------------

def test_pipeline_min_stretch_on_organic_sphere():
    _addon()
    api = _api()
    settings = _settings()
    settings.unwrap_method = 'MINIMUM_STRETCH'
    settings.slim_iterations = 10
    settings.unwrap_no_flip = True

    sphere = _make_organic_sphere()
    result = api.run_pipeline(sphere, settings)
    assert result["ok"] is True, (
        f"pipeline failed: {result['errors'][:3]} / {result['warnings'][:3]}"
    )
    assert result["unwrap_method_used"] in ('MINIMUM_STRETCH', 'ANGLE_BASED')
    if _min_stretch_supported():
        assert result["unwrap_method_used"] == 'MINIMUM_STRETCH', (
            f"expected MINIMUM_STRETCH, got {result['unwrap_method_used']!r}"
        )
    assert _uv_layer_valid(sphere, result["uv_layer"]), "empty or degenerate UVs"

    distortion = result.get("distortion")
    assert distortion is not None, "distortion report missing"
    assert math.isfinite(distortion["angle_error_mean"])
    assert distortion["angle_error_mean"] < 45.0, (
        f"angle error too high: {distortion['angle_error_mean']:.2f} degrees"
    )
    assert result["unsolved_islands"] == 0

    summary = api.LAST_RUN_SUMMARY
    assert summary.get("unwrap_method_used") == result["unwrap_method_used"]

    _wipe()


def test_pipeline_conformal_and_angle_based_on_sphere():
    _addon()
    api = _api()
    settings = _settings()

    for raw in ('CONFORMAL', 'ANGLE_BASED'):
        settings.unwrap_method = raw
        sphere = _make_organic_sphere()
        result = api.run_pipeline(sphere, settings)
        assert result["ok"] is True, (
            f"{raw}: pipeline failed: {result['errors'][:3]}"
        )
        assert result["unwrap_method_used"] == raw, (
            f"expected {raw}, got {result['unwrap_method_used']!r}"
        )
        assert _uv_layer_valid(sphere, result["uv_layer"])
        _wipe()


def test_pipeline_auto_on_hard_surface_and_organic():
    _addon()
    api = _api()
    settings = _settings()
    settings.unwrap_method = 'AUTO'

    box = _make_hard_surface_box()
    result = api.run_pipeline(box, settings)
    assert result["ok"] is True, f"errors: {result['errors'][:3]}"
    assert result["unwrap_method_used"] == 'ANGLE_BASED', (
        f"box used {result['unwrap_method_used']!r} "
        f"(method={result['method']!r})"
    )
    assert _uv_layer_valid(box, result["uv_layer"])
    _wipe()

    sphere = _make_organic_sphere()
    result = api.run_pipeline(sphere, settings)
    assert result["ok"] is True, f"errors: {result['errors'][:3]}"
    if _min_stretch_supported():
        assert result["unwrap_method_used"] == 'MINIMUM_STRETCH'
    else:
        assert result["unwrap_method_used"] == 'ANGLE_BASED'
    assert _uv_layer_valid(sphere, result["uv_layer"])
    _wipe()


TESTS = [
    test_default_settings_and_rna,
    test_builtin_presets_declare_unwrap_method,
    test_preset_organic_roundtrip_on_real_settings,
    test_old_preset_json_missing_new_keys_applies_cleanly,
    test_auto_resolution_by_mesh_classification,
    test_fallback_sheds_unsupported_slim_keywords,
    test_fallback_when_slim_method_unavailable,
    test_fallback_when_every_attempt_fails,
    test_pipeline_min_stretch_on_organic_sphere,
    test_pipeline_conformal_and_angle_based_on_sphere,
    test_pipeline_auto_on_hard_surface_and_organic,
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
