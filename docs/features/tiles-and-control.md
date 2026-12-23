# Tiles and control from the app

What the printer tiles show and how printers are controlled from the wall, the panel and Attention.

## One action on the tile, every action in the panel

A tile (M and larger) shows at most one safe action, the one that fits the printer's current state. The detail panel has all actions. Full screen shows no buttons, and read-only printers show no control anywhere.

| State | On the tile | In the panel |
|---|---|---|
| Printing or preparing | **Pause** | Pause, Cancel print … |
| Paused by the operator, no error | **Resume** | Resume, Cancel print … |
| Paused by the printer (error, HMS, filament runout) | **Details** | Cause and codes first, Resume …, Cancel print …, Show log |
| Idle, with a transferred file waiting for its start | **Start** | Start (opens the job's page, which asks for confirmation) |
| Idle, nothing waiting, not in maintenance | **Print** (opens the archive for the printer) | Print on this printer |
| Held by the queue | **Details** | Release, Force start … |
| Error without a print | **Details** | Show log |
| Disconnected, stale status, unresolved start | none | Show log, Open the job |

"…" means the action needs a confirmation. **Details** (1.0.15, was "Show cause") only opens the panel; it never resumes. The XL tile also has "Cancel print …" at the bottom left, well away from Pause and Resume, always with a confirmation. The label is always "Cancel print", never "Stop" or "Cancel" alone.

The head of the panel has a gear that opens the printer's settings page (`/admin/printers/<id>/edit`). It is shown to operators and administrators, and not on simulated printers. An operator can change everything on that page except the address, which only an administrator changes (1.0.16). A new address needs the access code or password again; without it the stored one is removed, so it never goes to another machine. The values of the secrets are never shown. Adding, deleting and turning off a printer, and accepting a changed certificate, are for administrators.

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
- **The wall** gives a rack with levels one row per level, the top level first. The number of columns is the longest level; shorter levels end in empty places. Full screen's Printers box keeps that shape too. A rack without levels uses its column count as before. Both are a maximum: where the width has room for fewer cards (`fitCols` in `wall.js`, from the card size's least width), the rack gets that many columns, as a rack with no count of its own does, and a wider level wraps onto more lines, each level still starting a line and ending in empty places (`wrapShape`). So a phone no longer squeezes four cards into a row.
- **The map** draws a rack with levels from the front, in the same rows. Turned a quarter, each level is a column, the top level to the left.
- **Start order** ("Any free printer") follows the wall: rack, then the top level first, then the place.

## Features that can be switched off

`app/features.py` lists them in `REGISTRY`, in four groups that the Features page shows with headings (operator 2026-12-18): **Production** (Stock, Slicing, Projects, Slicer link ([slicer-link.md](slicer-link.md)), Quality records), **Status and display** (Camera on the tiles, Floor map, Rows of racks, Statistics), **Printers and power** (Power relays, Power circuits, Firmware) and **Administration** (Texts, the Feedback button). The Settings menu follows the same order, without headings. The choice is a setting (`feature.<name>`, "1" or "0"; the Feedback button keeps its older key `feedback.enabled`), changed by an administrator on Settings › Features and written to the log. Off means hidden, never deleted, with one exception: switching Statistics off deletes the statistics, after a question (see [statistics.md](statistics.md)). Remote access and the start rules are not features.

