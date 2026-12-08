# Glossary

The English terms the app uses (`app/web/i18n/en.json`), with the Norwegian term from `nb.json`. Docs, the installer, the command line and log messages use the same words. If a term is missing here, use the one in `en.json`, and add it.

## Printers and the farm

| English | Norwegian | Notes |
|---|---|---|
| print farm, farm | printfarm, farm | The product is written **printfarm** (lower case) |
| printer | skriver | Never "machine" for a printer; "machine" is the computer printfarm runs on |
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

## Operation

| English | Norwegian | Notes |
|---|---|---|
| operator | operatør | Also the user role between viewer and administrator |
| administrator, administration | administrator, administrasjon | |
| settings | innstillinger | **Settings** in the menu |
| backup | sikkerhetskopi | |
| restore | gjenoppretting, ta inn | |
| passphrase | passordfrase | Protects the key in a backup |
| access code | tilgangskode | Bambu Lab |
| update | oppdatering | |
| installer | installasjonsfil | `printfarm-installer.sh` on the USB stick |
| USB stick | minnepinne | Not "USB drive" |
| log in | logge inn | Not "sign in" |
| no connection | uten kontakt | The app cannot reach the printer. Not "no contact" |
| out of date | utdatert | A status the printer has not renewed in time. Not "stale" |
| remote access | tilgang utenfra | |
| stock, spare parts | lager, reservedeler | **Stock** in the menu |
| feedback | tilbakemelding | |
| power relays | strømreléer | |
| receiver | mottaker | Where a notification is sent (ntfy, Gotify, Home Assistant) |
| gate | port | The small service in front of the full OrcaSlicer; it follows printfarm's login |
| ticket | billett | A one-use link from the app that opens the gate |
| exchange folder | utvekslingsmappe | The folder printfarm shares with the full OrcaSlicer |
| simulated / physically verified | simulert / fysisk verifisert | How support is reported |
