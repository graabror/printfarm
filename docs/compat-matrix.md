# Compatibility matrix

Each model and firmware version gets its own row. The status of each column is one of these:

- **simulated**: covered by automated tests against a fake printer or anonymised samples
- **verified on printer**: checked physically by the operator with the operator test
- **open**: not tested

Run the relevant tests again after firmware changes.

| Model | Firmware | Local mode | Status | Transfer | Start | Date | Note |
|---|---|---|---|---|---|---|---|
| Bambu Lab P1S | 01.10.00.00 | LAN Only Mode | verified on printer | verified on printer (the app, 2026-11-23) | verified on printer (`file:///sdcard`, the app, 2026-11-23; see "Milestone 3") | 2026-11-23 | 0.6 mm nozzle. Operator test M2 passed: state, progress, time remaining, job, pause, error codes and nozzle match the screen |
| Prusa CORE One L | 6.8.1+16182 | PrusaLink | verified on printer | verified on printer (one-off script, not the app yet) | open | 2026-11-22 | Part C and A3 passed. **In production from 2026-11-22, not used for testing** |
| Prusa CORE One | 6.8.1+16182 | PrusaLink | verified on printer. A3 and C accepted from CORE One L (same firmware) | verified on printer (the app, 2026-11-23) | verified on printer (the app, 2026-11-23; see "Milestone 3") | 2026-11-23 | Test printer for Prusa. 0.4 mm. The API does not report the model; it is confirmed by the operator |
| Bambu Lab P2S | 01.01.02.00 / 01.03.00.00 | LAN Only Mode | verified on printer (filament, material lock) | verified on printer (P2S test printer, fw 01.01.02.00) | verified on printer (`ftp:///`, start observed, pause gives a note) | 2026-11-24 | Model key `N7` confirmed from a sliced file. Test printer: the P2S test printer (0.6 mm, from 2026-11-24). The other P2S is read-only |
| Bambu Lab X1C | 01.11.02.00 | LAN Only Mode | verified on printer (one-off scripts, not the app yet): status, light, pause, resume, stop | verified on printer (one-off script, FTPS) | verified on printer (`file:///sdcard`, external spool, job name on the screen; one-off script) | 2026-12-11 | The X1C test printer, from 2026-12-11, 0.4 mm `HX01`, no AMS. Model key `BL-P001` confirmed from sliced files. See "H2C and X1-Carbon test" below |
| Bambu Lab H2S | 01.03.00.00 | LAN Only Mode | verified on printer (filament) | verified on printer (426 after STOR accepted with SIZE) | verified on printer (`ftp:///`, start observed) | 2026-11-23 | Test printer H2S, 0.6 mm. Model key `O1S`. ASA |
| Bambu Lab H2C | 01.01.05.00 | LAN Only Mode | verified on printer (test printer, 2026-12-11) | verified on printer (`ftp:///`) | verified on printer from a script (left, and both sides with the nozzle mapping); from the app simulated | 2026-12-11 | Assumed since 2026-12-11: start per side ([two-extruders.md](features/two-extruders.md)). Model key `O1C2` confirmed with a Bambu Studio 02.09.01.70 file. Two extruders and a nozzle rack. See "H2C and X1-Carbon test" below |
| Bambu Lab X2D | 01.02.00.00 | Bound to a Bambu account (not LAN Only Mode), reached over a VPN | recorded (capture script): status, nozzles, AMS, lights; light off and on verified | open (FTPS login and listing verified; upload refused with `553` without a USB stick) | open | 2026-12-11 | The model stays read-only in the app. Two fixed nozzles, no rack; three AMS units behind a filament switch. See "X2D test" below |

## H2C and X1-Carbon test (2026-12-11)

Run with stand-alone scripts against the two test printers (never a second app), the operator at the printers.
Recordings in `tests/fixtures/bambu/real/` (`h2c_01.01.05.00_*`, `x1c_01.11.02.00_*`), checked in
`tests/test_real_captures_h2c_x1c.py`. Prints were started on the screen by the operator, except the X1C start.

