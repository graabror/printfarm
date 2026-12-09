# Tiles and control from the app

What the printer tiles show and how printers are controlled from the wall, the panel and Attention. The design history is in Git (`docs/design/kortstyring.md` and `docs/design/kort-l-xl-forslag.md`).

## One action on the tile, every action in the panel

A tile (M and larger, not in full screen) shows at most one safe action, the one that fits the printer's current state. The detail panel has all actions. The TV wall shows no buttons, and read-only printers show no control anywhere.

| State | On the tile | In the panel |
|---|---|---|
| Printing or preparing | **Pause** | Pause, Cancel print … |
| Paused by the operator, no error | **Resume** | Resume, Cancel print … |
| Paused by the printer (error, HMS, filament runout) | **Details** | Cause and codes first, Resume …, Cancel print …, Show log |
| Idle, with a transferred file waiting for its start | **Start …** | Start … (asks for confirmation) |
| Idle, nothing waiting, not in maintenance | **Print** (opens the archive for the printer) | Print on this printer |
| Held by the queue | **Details** | Release, Force start … |
| Error without a print | **Details** | Show log |
| Disconnected, stale status, unresolved start | none | Show log, Open the job |

"…" means the action needs a confirmation. **Details** (1.0.15, was "Show cause") only opens the panel; it never resumes. The XL tile also has "Cancel print …" at the bottom left, well away from Pause and Resume, always with a confirmation. The label is always "Cancel print", never "Stop" or "Cancel" alone.

The head of the panel has a gear that opens the printer's settings page (`/admin/printers/<id>/edit`). It is shown to operators and administrators, and not on simulated printers. An operator can change everything on that page, also the address, the serial number and the access code; the values of the secrets are never shown. Adding, deleting and turning off a printer, and accepting a changed certificate, are for administrators.

## Connected, but silent

A printer without a connection shows when the app last had contact with it: "Last contact: 11:40" today,
"yesterday 11:40", then days ("3 days ago"), months and years; the full date shows when the pointer hovers. The
time is stored in the database (`printer_seen`) when a connection starts or ends, and at most every 5 minutes
while it lasts, so it survives a restart or an update (after a power cut it can be up to 5 minutes too old). It
is only for display: freshness, warnings and start rules count only contact since the app started. "Never
connected" is shown only for a printer the app has never reached.

A connection is not status. Until the first status message of a connection the panel says "No status yet", and a keep-alive answer does not change that. A printer that has been connected for 30 seconds (`NO_STATUS_AFTER_S`) without one status message is an attention case: the tile shows "No connection", the cause is "Sends no status", and the panel says what to check. For a Bambu printer that is the serial number: it is part of the address the printer sends to, so with a wrong one the printer accepts the login and the app hears nothing. Some firmware rejects the subscription instead, and that is shown as a rejected login.

The printer's settings page warns when a Bambu serial number does not have 15 characters. It is saved all the same.

## Racks, levels and order

A printer stands in a rack (`printers.rack_id`), on a level (`printers.level`, 1 = the bottom shelf, empty = the rack has no levels) and at a place (`printers.position`, the order on that level, from the left). `RackRepo.place` keeps every level close: a printer put in at a place moves the others along, and the level it left is closed up, so the places are always 1..n. The level is at most 20.

- **Settings › Racks** shows each rack as its levels, the top one first, with an empty "New level" above. A printer is moved by dragging, by tapping it and then the destination, or with the keyboard: Enter chooses, Left and Right move along the level, Up and Down change level, Escape lets go. The same three values are fields on the printer's page.
- **The wall** gives a rack with levels one row per level, the top level first. The number of columns is the longest level; shorter levels end in empty places. The one-screen view keeps that shape too. A rack without levels uses its column count as before.
- **The map** draws a rack with levels from the front, in the same rows. Turned a quarter, each level is a column, the top level to the left.
- **Start order** ("Any free printer") follows the wall: rack, then the top level first, then the place.

## Features that can be switched off

`app/features.py` names them and says which are on when nothing is saved: rows off, stock, statistics, slicing and the Feedback button on, firmware, power and the slicer link ([slicer-link.md](slicer-link.md)) off. The choice is a setting (`feature.<name>`, "1" or "0"; the Feedback button keeps its older key `feedback.enabled`), changed by an administrator on Settings › Features and written to the log. Off means hidden, never deleted.

