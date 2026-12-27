# -*- coding: utf-8 -*-
"""
UI & Operator tests for v1.3.0:
  - intelligent_uv.get_texel_density (Object & Edit Mode)
  - intelligent_uv.set_texel_density (Object & Edit Mode)
  - intelligent_uv.add_trim_band & remove_trim_band
  - intelligent_uv.load_trimsheet_svg (SVG & JSON)
  - intelligent_uv.fit_to_trimsheet (Object & Edit Mode)
  - INTELLIGENT_UV_UL_trim_bands & VIEW3D_PT_IntelligentUV draw
"""

import importlib
import os
import sys
import tempfile
import traceback

import bmesh
import bpy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(ROOT))
PACKAGE = os.path.basename(ROOT)


def module(name):
    return importlib.import_module(PACKAGE + "." + name)


def _purge():
    if bpy.context.active_object and getattr(bpy.context.active_object, "mode", 'OBJECT') != 'OBJECT':
        try:
            bpy.ops.object.mode_set(mode='OBJECT')
        except Exception:
            pass
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    for mesh in list(bpy.data.meshes):
        if mesh.users == 0:
            bpy.data.meshes.remove(mesh)


def _make_uv_mesh(name, rects_xy, uv_scale=1.0):
    bm = bmesh.new()
    for idx, (x0, y0, x1, y1) in enumerate(rects_xy):
        z = float(idx) * 0.1
        v0 = bm.verts.new((x0, y0, z))
        v1 = bm.verts.new((x1, y0, z))
        v2 = bm.verts.new((x1, y1, z))
        v3 = bm.verts.new((x0, y1, z))
        bm.faces.new((v0, v1, v2, v3))
    uv_lay = bm.loops.layers.uv.new("SmartUV")
    for f in bm.faces:
        for loop in f.loops:
            loop[uv_lay].uv = (loop.vert.co.x * uv_scale, loop.vert.co.y * uv_scale)
    bm.normal_update()
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    mesh.validate()
    mesh.update()
    mesh.uv_layers.active = mesh.uv_layers["SmartUV"]
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    bpy.context.view_layer.update()
    return obj


class _FakeLayout:
    def __init__(self, calls):
        self._calls = calls
        self.enabled = True
        self.active = True
        self.alert = False
        self.scale_x = 1.0
        self.scale_y = 1.0
        self.alignment = 'LEFT'

    def _child(self):
        return _FakeLayout(self._calls)

    def box(self):
        return self._child()

    def row(self, align=False):
        del align
        return self._child()

    def column(self, align=False):
        del align
        return self._child()

    def split(self, factor=0.5, align=False):
        del factor, align
        return self._child()

    def label(self, text="", icon='NONE', **kwargs):
        del icon, kwargs
        self._calls.append(("label", text))

    def prop(self, data, propname, **kwargs):
        del data, kwargs
        self._calls.append(("prop", propname))

    def operator(self, idname, text="", **kwargs):
        del text, kwargs
        self._calls.append(("operator", idname))
        return _FakeLayout(self._calls)

    def menu(self, idname, text="", **kwargs):
        del text, kwargs
        self._calls.append(("menu", idname))

    def template_list(self, listtype_name, list_id, dataptr, propname, active_dataptr, active_propname, **kwargs):
        del list_id, dataptr, active_dataptr, kwargs
        self._calls.append(("template_list", listtype_name, propname, active_propname))

    def separator(self):
        pass


