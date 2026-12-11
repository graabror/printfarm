# Plan for the next visit: hands-on tests

Six tests on test printers, about half a day. They are the ones where a mistake gives a wrong print, or where the code is new and only simulated. The rest of the list in [roadmap.md](../roadmap.md) is sorted there as seen in operation (counted as tested, operator 2026-12-11) or deferred (operator 2026-12-06).

Rules for the day:

- Prints are started only on the test printers named here, and the operator gives the go-ahead for each start.
- The VM is the live instance. The tests run against it, in the browser, while the farm is in operation. No second app is connected to the printers.
- Each result is written in the Result column the same day, then copied to [checklist.md](checklist.md) and [compat-matrix.md](../compat-matrix.md) as verified on printer, partial or open.
- A test that goes wrong is stopped and noted. It is not fixed on the spot unless the fix is a setting.

## Before the visit

| # | What | Who | Done |
|---|---|---|---|
| P1 | The VM runs the version that is to be tested, and `scripts/smoke_test.py` passes | Claude | |
| P2 | A PC with OrcaSlicer is at hand; note the Orca version | Operator | |
| P3 | Test files in the archive, in the folder "Visit tests" (see below) | Claude | 2026-12-06 |
| P4 | P1S with AMS and P2S test printer: two AMS slots loaded with different colours. H2S with AMS: two materials loaded. One external spool ready for P1S and H2S | Operator | |
| P5 | An almost empty spool, or a spool that can be cut, for the runout case on one Bambu and one Prusa | Operator | |
| P6 | The test printers are idle with a clean plate, and nobody else has a job queued on them | Operator | |
| P7 | The firmware version of each test printer is read from the app and noted in the table at the bottom | Claude | |

## Test files (P3, in the archive on the VM since 2026-12-06)

All are in the folder "Visit tests", except the two older Prusa files.

| File | For | Note |
|---|---|---|
| `visit-cube-20mm.stl` | Tests 1, 2, 3, 6 | Source file. Sliced by the app in PETG and PLA for H2S 0.4 and 0.6, P1S 0.6, P2S 0.6, CORE One 0.4 and MK4S 0.4: twelve variants, listed on the file's page |
| `visit-too-large-400mm.stl` | Test 5 | A 400 mm cube. Not sliced yet: the failing slice job is step 5.1 |
| `visit-two-colour-P1S-0.6-PLA.gcode.3mf`, `…-H2S-0.4-…`, `…-P2S-0.6-…` | Test 4 | Two 20 mm cubes, one per filament (white and black PLA), so the filament changes on every layer. Sliced with OrcaSlicer 2.5.2 in the slicer image, outside the app. The app reads model, nozzle and both filaments |
| `mk4s.bgcode` (in the archive root) | Test 6.2 | MK4S, 0.4 mm, PETG. The operator confirms that it is from PrusaSlicer |
| `xl-testkube-orca.gcode` (in the archive root) | Test 6.4 | From before the app could slice for the XL 2T. The two failed slice jobs for XL 2T on the cube's page are from then |

Found while making them:

- **Nozzles:** the farm reports only 0.6 mm on P1S and P2S, so there are no 0.4 mm variants for them. The nozzle on each test printer is checked before the first start.
- **Material:** the two-colour files are PLA in both slots. Step 4.3 (two materials on the H2S) uses the H2S file with whatever two materials are loaded; the app's material check then says what does not match.
- **XL 2T:** OrcaSlicer has no profile for it. From the version after beta.10.237 the app slices it with the XL 5T profile, using head 1. When that version is on the VM, the cube is sliced for XL 2T and step 6.4 gets one more line: a file the app has sliced.

## Order of the day

The order keeps the printers busy in parallel: a print is started on one printer while the next test is prepared on another. Times are estimates.

### 1. Transfer and start after firmware 8.0.2 (15 min)

Printers: CORE One test and CORE One test 2.

| # | Step | Expected | Result |
|---|---|---|---|
| 1.1 | Send the sliced cube from the archive to CORE One test, with start | Transferred, start requested and print confirmed appear as separate states; the printer prints | |
| 1.2 | The same on CORE One test 2; cancel from the app after the first layer | The job ends as cancelled, and the printer is idle | |

The print on CORE One test runs on while test 2 starts.

### 2. Print a file the app has sliced (45 min, mostly waiting)

Printers: P1S test printer and CORE One test 2.

| # | Step | Expected | Result |
|---|---|---|---|
| 2.1 | Request the cube STL on "any idle printer", model P1S, PETG | The slice job is done, a variant is in the archive, and the queue starts it on the P1S test printer after the go-ahead | |
| 2.2 | The same for CORE One | As 2.1, on CORE One test 2 | |
| 2.3 | Look at both prints when they are done | Right size, right plate temperature for the material, no error on the screen | |
| 2.4 | Queue the `.gcode.3mf` from 2.1 for another model (P2S test printer) | The app slices again for the P2S without anyone asking, and the variant is used | |

