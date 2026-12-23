# Projects: orders with parts, counts and clearing the plate (design 2026-12-08)

**Status:** design decided with the operator on 2026-12-08. All three phases are built ([features/projects.md](../features/projects.md)). Changes to how a print starts or
queues are in this document so they can be checked before any code; the build starts only on the operator's OK.
It is the roadmap's P10 "Orders and traceability". It replaces the three-step proposal of the same day (in Git).

**Words since 1.0.16** (operator 2026-12-09): the **pool** below is called **Shared printers** in the app, and a
printer **dedicated** (reserved) to a project is one of its **Own printers**. This design keeps the words it was
decided in.

## Goal

A farm with hundreds of printers runs many orders at the same time. Keeping track of each order, and keeping every
printer busy with the right part, is the hard part. A **project** stands for one order: what is to be made, how
many, on which printers, and in which order between projects. The operator's work on the floor is reduced to one
thing: clear the plate and tap **Accepted** or **Rejected**. The app counts good parts and starts the next plate by
itself, through the same queue and start rules as every other print.

What it is not: an order system, a filament planner or a scheduler with due dates. No order data is fetched or sent
anywhere, and nothing about a project leaves the app.

## The decisions

### Project

- A project has a **name**, an optional **reference** (free text: the order or customer), a **note** and a
  **priority**: High, Medium or Low.
- A project is made as a **draft** and starts working when someone presses **Activate**.
- **Order between projects:** higher priority first. Within a priority, a project that has started is finished
  first, then the oldest (by activation).
- **Activating a higher-priority project while another is started** asks one question: **Jump ahead**, or **Let the
  started one finish first**. Jumping ahead never stops a running print; it only changes which plate is pulled next.
- **Copy project** makes a new draft with the same parts, files and allocation, for a repeat order. Counts and
  history are not copied. Ticks (operator 2026-12-08) also take each part's source file, material and slicer
  settings.
- **No due date.** The project shows a **forecast** of when it will be finished instead, as two times: **earliest**
  (plates left × print time from the file ÷ the printers that can take them) and **at today's pace** (from the good
  parts actually made recently, so waiting for the tap, failures and nights are included). Before the first plate,
  only the earliest is shown.
- **Done by itself:** a project is done when every part has reached its target in good parts and no plate is in
  progress. If a correction later leaves a part short, the project becomes active again.
- **Feature switch:** Projects is a feature under Settings › Features, **off by default**. A farm that does not want
  projects sees none of it.
- **No global "pause all projects"** in version 1.

### Parts and files

- A project has one or more **parts**. Each part has a **target count** (number of good parts wanted).
- A part has **files, one per printer type**. A printer type is a model plus a nozzle (P1S 0.4, CORE One 0.6 …).
- Each file has **parts per successful plate**, filled in by hand. Where the file shows an object count, the app
  suggests the value (the app reads no object count today; this is new reading of the file). Where the file shows
  none (Prusa `.gcode`/`.bgcode`, for one), the field is empty with "Fill in the count", and the file cannot be
  approved until it is filled in.
- A part can be **restricted** to chosen printer types.
- **Material is decided by the file.** There is no colour check. The start rules' existing material check against
  the loaded filament still applies, and the pull chooses only files that pass it.

### Files: upload, auto-slicing and approval

- On a part, the operator uploads a **source file** and/or **ready sliced files**.
- With a source file, the app **auto-slices for every model and nozzle in the farm**, skipping types that already
  have an uploaded sliced file.
- Prusa `.gcode`/`.bgcode` contains no model, so it cannot be re-sliced; it covers only its own type.
- A **coverage table** shows each type with one state: **Slicing**, **Awaiting approval**, **Approved**, **Failed**
  (with the reason) or **No source file**.
- **Every file, uploaded or sliced by the app, is approved before use.** The approval table per part shows, per
  file: profile, layer height, walls, infill, supports, print time, grams and parts per plate, with differences
  between the files flagged.
- **A part can be activated once at least one type has an approved file.** Types without one show a warning on the
  part and under Attention.
