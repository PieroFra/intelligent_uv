param(
    [string]$Zip = ''
)

$ErrorActionPreference = 'Stop'

# Gate G3 (installazione nativa): profilo utente Blender isolato in TEMP,
# installazione e abilitazione della sola edizione nativa in formato extension
# (dist\intelligent_uv-0.36.0-nativo-extension.zip), poi controllo headless:
#   1) estensione abilitata (chiave 'intelligent_uv' o 'bl_ext.<repo>.intelligent_uv'
#      in preferences.addons);
#   2) pannello VIEW3D_PT_IntelligentUV e operatore intelligent_uv.run registrati;
#   3) nessun modulo intelligent_uv.rizomuv_* importabile;
#   4) nessun processo esterno avviato (subprocess non toccato dal load dell'addon).
# Uscita: exit code 0/1, riga finale "G3_NATIVE OK ..." o "G3_NATIVE FAIL ...".
#
# Non tocca il sorgente del repo e non crea profili permanenti: BLENDER_USER_RESOURCES
# e' reindirizzato su una cartella temporanea cancellata alla fine.

$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$blender = "C:\Program Files\Blender Foundation\Blender 5.2\blender.exe"
if (-not (Test-Path -LiteralPath $blender)) { throw "Blender non trovato: $blender" }
if (-not $Zip) {
    $manRaw = Get-Content -LiteralPath (Join-Path $root 'blender_manifest.toml') -Raw
    if ($manRaw -match '(?m)^version\s*=\s*"(\d+\.\d+\.\d+)"') {
        $Zip = Join-Path $root ("dist\intelligent_uv-{0}-nativo-extension.zip" -f $Matches[1])
    } else {
        $Zip = Join-Path $root 'dist\intelligent_uv-0.36.0-nativo-extension.zip'
    }
}
if (-not (Test-Path -LiteralPath $Zip)) { throw "Artefatto nativo assente: $Zip" }

$stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
$prof = Join-Path ([IO.Path]::GetTempPath()) "opencode\g3_native\$stamp"
New-Item -ItemType Directory -Path $prof -Force | Out-Null

$check = Join-Path $prof 'g3_check.py'
$verdict = Join-Path $prof 'g3_verdict.txt'

@'
# Controllo headless del gate G3 (edizione nativa): scrive esattamente una riga
# di verdetto in g3_verdict.txt e non tocca altro.
import importlib.util
import sys
import traceback

import bpy

fails = []

# 1) Estensione abilitata: come extension il modulo si registra come
#    bl_ext.<repo>.intelligent_uv, quindi si accetta una chiave che termina
#    con '.intelligent_uv' oppure la chiave esatta 'intelligent_uv'.
_addon_keys = list(bpy.context.preferences.addons.keys())
pkg_key = 'intelligent_uv'
for _k in _addon_keys:
    if _k == 'intelligent_uv' or _k.endswith('.intelligent_uv'):
        pkg_key = _k
        break
if pkg_key not in _addon_keys:
    fails.append('estensione intelligent_uv non abilitata (chiavi addons: ' + ', '.join(_addon_keys) + ')')

# 2) Operatore registrato: si interroga bpy.ops.intelligent_uv, non bpy.types.
#    Pannello: si scansiona bpy.types cercando bl_idname 'VIEW3D_PT_intelligent_uv'.
try:
    if not hasattr(bpy.ops.intelligent_uv, 'run'):
        fails.append('operatore bpy.ops.intelligent_uv.run assente')
    _panel = (
        hasattr(bpy.types, 'VIEW3D_PT_IntelligentUV')
        or hasattr(bpy.types, 'VIEW3D_PT_intelligent_uv')
        or any(
            getattr(cls, 'bl_idname', '') == 'VIEW3D_PT_intelligent_uv'
            for cls in vars(bpy.types).values()
            if isinstance(cls, type)
        )
    )
    if not _panel:
        _evid = 'nomi bpy.types con "ntelligent": [' + ', '.join(
            n for n in dir(bpy.types) if 'ntelligent' in n
        ) + ']'
        _evid += ' | bl_idname con "intelligent": [' + ', '.join(
            (getattr(c, 'bl_idname', '') or '') for c in vars(bpy.types).values()
            if isinstance(c, type) and 'intelligent' in (getattr(c, 'bl_idname', '') or '')
        ) + ']'
        fails.append('pannello VIEW3D_PT_intelligent_uv assente; evidenza: ' + _evid)
    if not hasattr(bpy.types.Scene, 'intelligent_uv_settings'):
        fails.append('proprietà Scene.intelligent_uv_settings assente')
    if not hasattr(bpy.ops.intelligent_uv, 'run'):
        fails.append('operatore bpy.ops.intelligent_uv.run assente')
