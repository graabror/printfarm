# Quality record: design proposal for printfarm

| | |
|---|---|
| Status | Proposal, for the maintainer to decide on. Nothing is built. Revision 2 (2026-12-09): qualifying sliced files, an exact file copy and hash proof, raw data kept, and a draft report. |
| Written | 2026-12-09, against printfarm `main` at 1.0.13 (commit `7507857`) |
| Asked for by | FDM Instructor (instructor and farm operator) |
| Feature name in the app | **Quality record** (EN), *Kvalitetslogg* (NO), *Протокол якості* (UK). The NO and UK words are suggestions for the translation round. |

> **About the name.** `app/domain/quality.py`, `app/web/quality_web.py` and `static/js/quality.js` already exist. They hold the
> slicer's "print quality" intents (Standard, Fine, Strong, Fast). To keep the two apart, this feature uses **record** in
> code, addresses and tables: `app/domain/records.py`, `/records`, `quality_records`. It never uses `quality_*`.

Markers used below:

- **[verified]** The printfarm code reads it today, and `docs/compat-matrix.md` says it was seen on a real printer.
- **[read, unverified]** The printfarm code reads it, but only in the simulator or from documentation.
- **[not read]** The printer protocol has it according to the documentation, but printfarm does not parse it yet. It has to be added and checked.
- **[not exposed]** The printer does not give it over the local interface printfarm uses.

---

## 1. Summary

The operator turns on **Quality record** when sending a job. From then on printfarm:

1. Samples the printer's telemetry for the whole print, every 10 seconds by default. That covers temperatures and targets, fans, speed, layer, progress, state, and errors.
2. Writes the samples straight to disk in a folder of its own, named with the date and time.
3. Takes a camera still when the print ends, on printers with a camera it can reach. It can also take one after the first layers.
4. Records the printer's identity and set-up: model, serial number, firmware, nozzle, operating hours, filament and plate.
5. Waits for an **inspection**. A person looks at the part and picks **Approved**, **Rejected** or **Failed**, with a reason and a note.
6. Generates a **PDF report** with the key facts, the temperature graph, the photos and the verdict. The PDF is kept in the same folder.
7. Copies the **exact sliced file** that was printed into the folder, with its SHA-256 hash in a separate file. Proof that this file was the one printed is listed in section 6.5.
8. When the verdict is **Approved**, marks the sliced file as **Qualified** in the file archive. Files › **Qualified files** lists every qualified file with its report (section 4.6).

**Purpose.** A quality record *qualifies a sliced file*: it is documented proof that this exact file, on this printer
type with this nozzle, material and plate, gave this result. The farm runs it once on a new or changed file, not on
every print. That is why it is **off by default** in two ways. The feature is switched off in Settings › Features
until an admin turns it on. When it is on, the check box in the print dialog is still unticked every time the dialog
opens.

A print gets a record only when someone has turned it on before the start. Nothing changes for other prints.

**Draft report:** `QA report - draft example.pdf` in the same folder shows the proposed layout. It uses simulated
data, and an illustration where the camera photo would be.

---

## 2. What the printers expose (from printfarm's code)

Every live value reaches the app as a `StatusDelta` (`app/domain/status.py`, `STATUS_FIELDS`). The manager merges them into one
`PrinterSnapshot` per printer. A value the printer has not sent in the current session is *unknown*, and the record
must keep it unknown rather than invent one.

### 2.1 Live telemetry

| Data | Bambu Lab (LAN MQTT, `adapters/bambu/codec.py`) | Prusa (PrusaLink, `adapters/prusalink/codec.py`) |
|---|---|---|
| Print state, raw state | `gcode_state` [verified] | `printer.state` [verified] |
| Progress %, remaining time | `mc_percent`, `mc_remaining_time` (assumed to be minutes, marked VERIFY) [verified] | `job.progress`, `job.time_remaining` [verified] |
| Job name, file | `subtask_name`, `gcode_file` [verified] | `/api/v1/job` file name [verified] |
| Plate number in the file | `plate_idx` (1 and up) [verified] | none (one plate per file) |
| Nozzle temperature and target | `nozzle_temper`, `nozzle_target_temper` [verified on P1S] | `temp_nozzle`, `target_nozzle` [verified on CORE One] |
| Bed temperature and target | `bed_temper`, `bed_target_temper` [verified] | `temp_bed`, `target_bed` [verified] |
| Chamber temperature | `chamber_temper`, read only on models with a real sensor: X1 family, P2S, H2 family. P1S sends a fixed 5 °C and is ignored [verified] | **not read**. The CORE One has a chamber sensor, but printfarm does not map a chamber value from PrusaLink (`chamber_sensor=None`). [not read, check whether PrusaLink sends it] |
| Per-nozzle temperatures (2 nozzles) | `device.extruder.info[]` on H2C/H2D [verified against a capture, not the screen] | XL 2T/5T per head: open in compat-matrix [not read] |
| Layer, total layers | `layer_num`, `total_layer_num` [verified] | [not exposed] |
| Print stage (heating, levelling…) | `stg_cur` [verified] | [not exposed] |
| Fans | part, aux, chamber, hotend in % (steps of about 7 %) [verified] | print fan and hotend fan in rpm [verified] |
| Speed | level 1–4 and % [verified] | speed % [verified] |
| Chamber light | `lights_report` [verified] | [not exposed] |
| Errors | HMS codes and `print_error` [verified] | `status_printer.ok/message` [verified] |
| Loaded filament (type, colour) per slot, active slot | AMS trays, external spool, `vir_slot` [verified] | [not read]. PrusaLink status in printfarm gives no filament. |
| Pressure advance K per slot | `k` [read, unverified] | [not exposed] |
| Door open | `stat` bit, only H2S and P2S [verified] | [not exposed] (CORE One reports no door) |
| Wi-Fi signal | `wifi_signal` [verified] | [not exposed] |
| Firmware | `get_version`, stored in `printer_firmware` [verified] | `/api/version` [verified] |
| Nozzle diameter | `nozzle_diameter` in status [verified: 0.6 reported on P1S] | `/api/v1/info nozzle_diameter` [verified] |
| Nozzle type (brass, hardened steel) | `nozzle_type` in the community docs [not read] | [not exposed] |
| AMS humidity, temperature, spool remaining %, spool RFID id | in the community docs (`humidity`, `temp`, `remain`, `tray_uuid`) [not read] | n/a |

