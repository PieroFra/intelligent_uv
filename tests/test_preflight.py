# -*- coding: utf-8 -*-
"""Pre-flight checks on a healthy cube and a broken cube."""

import importlib
import os
import sys
import traceback

import bpy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(ROOT))
PACKAGE = os.path.basename(ROOT)


def module(name):
    return importlib.import_module(PACKAGE + '.' + name)


def _findings_signature(result):
    return (
        bool(result.ok),
        tuple((f.severity, f.title, f.detail, f.fix, int(f.count))
              for f in result.findings),
    )


def test_preflight():
    healthy_obj = None
    broken_obj = None
    try:
        bpy.ops.mesh.primitive_cube_add(size=2.0, location=(-3.0, 0.0, 0.0))
        healthy_obj = bpy.context.object
        assert healthy_obj is not None and healthy_obj.type == 'MESH', (
            "Cubo sano non creato"
        )

        bpy.ops.mesh.primitive_cube_add(size=2.0, location=(3.0, 0.0, 0.0))
        broken_obj = bpy.context.object
        assert broken_obj is not None and broken_obj.type == 'MESH', (
            "Cubo rotto non creato"
        )
        # Non-uniform object scale: a blocker for the pre-flight.
        broken_obj.scale = (2.0, 1.0, 1.0)

        preflight = module('preflight').Preflight
        mesh_analysis_mod = module('mesh_analysis')

        ma_broken = mesh_analysis_mod.MeshAnalyzer.analyze(broken_obj.data)
        res_broken = preflight.run(broken_obj, ma_broken)

        assert isinstance(res_broken.findings, list), "findings non e una lista"
        assert len(res_broken.findings) > 0, "Elenco controlli vuoto per il cubo rotto"
        assert res_broken.ok == (len(res_broken.blockers) == 0), (
            "Flag complessivo incoerente con la severita dei controlli"
        )
        assert not res_broken.ok, "Il cubo rotto dovrebbe avere errori bloccanti"
        for finding in res_broken.findings:
            assert isinstance(finding.title, str) and finding.title.strip(), (
                "Nome del controllo vuoto"
            )
            assert isinstance(finding.detail, str) and finding.detail.strip(), (
                "Messaggio del controllo vuoto"
            )

        ma_healthy = mesh_analysis_mod.MeshAnalyzer.analyze(healthy_obj.data)
        res_healthy = preflight.run(healthy_obj, ma_healthy)

        assert res_healthy.ok, "Il cubo sano non dovrebbe produrre errori bloccanti"
        assert len(res_healthy.blockers) == 0, "Il cubo sano produce errori bloccanti"
        assert res_healthy.ok == (len(res_healthy.blockers) == 0), (
            "Flag complessivo incoerente (cubo sano)"
        )

        ma_broken_2 = mesh_analysis_mod.MeshAnalyzer.analyze(broken_obj.data)
        res_broken_2 = preflight.run(broken_obj, ma_broken_2)
        assert _findings_signature(res_broken) == _findings_signature(res_broken_2), (
            "Due chiamate identiche danno esito diverso"
        )
    finally:
        for obj in (healthy_obj, broken_obj):
            if obj is not None:
                try:
                    bpy.data.objects.remove(obj, do_unlink=True)
                except Exception:
                    pass


class _FailedAnalysis:
    """Analisi fallita: `ok=False`, liste vuote, errore gia' registrato.

    E' la forma che `MeshAnalyzer.analyze` restituisce su una mesh senza facce:
    nessun attributo da controllare, quindi ogni check del pre-flight tace e il
    vecchio codice dichiarava la mesh pulita.
    """

    def __init__(self, errors=("The mesh has no faces.",)):
        self.ok = False
        self.errors = list(errors)
        self.warnings = []
        self.vertex_count = 0
        self.edge_count = 0
        self.face_count = 0
        self.total_area = 0.0
        self.face_areas = []
        self.face_normals = []
        self.edge_lengths = []
        self.non_manifold_edges = set()
        self.boundary_edges = set()
        self.component_count = 0
        self.faces_per_edge = []
        self.face_vertices = []


