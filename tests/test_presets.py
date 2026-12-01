# -*- coding: utf-8 -*-
"""Contratto di presets su settings reali della scena."""

import importlib
import json
import os
import shutil
import sys
import tempfile
import traceback

import bpy

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(ROOT))
PACKAGE = os.path.basename(ROOT)


def module(name):
    return importlib.import_module(PACKAGE + '.' + name)


def _register():
    addon = importlib.import_module(PACKAGE)
    addon.register()
    return addon


def _unregister(addon):
    try:
        addon.unregister()
    except Exception:
        pass


def _settings(addon):
    settings = bpy.context.scene.intelligent_uv_settings
    assert settings is not None, 'Settings assenti dopo register()'
    return settings


def _values_comparable(left, right):
    try:
        _ = (left == right)
        return True
    except Exception:
        return False


def _close(left, right):
    if isinstance(left, float) or isinstance(right, float):
        try:
            return abs(float(left) - float(right)) <= 1e-6
        except (TypeError, ValueError):
            return left == right
    return left == right


def test_presets():
    addon = _register()
    try:
        settings = _settings(addon)
        presets_mod = module('presets')

        # 1. collect_current_values restituisce solo proprieta esistenti
        #    con valori confrontabili con lo stato attuale.
        values = presets_mod.collect_current_values(settings)
        assert (set(values).issubset(set(presets_mod.PRESET_KEYS))
                and all(hasattr(settings, key) for key in values)
                and all(_values_comparable(values[key], getattr(settings, key))
                        for key in values)), (
            'collect_current_values deve contenere solo proprieta esistenti '
            'con valori confrontabili')

        # 2. Round trip: applicare gli stessi valori non cambia nulla.
        before = dict(values)
        presets_mod.apply_values(settings, before)
        after = presets_mod.collect_current_values(settings)
        assert all(_close(before[key], after.get(key)) for key in before), (
            'Round trip fallito: i valori sono cambiati dopo apply_values')

        # 3. Una chiave sconosciuta non solleva e non tocca le altre proprieta.
        snapshot = presets_mod.collect_current_values(settings)
        applied, skipped = presets_mod.apply_values(
            settings, {'__unknown_preset_key__': 123})
        assert (applied == 0
                and '__unknown_preset_key__' in (skipped or [])
                and all(_close(snapshot[key], getattr(settings, key))
                        for key in snapshot)), (
            'apply_values con chiave sconosciuta deve saltare senza toccare '
            'le altre proprieta')

        # 4. list_presets: nomi senza estensione e senza duplicati, anche
        #    con cartella preset vuota.
        empty_dir = tempfile.mkdtemp(
            prefix='iuv_preset_empty_', dir=tempfile.gettempdir())
        preset_file = os.path.join(empty_dir, 'Hard Surface.json')
        original_get = presets_mod.get_preset_dir
        try:
            presets_mod.get_preset_dir = lambda create=True: empty_dir
            empty_names = presets_mod.list_presets()

            with open(preset_file, 'w', encoding='utf-8') as handle:
                json.dump({'seam_method': 'VSA'}, handle)
            names_with_file = presets_mod.list_presets()
        finally:
            presets_mod.get_preset_dir = original_get
            try:
                os.remove(preset_file)
            except OSError:
                pass
            shutil.rmtree(empty_dir, ignore_errors=True)

        assert (len(empty_names) == len(set(empty_names))
                and all(not str(name).lower().endswith('.json')
                        for name in empty_names)
                and len(names_with_file) == len(set(names_with_file))
                and all(not str(name).lower().endswith('.json')
                        for name in names_with_file)), (
            'list_presets deve restituire nomi senza estensione e senza '
            'duplicati, anche con cartella vuota')
    finally:
        _unregister(addon)


