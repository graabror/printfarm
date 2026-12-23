# A clear reason when a print does not start or stops (plan 2026-12-06)

Roadmap priority 2. Design round with the operator on 2026-12-06. Built 2026-12-06, simulated; not yet verified on a printer. How starts work now: [queue-and-start.md](../features/queue-and-start.md).

## What exists today

The job page shows a note with the error codes and their texts ([hms.py](../../app/hms.py)) in three cases:

| Moment | State or note | Today |
|---|---|---|
| Bambu refuses the start | `START_REJECTED` | The printer's `reason` from the echo |
| The printer stays idle after the start | `NOT_STARTED`, `job.note.possible_cause` | "Possible cause (not proven)" with the codes at that moment |
| The printer stops within 10 min of the start | `job.note.stopped` | "Started, but the printer stopped: Failed", with new codes, and codes from before the start listed separately |

Gaps:
- A print that fails after the first 10 min gets only "The printer reported failed". No code or text is stored, and it is gone once the error is cleared.
- The codes are read at the same moment the state changes. A code that comes a few seconds later is lost.
- The headline is the state ("Failed"), not the printer's reason.
- PrusaLink gives a free text on ERROR and ATTENTION (`PRUSALINK` with the message). It is not shown as the reason.
- The reason is shown only on the job page. The job list shows a "Stopped" chip, and the hold message says only "the previous job failed".

## Decided with the operator 2026-12-06

1. **All four moments get a reason tied to the job:** refused, not started, stopped right after the start, and failed in the middle of the print (new).
2. **Collect codes over a short window.** When the job reaches FAILED, STOPPED, ERROR or ATTENTION, or is not started, the app keeps collecting the printer's codes for a short time (about 15 s) and stores them on the job. Missing data stays unknown: with no code, the reason is "The printer gave no reason".
3. **The headline is the printer's own reason.** One sentence: "The printer stopped: {text}" with the text of the newest code, and the code beneath it. Codes that existed before the start stay under "Already there before the start (probably not the cause)". With several new codes, the first new one is the headline and the rest are listed.
4. **Prusa:** the PrusaLink message is the reason text, without a code.
5. **Where it is shown:** the job page (as today), a short reason next to the chip in the job list, and in the queue's hold message ("Held: the previous job (#123) stopped: Filament ran out. Check the plate, …").
6. **Cancelled is not failed.** Cancelled from the app, or 0300_400C, stays "cancelled" with no failure reason. Where the printer does not say, it stays "failed or cancelled", as today.

Not part of this: the tile on the wall and the Attention page. They already show the printer's current error.

## Build order

1. Store the reason on the job: code, text key and source (Bambu code, PrusaLink message, refusal), from the window after the event. Used for all four moments.
2. Headline and text on the job page; short reason in the job list and the hold message. Texts in en and uk (nb too until Norwegian was dropped, 2026-12-18).
3. The simulator gets the cases: filament runout, cancelled from the screen, missing or wrong plate, file refused at the start, and an error with no code.

Built: `REASON_NOTES`, `_set_reason`, `_grow_reason` and `why` in `app/domain/jobs.py`; the error text through `Translator.dynamic["reason.error"]` (`app/web/app.py`); the simulator scenarios `start_failures` and `start_failures_prusa` (`app/adapters/sim/scenarios.py`, printers `sim-p2s-fails` and `sim-coreone-fails` in `config/sim-fleet.json`); tests in `tests/test_start_failure_reason.py`.

Tests: one simulated test per moment and per case, a code that comes late, codes from before the start, cancelled versus failed, Prusa message, no code (unknown).

## Hands-on at the next visit

Provoked once per case on a test printer with the operator's go-ahead, results in [compat-matrix.md](../compat-matrix.md):
- Filament runout right after the start (Bambu and Prusa).
- Cancel on the printer's screen (P2S has 0300_400C; is there a code on the others?).
- Missing or wrong plate on a Bambu with plate detection (H2S or P2S).
- A file refused at the start (wrong nozzle or model, sent with "Send anyway"): the printer's refusal reason.
