# -*- coding: utf-8 -*-
"""Stacking: corrispondenza geometrica dei corner, verifica indipendente, firma con la forma.

Copre tre difetti dell'inventario HUNT_GLOBAL_2026-12-01:

S4  - lo stacking strappa le isole: la faccia bersaglio riceve le UV di un'altra
      faccia (spareggio per indice di faccia) e i corner sono copiati per
      posizione nel loop invece che per geometria.
S24 - la verifica dopo la copia e' tautologica: rilegge cio' che ha appena
      scritto, quindi non puo' rifiutare nulla.
S10 - la firma delle isole non contiene la forma: un rettangolo 2x1 e una coppia
      piegata a 90 gradi risultano identici.

Verita' di riferimento indipendente: le due copie sono traslate, quindi la faccia
bersaglio con geometria g deve ricevere la UV che la faccia sorgente con la
stessa geometria g ha. Il confronto avviene per POSIZIONE 3D del corner, mai per
indice di faccia o di loop.
"""

import importlib
import math
import os
import sys
import traceback
import types

import bpy

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PACKAGE = os.path.basename(ROOT)
sys.path.insert(0, os.path.dirname(ROOT))

UV_TOL = 1e-6
BROKEN_TOL = 1e-7


def module(name):
    return importlib.import_module("{0}.{1}".format(PACKAGE, name))


def _settings():
    settings = bpy.context.scene.intelligent_uv_settings
    if settings is None:
        raise ValueError("il puntatore su Scene.intelligent_uv_settings e' vuoto")
    return settings


def _link(name, mesh):
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    for other in bpy.context.view_layer.objects:
        other.select_set(False)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    return obj


def _drop(obj):
    try:
        bpy.data.objects.remove(obj, do_unlink=True)
    except Exception:  # noqa: BLE001 - pulizia non deve far fallire il controllo
        pass


def _key(point):
    return (round(point[0], 6), round(point[1], 6), round(point[2], 6))


def _build(name, quads):
    """Mesh da una lista di facce (liste di punti 3D); i vertici coincidenti sono condivisi."""
    verts = []
    index = {}
    faces = []
    for points in quads:
        row = []
        for point in points:
            key = _key(point)
            if key not in index:
                index[key] = len(verts)
                verts.append(key)
            row.append(index[key])
        faces.append(tuple(row))
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    return mesh


def _uv_layer(mesh, name="SmartUV"):
    layer = mesh.uv_layers.new(name=name)
    mesh.uv_layers.active = layer
    return layer


def _face_uv(layer, poly):
    return [(layer.data[poly.loop_start + k].uv[0], layer.data[poly.loop_start + k].uv[1])
            for k in range(poly.loop_total)]


def _set_face_uv(layer, poly, coords):
    assert len(coords) >= poly.loop_total, (
        "UV assegnate {0} per una faccia da {1} corner".format(len(coords), poly.loop_total))
    for k in range(poly.loop_total):
        layer.data[poly.loop_start + k].uv = coords[k]


def _no_xform(point):
    return point


def _shift_back(offset):
    """Riporta nello spazio del pezzo una copia traslata."""
    def to_base(point):
        return (point[0] - offset[0], point[1] - offset[1], point[2] - offset[2])
    return to_base


def _uv_by_base_corner(mesh, layer, faces, base_of, base_quads, to_base):
    """
    {indice del pezzo: {indice del corner nel pezzo: uv}} per un'isola.

    La corrispondenza e' stabilita dalla GEOMETRIA: ogni corner viene ritrovato
    per posizione 3D dentro la faccia del pezzo di riferimento, quindi non
    dipende ne' dall'indice di faccia ne' da dove parte il loop della copia, e
    vale anche per una copia ruotata o specchiata (`to_base` e' l'inversa della
    trasformazione con cui la copia e' stata costruita).
    """
    out = {}
    for fidx in faces:
        piece = base_of[fidx]
        base_keys = [_key(p) for p in base_quads[piece]]
        poly = mesh.polygons[fidx]
        row = {}
        for k in range(poly.loop_total):
            point = mesh.vertices[poly.vertices[k]].co
            key = _key(to_base((point[0], point[1], point[2])))
            assert key in base_keys, (
                "il corner {0} della faccia {1} non appartiene al pezzo {2}: {3}".format(
                    k, fidx, piece, key))
            item = layer.data[poly.loop_start + k].uv
            row[base_keys.index(key)] = (float(item[0]), float(item[1]))
        out[piece] = row
    return out


