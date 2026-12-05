# AGENTS.md — Intelligent UV Mapping

Regole operative per gli agenti. È l'unica fonte di verità sul progetto: se un altro
documento dice il contrario, vale questo.

---

## 0. Dove siamo

- Workspace: `..\` — **una cartella per addon**.
- Progetto: `.` (questa cartella)
- Backup: `Drive esterno` (copertura opzionale, fuori dal repository)
- Mappa del workspace: `..\00-INDICE.md`

Qui la cartella del progetto **è** l'addon: package Python piatto, nessun monolite, nessun
build step. Non esiste una `actd_build\` e non va inventata.

---

## 1. Com'è fatto il codice

| Area | File | Note |
|---|---|---|
| ingresso | `__init__.py` | `bl_info`, `CLASSES`, `register`/`unregister` |
| API | `api.py` | entry point programmatico singolo (`run_pipeline`) |
| dati utente | `properties.py` | `PropertyGroup` agganciato a `Scene.intelligent_uv_settings` |
| UI | `ui.py` | `VIEW3D_PT_IntelligentUV`, tab **Intelligent UV** |
| operatori | `operators\` | `run`, `native`, `external`, `diagnose`, `batch`, `preview_ops`, `check`, `seams`, `base` |
| pipeline | `mesh_analysis` → `curvature` → `seam_planning` → `region_merge` → `seam_marking` → `uv_executor` | |
| qualità | `distortion`, `texel_density`, `island_extraction`, `validation`, `margins` | |
| RizomUV | `rizomuv_bridge`, `rizomuv_link`, `rizomuv_script` | import **lazy**, Windows-only |
| capability | `capabilities.py` | `EXTERNAL_ENGINE_ENABLED` (bool fisso, `capabilities.py:8`) |

- 45 moduli `.py` (35 in radice + 10 in `operators\`), piu' **51 file
  `.py`** in `tests\`, al conteggio del rilascio 1.0.0:
  lo ZIP completo spedisce 45 moduli e 4 documenti, 49 voci in tutto.
- **Due edizioni dallo stesso sorgente.** L'edizione completa (GitHub) contiene l'integrazione
  RizomUV opzionale; l'edizione nativa per Blender Extensions (1.0.0, script
  `.opencode\scripts\build_extension_native.ps1`) **esclude fisicamente**
  `rizomuv_bridge.py`, `rizomuv_link.py` e `rizomuv_script.py` dallo staging e dallo ZIP e
  impone `EXTERNAL_ENGINE_ENABLED = False` in `capabilities.py` nell'artefatto (verifica
  sia a staging sia a ZIP chiuso: `build_extension_native.ps1:52-66` a staging e `build_extension_native.ps1:68-100` a ZIP chiuso).
- **Codice, commenti e docstring in inglese**: non tradurre, non mescolare le due lingue nei file.
- Versione dichiarata: **1.0.0**, Blender minimo **4.2.0**, verificato su 5.2 LTS.

---

## 2. Vincoli di progetto

- **Un modulo alla volta**: una modifica, la sua verifica, poi la successiva. Niente refactoring a tappeto.
- **Nessuna dipendenza nuova**: solo `bpy`, `bmesh`, `mathutils`, `numpy` (incluso in Blender).
  RizomUV resta opzionale e caricato in modo lazy.
- Il `PropertyGroup` va registrato **prima** di chi lo usa: l'ordine in `CLASSES` non è casuale.
- Non rinominare: `intelligent_uv_settings`, le classi `IntelligentUV_*`, il pannello, la
  `bl_category`, gli id degli operatori.
- Non rimuovere proprietà esposte nella UI: i preset e i `.blend` salvati le referenziano.
- Differenze Blender 4.2 / 5.2: **fallback espliciti** (`try/except`, `getattr`), mai controlli
  di versione sparsi nel codice.
- Reinstallare l'addon **richiede il riavvio di Blender**: il motivo è spiegato in `__init__.py`
  (il puntatore RNA al `PropertyGroup` resterebbe appeso). Non aggiungere reload automatici.

---

## 3. Verifica

### Tabella Verifica (la leggono gli agenti generici)

Eseguire i comandi **dalla radice del progetto**.

| Cosa | Comando |
|---|---|
| test | `powershell -NoProfile -ExecutionPolicy Bypass -File .opencode\scripts\run_tests.ps1` |
| mappa | `powershell -NoProfile -ExecutionPolicy Bypass -File .opencode\scripts\run_index.ps1` |
| ui | `powershell -NoProfile -ExecutionPolicy Bypass -File .opencode\scripts\run_ui_probe.ps1` |
| suite selettive | `powershell -NoProfile -ExecutionPolicy Bypass -File .opencode\scripts\verify.ps1 -TaskTag <tag> -Suites <test_1.py,test_2.py>` (verdetto solo dalla riga finale `VERIFY_OK | ...` / `VERIFY_FAIL | ...`, exit code 0/1/2) |
| build edizione nativa | `powershell -NoProfile -ExecutionPolicy Bypass -File .opencode\scripts\build_extension_native.ps1` (produce lo ZIP Blender Extensions senza `rizomuv_*`) |
| gate G3 nativo | `powershell -NoProfile -ExecutionPolicy Bypass -File .opencode\scripts\gate_g3_native_install.ps1` (ultima riga `G3_NATIVE OK | ...` / `G3_NATIVE FAIL | ...`, install pulita dell'edizione nativa su profilo vergine) |

Atteso: **14 controlli, 0 fallimenti**. Il probe UI scrive in `%TEMP%\opencode\iuv_gui\` e deve
chiudere con `flagged=0`.

Blender non è nel PATH; `python` nel PATH è la stub del Microsoft Store. Percorsi completi:
- Blender: `C:\Program Files\Blender Foundation\Blender 5.2\blender.exe`
- Python interno: `C:\Program Files\Blender Foundation\Blender 5.2\5.2\python\bin\python.exe`

Le **prove esplorative** (mesh esterne, esperimenti) non sono verifiche: l'Esploratore scrive solo
in `_esperimenti\` e i suoi risultati restano fuori da ROADMAP e dal gate G1.

Lo smoke test copre import, registrazione, pannello, operatori, proprietà e unregister. Scrive `.opencode\tests\test_out.txt` e termina con
`RISULTATO passati=X falliti=Y totale=N`. Il Tester riporta solo quella riga.

---

## 4. Cosa manca (stato reale)

- Lo smoke test copre registrazione e struttura, non la pipeline: export, seam, import e RizomUV
  restano scoperti.
- Il probe UI deterministico (misura di ogni etichetta con `blf.dimensions`) è attivo anche qui:
  88 etichette, `flagged=0` in IT e EN, screenshot in `%TEMP%\opencode\iuv_gui\`
  (run 2026-11-08 19:51, `ui_report.txt`: `UI_SUMMARY labels=88 flagged=0 region_width=561`).
- Il doppio `register()` è verificato: il check `doppio_register` dello smoke test richiama
  `register()` una seconda volta e controlla che `Scene.intelligent_uv_settings` sopravviva. Log
  `.opencode\tests\test_out.txt`: 14/14, 0 fallimenti. Restano scoperti pipeline UV e RizomUV.
- Regressione completa v1.0.0 (2026-12-05, Blender 5.2.0 LTS):
  **TOTALE_SUITE passati=257 falliti=0 totale=257 suite=51** (`smoke_test.py` 14/14,
  `pipeline_test.py` 13/13, `test_version_consistency.py` 4/4, piu' le nuove suite
  `test_api_pipeline.py`, `test_batch_mesh_identity.py`, `test_duplicate_copy_warning.py`,
  `test_overlap_admissibility.py`, `test_target_coverage_fill.py`,
  `test_udim_single_material.py`, `test_uv_layer_ownership.py`). Restano scoperti RizomUV
  (non verificabile headless: serve il programma installato e un caso reale).
- Regressione precedente a tag `iuv-tests-full-1112-d` (run `20261112233741-2c298558`):
  **passed=146, failed=0, 29 suite**. I test nuovi coprono: auto_params e curvature,
  margini e utils, invarianti VSA, region merge, preset e semantica proprieta RNA,
  layout UV dell'executor, validation, preflight, simmetria, orientamento, recovery,
  stacking, build script Lua, capture/revert dell'anteprima, texture sets, operatori
  diagnose e preview_ops. Restano scoperti RizomUV (non verificabile headless:
  serve il programma installato e un caso reale).
- Il packaging esiste: `.opencode\scripts\package_release.ps1` produce in `dist\` (gitignored)
  `intelligent_uv-0.40.0.zip`, il `.sha256` e la lista file (release GitHub
  `v0.40.0`). Il gate G3, cioè l'installazione pulita su configurazione vergine, è
  **superato**: ultima riga `G3_NATIVE OK` con `.opencode\scripts\gate_g3_native_install.ps1`
  sullo ZIP 0.40.0 dell'edizione nativa scaricato dal release pubblicato.

---

## 5. Squadra

I ruoli sono **globali**, in `~\.config\opencode\agents\`: un'unica copia per tutti gli addon
(squadra Fuoriclasse, aggiornata 2026-11-18). Questo progetto li specializza con i fatti di questo
file (tabella Verifica) e con i permessi di `opencode.json` riguardanti `ops` e `publisher`.

Ruoli e modelli (configurazione reale del 2026-11-18, `~\.config\opencode\agents\*.md`;
prezzi OpenRouter per 1M token in/out):
- `architetto`: `google-vertex/gemini-4-argon#low` (2/10, coperto dal bonus Google Cloud), piano e
  deleghe con tag, non tocca file; risposta nella struttura Stato / Piano / Deleghe / Prossimo passo.
