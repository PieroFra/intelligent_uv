# -*- coding: utf-8 -*-
"""Test di preview.py: capture, revert e robustezza."""

import importlib
import math
import os
import sys
import traceback

import bpy

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PACKAGE = os.path.basename(ROOT)
sys.path.insert(0, os.path.dirname(ROOT))


def module(name):
    return importlib.import_module(PACKAGE + "." + name)


def _remove(obj):
    try:
        mesh = getattr(obj, "data", None)
    except Exception:  # noqa: BLE001 - pulizia non deve far fallire il controllo
        mesh = None
    try:
        if obj is not None:
            bpy.data.objects.remove(obj, do_unlink=True)
    except Exception:  # noqa: BLE001 - pulizia non deve far fallire il controllo
        pass
    try:
        if mesh is not None and getattr(mesh, "users", 1) == 0:
            bpy.data.meshes.remove(mesh)
    except Exception:  # noqa: BLE001 - pulizia non deve far fallire il controllo
        pass


def _cube():
    bpy.ops.mesh.primitive_cube_add(size=2.0, location=(0.0, 0.0, 0.0))
    obj = bpy.context.object
    assert obj is not None and obj.type == "MESH", "Cubo di prova non creato"
    return obj


def _create_uv_layer(mesh, name):
    uv_layers = mesh.uv_layers
    try:
        uv_layer = uv_layers.new(name=name)
    except Exception:
        uv_layer = uv_layers.new()
        try:
            uv_layer.name = name
        except Exception:
            pass
    assert uv_layer is not None, "Impossibile creare il layer UV '%s'" % name
    return uv_layer


def _select_only(obj):
    for _other in bpy.context.view_layer.objects:
        try:
            _other.select_set(False)
        except Exception:  # noqa: BLE001 - la selezione di un oggetto nascosto puo' fallire
            pass
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj


def test_revert_keeps_backups_when_restore_fails():
    """S2: se il ripristino UV fallisce la copia esatta non va cancellata.

    Riproduce `_esperimenti/operatori/probe_discard_loss.py`: il layer target
    viene rinominato fra capture e revert, cosi' `restore_uv_layer` non trova
    piu' dove scrivere. Il revert non deve dichiarare successo pieno e non
    deve buttare via l'unica copia rimasta delle UV originali.
    """
    addon = importlib.import_module(PACKAGE)
    addon.register()
    obj = None
    try:
        obj = _cube()
        mesh = obj.data
        utils = module("utils")
        preview_mod = module("preview")

        for _existing in list(mesh.uv_layers):
            mesh.uv_layers.remove(_existing)

        uv_name = "SmartUV"
        uv_layer = _create_uv_layer(mesh, uv_name)
        for _i in range(len(uv_layer.data)):
            assert utils.set_loop_uv(uv_layer, _i, 0.125, 0.75), (
                "set_loop_uv fallito al loop %d" % _i)
        original = [(float(_d.uv[0]), float(_d.uv[1])) for _d in uv_layer.data]

        ok_c, msgs_c = preview_mod.capture(mesh, uv_name)
        assert ok_c, "capture fallita: %s" % "; ".join(msgs_c)

        backup_name = uv_name + preview_mod.UV_BACKUP_SUFFIX
        assert mesh.uv_layers.get(backup_name) is not None, (
            "capture non ha creato la copia '%s'" % backup_name)

        # L'utente rinomina il layer: il ripristino UV non ha piu' una
        # destinazione e deve fallire, mentre le seam tornano.
        mesh.uv_layers.get(uv_name).name = "RinominatoDallUtente"

        ok_r, msgs_r = preview_mod.revert(mesh, uv_name)
        assert ok_r is False, (
            "revert dichiara successo (ok=%r) con il layer '%s' rinominato: %s"
            % (ok_r, uv_name, "; ".join(msgs_r)))

        kept_backup = mesh.uv_layers.get(backup_name)
        assert kept_backup is not None, (
            "la copia '%s' e' stata cancellata mentre le UV non erano state "
            "ripristinate; layer rimasti: %r"
            % (backup_name, [l.name for l in mesh.uv_layers]))
        kept = [(float(_d.uv[0]), float(_d.uv[1])) for _d in kept_backup.data]
        assert kept == original, (
            "la copia sopravvissuta non contiene le UV originali: %r vs %r"
            % (kept, original))

        assert preview_mod.has_pending(mesh), (
            "il backup delle seam e' stato cancellato nonostante il ripristino "
            "UV fallito: la preview non e' piu' ne' annullabile ne' applicabile")

        return "revert parziale: copia UV conservata, seam pending"
    finally:
        if obj is not None:
            _remove(obj)
        try:
            addon.unregister()
        except Exception:  # noqa: BLE001 - unregister di pulizia
            pass