- **Addresses:** `Features.PATHS` maps the start of an address to a feature (`/stock`, `/stats`, `/admin/slicer`, `/slice-jobs`, `/orca`, `/print-host`, `/settings/slicer-link`, `/firmware`, `/admin/power`). A middleware answers 404 on them while the feature is off, for every method.
- **Menus and pages:** templates ask `feature('name')`. The top menu leaves out Projects, Stock and Statistics, the Settings menu leaves out Slicing, Firmware and Power, and the file page leaves out the slicing part.
- **Slicing:** `SliceService.enabled` is false while the feature is off, whatever `PRINTFARM_SLICER_URL` says, so everything that asks it (the queue, the print dialog, "slice for this printer") behaves as on an installation without a slicer. The loop keeps running and does nothing.
- **Statistics:** only the page is closed. Events and prints are stored as before.
- **Power:** only the page is closed. Relays that are set up are not changed.
- **A new feature** is one line in `FEATURES`, its addresses in `PATHS`, and the texts `features.<name>` and `features.<name>_help` (a test asks for them in every language).

## Rows of racks (optional)

Off by default: the setting `feature.rows` (see above). With it off, `RackRepo.list` gives the racks in their own order, `/api/wall` has `rows: []`, and no page shows rows. What is stored about rows stays when the feature is switched off.

- **Data:** `rack_rows` (id, name unique without regard to case, sort) and `rack_row_members` (rack, row, sort). A rack is in one row or none. Membership is its own table and not a column on `racks`, so the simulator's racks can stand in rows too. Deleting a row or a rack removes the memberships; the racks of a deleted row stay.
- **Order:** with rows on, `RackRepo.list` gives row by row, each row from its first rack, then the racks in no row. Everything that reads the rack order follows: the wall, lists, "Any free printer".
- **Settings › Racks** (reworked in 1.0.14 after the operator found the one long page hard to use) groups the racks by row, the racks of a row side by side in their order, and the racks in no row last. New row and New rack are at the top; a row's name has ↑ ↓ and a pencil button (rename, delete); a rack in a row has ← → and × (out of the row), a rack in no row a list to put it in one. All through `POST /admin/rows` with `do`; after a change the page returns to the rack or row (`#rack-<id>`, `#row-<id>`). Without rows each rack has ↑ ↓ for its order. A rack's name, columns and Delete are behind its pencil button. The printers not in a rack stay beside the racks on a wide screen (above them on a narrow one), so a printer is dragged without scrolling the page, and the three ways to move a printer are written above the racks.
- **The wall** draws a row as a section with its name and its racks side by side; a rack's share of the width decides its columns, so the racks of a row stay on one line where the screen allows, and wrap where it does not. Racks in no row come last under "Not in a row". The filter and the TV menu take `row:<id>`; the rotating TV view shows a row at a time; the one-screen view has a label per row.
- **The map:** "Place by rows" in edit mode places the racks row by row. It is a starting point, saved like any other move.
- **The setup file** carries the rows by name with their racks (`rack_rows`), and the setting.

## Full screen, everything at once

1.0.14 (operator review; with 104 printers the racks stood in one narrow column and about 80 % of the width was empty). Each rack is a block (`.fit-rack`) with its name above its own grid of equally large cards (13 × 8.3 em). The blocks flow side by side and wrap like text (`.fitgrid` is a wrapping flex box); a row's name takes a line of its own. A rack with levels, or with a fixed column count, keeps that shape; the others get one shared column count, at most their own number of printers. `fitNow` in `wall.js` tries each column count and, for each, the largest font that fits the screen in both width and height, and keeps the count that gives the largest font. Zoom multiplies that size.

## The tile's name line

1.0.15 replaced parts of this; see "The tile layout" above. 1.0.14 (operator review): a short model label (`model_short` in `app/models.py`: the model name, with the long ones shortened, "C1L" for CORE One L; an unknown long name keeps its first word and number,
"Kobra2", and two models in the farm that would share a label get their remaining words too, "Kobra2 Pro" and
"Kobra2 Max", by `model_labels`) in place of the drawn icon on S, M and full screen, with the full model in its title. M does not write the model again under the name; L and XL write it out and have the model image in the image box. The state dot has the state's name as its title. A connected printer whose status is out of date says "last seen 14:02" (the 24-hour clock; yesterday and older as for a printer without a connection) with an explanation in the title, in place of "out of date", which read like out-of-date firmware. The note under the tiles is removed; Help says what "unknown" and the dimmed values mean.

The last print on an idle tile (L and XL; the operator chose this one of the proposals for the empty space): "Last: <job> · finished 14:02", "stopped …" or "failed …". `EventLog.last_print` keeps, per printer, how the last print ended (FINISHED, FAILED or STOPPED), when, and the job name seen while it ran (Prusa clears the name at the end). A new print clears it. After a restart the result and time come from the log, without the job name, unless a print started after that end. The line shows only while the printer is idle again: while it still says Finished or Stopped, its state line says so. It is left out when nothing is known.

## The tile layout (1.0.15)

