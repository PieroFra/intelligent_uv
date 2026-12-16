# -*- coding: utf-8 -*-
"""Torus unwrap and boundary-cut topology on a closed surface.

Covers the module-4 hardening pass: a smooth closed torus must be cut into a
few developable regions and unwrapped without flips or overlaps, while a
closed uncut torus must stay a single unresolved region instead of being
silently "completed" by the boundary-cut pass. The last check guards the
native edition: api.py must not name any external engine token.
"""

import importlib
import os
import re
import sys
import traceback

import bpy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(ROOT))
PACKAGE = os.path.basename(ROOT)

ANGLE_ERROR_LIMIT = 7.18
ISLAND_LIMIT = (1, 4)
FORBIDDEN_TOKENS = re.compile(
    r"(?i)rizom|subprocess|external editor|\.exe\b|open_in_rizom|use_rizom"
)

_created = []


def _api():
    return importlib.import_module(PACKAGE + ".api")


def _seam_topology():
    return importlib.import_module(PACKAGE + ".seam_topology")


def _mesh_analyzer():
    return importlib.import_module(PACKAGE + ".mesh_analysis").MeshAnalyzer


def _add_torus(major, minor):
    """Adds a clean torus: no seams, no UV layers, sole selected object."""
    for item in list(bpy.context.view_layer.objects):
        item.select_set(False)
    bpy.ops.mesh.primitive_torus_add(
        major_segments=major, minor_segments=minor, location=(0.0, 0.0, 0.0),
    )
    obj = bpy.context.object
    assert obj is not None and obj.type == 'MESH', (
        "Torus {}x{} not created".format(major, minor)
    )
    mesh = obj.data
    for edge in mesh.edges:
        edge.use_seam = False
    for layer in list(mesh.uv_layers):
        mesh.uv_layers.remove(layer)
    _created.append(obj)
    return obj


def _wipe_created():
    for obj in list(_created):
        try:
            mesh = obj.data
            bpy.data.objects.remove(obj, do_unlink=True)
            if mesh is not None and mesh.users == 0:
                bpy.data.meshes.remove(mesh)
        except Exception:
            pass
    _created.clear()


def _assert_clean_torus(res, label):
    """Checks the shape of one pipeline run on a closed smooth torus."""
    assert res['ok'] is True, (
        "{}: pipeline failed: {}".format(label, res.get('errors'))
    )

    distortion = res['distortion']
    assert distortion is not None, (
        "{}: distortion metrics missing (uv layer {!r})".format(
            label, res.get('uv_layer')
        )
    )

    assert ISLAND_LIMIT[0] <= res['islands'] <= ISLAND_LIMIT[1], (
        "{}: {} islands outside [{}, {}]: a closed torus is cut into a few "
        "developable regions, not fragmented.".format(
            label, res['islands'], ISLAND_LIMIT[0], ISLAND_LIMIT[1]
        )
    )

    assert distortion['angle_error_mean'] < ANGLE_ERROR_LIMIT, (
        "{}: mean angle error {:.2f} deg is not below {:.2f} deg".format(
            label, distortion['angle_error_mean'], ANGLE_ERROR_LIMIT
        )
    )

    assert distortion['flipped_faces'] == 0, (
        "{}: {} flipped faces".format(label, distortion['flipped_faces'])
    )

    assert res['overlaps']['real'] == 0, (
        "{}: {} overlapping island pairs".format(
            label, res['overlaps']['real']
        )
    )

    return "islands={} angle_error={:.2f} flipped={} overlaps={}".format(
        res['islands'], distortion['angle_error_mean'],
        distortion['flipped_faces'], res['overlaps']['real'],
    )


def test_torus_48x24_organic_slim():
    api = _api()
    obj = _add_torus(48, 24)
    settings = api.default_settings()
    settings.unwrap_method = 'MINIMUM_STRETCH'
    settings.slim_iterations = 10
    settings.unwrap_no_flip = True
    res = api.run_pipeline(obj, settings=settings)
    detail = _assert_clean_torus(res, "torus 48x24 MINIMUM_STRETCH")
    return "{} method={}".format(detail, res.get('unwrap_method_used') or '?')


