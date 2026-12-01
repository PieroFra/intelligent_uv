# -*- coding: utf-8 -*-
"""texel_density.py: target globale in spazio mondo vs aree locali, clamp taciuto.

S13 - `global_target_density` misura `world_area` (matrix_world) e quindi
      dichiara una densita' per unita' di mondo, ma `normalize` la applica ad
      aree di mesh locali: lo stesso target dichiarato produce densita' reali
      diverse fra oggetti con scala diversa (probe: 0.01042 contro 0.00260 su
      due cubi, 4x).

S14 - il clamp `max(0.05, min(20.0, scale))` lascia un'isola a oltre 3000x
      dall'obiettivo e il messaggio dichiara comunque una normalizzazione
      completa.

Prove: `_esperimenti/qualita_misure/probe_d_texel.py` (casi
`same_world_geometry_different_density` e `squashed_island_clamped`).
"""

import importlib
import os
import sys
import traceback

import bpy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(ROOT))
PACKAGE = os.path.basename(ROOT)


class _Settings:
    uv_layer_name = "SmartUV"
    normalize_texel_density = True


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


def _unit_square_uv(mesh, name="SmartUV"):
    """Ogni faccia sull'intero quad UV: una sola isola, area UV = n. facce."""
    for existing in list(mesh.uv_layers):
        mesh.uv_layers.remove(existing)
    layer = mesh.uv_layers.new(name=name)
    mesh.uv_layers.active = layer
    corners = ((0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0))
    for poly in mesh.polygons:
        for k, li in enumerate(poly.loop_indices):
            layer.data[li].uv = corners[k % 4]
    mesh.update()
    return layer


def _cube(name, size, scale):
    bpy.ops.mesh.primitive_cube_add(size=size, location=(0.0, 0.0, 0.0))
    obj = bpy.context.object
    obj.name = name
    obj.scale = scale
    bpy.context.view_layer.update()
    _unit_square_uv(obj.data)
    return obj


def _uv_area(obj):
    mesh = obj.data
    layer = mesh.uv_layers.get("SmartUV")
    assert layer is not None, "Layer SmartUV perso su %s" % obj.name
    total = 0.0
    for poly in mesh.polygons:
        pts = [tuple(layer.data[li].uv) for li in poly.loop_indices]
        area = 0.0
        for k in range(len(pts)):
            u1, v1 = pts[k]
            u2, v2 = pts[(k + 1) % len(pts)]
            area += u1 * v2 - u2 * v1
        total += abs(area) * 0.5
    return total


def _density(obj, world_area):
    return _uv_area(obj) / max(world_area, 1e-12)


