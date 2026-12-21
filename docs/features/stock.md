# Stock: filament, parts and supplies

An administrator can switch Stock on or off under Settings › Features ([user guide](../../app/web/help/user-guide.md#features-you-can-switch-off)). It is off in a new installation (it needs setting up before it helps); an installation from before 1.0.16 keeps it on.

How the stock page works. Built 2026-12-03 (L1–L3) and extended in 1.0.16 (the add form, open choices, labels, import, Stock settings and counting), simulated.

## Principles

- One page, "Stock", in the top menu after Jobs and Projects, with the tabs **Filament** (`/stock`) and **Parts and supplies** (`/stock?tab=parts`). The tabs share locations, search, history and "Undo".
- A simple stock list: the app registers, finds and counts whole spools and pieces. Remaining weight, spools in the AMS and consumption per job come later ([roadmap.md](../roadmap.md)).
- Every logged-in operator can add, edit, take out, move, import, count and change Stock settings. Only the administrator can delete a location, and only when it is empty.
- No fixed rules: in, move and out work from every location, and everything is logged.
- The app starts with one location, "Main stock". Locations are managed in Stock settings.

## The list

- The same layout as Files: a filter panel on the left (a "Filter (n)" button on a phone) and a table with search on the right. The colour or name may take two lines, with the swatch beside it; words of ten letters or more may be hyphenated in the headings and names, and a part number may break, and at table width the Low or Empty chip stands above − 0 + (on a phone beside it), so both tabs fit beside the filter at 1024 px in English and Ukrainian. A row that is still too wide scrolls inside the table's own box, never the page; between a phone's 760 px and about 1000 px it still does, in both languages.
- Filament filters: Location, Material, Vendor, Colour (round dots) and "Only low stock". Parts and supplies: Kind, Location, Fits (printer model, including parts that fit all) and "Only low stock". AND between groups, OR within a group, with a count per value.
- One filament row is one filament type at one location: colour (dot and name), vendor, material, spool weight, location and count. The sum of what is filtered is shown at the top ("51 spools · 47 kg"). On Parts and supplies it is summed only when the rows shown share one unit ("7 pcs", "5 m"; no unit counts as pieces); rows in different units show as "Lines: 3 (in different units)". Each Parts and supplies row shows its unit in small text under its − and + ("metres"; "pcs" for no unit or a word for pieces), so the column is no wider than before; without − and + (viewers) it reads "5 metres". The item page, the message after − and +, and "Already here: 2 metres → 6 metres" in Add show the count with its unit too. The units the Count in field offers (packs, metres, litres, rolls) take the form the count needs in the language shown: "1 metre", "2 metres"; in Ukrainian "1 метр", "2 метри", "5 метрів" and "21 метр" (the plural forms are texts `stock.unit.<unit>.one/few/many/other`). Such a unit is recognised in any language and form it was typed in, so a row added as "метри" reads "metres" in English. A unit typed freely ("Pack of 10") is shown as typed; pieces stay "pcs" and kg stays "kg".
- **− and +** in the row take out or put in one. "Undo" is offered in the message at the bottom; it works for 10 min, for the person who made the change.
- **Remove selected…** (operators, feedback farm-50): a tick box in each row, and "Select all rows shown" in the bar above the list (at every width, also on a phone). The bar counts what is ticked, and the confirmation says how many rows there are and how many still have stock; what is in them is never summed, since parts come in different units. More than 500 ticked turns the button off and says so. What is left is taken out (History: "Out", reason "Row removed"), the rows are deleted, and an item that is then nowhere is deleted too. It is one entry under History › Imports, counts and removals, and **Undo** there brings the items, rows and counts back, all or nothing; the take-outs cannot be undone one by one. At most 500 rows at a time. "Remove row…" in Edit still removes one empty row.
- Data: a removal is a `stock_batches` row with `kind = 'count'` and `action = 'remove'` (migration 54; a migration cannot widen the kind check), whose `data` keeps the removed rows and the whole items that went with them, so Undo makes them again with the same id. If that id has been taken since, nothing is undone.
- "Low" below the warn level and "Empty" at 0. An unknown colour is a hatched dot with "unknown". The item's name in a row opens the item's page.
- The toolbar: **+ Add…**, **Count** (only with counting mode on) and **⋯** with History, Print labels, Download CSV, Import and Stock settings (the last two for operators).

## The add form (1.0.16)

- **Kind** first: Filament, Printer part, Consumable, Tool or equipment, or a kind an operator types (it is kept as its own kind, under Parts and supplies). Filament shows Manufacturer, Material, Colour and Spool; every other kind shows Part, Type, Fits (the models in the farm; none means all) and Count in (the unit).
- Then for every kind: Supplier, Supplier's part number, Price per piece, Warn when fewer than, Order up to, Where, How many now and Note.
- Only the name and the kind are required (for filament: manufacturer, material and spool, as before). "Order up to" must be at least the warn level. The price takes a decimal point or comma and is stored with two decimals; there is no currency.
- The same item at the same location is merged, and the dialog says so before saving ("now 2 → 6"). Filament is the same item when manufacturer, material, colour name and spool are the same; anything else when the name and the supplier's part number are. "Save and add another" keeps the kind, location and (filament) manufacturer, material and spool.
- "Edit" offers Save (the count is logged as a correction), Move (a number to another location) and Take out (with an optional reason: used, discarded or damp). A part's kind can be changed there among the kinds that are not filament.
- Data: items that are not filament are `stock_items` with `kind = 'part'` and `category` = `part`, `consumable`, `tool` or the operator's name. Migration 52 gives existing parts `category = 'part'`; nothing else changes for them.

## Open choices and the narrowing list (1.0.16)

- Kind, Type, Count in, Supplier, Manufacturer, Material, Colour name, Where and Area are open: anything may be typed. The field offers a list of values used before, the most used first, then values kept on their own, then a few defaults (common materials and units).
- The list narrows while typing: values that start with the text first, then those that contain it. When the text is not in the list, its last option is **+ Use «X» as new**. The value is kept when the form is saved (`stock_options`), so it is offered next time, also after the last item with it is gone. A new name in **Where** makes a new location.
- It follows the W3C ARIA Authoring Practices pattern "editable combobox with list autocomplete" (`static/js/combo.js`): the field is a `combobox` with `aria-autocomplete="list"`, the list a `listbox`; ↓ and ↑ move through the options (Alt+↓ opens without choosing), Enter or Tab takes the marked option, Escape closes the list and a second Escape empties the field. The marked option is announced with `aria-activedescendant` while the focus stays in the field, and a polite live region says how many suggestions there are. Options are 40 px high (44 px on a touch screen). Without scripts it is an ordinary text field. It replaced the browser's `datalist` arrow.
- Stock settings › Kinds, types and units lists every value with how many items use it. **Rename** changes it on every item; renaming to a value that exists merges the two. A value no item uses can be removed from the list; one in use must be renamed or merged. The four built-in kinds cannot be renamed, but an own kind can be merged into one of them. A rename that would make two filament items the same is refused.

## Labels with a QR code (1.0.16)

- **⋯ › Print labels** opens a page of labels for what the list shows now (the same tab and filter, up to 500), or for one item from its page ("Print label"). Each label has a QR code, the name, the kind or type and the supplier's part number, the location in bold, "Warn below n" and the short code `S123`.
- Formats: an A4 sheet of 3 × 8 labels (70 × 37 mm), or one label per page for a label printer: 62 × 29, 54 × 25, 57 × 32, 50 × 30 or 100 × 50 mm. The default is chosen in Stock settings; the page can switch. "Print" opens the browser's print dialog (choose 100 % scale and no headers).
- The QR code holds the address of the item's page, `/stock/i/<id>`. The address in front is the one the page was opened with, or the one an administrator sets in Stock settings › Labels when phones reach the app at another address. That address must be one the app answers to (an IP address, a local name or a name in `PRINTFARM_ALLOWED_HOSTS`), with an optional port and nothing after it, so a label can never send whoever scans it to another site. A change is logged with the old and the new address.
- The QR code is drawn by the server with printfarm's own encoder, `app/qr.py` (byte mode, error correction level M, versions 1–15, the mask with the lowest penalty). No package and nothing from the internet. It was checked against the macOS QR reader (CoreImage) for every version 1–15 and for text with Norwegian and Ukrainian letters when it was written. The tests compare the whole module matrix with codes from the macOS CoreImage generator for versions 1, 9 and 13 (`tests/fixtures/qr_reference.json`).
- The item's page shows every field, the count per location and the label code. With counting mode on, an operator can type the count per location there and save it as a count.

## History and CSV

- History shows all movements: time (24 h), who, what, from/to and count, filtered by period. The page shows the latest 1000. Corrections from a count show as **Counted** and from an import as **Imported**.
- Above the list, **Imports, counts and removals** shows the latest 20 with their sums and an **Undo** for each (operators). Undo puts back the counts and fields as they were and removes the items and locations the import made, when they are empty. It is all or nothing: when the stock has moved on so a number would go below zero, or the history clean-up has deleted some of its movements (stock movements older than the retention period), nothing changes and the message says to correct by hand. The batch keeps the number of movements it made, to tell.
- "Download CSV" gives what is shown (tab and filters). In History it gives every movement in the period, oldest first, with whether the change was undone.
- Columns, filament: Manufacturer, Material, Colour, Colour code, Spool (g), Location, Quantity, Total (g), Warn when fewer than, Order up to, Supplier, Supplier's part number, Price per piece, Note, Stock level. Parts and supplies: Kind, Part, Type, Fits, Supplier, Supplier's part number, Count in, Price per piece, Location, Quantity, Warn when fewer than, Order up to, Note, Stock level.
- Format: semicolons and a BOM, whole grams, headings in the user's language, and text starting with `=`, `+`, `-` or `@` gets an apostrophe so the spreadsheet does not run it as a formula. Everyone logged in can download.

## Import (1.0.16)

- **⋯ › Import** (operators) reads a CSV file with the same columns as the export, and shows a preview before anything is saved: "12 new, 30 changed, 0 the same, 2 with errors", with each row, its line in the file, what changes and the count before → after. **Save** saves the new and changed rows in one transaction; rows with errors are skipped. **Cancel** throws the file away.
- Headings may be in English or Ukrainian; the order does not matter; a column left out is not changed on an existing item. Filament needs Manufacturer, Material, Colour, Spool (g), Location and Quantity; parts and supplies need Part, Location and Quantity. "Total (g)" and "Stock level" are skipped.
- **Quantity** is the number at that location after the import (not a number to add). A location that does not exist is made. Kind accepts the names in every language, and an own kind. "All" (in any language) in Fits means all models.
- Safety: at most 2 MB (3 MB for the whole upload, refused before it is read) and 5 000 rows. UTF-8 with or without BOM and UTF-16 with BOM are read as they are; any other file is read as Windows-1252 and the preview says to check the letters. An Excel file, or a file with NUL bytes, is refused with a message to save it as "CSV UTF-8". Semicolon, comma or tab is found from the heading. The apostrophe the export puts before `=`, `+`, `-` and `@` is taken away again; such text is stored as text, shown escaped and given the apostrophe again in the next export. The same item and location twice in one file is an error on the second line.
- A read file waits in `stock_batches` (state `pending`) for the person who uploaded it, and is dropped when they upload another or after 24 hours. Saving gives the import an entry in History, with what is needed to undo it.

## Counting mode (1.0.16, a first version to try)

- Off by default; switched on in Stock settings › Counting. Then **Count** shows on the stock page (operators).
- Choose an area, a location or **Everything**. The list shows every item there, location by location, with the registered number and a field for the counted one. Type what you find; an empty field is skipped. A scan field takes what a hand scanner types (the label's address) or the short code `S123`, and jumps to the row. What is typed is kept in the browser tab until it is saved, so scanning a label with the phone's camera (which opens the item's page, where the count can also be typed) loses nothing.
- **See the differences** shows registered, counted and the difference for each counted row, the differing ones first. Nothing is saved before **Save the count**. The count is one entry in History (marked as a count, with the place counted) and can be undone there.
- To be refined after the operator has tried it.

## Warnings (1.0.16)

- An item whose count in all locations together is below its warn level shows in **Attention**, in a group "Stock" with one line per tab, linking to the list with "Only low stock". On by default; Stock settings › Warnings can turn it off. (The "Low" mark in the list is per location, as before.)
- When a change takes an item below its warn level, a notification is sent to the receivers that have chosen **Stock below the warn level** in their notification settings (the event `stock_low`). On by default in Stock settings; a receiver gets it only when it has chosen it. Undoing an import or a count sends none.

## Stock settings (1.0.16)

`/stock/settings`, in the Settings menu under Production, for operators and administrators, only while Stock is on. Sections: **Locations and shelves** (name and area; delete for administrators when empty), **Kinds, types and units** (see Open choices), **Labels** (format and the address in the QR codes, shared with the [printer labels](printer-labels.md); administrators only), **Import and export**, **Warnings** and **Counting**. The settings are `stock.count_mode` (0), `stock.attention` (1), `stock.notify` (1), `stock.label_format` (`a4`) and `stock.label_base` (empty) in the settings table.

## Code

`app/domain/stock.py`, `app/web/stock_web.py`, `app/qr.py`, `templates/stock*.html`, `static/js/stock.js`, `static/js/combo.js`, `static/js/stock-count.js`, `static/js/stock-labels.js`, `static/css/stock-labels.css`, migrations 30 and 52 in `app/db.py`, tests in `tests/test_stock.py` and `tests/test_stock_1016.py`.

## Verified

- Simulated: data model and merging, no negative counts, undo, permissions, translations, CSV export and import (preview, save, undo, bad files), counting, labels and the design test. The QR codes were read back with the macOS QR reader.
- Verified in operation: not yet recorded.

## Long lists

The list draws 200 lines at a time (`SHOW` in `app/web/stock_web.py`); `?show=400` and so on draws more, and the link "Show 200 more" under the list adds a step. The sums in the toolbar, the counts beside the filters and the CSV file are for everything that matches, not for what is drawn. Measured 2026-12-07 with 1 500 items in four places (4 800 lines): the page was 9.5 MB and is 0.9 MB.