def _twin_identity_drift(mesh, layer, first, second, base_quads):
    """
    Scarto massimo fra le UV delle due copie, corner per corner dello stesso pezzo.

    `first` e `second` sono (facce, indice del pezzo per faccia, inversa della
    trasformazione della copia).
    E' la verita' geometrica del test: due copie identiche con lo stesso layout UV
    devono finire con la stessa UV sullo stesso corner del pezzo. Nessuna delle
    due isole viene privilegiata, quindi il risultato non dipende da quale delle
    due il modulo sceglie come sorgente.
    """
    first_faces, first_base, first_inverse = first
    second_faces, second_base, second_inverse = second
    uv_first = _uv_by_base_corner(mesh, layer, first_faces, first_base, base_quads,
                                  first_inverse)
    uv_second = _uv_by_base_corner(mesh, layer, second_faces, second_base, base_quads,
                                   second_inverse)

    worst = 0.0
    for piece, row in uv_first.items():
        other = uv_second.get(piece)
        assert other is not None, (
            "il pezzo {0} compare in una sola isola: le due copie non sono "
            "sovrapponibili".format(piece))
        for corner, uv in row.items():
            assert corner in other, "corner {0} del pezzo {1} mancante".format(corner, piece)
            worst = max(worst, math.hypot(uv[0] - other[corner][0],
                                          uv[1] - other[corner][1]))
    return worst


def _continuity_breaks(mesh, layer, faces):
    """Edge interni dell'isola le cui due estremita' UV non coincidono. Implementazione locale."""
    loop_face = [-1] * len(mesh.loops)
    loop_next = [-1] * len(mesh.loops)
    for poly in mesh.polygons:
        for k in range(poly.loop_total):
            loop_face[poly.loop_start + k] = poly.index
            loop_next[poly.loop_start + k] = poly.loop_start + ((k + 1) % poly.loop_total)
    by_edge = {}
    for i, item in enumerate(mesh.loops):
        by_edge.setdefault(int(item.edge_index), []).append(i)

    face_set = set(faces)
    total = 0
    broken = 0
    for loops in by_edge.values():
        if len(loops) != 2:
            continue
        if loop_face[loops[0]] not in face_set or loop_face[loops[1]] not in face_set:
            continue
        total += 1
        a0 = layer.data[loops[0]].uv
        a1 = layer.data[loop_next[loops[0]]].uv
        b0 = layer.data[loops[1]].uv
        b1 = layer.data[loop_next[loops[1]]].uv
        same = (abs(a0[0] - b0[0]) <= BROKEN_TOL and abs(a0[1] - b0[1]) <= BROKEN_TOL
                and abs(a1[0] - b1[0]) <= BROKEN_TOL and abs(a1[1] - b1[1]) <= BROKEN_TOL)
        flipped = (abs(a0[0] - b1[0]) <= BROKEN_TOL and abs(a0[1] - b1[1]) <= BROKEN_TOL
                   and abs(a1[0] - b0[0]) <= BROKEN_TOL and abs(a1[1] - b0[1]) <= BROKEN_TOL)
        if not (same or flipped):
            broken += 1
    return total, broken


def _islands(obj):
    analysis = module("island_extraction").IslandExtractor.analyze(
        obj=obj, settings=_settings())
    assert getattr(analysis, "ok", False), "analisi isole fallita: {0}".format(
        "; ".join(getattr(analysis, "errors", [])[:3]) or "nessun errore")
    return analysis


def _mesh_analysis(mesh):
    analysis = module("mesh_analysis").MeshAnalyzer.analyze(mesh)
    assert getattr(analysis, "ok", False), "analisi mesh fallita: {0}".format(
        "; ".join(getattr(analysis, "errors", [])[:3]) or "nessun errore")
    return analysis


def _island_holding(analysis, faces):
    wanted = set(faces)
    for record in analysis.islands:
        if set(record["faces"]) == wanted:
            return record
    raise AssertionError("nessuna isola con le facce {0} in {1}".format(
        sorted(faces), [sorted(r["faces"]) for r in analysis.islands]))


# =============================================================================
# S4 - la faccia bersaglio deve ricevere la UV della sua gemella geometrica
# =============================================================================

GRID_CELLS = [
    [(0.0, 0.0), (0.1, 0.0), (0.1, 0.1), (0.0, 0.1)],
    [(0.1, 0.0), (0.2, 0.0), (0.2, 0.1), (0.1, 0.1)],
    [(0.0, 0.1), (0.1, 0.1), (0.1, 0.2), (0.0, 0.2)],
    [(0.1, 0.1), (0.2, 0.1), (0.2, 0.2), (0.1, 0.2)],
]

