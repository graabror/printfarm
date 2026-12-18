# Quality records

A **quality record** documents one print so that a sliced file can be *qualified*: proof that this exact file, on
this printer type with this nozzle, material and plate, gave a part that passed inspection. The design, with the
reasons behind each choice, is in [design/quality-records.md](../design/quality-records.md).

The feature is **optional**: it is off until an administrator turns it on, and nothing of it runs while it is off.
The idea and the first version came from a contribution by Grabbarne (pull request 1, December 2026); it was taken
into printfarm and built as an optional feature with an HTML report.

Code: `app/domain/records.py` (`RecordService`), `app/domain/record_report.py` (the report), `app/web/records_web.py`
(pages), `app/web/templates/records.html`, `record.html`, `record_export.html`, `record_report.html`,
`files_qualified.html`, `admin_records.html`, `_record_badge.html`, `static/js/records.js`, `static/css/records.css`,
`static/css/record-report.css`. Migration 53 in `app/db.py`. Tests: `tests/test_records.py`.

## Turning it on

- **Not finished yet** (operator 2026-12-18): Settings › Features lists it only on a farm that already has it on,
  or with `records` in `PRINTFARM_PREVIEW` ([configuration.md](../operations/configuration.md)), with a Preview mark.
- **Settings › Features**, in the Production group, switches it on; its settings are then
  **Settings › Quality records**, under Production in the menu (admin). Off by default, on new and on old installations. Off means
  hidden: `/records`, `/api/records`, `/files/qualified` and `/settings/records` answer 404, the menu has no
  **Records**, Files has no badges, and the print dialog has no check box.
- **While it is off, nothing runs.** The record loop makes no new record, and once no recording is left it reads
  nothing at all. A flag sent anyway (an old page, the API) is dropped when the send is planned. A recording that
  was running when the feature was switched off is followed to its end and sealed, and then the loop rests.
- **Print dialog:** the check box **Quality record (qualify this file)**, unticked each time the dialog opens. It
  works for one printer, several printers and "Any free printer": each job gets its own record. Under it the
  dialog shows the file's state for each printer type that fits (Not qualified yet / Qualified on … /
  Qualification failed on … / Qualification revoked on …) with a link to the record.
- The flag travels like `timelapse`: `print.js` → `POST /api/requests` (`record: true`, a plain `true` only) →
  `plan_send` (only while the feature is on) → `print_requests.record` → `jobs.record` in `_dispatch`. The start
  itself is not changed.

## What happens

`RecordService.run()` is one asyncio loop, started next to `TempHistory.run()`. It never hooks into the adapters
or the job code. Each round (1 s) while the feature is on it:

1. makes a record for every job with `record = 1` that has none and has not ended (`armed`): the folder, a
   byte-exact copy of the archived file with its SHA-256 checked against `jobs.sha256`, `file/<name>.sha256`, the
   slicer preview, `README.txt` and a first `record.json` with the printer's identity;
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
**Awaiting inspection**. Attention lists it under **Quality records**, oldest first. The tile of a printer with a
record that is armed or recording says **Quality record** on its bottom line (L and XL); the tiles read it from
memory.

After a restart, records that were recording go on; an `app_restart` event marks the gap (no rows were written).
A full disk stops the recording of that record with an Attention line; the print is never touched. Attention also
warns when less than 2 GB is free under the records folder.

## Inspection

On `/records/{id}` an operator chooses **Approved**, **Rejected** or **Failed**, with defect categories, a note,
the build plate and the spool/lot number. Rejected and Failed need a defect or a note. A print whose outcome is
not `FINISHED` is pre-set to Failed and cannot be Approved (the API refuses it too). Every verdict is a row in
`quality_record_verdicts` and an audit entry. A correction keeps the history.

## The report

Saving the inspection stores `report/QA-report-v<n>.html`; a correction writes v2, v3 … and keeps the older ones,
and each is in `SHA256SUMS`. The file stands alone: the temperature graph is SVG drawn by the app, the end photo
and the slicer preview are inside the file, and the styles are ours, with print rules for A4. No package and no
font is needed. Open it in a browser and print it, or save it as PDF there.

It has: the header (site name, record, version, printfarm version, when it was made), the result banner, the key
figures (print duration, total time, planned time, planned grams) and the warnings, then the parts **End photo**,
**Slicer preview**, **File and SHA-256**, **Machine** (with **Serial number** as a part of its own), **Temperature
table**, **Temperature graph**, **Events**, **Proof checks**, and **Inspection, with a signature line**.

**Open report** on the record page shows the newest stored version. Before the inspection it is **Preview
report**: the record as it is now, marked as a preview, and nothing is stored.

The stored report is served with a policy that allows no script and no address outside the file, so a report can
never run anything in the browser.

## Export