def test_preset_resets_keys_it_does_not_carry():
    """Un preset e' lo stato completo, non una toppa sopra il precedente.

    'Game Asset 1K' porta vsa_target_clusters=40, 'Hard Surface' non la porta:
    se il residuo resta, con target>0 vsa.plan_seams ignora la tolleranza del
    preset (probe_f_preset_impact.py: 220 cluster / 1483 seam edge su
    impostazioni pulite contro 40 / 632 dopo il primo preset).
    """
    addon = _register()
    try:
        settings = _settings(addon)
        presets_mod = module('presets')
        hard = presets_mod.BUILTIN_PRESETS['Hard Surface']

        presets_mod.apply_values(
            settings, presets_mod.BUILTIN_PRESETS['Game Asset 1K'])
        assert settings.vsa_target_clusters == 40, (
            'precondizione: Game Asset 1K deve portare la target a 40, '
            'trovato {0}'.format(settings.vsa_target_clusters))

        # Chiavi fuori da PRESET_KEYS: l'azzeramento non deve sfiorarle.
        outside = {
            'rizomuv_path': 'C:/altrove/rizomuv.exe',
            'show_advanced': True,
        }
        for key in outside:
            setattr(settings, key, outside[key])

        presets_mod.apply_values(settings, hard)

        assert settings.vsa_target_clusters == 0, (
            'vsa_target_clusters resta {0} dopo Hard Surface, che non la '
            'contiene: con target>0 la tolleranza del preset viene ignorata'
            .format(settings.vsa_target_clusters))

        rna = settings.bl_rna.properties
        leftovers = {}
        for key in presets_mod.PRESET_KEYS:
            if key in hard:
                continue
            expected = rna[key].default
            actual = getattr(settings, key)
            if not _close(actual, expected):
                leftovers[key] = (actual, expected)
        assert not leftovers, (
            'chiavi assenti dal preset non riportate al default RNA: {0}'
            .format(sorted(leftovers.items())))

        for key in outside:
            assert _close(getattr(settings, key), outside[key]), (
                "apply_values ha toccato '{0}', che non e' una chiave di "
                'preset: {1!r} al posto di {2!r}'.format(
                    key, getattr(settings, key), outside[key]))
    finally:
        _unregister(addon)


def test_preset_numbers_survive_automatic_parameters():
    """La prima esecuzione non deve riscrivere la taratura del preset.

    'auto_parameters' non era in PRESET_KEYS e restava True: operators/base.py
    chiama auto_params.apply_to e su Suzanne 'Hard Surface' 20.0/1.5/4/6/4
    diventava 23.031/2.0/2/10/5 (probe_g_auto_override.py). Il consumatore e'
    l'operatore, quindi il check lo fa girare su una mesh vera.
    """
    addon = _register()
    try:
        settings = _settings(addon)
        presets_mod = module('presets')

        assert 'auto_parameters' in presets_mod.PRESET_KEYS, (
            "'auto_parameters' assente da PRESET_KEYS: un preset non puo' "
            'spegnere la derivazione automatica che lo sovrascrive')

        for name in sorted(presets_mod.BUILTIN_PRESETS):
            values = presets_mod.BUILTIN_PRESETS[name]
            if values.get('seam_method') != 'VSA':
                continue
            assert values.get('auto_parameters') is False, (
                "preset '{0}' non spegne auto_parameters: i numeri che "
                'dichiara vengono riscritti alla prima esecuzione'.format(name))

        tracked = ('vsa_max_angle_deviation', 'vsa_crease_weight',
                   'vsa_min_cluster_faces', 'vsa_iterations',
                   'vsa_smooth_passes')

        settings.auto_parameters = True
        presets_mod.apply_values(
            settings, presets_mod.BUILTIN_PRESETS['Hard Surface'])
        expected = {key: getattr(settings, key) for key in tracked}

        settings.run_preflight = False
        settings.symmetrize_seams = False
        settings.merge_islands = False
        settings.process_selected = False

        bpy.ops.mesh.primitive_uv_sphere_add(segments=32, ring_count=16)
        obj = bpy.context.view_layer.objects.active
        try:
            for other in bpy.context.view_layer.objects:
                other.select_set(other == obj)
            bpy.context.view_layer.objects.active = obj
            result = bpy.ops.intelligent_uv.mark_seam_candidates()
            after = {key: getattr(settings, key) for key in tracked}
        finally:
            bpy.data.objects.remove(obj, do_unlink=True)

        assert 'FINISHED' in result, (
            'mark_seam_candidates non ha completato: {0}'.format(
                sorted(result)))

        changed = {key: (expected[key], after[key]) for key in tracked
                   if not _close(expected[key], after[key])}
        assert not changed, (
            'la prima esecuzione riscrive la taratura del preset: {0}'.format(
                sorted(changed.items())))
    finally:
        _unregister(addon)


