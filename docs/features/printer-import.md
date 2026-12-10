# Importing printers from a file

Many printers are added at once from a filled-in template, instead of one at a time with the form. Asked for
by the operator on 2026-12-08 ("users download a template, fill it in and upload it again"); the choices below
were made with the operator the same day. Built 2026-12-08, simulated; not yet tried with real printers.

Code: [app/printer_import.py](../../app/printer_import.py) (reading, the plan, saving, the template) and
[app/xlsx.py](../../app/xlsx.py) (a small .xlsx reader and writer on the standard library: no third-party
package). Tests: [tests/test_printer_import.py](../../tests/test_printer_import.py).

## The flow

**Settings › Printers › Import from file**, administrators only.

1. **Download the template.** Excel (.xlsx) or CSV. The .xlsx has drop-down lists for vendor, model, feeder and
   read-only, each column's explanation shown when a cell is selected, every column formatted as text (an access code like `01234567` keeps its zero), and a **Help**
   sheet that explains each column. Both have two example rows that start with `#` and are skipped. The texts
   are in the language of the page. **Printers already in printfarm** gives the same template filled with the printers already
   registered, without access codes and passwords, for changing many at once.
2. **Fill it in and upload it.** One printer per row.
3. **Check and save.** Every row is shown as **New**, **Update** (with the columns that change), **Unchanged**
   or **Error** with the reason, before anything is saved and without contacting a printer. **Save** saves the
   rows without errors and skips the others; a file with errors can be fixed and uploaded again.
   Errors come first, then New and Update; Unchanged rows are folded away under "N unchanged", so a list of 500
   printers with three changes shows the three. Rows skipped because they start with `#` are named by number, so a
   copied example row that still has its `#` does not vanish unseen. The focus moves to the result.

## Columns

| Column | Notes |
|---|---|
| Name * | 1–80 characters |
| Vendor | Bambu Lab or Prusa; may be empty, the model tells |
| Model * | As in the model list, case does not matter |
| Address * | IP address or host name, as in the form |
| Serial number | Bambu Lab |
| Access code | Bambu Lab; needed for a new printer |
| PrusaLink username, PrusaLink password | Prusa; both needed for a new printer |
| Rack | By name. A rack that does not exist is created |
| Level, Position, Short name | As in the form. A level or position without a rack is an error |
| Feeder | Bambu Lab: `external` or `AMS 1-1` … `AMS 4-4` (unit and slot); `ams:N` is also read |
| Read-only | yes or no (also ja/nei, так/ні, 1/0). Empty: no on a new printer, unchanged on one here |

The first filled row is the header. The column names are read in English, Norwegian and Ukrainian, with or
without the `*`, and in any order; unknown columns are ignored. There is no nozzle column: the printer reports its
nozzle itself.

## Rules

- **The same printer as one here:** the same serial number (Bambu Lab), or else the same vendor and address (as
  `import-printers` and the setup import). If the serial number and the address point at two different printers,
  the row is an error.
- **On a printer here** a filled cell overwrites and an empty cell keeps what is there, the access code and
  password included, except when the address changes: then the row must bring the access code or password, or
  the stored one is removed (1.0.16). The check names such rows before anything is saved. An archived printer is updated and stays archived.
- **The same printer twice in the file** (serial number, vendor and address, or two rows that find the same
  printer here by different keys): the later row is an error. So is a second row for the same rack, level and
  position, or the same short name.
- **Places:** putting a printer in at a position moves the others on that level along, as with the form. After
  that, every row of the file on a level that changed is put at its own position again, from the left, so the
  file's printers end where the file says, also those shown as Unchanged. Printers here that are not in the file
  may move along.
- **A new printer** without its access code or PrusaLink login is an error. A new printer that does not answer is
  added anyway and shown as No connection, as when it is added with the form.
- **Saving** is one transaction: all rows without errors, or none if something fails underway. The rows are
  checked again at the save, since the printers may have changed after the check: if the result is not what
  the check page showed, nothing is saved and the new result is shown, to look over and save again. With backups on, a backup
  (settings and history, kind `preimport`) is made first, as for the setup import, so the import can be undone
  with a restore.
- **Limits:** 1 MB and 1000 printers per file; the upload itself is refused above 2 MB.

## Access codes and passwords

- The uploaded file is never written to disk. Between the check and the save the rows wait in the app's memory
  for 15 minutes, for the same user only, with the access codes and passwords encrypted with the app's key. One
  check per user at a time; a used, expired or other user's check says "The check has expired".
- The page never shows a code or password back; a change shows as "access code or password" in the list of
  changes.
- The audit log has `printers_import_checked` and `printers_imported` with the counts, and `printer_created` /
  `printer_updated` per printer with the detail `import`. Downloading the list of printers here logs
  `printers_template`: it has addresses and serial numbers.
- The template with the printers here has no access codes or passwords. In the CSV, a cell that starts with `=`,
  `+`, `-` or `@` gets an apostrophe in front so a spreadsheet does not run it as a formula; the import takes it
  off again.

## Reading .xlsx safely

The file is untrusted. [app/xlsx.py](../../app/xlsx.py) reads only the first sheet, the shared texts and the
workbook's list of sheets; refuses more than 200 parts, a part over 20 MB or 60 MB in all (declared sizes,
checked before reading); and parses each part with expat handlers that refuse any document type or entity
declaration. Expat sees them after decoding, so a UTF-16 part cannot hide them, and nothing is expanded whatever
the expat version (security review 2026-12-08). Row and column numbers in the file are checked against the
limits (1200 rows, 200 columns) before anything is made from them: a row numbered two billion is refused, never
filled up with empty rows. Formulas are not calculated: a formula cell gives its last saved value. A number cell such as
`12345678` is read as it shows, without `.0`.

CSV: UTF-8 (with or without a byte order mark; an older Excel "CSV" in Windows-1252 is read as such), with the
separator found from the header line (semicolon, comma or tab), or given by a first line `sep=;`. The CSV
template uses a comma in English and a semicolon in Norwegian and Ukrainian, which is what a spreadsheet in that
language expects.

## Command line

`python -m app.cli import-printers printers.xlsx` (or `.csv`) reads the same template: every row is printed as
New, Update, Unchanged or Error, and the rows without errors are saved. `--dry-run` saves nothing. Access codes
and passwords are never printed. The app must be restarted to connect the printers, as with the JSON file.

## Simulated and physically verified

- Simulated (tests, 2026-12-08): the template read back; a filled .xlsx and a Norwegian semicolon CSV gave the
  same rows; numbers and shared texts as Excel saves them; refused files (binary, broken zip, no header, too big,
  too many rows, XML with a document type); New, Update, Unchanged and every error; a new rack; an empty cell
  keeping the access code and the place; check and save from the page, with the backup first; nothing of the file
  on disk and no secret on the page, in the audit log or on the command line.
- Not tried: opening the template in Excel, LibreOffice and Numbers by hand; real printers.
- Physically verified: not yet.
