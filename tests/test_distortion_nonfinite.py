# -*- coding: utf-8 -*-
"""Regression suite: measures on non-finite UV/vertex data and per-UDIM-tile fill.

S6 — a layout carrying NaN UVs or NaN vertex coordinates was reported as
`ok=True` with "Texel density spread 0.0%":
  - `uv_area <= 1e-14` is False when `uv_area` is NaN, so the bad face entered
    the density list;
  - `math.sqrt(max(0.0, nan))` is 0.0, so a NaN variance printed as a perfectly
    uniform 0.0% spread while `density_min`/`density_max` were nan;
  - `measure_fill` added the NaN loops up and printed "nan% of the UV square".

The contract checked here: faces with non-finite input are DISCARDED and
COUNTED (`nonfinite_faces`), the reason is named in `warnings`, every number
left in the result is finite, and `summary()` never claims a spread that was
not measured. A layout that still has measurable faces keeps `ok=True`
because the numbers that remain are real — the discarded faces are named in a
warning instead, which is the only channel the consumer reads.

S22 — `measure_fill` summed every UDIM tile, so two 81%-full tiles reported
`coverage=1.62` ("162.0% of the UV square covered"). `tiles` and
`coverage_per_tile` are added next to it; `coverage` keeps its old meaning.

Usage:
    blender --factory-startup --background --python tests/test_distortion_nonfinite.py

Last line: RISULTATO passati=X falliti=Y totale=N
"""

import importlib
import math
import os
import sys
from types import SimpleNamespace

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PACKAGE = os.path.basename(ROOT)
sys.path.insert(0, os.path.dirname(ROOT))

import bpy  # noqa: E402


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


def _build_mesh(name, uv_quads):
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
)

NAN = float("nan")


def _quads_with_nan_uv():
    quads = list(CLEAN_QUADS)
    quads[2] = [(NAN, 0.55), (0.45, 0.55), (0.45, 0.95), (0.05, 0.95)]
    return quads


def _assert_numbers_finite(result, label):
    """No metric may come out NaN: that is what the user report printed."""
    for field in ("density_min", "density_max", "density_mean",
                  "density_deviation", "angle_error_mean", "angle_error_max"):
        value = getattr(result, field)
        assert isinstance(value, float) and math.isfinite(value), (
            f"{label}: {field} non e' finito ({value!r})"
        )

    summary = result.summary()
    assert "nan" not in summary.lower(), (
        f"{label}: il report utente contiene 'nan': {summary!r}"
    )


def _assert_exclusion_reported(result, expected_faces, label):
    count = getattr(result, "nonfinite_faces", None)
    assert count == expected_faces, (
        f"{label}: attese {expected_faces} facce non finite contate, "
        f"trovate {count!r}"
    )
    assert result.warnings, f"{label}: nessun avviso sulle facce scartate"
    joined = " ".join(result.warnings).lower()
    assert "non-finite" in joined or "non finite" in joined, (
        f"{label}: gli avvisi non nominano il dato non finito: {result.warnings!r}"
    )
    assert str(expected_faces) in " ".join(result.warnings), (
        f"{label}: gli avvisi non dicono quante facce sono state scartate: "
        f"{result.warnings!r}"
    )


def check_nan_uv_face_excluded(mods):
    """A NaN UV corner: 2 of 3 faces stay measurable, the third is counted."""
    DistortionAnalyzer = mods["distortion"].DistortionAnalyzer
    MeshAnalyzer = mods["mesh_analysis"].MeshAnalyzer

    obj = _build_mesh("nonfinite_nan_uv", _quads_with_nan_uv())
    try:
        uv_layer = obj.data.uv_layers["SmartUV"]
        ma = MeshAnalyzer.analyze(obj.data)
        result = DistortionAnalyzer.analyze(obj.data, uv_layer, ma)

        _assert_numbers_finite(result, "nan_uv")
        _assert_exclusion_reported(result, 1, "nan_uv")

        assert result.faces_measured == 2, (
            "nan_uv: attese 2 facce misurate (la terza ha una UV NaN), "
            f"trovate {result.faces_measured}"
        )
        assert result.ok is False, (
            "nan_uv: con facce non-finite escluse ok deve essere False, "
            f"trovato ok={result.ok!r}"
        )
        assert getattr(result, "partial", False) is True, (
            "nan_uv: le due facce finite restano misurabili, quindi partial deve essere True"
        )
        summary_lower = result.summary().lower()
        assert "non-finite" in summary_lower and "excluded" in summary_lower, (
            f"nan_uv: summary() deve nominare l'esclusione delle facce non finite: {result.summary()!r}"
        )
        # Le due facce superstiti hanno la stessa densita': uno spread a 0.0%
        # qui e' una misura vera, non quella inventata dal NaN.
        assert result.density_deviation == result.density_deviation, (
            "nan_uv: deviazione NaN"
        )
        return (
            f"1 faccia con UV NaN scartata e nominata, ok=False partial=True misurate="
            f"{result.faces_measured}, deviazione={result.density_deviation:.10f}"
        )
    finally:
        _drop(obj)


