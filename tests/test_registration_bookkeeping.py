# -*- coding: utf-8 -*-
"""S27 — `unregister()` deve svuotare `_registered_classes`.

Con la lista piena il `register()` successivo prova a derigistrare 18 classi che
non esistono piu': 18 `unregister_class` che sollevano e vengono ingoiati da
`_unregister_class_safe`. Misurato da
`_esperimenti/operatori/probe_lifecycle2.py`: `[3-unregister] classi_tracciate=18`
e `[8-unregister-finale] ... tracciate=18`.

Uso:
    blender --factory-startup --background --python tests/test_registration_bookkeeping.py

Ultima riga dell'output: RISULTATO passati=X falliti=Y totale=N
"""

import importlib
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PACKAGE = os.path.basename(ROOT)
sys.path.insert(0, os.path.dirname(ROOT))

import bpy  # noqa: E402  (deve venire dopo la preparazione di sys.path)

RESULTS = []
STATE = {}


def check(name, fn):
    """Esegue un controllo e registra l'esito senza interrompere gli altri."""
    try:
        detail = fn()
    except Exception as exc:  # noqa: BLE001 - l'esito va riportato, non propagato
        RESULTS.append((name, False, "{0}: {1}".format(type(exc).__name__, exc)))
    else:
        RESULTS.append((name, True, detail or ""))


def package():
    mod = STATE.get("mod")
    if mod is None:
        raise RuntimeError("package non importato")
    return mod


def tracked():
    return list(package()._registered_classes)


def cleanup():
    try:
        package().unregister()
    except Exception:  # noqa: BLE001 - la pulizia non deve mascherare l'esito
        pass


# --- controlli -----------------------------------------------------------------

def do_import():
    importlib.invalidate_caches()
    STATE["mod"] = importlib.import_module(PACKAGE)
    return "versione {0}".format(
        ".".join(str(n) for n in STATE["mod"].bl_info["version"]))


def do_register_traccia_tutto():
    """Dopo register() la lista contiene esattamente le classi del package."""
    mod = package()
    mod.register()
    try:
        if tracked() != list(mod.CLASSES):
            raise AssertionError(
                "tracciate {0} classi su {1}: {2}".format(
                    len(tracked()), len(mod.CLASSES),
                    [c.__name__ for c in mod.CLASSES if c not in tracked()]))
        return "{0} classi tracciate".format(len(tracked()))
    finally:
        cleanup()


def do_unregister_svuota():
    """Dopo unregister() non resta nessuna classe da derigistrare."""
    mod = package()
    mod.register()
    mod.unregister()
    left = tracked()
    if left:
        raise AssertionError(
            "unregister() ha lasciato {0} classi tracciate: {1}".format(
                len(left), [c.__name__ for c in left][:3]))
    return "_registered_classes vuota dopo unregister()"


def do_ciclo_completo():
    """register/unregister/register: nessun residuo, addon di nuovo usabile."""
    mod = package()
    mod.register()
    try:
        if len(tracked()) != len(mod.CLASSES):
            raise AssertionError("primo register: tracciate {0}".format(len(tracked())))
        mod.unregister()
        if tracked():
            raise AssertionError(
                "classi rimaste dopo il primo unregister(): {0}".format(len(tracked())))
        mod.register()
        if len(tracked()) != len(mod.CLASSES):
            raise AssertionError(
                "secondo register: tracciate {0} su {1}".format(
                    len(tracked()), len(mod.CLASSES)))
        if not hasattr(bpy.types.Scene, "intelligent_uv_settings"):
            raise AttributeError("puntatore assente dopo il secondo register()")
        settings = bpy.context.scene.intelligent_uv_settings
        if settings is None:
            raise ValueError("puntatore vuoto dopo il secondo register()")
        settings.curvature_threshold = 33.0
        if abs(settings.curvature_threshold - 33.0) > 1e-6:
            raise ValueError("settings non leggibile dopo il ciclo")
        bpy.ops.intelligent_uv.check.get_rna_type()
        return "ciclo pulito, {0} classi, operatore check raggiungibile".format(
            len(tracked()))
    finally:
        cleanup()


check("import", do_import)
check("register_traccia_tutto", do_register_traccia_tutto)
check("unregister_svuota", do_unregister_svuota)
check("ciclo_completo", do_ciclo_completo)

print("BOOKKEEPING addon={0} blender={1}".format(PACKAGE, bpy.app.version_string))
for name, passed, detail in RESULTS:
    print("CHECK {0} {1} {2}".format(name, "PASS" if passed else "FAIL", detail))

passed = sum(1 for _, ok, _ in RESULTS if ok)
failed = len(RESULTS) - passed
print("RISULTATO passati={0} falliti={1} totale={2}".format(passed, failed, len(RESULTS)))