The operator chose one layout per size on 2026-12-09, so every size reads in the same order: name and model; state; detail (the job and its progress, the error, or the last print); and the nozzle and loaded filament (`kitLine`) on the bottom line. `tileHTML` in `wall.js` writes only what the size shows; `app.css` places it.

- **The bottom line** (`.t-bar`) lies over the foot of the tile, outside the tile's button: the nozzle and filament to the left (clicks pass through to the tile), then the camera button (`tile-cam`, only for a printer with a camera, on M, L and XL, not in full screen or while selecting) and the main button. It is in the same place on every tile.
- **S** (also full screen): the short name and dot, the model label (`model_short`) as muted text in the top-right corner, then the bar and "38 %  27 min  19:12". Idle: "Idle" and "Last: <job>".
- **M**: the printer image (34 px) in the top-right corner, the full name and dot with the model under it, the job, the bar and "38 %  27 min  19:12  93/240". Idle: "Idle", then "Last: <job>".
- **L**: the header as on M; the plate picture (64 px) beside the job, the bar, the times and "layer 93/240"; the temperatures on one row (each nozzle, bed, chamber, "–" when the printer has none; the tile shows the value now, the target is in the title); the spools; and one muted line from the tile's `badges` (the large badges are gone): "In maintenance" (only when no print runs: during a print the line "Maintenance after this print" says it) and "Last contact: 6 min ago" only when they apply (the contact by the panel's rule: more than 120 seconds without the tile being stale), then the operating hours. Firmware and error codes are in the panel only (the codes also in the error text's title). About 300 px high.
- **XL**: L's content in two columns (the tile is at least 440 px wide): left the plate picture (80 px) with the job, and the spools; right the temperatures and the graph the panel has (`/api/printers/{id}/temps`, the app's memory, fetched at most every 25 seconds per tile; nothing is asked of the printer). The footer line carries the Wi-Fi symbol, nozzle · filament, then L's muted line. No camera picture on the tile.
- **The Wi-Fi symbol** (operator 2026-12-09) stands first on the bottom line, at the bottom left, on every size and in full screen. It fills one, two or three arcs for a weak, fair or strong signal (the badge's `level`: 1–3; 0 when unknown, all arcs dimmed), and is struck through in the error colour when the printer has no connection. Its words, "Connected · Wi-Fi strong (-55 dBm)", are in its title and its `aria-label`.
- **A warning on a tile that goes on** (printing, idle): the printer's warning or error as short yellow text on the detail line, on every size, cut to two lines like the error text, with the codes in its title; the progress stays and so does the "!" by the name.
- **The bottom line** lets clicks through to the tile (a click there opens the panel), but the parts with a title (the kit, the Wi-Fi symbol, XL's muted line) answer the pointer. Without a plate picture (idle without a last job, an error, a picture the archive has pruned) there is no box: the job or state text takes the full width (operator 2026-12-09, option A). When the loaded filament is unknown the spools line says "Filament unknown".
- **The error** stands on the tile itself: "Paused: <text>" (the state, then the error's text, or `error 0300-8000` when the app has none), cut to two lines on S and three on the others, with the whole text and the codes in its title and in the panel. It replaces the progress. A pause with a cause the printer reports is shown the same way. The button is **Details**.
- **Paused by a person:** the dot and the bar in the pause colour, the progress kept, and "Paused" where the end time would be.
- **Spools** (L and XL): the trays carry `unit` and `slot` (`ams:5` is AMS 2, slot 2). The tile shows the four slots of the AMS in use (or the first), each with its colour and material, the one in use framed and named in its title, "–" for an empty slot, and "+1 AMS" for the others. Without an AMS, or when the external spool is in use, one slot and "External spool".
- **Narrow tiles** (phone review 2026-12-09: on a phone a rack with two places per level gives tiles of about 160 px): the name is always one line with "…" and the whole name in its title. Each tile is a size container, so a tile narrower than 220 px puts the bottom line on a row of its own above the buttons, keeps the buttons inside the tile, and on L and XL shows a 32 px plate picture beside the job name, the bar and numbers across the tile, the temperatures as a short list and the spools two by two; XL's columns stack below 420 px. This follows the tile's own width, not the screen's, so it also holds for a rack whose levels keep many columns. S is only as tall as its lines.
- **The picture:** the plate image from the archive or from the printer (`app/thumbs.py`); on an idle printer the last job's picture, when the app still has it (`last_thumb`: the archive's, or the one seen while that job ran, kept in memory). Otherwise a box.

## A colour per rack or row (optional)

Feedback #34, 1.0.14. The setting `wall.group_colour` (`RackRepo.colour_mode`): `off` (the default), `rack` or `row`; `row` counts as off while rows are switched off. Set under **Colours** in the top bar of **Settings › Racks** (a `details.pop` beside "+ New row" and "+ New rack"; `POST /admin/racks-colour`, administrators, comes back to `#colour`, which opens it again), carried by the setup file like the other settings, and sent to the wall as `colour` in `/api/wall` and the event stream. The wall gives each rack, or each row, one of six colours in order (`--grp-1` … `--grp-6`: teal, rose, clay brown, olive, steel, plum, with lighter versions in the dark theme), chosen to keep clear of the state colours; they repeat after the sixth. The colour marks the rack's edge and a square by its name on Status, full screen and the map, never a tile, and the name always stands beside it. Printers without a rack, and racks in no row, get none.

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

"Select" on the wall (operators, not in full screen) gives checkboxes per tile and per rack. The action bar offers Pause, Resume (without confirmation), To maintenance and back, and Release, with counts. `POST /api/printers/bulk` checks each printer on the server, pauses at most eight at a time, reports done, skipped and failed, and writes the audit log. Cancel is never a bulk action.

## Nozzle and material on every tile

Every tile size has one short line under the model (under the name on S) with the nozzle diameter and the loaded
material, "0.4 · PETG" with the colour dot (operator 2026-12-09, #29/#30). The number uses the language's decimal
mark. With an AMS it shows the tray in use; with no tray in use it says "AMS", or "2 AMS" with two units, and on L
and XL what is loaded ("AMS: PLA, PETG"). A Bambu without AMS that has no tray in use (common when idle) shows its
one loaded spool. A printer with two nozzles of different sizes (H2D, H2C) shows both, "0.4/0.6"; the size per
nozzle is read from the nozzle each extruder holds (from a recording, not yet confirmed on a printer). A part
the printer has not reported is left out, never "?", and a tile with neither has no line. A long material name is
cut with "…"; the whole line is in the tooltip and in the tile's label for a screen reader. L and XL add the unit
and the feeder ("0.4 mm · PETG · AMS 1, slot 2") and leave out the Filament and Nozzle size rows below, so nothing
is shown twice; those rows come back when the line has nothing to say.

The **Filter** button on Status (#31) also has **Material** and **Nozzle**, built from what the printers report
when the menu opens. Material matches a printer that has it in any feeder, not only the one in use, since such a
printer can take the job without a swap. While a material filter is on, a card whose tray in use is another
material says which tray matches: "0.4 · PLA (AMS)" on S and M, "0.4 · PETG · PLA in AMS 1, slot 2" on L and XL.
Material names are compared without regard to case, and the list shows each once, spelled as most printers spell
it. Nozzle matches either nozzle of a two-nozzle printer, but sending a job still checks the printer's main nozzle
only (`nozzle_diameter`), so a 0.6 job can be refused by a printer the filter lists for 0.6; the filter menu says so
under Nozzle when such a printer is in the farm. The button counts every filter that is set, **Clear
filters** clears them all, and like the model filter they last until the page is reloaded. When nothing matches,
the wall names the filters that are on, with a button that clears them and the search.

## What the L and XL tiles show

- The file image on the left (72 px on L, 112 px on XL), also for prints started outside the app: Bambu reads the plate image from the 3mf over FTPS (REST + RETR), Prusa uses `refs.thumbnail`. Fetched once per job into `data/job-thumbs/`.
- Print stage from Bambu `stg_cur` ("Heating bed"; unknown numbers as "Stage n"), layer "80 / 240", finish time ("finished 23:05", "tomorrow 00:57", always 24 h).
- Separate fields for nozzle(s), bed and chamber, with a 30-minute graph in the panel (kept in memory only).
- A badge line: connection, Wi-Fi, firmware (unknown as unknown), and errors and maintenance when they apply. Print hours counted by the app, with a start value under Edit printer.
- In the panel: fans (Bambu in percent, Prusa in rpm), all feeders with colour, type and Bambu K value, and "Files on the printer" (Bambu FTPS `LIST`, Prusa `/api/v1/files/usb/`). "Print" from that list fetches the file to the archive and starts the normal way.

## Verified

- Simulated: the nozzle and material line and the Status filter by material and nozzle (`tests/test_tile_kit.py`).
- Simulated: actions per state, control with receipt, rejection, no answer and no effect, CANCELLED after FAILED, the PrusaLink job id check, bulk actions (`tests/test_control.py`, `tests/test_cards_k7_k12.py`).
- Verified on printer: pause, resume and cancel on P2S and CORE One (2026-11-24); pause and resume on selected printers (observed in use); "To maintenance" with a running print (B21). Both are in [checklist.md](../operations/checklist.md).
- Open: print stage numbers, the file image for outside prints, AMS K values ([roadmap.md](../roadmap.md)).