GRID_QUADS = [
    [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)],
    [(1, 0, 0), (2, 0, 0), (2, 1, 0), (1, 1, 0)],
    [(0, 1, 0), (1, 1, 0), (1, 2, 0), (0, 2, 0)],
    [(1, 1, 0), (2, 1, 0), (2, 2, 0), (1, 2, 0)],
]

CUBE_QUADS = [
    [(-1, -1, -1), (1, -1, -1), (1, 1, -1), (-1, 1, -1)],
    [(-1, -1, 1), (1, -1, 1), (1, 1, 1), (-1, 1, 1)],
    [(-1, -1, -1), (1, -1, -1), (1, -1, 1), (-1, -1, 1)],
    [(1, -1, -1), (1, 1, -1), (1, 1, 1), (1, -1, 1)],
    [(1, 1, -1), (-1, 1, -1), (-1, 1, 1), (1, 1, 1)],
    [(-1, 1, -1), (-1, -1, -1), (-1, -1, 1), (-1, 1, 1)],
]

CUBE_CELLS = [
    [(0.0, 0.0), (0.1, 0.0), (0.1, 0.1), (0.0, 0.1)],
    [(0.2, 0.0), (0.3, 0.0), (0.3, 0.1), (0.2, 0.1)],
    [(0.0, 0.2), (0.1, 0.2), (0.1, 0.3), (0.0, 0.3)],
    [(0.2, 0.2), (0.3, 0.2), (0.3, 0.3), (0.2, 0.3)],
    [(0.4, 0.0), (0.5, 0.0), (0.5, 0.1), (0.4, 0.1)],
    [(0.4, 0.2), (0.5, 0.2), (0.5, 0.3), (0.4, 0.3)],
]


def _stack_shuffled_case(name, base_quads, cells, second_order, offset, drift_tol=UV_TOL):
    """
    Due isole identiche, la seconda elencata in un ordine di facce diverso.

    E' il caso che il vecchio spareggio per indice di faccia sbagliava: ogni
    faccia del bersaglio finiva con la UV di un'altra faccia.
    """
    quads = list(base_quads)
    quads += [[(p[0] + offset[0], p[1] + offset[1], p[2] + offset[2])
               for p in base_quads[i]] for i in second_order]
    mesh = _build(name, quads)
    obj = _link(name, mesh)
    layer = _uv_layer(mesh)

    base_count = len(base_quads)
    for fidx, poly in enumerate(mesh.polygons):
        base_face = fidx if fidx < base_count else second_order[fidx - base_count]
        _set_face_uv(layer, poly, cells[base_face])

    source_faces = list(range(base_count))
    target_faces = list(range(base_count, base_count + len(second_order)))
    base_of = {fidx: fidx for fidx in source_faces}
    base_of.update({base_count + k: second_order[k] for k in range(len(second_order))})

    breaks_before = _continuity_breaks(mesh, layer, target_faces)
    stacking = module("stacking")
    result = stacking.stack_duplicates(
        mesh, layer, _islands(obj), _mesh_analysis(mesh), tolerance=0.02)
    breaks_after = _continuity_breaks(mesh, layer, target_faces)
    drift = _twin_identity_drift(
        mesh, layer,
        (source_faces, base_of, _no_xform),
        (target_faces, base_of, _shift_back(offset)),
        base_quads)

    _drop(obj)
    return result, breaks_before, breaks_after, drift


def check_shuffled_face_order():
    """S4: griglia 2x2 e cubo con le facce della copia in ordine diverso."""
    details = []

    result, before, after, drift = _stack_shuffled_case(
        "S4_griglia", GRID_QUADS, GRID_CELLS, [2, 0, 3, 1], (10.0, 0.0, 0.0))
    assert result.stacked >= 1, (
        "griglia 2x2: due copie identiche devono impilarsi, stacked={0} rejected={1}".format(
            result.stacked, result.rejected))
    assert drift <= UV_TOL, (
        "griglia 2x2: la faccia bersaglio riceve le UV di un'altra faccia, "
        "scarto massimo {0:.6f} (atteso <= {1})".format(drift, UV_TOL))
    assert after[1] == 0, (
        "griglia 2x2: la copia impilata ha {0} edge interni su {1} senza continuita' UV "
        "(prima {2})".format(after[1], after[0], before[1]))
    details.append("griglia_2x2 scarto={0:.1e} edge_rotti={1}".format(drift, after[1]))

    result_c, before_c, after_c, drift_c = _stack_shuffled_case(
        "S4_cubo", CUBE_QUADS, CUBE_CELLS, [3, 0, 5, 1, 4, 2], (10.0, 0.0, 0.0))
    assert result_c.stacked >= 1, (
        "cubo: due copie identiche devono impilarsi, stacked={0} rejected={1}".format(
            result_c.stacked, result_c.rejected))
    assert drift_c <= UV_TOL, (
        "cubo: la faccia bersaglio riceve le UV di un'altra faccia, scarto massimo "
        "{0:.6f} (atteso <= {1})".format(drift_c, UV_TOL))
    assert after_c[1] <= before_c[1], (
        "cubo: la copia impilata peggiora la continuita' UV, {0} -> {1} edge rotti".format(
            before_c[1], after_c[1]))
    details.append("cubo scarto={0:.1e} edge_rotti={1}->{2}".format(
        drift_c, before_c[1], after_c[1]))

    return "; ".join(details)