def test_torus_32x16_auto_default():
    api = _api()
    obj = _add_torus(32, 16)
    res = api.run_pipeline(obj, settings=api.default_settings())
    detail = _assert_clean_torus(res, "torus 32x16 default settings")
    return "{} method={}".format(detail, res.get('unwrap_method_used') or '?')


def test_torus_32x16_no_symmetry_still_disks():
    api = _api()
    obj = _add_torus(32, 16)
    settings = api.default_settings()
    settings.symmetrize_seams = False
    res = api.run_pipeline(obj, settings=settings)
    detail = _assert_clean_torus(res, "torus 32x16 without symmetry")
    return "{} method={}".format(detail, res.get('unwrap_method_used') or '?')


def test_closed_torus_seam_topology_unchanged():
    analyzer = _mesh_analyzer()
    topology = _seam_topology()

    obj = _add_torus(8, 6)
    mesh = obj.data
    mesh_analysis = analyzer.analyze(mesh)
    assert mesh_analysis.ok, (
        "Mesh analysis failed on a closed 8x6 torus: "
        + (" | ".join(mesh_analysis.errors) or "unknown error")
    )

    # No seams at all: the surface is closed, so the completion pass has no
    # boundary loop to bridge and must report the torus as it is.
    result = topology.complete_analysis_boundary_cuts(
        mesh_analysis, [False] * len(mesh.edges)
    )

    assert len(result.unresolved_regions) == 1, (
        "{} unresolved regions on a closed uncut torus, expected 1: the whole "
        "surface stays one non-disk region.".format(
            len(result.unresolved_regions)
        )
    )

    assert len(result.added_edges) == 0, (
        "{} edges added on a closed uncut torus: a genus-1 surface with no "
        "boundary cannot be completed, it must be reported.".format(
            len(result.added_edges)
        )
    )

    return "regions=1 added_edges=0 faces={}".format(mesh_analysis.face_count)


def test_api_no_forbidden_native_tokens():
    path = os.path.join(ROOT, "api.py")
    assert os.path.isfile(path), "api.py not found at " + path
    with open(path, "r", encoding="utf-8") as handle:
        text = handle.read()

    hits = [
        (text.count("\n", 0, match.start()) + 1, match.group(0))
        for match in FORBIDDEN_TOKENS.finditer(text)
    ]

    assert not hits, (
        "api.py names an external engine token on line(s): "
        + ", ".join("{}:{!r}".format(line, token) for line, token in hits[:5])
    )

    return "api.py clean, {} lines".format(text.count("\n") + 1)


def _run_check(name, function):
    try:
        detail = function()
    except Exception as exc:
        print("CHECK {} FAIL {}".format(name, exc))
        traceback.print_exc()
        return False
    print("CHECK {} PASS {}".format(name, detail if detail else "ok"))
    return True


def main():
    addon = None
    checks = [
        ("test_torus_48x24_organic_slim", test_torus_48x24_organic_slim),
        ("test_torus_32x16_auto_default", test_torus_32x16_auto_default),
        (
            "test_torus_32x16_no_symmetry_still_disks",
            test_torus_32x16_no_symmetry_still_disks,
        ),
        (
            "test_closed_torus_seam_topology_unchanged",
            test_closed_torus_seam_topology_unchanged,
        ),
        ("test_api_no_forbidden_native_tokens", test_api_no_forbidden_native_tokens),
    ]
    passed = 0
    failed = 0

    try:
        addon = importlib.import_module(PACKAGE)
        if not hasattr(bpy.types.Scene, "intelligent_uv_settings"):
            addon.register()

        for name, function in checks:
            if _run_check(name, function):
                passed += 1
            else:
                failed += 1
    except Exception as exc:
        failed = len(checks) - passed
        print("CHECK setup FAIL {}".format(exc))
        traceback.print_exc()
    finally:
        _wipe_created()
        if addon is not None:
            try:
                addon.unregister()
            except Exception:
                pass

    print("RISULTATO passati={} falliti={} totale={}".format(
        passed, failed, passed + failed
    ))


if __name__ == '__main__':
    main()
