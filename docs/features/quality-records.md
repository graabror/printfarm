# Quality records

A **quality record** documents one print so that a sliced file can be *qualified*: proof that this exact file, on
this printer type with this nozzle, material and plate, gave a part that passed inspection. The design, with the
reasons behind each choice, is in [design/quality-records.md](../design/quality-records.md). The agreed report
layout is [design/quality-records-report-draft.pdf](../design/quality-records-report-draft.pdf).

Code: `app/domain/records.py` (`RecordService`), `app/domain/record_pdf.py` (the PDF), `app/web/records_web.py`
(pages), `app/web/templates/records.html`, `record.html`, `files_qualified.html`, `admin_records.html`,
`_record_badge.html`, `static/js/records.js`, `static/css/records.css`. Tests: `tests/test_records.py`.

## Turning it on

- **Settings › Features › Quality records** (admin). Off by default. Off means hidden: `/records`, `/api/records`,
  `/files/qualified` and `/settings/records` answer 404, and the print dialog has no check box. A record that is
  running when the feature is switched off finishes quietly.
- **Print dialog:** the check box **Quality record (qualify this file)**, unticked each time the dialog opens. It
  works for one printer, several printers and "Any free printer": each job gets its own record. Under it the
  dialog shows the file's state for each printer type that fits (Not qualified yet / Qualified on … /
  Qualification failed on … / Qualification revoked on …) with a link to the record.
- The flag travels like `timelapse`: `print.js` → `POST /api/requests` (`record: true`, a plain `true` only) →
  `plan_send` (only while the feature is on) → `print_requests.record` → `jobs.record` in `_dispatch`.

## What happens

`RecordService.run()` is one asyncio loop, started next to `TempHistory.run()`. It never hooks into the adapters
or the job code. Each round (1 s) it:

1. makes a record for every job with `record = 1` that has none (`armed`): the folder, a byte-exact copy of the
   archived file with its SHA-256 checked against `jobs.sha256`, `file/<name>.sha256`, the slicer preview,
   `README.txt` and a first `record.json` with the printer's identity;
2. follows the job: `START_OBSERVED` → `recording`; `outcome` set → finalise; `CANCELLED`, `REJECTED`,
   `NOT_STARTED` or 72 h without a start → `abandoned` (a retried job that starts after all brings it back);
3. samples `manager.snapshot()` every **Sample interval** (default 10 s) for records that are armed or recording:
   one row in `raw/telemetry.csv`, the whole status in `raw/status.jsonl`, and events for what changed (state,
   pause, errors with HMS texts, contact lost/back, filament, speed) in `raw/events.jsonl`. Rows are flushed at
   once, fsynced every 60 s and at the end. Unknown is an empty cell, never 0; `fresh = 0` marks old data.

At the end it waits the **photo delay** (default 20 s), takes a still through `CameraService` (twice more 15 s
apart if it fails; the error key is kept when it does not come), copies the app's event log for the printer to
`raw/printer-log.jsonl`, computes the summary (design 6.3), the warnings and the proof checks (design 6.5), writes
`record.json` and `SHA256SUMS`, stores the hash of `SHA256SUMS` in `quality_records.sums_sha256`, and sets
**Awaiting inspection**. Attention lists it under **Quality records**, oldest first.

After a restart, records that were recording go on; an `app_restart` event marks the gap (no rows were written).
A full disk stops the recording of that record with an Attention line; the print is never touched. Attention also
warns when less than 2 GB is free under the records folder.

## Inspection and the report

On `/records/{id}` an operator chooses **Approved**, **Rejected** or **Failed**, with defect categories, a note,
the build plate and the spool/lot number. Rejected and Failed need a defect or a note. A print whose outcome is
not `FINISHED` is pre-set to Failed and cannot be Approved (the API refuses it too). Saving writes
`report/QA-report-v<n>.pdf`; a correction writes v2, v3 … and keeps the older ones. Every verdict is a row in
`quality_record_verdicts` and an audit entry. Before the inspection **Preview PDF** makes a report that is not
saved.

The PDF (A4, normally 2 pages) follows the draft: header, result banner, end photo and slicer preview, the sliced
file and the machine, the temperature table (min, max, mean, % within ±band of the target, the largest drop and
how long it lasted), warnings, the temperature graph as vector lines (targets dashed, gaps where data was unknown
or old, heating shaded, pauses marked, min and max of the nozzle), progress and part fan, events, the proof
checks, and the inspection with a signature line. A simulated printer's camera picture is an SVG drawing: it is
kept as `photos/end.svg`, and the PDF says so instead of showing it.

**Fonts:** Cyrillic needs DejaVu Sans. It is looked for in `PRINTFARM_REPORT_FONTS`, in `fonts/` next to the
program (`/opt/printfarm/fonts`), and in the system font folders (`fonts-dejavu-core`). Without it the PDF uses
Helvetica, shows "?" for other letters and prints a warning in its footer, and the record page and Settings ›
Quality records say so. It is never silently wrong.

## Qualified files

Computed from `quality_records` every time; there is no second source of truth.

- A file (its SHA-256) is **Qualified** when it has an Approved record that is not revoked; **Failed QA** when the
  latest verdict is Rejected or Failed; **Revoked** when its only Approved records are revoked. A re-sliced file has
  a new SHA-256 and no records, so it is never qualified.