# =============================================================================
# S4 - il corner bersaglio deve ricevere la UV del corner nella stessa posizione
# =============================================================================

SHAPE_QUADS = [
    [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)],
    [(1, 0, 0), (3, 0, 0), (3, 1, 0), (1, 1, 0)],
    [(0, 1, 0), (1, 1, 0), (1, 3, 0), (0, 3, 0)],
]

SHAPE_CELLS = [
    [(0.0, 0.0), (0.1, 0.0), (0.1, 0.1), (0.0, 0.1)],
    [(0.1, 0.0), (0.3, 0.0), (0.3, 0.1), (0.1, 0.1)],
    [(0.0, 0.1), (0.1, 0.1), (0.1, 0.3), (0.0, 0.3)],
]


def check_corner_alignment():
    """S4: copia con i corner elencati a partire da un altro vertice (loop ruotato)."""
    offset = (10.0, 0.0, 0.0)
    starts = [2, 1, 3]

    quads = list(SHAPE_QUADS)
    for fidx, base in enumerate(SHAPE_QUADS):
        shift = starts[fidx]
        rotated = list(base[shift:]) + list(base[:shift])
        quads.append([(p[0] + offset[0], p[1] + offset[1], p[2] + offset[2])
                      for p in rotated])

    mesh = _build("S4_corner", quads)
    obj = _link("S4_corner", mesh)
    layer = _uv_layer(mesh)

    base_count = len(SHAPE_QUADS)
    for fidx, poly in enumerate(mesh.polygons):
        if fidx < base_count:
            _set_face_uv(layer, poly, SHAPE_CELLS[fidx])
            continue
        base_face = fidx - base_count
        cell = SHAPE_CELLS[base_face]
        shift = starts[base_face]
        # Il loop k della copia contiene il corner geometrico (k + shift): la UV
        # va assegnata a quel corner, altrimenti si rompe l'isola da soli.
        _set_face_uv(layer, poly, [(cell[(k + shift) % len(cell)][0],
                                    cell[(k + shift) % len(cell)][1])
                                   for k in range(len(cell))])

    source_faces = list(range(base_count))
    target_faces = list(range(base_count, base_count + len(SHAPE_QUADS)))
    base_of = {fidx: fidx for fidx in source_faces}
    base_of.update({base_count + k: k for k in range(len(SHAPE_QUADS))})
    before = _continuity_breaks(mesh, layer, target_faces)

    stacking = module("stacking")
    result = stacking.stack_duplicates(
        mesh, layer, _islands(obj), _mesh_analysis(mesh), tolerance=0.02)
    after = _continuity_breaks(mesh, layer, target_faces)
    drift = _twin_identity_drift(
        mesh, layer,
        (source_faces, base_of, _no_xform),
        (target_faces, base_of, _shift_back(offset)),
        SHAPE_QUADS)

    _drop(obj)

    assert result.stacked >= 1, (
        "isola a L, copia con loop ruotati: due copie identiche devono impilarsi, "
        "stacked={0} rejected={1}".format(result.stacked, result.rejected))
    assert drift <= UV_TOL, (
        "isola a L: i corner sono copiati per posizione nel loop e non per geometria, "
        "scarto massimo {0:.6f} (atteso <= {1})".format(drift, UV_TOL))
    assert after[1] == 0, (
        "isola a L: la copia impilata ha {0} edge interni su {1} senza continuita' UV "
        "(prima {2})".format(after[1], after[0], before[1]))

    return "isola_a_L scarto={0:.1e} edge_rotti={1}".format(drift, after[1])


# =============================================================================
# S10 - la firma deve contenere la forma
# =============================================================================

FLAT_QUADS = [
    [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)],
    [(1, 0, 0), (2, 0, 0), (2, 1, 0), (1, 1, 0)],
]

FOLDED_QUADS = [
    [(10, 0, 0), (12, 0, 0), (12, 0.5, 0), (10, 0.5, 0)],
    [(12, 0, 0), (12, 0, 2), (12, 0.5, 2), (12, 0.5, 0)],
]


