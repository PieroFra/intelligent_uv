# -*- coding: utf-8 -*-
"""Plumbing degli operatori: i messaggi e le difese che stanno fra i moduli.

Cinque contratti, uno per difetto:

- S15: `straighten.straighten_islands(report=...)` riceve una callback a UN
  argomento; l'operatore deve passargliene una, non `_report(self, type, msg)`.
- S21: i warning del `ContextGuard` (oggetto nascosto, fuori dal View Layer,
  con modificatori) devono arrivare all'utente.
- S20: il clamp [12, 50] di `auto_params` non e' una misura della
  distribuzione e la nota deve dirlo.
- S22: con UDIM la copertura per tile e quella totale non sono la stessa cosa.
- S25: il risultato del merge si adotta solo se ha la lunghezza del piano.

  blender --background --factory-startup --python tests/test_ops_plumbing.py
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

_ADDON = None


def module(name):
    return importlib.import_module(PACKAGE + "." + name)


def addon():
    """Registra l'addon una volta sola per processo."""
    global _ADDON
    if _ADDON is None:
        _ADDON = importlib.import_module(PACKAGE)
        _ADDON.register()
    return _ADDON


def wipe():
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


def reset_settings():
    settings = bpy.context.scene.intelligent_uv_settings
    for prop in settings.bl_rna.properties:
        if (prop.identifier == "rna_type" or prop.is_readonly
                or prop.type == "COLLECTION"):
            continue
        try:
            setattr(settings, prop.identifier, prop.default)
        except Exception:
            pass
    settings.dry_run = False
    settings.process_selected = False
    addon().IntelligentUV_OT_Run._busy = False
    return settings


def _select(obj):
    for item in bpy.context.view_layer.objects:
        item.select_set(False)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj


def make_grid(size=4.0, subdivisions=5):
    """Griglia di quad: facce regolari, idea per il percorso di straighten."""
    bpy.ops.mesh.primitive_grid_add(
        x_subdivisions=subdivisions, y_subdivisions=subdivisions, size=size,
        calc_uvs=False,
    )
    obj = bpy.context.object
    obj.name = "Griglia"
    _select(obj)
    for edge in obj.data.edges:
        edge.use_seam = False
    for layer in list(obj.data.uv_layers):
        obj.data.uv_layers.remove(layer)
    return obj


def make_cube(size=2.0):
    bpy.ops.mesh.primitive_cube_add(size=size, location=(0.0, 0.0, 0.0))
    obj = bpy.context.object
    obj.name = "Cubo"
    _select(obj)
    for edge in obj.data.edges:
        edge.use_seam = False
    for layer in list(obj.data.uv_layers):
        obj.data.uv_layers.remove(layer)
    return obj


def make_sphere(segments=16, rings=8, radius=1.0):
    bpy.ops.mesh.primitive_uv_sphere_add(
        segments=segments, ring_count=rings, radius=radius,
        location=(0.0, 0.0, 0.0), calc_uvs=False,
    )
    obj = bpy.context.object
    obj.name = "Sfera"
    _select(obj)
    for edge in obj.data.edges:
        edge.use_seam = False
    for layer in list(obj.data.uv_layers):
        obj.data.uv_layers.remove(layer)
    return obj


class Capture:
    """Sostituisce `_report` dell'operatore e raccoglie (livello, messaggio)."""

    def __init__(self, run_cls):
        self.run_cls = run_cls
        self.original = run_cls._report
        self.messages = []

    def __enter__(self):
        def captured_report(operator_self, msg_type, message):
            if message:
                self.messages.append((str(msg_type), str(message)))

        self.run_cls._report = captured_report
        return self

    def __exit__(self, *exc_info):
        self.run_cls._report = self.original
        return False

    def texts(self):
        return [message for _level, message in self.messages]

    def matching(self, needle):
        return [message for message in self.texts() if needle in message]


class FakeOperator:
    """Operatore minimo: solo `report`, per chiamare _run_analysis."""

    def __init__(self):
        self.messages = []
        base_mod = module("operators.base")
        self._report = base_mod.IntelligentUVBaseOperator._report.__get__(self)

    def report(self, levels, message):
        self.messages.append((tuple(sorted(levels)), message))

    def texts(self):
        return [message for _levels, message in self.messages]


# ---------------------------------------------------------------------------
# S15 - contratto della callback di straighten
# ---------------------------------------------------------------------------

def test_s15_straighten_report_vuole_un_solo_argomento():
    addon_mod = addon()
    wipe()
    settings = reset_settings()
    settings.uv_layer_name = "SmartUV"
    settings.straighten_quad_strips = True
    make_grid()

    with Capture(addon_mod.IntelligentUV_OT_Run) as capture:
        result = bpy.ops.intelligent_uv.run()

    assert result == {'FINISHED'}, f"Run non terminato: {result!r}"

    failed = capture.matching("Quad strip straightening failed")
    assert not failed, (
        "Il rettifica delle strip quad e' fallita a ogni run: "
        f"{failed[0]!r} (straighten.py chiama report(message), "
        "l'operatore passa _report(msg_type, message))"
    )

    done = capture.matching("Straighten done:")
    assert done, (
        "straighten_islands non ha mai chiamato la callback: nessuna riga "
        "'Straighten done:' fra i messaggi dell'operatore. Messaggi: "
        f"{capture.texts()!r}"
    )

    match = re.search(r"of (\d+) islands", done[-1])
    assert match is not None, f"Riga di straighten inattesa: {done[-1]!r}"
    assert int(match.group(1)) >= 1, (
        f"straighten e' stato eseguito su 0 isole: {done[-1]!r}")


