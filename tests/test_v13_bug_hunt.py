# -*- coding: utf-8 -*-
"""
Adversarial & edge-case bug hunt tests for v1.3.0:
  - Multi-part hard-surface asset (bent pipe + chamfered box + scaled bracket + bolt)
    with HYBRID_HS + BITMASK + TARGET_PX_M -> 0 overlaps, 0 flips, accurate world TD
  - Degenerate zero-area triangles & loose edges under hard_surface_seams & bitmask_pack_islands
  - Malformed/empty SVG & empty trim_bands under load_trimsheet_svg & fit_to_trimsheet
  - Invalid JSON in udim_material_rules (graceful fallback without crash)
  - Edit Mode get_texel_density / set_texel_density on partial face selection
"""

import importlib
import math
import os
import sys
import tempfile
import traceback
from types import SimpleNamespace

import bmesh
import bpy
from mathutils import Vector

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
    for mat in list(bpy.data.materials):
        if mat.users == 0:
            bpy.data.materials.remove(mat)


def _link_bmesh(name, bm, scale=(1.0, 1.0, 1.0), uv_name="SmartUV", mat_names=None):
    bm.normal_update()
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    mesh.validate()
    mesh.update()
    if mat_names:
        for mn in mat_names:
            mesh.materials.append(bpy.data.materials.new(mn))
    if uv_name in mesh.uv_layers:
        mesh.uv_layers.active = mesh.uv_layers[uv_name]
    obj = bpy.data.objects.new(name, mesh)
    obj.scale = scale
    bpy.context.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    obj.select_set(True)
    bpy.context.view_layer.update()
    return obj


def _add_bent_pipe_to_bm(bm, offset=(0.0, 0.0, 0.0), radius=0.2, segments=12, bend_steps=8, bend_radius=0.8):
    ox, oy, oz = offset
    rings = []
    for step in range(bend_steps + 1):
        theta = (math.pi * 0.5) * (step / float(bend_steps))
        cx = ox + bend_radius * (1.0 - math.cos(theta))
        cz = oz + bend_radius * math.sin(theta)
        radial = Vector((-math.cos(theta), 0.0, math.sin(theta)))
        side = Vector((0.0, 1.0, 0.0))
        ring = []
        for seg in range(segments):
            phi = (2.0 * math.pi) * (seg / float(segments))
            pt = Vector((cx, oy, cz)) + radial * (radius * math.cos(phi)) + side * (radius * math.sin(phi))
            ring.append(bm.verts.new(pt))
        rings.append(ring)
    for step in range(bend_steps):
        for seg in range(segments):
            nxt = (seg + 1) % segments
            bm.faces.new((rings[step][seg], rings[step][nxt], rings[step + 1][nxt], rings[step + 1][seg]))


def test_multi_part_hard_surface_hybrid_bitmask_target_td():
    _purge()
    api = module("api")
    td_mod = module("texel_density")
    dist_mod = module("distortion")

    # Build multi-part asset (bent pipe + chamfered housing + bolt quad) with unapplied (1, 1, 2) scale
    bm = bmesh.new()
    _add_bent_pipe_to_bm(bm, offset=(0.0, 0.0, 0.0))

    # Chamfered housing
    bm_box = bmesh.new()
    bmesh.ops.create_cube(bm_box, size=1.0)
    bmesh.ops.bevel(bm_box, geom=list(bm_box.edges), offset=0.1, segments=1, profile=0.5, affect='EDGES')
    bmesh.ops.translate(bm_box, verts=list(bm_box.verts), vec=(3.0, 0.0, 0.0))
    tmp_mesh = bpy.data.meshes.new("TmpHousing")
    bm_box.to_mesh(tmp_mesh)
    bm_box.free()
    bm.from_mesh(tmp_mesh)
    bpy.data.meshes.remove(tmp_mesh)

    # Small bolt quad
    v0 = bm.verts.new((5.0, 0.0, 0.0))
    v1 = bm.verts.new((5.2, 0.0, 0.0))
    v2 = bm.verts.new((5.2, 0.2, 0.0))
    v3 = bm.verts.new((5.0, 0.2, 0.0))
    bm.faces.new((v0, v1, v2, v3))

    obj = _link_bmesh("MultiHardSurface", bm, scale=(1.0, 1.0, 2.0))

    settings = api.default_settings()
    settings.seam_method = 'HYBRID_HS'
    settings.pack_engine = 'BITMASK'
    settings.pack_grid_size = '512'
    settings.td_mode = 'TARGET_PX_M'
    settings.td_target_px_m = 256.0
    settings.texture_resolution_mode = '2K'
    settings.stop_on_blockers = False
    settings.allow_udim_overflow = True

    res = api.run_pipeline(obj, settings=settings, context=bpy.context)
    assert res["ok"] is True, f"Pipeline failed: {res.get('errors')} / {res.get('warnings')}"

    uv_layer = obj.data.uv_layers["SmartUV"]
    overlaps = res.get("overlaps") or {}
    assert overlaps.get("real", 0) == 0, f"Expected 0 real overlaps, got {overlaps}"
    flipped = dist_mod.detect_flipped_faces(obj.data, uv_layer)
    assert len(flipped) == 0, f"Expected 0 flipped faces, got {len(flipped)}"

    got_td = td_mod.measure_texel_density_px_m(obj, uv_layer, None, 2048.0)
    assert abs(got_td - 256.0) / 256.0 < 0.05, f"Expected ~256 px/m world TD, got {got_td}"


