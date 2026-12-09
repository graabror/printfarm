# Glossary

The English terms the app uses (`app/web/i18n/en.json`), with the Norwegian term from `nb.json`. Docs, the installer, the command line and log messages use the same words. If a term is missing here, use the one in `en.json`, and add it.

## Printers and the farm

| English | Norwegian | Notes |
|---|---|---|
| print farm, farm | printfarm, farm | The product is written **printfarm** (lower case) |
| printer | skriver | Never "machine" for a printer; "machine" is the computer printfarm runs on |
| printfarm machine, the machine | printfarm-maskinen, maskinen | The computer that runs printfarm. Professionals may say **host**. Whether it has internet decides the way to install, not the computer you read on or the one that makes the USB stick |
| printer model, model | skrivermodell, modell | |
| model key | modellnøkkel | The key in a sliced file that names the printer model (`C12`, `COREONE`, `XLP2T` …) |
| rack | reol | Racks group the printers on the status wall |
| row (of racks) | rad | Racks that stand next to each other, in order. Optional. Not the same as a level, which is a shelf inside one rack |
| feature | funksjon | A part of the app an administrator can switch on or off under Settings › Features. Off means hidden, never deleted |
| status wall, wall | statusvegg, vegg | **Status** in the menu |
| full screen | fullskjerm | The Status page filling a whole screen, for a screen on the wall (was "TV view" and "wall view") |
| tile, tile size | flis, flisstørrelse | S/M/L/XL |
| test printer | testskriver | A printer the operator has approved for tests |
| production printer | produksjonsskriver | |
| archive (a printer), archived | arkivere (en skriver), arkivert | Not connected and not on Status; history and access code kept, and **Restore** brings it back. Was "disable". Not the file archive |
| template (printer import) | mal | The file under Settings › Printers › Import from file, filled in with one printer per row |
| read-only | bare lesing | A printer or model the app never sends files or commands to |
| tested / assumed / read-only | testet / antatt / bare lesing | Support levels per model (`support` in `app/models.py`) |
| nozzle | dyse | |
| tool head, head | verktøyhode, hode | Prusa XL |
| spool, external spool | spole, ekstern spole | |
| slot | spor | AMS slot |
| filament, material | filament, materiale | "Material" is the type (PLA, PETG …) |
| needs attention, attention | trenger tilsyn, tilsyn | |
| error code | feilkode | |

## Files, jobs and starts

| English | Norwegian | Notes |
|---|---|---|
| file archive, archive | filarkiv, arkiv | **Files** in the menu |
| sliced file | slicet fil | |
| print quality: Standard, Fine detail, Strong, Fast | utskriftskvalitet: Standard, Fine detaljer, Sterk, Rask | The choice by intent that picks each printer type's own process profile ([features/slicing.md](features/slicing.md), "Print quality") |
| Adjust | Juster | The user's own layer height, walls, infill, supports and brim on top of the print quality |
| Advanced (exact profile) | Avansert (eksakt profil) | An exact process profile for one printer type, over the print quality |
| slice, slicer, slicer service | slice, slicer, slicertjenesten | |
| file check | filkontroll | Model, nozzle and material checked against the printer |
| job | jobb | **Jobs** in the menu |
| transfer, transferred | overføring, overført | Copying the file to the printer. A confirmed transfer is not a confirmed start |
| start, started | start, startet | |
| unresolved start (in the app: "Start unclear") | uavklart start | Stop and reconcile against the printer's status |
| plate confirmation | platebekreftelse | The operator confirms a start by hand. Asked when a job that did not start is started from its own page or from "Start …" on the tile, not on a send from the print dialog |
| send | sending | One file to one printer from the print dialog. To send is to start: it starts when the printer is ready |
| hold | hold | The queue stops sends to one printer until the operator releases it or forces a start |
| queue, print queue | kø, utskriftskø | |
| start rules | startregler | |
| batch | pulje | |
| go-ahead | klarsignal | The operator's permission to start on a test printer |