# ---------------------------------------------------------------------------
# S21 - i warning del ContextGuard arrivano all'utente
# ---------------------------------------------------------------------------

def test_s21_warning_del_context_guard_riportato():
    addon_mod = addon()
    wipe()
    reset_settings()
    obj = make_cube()
    obj.hide_viewport = True
    assert not obj.visible_get(), "L'oggetto di prova non risulta nascosto"

    with Capture(addon_mod.IntelligentUV_OT_Run) as capture:
        bpy.ops.intelligent_uv.run()

    hidden = capture.matching("hidden or not visible")
    assert hidden, (
        "Il warning 'The object ... is hidden or not visible in the viewport' "
        "prodotto da ContextGuard non e' mai stato mostrato. Messaggi: "
        f"{capture.texts()!r}"
    )
    levels = [level for level, message in capture.messages
              if "hidden or not visible" in message]
    assert all("WARNING" in level for level in levels), (
        f"Il warning del guard e' stato riportato con livello {levels!r}")


# ---------------------------------------------------------------------------
# S20 - il clamp [12, 50] non e' una misura della distribuzione
# ---------------------------------------------------------------------------

def test_s20_clamp_dichiarato_nella_nota():
    auto = module("auto_params")

    class FakeMesh:
        def __init__(self, angles):
            import math

            self.faces_per_edge = []
            self.face_normals = []
            self.face_count = 2 * len(angles)
            self.edge_count = len(angles)
            for index, angle in enumerate(angles):
                radians = math.radians(float(angle))
                self.face_normals.append((0.0, 0.0, 1.0))
                self.face_normals.append(
                    (math.sin(radians), 0.0, math.cos(radians)))
                self.faces_per_edge.append([2 * index, 2 * index + 1])

    # Due cluster lontani: Otsu spezza sopra il tetto di 50 e il clamp lo
    # riporta a 50. La tolleranza scritta NON e' quella statistica.
    high = auto.derive(FakeMesh([0.0] * 7 + [130.0] * 7))
    assert high.tolerance == 50.0, (
        f"Tolerance attesa al tetto 50, ottenuta {high.tolerance}")
    assert "capped at the 50 deg ceiling" in high.describe(), (
        "La nota presenta il tetto come misura della distribuzione: "
        f"{high.describe()!r}")
    assert getattr(high, "clamped", None) == "max", (
        f"Campo di stato atteso 'max', ottenuto {getattr(high, 'clamped', None)!r}")

    # Due cluster vicini e sotto il pavimento di 12: il clamp alza a 12.
    low = auto.derive(FakeMesh([6.0, 6.5, 7.0, 7.5] + [8.0, 8.5, 9.0, 9.5]))
    assert low.tolerance == 12.0, (
        f"Tolerance attesa al pavimento 12, ottenuta {low.tolerance}")
    assert "raised to the 12 deg floor" in low.describe(), (
        "La nota presenta il pavimento come misura della distribuzione: "
        f"{low.describe()!r}")
    assert getattr(low, "clamped", None) == "min", (
        f"Campo di stato atteso 'min', ottenuto {getattr(low, 'clamped', None)!r}")

    # Il caso non clampato deve restare senza nota di clamp: una nota sempre
    # presente non direbbe nulla.
    mid = auto.derive(FakeMesh([2.0 + 0.02 * i for i in range(50)]
                               + [60.0 + 0.2 * i for i in range(50)]))
    assert 12.0 < mid.tolerance < 50.0, (
        f"Tolerance attesa dentro la banda, ottenuta {mid.tolerance}")
    assert "floor" not in mid.describe() and "ceiling" not in mid.describe(), (
        f"Clamp dichiarato su una tolerance non clampata: {mid.describe()!r}")
    assert not getattr(mid, "clamped", ""), (
        f"Campo di stato acceso senza clamp: {getattr(mid, 'clamped', None)!r}")


# ---------------------------------------------------------------------------
# S22 - copertura per tile con UDIM
# ---------------------------------------------------------------------------