def check_shape_signature():
    """S10: rettangolo 2x1 piatto e coppia piegata a 90 gradi non sono la stessa isola."""
    quads = list(FLAT_QUADS) + list(FOLDED_QUADS)
    mesh = _build("S10_firma", quads)
    obj = _link("S10_firma", mesh)
    layer = _uv_layer(mesh)

    for fidx, poly in enumerate(mesh.polygons):
        if fidx < 2:
            coords = [(0.0, 0.5), (0.1, 0.5), (0.1, 0.6), (0.0, 0.6)]
            if fidx == 1:
                coords = [(0.1, 0.5), (0.2, 0.5), (0.2, 0.6), (0.1, 0.6)]
        else:
            coords = [(0.5, 0.5), (0.7, 0.5), (0.7, 0.55), (0.5, 0.55)]
            if fidx == 3:
                coords = [(0.7, 0.5), (0.7, 0.7), (0.75, 0.7), (0.75, 0.5)]
        _set_face_uv(layer, poly, coords)

    analysis = _mesh_analysis(mesh)
    stacking = module("stacking")

    flat_faces = [0, 1]
    folded_faces = [2, 3]
    sig_flat = stacking._island_signature(flat_faces, analysis)
    sig_folded = stacking._island_signature(folded_faces, analysis)

    uv_folded_before = {f: _face_uv(layer, mesh.polygons[f]) for f in folded_faces}

    result = stacking.stack_duplicates(
        mesh, layer, _islands(obj), analysis, tolerance=0.02)

    uv_folded_after = {f: _face_uv(layer, mesh.polygons[f]) for f in folded_faces}
    _drop(obj)

    assert sig_flat != sig_folded, (
        "firma identica per un 2x1 piatto e una coppia piegata a 90 gradi: {0}".format(
            sig_flat))
    assert result.stacked == 0, (
        "isole di forma diversa impilate: stacked={0} rejected={1} (la faccia 2x1 "
        "riceve la UV della faccia piegata)".format(result.stacked, result.rejected))

    moved = 0.0
    for fidx in folded_faces:
        for (bu, bv), (au, av) in zip(uv_folded_before[fidx], uv_folded_after[fidx]):
            moved = max(moved, math.hypot(au - bu, av - bv))
    assert moved <= UV_TOL, (
        "l'isola piegata e' stata toccata: scarto UV {0:.6f}".format(moved))

    return "firma piatta != piegata, isola piegata intatta (scarto {0:.1e})".format(moved)


# =============================================================================
# S24 - la verifica deve misurare qualcosa di indipendente dalla scrittura
# =============================================================================

def check_independent_verification():
    """
    La verifica guarda la continuita' UV del bersaglio prima e dopo la scrittura.

    La sorgente ha le UV mescolate (le due celle quadrate scambiate): l'area
    totale non cambia di un bit, quindi il vecchio controllo non poteva
    accorgersene. La copia rompe la continuita' del bersaglio, che era continua:
    deve essere rifiutata e ripristinata.
    """
    offset = (0.0, 20.0, 0.0)
    quads = list(SHAPE_QUADS)
    quads += [[(p[0] + offset[0], p[1] + offset[1], p[2] + offset[2])
               for p in quad] for quad in SHAPE_QUADS]

    mesh = _build("S24_verifica", quads)
    obj = _link("S24_verifica", mesh)
    layer = _uv_layer(mesh)

    source_faces = [0, 1, 2]
    target_faces = [3, 4, 5]

    # Sorgente: celle di faccia 0 e 2 scambiate (stessa forma, stessa area).
    for fidx, poly in enumerate(mesh.polygons):
        if fidx in target_faces:
            _set_face_uv(layer, poly, [(u + 0.5, v) for u, v in SHAPE_CELLS[fidx - 3]])
        elif fidx == 0:
            _set_face_uv(layer, poly, SHAPE_CELLS[2])
        elif fidx == 2:
            _set_face_uv(layer, poly, SHAPE_CELLS[0])
        else:
            _set_face_uv(layer, poly, SHAPE_CELLS[fidx])

    analysis = _islands(obj)
    mesh_analysis = _mesh_analysis(mesh)
    source_record = _island_holding(analysis, source_faces)
    target_record = _island_holding(analysis, target_faces)

    stacking = module("stacking")

    # Il bersaglio parte continuo: e' la condizione che la copia non deve rompere.
    breaks_before = _continuity_breaks(mesh, layer, target_faces)
    assert breaks_before[1] == 0, (
        "il bersaglio di prova non e' continuo prima della copia: {0} edge rotti su {1}".format(
            breaks_before[1], breaks_before[0]))

    target_uvs_before = {f: _face_uv(layer, mesh.polygons[f]) for f in target_faces}

    shim = types.SimpleNamespace(islands=[source_record, target_record])
    result = stacking.stack_duplicates(
        mesh, layer, shim, mesh_analysis, tolerance=0.02)

    breaks_after = _continuity_breaks(mesh, layer, target_faces)
    target_uvs_after = {f: _face_uv(layer, mesh.polygons[f]) for f in target_faces}
    _drop(obj)

    assert result.stacked == 0, (
        "copia rifiutata attesa: la sorgente e' discontinua e la copia romperebbe il "
        "bersaglio, stacked={0} rejected={1}".format(result.stacked, result.rejected))
    assert result.rejected >= 1, (
        "nessun rifiuto registrato (rejected={0}): la verifica non distingue una copia "
        "sbagliata".format(result.rejected))
    assert breaks_after[1] == 0, (
        "il bersaglio e' rimasto rotto dopo il rifiuto: {0} edge su {1} senza continuita' "
        "UV".format(breaks_after[1], breaks_after[0]))

    moved = 0.0
    for fidx in target_faces:
        for (bu, bv), (au, av) in zip(target_uvs_before[fidx], target_uvs_after[fidx]):
            moved = max(moved, math.hypot(au - bu, av - bv))
    assert moved <= UV_TOL, (
        "rollback incompleto: il bersaglio rifiutato ha UV spostate di {0:.6f}".format(moved))

    # Lo strumento di verifica deve reagire a una UV rotta: se misurasse solo cio'
    # che la scrittura ha appena messo, non distinguerebbe un'isola continua da
    # una strappata.
    measured = _instrument_responds()

    return ("rifiutata e ripristinata, scarto residuo {0:.1e}, strumento: {1}".format(
        moved, measured))