| Finding | Model | Result | Status |
|---|---|---|---|
| Light (`ledctrl`): echo `success` per light; H2C needs `chamber_light` and `chamber_light2` | Both | The light followed within about 1.5 s | **verified on printer** (operator saw it) |
| Pause and resume while idle | Both | Echo `FAIL`, reason `ERROR STATE` (capitals); the app reads results in lower case | verified on printer |
| Speed level during the preparation stages | Both | Echo `SUCCESS`, but `spd_lvl` stays 2. Not tried while layers print | partial |
| Pause, resume, stop during a print | Both | Echo `SUCCESS`; `PAUSE` within 1.5 s, `RUNNING` again; stop gives `FAILED` with `PRINT_ERROR_0300_400C` for about 5–20 s | **verified on printer** |
| Start from a script: FTPS upload, then `project_file` with `file:///sdcard/<name>`, external spool | X1C | Printed, with the job name on the screen | **verified on printer** |
| Start from a script on the left extruder, external spool 254, `ftp:///<name>` | H2C | With the app's mapping today (`use_ams` false, `ams_mapping` empty): accepted, then held in stage 4 (changing filament) with `PRINT_ERROR_07FF_C006` (`07FF_8006` while paused). With Bambu Studio's mapping for an external spool (`ams_mapping` `[-1]`, `ams_mapping2` `[{"ams_id": 254, "slot_id": 0}]`): echo `SUCCESS`, stages 29, 13, 74, 72, 4, 54, 39, 8, left extruder active. A file sliced in the Bambu Studio GUI printed its first layer; a file sliced with the Bambu Studio 02.09.01.70 command line laid its purge line and then no filament (cause not found) | **verified on printer** (Studio file) |
| Start refused while the printer loads filament (`ams_status` 263) | H2C | Echo `FAIL`, reason `ERROR STATE`; the same start went through once loading had ended | **verified on printer** |
| `get_auto_nozzle_mapping` (the request Bambu Studio sends before a start on the right extruder), then `project_file` with `nozzle_mapping` | H2C | Five PLA, one on the left from spool 254 and four on the right from the AMS, four nozzle groups on the right. The printer answered one position per filament: `[16, 1, 17, 16, 17, -1, …]` (1 = left, 16 and 17 = rack places). The start with that mapping was accepted; the printer swapped the right hotend in the preparation (seen in `device.nozzle.exist` and `holder.stat`) and went to stage 39 with no prompt. Stopped before the first colour change | **verified on printer** |
| Top-level `nozzle_diameter`/`nozzle_type` (0.8, `HH01-0.8`) differ from the mounted nozzles (0.4 `HS01` both, confirmed on the screen) | H2C | The nozzle check must use `device.nozzle.info` through `extruder.info[].hnow` | **verified on printer** |
| A file from Bambu Studio puts four filaments on four nozzles of the right extruder (`<nozzle>` elements, `filament_maps` `2 2 2 2`) | H2C | A multi-colour print changes hotends from the rack; the start needs Bambu Studio's nozzle mapping | seen in a file |
| Stage numbers 54 (X1C, "Homing toolhead" on the screen), 39, 72 and 74 (H2C) | Both | Shown as "Stage N" until 2026-12-11; 39, 72 and 74 now named after Bambu Studio's stage list; 54 stays "Stage 54" (Bambu Studio says waiting for the bed, the X1C screen said homing) | verified on printer; the names not checked against the screen |
| X1C firmware 01.11 sends the chamber temperature only in `device.ctc`, not `chamber_temper` | X1C | Read correctly (27 °C) | recorded |
| Filament unload prompt: `PRINT_ERROR_07FF_C003` and `HMS_07FF_2000_0002_0004` while unloading | X1C | Cleared when the spool was out | recorded |
| Camera: RTSPS port 322 answers only with "LAN-only liveview" on; H.264 with Digest authentication | Both | Not fetched as an image (no ffmpeg on the test machine) | partial |
| FTPS: vsFTPd; print files in the root; `/sdcard` empty | Both | As on P2S and H2S | verified on printer |

## X2D test (2026-12-11)

Read only, from the Mac over a VPN, with the printer bound to a Bambu account (not in LAN Only Mode). Recordings
in `tests/fixtures/bambu/real/` (`x2d_01.02.00.00_*`), checked in `tests/test_real_captures_x2d.py`. Besides `get_version` and
`pushall`, the operator approved one light test and one upload of a small text file (no print, no motion).

| What | Result | Status |
|---|---|---|
| MQTT 8883 and FTPS 990 with the LAN access code while bound to the account | Login accepted on both; the same certificate on both ports | **verified on printer** |
| Over the VPN | TCP connect about 47 ms, ping 45–157 ms; FTPS passive data port works; a listing takes about 0.4 s | **verified on printer** |
| Light (`ledctrl` `chamber_light`) off, then back on, while bound to the account | Echo `success` in about 0.1 s; `lights_report` followed within about 2.5 s; the light was left as it was | **verified on printer** |
| FTPS upload of a small text file to the root, without a USB stick | `553 Could not create file`; nothing was left on the printer. The FTPS root holds only `.` and `..`, and no folder can be entered (`/sdcard`, `/userdata`, `/media` and others give `550`): the 1 GB internal memory is not reached over FTPS. Bambu Studio's device file marks the X2D, like the H2S and P2S, as able to print without storage (`support_print_without_sd`), which Studio does by its own route, not FTPS. So the app, which sends by FTPS, needs a USB stick in an X2D (to be confirmed with one in it) | **verified on printer** (refusal) |
| Camera, RTSPS 322 | Port closed: "LAN-only liveview" is off (`rtsp_url` empty) | open |
| Status messages | A full status message (about 13 KB) about every 1.2 s, also when idle; no short delta messages | recorded |
| Nozzles | Two fixed nozzles, `device.nozzle.info` ids 0 and 1, `exist` 3, no `holder`: no rack. New flow-type codes `HH05` and `HS05`. Top-level `nozzle_diameter`/`nozzle_type` are extruder 0's. Bambu Studio 02.09.01.70's device file for `N6` names id 0 "Auxiliary" and id 1 "Main" where the H2D and H2C have "Right" and "Left", and its machine profile puts the Direct Drive extruder (the main one, left on the printer) first and the Bowden second: the same numbering as the H2C (0 = right, 1 = left). Nozzle range 0–300 °C (H2D 350) | recorded; from Bambu Studio's files, not seen at the printer |
| AMS | Two AMS 2 Pro and an AMS HT (unit id 128), all with bits 8–11 of `info` = 0xE: behind the filament switch (`device.fila_switch`, module "Filament Track Switch"), so no unit belongs to one side. Two external spools, 254 and 255, in `vir_slot`. The app reads the AMS HT as `ams:512`, "AMS HT 1", and it can be chosen as a feeder; a print from it is allowed but not tried (`ams_mapping` 128 and `ams_mapping2` 128/0 as Bambu Studio counts it; allowed untested by the operator 2026-12-11, VERIFY) | recorded |
| Chamber | Only in `device.ctc.info.temp`; no `chamber_temper`. Read from there (24 °C in the recording), as on H2S, H2C, P2S and X1C | recorded |
| Lights | `chamber_light` and `work_light` in `lights_report` | recorded |
| Storage | `sdcard` false and the FTPS root empty: the X2D takes a USB stick, and none was in it. 1 GB internal memory for timelapses (`device.cam`) | recorded |
| Door | `stat` `0x248000`, door bit `0x00800000` clear; not tried with the door open | open |
| Extra devices in the report | `laser`, `fourth_axis`, `ext_tool`, `airduct`, `screen` | recorded |

