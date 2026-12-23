# Two extruders: starting a print on the H2C

**Status:** built 2026-12-11 for the Bambu Lab H2C (support level "assumed"). Since 2026-12-22 (operator) the H2D,
H2D Pro and X2D get the same handling, with no print tried on any of them. The X2D has two fixed nozzles and no rack;
its AMS units sit behind a filament switch and may feed either side. On the H2D and X2D a mounted laser or cutter
module (`device.ext_tool`) stops every start, and the tile says so under Attention. The design behind it is option B in
[two-nozzle-send.md](../design/two-nozzle-send.md). The operator agreed to it on 2026-12-11.

## What the operator sees

- A file sliced for the H2C in Bambu Studio says which extruder prints each filament. printfarm feeds each
  filament from its own side:
  - the left external spool (254) or an AMS on the left for the left extruder;
  - the right external spool (255) or an AMS on the right for the right extruder.
- If the material is loaded only on the other side, the start is stopped with the reason, for example
  "Filament 2 (PLA) prints with the left extruder, but PLA is loaded only on the other side (External spool 255)".
  This cannot be overridden with "Send anyway", because the printer would wait at the first filament change.
- The nozzle is checked side by side:
  - The left extruder's nozzle must have the file's diameter.
  - On the right, the nozzle in the extruder or one in the rack will do. The printer swaps by itself.
  - A wrong diameter is shown as today's nozzle check ("Send anyway" overrides it).
  - A different flow type (Standard or High Flow) is a warning that can be sent anyway (operator 2026-12-11).
- A file that does not say which extruder prints what (sliced for one nozzle, or uploaded before this version)
  is not started on an H2C: "Slice it for this printer in Bambu Studio, and upload it again."
- Before a start that uses the right extruder, printfarm asks the printer which nozzle each filament gets. If
  the printer gives no answer, or no nozzle for a filament, nothing is started, and the job says so.
- When the H2C refuses a start with "ERROR STATE", which happens while it loads filament, the job says that the
  printer is busy and to try again when it is done. printfarm does not try again by itself.
- The printer's own setting "Feeder" (Settings › Printers) can be "Left external spool" or "Right external
  spool" on a printer with two extruders; the form offers them only when such a model is chosen. The file's sides
  choose the spool at the start anyway; the setting is the first choice when both sides could feed a filament.
  The wall, the print dialog and the messages call the two spools by the same names, not by their numbers 254
  and 255.
- The demo fleet has one H2C (rack 2B, place 16, in place of an H2S) and a two-colour file for it, one filament on
  each side, so the start can be looked at in `printfarm-sim-tree`.
- The print stages 39, 64, 72, 74 and 75 now have names on the tile (Bambu Studio's names).

## How it works

- **The file** (`app/files/profile.py`): the plate's `filament_maps` (1 = left, 2 = right) gives each filament
  its `side`. The `<filament>` element gives `nozzle` (diameter), `volume` (flow type), `cate` (the filament id
  the printer knows) and `group` (the slicer's nozzle group). Only for a file with two `nozzle_diameters`.
- **The printer** (`app/adapters/bambu/codec.py`):
  - The printer counts extruder 0 as the right and 1 as the left. The codec turns these into `side` once, in
    `SIDE_BY_EXTRUDER`.
  - `nozzles` gives each extruder its `side`, `diameter` and `flow` (from `device.nozzle.info` `type`: `HS…`
    Standard, `HH…` High Flow).
  - `nozzle_inventory` lists every nozzle the printer knows (positions 0, 1 and the rack 16–21).
  - Each feeder in `trays` gets a `side`: external 254 is the left and 255 the right; an AMS unit's side is bits
    8–11 of `ams[].info`, where 0 is the right and 1 the left. A unit behind a filament switch (0xE) has no side.
  - The top-level `nozzle_diameter` is wrong on the H2C: it reported 0.8 while both nozzles held 0.4. So it is
    no longer read on two-extruder models. The printer's one diameter is the mounted nozzles' when they agree,
    otherwise unknown.
- **The slots** (`app/domain/slots.py`): on a two-extruder model every file goes through the slot choice, even
  one filament. A tray on the other side is never chosen, automatically or by hand, and the print dialog only
  offers the trays on the filament's side.
- **The check** (`app/domain/extruders.py`): `check_sides` compares each side the file uses. It takes the place
  of the one-nozzle check in `JobService._verdict`.
- **The start command** (Bambu Studio's form, also on H2S since 2026-12-11):
  - An external spool is `-1` in `ams_mapping` and `{ams_id: 254 or 255, slot_id: 0}` in `ams_mapping2`.
  - A filament the plate does not use is `{255, 255}`.
  - H2S, with one external spool, gets 255.
  - P1S and P2S are unchanged.
- **The nozzle mapping** (`BambuLanAdapter._nozzle_mapping`): when a filament uses the right extruder, the
  adapter first sends `get_auto_nozzle_mapping`. This is version 0, with the fields Bambu Studio sends:
  - `filament_seq`;
  - `ams_mapping` packed as `(ams_id << 8) | slot`, with 0xFFFF for an unused filament;
  - `fila_info` per filament;
  - `nozzle_info` per nozzle.

  The reply's `mapping` is one nozzle position per filament (index = filament number − 1). It goes into
  `project_file` as `nozzle_mapping`. A reply without a nozzle for every filament the plate uses is a refusal.
  A left-only start does not ask.

## Verified, and what is not

- Verified on the test H2C (firmware 01.01.05.00, 2026-12-11; [compat-matrix.md](../compat-matrix.md)):
  - the start URL `ftp:///<name>`;
  - the left start with Bambu Studio's mapping for spool 254 (the empty mapping held it in stage 4 with
    `07FF_C006`);
  - a five-filament start on both sides with the nozzle mapping, which swapped the right hotend from the rack;
  - "ERROR STATE" while it loaded filament.
- Not verified:
  - a start from the app itself (the tests above were sent by a script with the same commands);
  - a start on the right without the nozzle mapping;
  - `filament_seq` is read from the file's G-code: the position of each filament's first tool change. The
    verified start sent values built the same way, but whether they equal Bambu Studio's own change sequence
    is not known;
  - the H2S with the new external-spool form;
  - the H2D.
- Simulated: the simulator's H2C (`idle_h2c` in `config/sim-fleet.json`) has two extruders, a rack, an AMS on the
  right and both external spools. It answers the nozzle mapping. `tests/test_h2c_support.py` covers starts on
  the left, on the right and on both sides, wrong side, wrong nozzle, the flow warning, a refused or missing
  nozzle mapping, and "ERROR STATE".

## Not part of this

- Slicing for the H2C in the app: a file sliced with the Bambu Studio command line laid its purge line and then
  no filament (2026-12-11, cause not found), so the app has no H2C slicer profile. H2C files are sliced in
  Bambu Studio.
- `ams_mapping_info` and `nozzles_info`: Bambu Studio sends them to the cloud, and the LAN start worked without
  them.
