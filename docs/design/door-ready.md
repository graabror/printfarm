# The door as the ready signal (design 2026-12-08)

**Status:** design decided with the operator on 2026-12-08. Built 2026-12-08 for normal operation, simulated: [features/door-ready.md](../features/door-ready.md). In a project the door releases the printer, but the plate still needs a verdict. This changes when a print may start, so it was proposed
first ([CLAUDE.md](../../CLAUDE.md)) and built after the operator's OK.

## The idea

When a print is finished, someone opens the printer's door, takes the part off, and closes the door. If the printer
reports its door, the app can see that cycle and take it as **"the plate is cleared"**, with no tap on a screen.

It belongs with the Projects design (branch `claude/projects-design-a2c514`, not merged when this was written; Projects was built in 1.0.16, [features/projects.md](../features/projects.md)), where the operator taps
**Accepted** or **Rejected** on a finished printer to clear it and let the next plate start. The door cycle would
stand in for that tap. It also has a smaller use in normal operation without Projects ([below](#normal-operation-without-projects)).

Decided by the operator before this design:

- The feature is **optional, per printer, off by default**, and offered only for models where the door is seen
  reported.
- A door **opened and then closed on a FINISHED printer means cleared, at once.** In Projects it counts as
  **Accepted**; **Rejected** can be set afterwards.

## Measurements (2026-12-08)

Read-only: the app's capture script (`scripts/capture_bambu.py`: subscribe, `pushall`, `get_version`, nothing else)
and a PrusaLink probe that only sends `GET`. No print was started and no command was sent. Each printer was approved
by the operator in the session, and the operator opened and closed the doors by hand while the recording ran. The
recordings are stored anonymised outside Git.

### Bambu H2S (firmware 01.03.00.00), idle after a failed print

The operator opened the door three times. Every open and close showed up in the field **`stat`**, a hex string, as
bit **`0x00800000`**:

| Opened | Closed | Open for | `stat` open / closed |
|---|---|---|---|
| 13:50:38 | 13:50:51 | 13 s | `640A48000` / `640248000` |
| 13:50:55 | 13:50:59 | 4 s | same |
| 13:51:04 | 13:51:39 | 35 s | same |

- **Speed:** the printer pushed a status about every 1.2 s while idle (181 messages in 240 s), and each change came
  in the next message. Seen within about 1–2 s.
- **`home_flag` did not change.** The forum reports that a door bit lives in `home_flag` (X1 series) do not apply
  to the H2S.
- **No HMS code on an idle printer.** The code `HMS_0300_9600_0003_0001` "Front door open", which the live app
  shows on H2S printers, comes only while printing. `stat` is the signal to use.
- The earlier full recordings in `tests/fixtures/bambu/real/` (H2S, H2C, P2S, all with the door closed) have the bit
  cleared, which agrees.

### Bambu P2S (firmware 01.03.00.00), printing

The operator opened the door three times during a print (the first was already open when the recording started).
The same bit in **`stat`** changed, and while printing the HMS code `HMS_0300_9600_0003_0001` "Front door open"
came about 1 s after the bit and went away when the door closed:

| Opened | Closed | Open for | `stat` open / closed |
|---|---|---|---|
| before 13:55:16 | 13:55:25 | at least 9 s | `1001040A08070` / `1001040208070` |
| 13:55:28 | 13:55:30 | 2 s | same |
| 13:55:32 | 13:55:43 | 11 s | same |

- **Speed:** about one status message a second while printing; each change came in the next message.
- The print did not pause, as expected for a P2S with default settings.
- Not measured on a P2S that is finished or idle. The H2S shows the bit works without a print running, and the
  bit is in the same place; the operator chose to offer the P2S on that basis (2026-12-08).

### Prusa CORE One (firmware 8.0.2, PrusaLink 2.1.2), printing

The operator opened the door several times during a print. PrusaLink showed **no change**: `/api/v1/status`,
`/api/printer` (with its `state.flags`), `/api/v1/info`, `/api/version`, `/api/v1/storage` and `/api/settings` have no
door field, and nothing else changed than the Z height. The print did not pause either, so the door sensor on this
printer is off or not calibrated. `/api/v1/cameras` and `/api/connection` answer 404.

Whether the CORE One's door reaches Prusa Connect (the cloud) was not checked; printfarm does not use the cloud.

### Per model

| Model | Door reported to printfarm | Field | Speed | Offered |
|---|---|---|---|---|
| H2S | **Yes**, measured | `stat` bit `0x00800000` | ~1–2 s | Yes |
| P2S | **Yes**, measured while printing | `stat` bit `0x00800000` (and the HMS code while printing) | ~1 s | Yes |
| H2C | Not measured (only a read-only and a production printer in the farm). The full recording has `stat` in the same form | probably `stat` | | No, until measured |
| P1S | No: the P1S has no door sensor | | | No |
| CORE One / CORE One L | **No**, measured on a CORE One: PrusaLink has no door field | | | No; measured again on new firmware |
| MK4S, XL | No door | | | No |

The list of models the setting is offered for is a fixed list in the code, extended only after a measurement like
the ones above. A new firmware can move the bit; the measurement is repeated when firmware changes, and a printer
whose door never changes state while it is printing with the door warning shown is reported in the event log
(see [Risks](#risks)).

## Would the printer itself stop a bad start?

The operator asked whether a printer's own checks would still stop a start onto a plate that was not cleared.
Honestly, per model:

- **H2S, H2C, P2S:** the build plate detection checks that a plate is there and of the right type (a marker on the
  plate, read by a camera). As far as we know it does **not** check that the plate is empty. Other camera checks
  (first layer, spaghetti) may stop a print after the start, but only after the nozzle has met the old part.
  printfarm does not use camera checks and does not rely on them. On one of the test printers the toolhead camera is
  reported as not in place right now, which shows how little to lean on them.
- **P1S:** no door sensor and no empty-plate check.
- **CORE One:** no empty-plate check.

So the door cycle is a **convenience signal, not a safety check.** If someone opens and closes the door without
clearing the plate, the next print starts onto the old part. That is the main risk, and the reason the feature is
off by default and per printer.

## The design

### The setting

- Per printer, under the printer's settings: **"Door means the plate is cleared"**, off by default. Shown only for
  models in the measured list; for others the row is not shown.
- Can be set for several printers at once, like other per-printer settings (selection, rack, row).
- **Per printer type as a group** (operator 2026-12-08): the setting can also be turned on for a whole model, such
  as "all H2S". Proposal for how the two levels meet: the printer's own setting has three values, **As the model**
  (the default), **On** and **Off**. A printer added later follows its model, so a farm that wants it on every H2S
  sets it once. The printer's panel says where the value comes from ("On, from H2S").
- Under Settings › Start rules, one value: **"The door must be open at least"**, 5 s by default. Explained in
  [configuration.md](../operations/configuration.md) when built.

### What counts as a door cycle

All must hold:

1. The setting is on for the printer.
2. The printer is **FINISHED**, and has been since before the door opened. A door opened during the print and closed
   after it does not count; nor does a door that was already open when the print finished.
3. The app saw the door **closed, then open, then closed**, in fresh status from one connection. After a restart of
   the app or a lost connection, the door state starts as unknown and a cycle needs a new closed → open → closed.
4. The door was open **at least the minimum time** (5 s). A brief look or a knock does not count.
5. The printer is still FINISHED, connected and fresh when the door closes.

Then the app records **"Plate cleared by the door"** at the closing time.

### What it does

**With Projects:** the same as tapping **Accepted**: the verdict, the release (`PrintRequests.release`) and the
ready flag. The plate's verdict is marked as set by the door (`verdict_auto`), so the plate log tells it apart from a
tap.

**Rejected afterwards:** the tile shows "Cleared by the door 14:02 · Accepted" with **Rejected** and **Undo** for
the undo window. **Rejected** changes the verdict and keeps the printer ready (the plate is cleared either way).
**Undo** removes the verdict and the ready flag, and puts back the hold if there was one. After the window, the
verdict can be corrected on the job page, as for a tap.

**The undo window** for a door cycle is longer than for a tap: **30 s** instead of 10 s, so the person at the printer
can turn to the screen. The pull waits for the window, as it does for a tap.

**A failed or cancelled plate** is Rejected by itself in Projects, and still needs clearing. A door cycle after
FAILED or CANCELLED clears it the same way (Rejected stays).

### Normal operation without Projects

Today a finished print sets no hold: the printer can take a new send, and the print dialog warns "Has the part been
removed from the plate?" (`send.warn.finished`). After a failed or cancelled job from the app, the printer gets a hold
that the operator releases.

With the setting on:

- After a door cycle on a FINISHED printer, the **"Has the part been removed?" warning is not shown**: the app has a
  signal that it was. The tile shows "Cleared by the door 14:02" until the next start.
- A door cycle after a failed or cancelled job **releases the hold** (`PrintRequests.release`, with the door as the
  reason in the log). The failure reason stays on the job and on the tile until the next start.
- Nothing starts by itself because of the door: in normal operation a send still comes from a person.

### Shown and logged

- **Tile:** "Cleared by the door 14:02" with **Undo** during the window (and **Rejected** in Projects). Afterwards a
  small mark until the next start.
- **Job:** an event on the finished job: "Plate cleared by the door: opened 14:02:10, closed 14:02:22 (12 s)".
- **Audit log:** `door_cleared`, by `system`, with the printer and the job. An undo is logged with who undid it.
- **Projects plate log:** the verdict marked "by the door", with the time.

### In the code (when built)

- Bambu codec: read `stat` (hex string) and set a new status field `door_open` (bool) for models in the measured
  list. Unknown elsewhere; never guessed.
- A small watcher per printer that tracks the cycle with the rules above, on the status updates the manager already
  gets. No new connection, no new request to the printer.
- The simulator gets a door: a scenario that opens and closes it after a finished print, also a short open, an open
  across the finish, and a lost connection in the middle.
- Tests from the real recordings: the H2S capture with door changes is anonymised, approved by the operator and added
  to `tests/fixtures/bambu/real/`.
- Texts in `en.json` and `uk.json` (`nb.json` too until Norwegian was dropped from the app, 2026-12-18).

## Risks

| Risk | What limits it |
|---|---|
| The door is opened and closed without clearing the plate (a look, a part left behind, a person cleaning) | Off by default and per printer; minimum open time; tile with Undo; the event on the job. Not a safety check: said plainly in the setting's help text |
| Part of a plate cleared (several parts, one left) | Same as above. The door cannot tell |
| Firmware moves or drops the bit | Measured list per model; the reading is tested against real recordings; a printer that shows the "Front door open" HMS while printing but never a door change in `stat` is flagged in the event log so the setting can be turned off |
| A door removed or broken | A door that never changes gives no cycle: the printer just waits for a tap, as today |
| Lost contact during the cycle | The cycle starts over after reconnection; nothing is guessed |
| Restart of the app | The door state starts unknown; a cycle needs a fresh closed → open → closed |
| A print runs while the app is down or out of contact, after a clear | The clear stores the state, job name, file and plate; when the printer shows anything else, the clear is dropped (review 2026-12-08). The same file and plate printed again unseen is not caught |

## Decided with the operator 2026-12-08

1. **After FAILED or CANCELLED** a door cycle also releases the hold. The failure reason stays on the job and on the
   tile until the next start.
2. **Undo window:** 30 s for a door cycle. The next plate is pulled when it has passed.
3. **Minimum open time:** 5 s, changeable under Settings › Start rules.
4. **Without Projects:** a door cycle on a finished printer removes the "Has the part been removed?" warning.
5. **CORE One and CORE One L:** left out. Measured again when PrusaLink or the firmware is updated.
6. **P2S:** offered now, without a separate check on a finished P2S. The bit is the same as on the H2S, which was
   measured idle.
7. **Per printer type:** the setting can be set for a whole model, as described under [The setting](#the-setting).

The operator gave the OK to build on 2026-12-08.