- **Slicing failure** behaves as today ([slicing.md](../features/slicing.md)): no automatic retry, the reason is
  shown, with **Upload sliced file** and **Open in OrcaSlicer**. Only that type is held back.
- **Locking:** after the first Accepted plate, the file and its profile (with checksum) are locked. A re-slice becomes
  a **new version** that must be approved; the old version is retired, and what was made with it still counts.
- **Where the files live** (decided 2026-12-08): in the ordinary file archive, under a top folder **projects**, one
  folder per project named by its **reference** (the project name when there is no reference), and one folder per
  part inside it: `projects/<reference>/<part>`. Files keep the name they were uploaded with. A file already in the
  archive (same content) that is added to a part **moves** into the part's folder, since the archive keeps one copy
  of a file. When a project's reference or name, or a part's name, changes, the folder follows. **Copy project**
  gets its own folder; the copied parts point to the same files, which stay where they are until new ones are
  uploaded. A name already taken in the same folder gets " (2)" and so on. Files are not locked in the archive: a
  file moved out or trashed there is simply no longer used by the pull.

### Printers: allocation

- Printers are allocated **by row, rack or printer**, either to the **pool** (shared by all active projects) or
  **dedicated** to one project.
- **A printer is dedicated to one project at most** (operator 2026-12-08). A second dedication is refused with the
  reason. A printer that is both in the pool and dedicated serves its project; while that project is paused, done or
  cancelled, it serves the pool.
- **Row and rack allocation is dynamic:** a printer in the row or rack joins by itself once it has an approved file
  for one of the parts, including printers moved there later.
- **Only printers with an approved file for at least one part can be chosen.** Others are greyed out with the
  reason: slicing now, slicing failed, or no file.
- **Pool printers may take normal sends when idle.**
- **Dedicated printers** are dimmed in the print dialog with "Dedicated to <project>", and "Any free printer" skips
  them. An operator can still choose one through a clear override: a confirmation that names the project and says the
  printer takes no plates for it while this job runs. Who overrode is stored, as with "Send anyway".
- **A printer whose nozzle changes drops out** with a reason shown on the tile and in the project.
- Printers can be **added or removed at any time**. A removed printer finishes its current plate, which counts, and
  then leaves.
- When a newly approved type makes more printers eligible, the project shows a notice with **Add N printers**.

### Clearing the plate

- **Clearing the plate is required.** On a finished printer the operator taps **Accepted** or **Rejected**. Both mean
  the plate is cleared; only Accepted counts toward the target, and only as a whole plate (no partial counts).
- **One tap does three things:** records the verdict, releases the printer and pulls the next plate. The release is
  the same action as today's hold release after a failed or cancelled job (`PrintRequests.release`). Tapping
  **Accepted** or **Rejected** is itself saying the plate is cleared and the printer is ready for a new print: there is
  no separate "cleared" step and no confirmation dialog (operator 2026-12-08). The 10-second undo stands in for a
  confirmation.
- **A failed or cancelled print** counts as Rejected by itself, but still needs the tap to say the plate is clear.
- **Undo** for 10 seconds. After that, the verdict can be corrected on the job page.
- **Several printers at once** (operator 2026-12-08): an operator can select several finished printers and mark them
  all **Accepted** or all **Rejected** in one tap. It is the same action per printer as the single tap: each plate
  gets its verdict, each printer is cleared and released. Printers in the selection that have nothing to clear are
  skipped with the reason. A printer whose print failed or was cancelled is cleared by either button but stays
  Rejected. The result says how many were accepted, rejected and skipped, and one **Undo** for 10 seconds takes back
  the whole selection.
- **A printer with no plate to judge** (a pool printer after a normal job, or an idle printer just allocated) gets one
  tap, **Ready for projects**, with no verdict. It says the plate is empty, as the verdict tap does.
