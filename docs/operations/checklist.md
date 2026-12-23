# Checklist for operator tests (step 9)

The tests on real printers and machines, collected from the test list in [roadmap.md](../roadmap.md). Each item has one status:

- **Verified:** tested on a real printer or machine, and everything worked. What is seen working in daily
  operation on the farm counts as tested (operator 2026-12-11); such a result says "Seen in operation".
- **Partial:** tested on a real printer, but something remains (stated in the result).
- **Simulated:** built and tested against the simulator. Not tried on a real printer yet.
- **Open:** not tested yet, or waiting for something (stated in the result).
- **Removed:** the feature was taken out of the app. The row is kept so that the numbers stay the same.

Prints are only started on the test printers below, and only after the operator's go-ahead for each start. The
same names are used in [visit-plan.md](visit-plan.md).

| Name | Model | Use |
|---|---|---|
| P1S test printer | P1S | Prints |
| P1S with AMS | P1S (AMS) | Prints |
| P2S test printer | P2S (AMS) | Prints |
| Read-only P2S | P2S | Reading only |
| H2S test printer | H2S | Prints |
| H2S with AMS | H2S (AMS) | Prints |
| H2C test printer | H2C | Prints from 2026-12-11 |
| CORE One test, CORE One test 2 | CORE One | Prints |
| CORE One L | CORE One L | Reading only |

## Reading from the printers (no commands)

| # | Test | Printer | Status | Result |
|---|---|---|---|---|
| 1 | **The file image (K1)**: shown for prints started outside the app | All that are printing | Verified | Seen in operation (operator 2026-12-11: what is seen in operation counts as tested): the file image is looked at in passing during the farm's prints. 2026-11-26: shown for the H2S test printer, the P1S test printer, the read-only P2S and both CORE One, also during a print without disturbing it. **P2S and H2S** report `/data/Metadata/plate_1.gcode` as the job file when the job is sent from Bambu Studio: the file is in internal storage and cannot be read over FTPS (`/data`, `/cache`, `/model` and `/sdcard` are empty). Then no image is shown, and no error. The image on H2S came from an earlier print of the same file. **The H2C test printer** does not report a job name. Remaining: a print started from the screen (the file on the memory card) |
| 2 | PrusaLink gives the file image | CORE One test and test 2 | Verified | 2026-11-26: the image is fetched for both during a print |
| 3 | **Camera over port 6000**: an image is shown | P1S test printer | Verified | Observed in use (2026-11-29: camera image fetched). 2026-11-26: JPEG 1280 × 720 in 1.9 s during a print. The certificate was checked against the stored MQTT certificate (otherwise no image comes). Remaining: that Bambu Handy shows an image at the same time |
| 4 | **H2S**: message that local camera view is off, then an image after "LAN-only liveview" is switched on | H2S test printer | Partial | 2026-11-26: the message is shown. Remaining: switch on "LAN-only liveview" and fetch an image (needs ffmpeg, see 5) |
| 5 | **Camera over RTSPS** with ffmpeg on the server | P2S | Open | 2026-11-26: the P2S test printer has "LAN-only liveview" off, and the app says so correctly. Remaining: an image over RTSPS with ffmpeg from the camera add-on (Settings › Add-ons, [camera-addon.md](../features/camera-addon.md)) and "LAN-only liveview" on |
| 6 | CORE One: is there a local camera image? | CORE One test | Verified | 2026-11-26: no. `GET /api/v1/cameras` gives 404 on both CORE One (fw 6.8.1). The app shows "no camera", which is correct |
| 7 | Camera on read-only printers | – | Open | Switched on only after 3–5 |
| 8 | **K3 print stage**: the card (L) shows "Heating the bed", "Levelling the bed" etc. before "Printing" | Bambu test printer | Verified | Seen in operation (operator 2026-12-11: what is seen in operation counts as tested): the print stage on the tile during the farm's prints. Seen at new starts on the farm. In the middle of a print, all Bambu printers show no stage, as expected |
| 9 | MQTT limit: the app and Bambuddy connected at the same time, also during a start | P2S | Verified | Seen in operation (operator 2026-12-11: what is seen in operation counts as tested): the app and Bambuddy are connected to the farm's printers at the same time. |
| 10 | 100 real printers at the same time with Bambuddy and Prusa Connect Local | The farm | Partial | Seen in operation (operator 2026-12-11: what is seen in operation counts as tested): the farm with Bambuddy; 50 printers at the same time are shown. Remaining: 100 printers, and Prusa Connect Local alongside. |

