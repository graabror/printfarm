# Automatic slicing

An administrator can switch Slicing off under Settings › Features ([tiles-and-control.md](tiles-and-control.md)). It is on by default.

How the app slices files with OrcaSlicer. Licence clarification: [licence-slicing.md](../design/licence-slicing.md). Manual setup: [manual-slicing.md](../design/manual-slicing.md). The design history is in Git (`docs/design/slicing.md`).

## Structure

```
browser → printfarm (the app) ──HTTP──▶ printfarm-slicer (separate service) ──command line──▶ OrcaSlicer 2.5.2 (unchanged)
                 │                               │
                 └── the archive: source file + sliced variants ◀── result (.gcode.3mf / .gcode)
```

- **printfarm-slicer** is our own small Python service (`slicer/printfarm_slicer`). It runs OrcaSlicer on the command line, flattens the system profiles and offers `GET /health`, `GET /profiles`, `POST /slice`, `GET /slice/{id}` and `GET /slice/{id}/result`. It is a separate, optional image with the licence text and the OrcaSlicer source.
- One slicing at a time per CPU core, with a queue. Nothing is stored permanently. Access is limited to the app with a shared key.
- By default the service runs on the same machine (`http://127.0.0.1:8091`). It can run on another machine, for example when the app runs on a Pi.
- Two images: the full slicer image for delivery as a file (works without WAN), and a smaller image for ghcr.io that fetches OrcaSlicer at first start and checks it against `slicer.lock`.

## Profiles

1. **System profiles** from OrcaSlicer's `resources/profiles` for the same version, flattened to complete JSON. The names are locked to the slicer version.
2. **From the 3MF project:** process and object settings (supports, placement, modifiers) are kept. Only the printer and nozzle change. This holds for a sliced Bambu `.gcode.3mf` with the model and, since 2026-12-08, for a 3MF project file (from OrcaSlicer or Bambu Studio) whose settings were made for the same printer brand; for another brand the printer's own process profile is used. A process profile chosen for a project part wins over the project's settings (docs/features/projects.md,
   "Slicer settings"): the app then sends `process_from`, and the slicing service carries that profile's
   `TRANSFER` settings (`slicer/printfarm_slicer/orca.py`) over to the printer's own process profile, or uses it
   as it is when it fits the printer.
3. **Custom profiles** uploaded by the administrator. They are locked by checksum; a new version needs a new name.

The slice form on a source file lists every model and nozzle in the farm; "Select all" ticks them all, and each one gets its own slice job.

Settings › Slicing shows the service status and the default choices per model and nozzle (process and filament per material). Each sliced file stores the slicer version, profile names and checksums, and its source file.

## The three cases

1. **Source to printer:** upload an STL or 3MF, choose model(s), nozzle and material, and press "Slice". The result lands in the archive as a variant of the source.
2. **The wrong nozzle, model or vendor:** when the only obstacle is `file.chk.model`, `file.chk.nozzle` or `file.chk.format`, the queue slices again by itself and sends the variant. The printer shows "Slicing for P1S 0.6 mm …".
   - The source is the source file, or the file itself when it contains the model (as `.gcode.3mf` from Bambu Studio and OrcaSlicer do). Prusa `.gcode`/`.bgcode` has no model: the file page asks for the source.
   - Within one vendor the project settings are kept. Across vendors the printer's own profiles are used.
   - The wrong filament in the printer, and several filaments on a printer without an AMS, are not fixed by slicing.
   - A failed slicing is not retried by itself. The reason is shown on the printer and the file page.
3. **Mixed group:** a send with a source file to several models slices one variant per model and nozzle. A variant that fails holds back only the printers of that model.

## When slicing fails: slicing by hand

A failed slice job on the file page has "Upload sliced file" for operators. The user slices the model in their own slicer and uploads the result. The file must fit the job's model, nozzle and material: a proven mismatch is refused with the reason, and the file is not kept. An accepted file becomes the job's variant (`source_id` = the source, `slice_info` with `"slicer": "manual"`, who and when), and the slice job is done and marked "sliced by hand". The queue then finds the variant and goes on through the normal flow (file check against the printer, transfer, plate confirmation, start). Only the first upload counts.

