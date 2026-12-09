# Roadmap: open work

Only what is still open. How the built features work: [features/](features/). Requirements: [requirements.md](requirements.md). Direction and process: [direction.md](direction.md). Where 1.0 stands: [release-1.0.md](release-1.0.md).

The earlier roadmap (phases 1–5, proposals P1–P11, decisions 2026-11-23) and the backlog are in Git history: `git show 9ee8bb2:docs/roadmap.md` and `git show 9ee8bb2:docs/backlog.md`.

Size: S (one session), M (a few sessions), L (a milestone of its own). Each item gets a short design round with the operator before it is built.

## Built so far (one line)

M0–M4, status wall and UI, more models (P2S, H2S, CORE One L, read-only X1C/H2C), file archive, multi-start, start rules and the queue as a safety net, control from the tiles, "To maintenance", firmware overview, backup and restore, feedback, log and Attention, camera stills, floor plan, statistics (first version), slicing, the full OrcaSlicer behind the app's login, multi-filament with AMS, stock, self-update, `.deb`, Docker, the USB installer and Settings › About.

## Priority (operator 2026-12-06)

Focus: operation and quality, what the operators notice now ([direction.md](direction.md), the way forward, items 1–3). The numbers stay as chosen, so references to them still hold. New features wait until these are done.

1. ~~**Performance on the wall**~~ Struck by the operator 2026-12-06: step 1 for the wall is installed (beta.10.233). No new reading planned.
2. **A clear reason when a print does not start** (M). The printer's own reason tied to the job, simulated first; each case is provoked on a test printer at the next visit. Design round and build 2026-12-06 (simulated): [start-failure-reason.md](design/start-failure-reason.md). What is left is the hands-on cases at the next visit.
3. **Manual slicing when automatic slicing fails** (M). Part A of [manual-slicing.md](design/manual-slicing.md); the project export was tried against the real OrcaSlicer 2.5.2 on 2026-12-06 and works with the profiles embedded, so the project file is the main way. Upload linked to the slice job (A2–A3) and the project download (A1) built 2026-12-06, simulated. The new slicer image with the project is in operation on the VM since 2026-12-06.
4. **Operation:** the first upload to ghcr.io, and the shared access codes and NTP (the operator). The smaller slicer image was tried on the VM on 2026-12-06 and works. The full slicer image 0.4.0-beta.10.237 is in operation on the VM since 2026-12-06, so "Open in OrcaSlicer" works there.
5. **Hands-on tests, collected at the next visit** with the operator present. Everything that can be tested in the simulator is done first. The plan for the visit is [operations/visit-plan.md](operations/visit-plan.md): six tests, about half a day. The rest of the list at the bottom is sorted as assumed from operation or deferred.

Everything else below is open but not prioritized. It is taken up again when items 1–5 are done, or when the operator asks.

## Features