- The process is `model|nozzle|MATERIAL|plate` (`process_key`), stored with the record. The plate comes from the
  inspection.
- **Files** shows the badge on each file, buttons to **Qualified files** and **Quality records**, and the file page
  lists its records. **Files › Qualified files** (`/files/qualified`) filters by printer type, material, folder and
  name, has **Download CSV**, and a print button per file.
- An admin can revoke a qualification with a required reason. The record and its PDFs stay.

## TDP packages (TDP Builder)

Files › **TDP packages** (`/files/tdp`, operators import, everyone signed in sees the list) reads in the zip that
TDP Builder releases (`TDP_<project>_v<N>.zip`). Every file listed in `manifest.json` must be in the zip with the
same SHA-256 and size, and `PACKAGE.sha256` must be the SHA-256 of `manifest.json`; otherwise nothing is imported.
Each sliced variant's file goes to Files › TDP › `<project> v<N>` (a file that is already in Files stays where it
is), and table `tdp_links` (made by `ensure_schema`, keyed on the file's SHA-256) remembers package id, version,
hash, variant, parts and the newest decision from `authorisations/*.json`. The decision is shown, never enforced.

A quality record of a linked file gets `"tdp": [...]` in record.json (format `printfarm-quality-record/2`) and a
TDP line in the PDF. After the inspection, **Download folder (zip)** gives the file that TDP Builder reads
(Variants › Import Quality record): it checks SHA256SUMS, matches the file's SHA-256 to the variant and records
Approved as Passed, Rejected or Failed as Failed.

## Roles

| Action | Role |
|---|---|
| See records, graphs, photos; download PDF, zip and CSV | viewer |
| Tick Quality record when sending; inspect, correct | operator |
| Switch the feature; Settings › Quality records; revoke; delete a record | admin |

Deleting moves the folder to `<records dir>/deleted/`; it is never erased by the app.

## Settings

**Settings › Quality records** (admin), stored in `settings` under `records.*`:

| Setting | Default | Range |
|---|---|---|
| Sample interval | 10 s | 5–60 s |
| Wait before the end photo | 20 s | 0–120 s |
| Temperature band for "target held" | ±5 °C | 1–20 °C |
| Report language | the app's default | EN / NO / UK |
| Company or site name on the report | empty | text |
| Show the full serial number in the report | on | on/off |

`PRINTFARM_RECORDS_DIR` (default `<data dir>/records`) and `PRINTFARM_REPORT_FONTS` are environment variables
([configuration.md](../operations/configuration.md)).

## Database

`app/domain/records.py` `ensure_schema()` makes `quality_records`, `quality_record_verdicts` and the two
`record` columns (`print_requests`, `jobs`) with `CREATE TABLE IF NOT EXISTS` and guarded `ALTER TABLE`, at every
start. It does **not** add an entry to `SCHEMA` in `app/db.py`, on purpose:

- the feature was first installed as an addition on top of a released 1.0.13 at a farm. Keeping `user_version` the
  same means that farm can go back to plain 1.0.13 without restoring the database (1.0.13 ignores the extra table
  and columns), and a later release's migration number is never taken by this one;
- when it is merged, a maintainer may move it into `SCHEMA`. The migration must then be guarded the same way
  (the columns and tables may exist already on such a farm), or `ensure_schema` kept as it is.

`projects.record_plates` (design 7.3, "Should") is left out in phase 1.

## Decisions on the open questions (design section 13)

1. PDF route: **A, reportlab** (BSD) with its dependencies pillow (MIT-CMU) and charset-normalizer (MIT). They are
   in `requirements.txt` and `THIRD_PARTY.md`. The maintainer may still choose B.
2. Full serial number in the report: yes, behind the setting (default on). Pages mask it.
3. Verdict words: Approved / Rejected / Failed in the record; Projects keeps Accepted / Rejected.
4. Required records for some projects: not built (phase 2).
5. Records folder: `<data dir>/records`; `PRINTFARM_RECORDS_DIR` moves it.
6. Buddy3D camera on Prusa: not built (phase 3).
7. What makes a process: model + nozzle + material + plate, as proposed.
8. Projects requiring a qualified file: not built.

## Not built yet (phase 2 and 3, in [roadmap.md](../roadmap.md))

Projects link (clearing a plate ⇄ verdict, per-project switch); first-layer photo; Prusa serial from
`/api/v1/info`; Prusa planned grams; Bambu plate type from the 3MF; Record next print; Buddy3D RTSP camera for
Prusa; editable defect list; photos added at inspection; a `records` section in backups; the "different process"
note in the print dialog.

## Checked

Simulated (`tests/test_records.py`, the simulator in `app/adapters/sim`): a full print on a simulated CORE One and
P1S with the folder, CSV, record.json, photo (P1S: the simulator's SVG) or photo error (CORE One), the proof
checks, `sha256sum -c`, Attention, the tile mark; record off; Failed pre-set and Approved refused; abandoned;
restart with the gap; roles; correction v1 + v2 and history; the PDF with Cyrillic (and without the font);
Windows-safe names; qualification, revoke, badge and Qualified files; the feature switch; the settings page.

Physically verified: nothing yet. Not checked: the end photo from a real P1S (port 6000) and over RTSPS (P2S, H2S),
a CORE One without a camera on a real printer, the PDF opened on a Windows PC, a 10-hour print, the Raspberry Pi.
