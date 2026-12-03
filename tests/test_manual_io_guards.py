# -*- coding: utf-8 -*-
"""Guardie di manual_io.py: import fallito senza effetti collaterali (S3) ed
export rifiutato su una mesh senza facce (S17).

Nessun test lancia RizomUV: l'export usa `open_in_editor=False` e scrive solo
dentro %TEMP%.

  blender --background --factory-startup --python tests/test_manual_io_guards.py
"""
import importlib
import os
import sys
import traceback

import bpy

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
PACKAGE = os.path.basename(ROOT)
sys.path.insert(0, os.path.dirname(ROOT))

TEMP = os.environ.get("TEMP") or os.environ.get("TMP") or "."


def module(name):
    return importlib.import_module(PACKAGE + "." + name)


def _remove(obj):
    try:
        if obj is not None:
            bpy.data.objects.remove(obj, do_unlink=True)
    except Exception:  # noqa: BLE001 - pulizia non deve far fallire il controllo
        pass
    try:
        mesh = getattr(obj, "data", None)
        if mesh is not None and getattr(mesh, "users", 1) == 0:
            bpy.data.meshes.remove(mesh)
    except Exception:  # noqa: BLE001 - pulizia non deve far fallire il controllo
        pass


def _select_only(objs, active):
    """Seleziona esattamente `objs` e rende `active` l'oggetto attivo."""
    names = {obj.name for obj in objs}
    for other in bpy.context.view_layer.objects:
        try:
            other.select_set(other.name in names)
        except Exception:  # noqa: BLE001 - un oggetto nascosto non e' selezionabile
            pass
    bpy.context.view_layer.objects.active = active


def _state(obj):
    """Fotografia di quello che un import fallito non deve cambiare."""
    return {
        "selected": sorted(
            o.name for o in bpy.context.view_layer.objects if o.select_get()),
        "active": getattr(bpy.context.view_layer.objects.active, "name", None),
        "layers": [layer.name for layer in obj.data.uv_layers],
        "active_layer": getattr(obj.data.uv_layers.active, "name", None),
    }


def _uv_of(mesh, name):
    layer = mesh.uv_layers.get(name)
    if layer is None:
        return None
    return [(round(float(d.uv[0]), 6), round(float(d.uv[1]), 6)) for d in layer.data]


def _cube(name, size=2.0):
    bpy.ops.mesh.primitive_cube_add(size=size, location=(0.0, 0.0, 0.0))
    obj = bpy.context.object
    assert obj is not None and obj.type == "MESH", "Cubo di prova non creato"
    obj.name = name
    return obj


def _uv_layer(mesh, name):
    layer = mesh.uv_layers.new(name=name)
    assert layer is not None, "Impossibile creare il layer UV '%s'" % name
    return layer


def _empty_mesh_object(name, keep_vertices=False):
    """Mesh senza facce: il caso che S17 deve rifiutare."""
    mesh = bpy.data.meshes.new(name)
    if keep_vertices:
        mesh.from_pydata(
            [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)], [], [])
    obj = bpy.data.objects.new(name, mesh)
    bpy.context.scene.collection.objects.link(obj)
    assert len(obj.data.polygons) == 0, "la mesh di prova ha delle facce"
    return obj


def _temp_fbx(tag):
    return os.path.join(TEMP, "iuv_test_%s_%d.fbx" % (tag, os.getpid()))


def _call(callable_):
    """Esegue l'operatore; un report ERROR arriva qui come RuntimeError."""
    try:
        return callable_(), None
    except RuntimeError as exc:
        return None, str(exc)