## The door (2026-12-08)

Read-only measurement with the door opened by hand ([design/door-ready.md](design/door-ready.md)): the H2S (idle) and
the P2S (printing), firmware 01.03.00.00, report the door in `stat` bit `0x00800000` within about a second.
`home_flag` does not change. A CORE One (firmware 8.0.2, PrusaLink 2.1.2) reports no door. H2C, P1S, MK4S and XL
are not measured or have no door. The door signal is offered only for H2S and P2S
([features/door-ready.md](features/door-ready.md)).

## Camera (2026-12-22)

What has been seen of the camera picture on a printer, through the app ([camera-addon.md](features/camera-addon.md),
[camera-and-remote.md](features/camera-and-remote.md)).

| Model | Way | Still picture | Live view |
|---|---|---|---|
| P2S | RTSPS 322, the camera add-on | verified on printer (2026-12-20) | verified on printer (2026-12-20, 1.0.25): panel, tile picture and camera window, 5 pictures/s, several viewers at once |
| H2C | RTSPS 322, the camera add-on | not recorded | verified on printer (2026-12-20, 1.0.25) |
| P1S | Port 6000 | verified on printer (2026-11-29) | open |
| X1, H2S, H2D, P1P, A1, A1 mini | | open | open |

## Overview: all models and what is verified (2026-12-06)

Each model has three things that can be confirmed: the **key** the file check uses, the **interface** (status, transfer, start) and the **start** on a real printer. The levels for the key:

