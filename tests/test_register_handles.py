# -*- coding: utf-8 -*-
"""S1 — ciclo di vita semplificato di register()/unregister().

Dalla versione 0.40.1 un secondo `register()` senza un `unregister()` intermezzo
non e' piu' ammesso: solleva `ValueError` in modo pulito invece di liberare e
ricreare il `PointerProperty` della scena (che in passato lasciava handle
dangling e poteva finire in `EXCEPTION_ACCESS_VIOLATION`). Il ciclo supportato
e' `unregister()` seguito da `register()`, con l'handle ri-acquistato dalla
scena. Questi controlli verificano che il ciclo funzioni e che il doppio
register venga rifiutato senza corrompere lo stato.

Uso:
    blender --factory-startup --background --python tests/test_register_handles.py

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

# Proprieta' usata nel ciclo unregister()/register().
PROP = "curvature_threshold"
VALUE = 33.0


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


def scene_settings():
    """Il PropertyGroup della scena, o solleva se il puntatore non c'e'."""
    if not hasattr(bpy.types.Scene, "intelligent_uv_settings"):
        raise AttributeError("Scene.intelligent_uv_settings assente")
    settings = bpy.context.scene.intelligent_uv_settings
    if settings is None:
        raise ValueError("il puntatore sulla scena e' vuoto")
    return settings


def pointer_type():
    """Nome RNA del tipo su cui punta Scene.intelligent_uv_settings."""
    return bpy.types.Scene.bl_rna.properties["intelligent_uv_settings"].fixed_type.identifier


# --- controlli -----------------------------------------------------------------

def do_import():
    importlib.invalidate_caches()
    STATE["mod"] = importlib.import_module(PACKAGE)
    return "versione {0}".format(
        ".".join(str(n) for n in STATE["mod"].bl_info["version"]))


def do_second_register_raises_cleanly():
    """Un secondo register() senza unregister() solleva ValueError in modo pulito."""
    mod = package()
    mod.register()
    try:
        try:
            mod.register()
        except ValueError:
            pass
        else:
            raise AssertionError(
                "il secondo register() senza unregister() non ha sollevato ValueError")
        # L'addon resta registrato in modo pulito dopo il rifiuto.
        settings = scene_settings()
        if not hasattr(mod.CLASSES[0], "bl_rna"):
            raise AttributeError("PropertyGroup non registrato dopo il rifiuto")
        return "secondo register() rifiutato con ValueError, stato pulito"
    finally:
        try:
            mod.unregister()
        except Exception:  # noqa: BLE001 - la pulizia non deve mascherare l'esito
            pass


def do_register_dopo_unregister():
    """Il ciclo unregister()/register() resta funzionante e leggibile."""
    mod = package()
    mod.register()
    try:
        scene_settings().curvature_threshold = VALUE
        mod.unregister()
        mod.register()
        value = scene_settings().curvature_threshold
        if abs(value - VALUE) > 1e-6:
            raise ValueError("valore perso nel ciclo: {0}".format(value))
        if not hasattr(mod.CLASSES[0], "bl_rna"):
            raise AttributeError("PropertyGroup non registrato dopo il ciclo")
        return "valore {0} conservato attraverso unregister()/register()".format(value)
    finally:
        try:
            mod.unregister()
        except Exception:  # noqa: BLE001 - la pulizia non deve mascherare l'esito
            pass


check("import", do_import)
check("register_dopo_unregister", do_register_dopo_unregister)
check("secondo_register_solleva", do_second_register_raises_cleanly)

print("HANDLES addon={0} blender={1}".format(PACKAGE, bpy.app.version_string))
for name, passed, detail in RESULTS:
    print("CHECK {0} {1} {2}".format(name, "PASS" if passed else "FAIL", detail))

passed = sum(1 for _, ok, _ in RESULTS if ok)
failed = len(RESULTS) - passed
print("RISULTATO passati={0} falliti={1} totale={2}".format(passed, failed, len(RESULTS)))
