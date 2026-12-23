# Roadmap: open work

Only what is still open. How the built features work: [features/](features/). Requirements: [requirements.md](requirements.md). Direction and process: [direction.md](direction.md). Where 1.0 stands: [release-1.0.md](release-1.0.md).

The earlier roadmap (phases 1–5, proposals P1–P11, decisions 2026-11-23) and the backlog are in Git history: `git show 9ee8bb2:docs/roadmap.md` and `git show 9ee8bb2:docs/backlog.md`.

Size: S (one session), M (a few sessions), L (a milestone of its own). Each item gets a short design round with the operator before it is built.

## Built so far (one line)

M0–M4, status wall and UI, more models (P2S, H2S, CORE One L, X1C, H2C), file archive, multi-start, start rules, power circuits and the queue as a safety net, control from the tiles, "To maintenance", firmware overview, backup and restore, feedback, log and Attention, camera stills, floor plan, rows of racks and rack colours, statistics with any period, slicing with print quality, the full OrcaSlicer behind the app's login, the slicer link, multi-filament with AMS, the door as the ready signal, stock, projects, the Features page, the wall display, how long history is kept, remote sign-ins, self-update, `.deb`, Docker, the USB installer, the Mac and Windows installers (1.0.22–1.0.26) and the setup wizard. Fast with 1000 printers (1.0.16).

## Priority (operator 2026-12-06)

Focus: operation and quality, what the operators notice now ([direction.md](direction.md), the way forward, items 1–3). The numbers stay as chosen, so references to them still hold. New features wait until these are done.

1. ~~**Performance on the wall**~~ Struck by the operator 2026-12-06; the wall and the pages were made fast for 1000 printers in 1.0.16.
2. **A clear reason when a print does not start.** Built and simulated; each case is provoked on a test printer at the next visit ([start-failure-reason.md](design/start-failure-reason.md)).
3. **Manual slicing when automatic slicing fails.** Built and simulated ([manual-slicing.md](design/manual-slicing.md)); tried by hand at the next visit.
4. **Operation:** ~~the first public upload to ghcr.io~~ (done: the images are public, [ghcr.md](operations/ghcr.md)); the shared access codes and NTP (the operator).
5. **Hands-on tests, collected at the next visit** with the operator present. Everything that can be tested in the simulator is done first. The plan for the visit is [operations/visit-plan.md](operations/visit-plan.md): six tests, about half a day. The rest of the list at the bottom is sorted as seen in operation (counted as tested) or deferred.

Everything else below is open but not prioritized. It is taken up again when items 1–5 are done, or when the operator asks.

## Features

