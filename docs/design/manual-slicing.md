# When automatic slicing fails: better errors and manual slicing in OrcaSlicer (plan 2026-11-26)

The operator chose A + C on 2026-11-26: explain the error better (C, built), and let the user fix it in their own OrcaSlicer and upload the result again (A: built 2026-12-06). OrcaSlicer in the browser (noVNC) is postponed. How slicing works now: [slicing.md](../features/slicing.md).

## Starting point

- The slicer service (`slicer/printfarm_slicer/orca.py`) turns an Orca error into a short code with `ERROR_HINTS`. The error text is stored in `slice_jobs.detail`.
- The app can fail before the slicer runs: `no_printer_profile`, `no_process_profile`, `no_filament_profile`, `source_missing`, and afterwards `archive_refused`. The slicer service also answers `no_process_profile` when it is asked to slice from scratch without a process profile.
- The queue (`app/domain/requests.py`) does not retry by itself. The send waits with "Slicing for {model} failed", and the operator slices again from the file page.
- The queue finds a finished variant through `slice_jobs.result_id` (`variant_for`). A file uploaded by hand is not linked to the source file or the slice job, so the queue does not find it.

## C. Better errors (built 2026-11-26, simulated)

- `ERROR_HINTS` builds on OrcaSlicer's own list of command-line errors (`cli_errors` in `src/OrcaSlicer.cpp`, v2.5.2, from the source tarball we ship), with codes such as `too_large`, `too_complex`, `partly_outside`, `not_inside`, `arrange_failed`, `collision`, `invalid_settings`, `plate_type`, `empty_model` and `write_failed`. Everything else is `slicer_failed`. The specific texts are matched first, so "slicing time exceeds the limit" is not read as `too_large`.
- When Orca's message is general ("incorrect slicing parameters", "Failed slicing the model"), the last line of the log, where Orca writes the real reason, is added. Paths from the job folder are removed.
- The file page shows the explanation, one next step (`slice.fix.*`, for example "Choose a larger printer model, or scale or rotate in OrcaSlicer") and "Show the slicer's message" folded. The queue's message says "Fix the error on the file", and the send links to the file. The texts exist in en, nb and uk.
- Found in the Orca source: `result.json` is written only on Linux (on a Mac the last error line in the log is used). `--arrange 1` does not rotate the model without `--allow-rotations`; that is on since 2026-11-26 (rotation around Z only, not when the 3MF project is kept).

## A. Open in OrcaSlicer and upload again (built 2026-12-06, simulated)

1. **Download the project.** A failed slice job shows "Open in OrcaSlicer". It downloads a `.3mf` with the model and the profiles the app chose (printer, process, filament). The user opens it, fixes the error, slices and exports.
   - The slicer makes the project file when slicing fails: the same command without `--slice` and without arranging. Tried against the real Orca 2.5.2 on 2026-12-06 (see below): it works, and the profiles are embedded.
   - Fallback if that does not work, or if the error came before the slicer ran: download the source file and show the names of the profiles to choose.
2. **Upload the result.** Next to it, "Upload sliced file". The upload goes through the normal profile check in the archive, and must also fit the job's model, nozzle and material, or it is rejected with a reason.
3. **Link to the job.** An accepted file gets `files.source_id` = the source file and `slice_info` with `"slicer": "manual"`, who uploaded it and when. The slice job becomes `done` with `result_id` = the file and a mark that it was sliced by hand. The queue then finds the variant and goes on, and the log shows that the app did not slice it.
4. **No new shortcuts to the printer.** The file goes through the same flow as today: file check → transfer → plate confirmation → start. The rules for starts and unresolved start outcomes do not change.

Decided with the operator 2026-11-26:
- Only operators can download the project and upload a file sliced by hand.
- Which Orca version the users have is unknown, so both ways are built: the project file and the fallback.
- A variant sliced by hand is reused like any variant the next time the same file, model, nozzle and material are queued.

## Project export tried against Orca 2.5.2 (2026-12-06)

Run in the slicer image on the VM (`printfarm-slicer:0.4.0-beta.1.102-g1a412a7`) with `docker run --rm` in a scratch folder, removed afterwards; the slicer in operation was not touched. Profiles: Bambu Lab P1S 0.4 nozzle, 0.20mm Standard @BBL X1C, Bambu PETG Basic @BBL X1C, Textured PEI Plate. Models: a 20 mm cube and a 400 mm cube (too large for a P1S).

| Run | Result |
|---|---|
| Today's command on the 400 mm cube (`--arrange`, `--slice 0`) | Fails as expected (return code 206) |
| The same without `--slice` and without arranging, `--export-3mf project.3mf`, 400 mm cube | Return code 0, a 14 kB project file |
| The same for the 20 mm cube | Return code 0 |
| The cube project sliced again the way the app slices a kept 3MF project (`keep_project`: only the printer and filament given, `--slice 0`) | Return code 0, `plate_1.gcode` in the result |

What the project file holds: the model, `Metadata/project_settings.config` with all 760 settings flattened (printer, process and filament), and the profile names in `printer_settings_id`, `print_settings_id` and `filament_settings_id`. The plate type the app sets comes along. The model is exported even when it does not fit, so the user can fix it. `inherits_group` is empty: the settings are not linked to the system profiles in the file. Orca on a PC will likely show them as the project's own settings, not as the system profiles; that is the same as when a project is shared between users.

**Choice:** the project file is the main way. The fallback (the source file and the profile names) is kept for errors before the slicer runs (`no_printer_profile`, `no_process_profile`, `no_filament_profile`, `source_missing`).

Still open: opening the file in OrcaSlicer on an ordinary PC (other versions than 2.5.2), and a Prusa profile (the same mechanism, not tried). Both at the hands-on test.

## Order and tests for A

1. Try the project export against the real Orca 2.5.2 in the slicer image; choose between the project file and the fallback. **Done 2026-12-06: the project file.**
2. A2–A3: upload linked to the slice job, and the queue goes on. **Built 2026-12-06** (`SliceService.attach_manual`, `POST /slice-jobs/{id}/manual`, migration 32 with `manual_by` and `manual_at`, tests in `tests/test_manual_slicing.py`). A file whose fit is unknown is let through, since it is checked against the printer before it is sent.
3. A1: download of the project. **Built 2026-12-06**: the slicer service keeps the project when slicing fails (`OrcaRunner.project_command`, `GET /slice/{id}/project`), the app fetches it (`SliceService._fetch_project`), and the file page has "Open in OrcaSlicer" or the fallback (`/slice-jobs/{id}/project` and `/slice-jobs/{id}/source`, operators only). The slicer image must be rebuilt for the project; until then the fallback is shown.

Tests: simulated failed job → upload by hand → the queue uses the variant; the wrong model, nozzle or material is rejected; a double upload gives one variant; the project export against the real Orca. Hands-on at the end: open the project in OrcaSlicer on an ordinary PC, slice, upload and print on a test printer.
