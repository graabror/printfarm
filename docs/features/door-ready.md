# The door as the ready signal

A door opened and then closed on a finished printer tells the app that the plate has been cleared. Decided with the
operator on 2026-12-08; the design, the measurements and the reasons are in
[design/door-ready.md](../design/door-ready.md). Built 2026-12-08, simulated; not yet tried on a printer.

## Which printers

Only models where the door was seen reported (read-only measurement, 2026-12-08):

| Model | Door read from | Offered |
|---|---|---|
| Bambu Lab H2S, P2S | `stat` bit `0x00800000` (`app/adapters/bambu/codec.py`, `DOOR_MODELS`) | Yes |
| H2C | not measured | No |
| P1S | no door sensor | No |
| CORE One, CORE One L | PrusaLink has no door field | No, measured again on new firmware |
| MK4S, XL | no door | No |

A model joins `DOOR_MODELS` only after the same measurement. The status field is `door_open` (True = open); it is
unknown for every other model.

## The setting

Off by default.

- **Per printer type:** Settings › Start rules, "The door means the plate is cleared": one box per offered model.
- **Per printer:** the printer's settings, a choice of **As the printer type** (the default), **On for this printer**
  and **Off for this printer**. A printer added later follows its type.
- **The door must be open at least** 5 seconds (Settings › Start rules, 1–600).

Stored in the `settings` table (`door_ready`, and `door_open_min_s` in the start rules), so no schema step.

## What counts

All must hold (`app/domain/door.py`, `DoorWatch.on_status`):

1. The setting is on for the printer.
2. The printer shows a print that has ended (FINISHED, FAILED or STOPPED), and did so before the door opened. A door
   opened during the print, or already open when it ended, does not count.
3. The app saw the door closed, then open, then closed, in one connection. After a restart of the app, a lost
   connection, or turning the setting on, the door must be seen closed first.
4. The door was open at least the minimum time.

## What it does

- **Cleared:** the tile shows "Cleared by the door 14:02", the job gets an event with the times, and the audit log
  `door_cleared`. The state is kept in `settings` (`door_clears`) until the printer starts a print again.
  It also ends when the printer shows another ended print than at clear time (a different state, job name, file
  or plate: a print ran while the app was down or out of contact), and when the door is turned off for the
  printer. The same file and plate printed again unseen cannot be told apart; the clear then stays.
- **The send warning** "Has the part been removed from the plate?" is not shown while the printer stays finished
  and cleared.
- **Undo** on the tile for 30 seconds (`POST /api/printers/{id}/door-undo`, operator). Undo removes the cleared mark,
  and a hold stays.
- **The hold** after a failed, cancelled or early-stopped job from the app is released when the 30 seconds have
  passed (`released_by = 'door'`, event "Printer released for the queue: the door showed the plate was cleared").
  Other holds (an unresolved start, failed transfers, another print, lost contact) still need a person.
- Nothing starts because of the door. In a project the door releases the printer but does not set a verdict:
  the plate still needs **Accepted** or **Rejected** ([projects.md](projects.md#with-the-door-as-the-ready-signal)).

## Not a safety check

No model checks that the plate is empty before a start. A door opened and closed with the part still inside lets the
next print start onto it. That is why the setting is off by default, needs a minimum open time and has Undo.

## Verified

- Simulated: the simulator printer "H2S door (simulated)" (`door_ready` scenario) finishes a job, opens the door for
  2 s (does not count) and then for 8 s (counts). Tests in `tests/test_door_ready.py`: reading `stat` from the real
  values, the setting per type and per printer, the short look, the open across the finish, the unknown door, undo,
  the release of a failed job's hold after the window, a hold that is not released, and a restart.
- On printer: the door field measured on H2S and P2S, and its absence on CORE One (2026-12-08). The feature itself
  is not tried on a printer yet.