def test_saved_preset_round_trip_keeps_every_setting():
    """Un preset salvato deve contenere ogni impostazione che cambia il risultato.

    presets.py raccoglieva solo PRESET_KEYS, ma il codice consuma anche
    texture_sets, use_udim, orient_islands, symmetrize_seams, vsa_merge_clusters,
    distortion_relief_cuts, straighten_quad_strips, stop_on_blockers, ...
    (probe_a_config.py: PERSE_NEL_ROUND_TRIP n=10).
    """
    addon = _register()
    try:
        settings = _settings(addon)
        presets_mod = module('presets')

        wanted = {
            'texture_sets': True,
            'use_udim': True,
            'udim_max_tiles': 7,
            'orient_islands': False,
            'stack_duplicates': True,
            'symmetrize_seams': False,
            # Dentro [0.5, 1.0]: properties.py:438 dichiara min=0.5, quindi un
            # valore piu' basso verrebbe clampato da RNA prima del round trip e
            # il test misurerebbe il clamp invece del preset.
            'symmetry_min_coverage': 0.55,
            'vsa_merge_clusters': True,
            'distortion_relief_cuts': False,
            'straighten_quad_strips': False,
            'stop_on_blockers': False,
        }

        missing = sorted(key for key in wanted
                         if key not in presets_mod.PRESET_KEYS)
        assert not missing, (
            'impostazioni consumate dal codice ma fuori da PRESET_KEYS: '
            '{0}'.format(missing))

        for key in wanted:
            setattr(settings, key, wanted[key])
        collected = presets_mod.collect_current_values(settings)
        dropped = sorted(key for key in wanted if key not in collected)
        assert not dropped, (
            'collect_current_values non raccoglie: {0}'.format(dropped))

        preset_dir = tempfile.mkdtemp(
            prefix='iuv_preset_rt_', dir=tempfile.gettempdir())
        original_get = presets_mod.get_preset_dir
        try:
            presets_mod.get_preset_dir = lambda create=True: preset_dir
            ok, message = presets_mod.save_preset_values('roundtrip', collected)
            assert ok, 'salvataggio del preset fallito: {0}'.format(message)
            loaded = presets_mod.load_preset_values('roundtrip')
        finally:
            presets_mod.get_preset_dir = original_get
            shutil.rmtree(preset_dir, ignore_errors=True)

        assert isinstance(loaded, dict), (
            'preset salvato non rileggibile: {0!r}'.format(loaded))

        # Stato invertito: quello che il preset deve rimettere al suo posto.
        for key in wanted:
            value = wanted[key]
            if isinstance(value, bool):
                flipped = not value
            elif key == 'udim_max_tiles':
                flipped = 2
            elif key == 'symmetry_min_coverage':
                flipped = 1.0
            else:
                flipped = value
            setattr(settings, key, flipped)

        presets_mod.apply_values(settings, loaded)
        lost = {key: (wanted[key], getattr(settings, key)) for key in wanted
                if not _close(getattr(settings, key), wanted[key])}
        assert not lost, (
            'il round trip del preset perde impostazioni: {0}'.format(
                sorted(lost.items())))
    finally:
        _unregister(addon)


if __name__ == '__main__':
    passed = failed = 0
    tests = [test_presets,
             test_preset_resets_keys_it_does_not_carry,
             test_preset_numbers_survive_automatic_parameters,
             test_saved_preset_round_trip_keeps_every_setting]
    for test in tests:
        try:
            test()
            passed += 1
        except Exception:
            failed += 1
            traceback.print_exc()
    print('RISULTATO passati={} falliti={} totale={}'.format(
        passed, failed, len(tests)))