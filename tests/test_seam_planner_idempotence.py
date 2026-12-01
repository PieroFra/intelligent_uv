# -*- coding: utf-8 -*-
"""Contratto di idempotenza del seam planner (S28).

Pianificare, marcare le seam pianificate sulla mesh e ripianificare deve dare
la stessa maschera: il secondo giro non e' un lavoro nuovo, e' lo stesso lavoro
visto una seconda volta. Sulla Suzanne levigata (monkey + subsurf 1, 1968 facce)
il primo giro produce 551 seam / 114 regioni e il secondo ne produceva 584 / 122.

La fixture e' una primitiva di Blender, quindi il test non dipende da asset
esterni in _esperimenti.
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
    """Suzanne con un livello di suddivisione: 1968 facce, come MESH_SuzanneSmooth."""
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
    value.symmetrize_seams = False
    value.auto_curvature_threshold = True
    value.curvature_threshold = 60.0
    value.concave_seam_bias = 15.0
    value.separate_by_material = False
    value.prune_dangling_seams = True
    return value


def plan_once(obj, configuration):
    analysis = module('mesh_analysis').MeshAnalyzer.analyze(obj.data)
    assert analysis.ok, 'Analisi mesh fallita'
    material = module('material_analysis').MaterialAnalyzer.analyze(obj, analysis)
    assert material.ok, 'Analisi materiali fallita'
    plan = module('seam_planning').SeamPlanner.plan(
        analysis, material, configuration)
    assert plan.ok, 'Pianificazione seam fallita'
    return plan


def mark(obj, plan):
    for eidx in plan.seam_edges:
        assert 0 <= eidx < len(obj.data.edges), 'Indice di seam fuori range'
        obj.data.edges[eidx].use_seam = True


def test_second_pass_matches_first():
    obj = smooth_monkey()
    try:
        assert len(obj.data.polygons) == 1968, 'Fixture monkey+subsurf inattesa'
        configuration = settings()

        first = plan_once(obj, configuration)
        first_mask = list(first.is_seam)
        assert sum(first_mask) == 551, (
            f'Primo giro atteso 551 seam, ottenute {sum(first_mask)}')
        assert first.region_count == 114, (
            f'Primo giro atteso 114 regioni, ottenute {first.region_count}')
        assert any('topology boundary-cut' in note for note in first.info), (
            'La fixture non esercita il completamento topologico')

        mark(obj, first)
        second = plan_once(obj, configuration)
        second_mask = list(second.is_seam)

        assert second.preserved_seam_count == sum(first_mask), (
            'Il secondo giro non vede le seam del primo: '
            f'{second.preserved_seam_count} preservate')
        assert all(second_mask[i] for i in first.seam_edges), (
            'Il secondo giro cancella seam gia presenti sulla mesh')
        assert second_mask == first_mask, (
            'Il secondo giro non e idempotente: '
            f'seam {sum(first_mask)} -> {sum(second_mask)}, '
            f'regioni {first.region_count} -> {second.region_count}, '
            f'edge aggiunti {sum(1 for a, b in zip(first_mask, second_mask) if b and not a)}')

        mark(obj, second)
        third = plan_once(obj, configuration)
        assert third.is_seam == first_mask, (
            'Il terzo giro diverge dal primo: '
            f'seam {sum(first_mask)} -> {sum(third.is_seam)}')
    finally:
        data = obj.data
        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.meshes.remove(data)


def test_plan_keeps_user_seams_on_a_seamed_mesh():
    """Una seam messa a mano non sparisce quando il planner ripassa."""
    obj = smooth_monkey()
    try:
        configuration = settings()
        first = plan_once(obj, configuration)
        seam_count = sum(first.is_seam)
        assert seam_count > 0, 'La fixture non produce seam'
        mark(obj, first)

        second = plan_once(obj, configuration)
        missing = [eidx for eidx in first.seam_edges if not second.is_seam[eidx]]
        assert not missing, (
            f'Il planner ha scartato {len(missing)} seam presenti sulla mesh')
        assert set(second.seam_edges) == {
            i for i, flag in enumerate(second.is_seam) if flag
        }, 'seam_edges non coerente con is_seam'
    finally:
        data = obj.data
        bpy.data.objects.remove(obj, do_unlink=True)
        bpy.data.meshes.remove(data)


if __name__ == '__main__':
    passed = failed = 0
    tests = (test_second_pass_matches_first, test_plan_keeps_user_seams_on_a_seamed_mesh)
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
