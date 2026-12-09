# File archive, sending, start rules and queue

How files get from the archive to a printer, and the safeguards around every start. The design history is in Git (`docs/design/milestone-c.md`, `bakgrunnsko.md`, `ko-2026-11-28.md` and `filer-2026-11-28.md`). Open work is in [roadmap.md](../roadmap.md).

## File archive

- An uploaded file becomes an archive file with SHA-256, size, file profile (model, nozzle, materials, filaments) and thumbnail. The same content is stored once, and jobs point to the archive file.
- Folders live in the database: move, rename and delete. A file used by an active job cannot be deleted. The archive has a trash and "empty older than N days".
- **File first:** the operator chooses the file, and the printer choice shows only printers the file fits. Printers that do not fit are dimmed with the reason, and the action comes first ("Slice again for …" where that helps, see [slicing.md](slicing.md)).
- **Files on the printer:** the name on the printer carries part of the SHA-256 (`<name>_pf<8 hex>`). If the name and size already match on the printer (Bambu `SIZE` over FTPS, PrusaLink `GET /api/v1/files`), the upload is skipped and the job gets "Already on the printer". When in doubt, the file is uploaded again.
- Source files (STL, 3MF project, OBJ, STEP) are kept as sources for slicing and cannot be printed directly.
- The archive has a status line (files, folders, size, free space), a folder tree, large cards (image, file type, print time, model, "Printed N×") and multi-select (print, group as versions, move, delete).
- **Versions:** one part sliced for several models or nozzles is one card (`files.group_id`). Printing it uses every version as an alternative, and each printer gets the file that fits (`PrintRequests.best_file`: an exact fit, then one that can be re-sliced, then one that differs only in nozzle or material, and last a source file).

## The print dialog

Opened from the archive (card or selection), the file page and the printer panel ("Send job", with the printer ticked). It shows the file or alternatives, and the choice **Specific printers** or **Any free [model]** (model and racks). Printers of another model are hidden behind "X others hidden — show all". What each printer card shows (IP, nozzle, material, rack) is set per user. For files with one filament the material can be overridden (`jobs.material_override`); with several filaments the slot table replaces it ([multi-filament.md](multi-filament.md)). Data from `GET /api/print-options`, sent to `POST /api/requests`.

When printers stand in racks, the list has a heading per rack, in the wall's order. The box in the heading ticks every printer in that rack that can take the job now; a printer that is printing, disconnected or blocked cannot be ticked, with or without the heading, and is left out. The heading says how many that is ("5 of 8 can take it now"), and shows a dash when only some are ticked.

With rows of racks switched on ([tiles-and-control.md](tiles-and-control.md)), `print-options` also gives `rows`: the rows that have a printer in the list. The dialog then has a heading with a box per row above the row's racks, which ticks every printer in the row that can take the job now, and "Any free [model]" can be limited to a row; the dialog sends the row as its racks, so `POST /api/requests` is unchanged.

"Record a timelapse" is one box under the list, shown when a Bambu Lab printer fits the file, and off every time the dialog opens. It is stored on the send and the job (`timelapse`) and goes out as `timelapse` in the printer's start command. It has no meaning for a Prusa printer. Not yet tried on a printer.

## Sending