def _instrument_responds():
    """Continuita' e forma misurate su un'isola sana e poi su una rotta a mano."""
    quads = [[(0, 0, 0), (2, 0, 0), (2, 1, 0), (0, 1, 0)],
             [(2, 0, 0), (3, 0, 0), (3, 1, 0), (2, 1, 0)]]
    mesh = _build("S24_strumento", quads)
    obj = _link("S24_strumento", mesh)
    layer = _uv_layer(mesh)

    # Celle continue e proporzionate al 3D (2x1 e 1x1).
    _set_face_uv(layer, mesh.polygons[0],
                 [(0.0, 0.0), (0.2, 0.0), (0.2, 0.1), (0.0, 0.1)])
    _set_face_uv(layer, mesh.polygons[1],
                 [(0.2, 0.0), (0.3, 0.0), (0.3, 0.1), (0.2, 0.1)])

    stacking = module("stacking")
    quality = getattr(stacking, "_island_quality", None)
    assert quality is not None, (
        "stacking non espone una misura indipendente dell'isola: la verifica "
        "continua a rileggere cio' che ha scritto")
    topology = stacking._LoopTopology(mesh)
    faces = [0, 1]

    healthy = quality(topology, layer, faces)
    assert healthy[0] == 0, "isola continua di prova dichiarata rotta: {0}".format(healthy)
    assert healthy[1] <= 1e-6, "isola senza distorsione di prova dichiarata distorta: {0}".format(
        healthy)

    # Strappo volontario: la seconda cella si allontana dalla prima.
    _set_face_uv(layer, mesh.polygons[1],
                 [(0.6, 0.0), (0.7, 0.0), (0.7, 0.1), (0.6, 0.1)])
    torn = quality(topology, layer, faces)
    assert torn[0] == 1, (
        "la misura dichiara {0} edge rotti su un'isola strappata a mano (atteso 1)".format(
            torn[0]))

    # Forma sbagliata: una cella quadrata su una faccia 2:1. Le lunghezze dei lati
    # 3D normalizzate sul perimetro sono (0.333, 0.167, 0.333, 0.167), quelle UV
    # (0.25, 0.25, 0.25, 0.25): lo scarto massimo misurabile e' 0.0833.
    _set_face_uv(layer, mesh.polygons[0],
                 [(0.0, 0.0), (0.1, 0.0), (0.1, 0.1), (0.0, 0.1)])
    stretched = quality(topology, layer, faces)
    assert stretched[1] > 0.05, (
        "la misura non vede una UV quadrata su una faccia 2:1: scarto di forma {0} "
        "(atteso 0.0833)".format(stretched[1]))

    _drop(obj)
    return "continuita' {0}->{1} edge rotti, forma {2:.2f} dopo lo stretch".format(
        healthy[0], torn[0], stretched[1])