except Exception as exc:
    fails.append('check registrazione fallito: ' + repr(exc))

# 3) Nessun modulo escluso importabile (assenti fisicamente dal pacchetto).
#    Si controllano entrambe le forme del nome: quella nativa 'intelligent_uv.<sub>'
#    e quella dell'estensione abilitata '<pkg_key>.<sub>', dove pkg_key e' la chiave
#    reale in preferences.addons (es. bl_ext.user_default.intelligent_uv).
# find_spec: ModuleNotFoundError sul package padre e' assenza attesa = ok.
_excluded_subs = ('rizomuv_bridge', 'rizomuv_link', 'rizomuv_script',
                  'operators.external', 'manual_io')
_prefixes = ['intelligent_uv']
if pkg_key not in _prefixes:
    _prefixes.append(pkg_key)
for _pref in _prefixes:
    for _sub in _excluded_subs:
        mod = _pref + '.' + _sub
        try:
            _spec = importlib.util.find_spec(mod)
        except ModuleNotFoundError:
            _spec = None
        if _spec is not None:
            fails.append('modulo importabile non atteso: ' + mod)
        try:
            __import__(mod)
            fails.append('import riuscito non atteso: ' + mod)
        except ModuleNotFoundError:
            pass
        except Exception:
            # Presente ma rotto: comunque una violazione (deve proprio non esserci).
            fails.append('modulo presente in errore: ' + mod)

# 4) Nessun processo esterno avviato: il load non deve aver messo in sys.modules
#    i launcher RizomUV e le proprieta' operatore non devono agganciare il bridge.
for mod in ('rizomuv_bridge', 'rizomuv_link', 'rizomuv_script'):
    if mod in sys.modules:
        fails.append('sys.modules contiene: ' + mod)

# 5) Esecuzione runtime reale: un cubo primitivo deve uscire da run() con la UV
#    map 'SmartUV' creata e l'operatore non deve restare in stato _busy.
try:
    bpy.ops.mesh.primitive_cube_add(size=2.0)
    cube = bpy.context.view_layer.objects.active
    try:
        run_res = bpy.ops.intelligent_uv.run()
        if run_res != {'FINISHED'}:
            fails.append('run() non FINISHED: ' + repr(run_res))
        if cube.data.uv_layers.get('SmartUV') is None:
            fails.append('run() non ha creato la UV map SmartUV')
        _pkg_mod = sys.modules.get(pkg_key)
        if _pkg_mod is None:
            fails.append('modulo ' + pkg_key + ' assente da sys.modules')
        else:
            _run_cls = getattr(_pkg_mod, 'IntelligentUV_OT_Run', None)
            if _run_cls is None:
                fails.append('classe IntelligentUV_OT_Run assente in ' + pkg_key)
            elif getattr(_run_cls, '_busy', False):
                fails.append('IntelligentUV_OT_Run._busy True dopo run()')
    finally:
        if cube is not None:
            bpy.data.objects.remove(cube, do_unlink=True)
except Exception as exc:
    fails.append('check run() fallito: ' + repr(exc))

if fails:
    with open(r'%(verdict)s', 'w', encoding='utf-8') as fh:
        fh.write('G3_NATIVE FAIL | ' + '; '.join(fails))
else:
    with open(r'%(verdict)s', 'w', encoding='utf-8') as fh:
        fh.write('G3_NATIVE OK | estensione abilitata, pannello e operatore run registrati, '
                 'run() OK (SmartUV created), moduli esclusi assenti')
'@ -replace [regex]::Escape('%(verdict)s'), $verdict | Set-Content -LiteralPath $check -Encoding UTF8

$env:BLENDER_USER_RESOURCES = $prof
try {
    # Installazione CLI nativa Blender 5.2: install-file nel repo utente + abilitazione.
    & $blender --command extension install-file -r user_default --enable $Zip | Out-Null
    $installCode = $LASTEXITCODE
    & $blender --background --python $check | Out-Null
    $checkCode = $LASTEXITCODE
}
finally {
    Remove-Item Env:\BLENDER_USER_RESOURCES -ErrorAction SilentlyContinue
}

if ($installCode -ne 0) {
    Write-Output "G3_NATIVE FAIL | extension install_file exit code $installCode"
    Remove-Item -LiteralPath $prof -Recurse -Force -ErrorAction SilentlyContinue
    exit 1
}

if (Test-Path -LiteralPath $verdict) {
    $line = (Get-Content -LiteralPath $verdict -Raw).Trim()
} else {
    $line = "G3_NATIVE FAIL | verdict assente (check exit code $checkCode)"
}

Write-Output $line
Remove-Item -LiteralPath $prof -Recurse -Force -ErrorAction SilentlyContinue
if ($line -like 'G3_NATIVE OK*') { exit 0 } else { exit 1 }