- "Send to printer" makes one job per chosen printer. "Any free printer that fits" picks the first free printer at once, in the order of rack and position. If none is free, the app says so and does not wait.
- **Quantity** (feedback #32, operator 2026-12-09: "send to N free now"): with "Any free [model]" the dialog has a quantity, 1 by default and at most the printers in the choice (model, rack or row) that fit the file. The app picks up to that many different printers that are free now, fit the file and have no warning, with the same checks as one send (`PrintRequests.pick_free_many`), and sends one job to each, with one send and one log line per job. Nothing is queued or tried again for the rest. When fewer went, the answer says how many and why ("2 of 3 sent: 3 printers fit the file, and 2 of them were free and ready without a warning"); when none is free, nothing is sent and it says so. A chosen printer has no quantity: one send is one job per printer (K4). `POST /api/requests` takes it as `count` (1–99; anything else, also `true` or `false`, is refused; the dialog never offers more than 99) and answers with `asked` and, when fewer went, `note`.
- **No two sends pick the same printer.** A printer is free for "Any free printer" only while it has no open send (`waiting_on`), and `requests.send` writes the open send at once. What makes this hold for two sends at the same time is that the app runs as one process with one event loop (`--workers 1` in `app/serve.py`, the Docker entrypoint and `scripts/start-sim.sh`), and that `plan_send` and `do_send` are plain functions: nothing else runs between the pick and the send. The send routes (the print dialog, the form and the slicer link) also take one `asyncio.Lock` around the pick and the send, which waits without blocking the loop; it only matters if an `await` is ever put between the two. Tests pin all three. **A second worker, or a second app on the same database, would have no such guarantee and could pick the same printer twice.**
- A printer that is printing, disconnected, read-only, in maintenance or has another job from the app is refused with the reason.
- Warnings (an error code on the printer, a material or nozzle deviation) are shown in a dialog. "Send anyway" stores who overrode it on the send and the job. The wrong model or file type can never be overridden. The slot checks for multi-filament cannot be overridden either ([multi-filament.md](multi-filament.md)).
- Transfers run in parallel (at most 4 at a time). Starts go through the start scheduler.

## Start rules (the start scheduler)

Shared by single jobs, multi-start and the queue. Each rule can be turned on globally and per group, and a start is sent only when every rule that is on allows it:

1. **Batches:** at most N starts per batch, then X minutes before the next batch.
2. **Per group or power circuit:** a separate N and X per group, in addition to the global rule.
3. **At most N heating:** a printer counts as heating from the start until it reports printing or the targets are reached. Unknown status counts as heating.

Pending starts are shown on the wall and in Waiting ("Starts in 4 min"). The plan is stored in the database and survives a restart of the app.

## The queue as a safety net

A send stays in the queue until its job has started. The queue retries by itself on a failed upload (increasing wait, at most 3 attempts), while a file is being sliced, while the start rules hold it back, and when the printer briefly loses contact.

It stops and asks for a person (Attention) on:
- an unresolved start: the app stops and reconciles against the printer's status before anything new is sent;
- too many failed uploads;
- the wrong file for the printer;
- the printer starting something else while the send waits.

A new send to a held printer releases it. The hold applies only to sends already in the queue.

**A waiting send ends after a limit** (operator 2026-12-07). A send that has waited for its printer longer than "Cancel a send that has waited …" under Settings › Start rules (60 minutes by default, 0 = never) is cancelled: the job gets "Waited too long for the printer", Attention gets a message, and the copy does not go back to the queue. The file stays in the archive. The limit counts the time the printer keeps the send waiting (no contact, old status, the wrong material in the slot) and a send with no job on the way (a held printer). Waiting for the start rules is planned and has no limit.

**A restart of the app keeps the queue and its memory** (2026-12-07). The job name the printer showed when a job was queued is stored with the job. If the printer shows another name when the app is back, it has printed something else, and the job is taken out of the queue so the plate is confirmed again. Before, that was forgotten in a restart, and the job could start on a plate with a finished part.

**An acknowledged start that stays unseen asks for a person** (2026-12-07). When the printer acknowledged the start but its status still does not show the print after 10 minutes (no contact, another job, or preparing without a name), the job goes from acknowledged to unknown outcome: Attention shows "Start outcome unclear" and a message is sent. Nothing is started or cancelled, and the reconciliation goes on.

**Removing a waiting send needs operator access** (operator 2026-12-07). From 2026-11-27 everyone logged in could do it.

### The printer's reason

A job that was refused, did not start, stopped right after the start or failed during the print carries the printer's own reason: the text of the first new error code, PrusaLink's message, or "no reason given by the printer". Codes that come up to 15 s after the stop are still counted; codes that were there before the start are listed apart as probably not the cause. A job cancelled from the app, or with Bambu's cancel code, has no failure reason. The reason is the headline on the job page, a short line in the job list and part of the hold message. Design: [start-failure-reason.md](../design/start-failure-reason.md).

## Safeguards around a start

Approved by the operator 2026-11-24 and changed 2026-11-28. Since 2026-11-28 **to send is to start**: a send from the print dialog starts by itself as soon as the printer is ready and the start rules allow it. The safeguards are:

- **A warning when sending,** only when something suggests the printer is not ready: an error code on the printer, a last print that is finished ("Has the part been removed from the plate?"), a last print that stopped before it was finished, a material or nozzle that differs, or a send that replaces one still waiting. The operator presses "Send anyway", and the app stores who did.
- **Fresh status before the start:** the printer is idle, has no error and no other start in progress, and the chosen slots hold the right material.
- **A hold** when the previous job from the app failed, was cancelled, stopped right after the start or has an unknown outcome; when a start was rejected or never confirmed; when the transfer failed too many times; and when the printer started something else first. The printer is shown under Attention with the reason. The operator releases the printer or forces a start; a new send to the printer also releases it.
- **The printer's own plate check** stays on where it exists (Bambu build plate detection).
- **The door** (optional, H2S and P2S, off by default): a door opened and closed on a finished printer counts as a cleared plate. The "Has the part been removed?" warning is then not shown, and a hold after a failed, cancelled or early-stopped job is released 30 s later: [door-ready.md](door-ready.md).
- **Staggered start** by the start rules above.
- **A log** of who sent, who pressed "Send anyway" and who forced a start, and when.

None of the app's own rules is absolute: the operator can force a start through a confirmation dialog that says clearly which rule is overridden. The printer's own state (busy, disconnected, read-only) cannot be overridden, because the printer would reject the start.

**Transfer and start as two steps** remain on the job's own page, for a job that did not start: after a failed transfer, a rejected start or a start that did not happen, "Transfer to printer" copies the file again and starts nothing, and "Start print" sends the start after a confirmation. The tile shows "Start …" for the same job. No page makes a transfer-only job from a file any more; a send from the print dialog always starts.

**Removed 2026-11-28, after the beta reports:** the "Plate cleared" button and the rack setting that required it, the waiting time after a finished print, waiting for an acknowledgement on the printer's screen, and queues with copies and groups. They cost a click on every start without a real signal behind them ([direction.md](../direction.md), section 2a).

During development, starts are tried in the simulator. Claude starts prints only on test printers, after the operator's go-ahead.

## Verified

- Simulated: the archive, file first, skipped re-upload, multi-start with 50 printers and all three rules, the queue with holds and retries (`tests/test_milestone_c.py`, `tests/test_background_queue.py`), the limit for a waiting send (`tests/test_send_expiry.py`), and the queue across a restart and the silent acknowledged start (`tests/test_queue_restart.py`).
- Verified on printer (observed in use, see [checklist.md](../operations/checklist.md)): start now and multi-start (B10–B11), a send that starts after "Send anyway" and a send stopped because the printer started something else (B12–B13), a finished job from the app (B16), a stop after cancelling (B17).

## Closed requests

A request is closed (`print_requests.closed_at`) when as many of its jobs have started as it has copies and none is on its way. A started job never leaves that state, so a closed request stays closed. `PrintRequests.open` reads only requests that are neither cancelled nor closed (the index `print_requests_open`) and closes the ones it finds finished; the upgrade to schema 37 closes the history in one statement. The order (`move`) is among open requests only. The Files page's count of finished prints per file reads the index `jobs_file_finished` (schema 38), which holds only the finished jobs.

Measured 2026-12-07 on a simulated farm with a year of history (220 000 requests and jobs, 300 waiting): before, one round of the queue took 8 s and held the database, so every page stalled; after, the list of open requests takes 5 ms. The same schema step adds the indexes `job_events_job`, `jobs_printer_state` and `jobs_unsettled`, which the Jobs page and the tiles needed (the Jobs page went from 2.4 s to 0.02 s, the tile model from 0.23 s to 0.01 s).
