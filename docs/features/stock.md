# Stock: filament and spare parts

An administrator can switch Stock off under Settings › Features ([tiles-and-control.md](tiles-and-control.md)). It is on by default.

How the stock page works. Built 2026-12-03 (L1–L3), simulated. The design history, with the sketch, is in Git (`docs/design/stock.md` and `docs/design/lager-skisse.html`).

## Principles

- One page, "Stock", in the top menu between Jobs and Statistics, with the tabs **Filament** (`/stock`) and **Spare parts** (`/stock?tab=parts`). The tabs share locations, search, history and "Undo".
- A simple stock list: the app registers, finds and counts whole spools and parts. Remaining weight, spools in the AMS and consumption per job come later ([roadmap.md](../roadmap.md)).
- Every logged-in operator can add, edit, take out and move. Only the administrator can delete a location, and only when it is empty.
- No fixed rules: in, move and out work from every location, and everything is logged.
- The app starts with one location, "Main stock". Locations are managed in the "Locations" dialog on the stock page.

## The list

- The same layout as Files: a filter panel on the left (a "Filter (n)" button on a phone) and a table with search on the right.
- Filament filters: Location, Material, Vendor, Colour (round dots) and "Only low stock". Spare-part filters: Fits (printer model, including parts that fit all), Location and "Only low stock". AND between groups, OR within a group, with a count per value.
- One filament row is one filament type at one location: colour (dot and name), vendor, material, spool weight, location and count. The sum of what is filtered is shown at the top ("51 spools · 47 kg").
- **− and +** in the row take out or put in one spool. "Undo" is offered in the message at the bottom; it works for 10 min, for the person who made the change.
- "Low" below the notify limit and "Empty" at 0, only on the stock page. An unknown colour is a hatched dot with "unknown".

## Add, edit, move, take out

- "+ Add" opens a dialog. Vendor and material suggest existing values. Colour: 12 common colours, the browser's colour picker, and the name on the spool. Spool: 250 g / 1 kg / 2 kg / 5 kg or a custom weight. Location, count and an optional "Notify below".
- The same filament at the same location is merged, and the dialog says so before saving ("now 2 → 6"). "Save and add another" keeps vendor, material, spool and location.
- Spare parts: name, part number (optional), "Fits" (checkboxes for the models in the farm; none means all), note, location, count and "Notify below". The same name and part number at the same location are merged.
- "Edit" offers Save (logged as a correction), Move (a number to another location) and Take out (with an optional reason: used, discarded or damp).

## History and CSV

- History shows all movements: time (24 h), who, what, from/to and count, filtered by period and tab. The page shows the latest 1000.
- "Download CSV" on the stock page gives what is shown (tab and filters). In History it gives every movement in the period, oldest first, with whether the change was undone.
- Format: semicolons and a BOM, whole grams, headings in the user's language, and text starting with `=`, `+`, `-` or `@` gets an apostrophe so the spreadsheet does not run it as a formula. Everyone logged in can download.

## Code

`app/domain/stock.py`, `app/web/stock_web.py`, `templates/stock.html`, `templates/stock_history.html`, `static/js/stock.js`, migration 30 in `app/db.py` (parts are `stock_items` with `kind = 'part'`), tests in `tests/test_stock.py`.

## Verified

- Simulated: data model and merging, no negative counts, undo, permissions, translations, CSV and the design test.
- Verified in operation: not yet recorded.

## Long lists

The list draws 200 lines at a time (`SHOW` in `app/web/stock_web.py`); `?show=400` and so on draws more, and the link "Show 200 more" under the list adds a step. The sums in the toolbar, the counts beside the filters and the CSV file are for everything that matches, not for what is drawn. Measured 2026-12-07 with 1 500 items in four places (4 800 lines): the page was 9.5 MB and is 0.9 MB.