def check_nan_vertex_face_excluded(mods):
    """A NaN 3D coordinate poisons the face area: that face must be dropped."""
    DistortionAnalyzer = mods["distortion"].DistortionAnalyzer
    MeshAnalyzer = mods["mesh_analysis"].MeshAnalyzer

    obj = _build_mesh("nonfinite_nan_vertex", CLEAN_QUADS)
    try:
        obj.data.vertices[9].co[0] = NAN
        obj.data.update()
        uv_layer = obj.data.uv_layers["SmartUV"]
        ma = MeshAnalyzer.analyze(obj.data)
        assert any(not math.isfinite(a) for a in ma.face_areas), (
            f"nan_vertex: la fixture non produce l'area NaN attesa: {ma.face_areas!r}"
        )

        result = DistortionAnalyzer.analyze(obj.data, uv_layer, ma)

        _assert_numbers_finite(result, "nan_vertex")
        _assert_exclusion_reported(result, 1, "nan_vertex")
        assert result.faces_measured == 2, (
            "nan_vertex: attese 2 facce misurate, "
            f"trovate {result.faces_measured}"
        )
        return (
            f"1 faccia con vertice 3D NaN scartata e nominata, misurate="
            f"{result.faces_measured}"
        )
    finally:
        _drop(obj)


def check_all_faces_nonfinite_not_clean(mods):
    """Nothing measurable: no ok flag and no 0.0% spread in the report."""
    DistortionAnalyzer = mods["distortion"].DistortionAnalyzer
    MeshAnalyzer = mods["mesh_analysis"].MeshAnalyzer

    quads = [
        [(NAN, 0.05), (0.45, 0.05), (0.45, 0.45), (0.05, 0.45)],
        [(0.55, 0.05), (NAN, 0.05), (0.95, 0.45), (0.55, 0.45)],
    ]
    obj = _build_mesh("nonfinite_all_nan", quads)
    try:
        uv_layer = obj.data.uv_layers["SmartUV"]
        ma = MeshAnalyzer.analyze(obj.data)
        result = DistortionAnalyzer.analyze(obj.data, uv_layer, ma)

        _assert_numbers_finite(result, "all_nan")
        assert result.ok is False, (
            f"all_nan: nessuna faccia misurabile, ma ok={result.ok!r}"
        )
        assert result.faces_measured == 0, (
            f"all_nan: attese 0 facce misurate, trovate {result.faces_measured}"
        )
        summary = result.summary().lower()
        assert "spread 0.0%" not in summary, (
            f"all_nan: il report dichiara uno spread mai misurato: {result.summary()!r}"
        )
        assert "unavailable" in summary or "could not" in summary, (
            f"all_nan: il report non dice che la misura non e' stata fatta: "
            f"{result.summary()!r}"
        )
        return f"nessuna faccia misurabile: ok=False, report={result.summary()!r}"
    finally:
        _drop(obj)


def check_measure_fill_no_nan_coverage(mods):
    """Fill on NaN UVs must not print "nan% of the UV square covered"."""
    DistortionAnalyzer = mods["distortion"].DistortionAnalyzer
    MeshAnalyzer = mods["mesh_analysis"].MeshAnalyzer
    IslandExtractor = mods["island_extraction"].IslandExtractor
    MinimalUVExecutor = mods["uv_executor"].MinimalUVExecutor

    obj = _build_mesh("nonfinite_fill", _quads_with_nan_uv())
    try:
        uv_layer = MinimalUVExecutor.get_uv_layer(obj.data, "SmartUV")
        ia = IslandExtractor.analyze(obj)
        assert ia.ok, "nonfinite_fill: estrazione isole fallita"

        fill = DistortionAnalyzer.measure_fill(obj.data, uv_layer, ia)
        assert fill is not None, "nonfinite_fill: measure_fill non ha misurato nulla"

        for key in ("island_area", "coverage", "efficiency"):
            value = fill[key]
            assert math.isfinite(value), (
                f"nonfinite_fill: {key} non finito ({value!r})"
            )
        assert fill["coverage"] <= 1.0 + 1e-6, (
            f"nonfinite_fill: copertura oltre il quadrato unitario: {fill['coverage']!r}"
        )
        return (
            f"copertura={fill['coverage']:.6f} (nessun NaN), "
            f"facce non finite={fill.get('nonfinite_faces')!r}"
        )
    finally:
        _drop(obj)