### 2.2 Identity and counters

| Data | Bambu Lab | Prusa |
|---|---|---|
| Model | Entered at registration (`printers.model`) [verified] | Entered at registration. PrusaLink does not report the model (compat-matrix). |
| Serial number | Entered at registration. MQTT needs it for its topics (`printers.serial`) [verified] | `printers.serial` is usually empty. PrusaLink's OpenAPI lists `serial` in `/api/v1/info` [not read, check on a CORE One] |
| Operating hours | [not exposed] over LAN. printfarm counts hours itself (`app/domain/hours.py`, the `printer_hours` table). The total is known only when an admin has entered a start value. | The same |
| This print's duration | From the job's observed start to its end (`jobs`, `prints`) [verified] | The same |

### 2.3 Filament use and plate

| Data | Source | Status |
|---|---|---|
| Planned filament per material (grams) | Bambu 3MF `slice_info` `used_g`. printfarm already parses it into `FileProfile.filaments[].used_g` | [verified from files] |
| Planned filament, Prusa | `; filament used [g]` / `[mm]` in the G-code/bgcode metadata. `FileProfile` says "Empty for Prusa". | [not read], a small parser addition |
| **Actual** filament used | Neither printer reports grams used. For a print that ends early, estimate it as planned × progress %, and label it as an estimate. | [not exposed] |
| Material sent with the job | `jobs.material`, `jobs.feeder`, `jobs.slots` | [verified] |
| Plate (build-plate type: Textured PEI, Cool Plate…) | Bambu 3MF `Metadata/project_settings.config` → `curr_bed_type` | [not read], needs a parser addition. Prusa files do not say which sheet is used, so the inspector enters it. |
| Plate (which plate in a multi-plate 3MF) | `jobs`/`StartSpec.plate_param`, status `plate` | [verified] |
| Plate (Projects: the plate as one unit of production) | `project_plates` row (`job_id` PK) | [verified] |

### 2.4 Camera

| Model | How (`app/models.py camera_kind`, `adapters/bambu/adapter.py`) | Status |
|---|---|---|
| P1S, P1P, A1, A1 mini | JPEG frames over TLS on port 6000 | **verified on P1S** 2026-11-29 |
| X1C, X1, X1E, P2S, H2S, H2D, H2C | RTSPS on port 322 through `ffmpeg` on the server. On H2, "LAN-only liveview" must be on. | built, **not verified on a printer** (roadmap: "camera over RTSPS") |
| Read-only printers (production X1C, H2C…) | `CameraService.available()` refuses them until tested | no image |
| Prusa CORE One / L, MK4S, XL | No camera over PrusaLink in printfarm. The optional Buddy3D camera is its own network device. Prusa's help page says it gives **local RTSP** at `rtsp://<camera-ip>/live` (unencrypted, port 554). printfarm could reuse its ffmpeg path with a camera address per printer. | [not read], new and untested. Prusa Connect snapshots are a cloud service and are ruled out (no internet). |
| Any printer | The **slicer thumbnail** of the file (`job_thumbnail`, `/jobs/{id}/thumb.png`) can go in the report as the "expected" picture next to the photo | [verified] |

**What this means for the record.** Temperatures, progress, fans, errors and the job work on both brands today. Layer,
stage and filament slots are Bambu only. Serial number and nozzle diameter are known for Bambu. For Prusa they need one
small addition (`/api/v1/info serial`). Operating hours come from printfarm's own counter. Filament is the slicer's plan,
not a measurement. The plate type needs a parser for Bambu, and an inspector field for Prusa. The end-of-print photo is
proven on P1 and A1, likely on X1, P2S and H2 (untested), and missing on Prusa unless a Buddy3D camera address is added.

---

## 3. Goals and non-goals

**Goals**

- G1. Opt-in per job, chosen before the start. It is off by default.
- G2. A complete telemetry log for the whole print, safe against app restarts, with gaps shown as gaps.
- G3. An end-of-print photo wherever a camera is reachable.
- G4. Printer identity and set-up stored with the record.
- G5. Its own folder per record, named by date and time, never overwritten, easy to copy off the server by hand.
- G6. A human inspection step with a clear verdict that agrees with the Projects verdicts.
- G7. A PDF report with the key facts, a temperature graph, photos and the verdict, readable in EN, NO and UK.