def test_discard_reports_partial_restore():
    """S2: un discard a meta' non puo' dire "the mesh is back as it was"."""
    addon = importlib.import_module(PACKAGE)
    addon.register()
    obj = None
    try:
        obj = _cube()
        mesh = obj.data
        utils = module("utils")
        preview_mod = module("preview")

        for _existing in list(mesh.uv_layers):
            mesh.uv_layers.remove(_existing)

        uv_name = "SmartUV"
        uv_layer = _create_uv_layer(mesh, uv_name)
        for _i in range(len(uv_layer.data)):
            assert utils.set_loop_uv(uv_layer, _i, 0.25, 0.5), (
                "set_loop_uv fallito al loop %d" % _i)

        _select_only(obj)
        assert bpy.context.scene.intelligent_uv_settings.uv_layer_name == uv_name, (
            "il nome del layer atteso dai test non e' piu' '%s'" % uv_name)

        ok_c, msgs_c = preview_mod.capture(mesh, uv_name)
        assert ok_c, "capture fallita: %s" % "; ".join(msgs_c)

        backup_name = uv_name + preview_mod.UV_BACKUP_SUFFIX
        mesh.uv_layers.get(uv_name).name = "RinominatoDallUtente"

        result = bpy.ops.intelligent_uv.discard_preview()

        assert result != {"FINISHED"}, (
            "discard FINISHED con le UV non ripristinate: l'utente legge "
            "'the mesh is back as it was' e i layer sono sbagliati")
        assert result == {"CANCELLED"}, (
            "discard non rifiutato in modo pulito: %r" % (result,))
        assert mesh.uv_layers.get(backup_name) is not None, (
            "la copia '%s' e' stata cancellata da un discard fallito" % backup_name)
        assert preview_mod.has_pending(mesh), (
            "has_pending falso dopo un ripristino parziale: lo stato salvato "
            "non e' piu' raggiungibile")

        # Le righe mostrate dal discard devono dirlo: un WARNING esplicito su
        # cosa non e' tornato, e nessuna promessa di "back as it was".
        ok_r, results_r = preview_mod.restore(mesh, uv_name)
        assert ok_r is False, (
            "restore dichiara successo pieno con il layer rinominato: %r"
            % (results_r,))
        lines = preview_mod.restore_messages(ok_r, results_r)
        levels = [levels_ for levels_, _text in lines]
        texts = [text for _levels, text in lines]
        assert any("WARNING" in levels_ for levels_ in levels), (
            "nessun WARNING sul ripristino parziale; righe: %r" % (lines,))
        assert not any("back as it was" in text for text in texts), (
            "il discard dichiara 'back as it was' con le UV non ripristinate; "
            "righe: %r" % (lines,))
        assert any("UVs" in text for text in texts), (
            "le righe non dicono separatamente cosa e' tornato; righe: %r"
            % (lines,))

        return "discard parziale: CANCELLED, WARNING e copia conservata"
    finally:
        if obj is not None:
            _remove(obj)
        try:
            addon.unregister()
        except Exception:  # noqa: BLE001 - unregister di pulizia
            pass