- `coder`: `openrouter/deepseek/deepseek-v4.1-flash-1017#low` (0.036/0.50) - patch chirurgiche su
  `*.py` e test headless; escalation `reflection/beam-1.0-501b-a23b` (0.30/1.00) solo su bug
  multi-file che il flash non chiude.
- `tester`: `openrouter/deepseek/deepseek-v4.1-flash-1017#low` (online: il gate reale).
- `ops` (repo-ops): `openrouter/z-ai/glm-5.3-flash#low` (0.15/0.50) - test, docs, packaging.
- `esploratore`: `openrouter/deepseek/deepseek-v4.1-flash-1017#low` (file `esploratore.md`) - solo
  `_esperimenti\`, risultati non-gate.
- `tutor`: `openrouter/openai/gpt-6-luna` (0.10/0.50) - lezioni sul rig, sola lettura sul `.blend`.
  Scelto il 2026-11-18 contro `claude-haiku-5.5` e `muse-ember` su una domanda larga a parita' di
  limite di righe: glossa i termini tra parentesi, domanda socratica mirata, niente preamboli.
- `rig-tester`: `openrouter/deepseek/deepseek-v4.1-flash-1017#low` - ispezione 5 strati e
  stress test non distruttivi via `rig_inspect.py`.
- `rig-viewer`: `openrouter/inclusionai/ling-3.2-flash:free` - cattura PNG per stage e descrizione visiva.
- `visualizzatore`: `openrouter/inclusionai/ling-3.2-flash:free` - probe UI deterministico, Vision nativa.
  Il `ling-3.2-flash` a pagamento non esiste: c'e' solo la variante `:free` (1M ctx, text+image, tools),
  verificata il 2026-11-18 (visione su PNG e probe UI `labels=88 flagged=0`). Se il tier gratuito
  risponde 429 nei momenti di punta, il ripiego e' `openrouter/inclusionai/ling-3.0-flash-vl`
  (0.06/0.18, vision + video, 131k ctx), gia' presente nel catalogo di `opencode.json`.