| Item | Source | Size | Note |
|---|---|---|---|
| The door as the ready signal: a door opened and closed on a finished printer clears the plate, optional per printer | Operator 2026-12-08 | M | Built 2026-12-08 for normal operation, simulated: [door-ready.md](features/door-ready.md); design [door-ready.md](design/door-ready.md). Not tried on a printer yet; the Projects part waits for Projects. Measured read-only 2026-12-08: H2S and P2S report the door in `stat`; PrusaLink on the CORE One does not. Goes with Projects |
| Upload from OrcaSlicer on a PC straight to the app, and starter projects per model | [design/orca-gui.md](design/orca-gui.md) | M | After 1.0 (operator 2026-12-07). A proposal, not decided in detail |
| Two-way link between the app and OrcaSlicer on a PC on the same local network | Operator 2026-12-07 | M | Studied 2026-12-07 from OrcaSlicer's source: [orca-link.md](design/orca-link.md). A print host carries upload and "upload and print" to the app; the Device tab can show the app; an `orcaslicer://` link opens a file from the app; loaded filament can come back only through the Moonraker agent, one printer at a time. No connection carries profiles. Proposal K1–K5, nothing built. Tried by hand 2026-12-07 with OrcaSlicer 2.5.3 on a Mac against a stand-in server: the print host (Prusa and Bambu presets, an address with a path), the link that opens a file, the Device tab and the Repetier lists all work as read from the source; not tried across the network. K1 (the app as a print host) and K2 ("Open in OrcaSlicer") built 2026-12-07 as the feature Slicer link, off by default: [slicer-link.md](features/slicer-link.md). Tried with OrcaSlicer 2.5.3 against simulated printers on the same Mac; not across a network or with a real printer. K3–K5 wait until this has been used |
| A clear reason when a print does not start: the printer's own reason tied to the job ("The printer stopped: …"), provoked once per case on a test printer | Backlog 2 | M | **Priority 2** · Built and simulated 2026-12-06 ([start-failure-reason.md](design/start-failure-reason.md)); hands-on cases open |
| The installer: a Docker way beside the `.deb`, login asked at installation, and a build tool that makes the stick on an online machine for a server without a network, with "everything" as a choice | Operator 2026-12-06 | L | Design: [installer-docker.md](design/installer-docker.md), decided with the operator; the installer also moves a `.deb` installation to Docker. Built before the OrcaSlicer profile. I1 (login) and I2 (the Docker way on a new, online machine) built 2026-12-06, tried in a container only. I3a (fetching an image from a registry without Docker) done 2026-12-06: both scripts work, not run on Windows. I3b (the build tool `printfarm-stick`, and Docker installed from the stick) built 2026-12-06, tried in a container only; For Debian and Raspberry Pi OS the tool also brings `iptables` and `nftables` (operator 2026-12-06), tried on Debian 12 and 13 in containers, not on a Pi. I3c (the full OrcaSlicer fetched to the stick by the tool) built 2026-12-06; the installer leaves it there until B1. I6 (Ubuntu 26.04 with the `.deb`) done 2026-12-06 in a container. I4 (the guide) written 2026-12-07; I5 (moving a `.deb` installation to Docker) open |
| The full OrcaSlicer beside the app: a Compose profile the user fetches from its source, and an exchange folder so the project and the sliced file move without download and upload | Operator 2026-12-06 | M | Design: [orca-gui.md](design/orca-gui.md); licence read; OrcaSlicer follows the app's login through a gate. The installer comes first (Docker way and a build tool for the stick) and needs its own design. The link (Settings › Slicing, "Open OrcaSlicer") is built 2026-12-06. B1–B3 (the profile with the gate, the exchange folder, the status in Settings) built 2026-12-07, tried in containers with the real image. In operation on the VM since 2026-12-07, where the gate was tried with curl (ticket, one use, no way out of the OrcaSlicer container); not yet in a browser by a person. B4 (the installer question) built 2026-12-07, tried in a container without a network. Upload from OrcaSlicer to the app and ready-made profiles: investigated and written as a proposal in the design, to decide with the operator |
| Manual slicing when automatic slicing fails: download the project, fix it in OrcaSlicer, upload the result linked to the slice job | Operator 2026-11-26 | M | **Priority 3** · [manual-slicing.md](design/manual-slicing.md) part A built 2026-12-06 (simulated; the project export also against the real Orca on the VM). Better errors (part C) are built |
| **P2** Maintenance by usage: counters per printer (hours, prints, errors since service), checklists per model, a notice on Attention | Proposal P2 | M | Can show spare parts from [stock](features/stock.md) |
| Send to a two-nozzle printer (H2D first, then H2C) when the file fits one side: match per extruder (left/right size and flow type, which trays feed which side) and refuse when unsure. H2D, H2C and H2D Pro are read only until then | Operator feedback 2026-12-09 (#29–#31 follow-up) | M | Design on hold for the release after 1.0.13: [two-nozzle-send.md](design/two-nozzle-send.md), options A/B/C, recommendation A. Open: the option, a hard refusal on a side mismatch, and which H2D can be the test printer |
| **P3** Key figures in statistics: availability, MTBF, error types per model, filament cost (R7) and energy from relays (R8) | Proposal P3 | M | First statistics page is built |
| **P5** Rest of filament and stock: spools in the AMS and on the printers, remaining amount from Bambu, consumption per job from the file, cost | Proposal P5 | M–L | [stock.md](features/stock.md) |
| **P7** Queue by finish time: avoid prints finishing at night, group per material | Proposal P7 | M | |
| **P8** Notifications and shift change: signal tower or sound per rack, shift summary | Proposal P8 | M | Decision 9 (visual only) must be reconsidered |
| Acknowledge or clear errors from the app (Bambu `clean_print_error`, Prusa "Set ready", R9) | Before beta 1 | M | Built only if the hands-on attempt works |
| Multi-filament on Prusa (MMU, INDX) and the XL heads | Multi-filament | M | After the XL tests below |
| Racks placed in rows: a row is a level above the rack, with racks in an order. Optional, off by default (Settings › Features) | Operator 2026-12-07 | M | Built 2026-12-07 ([tiles-and-control.md](features/tiles-and-control.md)): rows on the Status page, in the filter, the TV view, the print dialog, the map ("Place by rows") and the setup file. Seen in the simulator with 96 printers; not yet used on a real farm. Settings › Features also has Stock, Statistics, Slicing, Firmware, Power and the Feedback button (built 2026-12-07, seen in the simulator). Left for a later round: the map, levels in racks and the timelapse box |
| Groups in several levels (site → room → rack → shelf) | "700 printers" 6 | M | When the farm is split into rooms |
| User settings, part 2: what the tiles show, thresholds, labels and colours on racks | Before beta 7 | S–M | |
| **I** Camera with local AI (spaghetti, loose part, empty plate) | Roadmap I | L | Hardware or GPU must be measured first |
| **P4** Fire and safety, new plan | Operator 2026-11-30 | M | **Set aside.** Only if the operator asks. Needs two levels, the printer's own safety codes and a day without false alarms |
| **P10** Orders and traceability (projects) | Design P10 | L | Only for production for customers. Design decided with the operator 2026-12-08: [projects.md](design/projects.md). Phase 1 (projects, parts and files, reserved printers and the pool, clearing the plate, pull-on-ready, counting) built 2026-12-08 and simulated: [features/projects.md](features/projects.md). Phase 2 (source files sliced for each type, the approval table) and the project overview built the same day, simulated. Phase 3 (forecast, the TV wall band, the plate log filters) built the same day, simulated. Left: trial of the schema step on a copy of the production database before release |
| Firmware update of printers without internet | Backlog 5 | M–L | Prusa `.bbf` via PrusaLink; Bambu must be investigated |
| PostgreSQL | "700 printers" 5 | M | Only if measurements show a need |

## Network add-ons (from the update plan)

Each has its own switch in Settings, says so when there is no network, and the app works as before without it. Sources must be public and documented, checked before each add-on is built.

| Item | Size | Note |
|---|---|---|
| Error code texts from Bambu fetched over the network | S | Today the texts are imported from files |
| Firmware notice: "new firmware exists" per model, fetch to the firmware archive | S–M | |
| Clock (NTP) and notifications outside the local network | S | Which receivers? |
| Slicer profiles updated over the network, used only after approval | M | |

Open questions: who holds the signing key and where it is backed up; which notification receivers.

## Operation and performance

| Item | Source | Size | Note |
|---|---|---|---|
| Change the shared access codes and PrusaLink passwords; local NTP on the VLAN | Backlog 6 | S | **Priority 4.** The operator and the network |
| ghcr.io: make the two packages public, then try the one-line Docker installation on a Linux machine and on Windows without a login | Backlog 7 | S | **Priority 4.** 1.0.2 uploaded 2026-12-07 (`printfarm` and `printfarm-slicer`, amd64 and arm64). The line is tried on a Mac with a login |
| Smaller slicer image: start it in Docker and check that OrcaSlicer unpacks and slices | Backlog 7 | S | **Priority 4.** Done on the VM 2026-12-06 with the AppImage placed by hand (no route to GitHub): unpacks, slices Bambu and Prusa, keeps the project ([ghcr.md](operations/ghcr.md)). Open: the download with the network, arm64 |
| Performance step 1: the wall measures only the tiles that changed | Backlog 8 | S | Built and installed 2026-12-06 (about 11× less work per update in the simulator). Priority 1 struck by the operator: no new reading |
| Performance step 2: the server builds each tile once per update and language | Backlog 8 | S | Not needed now: the server answers in 2–5 ms (measured 2026-12-06) |
| Performance with much data: measured 2026-12-07 on simulated farms. With 800 000 log events: the Log and Statistics pages read by index and on a connection of their own (built), and the simulated printers keep a real pace. With a year of history (220 000 jobs and requests, 1.1 million job events, 300 waiting requests, 3 000 files, 1 500 stock items): the queue read every request ever made on every round, and the Jobs page and the tiles read without an index; fixed with a mark on finished requests and three indexes (built). The Stock page drew every line at once (9.5 MB with 1 500 items in four places); it now draws 200 lines at a time (0.9 MB on the same data, built). The Files page counted finished prints by reading every job (0.09 s a visit); it now reads an index (0.004 s, built). Measured and left as they are: Statistics takes 0.1 s for 30 days with 400 000 log events and 60 000 prints in the 90 days that are kept, so a pre-counted table is not needed; and the many small reads per page (two or three per printer for the tiles) take 1–2 ms a page in all. Open: on that page a line still weighs about 1.9 kB because it carries its own buttons, and the colour filter lists every colour; all of it is measured on a Mac, not on the farm's server | Operator 2026-12-07 | M | |
| Performance step 3: the queue reads only unfinished sends | Backlog 8 | S | Together with P0 no. 1 from the ChatGPT review |
| Access from outside: the VPN solution is chosen, then login from outside is turned on | Roadmap | M | The app part is built |
| Real printers placed in racks, and translations read by someone who knows the language | Phase 1 | S | The operator |
| Ukrainian edition of the installation and user documents: the three install pages, the printable USB guide, the installer's own texts and the user guide. Made so that an interpreter can correct the translation afterwards without touching the English text | Operator 2026-12-07 | L | Design round first: which documents, where the Ukrainian text lives, and how corrections come back |
| USB stick with an update on a machine without a desktop: mount the stick automatically (udev and systemd, set up by the package and by `printfarm-update install`), a clearer answer from "Check USB stick", and the USB folder on by default with `.deb`. On a desktop, `/media/<user>` is probably closed to the app's user: check | Operator 2026-12-07 | M | Proposed, on hold until the install pages are done. Needs a real stick to verify |
| X1C registered (read only), H2C model key and nozzle check confirmed | B status | S | Needs IP, serial number and access code |
| Time and memory per slicing on a Pi 5 | Slicing | S | Decides whether a Pi can slice by itself |

## Hands-on tests at the end

Everything that can be tested in the simulator is done first. These run together at the end, on test printers, with the operator's go-ahead. Results go to [compat-matrix.md](compat-matrix.md) and [operations/checklist.md](operations/checklist.md), marked simulated, verified on printer or open.

**Sorting (operator 2026-12-06).** The list below is the whole list. It is split in three, and only the first part is in [operations/visit-plan.md](operations/visit-plan.md):

- **Next visit:** start-failure reasons; a print of a file the app has sliced (with automatic re-slicing); multi-filament on P1S 3A-05, H2S 2B-05 and P2S 3B-05; manual slicing; Prusa MK4S and XL 2T; transfer and start after firmware 8.0.2; a Bambu print with "Record a timelapse" ticked.
- **Assumed from operation on the VM, not verified by a test of its own:** Docker on amd64 and the upgrade from the app; the MQTT limit together with Bambuddy; many printers at the same time (shown for 50, not 100); beta answers from the phone. The job page updating in place, the print stage and the file image are looked at in passing during the other prints. The watchdog is tried against the simulator.
- **Deferred until someone uses it:** `.deb`, Pi and arm64, the USB installer with a person without Linux knowledge, restore and rollback, cold start with WAN blocked, camera over RTSPS, Shelly, local notifications, upload of a firmware file, access over VPN, XL 5T, HT90, "Connect new printer", and clearing errors from the app (R9).

Assumed and deferred items keep their status in the checklist and the matrix. They are not written as verified on printer.

**Printing and starts**
- Transfer and start again after firmware 8.0.2 (CORE One test and test 2).
- The job page updates in place when the feeder changes (Bambu with AMS).
- K3 print stage: the L tile shows "Heating bed", "Levelling bed" before "Printing"; record the `stg_cur` numbers.
- The file image (K1) for prints started from Bambu Studio, the screen and Prusa Connect; where the 3mf is on each Bambu model; whether `refs.thumbnail` exists in PrusaLink.
- Start-failure reasons, one per case: filament runout, cancel on the screen, missing or wrong plate, a file refused at the start ([start-failure-reason.md](design/start-failure-reason.md)).
- Clear errors: Bambu `clean_print_error`, Prusa acknowledgement and "Set ready" (R9). The operator approves each attempt.
- The MQTT limit with the app and Bambuddy connected at the same time, also during a start (P2S).
- 100 real printers at the same time as Bambuddy and Prusa Connect Local.

**Slicing and multi-filament**
- Print a file the app has sliced, on one Bambu and one Prusa; a mixed group on two models.
- Automatic re-slicing: a `.gcode.3mf` for 0.4 mm queued for another nozzle or model.
- Manual slicing: a slice job that fails, "Open in OrcaSlicer" on an ordinary PC (which Orca version), fix, slice, "Upload sliced file", and the queue prints it on a test printer ([manual-slicing.md](design/manual-slicing.md)); one Bambu and one Prusa.
- The full OrcaSlicer in the browser ([orca-gui.md](design/orca-gui.md)): open it from the app on a PC and a tablet (accept the certificate), log out and see it close, then one failed slice job from the project in `to-slice` to "Use this file" and a print on a test printer.
- Slicer link ([slicer-link.md](features/slicer-link.md)) from OrcaSlicer on a PC to the app on another machine: the connection test and "Upload" across the network and over HTTPS; "Upload and print" that sends to a free test printer, with a Bambu and a Prusa profile from the app; a new key and new profiles after a revoke; "Open in OrcaSlicer" from the app on another machine.
- Multi-filament on P1S 3A-05: two AMS filaments, then AMS + external spool. Is `-1` accepted, and is `254` right?
- Multi-filament on H2S 2B-05 (load two materials first): `ams_mapping` + `ams_mapping2` accepted, the chosen slots used, the external spool value (254 or 255).
- P2S 3B-05: two AMS filaments. All three: the printer uses the slots the app chose. Adjust the ΔE limit; does Bambu allow one slot for two filaments?

**Prusa models**
- MK4S, XL, XL 2T, XL 5T and HT90: status, temperatures and job match the screen; transfer and start of one PrusaSlicer and one OrcaSlicer file; pause, resume, cancel; record firmware. Missing: a file sliced for MK4 in PrusaSlicer.
- XL 2T and XL 5T: a one-head file is accepted; what PrusaLink reports per head.
- HT90: open the IP in a browser (Mainsail/Fluidd means Klipper and its own adapter; PrusaLink means the same path).
- "Connect new printer" on a new Prusa: the ini file sets host name and fixed IP. Can it set the PrusaLink password?

**Camera and hardware**
- Camera over RTSPS with ffmpeg (P2S); H2S with "LAN-only liveview"; is there a local camera on CORE One; camera on read-only printers only after these.
- Shelly relay: status, off and on, digest login, without internet.
- Watchdog: pull the power to the server while the wall is on the TV; after 45 s the wall turns grey with the last contact time.
- Local notifications to ntfy, Gotify or Home Assistant: a test and one real notification.
- Upload of a real firmware file (Bambu over 1 GB and Prusa `.bbf`) and download again.

**Installation and update**
- `.deb` on Ubuntu 24.04, Debian 12 and 13 and Pi OS 64-bit without a network; upgrade and rollback; `apt remove`/`purge` keeps `/var/lib/printfarm`.
- Docker on the VM (amd64) and a Pi 4/5 (arm64) without a network: `sha256sum -c`, `docker load`, `healthy`, login and wall, nothing fetched from outside.
- Docker upgrade, restore and rollback; an older version against a newer database stays `unhealthy` without a restart loop.
- Cold start with WAN blocked for `.deb` and Docker, including a transfer to a test printer; note whether local DNS and NTP are needed.
- The slicer image on a Pi (arm64), and printing a file it has sliced.
- 1.0.8 on the VM: a trial installation against a copy of its database first (migrations 36 to 40, `scripts/trial_install.py`), then the update from the app and the smoke test. 1.0.8 was released 2026-12-07 before this trial; the upgrade is tried by the tests only.
- Update from the app: a package that fails on purpose rolls back to the previous tag with data.
- USB installer: a person without Linux knowledge follows the PDF guide on a Pi and an Ubuntu PC; an update while a test printer is starting waits; 32-bit Pi OS stops with the 64-bit message.
- Access from outside over VPN: login required, logged, and the switch closes at once.
- The beta test: answers from the phone with a picture, fetched with `scripts/fetch_feedback.py --ssh`.