def test_preview():
    addon = importlib.import_module(PACKAGE)
    addon.register()
    obj = None
    try:
        obj = _cube()
        mesh = obj.data
        utils = module("utils")
        preview_mod = module("preview")

        # Rimuovi i layer UV preesistenti.
        for _existing in list(mesh.uv_layers):
            try:
                mesh.uv_layers.remove(_existing)
            except Exception:
                pass

        uv_name = "SmartUV"
        uv_layer = _create_uv_layer(mesh, uv_name)
        mesh.uv_layers.active = uv_layer
        try:
            mesh.uv_layers.active_index = mesh.uv_layers.find(uv_name)
        except Exception:
            pass

        # Seleziona e proietta con Smart UV Project per avere UV reali.
        for _o in bpy.context.view_layer.objects:
            try:
                _o.select_set(False)
            except Exception:
                pass
        obj.select_set(True)
        bpy.context.view_layer.objects.active = obj
        bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_all(action="SELECT")
        assert bpy.ops.uv.smart_project(
            angle_limit=math.radians(66.0),
            island_margin=0.0,
            correct_aspect=True,
            scale_to_bounds=False,
        ) == {"FINISHED"}, "Smart UV Project fallito"
        bpy.ops.object.mode_set(mode="OBJECT")

        _active_uv = mesh.uv_layers.active
        if _active_uv is not None:
            try:
                _active_uv.name = uv_name
            except Exception:
                pass
        for _layer in list(mesh.uv_layers):
            if _layer == mesh.uv_layers.active:
                continue
            try:
                _all_zero = all(
                    float(_d.uv[0]) == 0.0 and float(_d.uv[1]) == 0.0
                    for _d in _layer.data
                )
            except Exception:
                _all_zero = False
            if _all_zero:
                try:
                    mesh.uv_layers.remove(_layer)
                except Exception:
                    pass
        uv_layer = mesh.uv_layers.active
        assert uv_layer is not None, "Nessun layer UV attivo dopo Smart UV Project"
        try:
            uv_layer.name = uv_name
        except Exception:
            pass

        loop_count = len(uv_layer.data)
        layer_count = len(mesh.uv_layers)
        assert loop_count > 0, "Layer UV senza loop"
        captured = [(float(_d.uv[0]), float(_d.uv[1])) for _d in uv_layer.data]

        # Modifica alcune coordinate UV a mano.
        for _i in range(min(4, loop_count)):
            assert utils.set_loop_uv(uv_layer, _i, 0.123456, 0.654321), (
                "set_loop_uv fallito al loop %d" % _i
            )
        modified = [(float(_d.uv[0]), float(_d.uv[1])) for _d in uv_layer.data]
        assert modified[0] != captured[0], "La modifica manuale non e' stata applicata"

        # Capture: registra lo stato modificato.
        ok, msgs = preview_mod.capture(mesh, uv_name)
        assert ok, "capture fallita: %s" % "; ".join(msgs)
        assert len(mesh.uv_layers) == layer_count + 1, (
            "capture non ha creato il backup UV (layer %d vs %d)"
            % (len(mesh.uv_layers), layer_count + 1)
        )

        # Modifica di nuovo.
        for _i in range(min(4, loop_count)):
            assert utils.set_loop_uv(uv_layer, _i, 0.987654, 0.321098), (
                "set_loop_uv fallito al loop %d" % _i
            )

        # Revert: ripristina lo stato catturato.
        ok_r, msgs_r = preview_mod.revert(mesh, uv_name)
        assert ok_r, "revert fallito: %s" % "; ".join(msgs_r)

        layer_after = mesh.uv_layers.get(uv_name)
        assert layer_after is not None, "revert ha rimosso il layer UV"
        assert len(layer_after.data) == loop_count, (
            "numero di loop cambiato dopo revert: %d vs %d"
            % (len(layer_after.data), loop_count)
        )
        assert len(mesh.uv_layers) == layer_count, (
            "numero di layer cambiato dopo revert: %d vs %d"
            % (len(mesh.uv_layers), layer_count)
        )
        after_coords = [(float(_d.uv[0]), float(_d.uv[1])) for _d in layer_after.data]
        assert len(after_coords) == len(modified), "numero di coordinate cambiato dopo revert"
        for _idx, (_a, _b) in enumerate(zip(after_coords, modified)):
            assert _a[0] == _b[0] and _a[1] == _b[1], (
                "coordinata loop %d non ripristinata: %s vs %s"
                % (_idx, _a, _b)
            )

        # Due capture consecutive non perdono lo stato della prima.
        first_state = list(modified)
        ok1, _ = preview_mod.capture(mesh, uv_name)
        assert ok1, "prima capture consecutiva fallita"
        ok2, _ = preview_mod.capture(mesh, uv_name)
        assert ok2, "seconda capture consecutiva fallita"
        for _i in range(min(4, loop_count)):
            utils.set_loop_uv(layer_after, _i, 0.111111, 0.222222)
        ok_r2, _ = preview_mod.revert(mesh, uv_name)
        assert ok_r2, "revert dopo due capture fallito"
        layer_final = mesh.uv_layers.get(uv_name)
        assert layer_final is not None, "layer rimosso dopo due capture"
        final_coords = [(float(_d.uv[0]), float(_d.uv[1])) for _d in layer_final.data]
        for _idx, (_a, _b) in enumerate(zip(final_coords, first_state)):
            assert _a[0] == _b[0] and _a[1] == _b[1], (
                "stato della prima capture perso al loop %d: %s vs %s"
                % (_idx, _a, _b)
            )
        assert len(mesh.uv_layers) == layer_count, (
            "numero di layer cambiato dopo due capture: %d vs %d"
            % (len(mesh.uv_layers), layer_count)
        )

        # Revert senza capture precedente: non solleva e non rovina le UV.
        assert not preview_mod.has_pending(mesh), "backup residuo prima del test senza capture"
        real_layer = mesh.uv_layers.get(uv_name)
        assert real_layer is not None, "layer UV reale assente"
        real_before = [(float(_d.uv[0]), float(_d.uv[1])) for _d in real_layer.data]
        real_layer_count = len(mesh.uv_layers)
        missing_name = uv_name + "_missing_layer"
        try:
            _ok_nc, _msgs_nc = preview_mod.revert(mesh, missing_name)
        except Exception as _exc:  # noqa: BLE001 - il revert non deve sollevare
            raise AssertionError("revert senza capture ha sollevato: %r" % _exc)
        real_after = [(float(_d.uv[0]), float(_d.uv[1])) for _d in real_layer.data]
        assert real_after == real_before, "revert senza capture ha modificato le UV"
        assert len(mesh.uv_layers) == real_layer_count, (
            "revert senza capture ha cambiato il numero di layer: %d vs %d"
            % (len(mesh.uv_layers), real_layer_count)
        )

        return (
            "loop=%d, layer=%d, ripristino esatto, due capture OK, "
            "revert senza capture OK" % (loop_count, layer_count)
        )
    finally:
        if obj is not None:
            _remove(obj)
        try:
            addon.unregister()
        except Exception:  # noqa: BLE001 - unregister di pulizia
            pass