- `composer`: `google-vertex/gemini-4-carbon` (2/10, coperto dal bonus) - composizione e montaggio
  asset visivi; alternativa a costo 20x inferiore: `openrouter/meta/muse-ember#low`.
- `scenografo`: `openrouter/inclusionai/ling-3.1-flash` (0.045/0.135) - prepara i `.blend` da registrare.
- `publisher`: `openrouter/anthropic/claude-haiku-5.5` (0.10/0.50) - prepara `docs/PROMO.md` e
  `docs/FEEDBACK.md` e pubblica via Chrome CDP con la regola Prepare & Hand-off.
- `revisore`: `openrouter/deepseek/deepseek-v4.1-flash-1017#low` (`revisore.md`) - rilegge le patch
  del coder, solo lettura.
- `diagnostico`: `openrouter/deepseek/deepseek-v4.1-flash-1017#low` - localizza la causa radice dei
  bug (file:righe) con `grep`/`read` e verifica la riproduzione headless; sola lettura, 3 righe.
- `traduttore`: `openrouter/openai/gpt-6-luna` (0.10/0.50).
- `consulente-finanziario`: `openrouter/openai/gpt-6-luna` - fuori dal ciclo addon.

Modelli locali (`llamacpp`, server su `127.0.0.1:11435`, `--models-max 1`: un solo modello in VRAM
alla volta, scarico dopo 180 s di inattivita'; preset e comandi collaudati in
`~\.config\opencode\docs\modelli-locali.md`):
- `coder-offline`: `llamacpp/ornith-1.5-9b-q6k` (Ornith-1.5 9B Q6_K, 49k ctx, multimodale).
- `architetto-offline`: `llamacpp/mimo-v2.6-9b-q8` (MiMo-V2.6 9B Q8, 49k ctx).
- `ops-offline`: `llamacpp/nemotron-bolt-e4b-q8` (Nemotron 3.5 Bolt E4B Q8, 65k ctx).
- Il provider `ollama` in `opencode.json` resta configurato ma nessun agente lo usa: senza processo
  `ollama` attivo non risponde, e gli agenti offline puntano tutti a `llamacpp`.

