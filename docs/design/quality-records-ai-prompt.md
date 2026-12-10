# Prompt for Claude Code: Quality record feature in printfarm

How to use: put `Quality record - design.md` in the repository as `docs/design/quality-records.md`, and
`QA report - draft example.pdf` and `_source/make_report.py` next to it as `docs/design/quality-records-report-draft.pdf`
and `docs/design/quality-records-report-draft.py` (on `dev` or a branch from it). Then paste everything below the
line into Claude Code, started in the printfarm repository.

---

You are working in the printfarm repository. Read `CLAUDE.md`, `CONTRIBUTING.md`, `docs/direction.md`,
`docs/glossary.md` and `docs/release-checklist.md` first, and follow them. They win over this prompt where the two differ.

## The task

Build the **Quality record** feature described in `docs/design/quality-records.md`. Read that document in full
before you write code. In short: an operator turns on "Quality record" for a job in the print dialog before the
start. printfarm then samples the printer's telemetry for the whole print into a timestamped folder, takes an end-of-print
camera still, records the printer's identity (model, serial, firmware, nozzle, operating hours, filament, plate), and
waits for an inspection (Approved / Rejected / Failed). After that it generates a PDF report with a temperature graph.
The folder also keeps the raw data and a byte-exact copy of the sliced file with its SHA-256 in a separate file.

The purpose is to **qualify a sliced file**: QA runs once on a new or changed file, and an Approved record marks that
file (its SHA-256) as **Qualified** for that process (model, nozzle, material, plate). The file archive shows a badge,
and a new page **Files › Qualified files** lists them. Because QA runs only once per file, the feature is **off by
default** (feature switch off, and the check box unticked every time the dialog opens).

`docs/design/quality-records-report-draft.pdf` shows the agreed report layout. Follow it.

## How to work

1. **Propose first.** This touches how a print is sent (a new flag through `print_requests` and `jobs`), so do not
   code straight away. Read the code named below. Then post a short plan: files you will add and change, the
   migration, the open questions in section 13 of the design that block you, and your choice of PDF route
   (section 8.2). **Wait for my OK.**
2. Build **phase 1 only** (section 12) unless I say otherwise. Phase 2 and 3 items stay out of the code. List them in
   `docs/roadmap.md`.
3. Work on `dev` or a branch from it. Commit locally. Do not push, tag, merge to `main` or publish.
4. **Simulator only** (`./scripts/start-sim.sh`). Never connect to, send to or start a real printer.

## Read these before planning

- `app/domain/status.py`: `STATUS_FIELDS`, `PrinterSnapshot`, unknown vs `None`, freshness.
- `app/temp_history.py`: the existing 30-minute in-memory temperature history. Your sampler follows its pattern,
  but only for printers with an active record, and it writes to disk.
- `app/domain/hours.py` (operating hours), `app/camera.py` (`CameraService`, its rate limits and error keys),
  `app/models.py` (`camera_kind`, model profiles).
- `app/adapters/base.py`, `app/adapters/bambu/codec.py`, `app/adapters/prusalink/codec.py`, `app/adapters/sim/*`.
- `app/domain/jobs.py`: job states, `START_OBSERVED`, how `outcome` is set (FINISHED, FAILED, CANCELLED, UNKNOWN).
- How `timelapse` travels from `static/js/print.js` / `_print_dialog.html` → `app/web/queues.py` →
  `app/domain/requests.py` → `jobs.timelapse`. The new `record` flag travels the same way.
- `app/domain/projects.py` `ProjectService.clear()` and `.correct()`, and `docs/features/projects.md` "Clearing the plate".
- `app/features.py`, `app/web/settings_menu.py`, `app/db.py` (migrations: append one new entry, never edit old ones),
  `app/auth.py` (roles viewer < operator < admin, `audit`), `app/web/app.py` (how services are built and
  background tasks started), `app/web/i18n/en.json`, `app/files/profile.py` (`FileProfile.filaments[].used_g`).

## Requirements for phase 1

- Feature switch `records` in `app/features.py`, **off** by default, with paths `/records` and `/api/records`.
- Do **not** name anything `quality_*` in code or addresses: `quality.py` is already the slicer's print-quality
  intents. Use `records` / `RecordService` / table `quality_records` as in the design.
- Check box **Quality record (qualify this file)** in the print dialog, off each time it opens, shown only when
  the feature is on. Carried to `print_requests.record` and `jobs.record`. Next to it, show the file's qualification
  state for the chosen printer type (Not qualified yet / Qualified on <date> / Qualification failed), with a link to the report.