# =============================================================================
# S4 - copie ruotate e specchiate: impilate se la corrispondenza e' geometrica,
#      rifiutate senza toccare nulla quando non lo e'
# =============================================================================

ASYM_QUADS = [
    [(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)],
    [(1, 0, 0), (3, 0, 0), (3, 1, 0), (1, 1, 0)],
    [(0, 1, 0), (1, 1, 0), (1, 4, 0), (0, 4, 0)],
]

ASYM_CELLS = [
    [(0.0, 0.0), (0.1, 0.0), (0.1, 0.1), (0.0, 0.1)],
    [(0.1, 0.0), (0.3, 0.0), (0.3, 0.1), (0.1, 0.1)],
    [(0.0, 0.1), (0.1, 0.1), (0.1, 0.4), (0.0, 0.4)],
]


def _run_transformed(name, base_quads, cells, forward, backward, second_order=None,
                     starts=None, alt_symmetries=None):
    """
    Isola originale + copia costruita con `forward`, verita' con `backward`.

    `starts` ruota il punto di partenza del loop di ogni faccia della copia: la
    geometria non cambia, cambia solo da quale corner comincia l'elenco.
    """
    order = list(second_order) if second_order else list(range(len(base_quads)))
    shifts = list(starts) if starts else [0] * len(base_quads)

    quads = list(base_quads)
    for index in order:
        base = base_quads[index]
        shift = shifts[index]
        rotated = list(base[shift:]) + list(base[:shift])
        quads.append([forward(p) for p in rotated])

    mesh = _build(name, quads)
    obj = _link(name, mesh)
    layer = _uv_layer(mesh)

    base_count = len(base_quads)
    for fidx, poly in enumerate(mesh.polygons):
        if fidx < base_count:
            _set_face_uv(layer, poly, cells[fidx])
            continue
        base_face = order[fidx - base_count]
        cell = cells[base_face]
        shift = shifts[base_face]
        _set_face_uv(layer, poly, [cell[(k + shift) % len(cell)]
                                   for k in range(len(cell))])

    source_faces = list(range(base_count))
    target_faces = list(range(base_count, base_count + len(order)))
    base_of = {fidx: fidx for fidx in source_faces}
    base_of.update({base_count + k: order[k] for k in range(len(order))})

    before = _continuity_breaks(mesh, layer, target_faces)
    target_uvs_before = {f: _face_uv(layer, mesh.polygons[f]) for f in target_faces}

    stacking = module("stacking")
    result = stacking.stack_duplicates(
        mesh, layer, _islands(obj), _mesh_analysis(mesh), tolerance=0.02)

    after = _continuity_breaks(mesh, layer, target_faces)
    drift = _twin_identity_drift(
        mesh, layer,
        (source_faces, base_of, _no_xform),
        (target_faces, base_of, backward),
        base_quads)
    for alt_base, alt_backward in (alt_symmetries or ()):
        alt_drift = _twin_identity_drift(
            mesh, layer,
            (source_faces, base_of, _no_xform),
            (target_faces, alt_base, alt_backward),
            base_quads)
        drift = min(drift, alt_drift)
    target_uvs_after = {f: _face_uv(layer, mesh.polygons[f]) for f in target_faces}

    moved = 0.0
    for fidx in target_faces:
        for (bu, bv), (au, av) in zip(target_uvs_before[fidx], target_uvs_after[fidx]):
            moved = max(moved, math.hypot(au - bu, av - bv))

    _drop(obj)
    return result, before, after, drift, moved


