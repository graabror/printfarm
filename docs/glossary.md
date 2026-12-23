# Glossary

The English terms the app uses (`app/web/i18n/en.json`), with the Norwegian term the maintainer uses (the app itself has no Norwegian since 2026-12-18). Docs, the installer, the command line and log messages use the same words. If a term is missing here, use the one in `en.json`, and add it.

**Buttons and "…":** a button or menu item ends in "…" only when it opens a dialog that asks for more before
anything happens (**Choose printers…**, **Custom…**). A button that acts at once, opens another page or folds a part
of the page open has no "…" (**+ New project**, **Choose on Status**). The same in every language.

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
| feature | funksjon | A part of the app an administrator can switch on or off under Settings › Features. Turning Statistics off deletes its data, after a question; turning any other feature off only hides it, and deletes nothing. A feature that is on and has settings has its own page in the Settings menu, in the group of its task (Slicing under Production, Power under Printers and power) |
| status wall, wall | statusvegg, vegg | **Status** in the menu |
| wall (on the map) | vegg (på kartet) | A line drawn on the floor map with **+ Wall** in Edit map, for a wall of the room. Only in the map editor; elsewhere "wall" is the status wall |
| pathway | gangvei | An area drawn on the floor map with **+ Pathway**, for a walkway or aisle between the racks |
| door (on the map) | dør | A door drawn on the floor map with **+ Door**, usually in a wall |
| full screen | fullskjerm | **Full screen** on Status: boards on a screen on the wall, one at a time, started from its button on Status. It also puts the browser in full screen. Not "wall display", "TV view" or "wall view" (older names) |
| board | tavle | What full screen shows at one time: a name and a grid of boxes. Boards are shared by every screen; each screen chooses which it shows and for how long |
| box | boks | One part of a board, showing one thing: Printers, Clock, Queue, Camera, Message … Not "panel" or "widget" |
| view (Tiles, Map) | visning (fliser, kart) | The two ways Status draws the farm; Map only while Floor map is on |
| floor map | kart over rommet | The feature that draws the racks as they stand in the room: the Map view |
| camera on the tiles | kamera på flisene | The feature that puts a camera button on each tile; the printer's panel always has the camera |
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
| error category | feilkategori | A group of error codes on the Statistics page (**Error types**): Filament and feeding, AMS, Extruder and nozzle and so on, with **Routine** last for the prompts at every filament change, which are not faults |
| objects printed | objekter skrevet ut | The objects on the plate, counted from the file: each copy is one. **Objects printed** on Statistics counts those in finished prints, and **lost** those in failed and cancelled ones |
| printer label | skriveretikett | A label to stick on a printer, from **Print labels** under Settings › Printers: name, model, place, nozzle and a QR code. Not a stock label |
| short name | kortnavn | A printer's short name, for example `1-01`, that fits on a small tile; printed extra large on the printer label. Not the model's short label on an S tile ("P2S", "C1L") |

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
| start, started | start, startet | The printer begins to heat and print. A start cannot be undone, only stopped |
| unresolved start (in the app: "Start unclear") | uavklart start | Stop and reconcile against the printer's status |
| plate confirmation | platebekreftelse | The printer starts only after the operator confirms by hand that the plate is clear. Asked when a job that did not start is started from its own page or from "Start" on the tile, not on a send from the print dialog |
| send | sending | One file to one printer from the print dialog. The printer starts by itself when it is ready: to send is to start |
| hold | hold | The queue stops sends to one printer until the operator releases it or forces a start |
| queue, print queue | kø, utskriftskø | |
| start rules | startregler | |
| batch | pulje | |
| go-ahead | klarsignal | The operator's permission to start on a test printer |

## Projects (P10)

All three phases are built ([features/projects.md](features/projects.md)); the design is in [design/projects.md](design/projects.md). The Norwegian words for clearing and the verdicts were chosen by the operator on 2026-12-08. The door uses the same words: "Ryddet via døra" (cleared by the door). In Ukrainian a plate is «стіл», as in the app's other texts.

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
| shared printers | delte skrivere | Printers shared by all active projects, the highest priority first; they take ordinary sends when no project needs them. Was "pool" before 1.0.16 (operator 2026-12-09) |
| own printers, own printer of a project | egne skrivere | Printers given to one project only. Was "reserved" before 1.0.16 (operator 2026-12-09) |
| Choose printers… | Velg skrivere… | The button that opens the dialog for a project's own printers, or for the shared printers |
| Projects (folder) | Prosjekter | The archive folder for project files. It is "projects" on disk; the app shows it translated, and it cannot be renamed |

## Quality records

