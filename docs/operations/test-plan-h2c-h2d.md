# Test plan: Bambu Lab H2C and H2D

A plan for the first function test of an H2C in printfarm, written so that most of it also covers the H2D (and the
H2D Pro, which shares the H2D's interface as far as is known). Written 2026-12-10, before a test printer was available.

> **Status 2026-12-22:** the H2C parts were run on a test printer on 2026-12-11, and the H2C is fully supported
> ("assumed", [compat-matrix.md](../compat-matrix.md)). Since 2026-12-22 the H2D and H2D Pro are no longer read-only
> either: they start like the H2C, and nothing has been tried on an H2D. Where this plan speaks of a read-only lock
> on the model, read it as the per-printer read-only switch. Gap G10 (a mounted laser or cutter) is closed: it
> blocks every start.

Rules that apply to every step:

- **The H2C in the farm is read-only and is never used for this test.** It is in production. A test needs an H2C
  (or H2D) that the operator names as a test printer, in the session, for that printer.
- Every print needs the operator's go-ahead, each time. The operator is at the machine for every print and for every
  step marked "At machine".
- The VM is the live instance. The test runs against it, or against a Mac app only when the VM is not connected to
  the same printer. Never two apps on one printer.
- Each result goes the same day into [checklist.md](checklist.md) and [compat-matrix.md](../compat-matrix.md)
  (verified on printer, partial or open), and the hands-on list in [roadmap.md](../roadmap.md) is updated
  ([release-checklist.md](../release-checklist.md), "A printer model or firmware is tested or changes status").
- A check that goes wrong is stopped and noted. It is not fixed on the spot.

## What is special about the H2C and H2D

What printfarm already knows comes from one read-only recording of an H2C on firmware 01.01.05.00 (2026-11-23,
`tests/fixtures/bambu/real/h2c_01.01.05.00_push_full.json`), the OrcaSlicer 2.5.2 source and profiles, and the
design note [two-nozzle-send.md](../design/two-nozzle-send.md). What comes from Bambu's product pages, not from a
printer, is marked *(spec)* and must be confirmed.

| Area | H2D | H2C | What printfarm does today |
|---|---|---|---|
| Nozzles | Two fixed extruders, left and right. Each holds one hotend, changed by hand | As the H2D, and the right extruder can take hotends from a rack (Vortek) during a print. The rack holds up to six; the recording shows four (ids 16, 17, 18, 21) | Reads `device.extruder.info[]` per extruder: temperature, target, active, and the diameter of the nozzle it holds (`hnow` → `device.nozzle.info`). Shown as "Nozzle 1/2" by id. Rack nozzles are stored, never shown |
| Which side is which | Printer: extruder id 0 = right (main), 1 = left. Slicer: extruder 1 = left, 2 = right | Same | Not used: the tile does not say left or right. The file check reads only the first (left) diameter and the printer's top-level (right) one |
| Nozzle type | `HS01` standard, `HH01` high flow, per nozzle | Same, also in the rack | Not read |
| AMS | AMS 2 Pro (4 slots) and AMS HT (1 slot). Up to 4 AMS 2 Pro and 8 AMS HT *(spec)*. Each unit is attached to one extruder; `ams[].info` bits 8–11 say which | Same | Units counted from `ams_exist_bits`. Slots numbered `unit × 4 + slot`. The side is not read. AMS HT units (id 128 and up) are not mapped |
| External spools | Two: `vir_slot` 254 (left) and 255 (right) | Same | Read as "External spool 254/255". The start can only use "external", which is sent as 254 (the left) |
| Chamber | Active chamber heating *(spec: up to 65 °C)*. `device.ctc.info.temp` = (target << 16) \| actual | Same (recording: 50/50 °C) | Reads the actual temperature, not the target |
| Laser and cutter | Optional laser module (10 W or 40 W) and cutting module on the left side *(spec)*. Laser Edition has a fire-safety block | The recording has the same blocks: `device.ext_tool`, `device.laser`, `device.fire_ext`, `device.cam.laser` | Ignored |
| Cameras | Live-view camera in the chamber, plus tool-head and nozzle cameras *(spec)* | Same | One snapshot over RTSPS port 322 with `ffmpeg`, only when "LAN-only liveview" is on. The recording had `rtsp_url` empty |
| Door | Has a door | Has a door | Door bit measured only on H2S and P2S (`DOOR_MODELS`). H2C and H2D: not measured, not offered |
| HMS texts | Codes per model; the text file is chosen by the first three characters of the serial | Same; Bambu ships a separate `hms_en_<key>.json` per model | Works for any model whose file is imported. Which key the H2C and H2D files use is not confirmed |
| Model key in files | `O1D` (H2D), `O1E` (H2D Pro) | `O1C2` | From Bambu Studio's profiles, never from a sliced file |
| Start command | `project_file` with `ftp:///<name>`, `ams_mapping`, `ams_mapping2`, and `ams_mapping_info` with the side per filament | The same, and Bambu Studio first sends a **nozzle-mapping request** so the printer can plan rack changes | H2C since 2026-12-11: Bambu Studio's mapping and the nozzle-mapping request ([two-extruders.md](../features/two-extruders.md)); no `ams_mapping_info` (the LAN start worked without it). H2D and H2D Pro are still `READ_ONLY` |
| Firmware | 01.04.20.00 latest known | Two packages exist (O1C and O1C2-V2); which applies is open | `app/firmware.py` |
| Power draw | 2200 W in the circuit table | Not in the table: counted as 1100 W | `app/domain/circuits.py` |

## How the plan is ordered

Each phase starts only when the one before has passed, and the operator says go.

| Phase | What | Changes on the printer | Print |
|---|---|---|---|
| 0 | Preparation in code, tests and the simulator (gaps below) | None | No |
| 1 | Connect read-only and compare every field with the screen | None (`get_version`, `pushall`, ping) | No, but some checks need a print started by the operator on the screen |
| 2 | Harmless commands: light, then pause/resume/stop on a print the operator started | Light; pause/stop of a test print | Yes (started on the screen) |
| 3 | Transfer and start from printfarm, **one** extruder, external spool, then AMS | File on the card, a print | Yes |
| 4 | The other extruder, then AMS slots on each side, then both sides in one print (H2D) | Prints | Yes |
| 5 | H2C only: a print that uses a rack nozzle | A print with a nozzle change | Yes, last, and only if the operator wants it |

## The checks

Columns:

- **Sim**: can it be done before the printer? *Test* = an automated test with the recording or a sliced file;
  *Sim* = a simulated printer in the app; *No* = only on the printer.
- **H2D**: does the same check cover the H2D? *Yes*, *No* (H2C only), or *H2D only*.
- **Risk** to the printer: *None* (reading only), *Low* (a harmless command or a test print with the right nozzle and
  filament), *Medium* (a print where a mapping mistake gives a wrong material, a wrong nozzle size or a jam),
  *High* (a mistake could damage a hotend or the rack, or start the laser).
- **Needs**: **Print** = needs a print on the test printer; **At machine** = the operator is at the printer.

### A. Connection and login

| # | Do | Expect | Sim | H2D | Risk | Needs |
|---|---|---|---|---|---|---|
| A1 | On the screen: LAN Only Mode and Developer Mode on; note the firmware version and package (O1C or O1C2-V2) | Both settings exist on this firmware | No | Yes | None | At machine |
| A2 | Add the printer in Settings › Printers with the serial number and access code (from the screen) | The model is found as H2C (H2D); the printer stays read-only; "Connected" within 10 s | Sim | Yes | None | – |
| A3 | Check the certificate: the fingerprint is stored on the first connection; reconnect after a printer restart | Same fingerprint after the restart; no "certificate changed" | No | Yes | None | At machine (restart) |
| A4 | A wrong access code, then a wrong serial number | "Login refused" and "wrong serial number?", no endless retry storm | Test | Yes | None | – |
| A5 | Bambu Studio or Bambu Handy connected at the same time as printfarm | Both get status; note if the printer drops one (a limit on MQTT clients) | No | Yes | None | – |
| A6 | `get_version` | Firmware shown in the firmware overview; the AMS 2 Pro, AMS HT and other modules listed in the log | Test | Yes | None | – |
| A7 | Wi-Fi or cable: note which; unplug the network for 30 s | "No contact", then back by itself; no duplicate events | No | Yes | None | At machine |

### B. Status fields

Compare each with the printer's screen at the same moment. Phase 1, read-only.

| # | Do | Expect | Sim | H2D | Risk | Needs |
|---|---|---|---|---|---|---|
| B1 | Idle printer | State "Idle", bed temperature, chamber temperature, lights, fans, Wi-Fi signal match the screen | Test | Yes | None | – |
| B2 | Operator starts a print on the screen | State "Preparing", then "Printing"; progress, layer, remaining time (minutes) match | Test | Yes | Low | Print, At machine |
| B3 | During that print: the job name | The H2C was seen printing without a job name (2026-11-24). Note whether `subtask_name` and `gcode_file` are sent, in the full and the partial messages | No | Yes | None | Print |
| B4 | The print stages (`stg_cur`) through the start: levelling, heating, nozzle preheat, nozzle change (H2C) | Every stage shown with a name; note each number shown as "Stage N" | No | Yes | None | Print |
| B5 | Chamber: set a chamber temperature on the screen (if the material allows) | The actual temperature follows; note the target in `device.ctc` (high 16 bits) | Test | Yes | Low | At machine |
| B6 | Fans and the air duct (`device.airduct`): change the mode on the screen | Fans shown in per cent; note what `airduct` reports | No | Yes | None | At machine |
| B7 | Lights: chamber light on/off on the screen | The light shows as on/off; `chamber_light`, `chamber_light2` and `work_light` reported | Test | Yes | None | At machine |
| B8 | Speed level change on the screen during a print | Speed level and per cent match | Test | Yes | None | Print |
| B9 | `pushall` every five minutes and partial messages in between | No field flips to unknown between full messages | Test | Yes | None | – |

### C. Each nozzle: temperature and diameter

| # | Do | Expect | Sim | H2D | Risk | Needs |
|---|---|---|---|---|---|---|
| C1 | Idle: heat the **left** nozzle alone on the screen to 150 °C | Exactly one nozzle on the tile rises. Write down its id: expected id 1 = left | Test | Yes | Low | At machine |
| C2 | Same for the **right** nozzle | The other one; expected id 0 = right | Test | Yes | Low | At machine |
| C3 | Active nozzle (bits 4–7 of `extruder.state`) during a print on the left, then on the right | "In use" on the right nozzle each time | Test | Yes | None | Print |
| C4 | Cooling down after a print: the nozzle not in use reports target 25 °C | No "above target" alarm (fixed 2026-11-24); note the figures | Test | Yes | None | Print |
| C5 | Diameter per nozzle: left and right with different sizes (for example 0.4 and 0.6) if the operator has them | The tile shows "0.4/0.6", and each nozzle has the right size; the top-level `nozzle_diameter` matches which side? | Test | Yes | Low (cold change by hand) | At machine |
| C6 | Nozzle type: one standard (`HS01`) and one high-flow (`HH01`) | Note what the screen calls them; the app does not show the type yet | No | Yes | None | At machine |
| C7 | H2C rack: compare `device.nozzle.info` ids 16–21 with what is in the rack (size, type, colour mark) | Every rack nozzle accounted for; empty places absent; note `exist` and `holder` | Test | No | None | At machine |
| C8 | H2C: a nozzle change started from the screen (no print) | `hnow`, `hpre`, `htar`, `src_id`/`tar_id` follow the change; the right nozzle's size on the tile changes | No | No | Low | At machine |
| C9 | A nozzle the printer marks unknown or unreliable (RFID missing, or entered by hand) | Note what the fields say, so the check can treat it as "unknown" | No | Yes | None | At machine |

### D. AMS trays per nozzle

| # | Do | Expect | Sim | H2D | Risk | Needs |
|---|---|---|---|---|---|---|
| D1 | One AMS 2 Pro attached to the right extruder: four slots with different materials and colours | All four on the tile with type and colour; an empty slot drawn as "–"; `ams[].info` bits 8–11 give extruder 0 | Test | Yes | None | – |
| D2 | A second AMS 2 Pro attached to the left extruder (if available) | Slots 4–7; `info` gives extruder 1. Note the unit ids | Test | Yes | None | At machine |
| D3 | An AMS HT (one slot) | Note its unit id (expected 128 and up), `info` and how `snow` reports it; today the app does not map it | No | Yes | None | At machine |
| D4 | The external spools: different materials on 254 and 255 | "External spool 254" = left, "255" = right on the screen | Test | Yes | None | At machine |
| D5 | The active feeder (`snow` per extruder) during a print from AMS, then from the external spool | The slot marked "in use" is the one feeding the active nozzle | Test | Yes | None | Print |
| D6 | Re-register a spool on the screen (material change) | The tile follows in under a second | Sim | Yes | None | At machine |
| D7 | AMS humidity, temperature and drying (AMS 2 Pro) | Note the fields; the app does not show them yet | No | Yes | None | – |
| D8 | The unit count: `ams_exist_bits` with two AMS 2 Pro and an AMS HT | The count includes the AMS HT? Note the bit mask | Test | Yes | None | At machine |

### E. Start, pause and stop

Phase 2 needs the read-only lock lifted **for the test printer only** (gap G1). Phase 3 and later need the start
mapping per side (gaps G3–G7).

| # | Do | Expect | Sim | H2D | Risk | Needs |
|---|---|---|---|---|---|---|
| E1 | Read-only: the tile and the queue offer no start, pause, stop, light or speed; the log shows only `get_version`, `pushall` and pings sent | Nothing else sent to the printer | Sim | Yes | None | – |
| E2 | Light on/off from the tile | Both chamber lights follow; the echo is "success" | Sim | Yes | Low | At machine |
| E3 | Pause and resume a print the operator started on the screen | Paused within a few seconds; resumes; note the delay | Sim | Yes | Low | Print, At machine |
| E4 | Stop that print | Stopped; the printer goes idle; nozzles cool | Sim | Yes | Low | Print, At machine |
| E5 | Transfer a test file (FTPS port 990) | The file is on the card with the right size; note whether STOR answers 426 as on the H2S | Sim | Yes | None | – |
| E6 | Start with `ftp:///<name>`, left extruder, external spool 254, a small part | "Start observed": requires the job marker in the job name (see B3); prints with the left nozzle | Sim | Yes | Medium | Print, At machine |
| E7 | The same on the right extruder with external spool 255 | Prints with the right nozzle; the filament comes from 255 | Sim | Yes | Medium | Print, At machine |
| E8 | A deliberately unknown start URL (`file:///sdcard/`) once, with the operator watching | Rejected with PRINT_ERROR 0500_4002, nothing moves; confirms the URL per model | No | Yes | Low | At machine |
| E9 | The plate image (K1) for a print started from the screen and from printfarm | Shown on the tile | Sim | Yes | None | Print |
| E10 | Network dropped for 20 s during a print, then back | The print continues; printfarm reconnects and shows the same job | No | Yes | Low | Print, At machine |

### F. The queue and filament match

| # | Do | Expect | Sim | H2D | Risk | Needs |
|---|---|---|---|---|---|---|
| F1 | A job whose material is only in an AMS slot on the **other** side from the file's extruder | Refused or held: "no slot on that side", never mapped across | Test | Yes | None | – |
| F2 | A job that fits: the material on the right side | The slot chosen is on that side; the start command's `ams_mapping`, `ams_mapping2` and `ams_mapping_info` agree (compare with a start made by Bambu Studio, captured read-only) | Test | Yes | Medium | Print |
| F3 | Material lock: change the spool on the screen between queue and start | The job is held, as on the H2S | Sim | Yes | None | At machine |
| F4 | A file sliced for 0.6 with a 0.4 on that side | Refused with "sliced for the left nozzle 0.6 mm; the left nozzle is 0.4 mm"; no "Send anyway" | Test | Yes | None | – |
| F5 | Multi-filament on one side (two AMS slots, same extruder) | Both slots mapped; colours right in the print | Test | Yes | Medium | Print, At machine |
| F6 | Two filaments, one per side (H2D) | Each filament prints from its own side | Test | Yes | Medium | Print, At machine |
| F7 | H2C: a file that needs a rack nozzle | Held with a clear reason until the rack is supported | Test | No | None | – |
| F8 | Heating draw: two H2C/H2D on one circuit with a limit | The queue holds the second start when the draw is over the limit | Sim | Yes | None | – |

### G. Slicing for two nozzles

| # | Do | Expect | Sim | H2D | Risk | Needs |
|---|---|---|---|---|---|---|
| S1 | The slicing service: slice the visit cube for H2D 0.4 and for H2C 0.4 | A file with `printer_model_id` `O1D` / `O1C2`; record `nozzle_diameters`, `filament_maps` and the `nozzle` elements | Test | Yes | None | – |
| S2 | The operator slices in Bambu Studio: (a) left only, (b) right only, (c) both sides, (d) left 0.4 and right 0.6, (e) H2C with a rack nozzle | Kept as test files in `tests/fixtures` (anonymised); confirm the model keys with a real file | No | Yes | None | – |
| S3 | The file check on each of those files | Reads the side(s) the plate uses, with the diameter per side | Test | Yes | None | – |
| S4 | Re-slice in the queue when the nozzle does not fit | The variant puts the filament on the side whose nozzle matches, or the job is held | Test | Yes | None | – |
| S5 | A file from an older slicer with no `filament_maps` | Treated as unknown and held; never guessed | Test | Yes | None | – |

### H. Error codes and texts

| # | Do | Expect | Sim | H2D | Risk | Needs |
|---|---|---|---|---|---|---|
| H1 | Import Bambu's HMS files for the H2C and H2D | The three-character key in the file names matches `device_of(serial)` for the test printer; the texts show on the tile | Test | Yes | None | – |
| H2 | Compare the standing HMS list with the screen | Same codes, same order; severity right | Test | Yes | None | – |
| H3 | Harmless codes the operator can cause while idle: an AMS lid open, an empty slot selected, the tool-head camera covered | The code and text appear and clear when fixed. Note each code | No | Yes | None | At machine |
| H4 | `print_error` from E8 | Shown as "PRINT_ERROR_0500_4002" with its text | Test | Yes | None | At machine |
| H5 | Codes about the rack and nozzle change (H2C), AMS HT, chamber heater, laser or cutter (H2D) | Collected as they come; no test provokes them | No | Partly | None | – |

### I. The camera

| # | Do | Expect | Sim | H2D | Risk | Needs |
|---|---|---|---|---|---|---|
| I1 | "LAN-only liveview" off | The app says it is off (`rtsp_url` `disable`); note if the field is empty instead (as in the recording) | Test | Yes | None | At machine |
| I2 | "LAN-only liveview" on | A snapshot over RTSPS 322 within about 10 s; it shows the chamber | Sim | Yes | None | At machine |
| I3 | Other cameras (tool head, nozzle, BirdsEye) | Note whether any is reachable over LAN; the app shows only the chamber | No | Yes | None | – |
| I4 | A snapshot during a print, every 10 s for 5 min | The print is not disturbed; no growing delay | No | Yes | None | Print |
| I5 | Timelapse on in the start command | Note whether the timelapse is made; the app sends `timelapse` | No | Yes | Low | Print |

### J. The door and plate flow

| # | Do | Expect | Sim | H2D | Risk | Needs |
|---|---|---|---|---|---|---|
| J1 | Idle: open and close the door by hand; record `stat` | A bit that follows the door within about a second (on H2S and P2S: `0x00800000`). Only then the model joins `DOOR_MODELS` | No | Yes | None | At machine |
| J2 | The same during a print | Same bit; note any HMS about the door | No | Yes | None | Print, At machine |
| J3 | After J1 passes, in the simulator: "The door means the plate is cleared" for H2C/H2D | The next job starts after door open and close, as on the H2S | Sim | Yes | None | – |
| J4 | The plate confirmation (no door rule): finish a print, confirm the plate in the app | The next queued job waits for the confirmation | Sim | Yes | Low | Print |
| J5 | Plate type: the start command sends `bed_type` `auto` | The printer accepts it; note the plate the screen asks for | No | Yes | None | Print |

### K. Statistics

| # | Do | Expect | Sim | H2D | Risk | Needs |
|---|---|---|---|---|---|---|
| K1 | Prints from phases 2–4 in Statistics | Counted under the model H2C (H2D); success, cancelled and failed right | Sim | Yes | None | – |
| K2 | Utilization for the test day | Printing, pause and idle time match the log | Sim | Yes | None | – |
| K3 | Stock: filament used on both sides of one print | Both spools drawn from, by the grams in the file | Test | Yes | None | – |
| K4 | A print started outside printfarm | Counted as on the other Bambu models | Sim | Yes | None | – |

### L. What is read-only

| # | Do | Expect | Sim | H2D | Risk | Needs |
|---|---|---|---|---|---|---|
| L1 | The farm's production H2C stays read-only through the whole test | No send, no file list, no control offered; the lock is per printer, not lifted for the model | Sim | Yes | None | – |
| L2 | The read-only printer's camera | Not fetched (camera is skipped for read-only printers) | Sim | Yes | None | – |
| L3 | Laser and cutter jobs (H2D) | printfarm never starts one. A laser module mounted: the app shows it and blocks starts (gap G10) | Test | H2D only | High | – |
| L4 | Settings on the printer (LAN mode, liveview, calibration, firmware update) | printfarm never changes them | – | Yes | None | – |
| L5 | After the test: the test printer goes back to read-only unless the operator decides otherwise | The per-printer switch is off again | Sim | Yes | None | – |

## Gaps in the code before the test

Ordered by what blocks first. References are to `dev` on 2026-12-10.

| # | Gap | Where | Blocks |
|---|---|---|---|
| G1 | Read-only comes from the model and cannot be lifted for one test printer. A per-printer switch, operator only, off by default, is needed (proposed in the design note as option A) | `app/printers.py:244`, `app/models.py:79` | Phase 2 and later |
| G2 | Left and right are not named: the tile shows "Nozzle 1/2" by id, while id 0 is the right | `app/domain/status.py:86`, `app/web/tiles.py:279` | C1–C3 can be read without it; the tile is confusing |
| G3 | The file check compares one nozzle: the file's first (left) diameter with the printer's top-level (right) one | `app/files/profile.py:223`, `app/files/profile.py:378` | Phase 3 |
| G4 | Which AMS feeds which extruder (`ams[].info` bits 8–11) is not read, so a slot can be chosen on the wrong side | `app/adapters/bambu/codec.py:250` | Phase 3 with AMS |
| G5 | AMS HT units (id 128 and up) become `ams:512` and up; the active feeder is not mapped; the start accepts only slots 0–15 | `app/adapters/bambu/codec.py:260`, `app/adapters/bambu/codec.py:423`, `app/domain/jobs.py:1866` | D3, any AMS HT print |
| G6 | The two external spools: the start maps "external" to 254 (the left), and `external:254`/`external:255` cannot be chosen | `app/domain/slots.py:244`, `app/domain/jobs.py:1866`, `app/adapters/bambu/codec.py:358` | E7 |
| G7 | The start command: `ams_mapping2` only for H2S (`MAPPING2_MODELS`); no `ams_mapping_info` with the side; no nozzle-mapping request for the H2C | `app/domain/slots.py:31`, `app/adapters/bambu/codec.py:462` | Phase 3 (H2D), phase 5 (H2C) |
| G8 | "Start observed" needs the job marker in the job name; the H2C was seen printing without one. Without a fallback (`gcode_file`), every start stays "uncertain" | `app/domain/jobs.py:1530`, `app/domain/jobs.py:1691` | E6 |
| G9 | The door bit is not measured on H2C/H2D | `app/adapters/bambu/codec.py:76` | J1–J3 |
| G10 | `device.ext_tool` (laser, cutter), `device.laser` and `device.fire_ext` are ignored; a mounted laser module does not block a start | `app/adapters/bambu/codec.py:365` | L3; the H2D before any start |
| G11 | The chamber target is not read; chamber heating is not shown | `app/adapters/bambu/codec.py:384` | B5 (cosmetic) |
| G12 | The H2C has no heating draw in the circuit table and counts as 1100 W | `app/domain/circuits.py:33` | F8 |
| G13 | No H2C or H2D in the simulator fleets, and the Bambu simulator sends finished fields, not MQTT, so the codec is not exercised in the app. A replay of the recording as a simulated printer would cover phase 1 in the app | `config/sim-fleet.json`, `app/adapters/sim/printers.py` | Phase 0 |
| G14 | Stage numbers for nozzle change and chamber heating may be missing | `app/web/tiles.py:34` | B4 (cosmetic) |
| G15 | The slicing service gives both extruders the same diameter (OrcaSlicer presets); a mixed pair needs its own preset | `app/domain/slicing.py:46`, [slicing.md](../features/slicing.md) | S1–S4 with mixed nozzles |
| G16 | The H2C's firmware row: two packages; which one is current is open | `app/firmware.py:46` | A1 |

## What to ask the operator

1. **Which printer?** Is a test H2C (or H2D) coming, and when? Its name in the farm, where it stands, and that it may
   be used for prints. The farm's production H2C stays read-only.
2. **H2D too?** Is there an H2D (or H2D Pro) we may test on, so phase 3 starts there as the design note proposes?
3. **The hardware on the test printer:** nozzle sizes and types on each side (can we have 0.4 on one side and 0.6
   on the other for C5 and F4?), how many AMS 2 Pro and AMS HT, and which side each is attached to. A laser or
   cutting module?
4. **Firmware:** may the test printer be updated to the latest firmware first, or tested as it is?
5. **Network:** LAN Only Mode and Developer Mode on the test printer, and "LAN-only liveview" on for the camera?
6. **Bambu Studio files (S2):** can the operator slice the five test files in Bambu Studio and put them in the
   archive? And capture one start sent from Bambu Studio (read-only listening) so the start command can be
   compared?
7. **G1 before the visit?** May the per-printer switch for lifting read-only be built first (phase 0), as a change to
   how a print is started? It is proposed first, per the working rules.
8. **The rack (phase 5):** test a rack nozzle change at all in this round, or leave the H2C at "one nozzle, no rack"?
9. **Materials:** which filaments may be used on the test printer, and is there a harmless way to show a code (H3)?
10. **Power:** which circuit is the test printer on, and what draw should the H2C have in the table (G12)?

## Before the visit

| # | What | Who |
|---|---|---|
| V1 | The operator's answers above | Operator |
| V2 | Gaps G1, G2, G8, G10 and G13 built and tested in the simulator; G3–G7 for phase 3 | Claude, after the operator's OK |
| V3 | The VM runs that version; `scripts/smoke_test.py` passes | Claude |
| V4 | The test files from S2 in the archive, in a folder "H2C test" | Operator, Claude |
| V5 | The test printer idle, clean plate, nothing queued on it | Operator |

## Results

Fill in on the day: check, date, firmware, result (passed, partial, failed), note. Then copy to
[checklist.md](checklist.md) and [compat-matrix.md](../compat-matrix.md).

| Check | Date | Firmware | Result | Note |
|---|---|---|---|---|
| | | | | |
