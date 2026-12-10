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

- **Content:** key figures (prints, success rate, utilisation, cancelled), per model, problem printers, error types, utilisation per printer, and per file.
- **All prints count**, also those started from the screen, Bambu Studio or Bambuddy; the app sees them in the status changes. Each print is stored with its job name in `prints` (migration 29). Prints before 2026-11-30 were rebuilt once from the event log, without job names.
- **Outcome:** a print starts at PRINTING, PREPARING or PAUSED and ends at FINISHED, FAILED, STOPPED or IDLE. FINISHED is finished; an error code with severity "error" is FAILED; a stop without an error code is CANCELLED. Bambu's leftover code `0300_400C` is not an error. A print without contact stays open until the printer reports again.
- **Success rate** = finished / (finished + failed). Cancelled is its own number. **Failures per 100 h** = failed prints / printing hours × 100, shown from one printing hour.
- **Utilisation** from the event log, each period in one category: printing, error or pause, idle (connected), no contact. Time before the first known state does not count. Only the chosen period is read from the log; what each printer was doing when the period began is looked up once per printer.
- **Error types** are all codes with severity "error" in the period, with the same text as on the tiles.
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

- Simulated: `tests/test_stats.py`, `tests/test_stats_period.py`, `tests/test_mcp_printfarm.py`. The picker, the
  calendar and its keys were tried in the browser against the simulator (2026-12-09).