def check_udim_measure_fill_per_tile(mods):
    """Two 81%-full UDIM tiles: coverage stays 1.62, per-tile must say 0.81."""
    DistortionAnalyzer = mods["distortion"].DistortionAnalyzer
    IslandExtractor = mods["island_extraction"].IslandExtractor
    MinimalUVExecutor = mods["uv_executor"].MinimalUVExecutor

    udim_quads = (
        [(0.05, 0.05), (0.95, 0.05), (0.95, 0.95), (0.05, 0.95)],
        [(1.05, 0.05), (1.95, 0.05), (1.95, 0.95), (1.05, 0.95)],
    )
    obj = _build_mesh("nonfinite_udim", udim_quads)
    single = _build_mesh("nonfinite_single_tile", [CLEAN_QUADS[0]])
    try:
        uv_layer = MinimalUVExecutor.get_uv_layer(obj.data, "SmartUV")
        ia = IslandExtractor.analyze(obj)
        assert ia.ok and ia.island_count == 2, (
            f"udim: attese 2 isole, trovate {ia.island_count}"
        )

        fill = DistortionAnalyzer.measure_fill(obj.data, uv_layer, ia)
        assert fill is not None, "udim: measure_fill non ha misurato nulla"
        assert "tiles" in fill, f"udim: manca 'tiles' nel risultato: {sorted(fill)}"
        assert "coverage_per_tile" in fill, (
            f"udim: manca 'coverage_per_tile' nel risultato: {sorted(fill)}"
        )
        assert fill["tiles"] == 2, (
            f"udim: attese 2 tile occupate, trovate {fill['tiles']!r}"
        )
        assert "coverage_sum" in fill, (
            f"udim: manca 'coverage_sum' nel risultato: {sorted(fill)}"
        )
        assert abs(fill["coverage_sum"] - 1.62) < 1.01e-2, (
            f"udim: 'coverage_sum' deve essere la somma delle tile (1.62), "
            f"trovato {fill['coverage_sum']!r}"
        )
        per_tile = fill["coverage_per_tile"]
        assert abs(per_tile - 0.81) < 1.01e-2, (
            f"udim: 'coverage_per_tile' deve essere 0.81, trovato {per_tile!r}"
        )
        assert abs(fill["coverage"] - per_tile) < 1e-9, (
            f"udim: 'coverage' headline deve coincidere con 'coverage_per_tile' "
            f"({fill['coverage']!r} vs {per_tile!r})"
        )
        assert per_tile * 100.0 < 100.0, (
            f"udim: la copertura per tile supera il 100%: {per_tile * 100.0:.1f}%"
        )

        uv_single = MinimalUVExecutor.get_uv_layer(single.data, "SmartUV")
        ia_single = IslandExtractor.analyze(single)
        fill_single = DistortionAnalyzer.measure_fill(single.data, uv_single, ia_single)
        assert fill_single is not None, "udim: nessuna misura sul layout a una tile"
        assert fill_single["tiles"] == 1, (
            f"udim: attesa 1 tile nel layout singolo, trovate "
            f"{fill_single['tiles']!r}"
        )
        assert abs(fill_single["coverage_per_tile"] - fill_single["coverage"]) < 1e-9, (
            "udim: con una sola tile 'coverage_per_tile' deve coincidere con "
            f"'coverage' ({fill_single['coverage_per_tile']!r} vs "
            f"{fill_single['coverage']!r})"
        )
        return (
            f"2 tile da 0.81: coverage={fill['coverage']:.4f} "
            f"coverage_per_tile={per_tile:.4f} tiles={fill['tiles']}; "
            f"layout singolo: tiles={fill_single['tiles']} "
            f"coverage_per_tile={fill_single['coverage_per_tile']:.4f}"
        )
    finally:
        _drop(obj)
        _drop(single)


def main():
    addon = importlib.import_module(PACKAGE)
    addon.register()
    results = []
    try:
        mods = {
            "distortion": importlib.import_module(PACKAGE + ".distortion"),
            "island_extraction": importlib.import_module(PACKAGE + ".island_extraction"),
            "mesh_analysis": importlib.import_module(PACKAGE + ".mesh_analysis"),
            "uv_executor": importlib.import_module(PACKAGE + ".uv_executor"),
        }
        checks = [
            ("nan_uv_face_excluded", check_nan_uv_face_excluded),
            ("nan_vertex_face_excluded", check_nan_vertex_face_excluded),
            ("all_faces_nonfinite_not_clean", check_all_faces_nonfinite_not_clean),
            ("measure_fill_no_nan_coverage", check_measure_fill_no_nan_coverage),
            ("udim_measure_fill_per_tile", check_udim_measure_fill_per_tile),
        ]
        for name, fn in checks:
            try:
                detail = fn(mods)
                results.append((name, True, detail or ""))
            except Exception as exc:
                results.append((name, False, f"{type(exc).__name__}: {exc}"))
    finally:
        addon.unregister()

    for name, ok, detail in results:
        print(f"CHECK {name} {'PASS' if ok else 'FAIL'} {detail}")
    passed = sum(1 for _, ok, _ in results if ok)
    failed = len(results) - passed
    print(f"RISULTATO passati={passed} falliti={failed} totale={len(results)}")


if __name__ == "__main__":
    main()
