# -*- coding: utf-8 -*-
"""S1 — un secondo `register()` non deve liberare il PropertyGroup della scena.

Il batch modale tiene un handle `scene.intelligent_uv_settings` fra i tick del
timer. Se `register()` cancella il `PointerProperty` e lo ricrea, l'RNA di
quella istanza viene liberato e il tick successivo legge memoria liberata:
Blender muore con `EXCEPTION_ACCESS_VIOLATION` (riprodotto da
`_esperimenti/operatori/probe_dangling.py -- reg`, exit 11, contro exit 0 con
`-- noreg`). Misurato in `_esperimenti/operatori/probe_pointer_keep.py`: basta
non derigistrare il PropertyGroup perche' l'handle sopravviva.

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

# Proprieta' scritta prima del secondo register() e riletta dall'handle vecchio.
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


def do_handle_sopravvive():
    """Handle preso prima del secondo register(): rileggibile, stessa istanza.

    Senza il fix questo controllo non riporta FAIL: il processo muore con
    EXCEPTION_ACCESS_VIOLATION alla riga che legge `settings.curvature_threshold`.
    """
    mod = package()
    mod.register()
    try:
        settings = scene_settings()          # handle preso ORA, prima del register
        settings.curvature_threshold = VALUE
        pointer = settings.as_pointer()

        mod.register()                       # secondo register() nella stessa sessione

        # 1. l'handle preso prima e' ancora memoria viva e conserva il valore
        value = settings.curvature_threshold
        if abs(value - VALUE) > 1e-6:
            raise ValueError(
                "l'handle preso prima del secondo register() legge {0}, atteso {1}"
                .format(value, VALUE))

        # 2. il secondo register() non ha lasciato una seconda istanza diversa
        fresh = scene_settings()
        if fresh.as_pointer() != pointer:
            raise ValueError(
                "la scena punta a un'altra istanza dopo il secondo register(): "
                "{0} != {1}".format(fresh.as_pointer(), pointer))

        # 3. il puntatore mira ancora al PropertyGroup di questo package
        if pointer_type() != mod.IntelligentUVProperties.__name__:
            raise ValueError(
                "il puntatore non mira piu' al PropertyGroup: {0}".format(pointer_type()))
        return "handle {0} vivo, valore {1}, istanza unica".format(pointer, value)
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
check("handle_sopravvive_al_secondo_register", do_handle_sopravvive)
check("register_dopo_unregister", do_register_dopo_unregister)

print("HANDLES addon={0} blender={1}".format(PACKAGE, bpy.app.version_string))
for name, passed, detail in RESULTS:
    print("CHECK {0} {1} {2}".format(name, "PASS" if passed else "FAIL", detail))

passed = sum(1 for _, ok, _ in RESULTS if ok)
failed = len(RESULTS) - passed
print("RISULTATO passati={0} falliti={1} totale={2}".format(passed, failed, len(RESULTS)))