def _assert_blocker_on_failed_analysis(result, needle, label):
    assert result.ok is False, (
        "{}: l'analisi e' fallita ma il pre-flight dichiara ok={!r} con {} "
        "controlli e riepilogo {!r}".format(
            label, result.ok, len(result.findings), result.summary())
    )
    assert result.blockers, (
        "{}: l'analisi e' fallita ma nessun controllo e' bloccante: {}".format(
            label, [f.format() for f in result.findings])
    )

    head = result.blockers[0]
    text = "{} {}".format(head.title, head.detail)
    assert needle.lower() in text.lower(), (
        "{}: il blocco non riporta {!r}: titolo={!r} dettaglio={!r}".format(
            label, needle, head.title, head.detail)
    )

    summary = result.summary()
    assert "clean" not in summary.lower(), (
        "{}: il riepilogo dichiara la mesh pulita nonostante il blocco: {!r}"
        .format(label, summary)
    )
    assert "blocking" in summary.lower(), (
        "{}: il riepilogo non conta i blocchi: {!r}".format(label, summary)
    )


def test_preflight_failed_analysis_is_blocker():
    """S7: `mesh_analysis.ok=False` non puo' produrre "Mesh is clean"."""
    preflight = module('preflight').Preflight

    bpy.ops.mesh.primitive_cube_add(size=2.0, location=(0.0, 0.0, 0.0))
    obj = bpy.context.object
    try:
        assert obj is not None and obj.type == 'MESH', "Cubo non creato"
        result = preflight.run(obj, _FailedAnalysis())
        _assert_blocker_on_failed_analysis(
            result, "The mesh has no faces.", "analisi non ok")
    finally:
        if obj is not None:
            try:
                bpy.data.objects.remove(obj, do_unlink=True)
            except Exception:
                pass


def test_preflight_missing_analysis_is_blocker():
    """S7: senza analisi non si puo' dire nulla, e non lo si dice come 'pulita'."""
    preflight = module('preflight').Preflight
    result = preflight.run(None, None)
    _assert_blocker_on_failed_analysis(result, "analysis", "analisi assente")


def test_preflight_real_empty_mesh_is_blocker():
    """S7: la mesh vera senza facce - il caso in cui l'operatore diceva 'clean'."""
    preflight = module('preflight').Preflight
    mesh_analysis_mod = module('mesh_analysis')

    mesh = bpy.data.meshes.new("preflight_empty_mesh")
    obj = bpy.data.objects.new("preflight_empty", mesh)
    bpy.context.scene.collection.objects.link(obj)
    try:
        ma = mesh_analysis_mod.MeshAnalyzer.analyze(mesh)
        assert not ma.ok, "La fixture senza facce non ha prodotto un'analisi fallita"
        assert ma.errors, "L'analisi fallita non riporta l'errore"
        result = preflight.run(obj, ma)
        _assert_blocker_on_failed_analysis(
            result, ma.errors[0], "mesh senza facce")
    finally:
        try:
            if obj.name in bpy.data.objects:
                bpy.data.objects.remove(obj, do_unlink=True)
        except Exception:
            pass
        try:
            if mesh.users == 0 and mesh.name in bpy.data.meshes:
                bpy.data.meshes.remove(mesh)
        except Exception:
            pass


def main():
    tests = [
        ("preflight_healthy_and_broken", test_preflight),
        ("preflight_failed_analysis_is_blocker",
         test_preflight_failed_analysis_is_blocker),
        ("preflight_missing_analysis_is_blocker",
         test_preflight_missing_analysis_is_blocker),
        ("preflight_real_empty_mesh_is_blocker",
         test_preflight_real_empty_mesh_is_blocker),
    ]
    passed = 0
    failed = 0
    for name, fn in tests:
        try:
            fn()
            passed += 1
            print("CHECK {} PASS".format(name))
        except Exception as exc:
            failed += 1
            print("CHECK {} FAIL {}: {}".format(name, type(exc).__name__, exc))
            traceback.print_exc()
    print("RISULTATO passati={} falliti={} totale={}".format(
        passed, failed, len(tests)))


if __name__ == '__main__':
    main()