def test_get_set_texel_density_object_and_edit_mode():
    _purge()
    td_mod = module("texel_density")
    settings = bpy.context.scene.intelligent_uv_settings
    settings.uv_layer_name = "SmartUV"
    settings.texture_resolution_mode = '2K'
    settings.td_unit = 'PX_M'

    # 2x2m quad with [0,1]^2 UV -> 1024 px/m @ 2048px
    obj = _make_uv_mesh("TDOpsQuad", [(0.0, 0.0, 2.0, 2.0)], uv_scale=0.5)

    assert bpy.ops.intelligent_uv.get_texel_density() == {'FINISHED'}
    assert abs(settings.td_target_px_m - 1024.0) < 1.0, f"Expected ~1024, got {settings.td_target_px_m}"

    settings.td_target_px_m = 512.0
    assert bpy.ops.intelligent_uv.set_texel_density() == {'FINISHED'}
    got_obj = td_mod.measure_texel_density_px_m(obj, obj.data.uv_layers["SmartUV"], None, 2048.0)
    assert abs(got_obj - 512.0) < 1.0, f"Expected ~512 after Object Mode set, got {got_obj}"

    # Edit Mode round trip
    bpy.ops.object.mode_set(mode='EDIT')
    bpy.ops.mesh.select_all(action='SELECT')
    assert bpy.ops.intelligent_uv.get_texel_density() == {'FINISHED'}
    assert abs(settings.td_target_px_m - 512.0) < 1.0
    settings.td_target_px_m = 256.0
    assert bpy.ops.intelligent_uv.set_texel_density() == {'FINISHED'}
    assert obj.mode == 'EDIT'
    bpy.ops.object.mode_set(mode='OBJECT')
    got_edit = td_mod.measure_texel_density_px_m(obj, obj.data.uv_layers["SmartUV"], None, 2048.0)
    assert abs(got_edit - 256.0) < 1.0, f"Expected ~256 after Edit Mode set, got {got_edit}"


def test_trim_band_add_remove_and_ul_list():
    _purge()
    settings = bpy.context.scene.intelligent_uv_settings
    settings.trim_bands.clear()

    assert bpy.ops.intelligent_uv.remove_trim_band.poll() is False
    assert bpy.ops.intelligent_uv.add_trim_band() == {'FINISHED'}
    assert bpy.ops.intelligent_uv.add_trim_band() == {'FINISHED'}
    assert len(settings.trim_bands) == 2
    assert settings.trim_bands[0].name == "Band_1"
    assert settings.trim_bands[1].name == "Band_2"
    assert settings.trim_active_index == 1

    assert bpy.ops.intelligent_uv.remove_trim_band.poll() is True
    assert bpy.ops.intelligent_uv.remove_trim_band() == {'FINISHED'}
    assert len(settings.trim_bands) == 1

    assert hasattr(bpy.types, "INTELLIGENT_UV_UL_trim_bands")
    ul = bpy.types.INTELLIGENT_UV_UL_trim_bands
    calls = []
    fake = _FakeLayout(calls)
    dummy_self = type("DummyUL", (), {"layout_type": 'DEFAULT'})()
    ul.draw_item(
        dummy_self, bpy.context, fake, settings, settings.trim_bands[0],
        0, settings, "trim_active_index", 0,
    )
    prop_names = [c[1] for c in calls if c[0] == "prop"]
    assert "name" in prop_names and "mode" in prop_names


def test_load_trimsheet_svg_and_fit_to_trimsheet_obj_and_edit_mode():
    _purge()
    settings = bpy.context.scene.intelligent_uv_settings
    settings.uv_layer_name = "SmartUV"
    settings.texture_resolution_mode = '2K'
    settings.trim_bands.clear()

    svg_text = """<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1024 1024">
  <rect id="BandA" x="0" y="0" width="1024" height="512" data-mode="FIT" />
  <rect id="BandB" x="0" y="512" width="1024" height="512" data-mode="PACK_INSIDE_TRIM" />
</svg>
"""
    with tempfile.TemporaryDirectory() as tmpdir:
        svg_path = os.path.join(tmpdir, "bands.svg")
        json_path = os.path.join(tmpdir, "bands.json")
        with open(svg_path, "w", encoding="utf-8") as fh:
            fh.write(svg_text)

        assert bpy.ops.intelligent_uv.load_trimsheet_svg(filepath=svg_path, clear_existing=True) == {'FINISHED'}
        assert len(settings.trim_bands) == 2

        ok, _msg = module("trimsheet").save_trimsheet_json(json_path, settings.trim_bands)
        assert ok is True
        assert bpy.ops.intelligent_uv.load_trimsheet_svg(filepath=json_path, clear_existing=False) == {'FINISHED'}
        assert len(settings.trim_bands) == 4

    # Keep 2 clean bands for fit test
    settings.trim_bands.remove(3)
    settings.trim_bands.remove(2)

    obj = _make_uv_mesh("FitTrimObj", [(0.0, 0.0, 0.8, 0.4), (2.0, 0.0, 2.3, 0.3)])
    assert bpy.ops.intelligent_uv.fit_to_trimsheet() == {'FINISHED'}
    uv_lay = obj.data.uv_layers["SmartUV"]
    for entry in uv_lay.data:
        assert -1e-4 <= entry.uv.x <= 1.0 + 1e-4 and -1e-4 <= entry.uv.y <= 1.0 + 1e-4

    bpy.ops.object.mode_set(mode='EDIT')
    assert bpy.ops.intelligent_uv.fit_to_trimsheet() == {'FINISHED'}
    assert obj.mode == 'EDIT'
    bpy.ops.object.mode_set(mode='OBJECT')


