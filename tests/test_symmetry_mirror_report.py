# -*- coding: utf-8 -*-
"""Contratto di trasparenza della simmetria (S29).

`symmetry.apply` specchia le seam prendendo il semispazio positivo come
autorita': una seam sul lato negativo che non ha un gemello positivo viene
tolta. E' una scelta di progetto, ma deve essere DETTA (conteggio nel
risultato, anche a un chiamante diretto senza callback di report) e non deve
lasciare incoerente `plan.seam_edges`, ne' lasciare regioni non-disco che il
planner aveva garantito.

Fixture: Suzanne levigata (monkey + subsurf 1, 1968 facce), la stessa su cui
la caccia ha misurato 551 seam prima e 536 dopo.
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
    return importlib.import_module(PACKAGE + '.' + name)


def smooth_monkey():
    bpy.ops.mesh.primitive_monkey_add(location=(0, 0, 0))
    obj = bpy.context.object
    bpy.ops.object.modifier_add(type='SUBSURF')
    obj.modifiers[-1].levels = 1
    obj.modifiers[-1].render_levels = 1
    bpy.ops.object.modifier_apply(modifier=obj.modifiers[-1].name)
    return obj


def settings():
    value = bpy.context.scene.intelligent_uv_settings
    value.preserve_existing_seams = True
    value.symmetrize_seams = True
    value.symmetry_min_coverage = 0.8
    return value


def planned_object():
    """(obj, analysis, plan) con le seam del planner gia' nella maschera."""
    obj = smooth_monkey()
    assert len(obj.data.polygons) == 1968, 'Fixture monkey+subsurf inattesa'
    configuration = settings()
    analysis = module('mesh_analysis').MeshAnalyzer.analyze(obj.data)
    assert analysis.ok, 'Analisi mesh fallita'
    material = module('material_analysis').MaterialAnalyzer.analyze(obj, analysis)
    assert material.ok, 'Analisi materiali fallita'
    plan = module('seam_planning').SeamPlanner.plan(
        analysis, material, configuration)
    assert plan.ok, 'Pianificazione seam fallita'
    return obj, analysis, plan, configuration


def test_apply_reports_what_it_removed():
    """Il conteggio delle seam tolte deve essere nel risultato, senza callback."""
    obj, analysis, plan, configuration = planned_object()
    try:
        before = list(plan.is_seam)
        result = module('symmetry').apply(analysis, plan.is_seam, configuration)
        after = list(plan.is_seam)

        gained = [i for i, (a, b) in enumerate(zip(before, after)) if b and not a]
        lost = [i for i, (a, b) in enumerate(zip(before, after)) if a and not b]

        # Il mirroring prende un semispazio come autorita': sulla fixture toglie
        # 15 seam del lato negativo che non hanno un gemello positivo. Il numero
        # deve essere nel risultato, non solo nella maschera.
        assert result.seams_removed > 0, (
            'La fixture non riproduce la rimozione: nessuna seam tolta')
        assert result.topology_cuts_restored > 0, (
            'I tagli tolti dal mirroring non sono stati ripristinati')
        assert not lost, (
            f'{len(lost)} seam perse dalla maschera: il ripristino dei tagli '
            'di topologia non le ha rimesse')
        assert result.seams_added == len(gained) + result.topology_cuts_restored, (
            f'seams_added={result.seams_added} non torna con {len(gained)} '
            f'guadagnate piu {result.topology_cuts_restored} ripristinate')

        notes = list(result.info) + list(result.warnings)
        assert notes, 'apply non riporta nulla: la rimozione resta silenziosa'
        assert any(str(result.seams_removed) in note and 'removed' in note
                   for note in notes), (
            f'Il conteggio {result.seams_removed} delle seam tolte non compare '
            f'nei messaggi: {notes}')
    finally:
        data = obj.data
        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.meshes.remove(data)


def test_apply_keeps_plan_edges_coherent():
    """`plan.seam_edges` deve seguire `plan.is_seam` anche senza ricalcolo esterno."""
    obj, analysis, plan, configuration = planned_object()
    try:
        module('symmetry').apply(analysis, plan.is_seam, configuration)
        derived = {i for i, flag in enumerate(plan.is_seam) if flag}
        assert set(plan.seam_edges) == derived, (
            'plan.seam_edges disallineato da plan.is_seam: '
            f'{len(plan.seam_edges)} indici contro {len(derived)} flag')
    finally:
        data = obj.data
        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.meshes.remove(data)


def test_apply_keeps_regions_disks():
    """Le seam tolte dal mirroring non devono lasciare regioni non-disco."""
    obj, analysis, plan, configuration = planned_object()
    try:
        seam_topology = module('seam_topology')
        before = seam_topology.analyze_regions(obj.data, tuple(plan.is_seam))
        assert before and all(region.is_disk for region in before), (
            'Il planner ha gia lasciato regioni non-disco prima della simmetria')

        module('symmetry').apply(analysis, plan.is_seam, configuration)

        after = seam_topology.analyze_regions(obj.data, tuple(plan.is_seam))
        broken = [region for region in after if not region.is_disk]
        assert not broken, (
            f'La simmetria rompe la garanzia di disco: {len(broken)} regioni '
            f'non-disco su {len(after)} (confronto a {len(before)} prima)')
    finally:
        data = obj.data
        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.meshes.remove(data)


if __name__ == '__main__':
    passed = failed = 0
    tests = (test_apply_reports_what_it_removed,
             test_apply_keeps_plan_edges_coherent,
             test_apply_keeps_regions_disks)
    try:
        importlib.import_module(PACKAGE).register()
    except Exception:
        failed = len(tests)
        traceback.print_exc()
    else:
        for test in tests:
            try:
                test()
                passed += 1
            except Exception:
                failed += 1
                traceback.print_exc()
    print(f'RISULTATO passati={passed} falliti={failed} totale={len(tests)}')
