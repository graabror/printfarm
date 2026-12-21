# Statistics and read access for Claude

Statistics is a feature under Settings › Features ([user guide](../../app/web/help/user-guide.md#features-you-can-switch-off)), off in a new installation; one from before 1.0.16 keeps it on (operator 2026-12-09). While it is off nothing is collected: no print is recorded, and a print that started while it was off is not counted when it ends. Switching it off deletes every statistic, after a question that says how many prints go; this is the one exception to "off means hidden". Switched on again, it counts from then: nothing is rebuilt from the log, and utilisation is read from the log only after that moment (`stats.purged_at`).

## Statistics

Approved by the operator 2026-11-30: a page "Statistics" in the menu. The period picker is from 2026-12-09.

## The period

- **Buttons:** Today, 7 days (the default), 30 days, This month, and **Custom…** (the operator chose this order
  2026-12-09, after a look at what Google Analytics, Shopify and Stripe offer: rolling "last N days" first). 7 and 30
  days are rolling and include today; This month runs from the 1st to now. Each button says what it counts when the
  pointer rests on it, and the sentence under the buttons gives the dates. The calendar week, Monday to now, is
  "This week" under **Custom…**, where "Last N days" starts at 7.
- **Custom…** opens a panel: on the left Today, Yesterday, This week, Last week, This month, Last month, This year and
  "Last N days" with N typed in (1–3660); on the right two date fields (the browser's own date input) and a calendar.
  In the calendar the first choice is the first day and the second the last; the date fields follow, and typing a
  date moves the calendar. Weeks start on Monday, day and month names follow the page's language, and days after
  today cannot be chosen. Keys: the arrows move a day or a week, Page Up and Page Down a month, Home and End to the
  start and end of the week, Enter or Space chooses, Escape closes the panel and returns to **Custom…**. Without
  scripts the links and the two date fields still work; only the calendar is missing.
- **The days kept** (1.0.17, B4; operator 2026-12-10): the line "Statistics are kept for 90 days" (the number from
  Settings › Statistics, with a link there for administrators) is in the **Custom…** panel, under the dates, no longer
  under the last table. The date fields and the calendar start at the first day kept, the first whole one: the nightly clean-up counts the days back from its own hour, so the day before has lost its first hours, and a period that begins on it gets the note. A Custom panel opened on a longer period is filled from the first day kept, so it can be sent as it is. When the period, or what it is
  compared with, begins before that day, a yellow note above the figures says so; otherwise nothing is shown.
- **‹ ›** beside the period step to the period before or after of the same kind: a day, a week (Monday to Sunday),
  a month or a year steps by one; any other run of N days steps N days. **›** is dimmed when the next period has not
  begun.
- **A period is whole days in the viewer's time zone.** The browser sends its time zone in the cookie `pf_tz`
  (the zone's name, nothing else); without it the machine's time zone counts. A period that includes today counts up
  to now, and a run of days that reaches past today stops at today.
- **The address holds the period**, so it can be bookmarked and shared: `?p=today`, `yesterday`, `week`, `lastweek`,
  `month`, `lastmonth`, `year`, `30d` (any `Nd`), `?last=N`, or `?from=2026-12-07&to=2026-12-09`. The links from before
  1.0.16 still work: `?p=7d` and `?p=30d` are the last 7 and 30 days (today included), and `?p=24h` is the last 24
  hours counted in hours, compared with the 24 hours before, without arrows.
- **Compared with the period before (B5, 2026-12-10):** the sentence above the figures says what is compared: "Mon 7
  Dec – Wed 9 Dec (3 days) · the figures and the graph below are compared with the week before (Mon 30 Nov – Wed 2
  Dec)". Under each of the four numbers, "Week before: 40 (+5)" says what it was and the change (percentage points
  for the success rate and utilisation), green when it is better and red when it is worse (fewer cancelled is
  better). When the period before has no prints, the prints figure says "Week before: no prints" and the success
  rate and cancelled say nothing. The tables below the graph are not compared. A period that has not ended is
  compared with the same stretch of the one before, up to the same time of day, so a week that has just begun is
  not compared with a whole week. A whole month is compared with the whole month before, whatever their lengths.
  Until 1.0.16 each number said "+5 from 40" and the sentence said only "compared with the week before".
- **The graph (B5, 2026-12-10):** under the four numbers, the prints of the period as blue bars, the failed ones as a
  red top, and the period before as a grey bar beside each: the first day beside the first day (Monday beside
  Monday). One bar per hour for one day or the last 24 hours (in whole hours of the clock: 25 bars, the first and the last cut at the period's start and at now), per day up to 31 days, per week (from the first day)
  up to 183 days, and per calendar month beyond. The days of a period that have not come yet show only the grey
  bar, and the grey bars are whole days, hours or weeks (the four numbers stop at the same time of day). A month
  longer than the one before has no grey bar on its last day. Each bar's tooltip gives the numbers, and a table
  hidden on screen gives them to a screen reader. The bars are counted in one query: the spans joined to the time
  index `prints_ended`.

- **Content:** key figures (prints, success rate, utilisation, cancelled, objects printed), per model, problem printers, error types, utilisation per printer, and per file.
- **Objects (operator 2026-12-21):** a print the app sent carries the marker `pf` + 8 hex in its name on the printer; the marker finds the job (`jobs.name_marker`) and its file, and the file gives the objects on the plate (`app/files/settings.py`, as for parts per plate in projects). Bambu `.gcode.3mf`: the `<object>` elements of the plate in `Metadata/slice_info.config`, without those the slicer marked skipped. Prusa `.bgcode` and PrusaSlicer `.gcode`: `objects_info`. OrcaSlicer `.gcode` for Prusa printers: the `M486 A` table at the start. Each copy on the plate is an object of its own. The count is stored in `prints.objects` when the print ends (migration 55), read once per file on a worker thread, never on the event loop; a Bambu file's project settings are not read for it. A print whose file does not say has none: it is not counted, and the page says nothing about it.
  - **Bambu prints started outside the app** (Bambu Studio, the printer's screen): the app already reads the plate image from the 3MF on the printer's storage, read-only over FTPS (`app/thumbs.py`, `ftps.fetch_plate`). The same pass reads `Metadata/slice_info.config` and counts the `<object>` elements of the plate the printer reports (`plate_idx`), so the print ends with that count. It is never a read of its own: with REST only when `slice_info.config` lies in the pieces already read for the table of contents (Bambu Studio and OrcaSlicer write it last, a few KB before the end); a printer without REST (P1S) has the whole file read for the image already. The count is kept beside the image (`data/job-thumbs/<key>.objects`, the key made from printer, job name, file and plate), so it survives a restart, and a print gets only the count of the file and plate its printer shows: plate 2 of the same project never gets plate 1's. A `slice_info.config` that cannot be read gives no count and the image is kept. The image is fetched when a tile is built, so a print nobody's tile showed has no count. Prusa printers give no file metadata for the running job, and objects skipped at the printer during the print (Bambu `s_obj`) are not subtracted.
  - **Objects printed** is a key figure beside the other four: the objects in finished prints, and under it the objects **lost** in failed and cancelled prints, with the period before as for the others. It is there only when a print in the period or the one before has a count. **By model** and **By file** then get an **Objects** column (finished prints), blank where nothing is known.
  - Prints kept from before 1.0.26 get their count once, where the job's file is still on disk. The fill is a task of its own beside the printers' updates, which start at once: steps of at most 0.5 s on a worker thread with a pause between. The last print it looked at is kept (`stats.objects_fill_from`), so a restart goes on from there; `stats.objects_filled` marks it done. Prints rebuilt from the event log have no job name and stay without.
- **All prints count**, also those started from the screen, Bambu Studio or Bambuddy; the app sees them in the status changes. Each print is stored with its job name in `prints` (migration 29). Prints before 2026-11-30 were rebuilt once from the event log, without job names.
- **Outcome:** a print starts at PRINTING, PREPARING or PAUSED and ends at FINISHED, FAILED, STOPPED or IDLE. FINISHED is finished; an error code with severity "error" is FAILED; a stop without an error code is CANCELLED. Bambu's leftover code `0300_400C` is not an error. A print without contact stays open until the printer reports again.
- **Success rate** = finished / (finished + failed). Cancelled is its own number. **Failures per 100 h** = failed prints / printing hours × 100, shown from one printing hour.
- **Utilisation** from the event log, each period in one category: printing, error or pause, idle (connected), no contact. Time before the first known state does not count. Only the chosen period is read from the log; what each printer was doing when the period began is looked up once per printer.
- **Utilisation per printer** is a bar in four colours, explained by the legend under the table. Pointing at a bar shows its breakdown as a tooltip ("Printing 62 %, Idle 38 %"); a tap, or Enter on the focused bar, shows the same line under the bar, and a second tap hides it (operator 2026-12-21). Parts that are 0 % are left out, in the order of the bar; a screen reader reads the same text.
- **Error types** are all codes with severity "error" in the period, with the same text as on the tiles, in
  categories (operator 2026-12-21; `app/domain/error_categories.py`). Each category is a fold with its total count
  and number of printers; inside, the codes by count. The fault categories come first, sorted by count: Filament and
  feeding, AMS, Extruder and nozzle, Print quality, Motion, Temperature and fans, Camera and AI, Plate, door and
  pauses, Mainboard, storage and network, Other. An empty category is not shown. Last, folded, comes **Routine:
  loading and changing filament (not faults)**: the prompts a printer gives at every filament change ("Please observe
  the nozzle…", "Please feed filament into the PTFE tube…", "Please pull out the filament…", "Insert the filament
  until…") and a spool that ran out (`07FF_8011`, an AMS slot that ran out, PrusaLink's "Filament runout"), unless
  the text also says something went wrong ("…ran out, and purging the old filament went abnormally" is an AMS fault).
  A run-out is counted as routine also in the middle of a print: it is the end of a spool, the printer waits for the
  next one, and nothing is broken. The faults stay open at first; each fold is then remembered on the device (the
  cookie `pf-stats-fold`, read by the server so nothing opens or closes after loading).
- **How a code finds its category:** no list of codes is kept and nothing is fetched. Our own word rules are tried on
  the English text, the first that matches wins (the imported Bambu text in English, whatever the page's language;
  for PrusaLink and the simulator the message, which also keeps their errors apart in rows of their own). A code from
  an AMS unit (module `07`, `12` AMS lite, `18` AMS-HT, `2A` AMS 3H, but not `07F_`, `12F_`, `18F_`) is AMS whatever filament words it
  uses, unless it is routine or about print quality; `07F_`, `12F_` and `18F_` are the spool holder. With no text, the module in the
  code alone decides: AMS modules AMS, the spool holder Filament and feeding, `0C` Camera and AI, `05` Mainboard, `08` and `1A`
  Extruder and nozzle. Then what the codes next to it are about (the same guess as the "probably the camera" hint on
  the tiles), and last Other. Checked against every English text in Bambu Studio's hms files (2026-12-21): about 1 in
  200 lands in Other (laser and cutting modules, fire extinguisher, codes without text).
- **The categories are more exact with Bambu's texts imported** (the page Bambu error codes, `/admin/hms`). Without them (a new
  installation) only the code is there: the routine prompts are still known by their codes (spool holder print errors, `07F_`, `12F_` and `18F_`:
  `8003`, `8006`, `8007`, `8011`, `801A`, `8030`, `C003`, `C006`, `C008`, `C009`, `C00A`, and an AMS's `8011` and
  `801A`), spaghetti (`0300_8003`) is Print quality, a foreign object detect timeout (`0300_8046`) Camera and AI, and the rest goes by module, so a motion controller code (`0300`)
  without text lands in Other.
- **Long lists:** a category shows its 15 most frequent codes, then one line "More codes: N" with their count and
  printers. PrusaLink and simulator messages that differ only in their numbers ("Nozzle temperature 231.5…") are one
  row, shown with the latest message.
- **Settings › Statistics** (`/settings/statistics`, administrators, only while the feature is on): **Keep for N days** (90 by default, 7–365); older prints are deleted every night after the backup (03:30). **Show what would be deleted** takes a number of days, says how many prints ended before that time, and deletes them only after **Delete N prints**; it is logged. There is no "Delete all" (removed 2026-12-09): switching the feature off does that.
- **Deleting and counting** (nightly pruning, "Delete older", switching off) run on a worker thread, 5000 prints at a time with a pause between, so a large table does not hold up the other pages; all prints are counted only on the question before switching off.
- **Large farms:** the page counts in the database and reads on connections of its own, as the Log page does, so building it does not hold up the Status page or the printers' updates.
- **Any range (2026-12-09):** every query is bounded on both sides by an indexed time (`prints.ended_at`, `event_log.at`), so a range reads only its own rows. The queries on `prints` are pinned to `prints_ended`: on a large table SQLite otherwise chose to skip through the printer index, three times slower for a year. The parts of the page (counts, utilisation, error codes, error types, files, and the period before) are read at the same time, each on a read-only connection of its own, and the time a print took is worked out once per row. Measured on a Mac (12 cores) with 1000 simulated printers, a year of prints (1.33 million) and 90 days of log (707 000 events), page and comparison together: today 0.06 s, a week 0.19 s, 30 days 0.67 s, 90 days 0.80 s, a year 1.40 s (5.7 s before). A covering index was tried and gained about 15 %, too little for a migration. On a server with fewer cores a year takes longer, at most about the sum of the parts (about 4 s on this data).

Key figures beyond this (availability, MTBF, cost, energy) are P3 in [roadmap.md](../roadmap.md).

## Read access for Claude (MCP)

- `tools/mcp_printfarm/` is a small MCP server over stdio, started by Claude Code from `.mcp.json`. It talks HTTP to a running app (the local simulator or an installation) as a normal user and never connects to the printers, so the start safeguards apply unchanged.
- Read-only, and tests keep it so: the HTTP client can only send GET after login, the tool list has no changing tools, and answers are filtered against a fixed field list, so address, serial number, access code and connection details never pass.
- Tools: `health`, `list_printers`, `printer_temps`, `get_job`, `queue_activity`, `open_requests`. `printer_camera` exists but is off unless `"camera": true` is set for the target. Missing values are returned as unknown.
- Connection data is in `secrets/mcp.local.json` (outside Git), one entry per target.

## Verified

- Simulated: `tests/test_stats.py`, `tests/test_stats_period.py`, `tests/test_stats_objects.py`, `tests/test_stats_objects_bambu.py`, `tests/test_mcp_printfarm.py`. The picker, the
  calendar and its keys were tried in the browser against the simulator (2026-12-09).