- **A printer that stopped during a print** (paused, attention, error; operator 2026-12-09, built in 1.0.12): the
  plate is marked as stopped with the reason. A stop drops a ready flag set before it. Every clear of a stopped
  printer needs an explicit confirmation ("Bare be om en ekstra bekreftelse i dialogboksen"), which makes the plate
  Rejected by itself; bulk skips such printers. A stopped print that ends without finishing is Rejected by itself
  ("Forkastet av seg selv"). Nothing is pulled to a stopped printer or onto a plate that waits to be cleared ("Ja").
  Details in [features/projects.md](../features/projects.md), "Stopped by the printer".
- **Failures:** after 3 Rejected in a row on one printer for one part, that printer stops taking that part; the
  other printers continue. The tile and the panel show "Blocked for <part> after 3 failures" with **Try again**, which
  lifts the block; the same button is on the part's row on the project page.

### Pull-on-ready

- The project is a **backlog, not a long queue**. A ready printer gets **one normal send at a time**, so the queue
  stays a safety net and every start rule (filament, AMS, nozzle, batches, heating) still applies.
- A waiting send still ends after 60 minutes ("Cancel a send that has waited …"), and the queue's tick pulls again
  for the same ready printer.
- **The ready flag is stored in the database** and survives a restart. It is cleared when **any** job starts on the
  printer, including one started outside the app.

### Counting and choosing

- **Accepted plates are derived from jobs**, not kept as a separate counter. Plates that are running or awaiting a verdict
  count as **in progress**, so the app never overproduces: at most one plate over the target (when parts per plate
  does not divide it).
- **Manual adjustment:** an operator can adjust a part's good count up or down, for when the app has counted wrong or
  someone tapped wrong. The adjustment is stored with who, when and a reason, is shown on the part and in the plate
  log, and counts toward the target like plates do.
- **Which part a ready printer gets:** the part furthest behind its target first, measured as the largest share of
  the target left (ties go to the older part). Among several fitting files, the
  one with the most parts per hour.

### Pause, cancel, done, edit

- **Pause project:** no new plates; running plates finish. Pool printers go to other projects; dedicated printers
  behave as normal idle printers. **Resume** continues where it stopped.
- **Pause a part** is also possible; the other parts continue.
- **Cancel:** no new starts; running plates finish and count. The history is kept.
- **The target can be edited** while the project runs.
- When a project is **done or cancelled**, dedicated printers become normal printers. The allocation itself is removed
  by hand.

### Roles, notices, traceability

- **Operator and administrator** create and manage projects and clear plates. **Viewer** sees progress. A floor
  device with operator access and no user can clear plates; the plate log then names the device, as other actions do.
- **Finished notices** only inside the app and on the TV wall. Nothing is sent out of the app (no ntfy, Gotify or
  Home Assistant for projects).
- **No link to filament stock.**
- **Traceability:** a log per plate (printer, file, profile and checksum, start, end, verdict, who) with a CSV
  download.

### Started again on the printer (decided 2026-12-08, built)

A plate nobody cleared, when the printer is started again from its own screen: finished = Accepted (assumed),
failed = Rejected, unknown = no verdict and listed under Attention. A project file started again that way becomes a
plate when the printer reports its name (Bambu Lab); otherwise it is not counted (a question on the tile for those
printers is a later option). See [features/projects.md](../features/projects.md).

## Data model (built in phase 1, migration 41)

