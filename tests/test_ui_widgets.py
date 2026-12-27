# -*- coding: utf-8 -*-
"""Contratto UI: ogni proprieta' che l'addon consuma ha un campo in ui.py.

S18/S19 sono nati cosi': `distortion_relief_cuts` e `straighten_quad_strips`
cambiano le UV in `operators/native.py`, `rizomuv_args` cambia la riga di
comando in `rizomuv_bridge.py`, ma nessuno dei tre compariva in `ui.py`, quindi
restavano sempre al loro default e l'utente non poteva ne' vederli ne'
spegnerli. Un inventario statico (AST, nessun Blender) impedisce che il buco si
riapra quando si aggiunge una proprieta' nuova.

Lo stile e' quello della sonda `_esperimenti/zona_config_ui/probe_c_ui_ast.py`,
ma qui l'elenco di cio' che resta scoperto e' scritto a mano: se qualcuno
aggiunge una proprieta' senza widget il test nomina il colpevole, e se qualcuno
aggiunge un'esenzione la deve motivare in `KNOWN_WITHOUT_WIDGET`.
"""

import ast
import io
import os
import re
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROPERTIES_PATH = os.path.join(ROOT, 'properties.py')
UI_PATH = os.path.join(ROOT, 'ui.py')
OPERATORS_DIR = os.path.join(ROOT, 'operators')

# Chiamate che disegnano un campo: il secondo argomento posizionale e' il nome
# della proprieta' di settings.
DRAW_CALLS = ('prop', 'prop_enum', 'prop_search', 'props_enum',
              'prop_menu_enum', 'operator_menu_enum')

# Proprieta' che restano senza widget, una per una e con il motivo. Nessuna di
# queste e' letta da operators/: sono stato persistito o etichette di sola
# visualizzazione, e un campo nella sidebar non avrebbe senso.
KNOWN_WITHOUT_WIDGET = {
    'last_export_path': (
        'percorso scritto da manual_io.py dopo export/import e riproposto dal '
        "file browser: lo imposta l'operatore, non l'utente dal pannello"),
    'active_preset_name': (
        "etichetta 'Display only' letta solo da ui.py per il menu del preset"),
}

# Proprieta' puramente diagnostiche: lette da operators/ per riempire un report
# e incapaci di cambiare il risultato. Oggi nessuna resta senza widget
# (mark_bevel_debug, dry_run, report_distortion e check_overlaps ce l'hanno),
# quindi l'elenco e' vuoto: un'esenzione futura si dichiara qui col motivo.
DIAGNOSTIC_ONLY_WITHOUT_WIDGET = {}


def _read(path):
    with io.open(path, 'r', encoding='utf-8') as handle:
        return handle.read()


def declared_properties():
    """Nomi dei settings dichiarati in properties.py -> file:riga."""
    tree = ast.parse(_read(PROPERTIES_PATH))
    declared = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.AnnAssign):
            continue
        target = node.target
        if isinstance(target, ast.Name):
            declared[target.id] = 'properties.py:{0}'.format(node.lineno)
    return declared


def drawn_widgets():
    """Proprieta' disegnate da ui.py -> elenco di righe."""
    tree = ast.parse(_read(UI_PATH))
    drawn = {}
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        attr = getattr(node.func, 'attr', None)
        if attr == 'template_list':
            kw = {k.arg: k.value for k in node.keywords if k.arg}
            prop_node = node.args[3] if len(node.args) > 3 else kw.get('propname')
            active_node = node.args[5] if len(node.args) > 5 else kw.get('active_propname')
            for arg_node in (prop_node, active_node):
                if isinstance(arg_node, ast.Constant) and isinstance(arg_node.value, str):
                    drawn.setdefault(arg_node.value, []).append(node.lineno)
            continue
        if attr not in DRAW_CALLS:
            continue
        if len(node.args) < 2:
            continue
        second = node.args[1]
        if isinstance(second, ast.Constant) and isinstance(second.value, str):
            drawn.setdefault(second.value, []).append(node.lineno)
    return drawn


def consumed_by_operators(names):
    """Sottoinsieme di `names` che operators/ legge davvero.

    Due forme, le sole usate nel progetto: `settings.<nome>` e la lettura per
    stringa `getattr(settings, "<nome>")`.
    """
    source = []
    for filename in sorted(os.listdir(OPERATORS_DIR)):
        if not filename.endswith('.py'):
            continue
        source.append(_read(os.path.join(OPERATORS_DIR, filename)))
    blob = '\n'.join(source)

    consumed = {}
    for name in names:
        pattern = r'(?:\bsettings\.{0}\b|["\']{0}["\'])'.format(re.escape(name))
        match = re.search(pattern, blob)
        if match:
            consumed[name] = True
    return consumed


