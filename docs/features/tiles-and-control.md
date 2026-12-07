# Tiles and control from the app

What the printer tiles show and how printers are controlled from the wall, the panel and Attention. The design history is in Git (`docs/design/kortstyring.md` and `docs/design/kort-l-xl-forslag.md`).

## One action on the tile, every action in the panel

A tile (M and larger, not in TV view) shows at most one safe action, the one that fits the printer's current state. The detail panel has all actions. The TV wall shows no buttons, and read-only printers show no control anywhere.

| State | On the tile | In the panel |
|---|---|---|
| Printing or preparing | **Pause** | Pause, Cancel print … |
| Paused by the operator, no error | **Resume** | Resume, Cancel print … |
| Paused by the printer (error, HMS, filament runout) | **Show cause** | Cause and codes first, Resume …, Cancel print …, Show log |
| Idle, with a transferred file waiting for its start | **Start …** | Start … (asks for confirmation) |
| Idle, nothing waiting, not in maintenance | **Print** (opens the archive for the printer) | Print on this printer |
| Held by the queue | **Show cause** | Release, Force start … |
| Error without a print | **Show cause** | Show log |
| Disconnected, stale status, unresolved start | none | Show log, Open the job |

"…" means the action needs a confirmation. The XL tile also has "Cancel print …" at the bottom left, well away from Pause and Resume, always with a confirmation. The label is always "Cancel print", never "Stop" or "Cancel" alone.

The head of the panel has a gear that opens the printer's settings page (`/admin/printers/<id>/edit`). It is shown to operators and administrators, and not on simulated printers. An operator can change everything on that page, also the address, the serial number and the access code; the values of the secrets are never shown. Adding, deleting and turning off a printer, and accepting a changed certificate, are for administrators.

## Connected, but silent

A connection is not status. Until the first status message of a connection the panel says "No status yet", and a keep-alive answer does not change that. A printer that has been connected for 30 seconds (`NO_STATUS_AFTER_S`) without one status message is an attention case: the tile shows "No connection", the cause is "Sends no status", and the panel says what to check. For a Bambu printer that is the serial number: it is part of the address the printer sends to, so with a wrong one the printer accepts the login and the app hears nothing. Some firmware rejects the subscription instead, and that is shown as a rejected login.

The printer's settings page warns when a Bambu serial number does not have 15 characters. It is saved all the same.

## Racks, levels and order

A printer stands in a rack (`printers.rack_id`), on a level (`printers.level`, 1 = the bottom shelf, empty = the rack has no levels) and at a place (`printers.position`, the order on that level, from the left). `RackRepo.place` keeps every level close: a printer put in at a place moves the others along, and the level it left is closed up, so the places are always 1..n. The level is at most 20.

- **Settings › Racks** shows each rack as its levels, the top one first, with an empty "New level" above. A printer is moved by dragging, by tapping it and then the destination, or with the keyboard: Enter chooses, Left and Right move along the level, Up and Down change level, Escape lets go. The same three values are fields on the printer's page.
- **The wall** gives a rack with levels one row per level, the top level first. The number of columns is the longest level; shorter levels end in empty places. The one-screen view shares one grid between racks, so there a level starts a new row instead. A rack without levels uses its column count as before.
- **The map** draws a rack with levels from the front, in the same rows. Turned a quarter, each level is a column, the top level to the left.
- **Start order** ("Any free printer") follows the wall: rack, then the top level first, then the place.

## Confirmations and follow-up

- Pause and Resume without an error need no confirmation. Resume after a pause with an error shows the cause first.
- Cancel shows printer, job and progress. "Keep printing" has focus, and the destructive button is filled red. All confirmations in the app use the same dialog (`window.pfConfirm`).
- "Sent" is not "done". The tile shows "Pause sent …" until the status shows the new state. After 30 s without effect it says "The printer has not confirmed yet". The app keeps watching for 5 more minutes and never sends the command again by itself.
- Prints not started from the app can be paused and cancelled; the dialog says so.
- A cancel from the app stores `stop_requested_by`, and the outcome becomes **CANCELLED** even when the printer reports FAILED. Bambu's leftover code `0300_400C` ("task was canceled") is not shown as an error.
- After a print stops without finishing, the printer shows as free. The next send to it warns: "The last print stopped before it was finished. Part of a print may be left on the plate."

## Commands

| Action | Bambu (MQTT `print.command`) | PrusaLink |
|---|---|---|
| Pause / resume / cancel | `pause`, `resume`, `stop` | `PUT /api/v1/job/{id}/pause`, `/resume`, `DELETE /api/v1/job/{id}` |
| Chamber light | `ledctrl` | – |
| Speed (silent, standard, sport, ludicrous) | `print_speed`, only while printing | – |

The Bambu echo is a receipt, not proof; the effect is read from `gcode_state`. For PrusaLink the job id is read right before the command and the command is sent only if it is the job on the tile. Sources: OpenBambuAPI (GFDL) and the PrusaLink OpenAPI spec, used as contracts; no code copied. Clearing errors has no documented command and is open in [roadmap.md](../roadmap.md).

## Actions on selected printers

"Select" on the wall (operators, not TV view) gives checkboxes per tile and per rack. The action bar offers Pause, Resume (without confirmation), To maintenance and back, and Release, with counts. `POST /api/printers/bulk` checks each printer on the server, pauses at most eight at a time, reports done, skipped and failed, and writes the audit log. Cancel is never a bulk action.

## What the L and XL tiles show

- The file image on the left (72 px on L, 112 px on XL), also for prints started outside the app: Bambu reads the plate image from the 3mf over FTPS (REST + RETR), Prusa uses `refs.thumbnail`. Fetched once per job into `data/job-thumbs/`.
- Print stage from Bambu `stg_cur` ("Heating bed"; unknown numbers as "Stage n"), layer "80 / 240", finish time ("finished 23:05", "tomorrow 00:57", always 24 h).
- Separate fields for nozzle(s), bed and chamber, with a 30-minute graph in the panel (kept in memory only).
- A badge line: connection, Wi-Fi, firmware (unknown as unknown), and errors and maintenance when they apply. Print hours counted by the app, with a start value under Edit printer.
- In the panel: fans (Bambu in percent, Prusa in rpm), all feeders with colour, type and Bambu K value, and "Files on the printer" (Bambu FTPS `LIST`, Prusa `/api/v1/files/usb/`). "Print" from that list fetches the file to the archive and starts the normal way.

## Verified

- Simulated: actions per state, control with receipt, rejection, no answer and no effect, CANCELLED after FAILED, the PrusaLink job id check, bulk actions (`tests/test_control.py`, `tests/test_cards_k7_k12.py`).
- Verified on printer: pause, resume and cancel on P2S and CORE One (2026-11-24); pause and resume on selected printers (observed in use); "To maintenance" with a running print (B21). Both are in [checklist.md](../operations/checklist.md).
- Open: print stage numbers, the file image for outside prints, AMS K values ([roadmap.md](../roadmap.md)).