| Table | Columns | Notes |
|---|---|---|
| `projects` | `id`, `name`, `reference`, `note`, `priority` (`high`/`medium`/`low`), `state` (`draft`/`active`/`paused`/`done`/`cancelled`), `created_by`, `created_at`, `activated_at`, `started_at`, `finished_at`, `cancelled_by`, `cancelled_at`, `copied_from`, `folder_id` | `started_at` is set when the first plate is sent; the order between projects reads `priority`, `started_at IS NOT NULL`, `activated_at`. `folder_id`: `projects/<reference>` in the archive |
| `project_waits` | `project_id`, `waits_for` | "Let the started one finish first": the new project is ordered after these while they are active |
| `project_parts` | `id`, `project_id`, `name`, `target`, `paused`, `sort`, `created_at`, `folder_id` | `target` can change while running. Restriction to types comes with phase 2 |
| `project_files` | `id`, `part_id`, `file_id` (archive), `printer_key`, `nozzle`, `state` (`awaiting`/`approved`/`retired`), `parts_per_plate`, `version`, `added_by`, `added_at`, `approved_by`, `approved_at`, `locked_at`, `retired_at` | One approved row per part and type. Phase 2 adds the slicing states |
| `project_printers` | `id`, `project_id` (NULL = pool), `scope` (`row`/`rack`/`printer`), `ref`, `added_by`, `added_at` | The allocation. Row and rack are resolved at each round, so moved printers follow. Taking one printer out of a reserved rack is left for later |
| `printer_ready` | `printer_id` (PK), `since`, `by`, `undo_until`, `after_job` | The ready flag. Deleted when the printer is busy or a job newer than `after_job` has started on it |
| `project_plates` | `job_id` (PK), `part_id`, `project_file_id`, `printer_id`, `printer_name`, `file_name`, `sha256`, `parts_per_plate`, `sent_at`, `started_at`, `ended_at`, `verdict`, `verdict_auto`, `verdict_by`, `verdict_at`, `cleared_by`, `cleared_at`, `corrected_by`, `corrected_at` | One row per plate sent for a project. Name, checksum and `parts_per_plate` are copied, so the log survives a deleted job or file |
| `project_block_resets` | `part_id`, `printer_id`, `at`, `by` | **Try again**. A block (3 Rejected in a row) is read from the plates after the last reset |
| `project_adjustments` | `id`, `part_id`, `delta`, `reason`, `by`, `at` | Manual corrections of the good count, plus or minus |

Migration 42 (phase 2): `project_parts.material`, `project_parts.source_file_id`, `project_files.slice_job_id`,
`project_files.suggested_per_plate`, and `project_slices` (`slice_job_id`, `part_id`, `printer_key`, `nozzle`,
`created_by`, `created_at`): the slice jobs made for a part.

One column on `print_requests`: `project_file_id` (NULL for a normal send). The request is otherwise an ordinary send
to one printer, with one copy.

**Counts per part** are read from `project_plates` joined with `jobs`:

- **good** = Σ `parts_per_plate` where `verdict = 'accepted'`, plus Σ `delta` in `project_adjustments`
- **in progress** = Σ `parts_per_plate` where `verdict IS NULL` and the job is not cancelled before its start, plus
  the open project sends
- **left** = `target` − good − in progress (shown as 0 when negative)