**Export** on the record page (everyone signed in) has a check box for each part above. **Open the report** gives
a page to print or save as PDF; **Download as HTML** gives the file. Either way it is an *extract*: the parts that
are not ticked are taken out of the stored file, and a line at the top says it is an extract, of which stored
version, and that version's SHA-256, so it can be checked against the folder. The serial number is not ticked by
default. An administrator sets which parts are ticked by default (Settings › Quality records); the person who
exports can change them each time.

**The record's folder** (operators): a zip with check boxes for the exact file (`file/`), the raw data (`raw/`),
the photos and the stored reports. `record.json`, `README.txt` and `SHA256SUMS` are always in it; `sha256sum -c`
then reports the files that were left out as missing, and the others must still match.

## Qualified files

Computed from `quality_records` every time; there is no second source of truth.

- A file (its SHA-256) is **Qualified** when it has an Approved record that is not revoked; **Failed QA** when the
  latest verdict is Rejected or Failed; **Revoked** when its only Approved records are revoked. A re-sliced file has
  a new SHA-256 and no records, so it is never qualified.
- The process is `model|nozzle|MATERIAL|plate` (`process_key`), stored with the record. The plate comes from the
  inspection.
- **Files** shows the badge on each file (one read for the whole list), a button to **Qualified files**, and the
  file page lists its records. **Files › Qualified files** (`/files/qualified`) filters by printer type, material,
  folder and name, has **Download CSV**, and a print button per file.
- An admin can revoke a qualification with a required reason. The record and its reports stay.

## Roles

| Action | Role |
|---|---|
| See records, graphs, photos; open and export the report; download the CSV | viewer |
| Tick Quality record when sending; inspect, correct; download the folder as a zip | operator |
| Switch the feature; Settings › Quality records; revoke; delete a record | admin |

Deleting moves the folder to `<records dir>/deleted/`; it is never erased by the app. The pages never show the
server's folder path.

## Settings

**Settings › Quality records** (admin), stored in `settings` under `records.*`:

| Setting | Default | Range |
|---|---|---|
| Sample interval | 10 s | 5–60 s |
| Wait before the end photo | 20 s | 0–120 s |
| Temperature band for "target held" | ±5 °C | 1–20 °C |
| Report language | the app's default | EN / NO / UK |
| Company or site name on the report | empty | text |
| Store the printer's full serial number in new records | off | on/off |
| Ticked by default when a report is exported | every part but the serial number | the parts above |

**The serial number** is stored masked (the first and last three characters) in `record.json` and the report,
since a record is meant to be handed out. With the setting on, new records store it in full. The pages always
mask it.

`PRINTFARM_RECORDS_DIR` (default `<data dir>/records`) is an environment variable
([configuration.md](../operations/configuration.md)).

## Backups

The database rows (`quality_records`, `quality_record_verdicts`) are in every backup. **The record folders are not**:
copy the records folder yourself (for example to a USB stick or a share) if you need them kept. A restore without
the folders gives records whose pages have no graph, photo or report. A `records` section in the backups is phase 3.

## Database

Migration 53 in `app/db.py` adds the two `record` columns (`print_requests`, `jobs`), the tables
`quality_records` and `quality_record_verdicts`, and their indexes. It is guarded: an installation that ran the
contributor's build has the tables and columns already, made outside the migrations, and keeps them and their rows.

## Not built yet (in [roadmap.md](../roadmap.md))

Phase 2: the Projects link (clearing a plate ⇄ verdict, a per-project switch); a first-layer photo; the Prusa serial
from `/api/v1/info`; Prusa planned grams; the Bambu plate type from the 3MF; the "different process" note in the
print dialog; the import of TDP packages from TDP Builder (a step of its own). Phase 3: Record next print; a Buddy3D
RTSP camera for Prusa; an editable defect list; photos added at inspection; a `records` section in backups.

## Checked

Simulated (`tests/test_records.py`, the simulator in `app/adapters/sim`): a full print on a simulated CORE One and
P1S with the folder, CSV, record.json, photo (P1S: the simulator's SVG) or photo error (CORE One), the proof
checks, `sha256sum -c`, Attention, the tile mark; record off; the feature off (nothing made, a flag dropped, the
loop reads nothing) and switched off during a recording (it finishes); Failed pre-set and Approved refused;
abandoned (without timing); restart with the gap; roles; correction v1 + v2 and history; the report (stands alone,
Ukrainian text, escaping, the serial masked), the export (an extract that says so, the parts, the serial off by
default) and the zip with a choice; the decimal comma in nb; Windows-safe names; qualification, revoke, badge and
Qualified files; the feature switch; the settings page; the migration from the previous schema and from the
contributor's build.

Physically verified: nothing yet. Not checked: the end photo from a real P1S (port 6000) and over RTSPS (P2S, H2S),
a CORE One without a camera on a real printer, the report printed to PDF on a Windows PC, a 10-hour print.