def test_degenerate_triangles_and_loose_edges():
    _purge()
    bm = bmesh.new()
    # Valid quad
    q0 = bm.verts.new((0.0, 0.0, 0.0))
    q1 = bm.verts.new((1.0, 0.0, 0.0))
    q2 = bm.verts.new((1.0, 1.0, 0.0))
    q3 = bm.verts.new((0.0, 1.0, 0.0))
    bm.faces.new((q0, q1, q2, q3))

    # Zero-area collinear triangle
    t0 = bm.verts.new((2.0, 0.0, 0.0))
    t1 = bm.verts.new((2.5, 0.0, 0.0))
    t2 = bm.verts.new((3.0, 0.0, 0.0))
    bm.faces.new((t0, t1, t2))

    # Loose edge
    l0 = bm.verts.new((4.0, 0.0, 0.0))
    l1 = bm.verts.new((4.0, 1.0, 0.0))
    bm.edges.new((l0, l1))

    uv_lay = bm.loops.layers.uv.new("SmartUV")
    for f in bm.faces:
        for loop in f.loops:
            loop[uv_lay].uv = (loop.vert.co.x * 0.2, loop.vert.co.y * 0.2)

    obj = _link_bmesh("DegenerateAndLoose", bm)
    ma = module("mesh_analysis").MeshAnalyzer.analyze(obj.data)
    assert ma.ok is True
    mat = module("material_analysis").MaterialAnalyzer.analyze(obj)
    hs = module("hard_surface_seams").plan_hard_surface_seams(
        ma, mat, SimpleNamespace(separate_by_material=False, respect_sharp_edges=False, hard_surface_tubular=True)
    )
    assert hs.ok is True

    isl = module("island_extraction").IslandExtractor.analyze(
        obj, settings=SimpleNamespace(uv_layer_name="SmartUV")
    )
    pack_res = module("packer").bitmask_pack_islands(
        obj.data, obj.data.uv_layers["SmartUV"], isl.islands, preserve_scale=False
    )
    assert pack_res.ok is True
    for entry in obj.data.uv_layers["SmartUV"].data:
        assert math.isfinite(entry.uv.x) and math.isfinite(entry.uv.y)


def test_malformed_svg_and_empty_trim_bands():
    _purge()
    ts = module("trimsheet")
    settings = bpy.context.scene.intelligent_uv_settings
    settings.trim_bands.clear()

    with tempfile.TemporaryDirectory() as tmpdir:
        bad_svg = os.path.join(tmpdir, "bad.svg")
        with open(bad_svg, "w", encoding="utf-8") as fh:
            fh.write("<svg><rect unclosed")
        raised = False
        try:
            ts.load_trimsheet_svg(bad_svg)
        except Exception:
            raised = True
        assert raised is True

        for bad_path in (bad_svg, os.path.join(tmpdir, "missing.svg")):
            try:
                op_res = bpy.ops.intelligent_uv.load_trimsheet_svg(filepath=bad_path)
                assert op_res == {'CANCELLED'}
            except RuntimeError:
                # Blender raises RuntimeError when an operator reports ERROR + CANCELLED
                pass

        empty_svg = os.path.join(tmpdir, "empty.svg")
        with open(empty_svg, "w", encoding="utf-8") as fh:
            fh.write('<svg viewBox="0 0 100 100"><rect x="0" y="0" width="0" height="10" /></svg>')
        assert ts.load_trimsheet_svg(empty_svg) == []
        assert bpy.ops.intelligent_uv.load_trimsheet_svg(filepath=empty_svg) == {'CANCELLED'}

    bm = bmesh.new()
    bmesh.ops.create_grid(bm, x_segments=1, y_segments=1, size=1.0)
    bm.loops.layers.uv.new("SmartUV")
    obj = _link_bmesh("EmptyTrimTarget", bm)
    isl = module("island_extraction").IslandExtractor.analyze(
        obj, settings=SimpleNamespace(uv_layer_name="SmartUV")
    )
    fit_res = ts.fit_islands_to_trimsheet(obj.data, obj.data.uv_layers["SmartUV"], isl, [])
    assert fit_res["ok"] is False and len(fit_res["warnings"]) >= 1
    assert bpy.ops.intelligent_uv.fit_to_trimsheet.poll() is False


