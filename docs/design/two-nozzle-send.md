# Sending to a two-nozzle printer by the nozzle each filament uses (proposal 2026-12-09)

**Status:** option B built for the H2C on 2026-12-11 ([two-extruders.md](../features/two-extruders.md)). Since 2026-12-22 (operator) the H2D, H2D Pro and X2D get the same code, with no print tried on them. Before that: proposal only, nothing built. Put on hold by the operator on 2026-12-09 for the release after 1.0.13. This changes how a print starts, so the operator decides first
([CLAUDE.md](../../CLAUDE.md)). No printer was touched for it: the findings come from the app's own recordings
(`tests/fixtures/bambu/real/`), the code, and the OrcaSlicer 2.5.2 source the slicer image is built from
(machine profiles, the 3MF writer and the print dialog's device checks; read for field names and meaning only).

## The question

Can a job go to an H2D or H2C when the file fits one of its two nozzles? For example a 0.6 mm file to an H2D with
0.4 mm on the left and 0.6 mm on the right.

## Where the app stands today

- **H2C, H2D and H2D Pro are read only** (`app/models.py`, `support=READ_ONLY`, "two nozzles (a wrong nozzle or
  material is possible)"). The app shows them but sends nothing to them. Anything below needs that lifted for the
  models in question, which is its own decision.
- **One nozzle per printer in every check.** `check()` in `app/files/profile.py` compares `FileProfile.nozzle` with
  the printer's `nozzle_diameter`. The same single value is used by the fit check (`JobService._verdict`), the
  queue's re-slice choice (`PrintRequests._variant`), the print dialog and "Does not fit" groups
  (`app/web/files.py`, `_nozzle_of`, the model/nozzle list) and Projects (the part's file per printer type and
  nozzle).
- **What the file side reads.** For a Bambu `.gcode.3mf`, `FileProfile.nozzle` is the *first* value of the plate's
  `nozzle_diameters`. On an H2D file that is the **left** extruder.
- **What the printer side reads.** `nozzle_diameter` is the top-level field in the push message. On the H2C
  recording it is `"0.8"` with `nozzle_type` `"HH01-0.8"`, and it agrees with extruder id 0, which is the **right**
  (main) nozzle. So today's check would compare the file's left nozzle with the printer's right nozzle. That is
  harmless only because these models are read only.
- **What the tile already knows.** Since L2 (2026-12-09) the codec reads `device.nozzle.info` (nozzle id →
  diameter) and `device.extruder.info[].hnow` (the nozzle id each extruder holds). From those it gives
  `nozzles: [{id, temp, target, active, diameter}]` per extruder. The H2C's rack nozzles (id 16 and up) are stored
  but not shown.

## What a sliced H2D/H2C file says

From the OrcaSlicer 2.5.2 3MF writer (`bbs_3mf.cpp`, `slice_info.config`) and the H2D/H2C machine profiles:

| Where | Field | Meaning |
|---|---|---|
| plate `metadata` | `nozzle_diameters` | One diameter per **slicer** extruder, comma-separated, in slicer order: extruder 1 = **left**, extruder 2 = **right**. |
| plate `metadata` | `filament_maps` | One value per filament in the file: the slicer extruder it prints with (1 = left, 2 = right). |
| plate `metadata` | `extruder_type`, `nozzle_volume_type` | Per extruder: drive type and Standard / High Flow / hybrid. |
| `filament` element | `group_id`, `nozzle_diameter`, `volume_type` | Per filament: the nozzle group(s) it prints with, that nozzle's diameter and flow type. On a printer with a nozzle rack (H2C) a filament can use more than one group. |
| `nozzle` element | `id`, `extruder_id`, `nozzle_diameter`, `volume_type` | One per nozzle the plate actually uses (`extruder_id` is 1-based in the fallback form). |

Left and right were checked three ways in the source:

- The machine profiles set `printer_extruder_id` 1 and 2, and an `extruder_printable_area` where extruder 2 cannot
  reach the first 25 mm of X. So extruder 2 is the right one.
- The device code has `LOGIC_L_EXTRUDER_ID = 0` for the left extruder.
- The print dialog maps the slicer's extruder 0 to the printer's `DEPUTY_EXTRUDER_ID` (1) and the slicer's
  extruder 1 to `MAIN_EXTRUDER_ID` (0).

**The slicer counts left first; the printer counts right (main) first.** Mixing the two orders up is the most
likely bug in this whole feature, so the mapping must live in one tested function.

The stock OrcaSlicer 2.5.2 presets for H2D and H2C give **both extruders the same diameter** (`"H2D 0.6 nozzle"`:
`["0.6","0.6"]`). A file for 0.4 mm left and 0.6 mm right needs a printer preset edited per extruder. Whether
Bambu Studio offers such a preset out of the box is **not confirmed**. The H2C preset has
`extruder_max_nozzle_count` `["1","6"]`: the right extruder can take nozzles from the rack during a print.

**Not confirmed with a real file.** No sliced H2D or H2C file is in `tests/fixtures` or in the recordings, so the
table above is from the writer's source, not from a file. The first step of any option is to get one or two real
files, sliced on a PC, into the fixtures (anonymised).

## What the printer reports and needs at the start

- **Per extruder** (`device.extruder.info[]`, H2C recording):
  - `id` 0 = right (main), 1 = left.
  - `hnow` is the nozzle it holds now, with `hpre`/`htar` around a change.
  - `snow` is the feeder it is loaded from, as `(unit << 8) | slot`, or `0xFFFF` for none.
- **Per nozzle** (`device.nozzle.info[]`): `id`, `diameter`, `type` (`HS01` standard, `HH01` high flow), `wear`.
  The two mounted ones are id 0 and 1 (on the H2C recording both 0.8 HH01). The rack's are 16–21. An `exist` bit
  mask and `src_id`/`tar_id` describe a nozzle change in progress.
- **Which AMS feeds which extruder.** `ams[].info` is a hexadecimal string:
  - bits 0–3 give the unit type;
  - bits 8–11 give the extruder it is attached to;
  - `0xE` means "behind the filament switch", which can feed both.
  - The H2C recording has one AMS with `info` `"1003"`, so it feeds extruder 0 (right).
  - The external spools are `vir_slot` 255 (right/main) and 254 (left).
  - The app reads `info` today only for the unit count (`ams_exist_bits`), not for the extruder.
- **Start command** (how the OrcaSlicer print dialog fills it):
  - `ams_mapping` is the flat tray number per filament in the file, as the app sends today. An external spool is
    -1 there.
  - `ams_mapping2` is `[{ams_id, slot_id}]`, with 254/255 for the external spools and 255/255 for a filament the
    plate does not use. The app already sends it to H2S, but with -1/-1 for unused.
  - On top of those, `ams_mapping_info` is one entry per filament with a `nozzleId` derived from the file's
    `filament_maps`.
  - Each filament's tray must be on an AMS attached to the extruder the file prints that filament with. A tray on
    the other side cannot reach that nozzle.
  - For the H2C, Bambu Studio also sends a separate **nozzle-mapping request** before the print. It carries
    `filament_seq`, the trays as `(ams_id << 8) | slot`, and per filament `direction` 1 = left / 2 = right,
    `group`, `nozzle_d` and `nozzle_v`, so the printer can plan rack changes. The app has nothing for that.
- **What Bambu Studio checks before a send** (the OrcaSlicer print dialog):
  - per extruder, the file's diameter against the mounted nozzle;
  - flow type (Standard/High Flow);
  - for a rack, that the inventory holds every nozzle the file needs and that a rack slot is free for the swap;
  - "unreliable" or unknown nozzle information means "refresh and try again".
  - OrcaSlicer softened the diameter check to a warning; Bambu Studio blocks.

## What can go wrong

1. **The right size on the wrong side.** The file is sliced for 0.6 mm on the left, but the 0.6 mm is on the right.
   The G-code says which extruder prints what (tool changes, offsets, the right nozzle's shorter X range). The
   app cannot swap sides: that is a new slicing, not a different start.
2. **Left and right confused in our own code.** The slicer counts left first and the printer right first (above).
   A slip sends a 0.6 file to a 0.4 nozzle, which underextrudes and may clog; the reverse overextrudes.
3. **The nozzle was changed since the status was read.** The diameter comes from the printer's own nozzle data
   (RFID or what the user entered on the screen). An unknown or "unreliable" nozzle, `hnow` missing, or a change in
   progress (`src_id` ≠ `tar_id`) must count as unknown.
4. **Flow type.** A file for a standard 0.4 on a High Flow 0.4 (or the reverse) passes a diameter-only check.
   Bambu Studio checks it. We would read `type` HS01/HH01 against the file's `volume_type`.
5. **H2C's rack.** The right extruder can change nozzles during the print, so the mounted nozzle alone does not
   say whether the file fits. The rack must hold what the file needs and must be calibrated, and the printer
   expects the nozzle-mapping request. Getting that wrong stops a print midway or swaps to the wrong nozzle.
6. **Trays on the wrong side.** The material fits, but the AMS is on the other extruder. The printer would wait or
   fail at the first load.
7. **An old file.** A file without `filament_maps` or a per-filament `nozzle_diameter` (older slicer, or a G-code
   without the 3MF) says too little to match by side.
8. **An external spool when there are two.** The app maps "external" to 254. On these models 254 is the *left*
   spool and 255 the right.

## How the app could match

The rule that holds in every option: **per extruder the file uses, the file's diameter (and flow type) must equal
what that same side of the printer holds now. Anything unknown is a refusal with the reason, not a warning.**
"Send anyway" is offered today for a nozzle mismatch. For a side mismatch on a two-nozzle printer it should not
be offered: the cost of a wrong guess is a failed print or a clog, and a re-slice fixes it properly.

- **File side:** `FileProfile` gains `extruders: {left|right: {diameter, flow}}` for the sides the plate uses, from
  `filament_maps` + `nozzle_diameters` (cross-checked against the `filament`/`nozzle` elements), and the filament →
  side map. `nozzle` stays as today for single-nozzle printers.
- **Printer side:** the codec gives `extruders: {left|right: {diameter, flow, reliable}}` from `hnow` → nozzle
  info, and each AMS unit's side from `info` bits 8–11. One function turns the printer's ids into sides and back,
  with tests on the recording.
- **Check:** `check()` takes the printer's sides when the model has two nozzles and compares side by side.
- **Slots:** the slot choice (`slot_rows`) only offers each filament the trays on its own side. The start command
  adds `ams_mapping_info` with the side (`nozzleId`) and Bambu Studio's values for an external or unused filament.

## Options

### A. One side only, exact match (smallest useful step)

Accept a file on an H2D only when the plate uses **one** extruder, and that side of the printer holds the same
diameter and flow type. The trays must be on that side. Refuse a file that uses both sides, and anything on the
H2C's rack side that would need a nozzle change.

- It covers the operator's example when the file prints with the side that has the 0.6 mm.
- A stock "H2D 0.6 nozzle" file whose filament is mapped to the left (0.4 mm) is refused, with "sliced for the
  left nozzle 0.6 mm; the left nozzle is 0.4 mm".
- **Cost:** medium.
  - The parser: `filament_maps`, per-side diameter and flow.
  - The codec: per-side nozzle with flow and reliability; AMS side; external 254/255.
  - The check per side, the slot filter by side, and the start mapping for H2D.
  - Lifting read-only for H2D, behind a printer setting that is off by default.
  - About two days of code and tests, plus hands-on time on a test H2D.

### B. Both sides, the full check

As A, but a file that uses both extruders is accepted when **each** used side matches. The start mapping then
covers both sides' trays.

- **Cost:** A plus about a day. More hands-on cases: the order of tool changes, both AMS sides, and both external
  spools.

### C. Re-slice for the printer as it is

When a source file is sent to an H2D, the app's slicer makes a variant for the printer's **actual** pair, such as
"left 0.4, right 0.6", and puts each filament on the side whose nozzle the chosen quality needs.

- This also fixes case 1 above for source files. A file that is already sliced is still matched as in A/B.
- **Cost:** large.
  - The slicing service would need to build the per-extruder preset and the filament map, which OrcaSlicer's CLI
    does not do for us today.
  - It needs new quality rules per side.
  - It makes a variant per nozzle pair, not per model and nozzle, which touches Projects' "file per printer type
    and nozzle" too.

### The H2C's rack, in every option

Keep the H2C read only until a file can be checked against the rack inventory and the nozzle-mapping request is
understood from a real start made by Bambu Studio. An H2C file that uses only the left extruder (no rack) could
follow A later.

## Recommendation

**Build A first, for the H2D only, then B when A has run on a test printer.**

- A answers the operator's case and keeps every unclear situation a refusal.
- A needs only data the app already receives (plus the AMS side bits).
- A puts the left/right mapping into one tested function before anything depends on it.
- C is worth it only if two-nozzle printers become a real part of the farm.
- The H2C waits for its rack.

## Tests (whichever option)

- **Parser:** real H2D and H2C files sliced on a PC, anonymised into `tests/fixtures`:
  - one filament on the left;
  - one on the right;
  - two filaments, one on each side;
  - an edited preset with 0.4 left / 0.6 right;
  - a High Flow nozzle;
  - a file without `filament_maps`, which must read as "side unknown".
- **Codec, from the H2C recording and edited copies of it:**
  - extruder id 0 → right and 1 → left;
  - `hnow` → diameter and flow;
  - an unknown or rack nozzle;
  - a change in progress;
  - the AMS `info` `"1003"` → right;
  - `vir_slot` 255/254 → right/left.
- **The one left/right mapping function:** both directions and every value.
- **Check:**
  - a match per side;
  - the right size on the wrong side, refused with the reason and no "Send anyway";
  - an unknown side or flow, refused;
  - a file that uses both sides under option A, refused;
  - single-nozzle printers unchanged (the existing tests stay green).
- **Slots:** trays from the other side are not offered, and the external spool maps to 254 or 255 by side.
- **Start command:** `ams_mapping`, `ams_mapping2` and `ams_mapping_info` for one side and for both sides, against
  the encoding in the OrcaSlicer print dialog. Which `nozzleId` value stands for which side has to be confirmed
  on a printer (hands-on case 1), because the dialog converts it in a function not read for this proposal.
- **Queue, print dialog, Projects:** "Any free H2D" picks only printers whose side fits. The dialog and the
  "Does not fit" groups show "left 0.4 / right 0.6". Projects keys a file by nozzle pair when B or C is built.

## Hands-on cases (a test printer, each one with the operator's go-ahead at the time)

The memory note on test printers lists H2S printers for tests but **no H2D**. The H2C there is marked read only /
not for testing. So these cases need a test H2D (and later a test H2C) that the operator names. None of them is
run now.

1. **Read only.** On an H2D with different nozzles on each side, record status as the H2C was recorded. Confirm
   on the screen which id is left and right, what `hnow`, nozzle `info` and AMS `info` say, and both externals.
2. **One side, right.** A small one-filament file sliced to print with the right nozzle, the tray on the right AMS.
   Send from the app and watch the first layer.
3. **One side, left.** The same with the left nozzle and an AMS or external spool on the left.
4. **Wrong side.** The same file with the nozzles' sizes swapped in the printer's settings: the app must refuse
   with the reason, and nothing is sent.
5. **Changed nozzle.** Change a nozzle on the printer (or its setting on the screen), and check that the app sees
   the new diameter before it allows a send.
6. **Option B only.** A two-filament file, one per side: the order of starts, tool changes and both mappings.
7. **H2C, later.** A Bambu Studio start recorded read only, to learn the nozzle-mapping request, before any send
   from the app.

## Open for the operator

- Option A, B or C (recommended: A, then B), and whether the H2D's read-only mark is lifted for it, behind a
  per-printer setting that is off by default.
- Whether a side mismatch should be a hard refusal (recommended) or a "Send anyway" like today's nozzle warning.
- Which H2D can be the test printer for the hands-on cases.
