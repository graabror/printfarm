# Multi-filament with AMS

How a file with several filaments is mapped to AMS slots on Bambu printers. Started from beta wish #23 (2026-12-04).

## Scope

- Bambu P1S, P2S, H2S and H2C with an AMS, and the H2D, H2D Pro and X2D (assumed, not tried on a printer). Files with one filament are handled as before, with one feeder.
- Not included: Prusa (MMU/INDX), remaining amount in the AMS, consumption per filament in the stock, and re-slicing to change colours.

## The file

`FileProfile.filaments` (`app/files/profile.py`) has one row per filament used on the plate, from `slice_info.config`: `id` (1-based, as in the slicer), `type`, `color` (`#rrggbb`) and `used_g`. Filaments with zero consumption are left out. Missing values are unknown. The file panel shows the filaments.

Files uploaded before 2026-12-04 have no filament list and still count as `multi_material`. They must be uploaded again.

## Mapping: filament → slot

`app/domain/slots.py` gives one row per filament: the chosen slot (`ams:N` or `external`; `app/domain/feeders.py` names the slots: an AMS with four slots, unit 0–3, is `ams:0`–`ams:15`, and an AMS HT, unit 128–135 with one slot, is `ams:512`–`ams:540`, "AMS HT 1"–"AMS HT 8", on every Bambu model), the match (`exact`, `color_off` or `none`) and whether the printer has confirmed the slot content.

- Each slot is used once.
- Only a slot with a spool in it can be chosen, automatically or by hand. The printer reports empty slots too (no type), and they are shown on the tile as "–", but they are never offered in the print dialog and never matched, not even to a filament without a type in the file (2026-12-11).
- Colour distance is ΔE in Lab (CIE76), limit 20.
- Order of preference: the feeder set on the job, the active feeder, AMS slots in order, the external spool. `exact` first, then `color_off`.
- An AMS exists when the printer reports `ams_units > 0` (from `ams_exist_bits`), or else reports `ams:` slots. A printer without an AMS does not fit a file with several filaments.

The printer **fits** when every filament is `exact`. A colour deviation, an unknown colour, another material or a slot chosen by hand gives a **warning** the operator must confirm. A filament with no slot means the operator chooses a slot in the print dialog.

## Print dialog, job and queue

- The print dialog shows a table per printer: the file's filament, the chosen slot and whether it fits. A slot can only be chosen once.
- The job stores the mapping in `jobs.slots`, with who chose it. `jobs.feeder` is the slot of the first filament.
- **Before the start** the slots are checked again against the latest status, under the start lock. If a slot has changed, the start is stopped with "The slots have changed since the send". "Send anyway" cannot override these checks.
- "Any free printer" sends only with an exact match on every filament. Otherwise it says which filaments are missing, for example "No free printer has PETG black and ASA red loaded".
- The job log gets one event per filament at the start.

## The start command

- `use_ams` is true when at least one filament comes from the AMS. `ams_mapping` has one value per filament in the file in `id` order: the slot number 0–15 (an AMS HT: its unit id, 128–135), `-1` for unused filaments, and for the external spool in a mixed job `254` on P1S and P2S.
- **H2S and H2C** (and the H2D, H2D Pro and X2D, assumed since 2026-12-22) get Bambu Studio's form, also with one filament (operator 2026-12-11, after the H2C test): `ams_mapping` has `-1` for the external spool, and `ams_mapping2` (`[{"ams_id", "slot_id"}]`) says which: AMS slot N becomes unit N // 4, slot N % 4; the external spool becomes `ams_id` 255 (H2S, and the right spool on H2C) or 254 (the left spool on H2C), slot 0; unused filaments become 255/255. Verified on H2C 2026-12-11; on H2S not yet. P1S and P2S send only `ams_mapping`. The form is one switch, `STUDIO_FORM_MODELS` in `app/domain/slots.py`: if the first H2S starts on the farm stop at the first filament change, taking H2S out of it brings back exactly the H2S start commands from before (254 for the external spool, -1/-1 for unused filaments in `ams_mapping2`, no `ams_mapping2` with a single feeder); a test holds them byte for byte. H2C, H2D, H2D Pro and X2D need the form and stay in it.
- **Two extruders** (H2C): each filament is fed from the side of its extruder, and the right extruder gets the printer's nozzle mapping first: [two-extruders.md](two-extruders.md).
- A confirmed transfer is not a confirmed start. If the printer starts with another slot than chosen, the job is not cancelled; the deviation is shown on the tile and the job page.

## Simulator

`config/sim-fleet.json`: `idle_ams` (P1S with four AMS slots), `idle_no_ams` (P2S), `sim-h2s-ams` (H2S with four AMS slots) and `sim-h2c` (H2C with two extruders, an AMS on the right and both external spools).

## Verified

- Simulated: mapping, colour deviation, no match, two filaments with the same material, unknown colour, no AMS, unused filaments, `ams_mapping`/`ams_mapping2`, the stop when slots change, and that an empty slot is never chosen or offered (`tests/test_slots.py`).
- Verified on printer: the H2C start form with `ams_mapping2` (2026-12-11, see "The start command"); not yet on P1S, P2S or H2S. Open tests and questions are in [roadmap.md](../roadmap.md): the value for the external spool (254 or 255, P2S and H2S report 255), whether `-1` is accepted, whether H2S accepts `ams_mapping2`, whether Bambu allows one slot for two filaments, and the ΔE limit.