def _export_source_fbx(tag="manual_io_source"):
    """Esporta un cubo con UV in %TEMP%, senza aprire RizomUV."""
    path = _temp_fbx(tag)
    try:
        if os.path.isfile(path):
            os.remove(path)
    except OSError:  # noqa: PERF203 - un file non rimovibile fara' fallire l'export
        pass

    obj = _cube("Sorgente", size=2.0)
    mesh = obj.data
    for existing in list(mesh.uv_layers):
        mesh.uv_layers.remove(existing)
    layer = _uv_layer(mesh, "SmartUV")
    # Tutto dentro la tile 0-1: cosi' il fit `fit_uv_layer_to_tile` non tocca
    # le coordinate e il confronto dopo l'import e' esatto.
    for index, data in enumerate(layer.data):
        data.uv = ((index % 4) * 0.2, (index // 4) * 0.2)
    _select_only([obj], obj)

    result = bpy.ops.intelligent_uv.export_fbx(
        filepath=path, open_in_editor=False, plan_seams=False)
    assert result == {"FINISHED"}, (
        "export del sorgente di prova non FINISHED: %r" % (result,))
    assert os.path.isfile(path), "l'export del sorgente non ha scritto %s" % path
    return obj, path


# ---------------------------------------------------------------------------
# S17 — export su mesh senza facce
# ---------------------------------------------------------------------------

def test_export_blocker_message():
    """S17: la funzione di guardia distingue mesh esportabile e mesh vuota."""
    io_mod = module("manual_io")

    assert hasattr(io_mod, "mesh_export_blocker"), (
        "manual_io non espone la guardia 'mesh_export_blocker'")
    blocker = io_mod.mesh_export_blocker

    obj = None
    empty = None
    verts_only = None
    try:
        obj = _cube("Pieno")
        problem = blocker(obj.data)
        assert problem == "", (
            "un cubo con 6 facce viene rifiutato dall'export: %r" % (problem,))

        empty = _empty_mesh_object("SenzaNiente")
        problem = blocker(empty.data)
        assert problem, (
            "una mesh con 0 vertici e 0 facce passa la guardia dell'export")

        verts_only = _empty_mesh_object("SoloVertici", keep_vertices=True)
        problem = blocker(verts_only.data)
        assert problem, (
            "una mesh con 3 vertici e 0 facce passa la guardia dell'export")

        return "guardia export: cubo accettato, mesh senza facce rifiutate"
    finally:
        for item in (obj, empty, verts_only):
            _remove(item)


def test_export_refuses_mesh_without_faces():
    """S17: FINISHED + "Exported" su una mesh senza facce apre l'editor a vuoto.

    Riordina `_esperimenti/operatori/probe_invalid.py` caso zero_faces.
    """
    addon = importlib.import_module(PACKAGE)
    addon.register()
    obj = None
    path = _temp_fbx("export_zero_faces")
    try:
        try:
            if os.path.isfile(path):
                os.remove(path)
        except OSError:  # noqa: PERF203 - se resta, il controllo lo vede
            pass

        obj = _empty_mesh_object("SoloVertici", keep_vertices=True)
        _select_only([obj], obj)

        result, error = _call(
            lambda: bpy.ops.intelligent_uv.export_fbx(
                filepath=path, open_in_editor=False))

        assert result != {"FINISHED"}, (
            "export FINISHED su una mesh con 0 facce: l'utente legge "
            "'Exported' e l'editor si apre su un file vuoto")
        assert error, (
            "l'export non riporta un ERROR sulla mesh senza facce: %r" % (result,))
        assert result is None or result == {"CANCELLED"}, (
            "export non rifiutato in modo pulito: %r" % (result,))
        assert not os.path.isfile(path), (
            "l'export ha scritto %s nonostante la mesh non abbia facce" % path)
        return "export su mesh senza facce: CANCELLED, nessun file"
    finally:
        _remove(obj)
        try:
            if os.path.isfile(path):
                os.remove(path)
        except OSError:
            pass
        try:
            addon.unregister()
        except Exception:  # noqa: BLE001 - unregister di pulizia
            pass


def test_export_refuses_mesh_without_vertices():
    """S17 (secondo caso della sonda: `zero_verts`)."""
    addon = importlib.import_module(PACKAGE)
    addon.register()
    obj = None
    path = _temp_fbx("export_zero_verts")
    try:
        try:
            if os.path.isfile(path):
                os.remove(path)
        except OSError:  # noqa: PERF203 - se resta, il controllo lo vede
            pass

        obj = _cube("CuboVuotato")
        obj.data.clear_geometry()
        assert len(obj.data.polygons) == 0, "clear_geometry non ha svuotato la mesh"
        _select_only([obj], obj)

        result, error = _call(
            lambda: bpy.ops.intelligent_uv.export_fbx(
                filepath=path, open_in_editor=False, plan_seams=False))

        assert result != {"FINISHED"}, (
            "export FINISHED su una mesh svuotata: %r" % (result,))
        assert error, (
            "l'export non riporta un ERROR sulla mesh svuotata: %r" % (result,))
        assert result is None or result == {"CANCELLED"}, (
            "export non rifiutato in modo pulito: %r" % (result,))
        assert not os.path.isfile(path), (
            "l'export ha scritto %s nonostante la mesh sia vuota" % path)
        return "export su mesh svuotata: CANCELLED, nessun file"
    finally:
        _remove(obj)
        try:
            if os.path.isfile(path):
                os.remove(path)
        except OSError:
            pass
        try:
            addon.unregister()
        except Exception:  # noqa: BLE001 - unregister di pulizia
            pass


# ---------------------------------------------------------------------------
# S3 — import fallito senza effetti collaterali su UV e selezione
# ---------------------------------------------------------------------------

def _import_failure_setup(target_size, target_layers):
    """Tre oggetti, selezione ampia, bersaglio con la sua topologia."""
    altro = _cube("Altro", size=1.0)
    target = _cube("Bersaglio", size=target_size)
    for layer in list(target.data.uv_layers):
        target.data.uv_layers.remove(layer)
    for name in target_layers:
        layer = _uv_layer(target.data, name)
        for index, data in enumerate(layer.data):
            data.uv = (0.5, 0.5)
    target.data.update()
    return altro, target


def test_import_failure_adds_no_uv_layer():
    """S3: un import fallito non deve creare il layer di destinazione.

    Riproduce `_esperimenti/operatori/probe_import_side.py`: il messaggio dice
    "the original UVs were left untouched" ma la mesh guadagna `SmartUV`.
    """
    addon = importlib.import_module(PACKAGE)
    addon.register()
    source = None
    altro = None
    target = None
    path = ""
    try:
        source, path = _export_source_fbx("import_no_layer")
        altro, target = _import_failure_setup(10.0, [])

        _select_only([altro, target, source], target)
        before = _state(target)
        assert before["layers"] == [], (
            "il bersaglio di prova ha gia' dei layer UV: %r" % (before["layers"],))
        assert before["selected"] == ["Altro", "Bersaglio", "Sorgente"], (
            "selezione di partenza inattesa: %r" % (before["selected"],))

        result, error = _call(lambda: bpy.ops.intelligent_uv.import_fbx(filepath=path))
        after = _state(target)

        assert error is not None, (
            "l'import con topology diversa non ha riportato l'errore: %r"
            % (result,))
        assert "left untouched" in error, (
            "messaggio di errore inatteso: %r" % (error,))
        assert result is None or result == {"CANCELLED"}, (
            "import fallito non rifiutato in modo pulito: %r" % (result,))
        assert after["layers"] == before["layers"], (
            "un import fallito ha aggiunto layer UV: %r -> %r"
            % (before["layers"], after["layers"]))
        assert after["selected"] == before["selected"], (
            "un import fallito ha cambiato la selezione: %r -> %r"
            % (before["selected"], after["selected"]))
        assert after["active"] == before["active"], (
            "un import fallito ha cambiato l'oggetto attivo: %r -> %r"
            % (before["active"], after["active"]))
        return "import fallito: nessun layer nuovo, selezione e attivo intatti"
    finally:
        for item in (source, altro, target):
            _remove(item)
        try:
            if path and os.path.isfile(path):
                os.remove(path)
        except OSError:
            pass
        try:
            addon.unregister()
        except Exception:  # noqa: BLE001 - unregister di pulizia
            pass


def test_import_failure_keeps_previous_uvs():
    """S3: la copia `<nome>_backup` e le UV preesistenti non devono restare.

    Se il layer di destinazione esiste gia', l'import fallito non deve
    lasciare dietro ne' il layer creato ne' la copia di sicurezza, e le UV
    originali devono essere identiche.
    """
    addon = importlib.import_module(PACKAGE)
    addon.register()
    source = None
    altro = None
    target = None
    path = ""
    try:
        source, path = _export_source_fbx("import_keep_uvs")
        altro, target = _import_failure_setup(10.0, ["SmartUV"])

        original = _uv_of(target.data, "SmartUV")
        assert original, "il bersaglio non ha UV da proteggere"

        _select_only([altro, target, source], target)
        before = _state(target)

        result, error = _call(lambda: bpy.ops.intelligent_uv.import_fbx(filepath=path))
        after = _state(target)

        assert error is not None, (
            "l'import con topology diversa non ha riportato l'errore: %r"
            % (result,))
        assert "left untouched" in error, (
            "messaggio di errore inatteso: %r" % (error,))
        assert result is None or result == {"CANCELLED"}, (
            "import fallito non rifiutato in modo pulito: %r" % (result,))
        assert after["layers"] == before["layers"], (
            "un import fallito ha lasciato layer nuovi (copia di sicurezza "
            "compresa): %r -> %r" % (before["layers"], after["layers"]))
        assert _uv_of(target.data, "SmartUV") == original, (
            "un import fallito ha modificato le UV preesistenti")
        assert after["selected"] == before["selected"], (
            "un import fallito ha cambiato la selezione: %r -> %r"
            % (before["selected"], after["selected"]))
        assert after["active"] == before["active"], (
            "un import fallito ha cambiato l'oggetto attivo: %r -> %r"
            % (before["active"], after["active"]))
        return "import fallito: UV originali intatte, nessun layer residuo"
    finally:
        for item in (source, altro, target):
            _remove(item)
        try:
            if path and os.path.isfile(path):
                os.remove(path)
        except OSError:
            pass
        try:
            addon.unregister()
        except Exception:  # noqa: BLE001 - unregister di pulizia
            pass


def test_import_success_still_writes_uvs():
    """Controllo di non-regressione: sullo stesso oggetto l'import riesce.

    Serve a dimostrare che il rifiuto dei due test precedenti viene dalla
    topologia diversa, non da un import rotto in partenza.
    """
    addon = importlib.import_module(PACKAGE)
    addon.register()
    source = None
    target = None
    path = ""
    try:
        source, path = _export_source_fbx("import_success")
        original = _uv_of(source.data, "SmartUV")
        assert original, "il sorgente non ha UV da esportare"

        bpy.ops.mesh.primitive_cube_add(size=2.0, location=(0.0, 0.0, 0.0))
        target = bpy.context.object
        target.name = "Bersaglio"
        for layer in list(target.data.uv_layers):
            target.data.uv_layers.remove(layer)
        _select_only([target], target)

        result = bpy.ops.intelligent_uv.import_fbx(filepath=path)
        assert result == {"FINISHED"}, (
            "import sullo stesso oggetto non FINISHED: %r" % (result,))

        imported = _uv_of(target.data, "SmartUV")
        assert imported is not None, "l'import non ha scritto il layer 'SmartUV'"

        def bounds(coords):
            us = [c[0] for c in coords]
            vs = [c[1] for c in coords]
            return (min(us), max(us), min(vs), max(vs))

        before_bounds = bounds(original)
        after_bounds = bounds(imported)
        assert len(imported) == len(original), (
            "l'import ha scritto %d UV invece di %d"
            % (len(imported), len(original)))
        for got, want in zip(after_bounds, before_bounds):
            assert abs(got - want) < 1e-4, (
                "l'import non ha copiato il layout: %r vs %r (%r su %r)"
                % (after_bounds, before_bounds, imported, original))
        return "import valido: %d UV copiate, bounds %r" % (
            len(imported), after_bounds)
    finally:
        for item in (source, target):
            _remove(item)
        try:
            if path and os.path.isfile(path):
                os.remove(path)
        except OSError:
            pass
        try:
            addon.unregister()
        except Exception:  # noqa: BLE001 - unregister di pulizia
            pass


def test_import_last_failure_has_no_side_effects():
    """S3 (secondo punto di chiamata): anche Import Last deve lasciare tutto.

    Il percorso e' lo stesso di Import FBX ma senza dialogo; il file lo sceglie
    `last_import_candidate` dal percorso ricordato dall'export.
    """
    addon = importlib.import_module(PACKAGE)
    addon.register()
    source = None
    altro = None
    target = None
    path = ""
    try:
        source, path = _export_source_fbx("import_last")
        altro, target = _import_failure_setup(10.0, ["SmartUV"])

        original = _uv_of(target.data, "SmartUV")
        _select_only([altro, target, source], target)
        before = _state(target)

        result, error = _call(lambda: bpy.ops.intelligent_uv.import_last())
        after = _state(target)

        assert error is not None, (
            "import_last con topology diversa non ha riportato l'errore: %r"
            % (result,))
        assert result is None or result == {"CANCELLED"}, (
            "import_last fallito non rifiutato in modo pulito: %r" % (result,))
        assert after["layers"] == before["layers"], (
            "import_last fallito ha lasciato layer nuovi: %r -> %r"
            % (before["layers"], after["layers"]))
        assert _uv_of(target.data, "SmartUV") == original, (
            "import_last fallito ha modificato le UV preesistenti")
        assert after["selected"] == before["selected"], (
            "import_last fallito ha cambiato la selezione: %r -> %r"
            % (before["selected"], after["selected"]))
        assert after["active"] == before["active"], (
            "import_last fallito ha cambiato l'oggetto attivo: %r -> %r"
            % (before["active"], after["active"]))
        return "import_last fallito: UV intatte, selezione e attivo ripristinati"
    finally:
        for item in (source, altro, target):
            _remove(item)
        try:
            if path and os.path.isfile(path):
                os.remove(path)
        except OSError:
            pass
        try:
            addon.unregister()
        except Exception:  # noqa: BLE001 - unregister di pulizia
            pass


if __name__ == "__main__":
    passed = 0
    failed = 0
    tests = (
        test_export_blocker_message,
        test_export_refuses_mesh_without_faces,
        test_export_refuses_mesh_without_vertices,
        test_import_failure_adds_no_uv_layer,
        test_import_failure_keeps_previous_uvs,
        test_import_last_failure_has_no_side_effects,
        test_import_success_still_writes_uvs,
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