## Start and queue (operator present, go-ahead per start)

| # | Test | Printer | Status | Result |
|---|---|---|---|---|
| 11 | Start now and multi-start: one idle printer starts after plate confirmation. Two idle with 1 per round and 2 min between | Test printers | Verified | Observed in use (2026-11-27 on a test printer: send started. B11 2026-11-27 on two test printers: same file started on several printers). |
| 12 | The queue as a safety net: a send starts after "Send anyway", and a send is stopped with a hold when the printer starts something else. (The first form of this test, with copies, a 5-minute waiting time and "Plate cleared", described features removed 2026-11-28) | Test printers | Verified | Observed in use (2026-11-29 on the P1S test printer: started after "Send anyway". B13 2026-11-29 on the P1S test printer: send stopped because the printer started something else). |
| 13 | Automatic slicing: a file sliced by the app is printed on one Bambu and one Prusa. Mixed group with a source file on two models | Test printers | Simulated | Sliced with real OrcaSlicer 2.5.2, not printed |
| 14 | Automatic re-slicing: `.gcode.3mf` for 0.4 mm queued for a printer with another nozzle or model | Test printers | Simulated | Sliced with real OrcaSlicer 2.5.2, not printed |
| 15 | Transfer and start again after firmware 8.0.2 | CORE One test and test 2 | Simulated | |
| 16 | A job from the app ends FINISHED and the printer goes back to idle. (Waiting for an acknowledgement on the screen was removed 2026-11-28) | P2S test printer, CORE One test 2 | Verified | Observed in use (2026-11-24 on the P1S test printer: job from the app finished). |
| 17 | A stop after a cancel is shown as idle, and the next send warns that part of a print may be left on the plate | P2S | Verified | Observed in use (2026-11-24 on P2S (second): job from the app was cancelled). |
| 18 | The job page updates in place (the feeder field changes while the job waits) | Bambu with AMS | Verified | Seen in operation (operator 2026-12-11: what is seen in operation counts as tested): the job page during the farm's prints. |

## Printer control (the operator approves each command)

| # | Test | Printer | Status | Result |
|---|---|---|---|---|
| 19 | Pause and resume on selected printers from the action bar. Read-only printers are skipped | Two test printers that are printing | Verified | Observed in use (2026-11-24 on CORE One test 2: pause and resume). |
| 20 | "To maintenance" with a print in progress: it continues, and a new start is blocked | Any test printer | Verified | Observed in use (2026-11-24 on CORE One test 2: maintenance on and off). |
| 21 | Clear an error from the app: Bambu `clean_print_error` and Prusa acknowledgement (attempt, not documented) | P2S test printer, CORE One test 2 | Open | |
| 22 | Prusa "To idle" (end job): does it exist in PrusaLink? (R9) | CORE One test 2 | Open | |
| 23 | Safety alarm: pause is sent, the alarm bar is shown on the TV, no false alarms over a day | – | Removed | The alarm was removed from the app 2026-11-28 and is reconsidered in the roadmap |
| 24 | Upload of a real firmware file (Bambu over 1 GB and Prusa .bbf), and download again | – | Simulated | |

## Card proposals K7–K12 (built 2026-11-26)