**Non-goals (for now)**

- Automatic defect detection from the camera (roadmap item I, "local AI").
- Measuring real filament use (no sensor gives it).
- Recording prints started outside printfarm without anyone arming them. See 4.1 for the manual "Record next print".
- Cloud upload, e-mail, or a link to an ERP system.

---

## 4. How the user works with it

### 4.1 Turning it on

- **Print dialog** (`_print_dialog.html`, `static/js/print.js`): a check box **Quality record (qualify this file)** under the timelapse box. It is off each time the dialog opens, the same as timelapse. It is shown only when the `records` feature is on. It works for one printer or many: each job gets its own record.
- Next to the check box, the dialog shows the file's qualification state for the chosen printer type: **Not qualified yet**, **Qualified on 2026-12-09 (report)**, or **Qualification failed (report)**. That way nobody runs QA twice by accident, and nobody forgets it on a new file.
- **Projects** (Should): a switch per project or per part, **Quality record for every plate**. A project plate then gets a record without a check box.
- **Record next print** (Could): a button in the printer panel for a print that will be started on the printer's screen or from Bambu Studio. The next observed start on that printer gets the record. The arming expires after 2 hours. printfarm did not send the file, so such a record has no file copy and cannot qualify a file; it documents the print only.

### 4.2 During the print

- The tile shows a small record mark (●) while recording.
- The record page `/records/{id}` shows the live graph. It reuses the panel's chart code (`wall.js chartGeom`) with the full print instead of 30 minutes.
- After layer 2 or 3 (Bambu `layer`), or 10 minutes into PRINTING on Prusa, one **first-layer still** is taken (Should, setting).

### 4.3 When the print ends

- printfarm sees the end through the job's `outcome` (`FINISHED`, `FAILED`, `CANCELLED`, `UNKNOWN`) in `app/domain/jobs.py`.
- It waits for the **photo delay** (default 20 s, so the head has parked) and takes the end photo. It retries twice, 15 s apart. A missing photo is noted in the record ("no camera", "liveview off", "unreachable") and never blocks anything.
- The record moves to **Awaiting inspection**. Attention gets a line in a new group, **Records to inspect**, oldest first, with the same pattern as "Waiting to be cleared".

### 4.4 Inspection

On the record page, an operator or admin sees the end photo next to the slicer thumbnail, the graph, a summary of
deviations (see 6.3), and the job facts. They then choose:

| Verdict | When | Reason | Projects verdict |
|---|---|---|---|
| **Approved** | The print finished and the part passed visual inspection | optional note | `accepted` |
| **Rejected** | The print finished, but the part does not pass (defect, wrong dimension, surface) | **required**: one or more defect categories and/or a note | `rejected` |
| **Failed** | The print did not finish: the printer failed, it was cancelled, or printfarm did not see the end | **required**: a short reason | `rejected` |

**Why three, and why these three.** The FDM Instructor asked for "approved, not approved, or failed". It helps quality work to keep
"printed but not good enough" (**Rejected**) apart from "never completed" (**Failed**). The first points at settings,
material or design. The second points at the machine or the process. Projects already counts "failed by themselves"
separately on the project page, so the split is not new.