Seen in passing, noted but not tested on their own: the print stage on the tile ("Heating bed", "Levelling bed"), the file image, and the job page updating in place.

### 3. The printer's reason when a start fails (60 min)

Design: [start-failure-reason.md](../design/start-failure-reason.md). One case at a time. For each, note the text in the job list and in the hold message of the queue, and the code the printer gave.

| # | Case | Printer | Expected | Result |
|---|---|---|---|---|
| 3.1 | Cancel on the printer's screen right after the start | P2S test printer | "The printer stopped: …" with the text for 0300_400C | |
| 3.2 | The same | P1S test printer, H2S test printer, CORE One test | A reason is shown; note whether the printer gives a code | |
| 3.3 | Missing plate, plate detection on | H2S test printer or P2S test printer | The printer's plate error as the reason; the job is held, not started again | |
| 3.4 | Filament runout right after the start | One Bambu (P1S test printer) and one Prusa (CORE One test) | The runout text as the reason while the printer waits; the job goes on after the spool is changed | |
| 3.5 | A file for the wrong nozzle or model, sent with "Send anyway" | P1S test printer and CORE One test 2 | The printer's refusal reason, or "no reason given" if it gives none | |

The operator decides for each case whether it is worth the filament and the time. A case that is skipped stays open.

### 4. Multi-filament with AMS (60 min)

The risk here is the wrong filament in the print, so each start is checked on the printer's screen before the first layer.

| # | Step | Printer | Expected | Result |
|---|---|---|---|---|
| 4.1 | Two AMS filaments, the two-colour file | P1S with AMS | The printer uses the slots the app chose | |
| 4.2 | AMS + external spool | P1S with AMS | Accepted; note whether `-1` is accepted and whether `254` is the right value for the external spool | |
| 4.3 | Two materials | H2S with AMS | `ams_mapping` + `ams_mapping2` accepted, the chosen slots used; note the external spool value (254 or 255) | |
| 4.4 | Two AMS filaments | P2S test printer | The chosen slots used | |
| 4.5 | One slot for two filaments in the file | P2S test printer | Note whether the printer allows it, and whether the colour limit (ΔE) in the app needs adjusting | |

Each print is cancelled after the first colour change, unless the operator wants the part.

### 5. Manual slicing when automatic slicing fails (30 min)

Design: [manual-slicing.md](../design/manual-slicing.md), part A.

| # | Step | Expected | Result |
|---|---|---|---|
| 5.1 | Request the too-large STL for a P1S | The slice job fails with a clear error, and "Open in OrcaSlicer" is shown | |
| 5.2 | Download the project and open it in OrcaSlicer on the PC | It opens with the printer, process and filament the app chose; note the Orca version | |
| 5.3 | Scale the model down, slice, export, and use "Upload sliced file" on the failed job | The job shows as sliced by hand, and the queue goes on with the variant | |
| 5.4 | Go-ahead, and the queue prints it on the P1S test printer | The print starts | |
| 5.5 | The same with a Prusa profile (CORE One test 2), down to the upload | The project opens with the Prusa profiles, and the upload is accepted | |
| 5.6 | Upload a file sliced for the wrong model on a failed job | Refused with the reason | |

Steps 5.1–5.3 need no printer and can be done by the operator before the visit.

### 6. Prusa MK4S and XL 2T (30 min)

Printers: prusa-mk4 and prusa-xl.

| # | Step | Expected | Result |
|---|---|---|---|
| 6.1 | Status, temperatures and job in the app against the printer's screen | They match | |
| 6.2 | MK4S: transfer and start of the PrusaSlicer file, then pause, resume and cancel from the app | Each command is confirmed by the printer's status | |
| 6.3 | MK4S: the same with a file the app has sliced with OrcaSlicer | As 6.2 | |
| 6.4 | XL 2T: a one-head file is accepted and starts; pause, resume, cancel | As 6.2; note what PrusaLink reports per head | |

## Firmware on the day

| Printer | Model | Firmware |
|---|---|---|
| P1S test printer | P1S | |
| P1S with AMS | P1S (AMS) | |
| H2S test printer | H2S | |
| H2S with AMS | H2S (AMS) | |
| P2S test printer | P2S (AMS) | |
| CORE One test | CORE One | |
| CORE One test 2 | CORE One | |
| prusa-mk4 | MK4S | |
| prusa-xl | XL 2T | |

## After the visit

- Copy the results to [checklist.md](checklist.md) and [compat-matrix.md](../compat-matrix.md), with simulated and verified on printer on separate lines.
- Each failed or skipped case becomes a line in [roadmap.md](../roadmap.md) with what is left.
- The values found in test 4 (`-1`, 254 or 255) are written into [features/](../features/) and the code is adjusted if they differ from what is built.