def _twisted_quads(name="squashed"):
    """Due quad 1x1 in 3D con UV 0.5 e 0.000316 di lato (aree 0.25 e 1e-7)."""
    mesh = bpy.data.meshes.new(name + "_mesh")
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    verts = [
        (0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (1.0, 1.0, 0.0), (0.0, 1.0, 0.0),
        (0.0, 0.0, 0.5), (1.0, 0.0, 0.5), (1.0, 1.0, 0.5), (0.0, 1.0, 0.5),
    ]
    mesh.from_pydata(verts, [], [[0, 1, 2, 3], [4, 5, 6, 7]])
    mesh.update()
    layer = mesh.uv_layers.new(name="SmartUV")
    mesh.uv_layers.active = layer
    side = 0.000316  # area 1e-7
    corners = (
        ((0.1, 0.1), (0.6, 0.1), (0.6, 0.6), (0.1, 0.6)),
        ((0.7, 0.1), (0.7 + side, 0.1), (0.7 + side, 0.1 + side), (0.7, 0.1 + side)),
    )
    for poly in mesh.polygons:
        for k, li in enumerate(poly.loop_indices):
            layer.data[li].uv = corners[poly.index][k]
    mesh.update()
    return obj


def test_global_target_density_survives_object_scale():
    """S13: lo stesso target dichiarato deve dare la stessa densita' reale.

    Il target e' in unita' di mondo (`world_area`), quindi va convertito una
    sola volta con la scala dell'oggetto: due cubi di scala 1 e 2 e un cubo
    gia' in scala 1 con la stessa geometria in mondo devono finire sulla stessa
    densita' misurata come area UV / area mondo.
    """
    objects = []
    try:
        texel = module("texel_density")
        MeshAnalyzer = module("mesh_analysis").MeshAnalyzer
        IslandExtractor = module("island_extraction").IslandExtractor

        a = _cube("texel_scale1", 2.0, (1.0, 1.0, 1.0))
        b = _cube("texel_scale2", 2.0, (2.0, 2.0, 2.0))
        b2 = _cube("texel_baked", 4.0, (1.0, 1.0, 1.0))
        objects.extend([a, b, b2])

        target = texel.global_target_density([a, b])
        assert target.get("ok"), "global_target_density non ok: %r" % (target,)
        assert abs(float(target["target_density"]) - 1.0 / 96.0) <= 1e-9, (
            "target in unita' di mondo inatteso: %r" % (target,)
        )

        densities = {}
        for obj in (a, b, b2):
            island_analysis = IslandExtractor.analyze(obj)
            assert getattr(island_analysis, "ok", False), (
                "Analisi isole fallita su %s" % obj.name
            )
            result = texel.TexelDensityNormalizer.normalize(
                obj=obj,
                island_analysis=island_analysis,
                mesh_analysis=MeshAnalyzer.analyze(obj.data),
                settings=_Settings(),
                target_density=target["target_density"],
            )
            assert result.get("ok"), (
                "normalize fallito su %s: %r" % (obj.name, result.get("message"))
            )
            densities[obj.name] = _density(obj, texel.world_area(obj))

        target_density = float(target["target_density"])
        for name, density in densities.items():
            assert abs(density - target_density) <= 0.05 * target_density, (
                "densita' reale %s = %.6f fuori 5%% dal target dichiarato %.6f "
                "(tutte: %r)" % (name, density, target_density, densities)
            )

        ratio = densities["texel_scale2"] / max(densities["texel_baked"], 1e-12)
        assert abs(ratio - 1.0) <= 0.01, (
            "la stessa geometria in mondo riceve densita' diverse a seconda "
            "della scala applicata: %.3fx (tutte: %r)" % (ratio, densities)
        )
        return "; ".join("%s=%.6f" % (n, d) for n, d in densities.items())
    finally:
        for obj in objects:
            _remove(obj)


def test_clamped_islands_are_declared():
    """S14: le isole che il clamp ferma devono essere dichiarate nel messaggio."""
    obj = None
    try:
        texel = module("texel_density")
        MeshAnalyzer = module("mesh_analysis").MeshAnalyzer
        IslandExtractor = module("island_extraction").IslandExtractor

        obj = _twisted_quads()
        island_analysis = IslandExtractor.analyze(obj)
        assert getattr(island_analysis, "ok", False), "Analisi isole fallita"
        assert len(island_analysis.islands) == 2, (
            "Attese due isole (due quad), trovate %d" % len(island_analysis.islands)
        )

        result = texel.TexelDensityNormalizer.normalize(
            obj=obj,
            island_analysis=island_analysis,
            mesh_analysis=MeshAnalyzer.analyze(obj.data),
            settings=_Settings(),
            target_density=None,
        )
        assert result.get("ok"), "normalize fallito: %r" % (result.get("message"),)

        after = IslandExtractor.analyze(obj)
        densities = sorted(
            float(record.get("uv_area", 0.0) or 0.0) for record in after.islands
        )
        assert len(densities) == 2, "Attese due isole dopo normalize"
        landed_ratio = densities[-1] / max(densities[0], 1e-30)

        message = str(result.get("message", ""))
        assert result.get("clamped_islands") == 1, (
            "Attesa 1 isola clampata dichiarata nel risultato, ottenuto %r "
            "(messaggio: %r)" % (result.get("clamped_islands"), message)
        )
        assert "clamp" in message.lower(), (
            "Il messaggio dichiara una normalizzazione completa (%.0fx fra "
            "l'isola piu' densa e la piu' rada) senza dire che il clamp ha "
            "fermato un'isola: %r" % (landed_ratio, message)
        )
        assert landed_ratio > 1000.0, (
            "La fixture deve lasciare un'isola molto lontana dall'obiettivo, "
            "rapporto %.0fx" % landed_ratio
        )
        return "clamped_islands=%r rapporto=%.0fx messaggio=%r" % (
            result.get("clamped_islands"), landed_ratio, message
        )
    finally:
        _remove(obj)


if __name__ == "__main__":
    passed = 0
    failed = 0
    tests = (
        test_global_target_density_survives_object_scale,
        test_clamped_islands_are_declared,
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