Squadra ibrida (online + locale). Il tier non si sceglie per ruolo ma per compito: il **locale** fa il
volume meccanico a costo zero (`coder-offline` per patch gia' decise e test gia' specificati,
`ops-offline` per allineamenti di doc/config/changelog), l'**online** fa il giudizio (`coder` per
progettare una patch o un bug a causa ignota, `tester` per il gate, `visualizzatore`/`rig-viewer`
per l'immagine, `publisher` per l'esterno). L'architetto ha la tabella di routing completa in
`~\.config\opencode\agents\architetto.md`.
Un agente `*-offline` che non chiude il compito **non insiste**: chiude con
`OFFLINE_NEED_ONLINE | motivo=<una riga> | tentato=<cosa ha provato>` e l'architetto ridà lo stesso
incarico al gemello online con quella riga come contesto. Limiti reali: `--models-max 1` (un solo
modello in VRAM, due deleghe offline in parallelo si serializzano) e la VRAM disponibile, che impone
49k ctx sui 9B Q8/Q6 e 65k solo su Nemotron E4B.

- Il Coder scrive solo i `.py` del package; non tocca `.opencode\` né i `.md`.
- Il Repo-Ops scrive test, documentazione e `.opencode\`, mai il codice dell'addon.
- Il Tester esegue `.opencode\scripts\run_tests.ps1`; il Visualizzatore esegue
  `.opencode\scripts\run_ui_probe.ps1`.
- L'Architetto esegue i comandi della tabella Verifica solo quando l'utente lo richiede
  esplicitamente; in quel caso riporta l'esito come farebbe il Tester (per il test la riga
  `RISULTATO passati=X falliti=Y totale=N`). Negli altri casi delega a Tester e Visualizzatore.
- L'Esploratore fa prove su mesh esterne e scrive solo in `_esperimenti\` con i tool di
  scrittura (la shell non è sandboxata): i risultati sono **non-gate** e non entrano in ROADMAP.
- Il Publisher (scrittura dev-to-dev; per la verifica visiva usa la variante Vision su
  OpenRouter o chiede la verifica al Visualizzatore) prepara `docs/PROMO.md` e
  `docs/FEEDBACK.md`, verifica visivamente con `read` che GIF e screenshot siano dritti
  prima dell'upload, scrive con zero em-dash e pubblica via Chrome CDP con la regola
  Prepare & Hand-off.
- Le skill globali, in `~\.config\opencode\skills\` (una copia per tutti gli addon):
  `addon-publisher` (pubblicazione multi-canale via Chrome CDP), `browser-personale` (Chrome
  personale dell'utente, porta 9222, login gia attivi), `caccia-bug` (bug in 4 fasi Red ->
  Root Cause -> Green -> Gate: riproduzione, causa radice, fix del coder, gate a tag),
  `blender-gui-capture` (screenshot,
  crop Sidebar IT/EN e GIF nella GUI reale), `addon-gui-gate` (gate interattivi tipo G2/G3),
  `obs-screen-capture` (video GUI con OBS/FFmpeg), `ciclo-verifica` (smoke test + mappa +
  probe UI in un ciclo), `modulo-sprint` (un modulo: prompt coder+tester+visualizzatore e
  gate a tag), `release-addon` (bump versione, changelog, packaging, zip+sha256), `audit-docs`
  (doc sincere rispetto al codice), `preset-compatible` (proprieta utente non rimosse o
  rinominate), `triage-feedback` (feedback -> proposte ROADMAP), `sessione-inventario`
  (handoff di fine sessione in `.opencode\handoff\`), `rig-level-audit` (voto del rig in 30esimi
  su 30 controlli misurati, con `scripts\rig_space_audit.py`), `blender-motion-state-inspection`
  (stato numerico di pose, contatto al suolo, retargeting), `rig-readonly-suite`,
  `rig-stress-suite`, `rig-script-generator` (suite e script di test rig non distruttivi).
- Le due skill di cattura chiudono con un gate deterministico:
  `~\.config\opencode\scripts\gif_check.py` (puro stdlib, `--selftest` incluso) boccia
  i GIF neri, statici, senza loop o oltre 10 MB **prima** di spendere token di vision.
  Va rilanciato dopo ogni montaggio, e la vision viene dopo, non al posto suo.