## Projects (P10)

Phase 1 is built ([features/projects.md](features/projects.md)); the design is in [design/projects.md](design/projects.md). The Norwegian words for clearing, the verdicts and the pool were chosen by the operator on 2026-12-08. The door uses the same words: "Ryddet via døra" (cleared by the door). In Ukrainian a plate is «стіл», as in the app's other texts.

| English | Norwegian | Notes |
|---|---|---|
| project | prosjekt | One order: parts, target counts, printers and a priority (High, Medium, Low) |
| part | del | What a project makes, with a target count and one file per printer type |
| target count, target | målantall, mål | The number of good parts wanted for a part |
| printer type | skrivertype | A model plus a nozzle (P1S 0.4). A part has one file per type |
| parts per plate | deler per plate | How many parts one successful plate gives. Only whole plates count |
| plate | plate | One print of a project file, from start until it is cleared |
| clear the plate, cleared | rydd platen, ryddet | The operator's tap on a finished printer: the plate is empty, the verdict recorded, the printer released and the next plate pulled. **Waiting to be cleared** ("Venter på rydding") under Attention |
| verdict: Accepted / Rejected | vurdering: Godtatt / Forkastet | Only Accepted counts toward the target. A failed or cancelled print is Rejected by itself. Not "Approved", which is the file approval. In Norwegian "Godtatt", so it is never confused with "Godkjent" (operator 2026-12-08) |
| approve a file, Approved | godkjenn en fil, Godkjent | A project file checked by a person before printers may pull it. Not the verdict on a plate |
| pool | fellesgruppe | Printers shared by all active projects; they may take normal sends when idle (decided) |
| dedicated | reservert | Printers given to one project only |

## Operation

| English | Norwegian | Notes |
|---|---|---|
| operator | operatør | Also the user role between viewer and administrator |
| administrator, administration | administrator, administrasjon | |
| settings | innstillinger | **Settings** in the menu |
| backup | sikkerhetskopi | |
| setup wizard | oppsettsveiviser | The five skippable steps on a new farm, **Settings › Setup wizard** (`/setup`). Called "Setup" until 1.0.13. Not the setup file for a printer (`setupfile.*`), not the setup code, and not "Move the setup to another farm" under Backup, where "the setup" means the farm's settings |
| setup code | oppsettskode | The one-time code from `printfarm setup-code` that lets a browser make the first administrator |
| add-on | tillegg | Something installed beside printfarm on its machine (automatic slicing, the full OrcaSlicer), **Settings › Add-ons**. Not a feature, which is switched on or off in the app |
| restore | gjenoppretting, ta inn | |
| passphrase | passordfrase | Protects the key in a backup |
| access code | tilgangskode | Bambu Lab |
| update | oppdatering | |
| installer | installasjonsfil | `printfarm-installer.sh` on the USB stick |
| USB stick | minnepinne | Not "USB drive" |
| log in | logge inn | Not "sign in" |
| no connection | ingen kontakt | The app cannot reach the printer; the tile says «Ingen kontakt» (operator, 2026-12-08). Not "no contact" in English |
| out of date | utdatert | A status the printer has not renewed in time. Not "stale". The tile says "last seen 14:02" (1.0.14), since "out of date" alone read like outdated firmware |
| last seen | sist sett | When a connected printer last sent news, on a tile whose status is out of date |
| remote access | tilgang utenfra | |
| stock, spare parts | lager, reservedeler | **Stock** in the menu |
| feedback | tilbakemelding | |
| power relays | strømreléer | |
| receiver | mottaker | Where a notification is sent (ntfy, Gotify, Home Assistant) |
| gate | port | The small service in front of the full OrcaSlicer; it follows printfarm's login |
| ticket | billett | A one-use link from the app that opens the gate |
| exchange folder | utvekslingsmappe | The folder printfarm shares with the full OrcaSlicer |
| simulated / physically verified | simulert / fysisk verifisert | How support is reported |
