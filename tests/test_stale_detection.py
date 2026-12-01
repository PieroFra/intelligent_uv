# -*- coding: utf-8 -*-
"""S16 — il rilevamento "un'altra copia dell'addon e' caricata" deve scattare.

`register()` cercava le classi rimaste in `bpy.types` sotto il loro `bl_idname`,
ma Blender le registra sotto l'identificatore RNA (`INTELLIGENT_UV_OT_run` per
`intelligent_uv.run`), e i PropertyGroup non compaiono affatto: la condizione
era sempre falsa e l'avviso di riavvio non usciva mai
(`_esperimenti/operatori/probe_typenames.py`, `probe_stale.py`).

Uso:
    blender --factory-startup --background --python tests/test_stale_detection.py

Ultima riga dell'output: RISULTATO passati=X falliti=Y totale=N
"""

import contextlib
import importlib
import importlib.util
import io
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PACKAGE = os.path.basename(ROOT)
sys.path.insert(0, os.path.dirname(ROOT))

import bpy  # noqa: E402  (deve venire dopo la preparazione di sys.path)

RESULTS = []
STATE = {}

# Nome sotto cui viene caricata la seconda copia del package, come in
# _esperimenti/operatori/probe_stale.py.
COPY = PACKAGE + "_copia"
WARNING = "An earlier version was still loaded"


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


def register_output(mod):
    """register() con lo stdout catturato: l'avviso e' un print, non un return."""
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        mod.register()
    return buffer.getvalue()


def load_second_copy():
    """Carica un secondo oggetto modulo dallo stesso `__init__.py`.

    Stessa tecnica della sonda: il file e' lo stesso, l'oggetto modulo (e quindi
    il nome in sys.modules) e' diverso. Non viene registrato: qui interessa solo
    che il rilevamento lo veda.
    """
    spec = importlib.util.spec_from_file_location(
        COPY, os.path.join(ROOT, "__init__.py"),
        submodule_search_locations=[ROOT],
    )
    copy = importlib.util.module_from_spec(spec)
    sys.modules[COPY] = copy
    spec.loader.exec_module(copy)
    STATE["copy"] = copy
    return copy


def unload_second_copy():
    for name in [n for n in sys.modules if n == COPY or n.startswith(COPY + ".")]:
        del sys.modules[name]
    STATE.pop("copy", None)


# --- controlli -----------------------------------------------------------------

def do_import():
    importlib.invalidate_caches()
    STATE["mod"] = importlib.import_module(PACKAGE)
    return "versione {0}".format(
        ".".join(str(n) for n in STATE["mod"].bl_info["version"]))


def do_copia_unica_nessun_avviso():
    """Con una sola copia caricata non deve uscire nessun avviso."""
    mod = package()
    output = register_output(mod)
    if WARNING in output:
        raise AssertionError(
            "avviso di doppia copia con una sola copia caricata: {0!r}".format(output))
    return "nessun avviso, {0} righe di output".format(len(output.splitlines()))


def do_seconda_copia_rilevata():
    """Con due copie caricate l'avviso esce e `_stale_load()` dice True."""
    mod = package()
    load_second_copy()
    output = register_output(mod)
    if WARNING not in output:
        raise AssertionError(
            "due copie di {0} caricate ma register() non ha avvisato "
            "(output={1!r})".format(PACKAGE, output))
    if mod._stale_load() is not True:
        raise AssertionError(
            "due copie caricate ma _stale_load() e' {0!r}".format(mod._stale_load()))
    return "avviso emesso e _stale_load() True con {0} in sys.modules".format(COPY)


def do_copia_unica_dopo_pulizia():
    """Tornati a una copia sola il rilevamento non resta acceso."""
    mod = package()
    unload_second_copy()
    if mod._stale_load() is not False:
        raise AssertionError(
            "seconda copia rimossa ma _stale_load() e' {0!r}".format(mod._stale_load()))
    return "_stale_load() False dopo la rimozione di {0}".format(COPY)


check("import", do_import)
check("copia_unica_nessun_avviso", do_copia_unica_nessun_avviso)
check("seconda_copia_rilevata", do_seconda_copia_rilevata)
check("copia_unica_dopo_pulizia", do_copia_unica_dopo_pulizia)

try:
    package().unregister()
except Exception:  # noqa: BLE001 - la pulizia non deve mascherare l'esito
    pass

print("STALE addon={0} blender={1}".format(PACKAGE, bpy.app.version_string))
for name, passed, detail in RESULTS:
    print("CHECK {0} {1} {2}".format(name, "PASS" if passed else "FAIL", detail))

passed = sum(1 for _, ok, _ in RESULTS if ok)
failed = len(RESULTS) - passed
print("RISULTATO passati={0} falliti={1} totale={2}".format(passed, failed, len(RESULTS)))