- `app/domain/records.py` with `RecordService`:
  - Create the record and its folder when the job is created with `record=1`. Folder:
    `<records dir>/YYYY/MM/YYYY-MM-DD_HH-MM-SS_<printer>_<job>/`, local time, 24-hour, Windows-safe, unique.
    The records dir is `<data dir>/records` or `PRINTFARM_RECORDS_DIR`.
  - An asyncio loop (started next to `temp_history.run()`) that reads `manager.snapshot(pid)` every N seconds
    (setting, default 10) for printers with a record in state `armed`/`recording`, and appends to `telemetry.csv`
    with the columns in design 6.2. Unknown values are empty cells, never 0. `fresh=0` when the snapshot is not FRESH.
    Flush each row, fsync every 60 s and at the end.
  - Write state changes, errors (with HMS texts where `app/hms.py` has them), pauses and filament changes to `events.jsonl`.
  - Recording state follows the job: `START_OBSERVED` → `recording`; `outcome` set → finalise. A start that is
    never observed → `abandoned`.
  - Use the folder layout in design 6.1 exactly: `README.txt`, `record.json`, `file/`, `raw/`, `photos/`, `report/`,
    `SHA256SUMS`.
  - When the record is created: copy the archived sliced file byte for byte into `file/`, check its SHA-256
    against `files.sha256`/`jobs.sha256`, and write `file/<name>.sha256` in `sha256sum` format.
  - Each sample also writes the full snapshot (all `STATUS_FIELDS`, unknown kept as unknown) to `raw/status.jsonl`.
  - At the end: wait the photo delay (default 20 s), take a still through `CameraService`, retry twice, store
    `photos/end.jpg` or the error key. Save the slicer thumbnail as `photos/thumbnail.png`. Copy the app's event log
    for the printer between start and end to `raw/printer-log.jsonl`. Write `record.json` (design 6.3 and 6.4,
    including the temperature summary and warnings) and `SHA256SUMS`. Store the hash of `SHA256SUMS` in
    `quality_records.sums_sha256`. State → `awaiting_inspection`.
  - Evaluate the proof checks in design 6.5 and store each result in `record.json`. Never claim a check you did not do.
  - Resume `recording` records after an app restart, and mark the gap.
  - Must never raise into the app's loop (log and continue, like `TempHistory.run`). A full disk stops the
    recording with an Attention error and never touches the print.
- Migration (design 7.3): `print_requests.record`, `jobs.record`, `quality_records` (with the file and process
  columns and `sums_sha256`), `quality_record_verdicts`. Phase 1 leaves out `projects.record_plates`.
- Qualification (design 4.6), computed from `quality_records`, with no second source of truth: badge in the file list and
  on the file page (Qualified / Not qualified / Failed QA / Revoked), the records list on the file page, and a page
  **Files › Qualified files** (`/files/qualified`) with filters and CSV. An admin can revoke, with a required reason.
  A new SHA-256 is never qualified.
- Inspection on `/records/{id}` (operator and up): Approved / Rejected / Failed. Rejected and Failed need a defect
  category or a note. A print whose outcome is not FINISHED is pre-set to Failed, and Approved is not offered.
  Optional lot number and plate type. Every verdict and correction adds a row to `quality_record_verdicts` and an
  audit entry. Corrections write `report-v2.pdf` (v3…) and keep the older ones.
- PDF (`app/domain/record_pdf.py`, a pure `build(record_dir, lang) -> bytes`) with the layout in design 8.1 and the
  draft PDF, saved as `report/QA-report-v<n>.pdf`. The
  temperature graph is drawn as vector lines (no plotting library) with targets dashed and gaps for unknown values.
  Use the PDF route I approve in step 1. Cyrillic must render when the font is present. When it is not, fall back
  and show a warning on the record page, never a silent wrong result.
- `/records` list with filters (printer, date, verdict, awaiting inspection), and per record **Download PDF** and
  **Download folder (.zip)**. Viewers can see and download. Operators inspect. Admins change settings and delete
  (audited).
- **Settings › Quality records** (admin) with the settings and defaults in design 7.4. Each has a working default.
- Tile mark while recording; Attention group "Records to inspect".
- Serial number: full in `record.json` and the PDF behind the admin setting (default on); masked in the web pages
  as today. No real serial numbers, addresses or access codes in tests, fixtures, logs or commits.
- All new texts in `en.json` only, under `record.*`, in plain English, using the glossary's words. Norwegian and
  Ukrainian come in the translation round.

## Documents in the same commit

Follow the table "When this changes, update that" in `docs/release-checklist.md`: a new
`docs/features/quality-records.md`, `app/web/help/user-guide.md` (and its Settings table),
`docs/glossary.md`, `docs/operations/configuration.md` plus both `printfarm.env` examples for `PRINTFARM_RECORDS_DIR`,
`docs/roadmap.md`, `CHANGELOG.md`, and `THIRD_PARTY.md` and `requirements.txt` if a package is added.

## Tests

Add tests next to the existing ones (`tests/`), using the simulator and the fakes in `tests/fakes/`:

- A full simulated print with record on gives the folder, CSV rows with the right columns, `record.json`, a photo
  or a photo error, and state `awaiting_inspection`.
- Record off gives no folder and no table row.
- A FAILED or CANCELLED outcome is pre-set to Failed, and Approved is refused by the API.
- A start that is never observed gives `abandoned`.
- Restart in the middle: the record continues, and the gap is visible.
- Roles: a viewer gets 403 on the verdict; an operator gets 403 on delete.
- Correction writes v2 and keeps v1; the verdict history has both.
- The PDF starts with `%PDF` and contains the job name. The Cyrillic case works with the font, and the fallback works without it.
- Folder names are unique and Windows-safe (no `:` `\` `/` `*` `?` `"` `<` `>` `|`).
- The file copy in `file/` is byte-identical to the archived file, the `.sha256` file passes `sha256sum -c`, and
  `SHA256SUMS` matches every file in the folder.
- Approved qualifies the file for its process; Rejected/Failed do not; a re-sliced file (new hash) is not qualified;
  revoke needs admin and a reason; the badge and Files › Qualified files show the right state.
- The feature switched off answers 404 on `/records`.

Run `.venv/bin/python -m pytest -q -p no:cacheprovider` until it is green, then `scripts/release_check.py`.

## Report back

Say what you built, which files changed, the test command and its result, and what you checked in the simulator.
Put **simulated** and **physically verified** on separate lines. Physically verified will be empty, since you must
not touch real printers. List what is not checked: the end photo over RTSPS (P2S, H2S), Prusa without a camera on a
real printer, and the PDF opened on a Windows PC. List any open question from design section 13 that you decided,
and how.