def test_invalid_json_udim_material_rules():
    _purge()
    udim = module("udim")
    assert udim.parse_material_tile_rules("{not valid json!!") == []

    bm = bmesh.new()
    for idx in range(2):
        x0 = float(idx * 2)
        v0 = bm.verts.new((x0, 0.0, 0.0))
        v1 = bm.verts.new((x0 + 1.0, 0.0, 0.0))
        v2 = bm.verts.new((x0 + 1.0, 1.0, 0.0))
        v3 = bm.verts.new((x0, 1.0, 0.0))
        f = bm.faces.new((v0, v1, v2, v3))
        f.material_index = idx
    uv_lay = bm.loops.layers.uv.new("SmartUV")
    for f in bm.faces:
        for loop in f.loops:
            loop[uv_lay].uv = (loop.vert.co.x * 0.1, loop.vert.co.y * 0.1)

    obj = _link_bmesh("InvalidRulesUDIM", bm, mat_names=["MatA", "MatB"])
    mat_an = module("material_analysis").MaterialAnalyzer.analyze(obj)
    isl_an = module("island_extraction").IslandExtractor.analyze(
        obj, settings=SimpleNamespace(uv_layer_name="SmartUV")
    )
    settings = SimpleNamespace(
        udim_max_tiles=10,
        udim_auto_spill=False,
        udim_material_rules="{not valid json!!",
        uv_layer_name="SmartUV",
        pack_grid_size="512",
    )
    res = udim.apply(obj.data, obj.data.uv_layers["SmartUV"], isl_an, mat_an, settings, obj=obj)
    assert res.tiles == 2 and res.mode == "material"


def test_edit_mode_partial_selection_get_set_td():
    _purge()
    td_mod = module("texel_density")
    settings = bpy.context.scene.intelligent_uv_settings
    settings.uv_layer_name = "SmartUV"
    settings.texture_resolution_mode = '2K'
    settings.td_unit = 'PX_M'

    bm = bmesh.new()
    # Face 0: 1x1m -> [0,1]^2 UV => 2048 px/m
    a0 = bm.verts.new((0.0, 0.0, 0.0))
    a1 = bm.verts.new((1.0, 0.0, 0.0))
    a2 = bm.verts.new((1.0, 1.0, 0.0))
    a3 = bm.verts.new((0.0, 1.0, 0.0))
    f0 = bm.faces.new((a0, a1, a2, a3))
    # Face 1: 2x2m -> [0,1]^2 UV => 1024 px/m
    b0 = bm.verts.new((3.0, 0.0, 0.0))
    b1 = bm.verts.new((5.0, 0.0, 0.0))
    b2 = bm.verts.new((5.0, 2.0, 0.0))
    b3 = bm.verts.new((3.0, 2.0, 0.0))
    f1 = bm.faces.new((b0, b1, b2, b3))

    bm.faces.ensure_lookup_table()
    uv_lay = bm.loops.layers.uv.new("SmartUV")
    for f, uv_coords in ((f0, ((0, 0), (1, 0), (1, 1), (0, 1))),
                         (f1, ((0, 0), (1, 0), (1, 1), (0, 1)))):
        for loop, uv in zip(f.loops, uv_coords):
            loop[uv_lay].uv = uv

    obj = _link_bmesh("PartialEditTD", bm)

    # Enter Edit Mode and select ONLY face 1
    bpy.ops.object.mode_set(mode='EDIT')
    bpy.ops.mesh.select_all(action='DESELECT')
    bm_edit = bmesh.from_edit_mesh(obj.data)
    bm_edit.faces.ensure_lookup_table()
    bm_edit.faces[1].select = True
    bmesh.update_edit_mesh(obj.data, loop_triangles=False, destructive=False)

    assert bpy.ops.intelligent_uv.get_texel_density() == {'FINISHED'}
    assert abs(settings.td_target_px_m - 1024.0) < 1.0, (
        f"Expected partial Edit Mode Get TD to sample face 1 (~1024), got {settings.td_target_px_m}"
    )

    settings.td_target_px_m = 512.0
    assert bpy.ops.intelligent_uv.set_texel_density() == {'FINISHED'}
    bpy.ops.object.mode_set(mode='OBJECT')

    uv_layer = obj.data.uv_layers["SmartUV"]
    td0 = td_mod.measure_texel_density_px_m(obj, uv_layer, [0], 2048.0)
    td1 = td_mod.measure_texel_density_px_m(obj, uv_layer, [1], 2048.0)
    assert abs(td0 - 2048.0) < 1.0, f"Unselected face 0 should remain ~2048 px/m, got {td0}"
    assert abs(td1 - 512.0) < 1.0, f"Selected face 1 should scale to ~512 px/m, got {td1}"


TESTS = (
    test_multi_part_hard_surface_hybrid_bitmask_target_td,
    test_degenerate_triangles_and_loose_edges,
    test_malformed_svg_and_empty_trim_bands,
    test_invalid_json_udim_material_rules,
    test_edit_mode_partial_selection_get_set_td,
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