- **file**: read from a file sliced in the slicer (the operator's files, or a test cube sliced on the Mac 2026-12-06)
- **profile file**: read from the slicer's own profiles, not from a sliced file. Bambu Studio 02.09.01.70 (`model_id`), PrusaSlicer 2.9.7 with PrusaResearch 2.5.18 and PrusaProHT 1.1.1 (`printer_model`), OrcaSlicer 2.5.3 (`M862.3 P "…"`)

PrusaSlicer's command line could not be used for test cubes: it makes files with the default settings ("- default FFF -") without saying so when the printer profile is not installed, and otherwise uses the printer last selected in the program. That is why keys only from PrusaSlicer are marked "profile file", except where the operator sliced the file.

### Bambu Lab

| Model | Support level | Key | Key confirmed | On printer |
|---|---|---|---|---|
| P1S | tested | `C12` | file | **verified**: status, transfer, start |
| P2S | tested | `N7` | file | **verified**: status, transfer, start |
| H2S | tested | `O1S` | file | **verified**: status, transfer, start |
| X1C | assumed | `BL-P001` | file | status, pause, resume, stop, transfer and start verified on the X1C test printer from one-off scripts (2026-12-11); from the app open |
| X1, X1E, P1P, A1, A1 mini | assumed | `BL-P002`, `C13`, `C11`, `N2S`, `N1` | profile file | open |
| H2C | assumed | `O1C2` | file | start per side built and simulated; the start commands verified on the test printer from a script (2026-12-11) |
| X2D | assumed (2026-12-22) | `N6` | profile file | status recorded 2026-12-11 (read only); start simulated, not tried on a printer |
| H2D, H2D Pro | assumed (2026-12-22) | `O1D`, `O1E` | profile file | start simulated, not tried on a printer |
| A2L, H3C | read-only | `N9`, `N10` | profile file | open |

All 15 models in Bambu Studio 02.09.01.70 are added.

### Prusa (PrusaLink)

| Model | Support level | Keys | Key confirmed | On printer |
|---|---|---|---|---|
| CORE One | tested | `COREONE` | file | **verified**: status, transfer, start |
| CORE One L | tested | `COREONEL` | file | **verified**: status and transfer (one-off script, 2026-11-22). Start not tried, the printer is in production |
| MK4S | assumed | `MK4S` | file (PrusaSlicer and Orca) | **verified**: status, temperatures and transfer from the app (prusa-mk4, fw 6.5.7, 2026-12-06, not started; slow Wi-Fi, see below). Start open |
| XL 2T | assumed | `XLP2T`, `XL2IS`, `XL2`, `XL` | `XLP2T` file (PrusaSlicer), `XL` file (Orca), the rest profile file | **verified**: status, temperatures and transfer from the app (prusa-xl, 2026-12-06, not started). Start open |
| MK4 | assumed | `MK4IS`, `MK4` | `MK4` file (Orca), `MK4IS` profile file | open |
| XL | assumed | `XLIS`, `XLP1T`, `XL` | `XLIS` file (PrusaSlicer), `XL` file (Orca), `XLP1T` profile file | open |
| XL 5T | assumed | `XLP5T`, `XL5IS`, `XL5`, `XL` | `XLP5T` file (PrusaSlicer), `XL` file (Orca), the rest profile file | open |
| MINI (also MINI+) | assumed | `MINIIS`, `MINI` | `MINI` file (Orca), `MINIIS` profile file | open |
| MK3.5 (also MK3.5S) | assumed | `MK3.5` | file (Orca) | open |
| MK3.9, MK3.9S | assumed | `MK3.9`, `MK3.9S` | profile file | open |
| HT90 | assumed | `HT90` | file (PrusaSlicer) | open. Klipper-based; that PrusaLink answers is not confirmed |
| HT90 HT (High Temp) | assumed | `HT90_HT` | profile file | open. As HT90 |

"Assumed" means full control in the app, but not tested on a printer (operator 2026-12-06). During development, Claude starts prints only on test printers after the operator's go-ahead.

### Transfer to MK4S and XL 2T (2026-12-06)

| Printer | File | Result |
|---|---|---|
| prusa-xl (XL 2T) | Test cube from OrcaSlicer 2.5.3 (`XL`, PLA, 199 KiB) | **OK** from the app (beta.10.202): transferred and confirmed on the printer, not started. Direct measurement: 32 KiB/s over Wi-Fi |
| prusa-mk4 (MK4S, fw 6.5.7) | `mk4s.bgcode` from PrusaSlicer 2.9.7 (2.7 MB) | First on beta.10.202: **failed** twice, first `ReadError` (the printer broke the connection), then `WriteTimeout` after 146 s. The app cleaned up, and the USB stick was empty afterwards. Direct measurement with 252 KiB: 0.8 KiB/s (298 s), below the app's lower limit of 20 kB/s at the time. After the limit was cut to 1 KiB/s (`upload_timeout_s`, commit 604bc3f), on beta.10.204: **OK** from the app, transferred and confirmed in 882 s (about 3 KiB/s), not started |

After the measurement, the test file `pf-fartstest.gcode` was left on prusa-mk4 as "File is busy" (409) and could not be deleted over PrusaLink, probably because the screen showed the preview of the new file. The operator unlocked the printer on the screen.

Simulated: the transfer timeout in `tests/test_prusa_models.py`. Physically verified: transfer only, on both printers.

### Not added

| Models | Why |
|---|---|
| The MMU3 variants (MK4, MK4S, MK3.9, MK3.5, CORE One and One L with MMU3) and CORE One / One L INDX 4T and 8T | Several filaments per job. Mapping to slots and heads is not built for Prusa (operator 2026-12-06) |
| MK3S/MK3S+, MK3, MK2.5S, MK2.5, MK2S | PrusaLink runs on a Raspberry Pi with an older interface. Must be tested separately (operator 2026-12-06) |
| Prusa Signature Oak (`COREONEOAK`) | Not assessed yet |
| Other brands in OrcaSlicer (Creality, Voron, Anker and others) | The app can only connect to Bambu Lab (MQTT and FTPS) and Prusa (PrusaLink) |

## Support level per Bambu model (operator 2026-11-24)

Decided after three tested Bambu models (P1S, P2S and H2S). They use the same local interface: MQTT 8883, FTPS 990 and the access code. The model keys are taken from `model_id` in Bambu Studio 02.09.00.74 (`profiles/BBL/machine`). The four keys confirmed with a file (C12, N7, O1S, BL-P001) match Studio. The level is in `support` in `app/models.py`.

| Level | Models (key) | What the app does |
|---|---|---|
| Tested | P1S (`C12`), P2S (`N7`), H2S (`O1S`) | Everything; the material is confirmed by the printer |
| Assumed | X1C (`BL-P001`), X1 (`BL-P002`), X1E (`C13`), P1P (`C11`), A1 (`N2S`), A1 mini (`N1`) | One nozzle. Start URL `file:///sdcard` like P1S (an X1C started with it from a script, 2026-12-11). Slot choice and material lock are used, but the material is not counted as confirmed, so the operator checks the filament together with the plate. A wrong start URL gives a rejected start |
| Assumed, two extruders (operator 2026-12-11) | H2C (`O1C2`) | Start URL `ftp:///`. Each filament from its own side, the nozzle checked per side, and the printer's nozzle mapping before a start on the right ([two-extruders.md](features/two-extruders.md)) |
| Assumed, two extruders (operator 2026-12-22) | H2D (`O1D`), H2D Pro (`O1E`), X2D (`N6`) | Handled as the H2C, with no print tried on a printer. The X2D has no nozzle rack, and its AMS units sit behind a filament switch and feed both sides. Over FTPS it takes files only with a USB stick in it (X2D test). A mounted laser or cutter module (`device.ext_tool`) blocks every start |
| Read-only | A2L (`N9`), H3C (`N10`) | Status is shown. Files and start are blocked whatever is chosen on the printer. A new family |

Simulated: tests in `tests/test_milestone_b.py`. Physically verified: only the tested models. Developer Mode and LAN mode must be available in each printer's firmware (Bambu wiki: the X series first, P and A later).

## Assumptions to confirm on a printer

| Assumption | Applies to | Source | Status |
|---|---|---|---|
| MQTT over TLS on 8883, user `bblp` and access code | P1S | The community (Bambuddy) | verified on printer (fw 01.10.00.00) |
| Developer Mode is required for access in LAN mode | P1S | Bambuddy wiki | open (reading works with LAN Only Mode; Developer Mode not checked) |
| `mc_remaining_time` is in minutes | P1S | The community | verified on printer (30 = the screen's "30m") |
| P1S sends partial messages, and pushall gives the full status | P1S | The community | simulated |
| A rejected SUBSCRIBE can mean a wrong serial number | P1S | Assumption | simulated |
| The printer answers PINGREQ, so a quiet session is alive | P1S | MQTT 3.1.1 | open |
| Firmware comes from `get_version`, module `ota` | P1S | The community | verified on printer |
| `nozzle_diameter` in the status message shows the mounted nozzle (0.6 on the test printer) | P1S | The community | verified on printer (0.6 reported) |
| Digest authentication, realm "Printer API", **without qop/algorithm** | CORE One L | Physical printer (fw 6.8.1+16182) | verified on printer |
| `/api/version`, `/api/v1/info`, `/api/v1/status` answer 200 | CORE One L | Physical printer | verified on printer |
| `/api/v1/status`, `/api/version`, `/api/v1/info` and `/api/v1/job` as in the specification | CORE One | PrusaLink OpenAPI (draft) | simulated |
| `time_remaining` is in seconds | CORE One L | PrusaLink OpenAPI | verified on printer (40,380 s = 11 h 13 min against the screen's "11h 12m") |
| The states READY and ATTENTION occur | CORE One | PrusaLink OpenAPI | open |

## Findings from the first transfer (2026-11-22, groundwork for milestone 3)

The transfer was done with a one-off script as strict as M3 is to be: the state is checked first, nothing is overwritten, and no print is started. Both printers were idle afterwards.

| Finding | Applies to | Consequence for M3 |
|---|---|---|
| `PUT /api/v1/files/usb/<name>` with `Print-After-Upload: ?0` gives 201 in about 17 s for 1.5 MB | CORE One L | Transfer and start can be separated, as planned |
| The USB storage gives the file an 8.3 name (`PRINTF~1.BGC`), and the long name is in `display_name` | CORE One L | Start and reconciliation must use the name the printer returns, not the one we sent |
| `meta` in the file metadata was empty right after the upload | CORE One L | The file check must be done locally, as planned |
| Implicit FTPS on 990 with the same certificate as MQTT. The data connection requires reuse of the TLS session | P1S | The fingerprint can be checked for both channels |
| After `STOR` the printer does not close TLS on the data connection, so the client waits for a timeout even though the file is complete | P1S | The FTPS client must close without waiting for the TLS shutdown, and always confirm with `SIZE` |
| `subtask_name` keeps the name of the previous job while the printer is IDLE | P1S | The job name alone does not prove a start. Use the state transition and a job marker |
| File profile in the P1S file: `printer_model_id=C12`, nozzle 0.6, PETG, process profile "0.30mm Standard @BBL X1C 0.6 nozzle" | P1S | C12 is the confirmed model ID for P1S |
| File profile in the Prusa file: `printer_model=COREONEL`, nozzle 0.4, PETG, PrusaSlicer 2.9.7 | CORE One L | Confirmed key for the model check |

## Findings from status during a print (2026-11-22, operator test M2 part C)

Read once with the app's own adapters, reading only. The prints were started from the printer's screen. The values were only checked against the slicer's estimate in the file name, not against the screen.

| Finding | Applies to | Consequence |
|---|---|---|
| State `PRINTING`, progress 1 %, `time_remaining` 42,780 s, job name from `/api/v1/job` | CORE One L | The seconds match the slicer's estimate (12 h 7 min) |
| `gcode_state` `PAUSE` gives "Paused", progress 29 %, `mc_remaining_time` 58 | P1S | The minutes match the slicer's estimate (1 h 23 min). The ×60 interpretation is kept |
| The pause came with `print_error` (0700_8010) and HMS (0700_6000_0002_0001) | P1S | The app shows only the code. Error texts are needed from a documented source, or from what the operator reads on the screen |

## Findings from operator test M2 (2026-11-23)

| Finding | Applies to | Consequence |
|---|---|---|
| The printer's clock was not set (wrong weekday, about +1 h 11 min). "Print will end" follows the printer's clock | CORE One L | The app uses the remaining time and not the printer's clock time. The VLAN needs NTP if the screen is to show the right time |
| PrusaLink does not report the model name (`/api/version`, `/api/v1/info`) | CORE One | The model must be registered by the operator. The file check in M3 cannot rely on the printer's answer alone |
| The first full status can take more than 6 s after the TLS connection | P1S | Within the requirement of 10 s to "Fresh" |
| The first connection right after a restart of the app was rejected, and the next attempt succeeded | P1S | The printer probably still held the old MQTT session. Fixed itself |

## Milestone 3: transfer and start (2026-11-23)

Implemented and simulated.

| Model | Transfer | Start | Feeder | Storage |
|---|---|---|---|---|
| Bambu Lab P1S | simulated and **verified on printer** (the app, 2026-11-23) | simulated and **verified on printer** (start observed) | External spool by default. AMS slot verified (AMS 1, slot 2) | SD card (root) |
| Prusa CORE One | simulated and **verified on printer** (the app, 2026-11-23) | simulated and **verified on printer** (start observed) | One extruder | USB |
| Prusa MK4 | simulated (same PrusaLink as CORE One) | simulated. Physical: open | One extruder | USB (assumed) |
| Prusa MK4S | simulated (same PrusaLink as CORE One). **Verified on printer** from the app 2026-12-06 | simulated. Physical: open | One extruder | USB |
| Prusa XL | simulated (same PrusaLink as CORE One) | simulated. Physical: open | One head | USB (assumed) |
| Prusa XL 2T | simulated (same PrusaLink as CORE One). **Verified on printer** from the app 2026-12-06 | simulated, only files that use one head. Physical: open | Two heads. Mapping filaments to the heads is not built | USB |
| Prusa XL 5T | simulated (same PrusaLink as CORE One) | simulated, only files that use one head. Physical: open | Five heads. Mapping filaments to the heads is not built | USB (assumed) |
| Prusa Pro HT90 and HT90 HT | simulated (assumed PrusaLink) | simulated. Physical: open | One head, nozzle 0.25 in the test file | USB (assumed) |
| Prusa MINI, MK3.5, MK3.9, MK3.9S | simulated (same PrusaLink as CORE One) | simulated. Physical: open | One extruder | USB (assumed) |

| Assumption for M3 | Applies to | Source | Status |
|---|---|---|---|
| `project_file` with `url` = `file:///sdcard/<name>` starts a file on the SD card | P1S | OpenBambuAPI (the documentation also shows `ftp:///…`) | verified on printer (fw 01.10.00.00, 2026-11-23) |
| `ams_mapping` = `[slot]` and `use_ams` = true for one PETG from AMS; external spool = `use_ams` false and an empty list | P1S | OpenBambuAPI | AMS verified on printer (`[1]` gives AMS 1, slot 2). External spool open |
| The printer answers `project_file` with an echo and `result` (`success`/`fail`) | P1S | OpenBambuAPI | verified on printer (`success`; `fail` not seen yet) |
| `subtask_name` from the command is shown as the job name in the status | P1S | Assumption | verified on printer (start observed 8 s after the request) |
| P1S sends enough status messages in IDLE for "not started" to be set automatically | P1S | Assumption | open. Otherwise the operator resolves it |
| `POST /api/v1/files/usb/<long name>` starts the file; 204 acknowledgement, 409 busy | CORE One | PrusaLink OpenAPI | 204 and start verified on printer (fw 6.8.1, 2026-11-23). 409 open |
| `display_name` in `/api/v1/job` contains the name we uploaded with | CORE One | PrusaLink OpenAPI | verified on printer (start observed 2 s after the request) |
| `printer_model=COREONE` in bgcode from the PrusaSlicer profile for CORE One | CORE One | PrusaSlicer profile | verified with a real sliced file (Benchy, 0.4 mm, PETG, 2026-11-23) |

### Open: choice of feeder (decided 2026-11-23)

The external spool is the default for Bambu for now (the operator's decision). How best to choose the feeder is to be assessed later, for example:
- per printer, as now
- per job
- automatically from the AMS status (which slot has PETG)

Automatic filament mapping is outside the first version according to [requirements.md](requirements.md).

## Milestone B: model keys from sliced files (2026-11-23)

All files were sliced by the operator in Bambu Studio 02.09.01.70 with a 0.6 mm nozzle. The key is `printer_model_id` in `Metadata/slice_info.config`, and it is checked against `printer_model` in `project_settings.config`.

| Model | `printer_model_id` | `printer_model` | Note |
|---|---|---|---|
| P2S | `N7` | Bambu Lab P2S | PETG |
| X1C | `BL-P001` | Bambu Lab X1 Carbon | PETG |
| H2S | `O1S` | Bambu Lab H2S | ASA |
| H2C | `O1C2` | Bambu Lab H2C | From the Bambu Studio profile, not from a sliced file |

New fields in `slice_info.config` from this version: `<nozzle id extruder_id nozzle_diameter>` per nozzle and `nozzle_diameter` per filament. These are the basis for the nozzle check per nozzle on H2C.

## Milestone B: first reading of P2S, H2S and H2C (2026-11-23)

Read with the app and `scripts/capture_bambu.py`, reading only. No commands beyond `get_version` and `pushall`. All four are registered as `read_only`. Anonymised captures are in `data/captures/` (outside Git) until the operator has approved them.

| Printer | Model (`product_name`) | Firmware (ota) | Nozzle | State when read | Note |
|---|---|---|---|---|---|
| P2S (first) | Bambu Lab P2S | 01.03.00.00 | 0.4 HH05 | FINISH | Filament Buffer (AHB). External spool PLA |
| P2S (second) | Bambu Lab P2S | 01.01.02.00 | 0.6 HS01 | RUNNING 85 % | External spool registered as ASA |
| H2S | Bambu Lab H2S | 01.03.00.00 | 0.6 HS01 | FINISH | HMS_0500_0600_0002_0001 (tool head camera not in place). Empty external spool |
| H2C | Bambu Lab H2C | 01.01.05.00 | 0.8 HH01 ×2 | RUNNING 2 % | Two extruders, AMS 2 Pro (`n3f/0`), nozzle changer with 4 nozzles in the holder (`wtm`). Two external slots (254 and 255) |

| Finding | Applies to | Consequence | Status |
|---|---|---|---|
| The external spool is reported in `vir_slot` (list, id 254/255), not `vt_tray` | P2S, H2S, H2C | Read as "External spool". H2C has two: "Left external spool" (254) and "Right external spool" (255) | **verified against the screen** 2026-11-23: P2S test printer ASA, H2C ASA external and PETG in AMS, H2S ASA (the operator) |
| `device.*.info.temp` is packed as (target << 16) \| actual | P2S, H2S, H2C | Chamber from `device.ctc` (P2S 54 °C, H2C 50 °C, H2S 29 °C). Bed and nozzle match the unencoded fields | bed and nozzle checked against the unencoded fields. Chamber **verified against the screen** for H2S 2026-11-24 (23 °C). P2S and H2C not confirmed |
| Active feeder: `device.extruder.info[].snow` = (unit << 8) \| slot, 0xFFFF = none | P2S, H2S, H2C | Used before `ams.tray_now` | **verified against the screen** for H2S 2026-11-24 (external spool active). H2C showed external 254 (ASA) active while AMS slot 2 has PETG, not confirmed |
| Active extruder: bits 4–7 in `device.extruder.state` | H2C | 0x8112 gives extruder 1 | interpreted, **must be confirmed** |
| The external spool on P2S has id 255, on P1S 254 | P2S | The start command for the external spool uses `use_ams: false` without a slot id, so the id is not used. To be confirmed at the first start on P2S | open |
| `nozzle_diameter` at the top level is one value also on H2C | H2C | Wrong on H2C (0.8 while both held 0.4, 2026-12-11): not read on two-extruder models. The nozzle check per side uses `device.nozzle.info` (id 0 and 1 are mounted, 16–21 are in the rack) | **verified on printer** 2026-12-11 |
| An empty spool is reported as colour `00000000` | H2S | Treated as an empty slot: kept in the list with no type, so the tile draws "–" (2026-12-11; before, the slot was left out) | simulated |

## Milestone B: first start on H2S (2026-11-23)

| Finding | Applies to | Consequence | Status |
|---|---|---|---|
| FTPS answers `426 Failure reading network stream` after STOR, but the whole file is on the printer (SIZE matches) | H2S fw 01.03.00.00 | 426 is accepted only when SIZE confirms the full size. Otherwise the file is deleted as before | verified on printer |
| `project_file` with `url: file:///sdcard/<name>` is rejected with "ERROR STATE" and PRINT_ERROR_0500_4002 "Unsupported print file path or name". Nothing is printed | H2S | The start URL is set per model. H2S, H2C and P2S use `ftp:///<name>` | **verified on printer (H2S, P2S)**: H2S rejected with `file:///sdcard`, started with `ftp:///` (job 7). The P2S test printer started with `ftp:///` (job 10, 2026-11-24). The H2C started with `ftp:///` from a script (2026-12-11) |
| The spool re-registered on the screen (ASA → PLA → ASA) | H2S, P2S | The material lock follows the printer's message in under 1 s | **verified on printer** 2026-11-24 (H2S job 9, P2S job 10) |
| Pause from the screen after a start | H2S, P2S | "Started, but the printer stopped: Paused", the job list shows "Stopped". The note includes standing camera warnings | **verified on printer** 2026-11-24 (job 9) |
| Cancelled on the screen after spaghetti (P2S test printer, job 15, 2026-11-24) | P2S fw 01.01.02.00 | The printer reported `FAILED` **without** `PRINT_ERROR_0300_400C` (job 10 the same day had the code). The app set the outcome to FAILED, and the queue held the printer with a message. A cancel therefore cannot be told apart from a failure reliably by the code alone | **verified on printer**: hold and message worked as intended |
| The X1C in production has PLA (the operator) | X1C | Not registered in the app yet | – (since 2026-12-11 an X1C test printer is used: see "H2C and X1-Carbon test") |

## Control from the app (docs/features/tiles-and-control.md, 2026-11-24)

| Assumption | Applies to | Source | Status |
|---|---|---|---|
| `print.command` = `pause` / `resume` / `stop`, `param` empty, echo with `result` | Bambu | OpenBambuAPI `mqtt.md` | verified on printer (P2S fw 01.03.00.00, 2026-11-24: each effect shown after 2 s) |
| A cancel from the screen is reported as `FAILED` without a cancel code | P2S, H2S | Observed (jobs 9, 15 and 18) | verified on printer |
| `PUT /api/v1/job/{id}/pause`, `…/resume` and `DELETE /api/v1/job/{id}` give 204 | CORE One | PrusaLink OpenAPI 1.0.0-draft | pause, resume and cancel verified on printer (fw 6.8.1, 2026-11-24) |
| The state after `DELETE` is STOPPED, after about 39 s | CORE One | Test 2026-11-24, CORE One test 2 | verified on printer |
| There is a documented command to clear errors | Bambu, Prusa | Not found in OpenBambuAPI or PrusaLink OpenAPI | open |
| Temperature per nozzle in `device.extruder.info[].temp`, packed as (target << 16) \| actual; active nozzle from bits 4–7 in `extruder.state` | H2C | Capture 2026-11-23 (72/25 and 260/260) | verified against the capture, not against the screen |
| Which `id` is the left and the right nozzle | H2C, H2D | Extruder 0 is the right (main), 1 the left (Bambu Studio's names; the right start of 2026-12-11 used extruder 0). An AMS unit's side is bits 8–11 of `ams[].info` | **verified on printer** for H2C 2026-12-11; H2D open |
| H2C reports progress without a job name during a print | H2C | Observed 2026-11-24 (H2C) | verified on printer |
| After a cancel, `FAILED` and `PRINT_ERROR_0300_400C` remain, also after acknowledgement on the screen (the status is fresh, but does not change) | P2S (fw 01.03.00.00) | Observed 2026-11-24 at 13:59 | verified on printer. "Wait for acknowledgement" therefore does not work on P2S after a cancel, and the code no longer blocks a new start |
| Pause from the app is shown as PAUSED after 2 s | CORE One (fw 6.8.1) | Test 2026-11-24, CORE One test 2 | verified on printer |
| Resume right after a pause (7 s) is acknowledged (204), but the printer only continues after 85 s | CORE One | Same test | verified on printer. The cause is unresolved (the printer parks or heats, or someone pressed the screen) |
| Cancel from the app (`stop`) gives `FAILED` without `PRINT_ERROR_0300_400C` | P2S | Test 2026-11-24, job 19 | verified on printer. The code only comes when the cancel is done on the screen |

## Firmware (2026-11-24, from the vendors' download pages and the printers)

| Model | The printers run (last reported) | Latest known | Note |
|---|---|---|---|
| CORE One (test and test 2) | 8.0.2+17092 | 8.0.2 | Updated since M2 (was 6.8.1). Run the transfer and start tests again |
| P1S | 01.10.00.00 | 01.10.00.00 | One package for the whole P1 series |
| P2S (test printer and read-only P2S) | 01.03.00.00 | 01.03.00.00 | |
| H2S | 01.03.00.00 | 01.03.00.00 | |
| H2C | 01.01.05.00 | 01.03.00.00 or 01.01.05.00 | Two packages (O1C and O1C2-V2). Which applies is open |

## Safety (P4, 2026-11-24)

| Finding | Applies to | Source | Consequence |
|---|---|---|---|
| The nozzle not in use reports a target of 25 °C while it cools down from the printing temperature | H2C (two nozzles) | False alarm on an H2C, 2026-11-24 | "Above target" applies only to targets of 40 °C or more, and not when the temperature is falling. Low targets are treated as "no target". The alarm was acknowledged by claude-test |
| Shelly Gen2+: Switch.Set answers only `was_on` | Shelly | shelly-api-docs.shelly.cloud/gen2 | The new state is read with Switch.GetStatus after each switch |

## Prusa MK4S, XL, XL 2T, XL 5T and HT90 (2026-12-06)

The operator connects an MK4S, an XL with one and with two heads, an XL 5T and an HT90 for testing. All are added as assumed support with full control. A start happens only with the operator's go-ahead until the model has been tested. HT90 is added as a PrusaLink printer by the operator's choice.

The operator sliced files in PrusaSlicer 2.9.7 for MK4S, XL, XL 2T, XL 5T and HT90 (2026-12-06). A test cube was also sliced with OrcaSlicer 2.5.3 on the Mac for MK4, MK4S, XL and XL 5T, with Orca's own profiles. The files are not in Git. The tests build synthetic files with the same fields.

| Assumption | Applies to | Source | Status |
|---|---|---|---|
| The same PrusaLink interface as CORE One (status, transfer, start, pause, cancel) | MK4S, XL, XL 2T, XL 5T | Same Buddy firmware and PrusaLink | status and transfer **verified on printer** for MK4S and XL 2T (2026-12-06). Start, pause and cancel open |
| The storage is named `usb` | all five | As CORE One | **verified on printer** for MK4S and XL 2T. Open for the others |
| Model key `MK4S` in the file | MK4S | `printer_model=MK4S` in bgcode from PrusaSlicer 2.9.7, and `M862.3 P "MK4S"` in OrcaSlicer 2.5.3 | **confirmed in a file** (both) |
| Model key `MK4IS` (PrusaSlicer) and `MK4` (OrcaSlicer, `M862.3 P "MK4"`) | MK4 | `MK4IS` is "Original Prusa MK4 Input Shaper" and `MK4` the older profile in PrusaResearch 2.5.18. MK4 is its own model at the operator's request (2026-12-06) | `MK4` **confirmed in a file** from OrcaSlicer 2.5.3. `MK4IS` confirmed in the profile file, not in a sliced file. MK4 and MK4S files are stopped on the other model |
| Model keys `XLP2T` and `XLP5T` in bgcode | XL 2T, XL 5T | PrusaSlicer 2.9.7 | **confirmed in a file**. A 2T file is stopped on a 5T and the other way round |
| XL, XL+ and older XL profiles are accepted by the number of heads | XL (`XLIS`, `XLP1T`), XL 2T (`XLP2T`, `XL2IS`, `XL2`), XL 5T (`XLP5T`, `XL5IS`, `XL5`) | PrusaResearch 2.5.18 (`XLP…` is XL+). The printer itself checks only `M862.3 P "XL"` | confirmed in the profile file. Whether XL+ files fit an Original XL and the other way round must be tried on a printer |
| Model key `XL` is accepted on all XLs | XL, XL 2T, XL 5T | `M862.3 P "XL"` in OrcaSlicer 2.5.3 (the profiles for one and five heads) | **confirmed in a file** (test cube sliced with Orca 2.5.3, 2026-12-06). The Orca file for 5T reports one filament and five nozzles, and is accepted |
| Model key `XLIS` in bgcode | XL | PrusaSlicer 2.9.7 (file for XL with one head) | **confirmed in a file** |
| Only the heads that are used count as filaments | XL 2T, XL 5T | PrusaSlicer lists the filament type and nozzle for all heads, but `filament used [g]` is 0 for unused ones (the 5T file: PETG and PLA used, three heads 0 g) | **confirmed in a file**. A file that uses one head is accepted. The test files use two heads and are stopped as multi-filament |
| Temperature and filament per head in the PrusaLink status | XL 2T, XL 5T | None | open. The app shows one head today |
| HT90 uses PrusaLink | HT90 | The file from PrusaSlicer has `host_type = prusalink`, but `gcode_flavor = klipper` (start G-code with `bed_mesh_calibrate` and `delta_calibrate`) | open. If it is Moonraker without the PrusaLink API, a separate adapter is needed |
| Model key `HT90` in the file | HT90 | `; printer_model = HT90` in plain G-code (not bgcode), without `M862.3` | **confirmed in a file** |
| Chamber sensor | HT90 | The start G-code heats the chamber (`M141`, `M191`) | open |