def check_rotated_and_mirrored_copies():
    """S4: specchio e rotazione di un'isola asimmetrica, e rifiuto senza strappo."""
    details = []

    cases = [
        ("specchiata", lambda p: (-p[0] + 10.0, p[1], p[2]),
         lambda p: (10.0 - p[0], p[1], p[2]), [2, 0, 1], [2, 1, 3]),
        ("ruotata_90", lambda p: (-p[1] + 10.0, p[0], p[2]),
         lambda p: (p[1], 10.0 - p[0], p[2]), [1, 2, 0], [1, 3, 2]),
    ]
    for tag, forward, backward, order, starts in cases:
        result, before, after, drift, moved = _run_transformed(
            "S4_" + tag, ASYM_QUADS, ASYM_CELLS, forward, backward, order, starts)
        assert result.stacked >= 1, (
            "isola asimmetrica {0}: due copie identiche devono impilarsi, "
            "stacked={1} rejected={2}".format(tag, result.stacked, result.rejected))
        assert after[1] == 0, (
            "isola asimmetrica {0}: la copia impilata ha {1} edge interni su {2} "
            "senza continuita' UV (prima {3})".format(
                tag, after[1], after[0], before[1]))
        assert drift <= UV_TOL, (
            "isola asimmetrica {0}: la faccia bersaglio riceve la UV di un'altra "
            "faccia, scarto {1:.6f}".format(tag, drift))
        details.append("{0} scarto={1:.1e} edge_rotti={2}".format(tag, drift, after[1]))

    # Isola SIMMETRICA specchiata: il backtracking + swap s_prev/s_next su
    # direction == -1 deve trovare una isometria esatta della copia specchiata e
    # impilarla senza strappi (SHAPE_QUADS ha simmetria bilaterale X<->Y, quindi
    # sia (-x+10, y) che (y, 10-x) con facce 1<->2 sono gemelle 3D esatte).
    result, before, after, drift, _moved = _run_transformed(
        "S4_simmetrica_specchiata", SHAPE_QUADS, SHAPE_CELLS,
        lambda p: (-p[0] + 10.0, p[1], p[2]),
        lambda p: (10.0 - p[0], p[1], p[2]),
        alt_symmetries=[
            ({0: 0, 1: 1, 2: 2, 3: 0, 4: 2, 5: 1},
             lambda p: (p[1], 10.0 - p[0], p[2])),
        ])
    assert result.stacked >= 1, (
        "isola simmetrica specchiata: deve impilarsi invece di fallire "
        "(stacked={0} rejected={1})".format(result.stacked, result.rejected))
    assert after[1] == 0, (
        "isola simmetrica specchiata: {0} edge interni rotti (prima {1})".format(
            after[1], before[1]))
    assert drift <= UV_TOL, (
        "isola simmetrica specchiata: scarto UV {0:.6f} > {1}".format(
            drift, UV_TOL))
    details.append("simmetrica_specchiata impilata, scarto={0:.1e}".format(drift))

    # Trapezio asimmetrico specchiato: verifica esplicita dello swap s_prev/s_next
    # quando direction == -1 con lati adiacenti disuguali.
    trap_quads = [
        [(0.0, 0.0, 0.0), (1.7, 0.0, 0.0), (1.3, 1.1, 0.0), (0.2, 0.9, 0.0)],
        [(1.7, 0.0, 0.0), (2.9, 0.2, 0.0), (2.5, 1.4, 0.0), (1.3, 1.1, 0.0)],
    ]
    trap_cells = [
        [(0.0, 0.0), (0.35, 0.0), (0.28, 0.22), (0.04, 0.18)],
        [(0.35, 0.0), (0.60, 0.04), (0.52, 0.28), (0.28, 0.22)],
    ]
    result_t, before_t, after_t, drift_t, _moved_t = _run_transformed(
        "S4_trapezio_specchiato", trap_quads, trap_cells,
        lambda p: (-p[0] + 8.0, p[1], p[2]),
        lambda p: (8.0 - p[0], p[1], p[2]),
        [1, 0], [2, 1])
    assert result_t.stacked >= 1, (
        "trapezio specchiato non impilato (stacked={0}, rejected={1})".format(
            result_t.stacked, result_t.rejected))
    assert after_t[1] == 0, (
        "trapezio specchiato: {0} edge rotti (prima {1})".format(
            after_t[1], before_t[1]))
    assert drift_t <= UV_TOL, (
        "trapezio specchiato: scarto {0:.6f}".format(drift_t))
    details.append("trapezio_specchiato impilato, scarto={0:.1e}".format(drift_t))

    return "; ".join(details)


CHECKS = [
    ("S4_shuffled_face_order", check_shuffled_face_order),
    ("S4_corner_alignment", check_corner_alignment),
    ("S4_rotated_and_mirrored", check_rotated_and_mirrored_copies),
    ("S10_shape_signature", check_shape_signature),
    ("S24_independent_verification", check_independent_verification),
]


def main():
    addon = importlib.import_module(PACKAGE)
    addon.register()
    passed = 0
    failed = 0
    try:
        for name, check in CHECKS:
            try:
                detail = check()
                passed += 1
                print("CHECK {0} PASS {1}".format(name, detail or ""))
            except Exception as exc:  # noqa: BLE001 - un check rosso non ferma gli altri
                failed += 1
                print("CHECK {0} FAIL {1}: {2}".format(name, type(exc).__name__, exc))
                traceback.print_exc()
    finally:
        try:
            addon.unregister()
        except Exception:  # noqa: BLE001 - unregister di pulizia
            pass
    print("RISULTATO passati={0} falliti={1} totale={2}".format(
        passed, failed, passed + failed))


if __name__ == "__main__":
    main()