- **Defaults (operator 2026-12-09):** a new installation has Camera on the tiles on, Slicing on only when there is a slicer (the slicer service, the full OrcaSlicer's folder or its gate), and the rest off. An installation from before 1.0.16 keeps what it had: at its first start with 1.0.16 (`Features.keep_what_was_on`, marked by `features.defaults`), every feature it never chose is saved as it was then (Statistics, Stock, Slicing, Texts, Floor map, Camera on the tiles and the Feedback button on; the rest off). A database made at this start (`Database.created`) counts as a new installation.
- **Layout B:** Settings › Features is the overview with the switches; each feature that is on and has a `page` gets that page in the Settings menu, in the group it has on the Features page (`Feature.group`, mapped by `_MENU_GROUP` in `app/web/settings_menu.py`; Status and display goes under Administration; operator 2026-12-18), and a link to it on the overview. Slicer link stands indented under Slicing when Slicing is shown. Switching it off takes the page away. Switching Slicing on without a slicer shows how to add one (Settings › Add-ons).
- **Not finished (`HIDDEN`):** Quality records, Firmware and Power circuits. The Features page and the setup wizard list one only while it is on (so a farm that uses it keeps it, and can switch it off) or when `PRINTFARM_PREVIEW` names it, with a **Preview** mark ([configuration.md](../operations/configuration.md)). Off, it is out of the menu and its addresses answer "not found", as for any feature. A save reads only the features the page listed. Taking a name out of `HIDDEN` makes it an ordinary feature.

- **Addresses:** each entry's `paths` are the starts of its addresses (for example `/stock`, `/stats`, `/settings/statistics`, `/admin/slicer`, `/slice-jobs`, `/orca`, `/print-host`, `/settings/slicer-link`, `/admin/translations`, `/api/floor`, `/firmware`, `/admin/power`, `/projects`; the full list is the `paths` of each entry in `app/features.py`). A middleware answers 404 on them while the feature is off, for every method.
- **Menus and pages:** templates ask `feature('name')`. The top menu leaves out Projects, Stock and Statistics, the Settings menu leaves out each feature's page, Status leaves out the map view and Full screen's Floor map box (Floor map) and the camera button on the tiles (Camera on the tiles; the panel keeps the camera), and the file page leaves out the slicing part.
- **Notifications** stopped being a feature on 2026-12-18 (operator): it is a normal setting, see [operations.md](operations.md#local-notifications).
- **Slicing:** `SliceService.enabled` is false while the feature is off, whatever `PRINTFARM_SLICER_URL` says, so everything that asks it (the queue, the print dialog, "slice for this printer") behaves as on an installation without a slicer. The loop keeps running and does nothing.
- **Statistics:** off, nothing is collected and the statistics are deleted when it is switched off; see [statistics.md](statistics.md).
- **Power:** only the page is closed. Relays that are set up are not changed.
- **A new feature** is one entry in `REGISTRY` (name, `new`, `before`, `paths`, and `page` when it has settings of its own), and the texts `features.<name>` and `features.<name>_help` in `en.json`; Ukrainian comes in the translation round.

## Rows of racks (optional)

Off by default: the setting `feature.rows` (see above). With it off, `RackRepo.list` gives the racks in their own order, `/api/wall` has `rows: []`, and no page shows rows. What is stored about rows stays when the feature is switched off.

- **Data:** `rack_rows` (id, name unique without regard to case, sort) and `rack_row_members` (rack, row, sort). A rack is in one row or none. Membership is its own table and not a column on `racks`, so the simulator's racks can stand in rows too. Deleting a row or a rack removes the memberships; the racks of a deleted row stay.
- **Order:** with rows on, `RackRepo.list` gives row by row, each row from its first rack, then the racks in no row. Everything that reads the rack order follows: the wall, lists, "Any free printer".
- **Settings › Racks** (reworked in 1.0.14 after the operator found the one long page hard to use) groups the racks by row, the racks of a row side by side in their order, and the racks in no row last. New row and New rack are at the top; a row's name has ↑ ↓ and a pencil button (rename, delete); a rack in a row has ← → and × (out of the row), a rack in no row a list to put it in one. All through `POST /admin/rows` with `do`; after a change the page returns to the rack or row (`#rack-<id>`, `#row-<id>`). Without rows each rack has ↑ ↓ for its order. A rack's name, columns and Delete are behind its pencil button. The printers not in a rack stay beside the racks on a wide screen (above them on a narrow one), so a printer is dragged without scrolling the page, and the three ways to move a printer are written above the racks.
- **The wall** draws a row as a section with its name and its racks side by side; a rack's share of the width decides its columns, so the racks of a row stay on one line where the screen allows, and wrap where it does not. A rack in a row gets at least two columns, except on a page with room for less than two cards side by side (a phone at M and larger): there the racks are under each other anyway, so each takes the whole width and follows it as a rack in no row does (`narrow()` in `wall.js`). Racks in no row come last under "Not in a row". The filter takes `row:<id>`; Full screen's Printers box can show chosen rows, or one row at a time.
- **The map:** "Place by rows" in edit mode places the racks row by row. It is a starting point, saved like any other move.
- **The setup file** carries the rows by name with their racks (`rack_rows`), and the setting.

## Full screen

1.0.16 (operator 2026-12-10). **Full screen** on Status opens a short dialog; **Start** shows the chosen boards on
this screen and asks the browser for its full screen. If the browser refuses, the boards fill its window and a note
for 10 s says to use the browser's own key (F11, or Ctrl+Cmd+F on a Mac; feedback farm-48, `fsNote`, an empty live region filled on a refusal so it is announced; full width under the corner below 600 px). Esc or **Exit full
screen** leaves it. There is no link that
opens a TV straight into it: start it on the TV with the button. Code: `app/web/full_screen.py` (box types, options,
limits, cleaning) and `app/web/static/js/fullscreen.js`.

- **A board** is a grid of **boxes**, 4 columns wide. A box is ¼, ½, ¾ or the full width, and Low, Medium or High.
  The boxes fill the board (feedback #48): boxes side by side with the same height share the whole row in proportion
  to their widths, and another empty place is taken by a box beside, above or below it that fits it (`packBoard`). A
  place between tall and low boxes that no single box fits stays empty; moving a box closes it.
  Under 768 px wide the boxes stand one over the other. The boards are stored in the app (`fullscreen.boards`) and
  shared by every screen. The default board, "Whole farm", has Farm figures, Clock and Printers.
- **Each screen chooses** in the dialog which boards it shows, in what order, and how many seconds each (20 by
  default, 5–3600). One board is a still picture. The choice is kept in the browser (`pf-fs`).
- **The corner** (a dot per board and Exit) fades after 3 s without the mouse and comes back on a move, a key or
  focus. A box it would cover gets room for it at its top.
- **The boxes**, grouped as in the editor. A box whose feature is off is not offered; one already on a board stays,
  hidden, until the feature is on again.
  - *Printers:* **Printers** (the whole farm, chosen rows or racks, or a filter by state, model, material, nozzle
    or project; all at once or one row or rack at a time; by rack, state or finish time; Fit, Small, Medium or
    Large), **One printer, large**, and **Camera** (one printer, or as many as fit, up to nine).
  - *Work:* **Attention**, **Starting soon** (within the hour), **Queue**, **Next free printer**, **Finishing soon**
    (and the plates to take off), **Latest events** (the last ten starts, finishes and failures).
  - *Projects* (while Projects is on): **Active projects**, in turn, and **One project**.
  - *Figures:* **Farm figures**, **Statistics** (today, this week or this month; while Statistics is on), **Failed
    today**, **Clock** (24 hours).
  - *Other:* **Floor map** (while Floor map is on) and **Message**: plain text, at most 280 characters, written only
    by an administrator and logged with the old and new text. Removing the box keeps the text; the last 10 are kept.
- **The tile in a Printers box** shows what can be read across a room: the name and state, the percent, the time
  left and the finish time, the job, the material and the error. Eight more fields can be switched on per box:
  temperatures, nozzle, Wi-Fi, camera picture, model picture, next job, the job's project and layer. A tile that
  shows both progress and an error has its lines closer together and the error on one line, cut with "…", so no line
  is cut in half; the printer's panel on Status has the whole text. The finish time is always whole, with the weekday,
  or the date from a week on, when it is not today; where the line is too short, the time left is shown in hours only, or not at all. **Fit** gives
  every tile the same shape and lets the racks flow side by side, choosing the column count that gives the largest
  text; the tiles are then stretched, at most to twice their own width and height, so they fill the box (`stretch`).
- **Editing** (**Edit boards**, operators and administrators; a viewer can only show boards): the boxes on the left,
  the board in the middle in the shape of this screen, as Full screen shows it (drag, or the arrow keys), and for the chosen box its width, height, **Edit…** and
  **Remove box**. **Edit…** (or a double-click) opens the box's options with a live preview; **Done** keeps them,
  **Cancel** or Esc drops them. Every change is saved at once and logged (`fs_boards_saved`).
- **Limits** (security review 2026-12-10): every value is checked against a fixed list or is a short token (1–40
  characters, no control characters or `< > " ' \``), at most 100 values per choice, the boards at most 256 KB
  ("Not saved: the boards are too large"), a request at most 1 MB (16 KB for a message). Stored boards over the
  limit are not read, and the default board is shown.
- **Load:** the tiles come from the live stream Status already has; the other boxes of a board share one request
  every 30 s (`GET /api/fullscreen/data`). Camera pictures: every 10 s for one camera, 30 s for several, at most 9
  in a Camera box and 12 in a Printers box, none while the page is hidden. Exit stops every timer.

**A new box type** is a `BoxType` in `BOXES` in `app/web/full_screen.py`, with `fs.box.<id>` and `fs.box.<id>.about`
in `en.json`, and a drawing registered as `window.pfFsPanels[<id>]` with `mount`, `update`, `data`, `resize` and
`unmount` (which must stop every timer and listener it started). The comment at the top of `full_screen.py` has the
details.

**Walls, pathways and doors on the map** (feedback #38, 1.0.18; option A of three, chosen by the operator 2026-12-10: lines and areas drawn in the app, not an uploaded floor plan or painted squares). Edit map has **+ Wall**, **+ Pathway** and **+ Door** beside **+ Text**. A tool stays chosen until its button is pressed again or Esc; the hint under the buttons says what it does and has a line of its own, so the map does not move when it changes. A wall is dragged from end to end or tapped at both ends (a phone), and is made straight when it is within about 11° of level or upright. A pathway is dragged from corner to corner and asks for a name (at most 40 characters, may be empty). A door is ten grid units wide (about a printer and a half) and goes onto a level or upright wall it is tapped near (three units, or about a fingertip on a small map), across the wall's line; elsewhere it lies flat. Without a tool, tapping a wall, pathway or door chooses it: it is drawn in the focus colour with its round handles (a wall's ends, a pathway's lower right corner, a door's far end), and the bar offers **Remove the wall** (pathway, door) and, for a door, **Turn the door 90°**; a tap on the open floor or Esc lets go of it. It is moved by dragging it and reshaped by dragging a handle. The handles and the band that catches a tap on a wall keep their size on the screen however small the map is drawn (`--inv`, 1 / the map's scale), larger on a touch screen. So do a rack's ↻ and a text label's × in Edit map: 24 px on the screen, 44 px on a touch screen (it was drawn at the map's scale, about 11 px on a phone, and its phone size in the touch block lost to the rule after it). On a computer each also has a small × (and ↻ for a door) on the map, which can be reached with the keyboard; a touch screen hides them, since the map is drawn too small there (quality review M1). At a limit the tool is put away and a message says the map holds at most that many. They are drawn as one SVG layer under the racks and labels, also in the Floor map box on full screen, in the theme's colours. `/api/floor` stores them beside `racks` and `labels`, in grid units (10 px): `walls` `[{x1, y1, x2, y2}]` (at most 300, none of no length), `areas` `[{x, y, w, h, text}]` (at most 50, none with no area) and `doors` `[{x, y, w, rot}]` (at most 100, `w` 2 to 40, `rot` 0 or 90), all inside the same frame of 0 to 400 as the racks. A map saved before 1.0.18 reads with empty lists. Only an administrator saves, with the CSRF token, and the save is logged with how many of each there are. A body over 256 KB is refused with 413 before it is read in full, and a body that is not a map (Infinity, a number too large, deep nesting) with 400.

**Views.** Tiles and Map are two views side by side before S, M, L and XL (`#views`); Map is no longer a size or a wall choice, and is shown only while the Floor map feature is on (`floor_map`). The sizes are hidden on the map. The browser keeps the view (`pf-view`) apart from the size (`pf-size`); a device that had chosen Map as a size keeps the map. The map grows until it reaches the window's width or height (at most four times), shrinks only to the width, and is at most 1:1 while it is edited, so a map taller than the window keeps its size and the page scrolls (feedback #44). In Full screen's Floor map box it is scaled up or down to fit the box (`floorScale` in `wall.js`).

## The model label and the last print

A short model label (`model_short` in `app/models.py`: the model name, with the long ones shortened, "C1L" for CORE One L; an unknown long name keeps its first word and number,
"Kobra2", and two models in the farm that would share a label get their remaining words too, "Kobra2 Pro" and
"Kobra2 Max", by `model_labels`) in place of the drawn icon on S, M and on Full screen, with the full model in its title. M does not write the model again under the name; L and XL write it out and have the model image in the image box. The state dot has the state's name as its title. A connected printer whose status is out of date says "last seen 14:02" (the 24-hour clock; yesterday and older as for a printer without a connection) with an explanation in the title, in place of "out of date", which read like out-of-date firmware. The note under the tiles is removed; Help says what "unknown" and the dimmed values mean.

The last print on an idle tile (L and XL; the operator chose this one of the proposals for the empty space): "Last: <job> · finished 14:02", "stopped …" or "failed …". `EventLog.last_print` keeps, per printer, how the last print ended (FINISHED, FAILED or STOPPED), when, and the job name seen while it ran (Prusa clears the name at the end). A new print clears it. After a restart the result and time come from the log, without the job name, unless a print started after that end. The line shows only while the printer is idle again: while it still says Finished or Stopped, its state line says so. It is left out when nothing is known.

The result strip (1.0.17, B1; the operator chose it of three proposals, and nothing of the 1.0.15 layout is taken away): while the printer still says Finished, Stopped or Failed, the tile's left edge has the result's colour (green finished, yellow stopped, red failed) and the state line says how it went: "Finished 14:02 · 3 h 12 min" (from the start of the print to its end, pauses included), "Stopped 10:40 · 41%" (how far it came). A stop or failure with a reason from the printer has it on a line under the job. The words always say it; the colour is extra. The edge goes when the door has cleared the plate or the printer is idle again, and a failure the app shows as an error keeps the error's red frame instead. `EventLog.last_print` keeps `took_s`, `progress`, `error` (the code and the printer's own words, if any) and `stopped` beside the result; after a restart they are unknown until the next print ends, and the line has only the state and time.

After Kvalitet's review (2026-12-10):
- **A stop on a Bambu is a stop.** Bambu reports a cancel as FAILED with `PRINT_ERROR_0300_400C` ("The task was canceled."). That code is never a reason, and a FAILED with only that code, or with no error, gets the yellow edge and "Stopped" in the words, also in "Last: … · stopped" later. After a restart the log does not know; a FAILED tile that `classify` calls idle has no real error, so it is a stop too.
- **The reason is looked up for the reader.** The log keeps the code, and `last_print_for_tile` in `tiles.py` makes the text when the tile is built: the printer's own words, else the text for the code in the reader's language and for the model (`hms.text`, an own text first), else "error 0700-8010".
- **The time taken counts from the start of the print**, also when the connection was lost in the middle: only a move from an ended or idle state starts a new print, and an end read again after a lost connection is the same end.
- The coloured edge is drawn over the tile (`::before`), so the content stays in line with the tiles beside it, and it fades with the content on a tile whose data is old. Where "Stopped 10:46 · 67%" does not fit on one line, "· 67%" moves whole to a second line.

## The tile layout (1.0.15)

The operator chose one layout per size on 2026-12-09, so every size reads in the same order: name and model; state; detail (the job and its progress, the error, or the last print). The nozzle and loaded filament (`kitLine`) stand on a line of their own under the name and state (`.t-kit`; operator 2026-12-11, after the bottom line of an M tile with a camera squeezed "0.6 · PETG" to "0.6 · F"). `tileHTML` in `wall.js` writes only what the size shows; `app.css` places it.

- **The bottom line** (`.t-bar`) lies over the foot of the tile, outside the tile's button: the Wi-Fi symbol to the left, 7 px from the stripe and from the bottom as the buttons are from the right and the bottom, and beside it a warning mark when the printer has a warning with no text of its own (clicks pass through to the tile); then the camera button (`tile-cam`, only for a printer with a camera, on M, L and XL, not while selecting) and the main button. It is in the same place on every tile. The buttons on the tiles are soft (operator 2026-12-11): 32 px, no border, a light fill, round; on touch each has a 44 px hit area (6 px round it, 12 px between buttons). Buttons elsewhere in the app keep their border.
- **S**: the short name (with "!" when it has an error or warning, no dot), the model label (`model_short`) as muted text in the top-right corner, then the bar and "38 %  27 min  19:12". Idle: "Idle" and "Last: <job>".
- **M**: the printer image (34 px) in the top-right corner, the full name and dot with the model under it, the job, the bar and "38 %  27 min  19:12  93/240". Idle: "Idle", then "Last: <job>".
- **L**: the header as on M; the plate picture (64 px) beside the job, the bar, the times and "layer 93/240"; the temperatures on one row (each nozzle, bed, chamber, "–" when the printer has none; the tile shows the value now, the target is in the title); the spools; and one muted line from the tile's `badges` (the large badges are gone): "In maintenance" (only when no print runs: during a print the line "Maintenance after this print" says it) and "Last contact: 6 min ago" only when they apply (the contact by the panel's rule: more than 120 seconds without the tile being stale), then the running hours with their label ("Running hours: 12 h since 10.12.2026", so it is not read as a time ago; operator 2026-12-11). Firmware and error codes are in the panel only (the codes also in the error text's title). About 300 px high.
- **XL**: L's content in two columns (the tile is at least 440 px wide): left the plate picture (80 px) with the job, and the spools; right the temperatures and the graph the panel has (`/api/printers/{id}/temps`, the app's memory, fetched at most every 25 seconds per tile; nothing is asked of the printer). The muted line (with the firmware) stands under the spools in the left column, where it may wrap (operator 2026-12-11; in the footer it was cut to "Firmwa"). No camera picture on the tile.
- **The material on every size** (operator 2026-12-11, in place of 1.0.17's B3): the kit line under the name has the nozzle, the colour dot and the material on S, M, L and XL; L and XL add the unit and the feeder ("0.4 mm · PETG · External spool") and keep the spool list (AMS) as a field of its own. Its title names nozzle, material and feeder.
- **The Wi-Fi symbol** (operator 2026-12-09) stands first on the bottom line, at the bottom left, on every size; on Full screen it is a field a Printers box can switch on. It fills one, two or three arcs for a weak, fair or strong signal (the badge's `level`: 1–3; 0 when unknown, all arcs dimmed), and is struck through in the error colour when the printer has no connection. Its words, "Connected · Wi-Fi strong (-55 dBm)", are in its title and its `aria-label`.
- **A warning on a tile that goes on** (printing, idle): the printer's warning or error as short yellow text on the detail line, on every size, cut to two lines like the error text, with the codes in its title; the progress stays and so does the "!" by the name. A warning with no text of its own on the tile (one said above the racks) is a 16 px mark beside the Wi-Fi symbol (`footWarn`); before a warning's text on S and M the mark is 16 px with its middle above the Wi-Fi symbol's. The panel names every warning in full, with its code, under the status (`.pd-warn`; operator 2026-12-11), while the printer goes on; a printer that needs attention keeps its list of causes.
- **M, option B** (#39, operator 2026-12-10; the other sizes follow one at a time): the rack is a plane of its own without a frame (`--rack-bg`), the tiles lie lighter on it (`--tile-bg`, `--tile-line`), and each tile has a 4 px left stripe and a chip before the model in its state's colour, in place of the dot (`chip` in `tileHTML`, `.st-chip`). The state line keeps only what follows the chip's word ("14:02 · 3 h 12 min") or goes. The result of a print that ended is in the stripe: finished violet (`--done`, so it is not read as printing), stopped yellow, failed red. An error has a red stripe, chip and "!", not a red frame. Disconnected, unknown and maintenance write the chip in the muted colour. The model's whole name is in its title when the chip leaves too little room. **S, option A** (operator 2026-12-10): the same rack plane, tile and stripe, without a chip (S has no model line); the dot goes, the state line says the word as before, and after a print it takes the stripe's colour, so "Finished 14:02" reads violet. The attention ring stays as on M. **Slate with a state tint** (feedback, operator 2026-12-10, "C + A" at 7 %, all sizes): the rack and tile tokens are slate blue (`--rack-bg`, `--tile-bg`, `--tile-line`), with the depth of option C kept (tile/rack about 1.4:1 or more); a printing, paused, finished, failed or blocked tile, or one showing a result, takes 7 % of its stripe's colour, and idle, disconnected, unknown and maintenance keep the plain tile. The chip's word starts under the name (the line moves out by the chip's padding), and its box is mixed from the tile's own tint, 8 % more of the state colour in light and 4 % in dark (`--chip-mix`), so it is no grey hole on the tint and its text holds 4.5:1 (operator 2026-12-11). **L, option B "calm content"** (operator 2026-12-10): the same rack plane, stripe and chip as M; the temperatures stand on one line of text ("Nozzle 250 °C  Bed 70 °C  Chamber –", no box round each), and the spools are colour dots with their material, the one in use bold and underlined, without frames, with "+1 AMS" or "External spool" to the right. A tile narrower than 220 px keeps the list (one temperature per line, the spools two by two). **XL, option A "L in two columns"** (operator 2026-12-10): L's stripe, chip and calm content in XL's two columns, with more on the tile: the temperature line is the graph's legend (a short stroke in each series' colour: the nozzle the graph draws, the bed, the chamber), and the graph's own legend is hidden on the tile; the graph has no box and no sentence before it has data; every AMS has a row of its own, "AMS 1", "AMS 2", in place of "+1 AMS"; under the graph the speed and chamber light (K9) and the fans (K7) as the printer reports them; the job's time line, "Started 15:52 · 52 min gone" (`started_ts`: when the app saw the print begin, `EventLog.started`; left out after a restart, and for a printer that was out of reach and comes back printing) or "Free for 2 h 10 min" on an idle printer (`since_ts`), counted locally between the updates; the firmware on the muted line when it is known. "Cancel print…" keeps its red words and its confirmation in a neutral frame.
- **A wrong model** (feedback 2026-12-11): a Bambu Lab printer names its model when the app connects (`get_version`, the `ota` module's product name). When it names a model we know and it is another than the registered one, the tile has the app's own warning "Registered as P1S, but the printer reports P2S. Change the model under Edit.", with no code; it is never gathered above the racks, blocks nothing and is not a cause of a pause. Since 2026-12-19 the printer also counts under Attention, in the group "Reports another model" with the same warning on its card, and in the menu's count; a printer in maintenance does not. The printer's edit page says the same under the model and offers the named model ("Use P2S"; Save stores it), and Test connection names the model.
  **The app corrects the model by itself** (operator 2026-12-19, `app/domain/model_fix.py`): every 5 s it changes the registered model to the one the printer names, as Save on Edit would, with a new connection, so the file check, start address, nozzle mapping, door and camera follow the new model. Only for a Bambu Lab model the app knows (in `app/models.py` `PROFILES`), not for a read-only model, a read-only printer or a printer in maintenance, and only when it is safe: the printer is connected and not printing, preparing or paused, and nothing is on its way to it (an open send to it, a transfer, or a start not yet confirmed). A job that only waits in the start queue does not hold the change back, since its file is checked against the printer's model again at every queue round: a file sliced for the old model then leaves the start queue at once, with the reason ([queue-and-start.md](queue-and-start.md)). The change holds the printer's start lock and the send lock, so no start or send runs in the middle of it, and the printer takes no new transfer until the new connection is there ("The app is changing the printer's model; try again in a moment."; a multi-start's transfer then follows when the change is done, also after a restart of the app, without confirming the plate, and is skipped with the reason on the job when the file does not fit the new model); if the new connection cannot be made, the stored model goes back and nothing is logged; the new connection gives no "offline" notification. Until the change is made, the warning says "The app changes it when the printer is free." and the edit page says the app sets the model by itself; where the app never changes it (maintenance, a read-only printer or model), the warning still points to Edit. The change is in the audit log (`printer_model_corrected`, by `system`, "P1S -> P2S") and the printer's log ("Model changed from P1S to P2S, as the printer reports"), and the printer's panel shows the same line for a day, on a line of its own under the notes. Test connection waits up to 3 s after the first status for the printer's answer to `get_version` (never past its 15 s limit, and it sends nothing more); when none comes it says that the printer did not say which model it is. PrusaLink does not name the model, so Prusa printers are not checked.
- **A warning many printers share** (#39, 1.0.18): a warning with the same code on five printers or more (`SHARED_MIN` in `wall.js`, printers without contact not counted) is said once above the racks, "30 printers: warning: probably the camera (0500-0600-0002-0070)", with the whole text in its title. On those tiles the line keeps a yellow warning mark in its place and any other warning the printer has; the title and the screen-reader label still name every warning. An error is never gathered.
- **The codes in the panel** (operator 2026-12-11): each error or warning has its text, then on a muted line the code, "Reported since 10.12 07:16" (the newest time the event log saw the code appear on the printer; left out when the code was already there at the app's first reading after a start and the log has no earlier line), "also on 3 other printers", and whose text it is: "Text from this app, not from Bambu" for the app's own or an administrator's text, or where to write one when Bambu has none.
- **Notes, not faults** (`APP_NOTES` in `app/hms.py`): a code the app knows is no fault is left out of the tile's errors and warnings, and is shown only in the panel, calmly, under "Notes from the printer", with the app's text. The first is HMS 0500-0600-0002-0070: a P2S on firmware 01.02.00.00 sets it at start-up when LAN-only liveview is off and keeps it until the next restart, also after liveview is turned on (test on the farm 2026-12-11). Whether liveview is off now is read from `ipcam.rtsp_url` (the camera box says so), not from this code. A note does not count as an error for Resume: a pause with only a note needs no confirmation (operator 2026-12-11).
- **Bambu's own jobs** (#39): the calibration a Bambu runs after setup reports the file name `new_machine_auto_cali_for_user`; the tile and "Last:" say "Calibration" (`job_title` in `tiles.py`), and the title keeps the printer's own name.
- **The bottom line** lets clicks through to the tile (a click there opens the panel), but the parts with a title (the Wi-Fi symbol, the warning mark) answer the pointer. Without a plate picture (idle without a last job, an error, a picture the archive has pruned) there is no box: the job or state text takes the full width (operator 2026-12-09, option A). When the loaded filament is unknown the spools line says "Filament unknown".
- **The error** stands on the tile itself: "Paused: <text>" (the state, then the error's text, or `error 0300-8000` when the app has none), cut to two lines on S and three on the others, with the whole text and the codes in its title and in the panel. It replaces the progress. A pause with a cause the printer reports is shown the same way. The button is **Details**.
- **Paused by a person:** the dot and the bar in the pause colour, the progress kept, and "Paused" where the end time would be.
- **Spools** (L and XL): the trays carry `unit` and `slot` (`ams:5` is AMS 2, slot 2). The tile shows the four slots of the AMS in use (or the first), each with its colour and material, the one in use framed and named in its title, "–" for an empty slot (every slot the printer reports is kept, an empty one with no type), and "+1 AMS" for the others. Without an AMS, or when the external spool is in use, one slot and "External spool".
- **Narrow tiles** (phone review 2026-12-09: on a phone a rack with two places per level gives tiles of about 160 px): the name is always one line with "…" and the whole name in its title. Each tile is a size container, so a tile narrower than 220 px puts the bottom line on a row of its own above the buttons, keeps the buttons inside the tile, and on L and XL shows a 32 px plate picture beside the job name, the bar and numbers across the tile, the temperatures as a short list and the spools two by two; XL's columns stack below 420 px. An XL tile under 400 px wide (a phone) with Cancel print … puts it on a row of its own under Pause or Resume, in every language, so the bottom line keeps its Wi-Fi symbol and warning (in Ukrainian the two buttons beside the camera left it 33 px of the 46 it needs). This follows the tile's own width, not the screen's, so it also holds for a rack whose levels keep many columns. S is only as tall as its lines.
- **The picture:** the plate image from the archive or from the printer (`app/thumbs.py`); on an idle printer the last job's picture, when the app still has it (`last_thumb`: the archive's, or the one seen while that job ran, kept in memory). Otherwise a box.

## A colour per rack or row (optional)

Feedback #34, 1.0.14. The setting `wall.group_colour` (`RackRepo.colour_mode`): `off` (the default), `rack` or `row`; `row` counts as off while rows are switched off. Set under **Colours** in the top bar of **Settings › Racks** (a `details.pop` beside "+ New row" and "+ New rack"; `POST /admin/racks-colour`, administrators, comes back to `#colour`, which opens it again), carried by the setup file like the other settings, and sent to the wall as `colour` in `/api/wall` and the event stream. The wall gives each rack, or each row, one of six colours in order (`--grp-1` … `--grp-6`: teal, rose, clay brown, olive, steel, plum, with lighter versions in the dark theme), chosen to keep clear of the state colours; they repeat after the sixth. The colour marks the rack's edge and a square by its name on Status, Full screen and the map, never a tile, and the name always stands beside it. Printers without a rack, and racks in no row, get none.

## Own colours (Custom theme)

Operator 2026-12-11, after a proposal and a round of research. **Settings › General**, under This device, has a fourth theme, **Custom**. The person chooses four colours (background `--bg`, surroundings `--panel`, tile surface `--tile-bg`, accent `--accent`), and under **Advanced** may also choose the rack plane, edges, muted text and the five state colours (printing, paused, error, finished, idle). Six ready palettes: Slate and Night (the app's own light and dark), Sand, Navy, one for colour vision deficiency (blue and orange in place of green and red) and Calm grey (grey surfaces, little colour on what runs as it should, as in control rooms).

`app/domain/palette.py` works out every other colour token (`VAR_NAMES`) from the choice, in OKLCH: a colour that has to change only changes its lightness, so a chosen green stays green.

- Text is black or light by the tile surface. A surface too close to the text is moved away from it (the tile far enough for 7:1 on a TV).
- Muted text, the accent and each state colour reach 4.5:1 (WCAG 2 AA) against every surface they stand on: panel, tile, the state's tint and the state chip. On a dark base they also reach APCA Lc 60, because WCAG 2 overstates the contrast of dark colours.
- Field edges reach 3:1, and muted text on a TV (`--muted-wall`) 7:1.
- A screen that asks for more contrast (`prefers-contrast: more`) gets surfaces, muted text and edges worked out for 7:1 and 4.5:1 (`more`).
- Off, attention, thumbnails, the rack's text, hover and focus follow. Rack colours, chart series and the game keep the light or dark set of the base.
- Chosen colours that had to be moved are named under the pickers.
- Two state colours are named as alike when their OKLab distance, in normal vision or simulated protan, deutan or tritan (Machado 2009), is below 0.08 (normal) or 0.04 (simulated) and under 80 % of the same pair in the app's own colours. The app's own paused and error are already close for deuteranopes, and a choice is not warned about for being as good as the standard. The choice is still saved, and the tiles say the state in words.

Where it applies: the choice is kept in the browser (`pf-theme` `custom`, `pf-palette`, `pf-palette-choice`), like the other themes. An administrator's **Use for the whole farm** stores the choice as `ui.palette` (`POST /settings/appearance`, JSON with the CSRF token; `choice: null` removes it; logged as `farm_palette`). Every page then carries the farm's palette on `<html data-palette>`, and a screen that never chose a theme (a TV, a new browser) uses it. A device that chose System, Light or Dark keeps its choice.

`theme.js` sets the colours as custom properties through the CSSOM, before the page is drawn. The page's content policy refuses style attributes and `<style>`, and allows this. It takes only names of the form `--name`, and only values of the forms `derive()` produces: a colour `#rrggbb`, a share such as `8%`, `none`, or the tile's shadow. A value changed in the browser's storage, such as `url(…)`, is not set. **Try on the wall** stores the palette for one page (`sessionStorage`) and opens Status with a line at the top, **Keep** and **Cancel**. Cancel, reloading or leaving the page puts back the colours the device had. The live preview asks `POST /appearance/derive` (anyone signed in; changes nothing). Labels to print (`stock_labels.html`) keep the standard colours.

## Confirmations and follow-up

- Pause and Resume without an error need no confirmation. Resume after a pause with an error shows the cause first.
- Cancel shows printer, job and progress. "Keep printing" has focus, and the destructive button is filled red. All confirmations in the app use the same dialog (`window.pfConfirm`).
- "Sent" is not "done". The tile shows "Pause sent …" until the status shows the new state. After 30 s without effect it says "The printer has not confirmed yet". The app keeps watching for 5 more minutes and never sends the command again by itself.
- One command waits at a time, but Cancel waits for nothing else (D1, 1.0.17). A light or speed change waits on its own: it is told in the panel ("Switching the light …"), the card keeps its Pause or Resume, and Pause, Resume and Cancel stay where they are; only the next light or speed change waits for it. While a pause or resume waits for the printer, Cancel is still offered; a cancel the printer refuses leaves the pause or resume waiting as before. A cancel already sent is not offered again until the printer shows it or the app gives up.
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

"Select" on the wall (operators) gives checkboxes per tile and per rack. Since 1.0.16 (feedback 2026-12-09, item 5; the operator ticked printers and saw no actions in the bar at the bottom of the screen) the filter row becomes the action bar while selecting, like a mail program's: it sits where the row was and stays at the top while the page scrolls (`.selbar`, sticky; `body[data-selecting] .tools` is hidden). It has the count, **All shown** (ticks the printers the search and filters show; when all are ticked the same button says **None** and clears), every action with how many of the selected it applies to, and **Done**. An action that applies to none is greyed (`aria-disabled`), stays reachable, and gives its reason (`wall.sel_why.*`) in its title, to a screen reader, and as a message when tapped. The actions are Pause, Resume (without confirmation), Set to maintenance and back, Release (with the queue), and Accepted and Rejected (with Projects). On a phone the count, All shown and Done take the first line and the actions a row that scrolls sideways. `POST /api/printers/bulk` checks each printer on the server, pauses at most eight at a time, reports done, skipped and failed, and writes the audit log. Cancel is never a bulk action.

## Nozzle and material on every tile

Every tile size has one short line under the name and state with the nozzle diameter and the loaded
material, "0.4 · PETG" with the colour dot (operator 2026-12-09, #29/#30). The number uses the language's decimal
mark. With an AMS it shows the tray in use; with no tray in use it says "AMS", or "2 AMS" with two units, and on L
and XL what is loaded ("AMS: PLA, PETG"). A Bambu without AMS that has no tray in use (common when idle) shows its
one loaded spool. A printer with two nozzles of different sizes (H2D, H2C) shows both, "0.4/0.6"; the size per
nozzle is read from the nozzle each extruder holds (from a recording; not seen on a printer as of 2026-12-22). A part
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

- The file image on the left (72 px on L, 112 px on XL), also for prints started outside the app: Bambu reads the plate image from the 3mf over FTPS (REST + RETR), Prusa uses `refs.thumbnail`. Fetched once per job into `data/job-thumbs/`. For Bambu the same read gives the objects on the plate, for Statistics ([statistics.md](statistics.md)).
- Print stage from Bambu `stg_cur` ("Heating bed"; unknown numbers as "Stage n"), layer "80 / 240", finish time ("finished 23:05", "tomorrow 00:57", always 24 h).
- Separate fields for nozzle(s), bed and chamber, with a 30-minute graph in the panel (kept in memory only).
- Print hours counted by the app, with a start value on the printer's settings page. Firmware and error codes are in the panel.
- In the panel: fans (Bambu in percent, Prusa in rpm), all feeders with colour, type and Bambu K value, and "Files on the printer" (Bambu FTPS `LIST`, Prusa `/api/v1/files/usb/`). "Print" from that list fetches the file to the archive and starts the normal way.

## The live stream, and a farm of 1000 printers (1.0.16)

Performance review 2026-12-09: with 1000 simulated printers every page took 30–50 s in 1.0.15, and the app used a
whole processor core with no one looking. What the app does now:

- **Each tile is built once per language** and shared (`app/web/tilehub.py`). The hub follows the status stream
  and, once a second, builds the tiles of the printers that changed, for each language in use (the open browsers'
  languages, the notification targets' languages and the default language). Every open browser, the notifications
  and the number on **Attention** in the menu use those tiles; none builds its own. Every 2 s the hub looks, in
  memory, at what can change a tile without a status message (a hold in the background queue, maintenance, an
  unconfirmed start, the queue's next start, the door's undo, a job waiting for Start) and builds the tiles where
  that changed, so the Attention count is at most about 2 s old. Every 60 s it builds the whole picture again, for
  anything else.
- **One printer cannot stop it.** A tile that cannot be built keeps its last picture and is logged (once a minute
  per printer); a round that fails is logged, every open browser gets a new picture, and the next one goes on; and if the hub stops all the same, it is
  started again after a second.
- **The stream sends only what changed.** After the first picture, `/events` sends `update` with `patches`: per
  printer its id, the fields that changed, and `_del` for fields that went away. The display texts `d` and the
  temperatures `temps` come as patches of their own (only the texts, or the list entries by place, that changed,
  and `_len` when the list's length changed), named in `_dm`. While a printer is connected, its last contact
  (`seen_ts`) makes no patch, as it changes with every status message and the tile shows it only without a
  connection; it is sent whenever the connection changes, and while there is none; the age is sent with any other change, and on its own once a minute. The text of each round is made
  once per language and sent to every browser with that language. A browser that falls more than 30 rounds behind
  gets a new picture instead. `/events?only=attention` sends only `id`, `attention` and `attention_text`, which is
  all the Attention page reads.
- **The Attention page changes in place** (operator 2026-12-21). When the list on the stream changes, the page
  waits until it has been still for about 2 s, so a code that comes and goes gives one update, then fetches
  `/attention` and puts its parts marked `data-attn-swap` (the heading and the lists) in place of the old ones,
  with the scroll position kept and the count in the menu updated; there is no reload. The waiting plates keep
  their own live update (`projects.js`); when plates appear or go, the page is loaded whole. As before, nothing
  changes while focus is in the list, a confirmation is open or a form is being sent: then a button "The list has
  changed – refresh" is shown. Each group's fold (open or folded) is kept in the cookie `pf-attn-fold`
  (`attn.off:c/app:o`, only the page's own keys, path `/attention`), which the server reads, so the page is drawn
  with the groups as the person left them and none opens and closes after loading. A group seen for the first
  time keeps the page's default; after that only a person changes it. Without scripts the page is the same list,
  drawn fresh on each load.
- **No long pauses for the event loop.** A full picture (`/api/wall`, `/api/printers`, the Attention page, a new
  stream) is built in slices of 50 tiles with a pause in between, so other pages and static files are answered in
  the meantime.
- **Pages read the kept tiles.** `/api/wall` is the hub's picture text (the same a new stream gets),
  `/api/printers` adds each printer's fields to the kept tiles, and `/attention` builds afresh only the printers
  the hub has with attention. What the stream has published and the hub has not built yet is built first, so a
  page asked for right after an action shows it. Without the hub running (an app used without its start-up), they
  are built fresh as before.
- **No more work than needed per status message.** The hub is told only the printer's id and builds its view
  once; the event log and the statistics read a short view (state, errors, job, connection) every 2 s instead of
  all 30 fields of every printer; and a new tile is compared with the kept one in the same pass that makes the
  patch.
- **The tile carries what is read.** Since 1.0.16 `d` has no `nozzle_temp`, `bed_temp` (they are in `temps`),
  `errors` (in `errors`) or `class_label`, and `badges` has only `conn`, `wifi`, `maint` and `hours`, which the
  tile's bottom line reads.
- **One database read per picture, not per tile.** What every tile asks (the job on its way to start, the app's
  started job, the job waiting for Start, whether Projects is on) is read for all printers at once and kept until
  the next write to the database (`PerWrite` in `app/db.py`). The job's picture is found by the marker column
  `jobs.name_marker` (migration 50, filled for old jobs at start-up), and a marker with no job is remembered.
- **The wall in the browser** keeps a map from printer to tile, draws only the tiles in view (a tile out of view is
  drawn when it comes into view; before printing, on Ctrl/Cmd+F and when the browser is idle, at most every 30 s, the
  tiles out of view are brought up to date too, for Find, printing and a screen reader), and works out the layout and the counts again only when a field they read has
  changed. The XL graphs are fetched for the tiles in view, up to 100 printers in one request (`/api/temps?ids=`).
- **Static files** are named with a version from their content (`/static/js/wall.js?v=…`) and kept by the browser,
  and by a proxy in front such as Cloudflare, for a year; a new version has a new address. Only an answer with the
  file's current version and status 200 is kept so: an old version's address (a page from before an update) and a
  refusal or "not found" are not. They, `/api/wall`,
  `/api/printers` and `/api/temps` are compressed (gzip, level 6: on a Raspberry Pi 5 half the time of level 9 for
  about 9 % more bytes). HTML pages are not, as they carry the form token.
- **Fewer long collections.** After start-up the app moves what start-up made out of Python's garbage collection
  (`gc.freeze()`, once per process), so a full collection walks only what came later: its longest pause went from
  18–35 ms to about 3 ms with 1000 printers on a Mac.
- Smaller: the model labels are read from the printer list only when it changes, the printer pictures are looked up
  at most every 30 s, one TLS setup is shared by every Bambu connection, and the firmware is stored when it changes
  (and every 5 minutes as "last seen") instead of on every status message.

Measured with `scripts/loadtest.py --fleet config/demo-fleet.json --printers 1056 --history 20000 --clients 3`
(simulated printers in the process, on a Mac; the fleet file is repeated with unique ids and written to `data/`):

| | Before (1.0.15) | After the review | After the improvements (median of 3) |
|---|---|---|---|
| `/` | 30 803 ms | 12 ms | 12 ms |
| `/attention` | 48 588 ms | 72 ms | 30 ms |
| `/api/wall` | 30 384 ms | 97 ms | 15 ms |
| `/api/printers` | 27 927 ms | 91 ms | 60 ms |
| CPU at rest | 89.7 % | 8.9 % | 5.7 % |
| Longest block of the event loop at rest | 17 121 ms | 57 ms | 13 ms |
| CPU with three open walls | 99.7 % | 9.2 % | 6.7 % |
| Longest block of the event loop with three open walls | – | – | 40 ms |
| Live stream to a wall | nothing arrived | patches once a second, after one full picture | 184 kB/s (239 kB/s before the improvements) |
| Status updates handled | 18/s | 619/s | about 700/s |

"After the improvements" are the follow-up items of the quality review on top of the first round. The load test counts the
block of its own page requests apart (`pages_event_loop_max_block_ms`). Since 2026-12-18 that is the block of one
request; before, the three calls of a page came in a row without a pause and counted as one block, about three times
as long. Each page also has the time of its first (cold) call (`first_ms`).

### A Raspberry Pi 5

Measured 2026-12-20 on a Raspberry Pi 5 (4 cores, 16 GB, SD card, Debian 13) with the same command (`--clients 5`,
`--seconds 20`), in a container from an image of 1.0.22 with gzip level 6 and the start-up freeze added for the run; median of 3 runs:

| Printers | `/` | `/attention` | `/api/wall` | `/api/printers` | Longest block: pages / five open walls / at rest | CPU at rest | Memory |
|---|---|---|---|---|---|---|---|
| 800 | 5 ms | 31 ms | 25 ms | 117 ms | 130 / 245 / 33 ms | 10 % | 115 MB |
| 1000 | 5 ms | 34 ms | 30 ms | 185 ms | 166 / 298 / 31 ms | 12 % | 122 MB |
| 1200 | 5 ms | 38 ms | 88 ms | 184 ms | 213 / 321 / 42 ms | 16 % | 141 MB |

The limit that is reached first is the event loop's longest block with five walls open (250 ms): at about 800 printers.
The pages and the CPU hold up to 1200. So a Pi 5 carries about 800 printers; about 600 leaves room for what the
simulation does not have (a TLS connection per printer, the database on the card). An SD card makes every write to the
database wait for the card (about 2.5 ms each, up to 27 ms); an SSD does not. Not measured: real printers, a Pi 4, a
Pi with less memory (the app used under 150 MB).

## Verified

- Simulated: the nozzle and material line and the Status filter by material and nozzle (`tests/test_tile_kit.py`).
- Simulated: actions per state, control with receipt, rejection, no answer and no effect, CANCELLED after FAILED, the PrusaLink job id check, bulk actions (`tests/test_control.py`, `tests/test_cards_k7_k12.py`).
- Simulated: pages from the kept tiles, the short view, no view per status message, the patches of `temps` and `d` merged by wall.js's own code (run in JavaScriptCore), the trimmed tile (`tests/test_perf_1000.py`); the merge also checked live in the browser (L tiles against `/api/wall`).
- Simulated: the live stream and the tiles at 1000 printers: each view built about once per picture, one build of a tile for every stream, patches with only the changed fields, the Attention stream, one database read per picture, the job picture by its marker column, versioned and compressed static files, the batched graphs (`tests/test_tile_scaling.py`, `tests/test_perf_1000.py`); timings with `scripts/loadtest.py`. Not measured on the real printers or on a TV-class screen.
- Simulated: Full screen's boards, the box editor and every box type in a browser against the simulator, at desktop, TV and phone width, as an operator and a viewer; a board with Printers, Camera and Statistics at 1000 printers; the timers stop on Exit (`tests/test_full_screen.py`). Not tried on a real TV.
- Verified on printer: pause, resume and cancel on P2S and CORE One (2026-11-24); pause and resume on selected printers (observed in use); "To maintenance" with a running print (B21). Both are in [checklist.md](../operations/checklist.md).
- Open: print stage numbers, the file image for outside prints, AMS K values ([roadmap.md](../roadmap.md)).
