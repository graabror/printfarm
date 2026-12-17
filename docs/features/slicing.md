# Automatic slicing

An administrator can switch Slicing on or off under Settings › Features ([user guide](../../app/web/help/user-guide.md#features-you-can-switch-off)). A new installation has it on only when it has a slicer (the slicer service, or the full OrcaSlicer's folder or gate); switched on without one, the Features page and Settings › Slicing say how to add one (Settings › Add-ons). An installation from before 1.0.16 keeps what it had.

Settings › Slicing is in sections that fold, listed under its name in the Settings menu (Slicer service, Printer types, Own profiles, OrcaSlicer in the browser). On each printer type's card **Filament per material** starts folded, with the number of materials and how many are chosen by hand in its heading; **Save the printer types** saves every card and stands apart from the next section (operator 2026-12-09, items 19–21).

How the app slices files with OrcaSlicer. Licence clarification: [licence-slicing.md](../design/licence-slicing.md). Manual setup: [manual-slicing.md](../design/manual-slicing.md).

## Structure

```
browser → printfarm (the app) ──HTTP──▶ printfarm-slicer (separate service) ──command line──▶ OrcaSlicer 2.5.2 (unchanged)
                 │                               │
                 └── the archive: source file + sliced variants ◀── result (.gcode.3mf / .gcode)
```

- **printfarm-slicer** is our own small Python service (`slicer/printfarm_slicer`). It runs OrcaSlicer on the command line, flattens the system profiles and offers `GET /health`, `GET /profiles`, `POST /slice`, `GET /slice/{id}` and `GET /slice/{id}/result`. It is a separate, optional image with the licence text and the OrcaSlicer source.
- One slicing at a time per CPU core, with a queue. Nothing is stored permanently. Access is limited to the app with a shared key.
- By default the service runs on the same machine (`http://127.0.0.1:8091`). It can run on another machine, for example when the app runs on a Pi.
- One image, on ghcr.io: the service without OrcaSlicer, which fetches OrcaSlicer at first start and checks it against `slicer.lock` (without internet, the AppImage is put in the slicer's data folder by hand). The full image with OrcaSlicer inside is no longer part of a release (1.0.12). See [ghcr.md](../operations/ghcr.md), "The slicer".
- The slicer has its own version (`packaging/docker/slicer.version`), built and published only when it has changed; `scripts/release_check.py` stops a release where the slicer changed without a new version. This app needs the slicing service 1.0.12 or newer (`SLICER_MIN` in `app/domain/slicing.py`): the service reports what it can do in `GET /health` (`features`: `process_from`, `adjust`), Settings › Slicing says when it is older, and a slice job that needs more than an older service can do fails with "The slicing service is too old" instead of making another file.

## Profiles

1. **System profiles** from OrcaSlicer's `resources/profiles` for the same version, flattened to complete JSON. The names are locked to the slicer version.
2. **From the 3MF project:** process and object settings (supports, placement, modifiers) are kept. Only the printer and nozzle change. This holds for a sliced Bambu `.gcode.3mf` with the model and, since 2026-12-08, for a 3MF project file (from OrcaSlicer or Bambu Studio) whose settings were made for the same printer brand; for another brand the printer's own process profile is used. A process profile chosen for a project part wins over the project's settings (docs/features/projects.md,
   "Slicer settings"): the app then sends `process_from`, and the slicing service carries that profile's
   `TRANSFER` settings (`slicer/printfarm_slicer/orca.py`) over to the printer's own process profile, or uses it
   as it is when it fits the printer.
   A post-processing script in the project (`post_process`, in `Metadata/project_settings.config` or the
   per-object and per-plate settings) is never sent: the app sends the slicer a copy without it and writes
   "Removed a post-processing script from the project" in the Log (1.0.16). OrcaSlicer 2.5.2's command line
   refuses such a project, and the slicing service must never run a user's script. The stored file is not
   changed, and a project whose settings cannot be read is sent as it is.
3. **Custom profiles** uploaded by the administrator. They are locked by checksum; a new version needs a new name.

The slice form on a source file lists every model and nozzle in the farm; "Select all" ticks them all, and each one gets its own slice job. It has the same **Print quality** and **Adjust** as a project part (below); the ticked types show what the choice gives.

Settings › Slicing shows the service status and, per model and nozzle in the farm, the default print quality, the filament per material and an exact process profile under **Process profile** (optional). Under **Filament per material** (folded) the card has one line per material, for example "PETG → Bambu PETG Basic", with "(automatic)" when it follows the app's choice; **Change the filament profiles** opens the lists. The material itself is never set here: it comes from the print, or from the filament loaded in the printer. The lists hold only the profiles made for that model; **Show all profiles** shows the rest. Defaults saved per model before 1.0.12 count for every nozzle of the model until the page is saved again. Each sliced file stores the slicer version, profile names and checksums, its print quality and what was added on top, and its source file.

## Print quality

Decided with the operator on 2026-12-08: choose how the part should come out, not a profile name, and get the same on every printer type. Code: `app/domain/quality.py`.

| Choice | Target layer (0.4 / 0.6 / 0.8 nozzle) | Words looked for in the name, best first | Added on top |
|---|---|---|---|
| **Standard** | 0.20 / 0.30 / 0.40 mm | Standard, SPEED, Optimal, QUALITY | – |
| **Fine detail** | 0.12 / 0.18 / 0.24 mm | Fine, High Quality, DETAIL, FastDetail, STRUCTURAL | the target layer height when the type has nothing finer than its Standard profile (the MINI) |
| **Strong** | as Standard | Strength, STRUCTURAL (else the Standard profile) | at least 4 walls and 25 % infill |
| **Fast** | 0.24 / 0.36 / 0.48 mm | Draft, SPEED, Standard | the target layer height when the profile is thinner |

- Only the type's own system profiles are used: Prusa's by name ("@CORE One 0.4", "@Prusa XL 5T 0.4", "@MINI" for the MINI's 0.4), Bambu's "@BBL …" as the slicing service lists them for the printer. Never another maker's, and never the SOLUBLE profiles. The full-width "＠" in some OrcaSlicer versions counts as "@".
- A profile within 0.04 mm of the target counts as near; among those the best word wins, then the nearest layer (Fine detail prefers the thinner). With none near, the nearest is used.
- What each choice gives with OrcaSlicer 2.5.2, for example: P1S 0.4 Strong = 0.20mm Strength @BBL X1C (it already has 6 walls); P2S and H2S have no Strength profile, so Strong = 0.20mm Standard plus the minimums; CORE One 0.4 Fast = 0.20mm SPEED with 0.24 mm layers, since Prusa has nothing faster for a 0.4 nozzle (operator 2026-12-08).
- **Adjust** puts the user's own numbers on top: layer height, walls (1–20, whole numbers), infill (0–100 %, whole numbers), supports and brim on or off. They win over what the choice adds. The layer height must fit every nozzle it is used on, 20–75 % of the nozzle (0.08–0.30 mm on a 0.4 nozzle; 0.12–0.30 mm for a project with 0.4 and 0.6); otherwise the form says the range, or that the nozzles are too different for one layer height. The approval table's Layer column shows the layer height in the sliced file.
- Order per type: an exact profile (Advanced, or the default under Settings › Slicing when no quality is chosen) → the chosen quality → the type's default quality → Standard. Adjust applies in every case.
- The slicing service gets the additions as `adjust` (`{"set": {…}, "min": {…}}`) on `POST /slice`. It accepts only the keys above and their limits, keeps the layer height within what the printer's nozzle allows (`min_layer_height` / `max_layer_height`), and says what it changed (`adjusted` in the job's info). A slicing service from before 1.0.12 does not; the slice job then fails with "The slicing service is too old" instead of making a file without them.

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

- **Settings › Add-ons** says whether the slicer is installed and answers, and gives the line that adds it for the way this printfarm was installed (`app/install_track.py`): `printfarm-install-linux.sh --add slicer` for Docker from that installer, `--add slicing` for the Docker line from ghcr.io, or how to move to Docker for the simple way. The app runs nothing itself.

- The app: `PRINTFARM_SLICER_URL` and `PRINTFARM_SLICER_KEY`.
- The service: `PRINTFARM_SLICER_BIN`, `PRINTFARM_SLICER_PROFILES`, `PRINTFARM_SLICER_KEY`, and optionally `PRINTFARM_SLICER_USER_PROFILES`, `PRINTFARM_SLICER_DATADIR` and `PRINTFARM_SLICER_XVFB=1`.
- If the service is not set up or is down, the "Slice" buttons are gone and Settings says why.

## Known behaviour

- OrcaSlicer 2.5.2 packs its system profiles in an undocumented format, so the service uses the loose JSON profiles from the source tarball of the same version.
- From the command line OrcaSlicer leaves `printer_model_id` empty; the service sets it from the model profile (P1S = C12). The G-code is untouched.
- Prusa profiles are chosen by name (`@CORE One 0.4`). The app reads the Prusa model from `M862.3 P "…"` in the G-code.
- The XL family is written differently (`0.20mm Speed @Prusa XL 5T 0.4`, `Prusament PETG @XL`), and OrcaSlicer 2.5.2 has no XL 2T. The XL 2T is sliced with the XL 5T profile (`SLICER_MODEL` in `app/domain/slicing.py`): its start G-code picks up and parks the head, and with one filament only head 1 is used (`T0`). Tried against the real slicer on 2026-12-06; the first print on an XL 2T is a hands-on test.
- For Bambu the service sets the plate type (Textured PEI Plate).
- OrcaSlicer 2.5.2 has only PLA filament profiles for the CORE One L. It uses the CORE One's filament profiles for the same nozzle (`FILAMENT_MODEL` in `app/domain/slicing.py`); the hotend is the same. Tried against the real slicer on 2026-12-08: PETG and ABS for CORE One L 0.4 slice and pass the app's file check.
- The slicer's profile folders hold some files that are not profiles (`filament_id_map.json`, `filaments_color_codes.json` …); the service leaves out every file without a `name`.
- Bambu has no PETG profile of its own for the 0.6 nozzle; its "0.8 nozzle" profile is the one marked for it.
- OrcaSlicer names the X1C "Bambu Lab X1 Carbon"; the app looks it up by that name (`SLICER_MODEL`). Before 1.0.12 an X1C could not be sliced.
- OrcaSlicer 2.5.2 has no printer profile for the MK3.9, MK3.9S and HT90, and no process profile of their own for MK4 0.6 and 0.8 and MK3.5 0.8. Slicing for them says "no printer profile" or "no process profile"; the app never takes another model's profile. `tests/test_slicer_release.py` checks the profiles for every supported model, nozzle and material against OrcaSlicer's names, and lists these gaps.

## Verified

- Simulated and tested against the real OrcaSlicer 2.5.2 on a Mac: a cube for P1S (`.gcode.3mf`) and CORE One (`.gcode`), and re-slicing a P1S file for P1S 0.6 mm and CORE One. All results pass the app's profile check.
- On a Linux test server (amd64, 2026-11-26): the slicer image loads, becomes healthy and slices for P1S and CORE One without a display.
- Open: printing a file the app has sliced, the arm64 image on a Pi, and time and memory on a Pi 5 ([roadmap.md](../roadmap.md)).