def test_ui_panel_draw_with_v13_sections():
    _purge()
    _make_uv_mesh("UIDrawObj", [(0.0, 0.0, 1.0, 1.0)])
    settings = bpy.context.scene.intelligent_uv_settings
    settings.show_advanced = True
    settings.td_mode = 'TARGET_PX_M'
    settings.seam_method = 'HYBRID_HS'
    settings.use_udim = True
    if len(settings.trim_bands) == 0:
        bpy.ops.intelligent_uv.add_trim_band()

    panel_cls = getattr(bpy.types, "VIEW3D_PT_intelligent_uv")
    calls = []
    fake_layout = _FakeLayout(calls)
    dummy_panel = type("DummyPanel", (), {
        "layout": fake_layout,
        "_draw_advanced": lambda self, lay, st: panel_cls._draw_advanced(self, lay, st),
    })()
    panel_cls.draw(dummy_panel, bpy.context)

    ops_drawn = {c[1] for c in calls if c[0] == "operator"}
    props_drawn = {c[1] for c in calls if c[0] == "prop"}
    lists_drawn = [c for c in calls if c[0] == "template_list"]

    expected_ops = {
        "intelligent_uv.get_texel_density",
        "intelligent_uv.set_texel_density",
        "intelligent_uv.add_trim_band",
        "intelligent_uv.remove_trim_band",
        "intelligent_uv.load_trimsheet_svg",
        "intelligent_uv.fit_to_trimsheet",
    }
    missing_ops = sorted(expected_ops - ops_drawn)
    assert not missing_ops, f"Missing v1.3 operators in UI draw: {missing_ops}"
    assert any(l[1] == "INTELLIGENT_UV_UL_trim_bands" and l[2] == "trim_bands" and l[3] == "trim_active_index" for l in lists_drawn)
    for p in ("td_target_px_m", "td_unit", "allow_udim_overflow", "hard_surface_tubular", "respect_sharp_edges", "udim_auto_spill", "udim_material_rules"):
        assert p in props_drawn, f"Expected '{p}' drawn in UI"


TESTS = (
    test_get_set_texel_density_object_and_edit_mode,
    test_trim_band_add_remove_and_ul_list,
    test_load_trimsheet_svg_and_fit_to_trimsheet_obj_and_edit_mode,
    test_ui_panel_draw_with_v13_sections,
)


if __name__ == "__main__":
    addon = importlib.import_module(PACKAGE)
    addon.register()
    passed = 0
    failed = 0
    try:
        for test in TESTS:
            try:
                test()
                print(f"CHECK {test.__name__} PASS")
                passed += 1
            except Exception:
                print(f"CHECK {test.__name__} FAIL")
                failed += 1
                traceback.print_exc()
        _purge()
    finally:
        try:
            addon.unregister()
        except Exception:
            pass
    print(f"RISULTATO passati={passed} falliti={failed} totale={len(TESTS)}")
    sys.exit(1 if failed else 0)
