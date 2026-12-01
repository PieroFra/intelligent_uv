# -*- coding: utf-8 -*-
"""S11: il criterio "isola non risolta" non deve dipendere dalle unita' di scena.

`uv_executor._count_unsolved_islands` e `recovery.find_failed_islands`
decidono se un'unita' di unwrap ha fallito confrontando l'area UV con l'area
3D. Con una soglia assoluta (uv_area / mesh_area < 1e-5) lo stesso layout
corretto viene dichiarato fallito appena la scena e' espressa in unita' piu'
grandi: la densita' di un piano 40x40 con UV normalizzate passa da 0.996 a
9.96e-07 fra scala 1 e scala 1000 (prova: `_esperimenti/layout_packing/
p56_uv_executor.py`, caso E4/E4b).

Il confronto deve essere relativo alla mediana delle densita' delle isole, con
la densita' zero trattata a parte: quello che conta e' se un'isola e' crollata
rispetto alle altre, non quanto e' grande la scena.
"""

import importlib
import os
import sys
import traceback

import bpy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(ROOT))
PACKAGE = os.path.basename(ROOT)


def module(name):
    return importlib.import_module(PACKAGE + "." + name)


def _remove(obj):
    try:
        if obj is not None:
            bpy.data.objects.remove(obj, do_unlink=True)
    except Exception:
        pass
    try:
        mesh = getattr(obj, "data", None)
        if mesh is not None and getattr(mesh, "users", 1) == 0:
            bpy.data.meshes.remove(mesh)
    except Exception:
        pass


def _grid_object(name, side, cells=8):
    """Griglia quad di lato `side` (unita' di scena) in un'unica isola.

    Le UV sono la proiezione piana normalizzata su [0, 1]: densita' uniforme,
    nessuna isola crollata, indipendentemente da `side`.
    """
    verts = []
    quads = []
    for i in range(cells + 1):
        for j in range(cells + 1):
            verts.append((side * i / cells, side * j / cells, 0.0))
    stride = cells + 1
    for i in range(cells):
        for j in range(cells):
            a = i * stride + j
            b = (i + 1) * stride + j
            quads.append((a, b, b + 1, a + 1))

    mesh = bpy.data.meshes.new(name + "_mesh")
    mesh.from_pydata(verts, [], quads)
    mesh.update()

    layer = mesh.uv_layers.new(name="SmartUV")
    mesh.uv_layers.active = layer
    for poly in mesh.polygons:
        for k, li in enumerate(poly.loop_indices):
            co = mesh.vertices[mesh.loops[li].vertex_index].co
            layer.data[li].uv = (co.x / side, co.y / side)
    mesh.update()

    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def test_unsolved_islands_scale_independent():
    """S11 (uv_executor): la stessa mesh corretta in scala 1 e 1000 resta risolta."""
    objects = []
    try:
        executor = module("uv_executor").MinimalUVExecutor
        report = []
        for side in (1.0, 1000.0):
            obj = _grid_object("scale_{0}".format(int(side)), side)
            objects.append(obj)
            layer = obj.data.uv_layers["SmartUV"]
            unsolved, total = executor._count_unsolved_islands(obj.data, layer)
            report.append(
                "scala {0}: unsolved={1} isole={2}".format(int(side), unsolved, total)
            )
            assert total == 1, (
                "La griglia UV deve essere una sola isola, trovate %d (%s)"
                % (total, "; ".join(report))
            )
            assert unsolved == 0, (
                "Mesh corretta dichiarata non risolta: %s" % "; ".join(report)
            )
        return "; ".join(report)
    finally:
        for obj in objects:
            _remove(obj)


def test_find_failed_islands_scale_independent():
    """S11 (recovery): nessuna isola fallita su una mesh corretta, a ogni scala.

    E la stessa funzione deve continuare a dichiarare fallita un'isola
    realmente crollata (tutte le UV a zero): il criterio cambia, la capacita'
    di accorgersi di un fallimento vero no.
    """
    objects = []
    try:
        recovery = module("recovery")
        island_mod = module("island_extraction")
        mesh_analysis_mod = module("mesh_analysis")
        report = []

        for side in (1.0, 1000.0):
            obj = _grid_object("recovery_{0}".format(int(side)), side)
            objects.append(obj)
            mesh = obj.data
            layer = mesh.uv_layers["SmartUV"]

            mesh_analysis = mesh_analysis_mod.MeshAnalyzer.analyze(mesh)
            assert getattr(mesh_analysis, "ok", False), (
                "Analisi mesh fallita a scala %d: %s"
                % (int(side), "; ".join(getattr(mesh_analysis, "errors", [])[:3]))
            )
            island_analysis = island_mod.IslandExtractor.analyze(obj=obj)
            assert getattr(island_analysis, "ok", False), (
                "Analisi isole fallita a scala %d" % int(side)
            )

            failed = recovery.find_failed_islands(
                mesh, layer, island_analysis, mesh_analysis
            )
            report.append(
                "scala {0}: isole_fallite={1}/{2}".format(
                    int(side), len(failed), len(island_analysis.islands or [])
                )
            )
            assert failed == [], (
                "Mesh corretta dichiarata fallita: %s" % "; ".join(report)
            )

            # Crollo reale: tutte le UV a zero. Deve restare dichiarato.
            for item in layer.data:
                item.uv = (0.0, 0.0)
            collapsed = recovery.find_failed_islands(
                mesh, layer, island_analysis, mesh_analysis
            )
            assert len(collapsed) == 1, (
                "Isola con UV tutte a zero non dichiarata fallita: %d (%s)"
                % (len(collapsed), "; ".join(report))
            )
        return "; ".join(report)
    finally:
        for obj in objects:
            _remove(obj)


if __name__ == "__main__":
    passed = 0
    failed = 0
    tests = (
        test_unsolved_islands_scale_independent,
        test_find_failed_islands_scale_independent,
    )
    for test in tests:
        try:
            detail = test()
            passed += 1
            print("CHECK {0} PASS {1}".format(test.__name__, detail or ""))
        except Exception:
            failed += 1
            traceback.print_exc()
    print("RISULTATO passati={} falliti={} totale={}".format(
        passed, failed, len(tests)
    ))
