# Printer labels

Labels to stick on the printers, so each one can be found on the rack and opened in printfarm from a phone.
Proposed and drafted with the operator on 2026-12-21 (the fields, the sizes and a draft sheet), built the same day.
Simulated; not yet printed on paper or a label printer.

## Where

**Settings › Printers › Print labels** (`/admin/printer-labels`), for administrators like the rest of Settings ›
Printers. Also:

- in the list's **Actions**, for the ticked printers;
- **Print label** on a printer's Edit page, for that one printer.

The page shows the choices at the top and the sheets below exactly as they print. **Print** opens the browser's print
dialog; choose 100 % scale, no margins and no headers.

## Which printers

**All**, **a rack**, **a row** (when rows are on), or **Choose…** with a list to tick. Every printer the app watches
is offered, simulated ones too; an archived printer is not. The labels come in the racks' order (rack, level,
position), then the printers in no rack by name. **Copies of each** (1–10) prints each label several times;
**Start at label** (on a sheet) skips the places already used on a sticker sheet. At most 500 labels at a time.

Which printers, the copies and the start are in the page's address, so a bookmark prints the same set again.

## On the label

Each field is a box to tick. The choice is saved for everyone.

| Field | Default | What it shows |
|---|---|---|
| Farm name | off | The name given in the first setup, small at the top |
| Short name, extra large | on | For example `A3`: what you read from across the room. Only on printers that have one |
| Name | on | The printer's name |
| Model | on | "Bambu Lab P1S" |
| Place | on | Rack · Row · Level · Position, only the parts that are set |
| Nozzle | on | The diameter as the printer reports it; on a printer with two nozzles "L 0.4 mm · R 0.6 mm". Left out while the printer has not reported it since the app started |
| "Read only" | on | "Read only: not in the queue", only on a read-only printer |
| Serial number and address | **off** | "SN … · 192.0.2.17". Anyone near the printer can read it, so it is off unless chosen |
| QR code | on | Opens the printer's panel on the Status page (`<address>/?printer=<id>`) |
| "Scan to open in printfarm" | on | A short line under the QR code |
| Date labelled | off | "Labelled 2026-12-21", under the QR code |

With **Serial number and address** on, the page and what is printed from it (paper or PDF) show them in full; the
page is for administrators only and the field is off by default. The access code and the PrusaLink password are
never on a label: the page is built from the printer's configuration,
which holds only a reference to the stored secret. A test checks that neither reaches the page.

A label always says which printer it is: with both the name and the short name off, the name stays. When a small label
has no room for every field, fields are left out whole rather than cut, in this order: date, farm name, help line,
serial number, "Read only", nozzle, model, place, short name. The name, the QR code and the colour band stay. The QR code is made a
little smaller to leave room for the lines under it, but never below 60 % of the label's height.

## Sizes

| Size | Label | Per page |
|---|---|---|
| A4, 2 × 5 (default) | 100 × 55 mm | 10, with at least 5 mm to the edge |
| A4, 3 × 7 | 66 × 38 mm | 21 |
| A4, 3 × 8 | 70 × 37 mm | 24, edge to edge (the Stock labels' sheet) |
| Label printer | 62 × 29, 57 × 32, 54 × 25 or 100 × 50 mm | 1, the page is the label |

**Custom size…**: the page (A4, Letter or one label per page), the label's width and height, how many across and down,
the top and left margins and the gaps, all in mm. The labels with margins and gaps must fit on the page; a size that
does not is refused with a message and nothing is saved. The smallest label is 25 × 12 mm. A label with no room for
a QR code of at least 8 mm and 10 mm of text beside it is printed without the code.

**Colour band** None (the default), **Per rack** or **Per model**: a band on the left edge. Per rack it is the rack's
colour on the Status page (one of six, in the racks' order), so a label matches its rack; a printer in no rack gets
none. Per model each model gets one of the same six colours, in the order of the models' names.

**Text size** Small, Normal or Large: the text grows with the label's height (6–11 pt) and this scales it.
**Cut lines** draws a thin dashed edge around each label on a sheet, for cutting plain paper; a label printer gets
none.

## The QR address

The QR codes lead to **Address in QR codes**, one setting for these labels and the Stock labels (`stock.label_base`
in the settings table, empty by default = the address the page was opened with). It can be set on this page or in
Stock settings › Labels, by an administrator. Only an address the app answers to is taken (an IP address, a local
name or a name in `PRINTFARM_ALLOWED_HOSTS`, an optional port and nothing after it), so a label can never send
whoever scans it to another site. A change is logged with the old and the new address.

## Settings

One value in the settings table, `printer_labels` (JSON: the fields that are on, the size, the custom size, the text
size, the cut lines and the colour band). Without it the defaults above apply; a damaged value falls back to them. A change is logged
as `printer_labels_saved`.

## Built from

`app/domain/printer_labels.py` (fields, sizes, what fits, the sheets, the page CSS), `app/web/printer_labels_web.py`
(the page, the CSS and saving), `templates/printer_labels.html`, `static/css/printer-labels.css`,
`static/js/printer-labels.js`, the QR encoder `app/qr.py`. The page's size comes from `/admin/printer-labels.css`,
because the page may not carry styles of its own (CSP). Tests: `tests/test_printer_labels.py`.

## Verified

- Simulated: the fields and their defaults, the sizes and the fit check, what small labels leave out, the sheets with
  copies and start, the QR content, no access code or password in the page or its CSS (also with the serial number
  and address on), the shared address and its check, admins only. On screen in the simulator, and printed to PDF from
  Chrome: A4 with 10 labels a page over two pages, and 62 × 29 mm one label a page.
- Physically verified: nothing yet (not printed on paper or a label printer, the QR codes not scanned with a phone).