| English | Norwegian | Notes |
|---|---|---|
| quality record, record | kvalitetslogg | One print documented in a folder of its own: telemetry, end photo, the exact file and the report. **record** in code and addresses, never `quality_*` (that is the slicer's print quality) |
| inspection | kontroll | A person looks at the part and gives the verdict |
| Approved, Rejected, Failed | Godkjent, Avvist, Feilet | The record's verdicts. Rejected: printed but not good enough. Failed: the print did not finish. Projects keeps Accepted/Rejected |
| qualified file, Qualified | kvalifisert fil | A sliced file (its SHA-256) with an Approved record for a process (printer type, nozzle, material, plate). A changed file is a new, unqualified file |
| revoke (a qualification) | tilbakekalle | An administrator takes a qualification back, with a reason. The record stays |

## Operation

| English | Norwegian | Notes |
|---|---|---|
| operator | operatør | Also the user role between viewer and administrator |
| administrator, administration | administrator, administrasjon | |
| settings | innstillinger | **Settings** in the menu |
| backup | sikkerhetskopi | |
| history (how long it is kept) | historikk | **Settings › History** (1.0.16): how many days old events, who did what, sends to many printers and stock movements are kept before the nightly clean-up. Not the job history on a printer or a file |
| setup wizard | oppsettsveiviser | The five skippable steps on a new farm (`/setup`), run again with "Run the setup wizard again" on **Settings › About and setup** (a menu entry until 1.0.16). Called "Setup" until 1.0.13. Not the setup file for a printer (`setupfile.*`), not the setup code, and not "Move the setup to another farm" under Backup, where "the setup" means the farm's settings |
| setup code | oppsettskode | The one-time code from `printfarm setup-code` that lets you create the first administrator account in a browser; not needed for the very first account, made from the local network |
| add-on | tillegg | Something installed beside printfarm on its machine (automatic slicing, the camera add-on, OrcaSlicer in the browser), **Settings › Add-ons**. Not a feature, which is switched on or off in the app |
| live view | direktevisning | The camera as moving pictures (about 5 a second) in the printer's panel or the camera window, for at most 5 minutes at a time. The opposite is the still picture, refreshed every 10 s |
| camera window | kameravindu | One printer's camera in a browser window of its own (**Open in window**) |
| camera add-on | kameratillegget | ffmpeg, installed beside printfarm for the camera pictures from X1, H2 and P2S printers (P1 and A1 do not need it). The installers and the stick maker call it this |
| restore | gjenoppretting, ta inn | |
| passphrase | passordfrase | Protects the key in a backup |
| access code | tilgangskode | Bambu Lab |
| update | oppdatering | |
| installer | installasjonsfil | `printfarm-install-linux.sh` (printfarm in Docker; it also makes the USB stick) or `printfarm-deb-installer.sh` (the `.deb`). `printfarm-installer.sh` is the old name of the first |
| USB stick | minnepinne | Not "USB drive" |
| stick maker | minnepinneverktøyet | The tool that makes an installer USB stick on a computer that is online: `printfarm-stick.command` on a Mac, `printfarm-stick.cmd` on Windows, `printfarm-stick.sh`, or option 2 of `printfarm-install-linux.sh`. Not the installer, which runs on the printfarm machine |
| log in; sign-in | logge inn; innlogging | The verb is "log in", never "sign in". One login, counted or listed, is a **sign-in** (**Remote sign-ins** on Settings › Remote access) |
| no connection | ingen kontakt | The app cannot reach the printer; the tile says «Ingen kontakt» (operator, 2026-12-08). Not "no contact" in English |
| out of date | utdatert | A status the printer has not renewed in time. Not "stale". The tile says "last seen 14:02" (1.0.14), since "out of date" alone read like outdated firmware |
| last seen | sist sett | When a connected printer last sent news, on a tile whose status is out of date |
| remote access | tilgang utenfra | **Settings › Remote access**: who can access printfarm |
| from outside; on the local network | utenfra; på det lokale nettet | Where a device counts as being, judged by its address only: every private address is on the local network, a VPN's too |
| stock | lager | **Stock** in the menu, with the tabs Filament and Parts and supplies (Spare parts until 1.0.16) |
| parts and supplies | deler og forbruk | The Stock tab for everything that is not filament (1.0.16): printer parts, consumables, tools and equipment, and kinds an operator adds |
| kind (stock) | type vare | Filament, Printer part, Consumable, Tool or equipment, or one an operator adds |
| warn level | varslingsnivå | "Warn when fewer than": below it an item is **Low**, and shows in Attention |
| area (stock) | område | A group of stock locations, for example the shelves in one room |
| count (stock) | telling | Counting what is on the shelves and correcting the numbers; History marks it as a count |
| feedback | tilbakemelding | |
| power relays | strømreléer | |
| power circuit | strømkurs | One fuse and the racks on it (Settings › Power circuits). Not a relay |
| heating | varmer opp | A printer that has not yet reached its temperatures; only these count against a power circuit |
| receiver | mottaker | Where a notification is sent (ntfy, Gotify, Home Assistant) |
| gate | port | The small service in front of the full OrcaSlicer; it follows printfarm's login |
| ticket | billett | A one-use link from the app that opens the gate |
| exchange folder | utvekslingsmappe | The folder printfarm shares with the full OrcaSlicer |
| simulated / physically verified | simulert / fysisk verifisert | How support is reported |