Before that, "Open in OrcaSlicer" downloads a project: when slicing fails in the slicer, the slicer service runs the same command again without slicing and without arranging, and keeps the `.3mf` with the model and the chosen profiles (`GET /slice/{id}/project`). The app fetches it at once into `files/slice-projects/<job>.3mf`. Without a project (the error came before the slicer ran, or an older slicer service) the page offers the fallback: "Download the model" and the names of the profiles to choose, or that the app found none. Design: [manual-slicing.md](../design/manual-slicing.md).

### The full OrcaSlicer in the browser

There are two ways to reach a full OrcaSlicer from the app. Both are optional, and in both the app never controls that program.

- **Behind the app's login (Docker only).** The full OrcaSlicer runs beside the app, and a gate lets in only those the app lets in as operators. OrcaSlicer shows the file archive with its folders under `printfarm/archive` (links to the archive's files, which its container has read only), and a file saved there is added to the archive in that folder as "From OrcaSlicer" (`app/domain/orca_mirror.py`, every 5 seconds; deleting or changing things in OrcaSlicer never changes the archive). The two also share an exchange folder: the project of a failed slice job is already there, and a file exported to `printfarm/sliced` comes back with "Use this file" on the file page. It is switched on with `PRINTFARM_ORCA_GATE_KEY` and `PRINTFARM_ORCA_EXCHANGE`. Setup: [operations/docker.md](../operations/docker.md), "The full OrcaSlicer in the browser". Design: [orca-gui.md](../design/orca-gui.md).
- **A link to your own OrcaSlicer.** Without the gate, an administrator can save the address of any OrcaSlicer that has a web interface under Settings › Slicing (`slicer_gui_url`, `POST /admin/slicer/gui`). The app then only links to it: the project is downloaded and the result uploaded by hand.

In both cases operators get the button "Open OrcaSlicer" at the top of the Files page and on a failed slice job. It opens a new tab. When neither is set up, a failed slice job shows a tip that this is possible.

## Setup

- The app: `PRINTFARM_SLICER_URL` and `PRINTFARM_SLICER_KEY`.
- The service: `PRINTFARM_SLICER_BIN`, `PRINTFARM_SLICER_PROFILES`, `PRINTFARM_SLICER_KEY`, and optionally `PRINTFARM_SLICER_USER_PROFILES`, `PRINTFARM_SLICER_DATADIR` and `PRINTFARM_SLICER_XVFB=1`.
- If the service is not set up or is down, the "Slice" buttons are gone and Settings says why.

## Known behaviour

- OrcaSlicer 2.5.2 packs its system profiles in an undocumented format, so the service uses the loose JSON profiles from the source tarball of the same version.
- From the command line OrcaSlicer leaves `printer_model_id` empty; the service sets it from the model profile (P1S = C12). The G-code is untouched.
- Prusa profiles are chosen by name (`@CORE One 0.4`). The app reads the Prusa model from `M862.3 P "…"` in the G-code.
- The XL family is written differently (`0.20mm Speed @Prusa XL 5T 0.4`, `Prusament PETG @XL`), and OrcaSlicer 2.5.2 has no XL 2T. The XL 2T is sliced with the XL 5T profile (`SLICER_MODEL` in `app/domain/slicing.py`): its start G-code picks up and parks the head, and with one filament only head 1 is used (`T0`). Tried against the real slicer on 2026-12-06; the first print on an XL 2T is a hands-on test.
- For Bambu the service sets the plate type (Textured PEI Plate).

## Verified

- Simulated and tested against the real OrcaSlicer 2.5.2 on a Mac: a cube for P1S (`.gcode.3mf`) and CORE One (`.gcode`), and re-slicing a P1S file for P1S 0.6 mm and CORE One. All results pass the app's profile check.
- On the Ubuntu VM (amd64, 2026-11-26): the slicer image loads, becomes healthy and slices for P1S and CORE One without a display.
- Open: printing a file the app has sliced, the arm64 image on a Pi, and time and memory on a Pi 5 ([roadmap.md](../roadmap.md)).