- A print whose outcome is not `FINISHED` is pre-set to **Failed**, and **Approved** is not offered. This follows Projects, where "a print that failed or was cancelled is Rejected by itself".
- Defect categories (multi-select) are a short fixed list that the inspector can extend with a note: warping/lifting, layer shift, stringing, under-extrusion, over-extrusion, poor layer adhesion/delamination, surface defects (zits, blobs, seams), support problems, dimensional error, spaghetti/detached, contamination/colour, other. The list follows the AMS7100 defect vocabulary already used in the course material. An admin can rename it later (Could).
- Optional extra fields: **Spool / lot number** (traceability; Prusa and non-RFID spools have no other source), **Build plate** (filled in from the file for Bambu when 2.3 is built, chosen by hand otherwise), and **extra photos** uploaded from a phone (Could).
- **One verdict, two places.** When the record belongs to a project plate, clearing the plate on the tile with **Accepted**/**Rejected** *is* the inspection. It sets the record verdict (Accepted → Approved; Rejected → Rejected, or Failed when the outcome was not FINISHED). Setting the verdict on the record page clears the plate the same way (`ProjectService.clear`). **Change to Accepted/Rejected** on the job page (`ProjectService.correct`) updates the record too. There is never a second question for the same plate.
- When the inspection is saved, the PDF is generated at once and can be downloaded from the record page.
- **Corrections** keep history. A changed verdict writes a new `report/QA-report-v2.pdf` (v3…). Older PDFs are kept, because the folder is an archive. Who and when is kept for every verdict.

### 4.5 Finding records

- A **Records** page (`/records`) lists them with filters: printer, model, date, verdict, project, and awaiting inspection. **Download CSV** works as on the Plates tab.
- Each record offers **Download PDF** and **Download folder (.zip)**. The zip is for copying to a stick, since the intranet server is air-gapped.

### 4.6 Qualified files in the file archive

The aim is that the file archive (**Files**) shows which sliced files are proven.

- **What is qualified.** A qualification is for one *file content* (its SHA-256), on one *process*. The process is the printer model, nozzle diameter, material (type, and brand/colour as reported), and plate type. A 3MF or bgcode is sliced for one printer model already, so in practice it is "this file, with this nozzle, material and plate".
- **When a file becomes Qualified.** An inspection with verdict **Approved** qualifies the file for that process. A Rejected or Failed record does not, but it is shown in the file's history so the next attempt can learn from it.
- **Badge in Files.** The file list and the file page show a badge: **Qualified** (green, links to the report), **Not qualified**, or **Failed QA** (the latest record was Rejected or Failed). The file page lists every record for the file: date, printer, verdict, and report.
- **New section: Files › Qualified files** (the "qualified process" library). It is a list, not a folder copy: each line is a qualified file and process, with the file name, archive folder, printer model, nozzle, material, plate, qualified on/by, and a link to the report and the record folder. It can be filtered by model, material and folder, and has **Download CSV**. Operators send from here as from any file.
- **Re-sliced = not qualified.** Any change to the file gives a new SHA-256, so it is a new, unqualified file, even with the same name. The archive already stores files by SHA-256 (`files.sha256` is unique), so this needs no extra logic.
- **Revoke.** An admin can revoke a qualification, with a required reason. The record and its PDF stay. The badge becomes **Revoked**, with the reason. Revoke happens when, for example, a material batch has changed or a customer requirement is new.
- **Sending a different process.** If a qualified file is sent to a printer whose nozzle or material differs from the qualified process, the dialog says **Qualified for PETG HF 0.4 mm; this printer has PLA 0.6 mm**. This is information only, never a block (Could: an admin setting "Only qualified files for Projects").
- **Projects.** Projects already has its own file approval (`project_files.state = 'approved'`). The approval table shows the Qualified badge next to each file. Approving a file in a project stays a separate step; the badge helps that decision.

---

## 5. Roles

Uses the existing roles in `app/auth.py` (`viewer < operator < admin`).

| Action | Role |
|---|---|
| See records, graphs, photos; download PDF/zip/CSV | viewer |
| Turn on Quality record when sending; Record next print; inspect, give the verdict, correct it, regenerate the PDF | operator |
| Turn the feature on/off (Settings › Features); change the record settings; delete a record (with an audit entry) | admin |

Every verdict, correction, deletion and settings change goes to the audit log (`auth.audit`).

---

## 6. What a record contains

### 6.1 Folder

The folder keeps the **raw data and the consolidated report side by side**. Nothing in it is ever overwritten.

```
<records dir>/2026/12/2026-12-09_11-09-40_B07-2-3_bracket-v4/
    README.txt              what is in this folder, and how to check the hashes on Windows and Linux
    record.json             everything except the samples: identity, job, file, times, outcome, verdict history,
                            settings used, summary, the list of files
    file/
        bracket-v4.gcode.3mf          byte-exact copy of the sliced file that was sent (from the archive)
        bracket-v4.gcode.3mf.sha256   its SHA-256 on one line, in the standard "sha256sum" format
    raw/
        telemetry.csv       one row per sample (see 6.2)
        status.jsonl        the full printer status at every sample, all fields, unknown kept as unknown
        events.jsonl        state changes, errors (HMS codes with texts), pauses, filament changes, camera results
        printer-log.jsonl   the app's own event log for this printer between start and end (cross-check)
    photos/
        end.jpg             end of print (if taken)
        first-layer.jpg     after the first layers (if taken)
        thumbnail.png       the slicer's preview from the file
        inspection-1.jpg …  photos added at inspection (Could)
    report/
        QA-report-v1.pdf    the consolidated report; -v2, -v3 after corrections, the old ones kept
    SHA256SUMS              SHA-256 of every file above, rewritten when a file is added
```

- **Folder name:** local start time `YYYY-MM-DD_HH-MM-SS` (24-hour clock, no colons so it works on Windows and USB sticks), then the printer's short name or name, then the job name, both made safe for file names and cut to 40 characters. If the name is already taken, `-2` is added. Year and month subfolders keep the folders manageable with 500+ printers.
- **Records dir:** `<data dir>/records` by default. It can be changed with `PRINTFARM_RECORDS_DIR` (for a bigger disk or a mounted share). Document it in `docs/operations/configuration.md` and both `printfarm.env` examples.
- **Never overwritten, never deleted automatically.** Attention warns when free space under the records dir drops below 2 GB.
- **Size:** CSV ≈ 1 MB and `status.jsonl` ≈ 3–5 MB for a 10-hour print at 10 s; two JPEGs ≈ 100–400 KB; PDF ≈ 300 KB; plus the sliced file itself (typically 1–20 MB). That is about 5–25 MB per record. Since QA runs once per new file and not on every print, the total stays small.

### 6.2 telemetry.csv

UTF-8, comma-separated, header row, ISO times with offset, `.` as the decimal point. An empty cell means unknown, never 0.

```
time, elapsed_s, state, stage, progress_pct, layer, layer_total, remaining_s,
nozzle_temp, nozzle_target, bed_temp, bed_target, chamber_temp,
nozzle2_temp, nozzle2_target,                      # two-nozzle models only, else empty
fan_part, fan_aux, fan_chamber, fan_hotend,        # % (Bambu) or rpm (Prusa); the unit is in record.json
speed_level, speed_pct, filament_source, filament_type, door_open, wifi_dbm, fresh
```

`fresh` is 0 when the snapshot was STALE or the printer was disconnected. The graph then shows a gap, the same rule as `temp_history.py`.

### 6.3 Computed summary (in record.json and on the report)

- Planned vs actual print time (`FileProfile.estimated_s` against the observed start and end).
- Per channel (nozzle, bed, chamber) while PRINTING: min, max, mean, and **% of time within ±5 °C of the target** after it was first reached, plus the largest drop below target and how long it lasted. The ±5 °C band is a setting.
- Errors and HMS codes during the print, with their texts (`app/hms.py`).
- Pauses (count, total time), speed changes, filament changes.
- Flags shown as **warnings, never as a verdict**: target not held, a gap in telemetry longer than 2 minutes, the printer reported an error, or the photo is missing.

### 6.4 Identity and set-up (record.json `printer`, `job`)

Taken once at the start, and updated at the end if a value arrived later:

- Printer: name, short name, rack/level/position, vendor, model, **serial number** (see 9), firmware, nozzle diameter (and nozzle type when parsed), operating hours at start and at end (`HoursCounter.get`: counted hours, start value, total or "since <date>"), AMS units.
- Job: job id, file name, file SHA-256, file id in the archive, slicer profile, material, feeder/slots used, plate number, plate type (when known), planned grams per filament, sent by, sent at, observed start, end, outcome, timelapse on or off.
- Project (if any): project, reference, part, parts per plate, project plate.
- printfarm version, sample interval, setting values in force.

---

### 6.5 Proof that this file was printed

A printer cannot sign what it printed, so no single check is absolute proof. printfarm can, however, build a chain of
checks that each rely on code that already exists. Together they make a swapped file very unlikely. The report lists
each check with a tick or a cross:

| # | Check | Where it comes from in printfarm | Bambu | Prusa |
|---|---|---|---|---|
| 1 | The archived file, the copy in the folder, and `file/*.sha256` have the same SHA-256 | The archive stores files by SHA-256 (`files.sha256` unique); the job keeps `jobs.sha256` | yes | yes |
| 2 | The name sent to the printer carries the first 8 characters of that hash | `jobs.py`: `remote_name = <name>_pf<sha256[:8]><ext>` | yes | yes |
| 3 | The printer confirmed the transfer with the exact file size | `upload()` confirms the size at the printer (`RemoteFile.size`) | yes (FTPS) | yes (PrusaLink) |
| 4 | The printer reported that file and the job marker at the observed start | `StartSpec.marker` must be found in the printer's job name (`START_OBSERVED`) | yes | yes |
| 5 | The plate's G-code MD5 was sent with the start command | `StartSpec.gcode_md5` from `FileProfile` | yes; whether the printer refuses a mismatch is **not verified** | n/a |
| 6 | The folder has not been changed since | `SHA256SUMS` lists every file; the hash of `SHA256SUMS` is stored in the database (`quality_records.sums_sha256`) and printed in the report | yes | yes |

- **Separate hash file.** `file/<name>.sha256` holds only the hash and the file name, in the format `sha256sum -c` reads. On Windows the check is `certutil -hashfile <file> SHA256`, or `Get-FileHash` in PowerShell. `README.txt` explains both.
- **What it does not prove.** It does not prove that nobody changed the file *on the printer's storage* after the transfer, or which physical part came off the plate. The camera photo and the inspector cover the second point.

## 7. How it fits printfarm's architecture

### 7.1 New and changed modules

| Where | What |
|---|---|
| `app/domain/records.py` (new) | `RecordService`: create a record for a job, start/stop recording, sample, finalise, verdict, correct, file layout, summary maths. No web code. |
| `app/domain/record_pdf.py` (new) | Builds the PDF from `record.json` + `telemetry.csv` + photos. Pure function `build(record_dir, lang) -> bytes`. See section 8. |
| `app/domain/records.py`: qualification | `qualification(sha256, model, nozzle, material, plate) -> state`, `qualified_files(filters)`, `revoke(...)`. It is computed from `quality_records`, so no second source of truth. |
| `app/web/files.py`, `templates/files*.html` | Badge in the file list and file page; new tab or page **Files › Qualified files** (`/files/qualified`); records list on the file page. |
| `app/web/records_web.py` (new) | Routes: `GET /records`, `GET /records/{id}`, `GET /api/records/{id}/series`, `POST /api/records/{id}/verdict`, `GET /records/{id}/report.pdf`, `GET /records/{id}/folder.zip`, `GET /records/{id}/photo/{name}`, `POST /api/printers/{pid}/record-next` (Could). Registered like `quality_web.py` and `stock_web.py`. |
| `app/web/templates/records.html`, `record.html` (new); `static/js/records.js` (new) | List page and record page; chart from `wall.js`, factored into a shared helper if that is cleaner. |
| `app/db.py` | One new migration at the end of the list (see 7.3). |
| `app/features.py` | `FEATURES["records"] = False`; `PATHS` add `("/records", "records")`, `("/api/records", "records")`. |
| `app/web/settings_menu.py` | Page **Settings › Quality records** (admin, feature `records`). |
| `app/domain/requests.py`, `app/web/queues.py`, `app/domain/jobs.py` | Carry a `record` flag exactly as `timelapse` is carried (`print_requests.record`, `jobs.record`). |
| `app/domain/projects.py` | Call `RecordService` from `clear()` and `correct()`. Optional `record_plates` flag on projects/parts. |
| `app/web/app.py` | Build `RecordService(db, manager, camera, hours, settings)`, start its loop with the other tasks (next to `temp_history.run()`), and put it on `app.state`. |
| `app/web/tiles.py`, `wall.js` | A record mark on the tile; Attention group "Records to inspect". |
| `app/backup.py` | Optional section `records` (off by default because of size), the same as `files`. |
| `app/adapters/prusalink/adapter.py` | (Should) Read `serial` from `/api/v1/info` into a new status field `serial_reported`. |
| `app/files/profile.py` | (Should) Parse Prusa `filament used [g]` and Bambu `curr_bed_type`. |

### 7.2 Where the data comes from: sampling

- **Do not hook into the adapters.** The adapters already normalise everything into the manager's snapshots. `RecordService.run()` is an asyncio loop like `TempHistory.run()`. Every `interval_s` (default 10 s, setting 5–60) it reads `manager.snapshot(pid)` for **printers with an active record only**, and appends one CSV row.
- PrusaLink polls every 2 s while printing. Bambu P1 sends changes only, and the snapshot holds the merged state. So a 10 s read of the snapshot gives true values on both, and costs nothing extra on the network. The camera is the only extra connection.
- **Events:** compare each sample with the previous one (state, errors, active filament, pause) and write to `raw/events.jsonl`. Each sample also writes the full snapshot to `raw/status.jsonl`. The app's `event_log` (`app/domain/eventlog.py`) already holds state and error events per printer. At the end, copy that printer's events between start and end into `raw/printer-log.jsonl` as a cross-check.
- **Writing:** open the CSV in append mode, write each row, and `flush()` every sample; `fsync` every 60 s and at the end. A crash loses at most one minute. With 700 printers at 10 s, that is 70 small appends a second, which is light.
- **Start of recording:** when the job reaches `START_OBSERVED` (the observed start, not the request). Samples taken from the send until then (PREPARING, heating) are kept too, marked by `state`. Heating is part of the thermal history.
- **End:** when `jobs.outcome` is set. Take the photo, finalise `record.json`, set state `awaiting_inspection`.
- **App restart in the middle of a print:** records in state `recording` are picked up again at start-up. The gap is visible in the CSV (no rows), and an event `app_restart` is written. If the job ended while the app was down, the outcome is taken from the job and the end photo is tried at once.
- **The printer prints something else** (outcome `UNKNOWN`): the record closes as Failed-pending-inspection with the note "the end was not seen".

### 7.3 Data model (migration)

```sql
ALTER TABLE print_requests ADD COLUMN record INTEGER NOT NULL DEFAULT 0;
ALTER TABLE jobs ADD COLUMN record INTEGER NOT NULL DEFAULT 0;
CREATE TABLE quality_records (
    id INTEGER PRIMARY KEY,
    job_id INTEGER UNIQUE REFERENCES jobs(id) ON DELETE SET NULL,   -- NULL for "record next print"
    printer_id TEXT NOT NULL,
    printer_name TEXT NOT NULL,          -- as it was, like prints/project_plates
    model TEXT NOT NULL,
    folder TEXT NOT NULL UNIQUE,         -- relative to the records dir
    state TEXT NOT NULL CHECK (state IN ('armed','recording','awaiting_inspection','inspected','abandoned')),
    armed_by TEXT NOT NULL, armed_at TEXT NOT NULL,
    started_at TEXT, ended_at TEXT,
    outcome TEXT,                        -- FINISHED | FAILED | CANCELLED | UNKNOWN (from jobs.outcome)
    verdict TEXT CHECK (verdict IN ('approved','rejected','failed')),
    defects TEXT NOT NULL DEFAULT '[]',  -- JSON list of category keys
    note TEXT NOT NULL DEFAULT '',
    lot TEXT NOT NULL DEFAULT '',
    plate_type TEXT NOT NULL DEFAULT '',
    verdict_by TEXT, verdict_at TEXT,
    report_version INTEGER NOT NULL DEFAULT 0,
    photo_end TEXT,                      -- 'ok' | i18n key of the camera error
    warnings TEXT NOT NULL DEFAULT '[]',
    -- the file and process this record qualifies (copied at creation, so it survives file deletion)
    file_id INTEGER REFERENCES files(id) ON DELETE SET NULL,
    file_sha256 TEXT NOT NULL,
    file_name TEXT NOT NULL,
    nozzle REAL, material TEXT NOT NULL DEFAULT '', process_key TEXT NOT NULL,  -- model|nozzle|material|plate
    sums_sha256 TEXT,                    -- hash of SHA256SUMS, sealed at each report
    revoked_by TEXT, revoked_at TEXT, revoke_reason TEXT
);
CREATE INDEX quality_records_file ON quality_records(file_sha256, process_key);
CREATE INDEX quality_records_state ON quality_records(state);
CREATE INDEX quality_records_printer ON quality_records(printer_id, id);
CREATE TABLE quality_record_verdicts (    -- history: every verdict and correction
    id INTEGER PRIMARY KEY,
    record_id INTEGER NOT NULL REFERENCES quality_records(id) ON DELETE CASCADE,
    verdict TEXT NOT NULL, defects TEXT NOT NULL, note TEXT NOT NULL,
    by TEXT NOT NULL, at TEXT NOT NULL, source TEXT NOT NULL  -- 'record' | 'plate_clear' | 'job_correct'
);
-- Should: per project/part default
ALTER TABLE projects ADD COLUMN record_plates INTEGER NOT NULL DEFAULT 0;
```

The samples themselves are **not** stored in SQLite. They go to the CSV, for the same reason `temp_history.py` gives:
700 printers would mean too many database writes. The folder is the archive. The table is the index.

### 7.4 Settings (Settings › Quality records, admin)

Stored in the `settings` table like the start rules. Every setting has a working default:

| Setting | Default | Range |
|---|---|---|
| Sample interval | 10 s | 5–60 s |
| End photo delay | 20 s | 0–120 s |
| First-layer photo | on (where a camera exists) | on/off |
| Temperature band for "target held" | ±5 °C | 1–20 °C |
| Report language | the app's default language | EN / NO / UK |
| Company/site name on the report | empty | text |
| Defect categories | the list in 4.4 | (Could) editable |
| Show the full serial number in the report | on | on/off (see 9) |

`PRINTFARM_RECORDS_DIR` is an environment variable, not a page setting, because it is part of the installation.

### 7.5 Texts (i18n)

- All new texts go in `app/web/i18n/en.json` under `record.*`. Use the glossary's words: plate, job, send, observed start, Accepted/Rejected in Projects.
- `nb.json` and `uk.json` are filled in by the translation round before release, as `CLAUDE.md` says. The release check refuses a release with a missing text.
- The PDF uses the same keys, rendered in the chosen report language.

### 7.6 Documents to update in the same commit (`docs/release-checklist.md`)

New `docs/features/quality-records.md`; this design as `docs/design/quality-records.md`; `app/web/help/user-guide.md`
(a new section and the Settings table, section 8); `docs/glossary.md` (Quality record, inspection, Approved/Rejected/Failed);
`docs/operations/configuration.md` and both `printfarm.env` examples (`PRINTFARM_RECORDS_DIR`); `docs/features/projects.md`
(the link to the verdict); `docs/roadmap.md`; `CHANGELOG.md`; `THIRD_PARTY.md` if a package or font is added.

---

## 8. The PDF report

### 8.1 Layout (A4 portrait, 2 pages)

See **`QA report - draft example.pdf`** for the proposed look. It was made with reportlab and simulated data; the
script is in `_source/make_report.py`, which the implementer can use as a starting point.

1. **Header:** site name, "Quality record", record id, folder name, report version, generated at (24-hour clock).
2. **Result banner:** Approved (green) / Rejected (red) / Failed (grey-red). On Approved it says **File qualified: <file>** for <model · nozzle · material · plate>. A correction says "Corrected from X by Y at Z".
3. **Job:** file name, SHA-256 (short), plate number and type, material and planned grams, slicer profile, sent by, project/part (if any), planned vs actual time, outcome.
4. **Printer:** name and location, model, serial number, firmware, nozzle, operating hours at start/end, filament loaded (type, colour, slot), lot number.
5. **Temperature graph** across the page width. Nozzle, bed and chamber as solid lines, their targets as thin dashed lines, gaps where the data was unknown, the time axis as hh:mm from the start, pauses and errors marked on the axis. Draw it as vector graphics: it stays sharp when printed and needs no plotting library.
6. **Temperature summary table** (6.3) and warnings.
7. **Photos:** end photo, first-layer photo and slicer thumbnail, side by side with captions and the time each was taken.
8. **Events:** errors and HMS codes with texts, pauses, filament changes (maximum about 20 lines, the full list is in the folder).
9. **Proof that this file was printed:** the checks in 6.5, each with a tick or a cross.
10. **Inspection:** verdict, defects, note, inspector and time, and a line for a signature on paper.
11. **Footer:** printfarm version, page x/y, the folder name and where the raw data is.

### 8.2 How to make the PDF (a decision for the maintainer)

printfarm has no PDF library today (`requirements.txt`), and `CLAUDE.md` is strict about third-party packages. The report
must also show **Cyrillic** text (Ukrainian report language, and job names, notes and printer names typed in Ukrainian).
The 14 built-in PDF fonts cannot show Cyrillic, so a TrueType font must be embedded either way.

| Option | For | Against |
|---|---|---|
| **A. `reportlab` (BSD) + a system font** (DejaVu Sans from the OS package `fonts-dejavu-core`, found at run time) | Mature; embeds and subsets TrueType; vector graphics for the chart; JPEG/PNG images; about 150 lines of our code | A new package, which must go into `requirements.txt`, `THIRD_PARTY.md`, the deb, Docker and the USB installer wheels. The font must be a dependency of the deb/Docker image. |
| **B. Our own small PDF writer** (text, lines, JPEG via DCTDecode) + the same system font, embedded with a minimal TrueType subsetter | No new package; fits "we write our own code" | The TrueType embedding and subsetting is the hard part: about 500–800 lines to write and test. |
| **C. A print view only** (`/records/{id}/print`: HTML + SVG chart; the user saves it as PDF from the browser) | No dependency at all; fonts handled by the browser | No PDF in the folder unless a person saves one, which does not meet "store the PDF with the data" |

**Recommendation: A, with C as a free extra.** The print view costs little, since the record page is already most of it.
If no Cyrillic font is found on the server, the PDF falls back to Helvetica, and the record page shows a warning:
"Install fonts-dejavu-core for Ukrainian text in reports". The report is never silently wrong. The maintainer decides
between A and B, because adding a package is the maintainer's call under `CLAUDE.md`.

---

## 9. Safety, privacy and rules from `CLAUDE.md`

- **Read-only towards the printer.** Recording only reads snapshots and takes camera stills, which uses the same `CameraService` with its rate limit (6 in parallel, 9 s cache). It sends nothing to the printer. Turning the chamber light on for the photo would be a control action, so it is left out (or kept as a separate admin setting, off by default).
- **Read-only printers:** the camera stays off for them as today. Telemetry can still be recorded with "Record next print", because it only reads.
- **Serial numbers:** `CLAUDE.md` forbids serial numbers in Git, logs, test data, issues and chat, and the UI masks them today. A local archival report is none of those, and the serial is the reason the report exists. So the full serial goes in `record.json` and the PDF, behind the admin setting "Show the full serial number in the report" (on by default). The web pages keep masking it for viewers. Tests use made-up serials. **Maintainer to confirm.**
- **Camera images** may show people standing near the printer. They stay on the local server, are not part of what printfarm ships, and are only shown to logged-in roles.
- **No internet.** Nothing in this feature fetches or sends anything outside the LAN.
- **24-hour clock** everywhere, including folder names and the PDF.

---

## 10. Edge cases

| Case | Behaviour |
|---|---|
| Record is ticked, but the start is rejected or never observed (`NOT_STARTED`) | The record is `abandoned`, and its folder is kept with what was sampled and a note |
| Paused for an hour | Sampling continues, and the pause is marked on the graph |
| Printer disconnects mid-print | Empty rows are not written. The gap shows. An event says when contact was lost and came back. |
| App restarts mid-print | 7.2: resumed, with the gap marked |
| Multi-send to 20 printers | 20 jobs, 20 records, 20 folders |
| Same printer, next print starts before inspection | The old record stays `awaiting_inspection`. Nothing blocks the printer (unlike Projects' plate clearing, which has its own rules). |
| Camera fails | The record says why (`camera.err.*` key). The report shows "No photo: <reason>". |
| Two-nozzle printer (H2C/H2D) | Both nozzles are in the CSV and the graph. Which is left or right is not documented (status.py), so they are named "Nozzle 1/2". |
| Disk full | Recording stops with an Attention error. The print itself is never touched. |
| Feature switched off while records exist | Hidden, not deleted (`features.py` rule). Running records finish quietly. |

---

## 11. Testing and verification

- Unit tests with the simulator (`app/adapters/sim`): a full scenario from send → observed start → FINISHED gives a folder with CSV rows, `record.json`, a photo (the simulator draws an SVG image; convert it, or allow SVG/PNG for sim), and state `awaiting_inspection`.
- A FAILED scenario gives a pre-set Failed, and Approved is not offered.
- Verdict round trip with Projects: tile Accepted → record Approved; record Rejected → plate rejected; job-page correction → record corrected, history row added, `QA-report-v2.pdf` written, v1 kept.
- Restart in the middle: the record continues, and the gap is visible.
- Roles: a viewer cannot set a verdict; an operator cannot delete.
- PDF: starts with `%PDF`, contains the job name, the Ukrainian text renders with the font present, and the fallback works without it.
- The folder name is Windows-safe and unique.
- `tests/test_docs_consistency.py`, the i18n checks and `scripts/release_check.py` pass.
- **Physically verified, as separate lines in the changelog:** P1S end photo (port 6000), P2S/H2S end photo (RTSPS, which is still open on the roadmap), CORE One record without a camera, Prusa `serial` from `/api/v1/info`.

---

## 12. Phasing

| Phase | Content |
|---|---|
| **1 (MVP)** | Feature switch (off); check box in the print dialog (off); sampling to CSV and `status.jsonl`; end photo; exact file copy + `.sha256` + `SHA256SUMS`; `record.json`; record page with graph; Approved/Rejected/Failed; PDF (option A) with the proof checks; list page; zip download; Attention group; **Qualified badge in Files and Files › Qualified files** |
| **2** | Projects link (clear ⇄ verdict, per-project switch); first-layer photo; Prusa serial; Prusa planned grams; Bambu plate type; CSV export of the list |
| **3** | Record next print (prints not started from the app); Buddy3D RTSP camera address for Prusa; editable defect list; extra photos at inspection; backup section |

---

## 13. Open questions for the maintainer and the FDM Instructor

1. PDF route: option A (reportlab) or B (own writer)? (8.2)
2. Full serial number in the report: OK with the setting described in 9?
3. Verdict words: **Approved / Rejected / Failed** in the record, while Projects keeps **Accepted / Rejected**. Should Projects be renamed to match, or the record use "Accepted"? (Recommendation: keep both as they are. The mapping is one-to-one, and "Approved" reads better on a QC document.)
4. Should a record be required (not optional) for some projects, for example for a customer that needs documentation? (The current proposal: opt-in only, as the FDM Instructor asked, with the per-project switch in phase 2.)
5. Records dir: is the default under the data dir fine on the farm's server, or should it point to a larger disk from day one?
6. Is there a Buddy3D camera on any CORE One at the farm? If not, phase 3's Prusa camera can wait.
7. What makes a "process" for qualification: model + nozzle + material + plate (proposed), or should the material brand or the exact spool lot be part of it too?
8. Should Projects be able to require a Qualified file before a part can be printed (Could, off by default)?