| # | Test | Printer | Status | Result |
|---|---|---|---|---|
| 36 | **K7 fans**: the panel shows part cooling, side fan, chamber and hotend in percent (Bambu) and rpm (Prusa), and the values follow the printer's screen | P1S, P2S test printer, CORE One test | Partial | 2026-11-26: shown in the app for all Bambu printers (four fans in percent) and both CORE One (part cooling and hotend, about 3,300 and 8,000 rpm). Remaining: compare with the printer's screen |
| 37 | **K8 feeders and K value**: all feeders with type and K value, and the one in use marked "in use" | P1S (external spool), Bambu with AMS | Partial | 2026-11-26: K 0.040 on the P1S external spool. **H2C** (fw 01.01.05.00) does not send a K value for the AMS slots or the external spools (only `cali_idx: -1`), so the app shows no K value there, which is correct. Remaining: AMS with K value on a P1S or X1 |
| 38 | **K9 chamber light**: off and on from the panel, also H2S with two lights | P1S, H2S test printer | Verified | Observed in use (2026-11-26 on the P1S test printer: chamber light controlled). 2026-11-26, P1S during a print: off and on again. The printer acknowledged in under 0.2 s, and the status showed the new light after about 3 s. Remaining: H2S with two chamber lights |
| 39 | **K9 speed**: silent, standard, sport and ludicrous during a print. The printer switches, and the panel shows the new level | Bambu test printer that is printing | Verified | Observed in use (2026-11-26 on the P1S test printer: speed changed). 2026-11-26, P1S during a print: Silent (50 %) and back to Standard (100 %), seen in the status after about 4 s. The print continued. Sport and Ludicrous have not been tried on a real print |
| 40 | **K10 Stop on the XL card**: the button is shown only on XL, asks for confirmation and cancels | Test printer that is printing | Verified | Observed in use (2026-11-24 on the P2S test printer: cancelled from the app). |
| 41 | **K11 files on the printer**: the list shows the files on the memory card (Bambu) and USB (Prusa). "Print" fetches the file to the archive, and the ordinary start works | P2S test printer, CORE One test | Verified | Observed in use (2026-11-26 on CORE One test: file fetched from the printer). 2026-11-26, reading only, during a print: the list is fetched in under 1.5 s from the P2S test printer, the P1S, the H2S and both CORE One. Fetching from Bambu: 0.2–13 MB in 1.4–5.6 s, the whole file correct (also over several chunks with REST). Prusa sends only about 20 KB/s during a print (13.9 MB took 707 s), so fetching now runs in the background with progress. **In the app against CORE One test:** 1.9 MB fetched in 97 s with progress in the panel, and the file opened in the archive with the printer selected. The check correctly said the file is sliced for CORE One L. Nothing was started. Remaining: starting a file that fits |
| 42 | **K12 operating hours**: the counter runs during a print and stands still otherwise. The starting value from the printer's screen is entered and shown as a total | All test printers | Simulated | |

## Equipment in the farm

| # | Test | What | Status | Result |
|---|---|---|---|---|
| 25 | Shelly relay: status, off and on, digest login, without internet | Shelly on site | Simulated | |
| 26 | The smoke detector contact gives an alarm, and "cut power on alarm" cuts the power | – | Removed | The smoke input and "cut power on alarm" were removed from the app 2026-11-28 and are reconsidered in the roadmap. The relays can still be read and switched (test 25) |
| 27 | Local notifications: test notification and one real notification when a test printer finishes | ntfy, Gotify or Home Assistant in the farm | Simulated | Tried against a local receiver on the development machine |
| 28 | Watchdog: pull the power to the server. After 45 s the wall turns grey with the time of the last contact | The server and the TV | Partial | Tried against the simulator. Remaining: pull the power to the server on the farm. |
| 29 | Remote access over VPN: login is required, logged, and the switch closes at once | VPN when chosen | Open | VPN solution not chosen |

## Installation and operation

| # | Test | What | Status | Result |
|---|---|---|---|---|
| 30 | `.deb` on Ubuntu 24.04, Debian 12 and 13 and Pi OS 64-bit, without network | One machine or VM per system | Simulated | The package is checked, and the app is started the way the package starts it, on Mac |
| 31 | `.deb` upgrade and rollback | One machine with data | Simulated | |
| 32 | `.deb` removal keeps `/var/lib/printfarm` | One machine | Simulated | |
| 33 | Docker on the Ubuntu VM (amd64) and a Pi (arm64), without network: `docker load`, `docker compose up -d`, `healthy` | One VM and one Pi | Partial | Seen in operation on amd64 (operator 2026-12-11: what is seen in operation counts as tested): the farm runs on Docker on the Ubuntu VM. A Pi (arm64) is deferred until someone uses it. 2026-11-26, the Ubuntu VM (Ubuntu 26.04, Docker Compose v5.7, amd64): `sha256sum -c` and `docker load` accept the image (made without Docker), `docker compose up -d` gives `healthy` after 6 s. Data moved from the Mac (database, key, file archive). All six printers that were on were connected with status, file image, fans, operating hours and camera (P1S). The browser fetches only from the VM, and no Server header. Port 8000 is used by Bambuddy on the VM, so the app uses 8100. Remaining: Pi (arm64), and that the VM has no clock synchronisation (`timedatectl`: "synchronized: no") |
| 34 | Cold start without WAN for `.deb` and Docker: start-up, login, browser assets, file transfer and status | Test printer, WAN blocked | Open | Note whether local DNS and clock synchronisation are needed |
| 35 | Docker upgrade, restore and rollback | One machine with data | Partial | The upgrade from the app is seen in operation (operator 2026-12-11: what is seen in operation counts as tested). Restore and rollback are deferred until someone uses them. |