Indexes: `project_plates(part_id, verdict)` and `print_requests(project_file_id)` for open requests. The count per part
must be measured with many projects before it is called done ([Scale](#scale)).

**The plate log** (traceability) is `project_plates` joined with `jobs` (start, end, state) and `files` (name,
checksum, `slice_info`). The CSV is the same rows.

## How pull-on-ready fits today's queue

Today `PrintRequests.tick()` runs `_returns()`, `_expire_unsent()`, reads the open requests, finds candidate printers
for each, and gives each ready printer the first request that fits. Holds (`printer_holds`) stop a printer after a
failed, cancelled or unclear job until `release()`.

Projects add one step **before** the open requests are read, and change nothing after it:

```
tick()
  _returns()
  _expire_unsent()
  _pull_projects()   ← new: at most one send per ready printer
  open() → candidates → _tick_printer() → _dispatch()   (unchanged)
```

`_pull_projects()`:

1. Reads the ready flags whose undo window has passed (`undo_until` < now).
2. Skips a printer that already has an open request (a project send, or a normal send addressed to it). A normal
   send waiting for a pool printer is served first.
3. For each remaining ready printer, finds the projects it is allocated to (dedicated first, then the pool), in
   project order: priority, started before not started, `project_waits`, then `activated_at`.
4. In the first project with a fitting part, picks the part furthest behind (largest share left of its target; ties
   go to the older part), skipping paused parts, parts with left ≤ 0, parts blocked on this printer, and parts with
   no approved file for this printer's type. Among the part's fitting files, it takes the most parts per hour
   (`parts_per_plate` ÷ print time). A file fits only when it also passes the start rules' material
   check against the filament loaded now (operator 2026-12-08): a printer with PLA loaded never pulls a PETG file,
   so a send cannot wait for a filament change. When no part fits the loaded filament, the tile says so ("Ready: no
   part fits the loaded filament (PLA loaded, PETG needed)").
5. Makes one ordinary send to that printer with that file and `project_file_id` set, through the same `create` path
   as the print dialog. It does **not** go through `send()`'s hold release: the clear tap has already released.
6. If nothing fits, the tile says why ("Ready: no part fits this printer", "Ready: every part has its count").

Then the existing round sends it, under the start rules. All of today's safeguards stay: the fresh status before the
start, the material and slot checks, batches, heating, the 10-minute check on an acknowledged start, holds.

**The ready flag and the hold.** The clear tap calls `PrintRequests.release(pid, user)` (removes the hold and marks the
last job released) and writes `printer_ready`. A finished print sets no hold today; a project printer simply has no
ready flag after a finished plate, so nothing is pulled until the tap. A failed or cancelled plate sets the hold as
today, and gets Rejected by itself; the tap releases it.

**Clearing the flag.** The job reconciliation that already sees a printer start printing (our job or another) deletes
`printer_ready` for that printer. A job started outside the app therefore also clears it, and the existing
`hold.started_other` rule still applies to any waiting send.

**Expiry.** A project send that waits longer than the limit is cancelled as today ("Waited too long for the
printer"). The ready flag stays, so the next tick pulls again. To keep that from filling Attention, a project send's
expiry gives one standing line per printer ("Ready, but cannot start: <reason>") instead of a new message each hour.

**Normal sends.** Pool printers take normal sends when idle, as today. Dedicated printers are dimmed in the print
dialog with "Dedicated to <project>", and "Any free printer" skips them; the override is a confirmation, stored on
the send (`override_by`). A normal send started on a ready printer
clears its ready flag like any start.

## UI

Sketches go to the operator before the screens are built ([direction.md](../direction.md), section 6, item 7).

### Projects page (new menu item **Projects**)

- A list of projects in order, grouped by state (Active, Paused, Draft, Done, Cancelled), each with name, reference,
  priority, a progress bar, the forecast and the printers working on it.
- The project page: per part **done / in progress / left** of the target, the coverage table, the approval table, the
  allocation, and **Pause**, **Resume**, **Cancel**, **Copy project**. Pause per part on the part's row.
- The plate log with filters and **Download CSV**.
- **Project overview** (sketch approved by the operator 2026-12-08, kept outside the repository; built the same day, the forecast with phase 3): the project page
  opens on an **Overview** tab, with **Parts and files**, **Printers** and **Plates** as the other tabs (what the page
  has in phase 1). The overview shows: done of target with in progress; finished, earliest and at today's pace; good
  parts per day for the last 24 hours and yesterday; the share Rejected; "Needs a person" (plates waiting to be
  cleared, ready printers that cannot start, types without an approved file, plates without a verdict, each with a
  link); a bar chart of Accepted and Rejected parts per day; per part, progress and share Rejected; printers now
  (printing, waiting to be cleared, ready but cannot start, off or in maintenance); the printers with the most
  Rejected plates, and blocks; filament and printer hours so far, on Rejected plates, and per good part, from the
  sliced files' estimates. Everything is read from the plates and jobs already stored; no new table.
- New project: name, reference, note, priority; then parts with target counts and files; then printers. **Activate**
  is enabled when at least one part has an approved file and at least one printer is eligible.

### Dashboard tile

- **Project badge:** a small label with the project's short name and progress ("Order 1182 · 140/400"), on any printer
  that is printing a plate or is allocated and idle.
- **Clear buttons:** on a finished printer with a project plate, two buttons on the tile: **Accepted** and **Rejected**.
  After the tap, a 10-second **Undo** in place of the buttons. On a failed or cancelled plate, one button: **Cleared**
  (Rejected is already recorded).
- **Ready for projects:** on an idle allocated printer with no plate to judge, one button.
- **Try again:** on a printer blocked for a part after 3 failures, with the part's name.
- A printer that dropped out shows the reason in the panel ("Nozzle changed to 0.6 mm: no approved file").

### Attention

- **Waiting to be cleared:** every finished project printer that has not had its tap, oldest first, with the buttons
  right in the list, so a shift can clear a row from one screen. Each line has a checkbox and each rack a box that
  ticks its printers; **Accepted (N)** and **Rejected (N)** act on the ticked ones.

### Selecting on the wall

- The wall's existing **Select** ([tiles-and-control.md](../features/tiles-and-control.md), "Actions on selected
  printers") gains **Accepted (N)** and **Rejected (N)** in the action bar, counting only the selected printers that
  wait to be cleared. They go through the same bulk call as Pause and Release (`POST /api/printers/bulk`), which
  checks each printer on the server and reports done and skipped.
- No confirmation dialog; the result line has **Undo** for 10 seconds, for the whole selection.
- Warnings for parts with types that have no approved file, slicing failures in a project, and the standing
  "Ready, but cannot start" line.

### TV wall

- First a band with each active project's progress (name, bar, good of target, forecast) over the racks. Since 1.0.16
  Full screen's "Active projects" shows one project at a time instead (`/api/projects/wall`), and the band and
  `/api/projects/band` are gone. The finished notice shows in the app's messages; nothing is sent out.

## Problems and how each is handled

| Problem | Handling |
|---|---|
| The app restarts while printers are ready | The ready flag and verdicts are in the database. The queue's restart rules (the stored job name) still apply to waiting sends |
| A job is started on a ready printer outside the app | The reconciliation clears the ready flag; the plate is not counted for any project |
| Nobody taps | Nothing is pulled on that printer. It is listed under "Waiting to be cleared"; the forecast slows. No timeout: the tap is the only signal that the plate is empty |
| A wrong tap | Undo for 10 s (no pull before the window closes), then correction on the job page. A correction changes the counts; if a project went done by mistake, it becomes active again |
| A bulk tap with printers that are printing or already cleared | Those are skipped with the reason; the others are cleared |
| Two people tap the same printer | The verdict is stored once per plate; the second tap is ignored with "Already cleared by <name>" |
| Overproduction | In-progress plates count toward the target before the pull, so at most one plate over |
| The target is lowered below what is made | The part shows left 0 and stops pulling; nothing running is stopped |
| A send waits for a printer that cannot start (wrong filament, error) | The send expires after 60 min as today; the flag stays and the tick pulls again; one standing line under Attention |
| A file is bad and every plate fails | 3 Rejected in a row on a printer blocks that part there; other printers continue and the part shows the blocks |
| The nozzle changes on an allocated printer | It drops out of the parts it no longer fits, with the reason. A running plate finishes and counts |
| A printer is removed mid-plate | It finishes, the plate is counted when tapped, then it leaves (`leaving`) |
| A file used by a project is deleted from the archive | Refused while the project is draft, active or paused, as a file used by an active job is refused today |
| Slicing fails for one type | Today's behaviour; only that type is held back, the warning is on the part and under Attention |
| A re-slice after the first Accepted plate | New version, approved before use; the old version is retired; made parts still count |
| A higher-priority project arrives | The question jump/let-finish; running prints are never stopped |
| Pause with a send waiting | Waiting project sends not yet started are cancelled; running plates finish |
| 500 printers ready at once | The pull is one query per tick for ready printers and one count per active part; measured before it is called done |

## Build plan

Each phase is usable on its own. A feature switch under Settings › Features, off by default, hides all of it for a
farm that does not want projects (decided).

**Phase 1: model, intake, clear tap and pull (L)**
- Tables, the Projects page (create, activate, pause, resume, cancel, copy), parts with targets.
- Files: one **uploaded sliced** file per type, parts per plate by hand, a simple approval (approve with the file's
  profile summary), locking after the first Accepted plate.
- Allocation by row, rack or printer, pool and dedicated, with the eligibility rules and reasons.
- The clear tap on the tile and under "Waiting to be cleared", clearing several printers at once (Select on the wall
  and the list), undo, correction on the job page, the hold release.
- `_pull_projects()` in the tick, the ready flag, expiry and re-pull, the failure block, counting.
- Tile badge. Texts in `en.json` and `uk.json` (`nb.json` too until 2026-12-18); user guide and feature document.
- Tests in the simulator: several projects competing for the same model, restart with ready printers, outside start,
  expiry loop, undo, overproduction bound.

**Phase 2: multi-type slicing and the approval table (M)**, built 2026-12-08
- Decided with the operator 2026-12-08, before the build: slice for the printer types among the **project's own
  printers** (reserved, and the pool), not the whole farm; a type that comes later gets **Slice for new types**.
  The **material** for slicing a source file is chosen **per part**. Approval **per file**, plus **Approve all
  alike** for the files of a part where the table shows no difference. The table flags differences in **layer
  height**, **walls and infill**, **supports** and **parts per plate**. The app must make it plain that automatic
  slicing needs a **source file** (STL, 3MF, or a Bambu `.gcode.3mf` that includes the model), not finished G-code:
  a sliced file covers its own printer type only.
- Source file on a part, auto-slicing for every model and nozzle, skipping uploaded types.
- The coverage table and the full approval table with differences flagged.
- The suggested parts per plate from the file's object count.
- Versions on re-slice, "Add N printers" notice for newly eligible types.

**Phase 3: log, forecast and the wall (M)**, built 2026-12-08
- The plate log with CSV download.
- The forecast of finish time (earliest and at today's pace).
- Project progress on the TV wall and the finished notice.

## Before phase 1 is built

Assessed 2026-12-08: the design is complete enough to build phase 1. Still needed first:

1. ~~The operator's OK to code~~ **Given 2026-12-08**; phase 1 is built.
2. ~~The operator's approval of the sketches~~ **Approved by the operator 2026-12-08** (kept outside the repository): the Projects page,
   the tile states, clearing several printers at once, making and editing a project, Attention › Waiting to be
   cleared, and the question when a higher-priority project is activated.
3. **A trial on a copy of the production database** for the schema step, as for every migration.

Checked later, not blocking: the Ukrainian words, the measurement at scale, and the clear tap releasing a held
printer on one test printer per vendor (physically verified, with the operator's go-ahead).

## Open (not decided)

1. **Ukrainian words** for the new terms: put into `uk.json` with phase 1 (plate = «стіл», pool = «пул», Accepted / Rejected = «Прийнято» / «Відхилено»); to be read by a Ukrainian-speaking operator.

Decided with the operator on 2026-12-08, after the first version of this document: the feature switch (off by
default), done by itself with manual adjustment of the count, "furthest behind" as the largest share left, **Ready for
projects** for a printer with no plate to judge, **Try again** on the tile for a failure block, dedicated printers
dimmed with a clear override, both forecasts, and an empty "parts per plate" that must be filled in when the file
shows no count. The names (operator 2026-12-08): the action is **Clear the plate** ("Rydd platen"), the
verdicts **Accepted** / **Rejected** ("Godkjent" / "Forkastet"; not "Approved", which is the file approval), the
list **Waiting to be cleared** ("Venter på rydding"), and **Cleared** ("Ryddet") after a failed print.

## Scale

What is measured today: a simulated farm of 96 printers, and the queue with a year of history (220 000 requests and
jobs, 300 waiting) in 5 ms per round ([queue-and-start.md](../features/queue-and-start.md)). 500 printers is not
measured. The pull adds one read of the ready flags and one count per active part per tick; both need their indexes
and a measurement with many projects and a year of plates before phase 1 is called done.