| Item | Source | Size | Note |
|---|---|---|---|
| The door as the ready signal: count a door cycle as Accepted in a project | Operator 2026-12-08 | S | The door itself is built ([door-ready.md](features/door-ready.md)) and releases a project printer, but the plate still needs a tap. Not tried on a printer yet |
| Slicer link, the rest: the app in OrcaSlicer's Device tab (K3), choosing a rack or a row in OrcaSlicer (K4) and loaded filament back to OrcaSlicer (K5) | Operator 2026-12-07 | M | Study: [orca-link.md](design/orca-link.md). K1 and K2 are built as the feature Slicer link ([slicer-link.md](features/slicer-link.md)). K3–K5 wait until that has been used |
| A clear reason when a print does not start: provoke each case once on a test printer | Backlog 2 | S | **Priority 2** · Built and simulated 2026-12-06 ([start-failure-reason.md](design/start-failure-reason.md)); the hands-on cases are open |
| The installer: move a `.deb` installation to Docker (I5) | Operator 2026-12-06 | M | Design: [installer-docker.md](design/installer-docker.md). I1–I4 and I6 are built; the stick tool on Windows and on a Pi is tried only in containers |
| ~~One installer per platform, Docker only~~ Built: Linux 2026-12-11; Mac (`printfarm-install-mac.command`) and Windows (`printfarm-install-windows.cmd`) in 1.0.22–1.0.26, and a stick install has been run on a real Mac and a real Windows PC | Operator 2026-12-11, 2026-12-16 | L | Design: [installer-docker.md](design/installer-docker.md#one-installer-per-platform-operator-2026-12-11) |
| Manual slicing when automatic slicing fails: try it by hand on a test printer | Operator 2026-11-26 | S | **Priority 3** · [manual-slicing.md](design/manual-slicing.md) parts A and C built 2026-12-06, simulated; the hands-on test is below |
| **P2** Maintenance by usage: counters per printer (hours, prints, errors since service), checklists per model, a notice on Attention | Proposal P2 | M | Can show spare parts from [stock](features/stock.md) |
| Send to a two-nozzle printer: match per extruder (left/right size and flow type, which trays feed which side) and refuse when unsure. **H2C built 2026-12-11** (option B, [two-extruders.md](features/two-extruders.md)); H2D, H2D Pro and X2D get the same code since 2026-12-22 (assumed, not tried on a printer) | Operator feedback 2026-12-09 (#29–#31 follow-up) | M | Design: [two-nozzle-send.md](design/two-nozzle-send.md), options A/B/C; option B was chosen and built for the H2C (2026-12-11). Open: which H2D can be the test printer. Test plan for the first H2C/H2D: [operations/test-plan-h2c-h2d.md](operations/test-plan-h2c-h2d.md) |
| **P3** Key figures in statistics: availability, MTBF, filament cost (R7) and energy from relays (R8) | Proposal P3 | M | The statistics page is built, with error types in categories (1.0.26) |
| **P5** Rest of filament and stock: spools in the AMS and on the printers, remaining amount from Bambu, consumption per job from the file, cost | Proposal P5 | M–L | [stock.md](features/stock.md) |
| **P7** Queue by finish time: avoid prints finishing at night, group per material | Proposal P7 | M | |
| **P8** Notifications and shift change: signal tower or sound per rack, shift summary | Proposal P8 | M | Decision 9 (visual only) must be reconsidered |
| Acknowledge or clear errors from the app (Bambu `clean_print_error`, Prusa "Set ready", R9) | Before beta 1 | M | Built only if the hands-on attempt works |
| Multi-filament on Prusa (MMU, INDX) and the XL heads | Multi-filament | M | After the XL tests below |
| Groups in several levels (site → room → rack → shelf) | "700 printers" 6 | M | When the farm is split into rooms |
| User settings, part 2: what the tiles show, thresholds and labels on racks | Before beta 7 | S–M | Colours on racks are built (1.0.14) |
| Camera add-on: ffmpeg as an optional add-on, and live view from the printer cameras (panel, and one camera per window of its own) | Operator 2026-12-11 | M | Plan: [camera-addon.md](features/camera-addon.md). Stills and the RTSPS certificate fix built; live view built and simulated 2026-12-20, CPU measured on a Pi 5 and a VM. Left: tries on a P2S/H2S and a P1S, the smaller remote view |
| **I** Camera with local AI (spaghetti, loose part, empty plate) | Roadmap I | L | Hardware or GPU must be measured first |
| **P4** Fire and safety, new plan | Operator 2026-11-30 | M | **Set aside.** Only if the operator asks. Needs two levels, the printer's own safety codes and a day without false alarms |
| **P10** Projects, the rest: a trial of the schema step on a copy of a production database, and use on real printers | Design P10 | S | All three phases are built and simulated (1.0.16): [features/projects.md](features/projects.md) |
| Firmware update of printers without internet | Backlog 5 | M–L | Prusa `.bbf` via PrusaLink; Bambu must be investigated |
| Quality records, phase 2: Projects link (clearing a plate ⇄ verdict, a per-project switch), first-layer photo, Prusa serial from `/api/v1/info`, Prusa planned grams, Bambu plate type from the 3MF, "different process" note in the print dialog | [features/quality-records.md](features/quality-records.md) | M | Phase 1 built |
| Quality records: import of TDP packages from TDP Builder (from pull request 1), with an upload limit at the gate, clean errors for bad input, and the package's decision shown as "stated in the package, not checked" | Operator 2026-12-11 | M | Only after an explanation, if the operator wants it |
| Quality records, phase 3: Record next print (prints not started from the app), Buddy3D RTSP camera for Prusa, editable defect list, photos added at inspection, a `records` section in backups | [design/quality-records.md](design/quality-records.md) | M | |
| PostgreSQL | "700 printers" 5 | M | Only if measurements show a need |
| "Identify printer": a button in the printer panel that blinks the chamber light (or work light) a few times, so a person at the rack can find the printer | Operator 2026-12-11 | S | **Not scheduled.** Bambu: `ledctrl` off and on, as tried on the X2D and H2C, then the light's earlier state put back. Prusa: open, there may be no light to control. Operator only; never during a print, unless the light is already on |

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
| ghcr.io: ~~make the two packages public~~, then try the one-line Docker installation on a Linux machine and on Windows without a login | Backlog 7 | S | **Priority 4.** The images are public: no login is needed to fetch them ([ghcr.md](operations/ghcr.md)). Open: the line tried without a login on Linux and Windows |
| Smaller slicer image: start it in Docker and check that OrcaSlicer unpacks and slices | Backlog 7 | S | **Priority 4.** Done on the VM 2026-12-06 with the AppImage placed by hand (no route to GitHub): unpacks, slices Bambu and Prusa, keeps the project ([ghcr.md](operations/ghcr.md)). Open: the download with the network, arm64 |
| Performance on the farm's own server: the measurements with 1000 printers (`scripts/loadtest.py`, 1.0.16) were made on a Mac | Operator 2026-12-07 | S | With 1000 simulated printers a page opens in well under a second. A Raspberry Pi 5 was measured 2026-12-20: about 800 printers ([tiles-and-control.md](features/tiles-and-control.md#a-raspberry-pi-5)). Open: a Pi 4 and the farm's VM |
| Access from outside: turn on "Access from outside the local network" on a farm and try it | Roadmap | M | The app part is built. A VPN counts as the local network by design (no VPN setting since 1.0.22), so this is for access that does not come through a VPN |
| Real printers placed in racks, and translations read by someone who knows the language | Phase 1 | S | The operator |
| Ukrainian edition, the rest: the printable USB guide and the installer's own texts | Operator 2026-12-07 | M | The user guide under Help and the documents in `docs/uk/` are translated in a round before each release ([release-checklist.md](release-checklist.md#translated-documents)) |
| USB stick with an update on a machine without a desktop: mount the stick automatically (udev and systemd, set up by the package and by `printfarm-update install`), a clearer answer from "Check USB stick", and the USB folder on by default with `.deb`. On a desktop, `/media/<user>` is probably closed to the app's user: check | Operator 2026-12-07 | M | Proposed, on hold until the install pages are done. Needs a real stick to verify |
| X1C and H2C tested on printers (2026-12-11, compat-matrix.md "H2C and X1-Carbon test"): X1C start verified; H2C model key `O1C2` confirmed; the H2C nozzle check per extruder and the H2C start remain | B status | S | H2C start needs a single-filament test file from Bambu Studio |
| Time and memory per slicing on a Pi 5 | Slicing | S | Decides whether a Pi can slice by itself |

## Hands-on tests at the end

Everything that can be tested in the simulator is done first. These run together at the end, on test printers, with the operator's go-ahead. Results go to [compat-matrix.md](compat-matrix.md) and [operations/checklist.md](operations/checklist.md), marked simulated, verified on printer or open.

**Sorting (operator 2026-12-06).** The list below is the whole list. It is split in three, and only the first part is in [operations/visit-plan.md](operations/visit-plan.md):

- **Next visit:** start-failure reasons; a print of a file the app has sliced (with automatic re-slicing); multi-filament on the P1S with AMS, the H2S with AMS and the P2S test printer; manual slicing; Prusa MK4S and XL 2T; transfer and start after firmware 8.0.2; a Bambu print with "Record a timelapse" ticked.
- **Seen in operation on the VM, so counted as tested (operator 2026-12-11):** Docker on amd64 and the upgrade from the app; the MQTT limit together with Bambuddy; many printers at the same time (shown for 50, not 100); beta answers from the phone. The job page updating in place, the print stage and the file image are looked at in passing during the other prints. The watchdog is tried against the simulator only. Where less than the whole test was seen (50 printers, not 100; the watchdog), the checklist says Partial and what remains.
- **Deferred until someone uses it:** `.deb`, Pi and arm64 (beyond the offline Docker install and the load test on a Raspberry Pi 5 in 1.0.22 and 1.0.24), the USB installer with a person without Linux knowledge, restore and rollback, cold start with WAN blocked, camera over RTSPS, Shelly, local notifications, upload of a firmware file, access from outside, XL 5T, HT90, "Connect new printer", and clearing errors from the app (R9).

What is seen in operation is written as verified in the checklist, with "Seen in operation" in the result. Deferred items keep their status there and in the matrix.

**Printing and starts**
- Transfer and start again after firmware 8.0.2 (CORE One test and test 2).
- The job page updates in place when the feeder changes (Bambu with AMS).
- K3 print stage: the L tile shows "Heating bed", "Levelling bed" before "Printing"; record the `stg_cur` numbers.
- The file image (K1) for prints started from Bambu Studio, the screen and Prusa Connect; where the 3mf is on each Bambu model; whether `refs.thumbnail` exists in PrusaLink.
- Start-failure reasons, one per case: filament runout, cancel on the screen, missing or wrong plate, a file refused at the start ([start-failure-reason.md](design/start-failure-reason.md)).
- Clear errors: Bambu `clean_print_error`, Prusa acknowledgement and "Set ready" (R9). The operator approves each attempt.
- X2D, H2D and H2D Pro (startable as "assumed" since 2026-12-22, [compat-matrix.md](compat-matrix.md)): the first start in LAN Only Mode, an X2D upload with a USB stick in it, the door bit, the camera with "LAN-only liveview", and what `device.ext_tool` reports with a laser or cutter mounted. Needs someone at the printer.
- The MQTT limit with the app and Bambuddy connected at the same time, also during a start (P2S).
- 100 real printers at the same time as Bambuddy and Prusa Connect Local.

**Two extruders (the test H2C, each print with the operator's go-ahead)**
- A start from the app on the left (spool 254), on the right with a rack nozzle (the nozzle mapping sent by the app), and on both sides ([two-extruders.md](features/two-extruders.md)).
- A refused start while the printer loads filament: the job says the printer is busy.
- The stage names 39, 64, 72, 74 and 75 on the tile against the printer's screen, and what stage 54 is.

**Slicing and multi-filament**
- The H2S with the external spool in Bambu Studio's form (`ams_mapping` `[-1]`, `ams_mapping2` 255) has been sent since 1.0.20 without a test on a printer, and is still not confirmed on one (operator 2026-12-11: watch the first H2S starts on the farm instead). Watch, for a start from the external spool alone and for one from the AMS with the external spool: the job log says "The printer shows the job", the printer passes the first filament change (it does not stop in stage 4, changing filament, or report `07FF_C006`), and the colour comes from the spool the app chose. If a start stops there: cancel it on the printer, tick "Read-only" for the H2S printers in Settings › Printers so the app starts nothing more on them, and start from Bambu Studio meanwhile. The fix is one line: take H2S out of `STUDIO_FORM_MODELS` in `app/domain/slots.py`, which brings back exactly the H2S start commands from before (a test holds them); the H2S printers stay read-only until a release with it is installed.
- A start from an AMS HT is allowed without a test on a printer (operator 2026-12-11): the app sends it as Bambu Studio counts it, `ams_mapping` 128 (its unit id) and, on H2S, H2C and H2D, `ams_mapping2` 128/0. Watch the first AMS HT start on the farm: the job log says "The printer shows the job", the printer feeds from the AMS HT and does not stop at the first filament change, and the colour is the AMS HT's. If it stops: cancel it on the printer and choose another slot for those jobs until it is fixed (`app/domain/feeders.py`).
- Print a file the app has sliced, on one Bambu and one Prusa; a mixed group on two models.
- Automatic re-slicing: a `.gcode.3mf` for 0.4 mm queued for another nozzle or model.
- Manual slicing: a slice job that fails, "Open in OrcaSlicer" on an ordinary PC (which Orca version), fix, slice, "Upload sliced file", and the queue prints it on a test printer ([manual-slicing.md](design/manual-slicing.md)); one Bambu and one Prusa.
- The full OrcaSlicer in the browser ([orca-gui.md](design/orca-gui.md)): open it from the app on a PC and a tablet (accept the certificate), log out and see it close, then one failed slice job from the project in `to-slice` to "Use this file" and a print on a test printer.
- Slicer link ([slicer-link.md](features/slicer-link.md)) from OrcaSlicer on a PC to the app on another machine: the connection test and "Upload" across the network and over HTTPS; "Upload and print" that sends to a free test printer, with a Bambu and a Prusa profile from the app; a new key and new profiles after a revoke; "Open in OrcaSlicer" from the app on another machine.
- Multi-filament on the P1S with AMS: two AMS filaments, then AMS + external spool. Is `-1` accepted, and is `254` right?
- Multi-filament on the H2S with AMS (load two materials first): `ams_mapping` + `ams_mapping2` accepted, the chosen slots used, the external spool value (254 or 255).
- P2S test printer: two AMS filaments. All three: the printer uses the slots the app chose. Adjust the ΔE limit; does Bambu allow one slot for two filaments?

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
- Docker on an amd64 server and a Pi 4/5 (arm64) without a network: `sha256sum -c`, `docker load`, `healthy`, login and wall, nothing fetched from outside. Done in 1.0.22 from a USB-stick folder without internet on a Raspberry Pi 5 (Debian 13) and on two amd64 virtual machines (Ubuntu, and Debian 13 from DVD). Open: a Pi 4.
- Docker upgrade, restore and rollback; an older version against a newer database stays `unhealthy` without a restart loop.
- Cold start with WAN blocked for `.deb` and Docker, including a transfer to a test printer; note whether local DNS and NTP are needed.
- The slicer image on a Pi (arm64), and printing a file it has sliced.
- Before an update with new migrations on a farm's server: a trial installation against a copy of its database (`scripts/trial_install.py`), then the update from the app and the smoke test.
- Update from the app: a package that fails on purpose rolls back to the previous tag with data.
- USB installer: a person without Linux knowledge follows the PDF guide on a Pi and an Ubuntu PC; an update while a test printer is starting waits; 32-bit Pi OS stops with the 64-bit message.
- Access from outside the local network (not through a VPN, which counts as the local network): login required, logged, and the switch closes at once.
- The beta test: answers from the phone with a picture, fetched with `scripts/fetch_feedback.py --ssh`.