def test_s22_copertura_per_tile_nel_report():
    addon_mod = addon()
    distortion_mod = module("distortion")
    wipe()
    reset_settings()
    make_cube()

    analyzer = distortion_mod.DistortionAnalyzer
    original = analyzer.measure_fill

    def udim_fill(cls, mesh, uv_layer, island_analysis):
        return {
            "island_area": 1.62,
            "coverage": 1.62,
            "coverage_per_tile": 0.54,
            "tiles": 3,
            "efficiency": 0.9,
            "bounds": (0.0, 0.0, 3.0, 1.0),
            "island_count": 3,
        }

    analyzer.measure_fill = classmethod(udim_fill)
    try:
        with Capture(addon_mod.IntelligentUV_OT_Run) as capture:
            result = bpy.ops.intelligent_uv.run()
    finally:
        analyzer.measure_fill = original

    assert result == {'FINISHED'}, f"Run non terminato: {result!r}"

    lines = capture.matching("Packing — ")
    assert lines, (
        "Nessuna riga di riempimento fra i messaggi dell'operatore: "
        f"{capture.texts()!r}")
    line = lines[-1]
    assert "162.0%" not in line, (
        f"Il report somma le tile e supera il 100%: {line!r}")
    assert "54.0%" in line, (
        f"Il report non usa la copertura per tile: {line!r}")
    assert "per tile over 3 tiles" in line, (
        f"Il report non dice che la copertura e' per tile: {line!r}")

    # Senza i campi nuovi (distortion non ancora aggiornato) si usa `coverage`
    # e non si parla di tile: nessun crash, nessuna nota inventata.
    def single_tile_fill(cls, mesh, uv_layer, island_analysis):
        return {
            "island_area": 0.4,
            "coverage": 0.4,
            "efficiency": 0.8,
            "bounds": (0.0, 0.0, 1.0, 1.0),
            "island_count": 2,
        }

    analyzer.measure_fill = classmethod(single_tile_fill)
    try:
        with Capture(addon_mod.IntelligentUV_OT_Run) as capture:
            bpy.ops.intelligent_uv.run()
    finally:
        analyzer.measure_fill = original

    lines = capture.matching("Packing — ")
    assert lines, "Nessuna riga di riempimento nel secondo run"
    line = lines[-1]
    assert "40.0%" in line, f"Copertura singola persa: {line!r}"
    assert "per tile" not in line, (
        f"Nota per tile senza informazione sulle tile: {line!r}")


# ---------------------------------------------------------------------------
# S25 - il risultato del merge si adotta solo se e' lungo come il piano
# ---------------------------------------------------------------------------

def test_s25_merge_troncato_non_adottato():
    addon()  # il PropertyGroup della scena deve esistere
    base_mod = module("operators.base")
    merge_mod = module("region_merge")
    wipe()
    settings = reset_settings()
    settings.seam_method = 'THRESHOLD'
    settings.merge_islands = True
    obj = make_sphere(segments=16, rings=8)
    mesh = obj.data
    planned = {}

    original = merge_mod.RegionMerger.merge

    def truncated_merge(cls, mesh_analysis, material_analysis, seam_plan,
                        settings_):
        """Piano troncato: 8 edge e 4 facce in meno, con seam inventate."""
        result = merge_mod.MergeResult()
        is_seam = list(seam_plan.is_seam)
        for index in range(min(10, len(is_seam))):
            is_seam[index] = True
        result.is_seam = is_seam[:max(0, len(is_seam) - 8)]
        region_ids = list(seam_plan.region_ids)
        result.region_ids = region_ids[:max(0, len(region_ids) - 4)]
        result.region_count = seam_plan.region_count
        result.ok = True
        planned["is_seam"] = [bool(flag) for flag in seam_plan.is_seam]
        return result

    merge_mod.RegionMerger.merge = classmethod(truncated_merge)
    fake = FakeOperator()
    try:
        state = base_mod.IntelligentUVBaseOperator._run_analysis(fake, bpy.context)
    finally:
        merge_mod.RegionMerger.merge = original

    assert "is_seam" in planned, (
        "RegionMerger.merge non e' stato chiamato: il test non ha esercitato "
        "l'adozione del risultato. Messaggi: " + repr(fake.texts()))
    assert state is not None, (
        "Analisi interrotta prima del merge. Messaggi: " + repr(fake.texts()))

    plan = state["seam_plan"]
    assert len(plan.is_seam) == len(mesh.edges), (
        f"Il piano finale ha {len(plan.is_seam)} flag per {len(mesh.edges)} "
        "edge: il risultato troncato del merge e' stato adottato")
    assert [bool(flag) for flag in plan.is_seam] == planned["is_seam"], (
        "Le seam pianificate prima del merge sono state sostituite da un "
        "risultato troncato")

    warnings = [message for levels, message in fake.messages
                if "WARNING" in levels]
    assert any("merge" in message.lower() and "discard" in message.lower()
               for message in warnings), (
        "Nessun WARNING dice che il risultato del merge e' stato scartato: "
        + repr(warnings))


TESTS = [
    test_s15_straighten_report_vuole_un_solo_argomento,
    test_s21_warning_del_context_guard_riportato,
    test_s20_clamp_dichiarato_nella_nota,
    test_s22_copertura_per_tile_nel_report,
    test_s25_merge_troncato_non_adottato,
]


if __name__ == '__main__':
    passed = failed = 0
    for test in TESTS:
        try:
            test()
            passed += 1
            print(f'CHECK {test.__name__} PASS')
        except Exception as exc:
            failed += 1
            print(f'CHECK {test.__name__} FAIL {type(exc).__name__}: {exc}')
            traceback.print_exc()
    print(f'RISULTATO passati={passed} falliti={failed} totale={len(TESTS)}')