def test_restore_clears_pending_when_no_prior_uv_and_run_cancelled():
    """Senza layer UV preesistente ne' creato dal run, restore() pulisce pending."""
    addon = importlib.import_module(PACKAGE)
    addon.register()
    obj = None
    try:
        obj = _cube()
        mesh = obj.data
        for _existing in list(mesh.uv_layers):
            mesh.uv_layers.remove(_existing)
        mesh.edges[0].use_seam = True

        preview_mod = module("preview")
        ok_c, msgs_c = preview_mod.capture(mesh, "SmartUV")
        assert ok_c, "capture fallita: %s" % "; ".join(msgs_c)
        assert preview_mod.has_pending(mesh), "has_pending atteso True dopo capture"
        assert mesh.uv_layers.get("SmartUV") is None, "SmartUV non doveva esistere"
        assert mesh.uv_layers.get("SmartUV" + preview_mod.UV_BACKUP_SUFFIX) is None, (
            "backup UV inatteso senza layer preesistente")

        mesh.edges[0].use_seam = False
        ok_r, _results = preview_mod.restore(mesh, "SmartUV")
        assert ok_r is True, "restore() doveva riuscire e sbloccare pending: %r" % (_results,)
        assert not preview_mod.has_pending(mesh), "has_pending rimasto bloccato a True"
        assert mesh.attributes.get(preview_mod.SEAM_BACKUP) is None, (
            "il backup %s non e' stato rimosso" % preview_mod.SEAM_BACKUP)
        assert mesh.edges[0].use_seam is True, "seam preesistente non ripristinata"
        return "restore senza layer preesistente ne' creato: pending pulito"
    finally:
        if obj is not None:
            _remove(obj)
        try:
            addon.unregister()
        except Exception:  # noqa: BLE001
            pass


def test_save_uv_layer_cleans_partial_backup_on_set_failure():
    """Se set_loop_uv fallisce a meta', save_uv_layer rimuove il backup parziale."""
    addon = importlib.import_module(PACKAGE)
    addon.register()
    obj = None
    preview_mod = module("preview")
    orig_set = preview_mod.set_loop_uv
    try:
        obj = _cube()
        mesh = obj.data
        for _existing in list(mesh.uv_layers):
            mesh.uv_layers.remove(_existing)
        uv_layer = _create_uv_layer(mesh, "SmartUV")
        assert len(uv_layer.data) >= 2, "Cubo senza loop UV"

        calls = [0]

        def failing_set(layer, idx, u, v):
            calls[0] += 1
            if calls[0] >= 2:
                return False
            return orig_set(layer, idx, u, v)

        preview_mod.set_loop_uv = failing_set
        ok_s, msg_s = preview_mod.save_uv_layer(mesh, "SmartUV")
        assert ok_s is False, "save_uv_layer deve fallire se set_loop_uv fallisce: %r" % msg_s
        assert mesh.uv_layers.get("SmartUV" + preview_mod.UV_BACKUP_SUFFIX) is None, (
            "backup UV parziale rimasto dopo fallimento di set_loop_uv")
        return "save_uv_layer su fallimento set_loop_uv: backup parziale rimosso"
    finally:
        preview_mod.set_loop_uv = orig_set
        if obj is not None:
            _remove(obj)
        try:
            addon.unregister()
        except Exception:  # noqa: BLE001
            pass


if __name__ == "__main__":
    passed = 0
    failed = 0
    tests = (
        test_preview,
        test_revert_keeps_backups_when_restore_fails,
        test_discard_reports_partial_restore,
        test_restore_clears_pending_when_no_prior_uv_and_run_cancelled,
        test_save_uv_layer_cleans_partial_backup_on_set_failure,
    )
    for test in tests:
        try:
            detail = test()
            passed += 1
            print("CHECK %s PASS %s" % (test.__name__, detail or ""))
        except Exception:
            failed += 1
            traceback.print_exc()
    print("RISULTATO passati=%d falliti=%d totale=%d" % (
        passed, failed, len(tests)))