def test_every_declared_property_has_a_widget():
    """Le proprieta' senza campo in ui.py sono esattamente quelle dichiarate."""
    declared = declared_properties()
    drawn = drawn_widgets()

    missing = sorted(name for name in declared if name not in drawn)
    allowed = set(KNOWN_WITHOUT_WIDGET) | set(DIAGNOSTIC_ONLY_WITHOUT_WIDGET)

    assert set(missing) == allowed, (
        'proprieta\u2019 senza widget in ui.py diverse dall\u2019elenco '
        'dichiarato: non_previste={0} previste_ma_ora_disegnate={1}'.format(
            sorted(set(missing) - allowed),
            sorted(allowed - set(missing))))


def test_operator_consumed_properties_have_a_widget():
    """Cio' che operators/ legge deve essere visibile e spegnibile (S18/S19)."""
    declared = declared_properties()
    drawn = drawn_widgets()
    consumed = consumed_by_operators(declared)

    unexposed = sorted(
        name for name in consumed
        if name not in drawn and name not in DIAGNOSTIC_ONLY_WITHOUT_WIDGET)

    assert not unexposed, (
        'proprieta\u2019 lette da operators/ senza alcun prop(...) in ui.py: '
        '{0}'.format(['{0} ({1})'.format(name, declared[name])
                      for name in unexposed]))


def test_no_widget_draws_undeclared_property():
    """Un prop(...) con un nome inesistente e' un campo che non fa nulla."""
    declared = declared_properties()
    drawn = drawn_widgets()

    orphan = sorted(name for name in drawn if name not in declared)

    assert not orphan, (
        'ui.py disegna proprieta\u2019 non dichiarate in properties.py: '
        '{0}'.format(['{0} (ui.py:{1})'.format(
            name, ','.join(str(line) for line in drawn[name]))
            for name in orphan]))


def test_exemptions_are_declared_and_justified():
    """Ogni esenzione esiste, ha un motivo scritto e non e' letta da operators/."""
    declared = declared_properties()
    drawn = drawn_widgets()
    consumed = consumed_by_operators(declared)

    unknown = sorted(name for name in KNOWN_WITHOUT_WIDGET
                     if name not in declared)
    assert not unknown, (
        'esenzioni che nominano proprieta\u2019 inesistenti: {0}'.format(
            unknown))

    for name, reason in sorted(KNOWN_WITHOUT_WIDGET.items()):
        assert str(reason).strip(), (
            "l\u2019esenzione '{0}' non dice perche\u2019 resta senza "
            'widget'.format(name))
        assert name not in consumed, (
            "'{0}' e\u2019 esente dal widget ma operators/ la legge: "
            'un\u2019impostazione che cambia il risultato deve avere un '
            'campo'.format(name))

    stale = sorted(name for name in DIAGNOSTIC_ONLY_WITHOUT_WIDGET
                   if name not in declared or name not in consumed)
    assert not stale, (
        'esenzioni diagnostiche che non sono piu\u2019 proprieta\u2019 lette '
        'da operators/: {0}'.format(stale))

    for name, reason in sorted(DIAGNOSTIC_ONLY_WITHOUT_WIDGET.items()):
        assert str(reason).strip(), (
            "l\u2019esenzione diagnostica '{0}' non dice perche\u2019 resta "
            'senza widget'.format(name))

    unused_exemption = sorted(name for name in drawn
                              if name in KNOWN_WITHOUT_WIDGET
                              or name in DIAGNOSTIC_ONLY_WITHOUT_WIDGET)
    assert not unused_exemption, (
        'proprieta\u2019 esenti che ora hanno un widget: togliere '
        'l\u2019esenzione, e\u2019 scaduta: {0}'.format(unused_exemption))


TESTS = (
    test_every_declared_property_has_a_widget,
    test_operator_consumed_properties_have_a_widget,
    test_no_widget_draws_undeclared_property,
    test_exemptions_are_declared_and_justified,
)


if __name__ == '__main__':
    passed = failed = 0
    for test in TESTS:
        try:
            test()
            passed += 1
        except Exception:
            failed += 1
            traceback.print_exc()
    print('RISULTATO passati={} falliti={} totale={}'.format(
        passed, failed, len(TESTS)))
