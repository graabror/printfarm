# First run, add-ons and the grouping of Settings (1.0.14)

**Status:** decided 2026-12-09 (part 4). Built in 1.0.14 to 1.0.16: the setup wizard, Settings › Add-ons, the grouped Settings menu and the Features page; how they work now is in the [user guide](../../app/web/help/user-guide.md). This page keeps the decisions. **Later changes (status 2026-12-22):** since 1.0.22 the Settings menu has four groups by task (Printers and power, Production, People and access, Administration, with General on top), not the six groups of 2d and Q5; the VPN setting is gone, as every private address, a VPN's too, counts as the local network; and who must log in is two questions under Settings › Remote access. A clickable sketch in
the app's style is [sketches/first-run.html](sketches/first-run.html) (part 5).

**Why:** features and optional add-ons have grown (projects, stock, slicing, slicer link, the full OrcaSlicer,
power relays, firmware, rows). A newcomer installs, opens the app and meets an empty Status page, a Settings menu
of 19 pages and add-ons that can only be chosen while installing. The question is how a newcomer finds the way
without reading the documentation ([direction.md](../direction.md), "For everyone, and adaptable").

Who needs a thing: **N** newcomer (first day, little technical knowledge), **D** daily operator on the floor,
**P** professional or administrator who adapts the farm.

## Part 1. Inventory (dev, after 1.0.12)

### 1.1 The top menu (`base.html`)

| Entry | What it does | Who | Default | Switched by |
|---|---|---|---|---|
| Status | Every printer as a tile in its rack; panel, control, full screen | N D P | on | — |
| Attention | Printers that wait for a person, by reason; badge with the count | D | on | — |
| Files | The file archive: upload, folders, versions, print dialog, slice, trash, operations | N D | on | needs jobs (`HAS_JOBS`) |
| Jobs | Waiting, printing and finished jobs; queues (`/queues`) | D | on | needs jobs |
| Projects | Orders with parts and target counts; plates pulled by printers | D P | **off** | Features › Projects |
| Stock | Filament and spare parts, history | D | on | Features › Stock |
| Statistics | How much the farm has printed | P | on | Features › Statistics |
| Help (icon) | The user guide inside the app, opens at the current page | N D | on | — |
| Settings (icon) | Everything set up once | P | on | — |
| Language switch | One click per language at the top | D | off until 2+ languages ticked | Settings › General |
| Feedback button | Report a problem; stays on this machine | D | on | Features › Feedback button |

### 1.2 Settings (`settings_base.html`, grouped 2026-12-08)

| Group now | Page | What it does | Who | Role | Feature / add-on |
|---|---|---|---|---|---|
| — | General | Account and login, my notifications, language (device; switch for everyone), this device: theme, start page, browser notifications, full-screen mode, print dialog fields, activity messages | N D | all | — |
| Farm | Printers | List, add by hand, search, connect a new printer (`/admin/printers/setup`), import from file (template), archive and restore | N P | admin | — |
| Farm | Racks | Racks and levels, drag printers; rows of racks when switched on | N P | admin | Features › Rows of racks (off) |
| Farm | Start rules | Staggered starts and batches, so the power grid is not overloaded | P | admin | needs jobs |
| Farm | Bambu error codes | Import Bambu's error texts per model | P | admin | — |
| Farm | Power | Relays that switch a printer or rack | P | admin | Features › Power relays (off) |
| Farm | Firmware | Versions per printer, approved version, firmware files | P | operator | Features › Firmware (off) |
| Slicing | Slicing | Slicer service status, default print quality, profiles per model and nozzle, own profiles, link to an OrcaSlicer | P | admin | Features › Slicing (on) + **add-on** automatic slicing; the full OrcaSlicer is a second **add-on** |
| Slicing | Slicer link | A key and ready profiles so OrcaSlicer on a PC sends to the archive | D P | operator | Features › Slicer link (off) |
| Access | Users | Users, roles, passwords, disable, delete | P | admin | — |
| Access | Remote access | Users outside the local network, over VPN | P | admin | login mode is set outside the app |
| Access | Notifications | Receivers (ntfy, Gotify, Home Assistant) and what is sent | P | admin | — |
| System | Features | The switches below | P | admin | — |
| System | Update | Upload a signed file, USB stick, update channel (off by default) | P | admin | — |
| System | Backup | Nightly backup at 03:00, download, restore, passphrase | P | admin | — |
| System | Texts | Override any text per language | P | admin | — |
| System | Log | Printer errors, state changes, job events, app errors | D P | all | — |
| System | Feedback | Reports from the Feedback button | P | operator | — |
| System | About | Version, licences, third-party | P | all | — |

### 1.3 Settings › Features (`app/features.py`)

| Feature | Default | What off means |
|---|---|---|
| Rows of racks | off | Racks are not grouped in rows |
| Stock | on | No Stock page |
| Statistics | on | No Statistics page; the log is still kept |
| Slicing | on | No slicing in the app, no Settings › Slicing, no "Open OrcaSlicer". Has no effect without the add-on |
| Slicer link | off | No key, no print host for OrcaSlicer on a PC |
| Firmware | off | No Firmware page |
| Power relays | off | No Power page; relays keep their settings |
| Feedback button | on | No button; the list under Settings stays |
| Projects | off | No Projects page |

### 1.4 Set outside the app ([configuration.md](../operations/configuration.md))

| Setting | Asked where today | Default | Who | Could move into the app? |
|---|---|---|---|---|
| Who must log in (`PRINTFARM_REQUIRE_LOGIN`) | the installer; the env file | `off` in the app, `remote` from the installer | N P | Yes, with care (part 2a) |
| First administrator | the installer, or `printfarm create-admin` | none; the login page says "create on the server" | N | Yes, with a setup code (part 2a) |
| Port, host, local and remote networks, proxy, allowed host names, secure cookie | env file | working defaults | P | No: needed before the app starts, and wrong values lock people out |
| Update folders, feed, mode | env file | per install way | P | No |
| Slicer address and key | installer (Docker) / env file | empty = no slicing | P | Shown in the add-ons page; set by the add-on step |
| OrcaSlicer gate key, port, exchange folder | installer (Docker) / env file | empty = off | P | Shown in the add-ons page; set by the add-on step |
| Own printer pictures | a folder in the data folder | the pictures that come with printfarm | P | No change |

### 1.5 Add-ons (need something installed beside the app)

| Add-on | What it gives | Size | Fetched from | Install ways today |
|---|---|---|---|---|
| Automatic slicing | Slice models in the app; print quality; slice for mixed groups | ~1.3 GB on disk | the slicer image from ghcr.io, OrcaSlicer itself from its GitHub release at first start (checked against `slicer.lock`); or the image on the USB stick | **Docker only**, chosen in the installer. The simple way (`.deb`) has no slicer |
| The full OrcaSlicer in the browser | Fix a model by hand behind the app's login; exchange folder | ~5 GB on disk, ~1.3 GB download | LinuxServer.io's image from lscr.io, or `third-party/` on the USB stick | **Docker only**, chosen in the installer |

Neither can be added from the app afterwards. Adding later means editing `compose.yaml`/`.env` by hand
([docker.md](../operations/docker.md)), or running the installer again with `PRINTFARM_INSTALL_SLICER=yes`.

### 1.6 What a newcomer meets today

1. The installer asks who must log in, the first administrator and (Docker) the add-ons.
2. The app opens on Status: "No printers are registered." There is no link to where printers are added.
3. Settings shows up to 19 pages in four groups; three features are off and nothing says they exist except
   Settings › Features.
4. Automatic slicing, if not chosen while installing, is out of reach without the documentation.

## Part 2. Proposals

### 2a. A first-run setup (wizard)

**Shape:** a page `/setup` with five steps, a progress line and **Skip** on every step (and "Skip all").
It opens by itself the first time an administrator opens the app, never for operators or viewers, and never
again once finished or skipped. **Settings › Running the farm › Setup** runs it again at any time, for an
administrator who skipped or missed it (operator 2026-12-09); it does not depend on the checklist (2b), which
also links to it while it shows. Running it again starts from the current settings, not the defaults. Every step only writes
settings that already exist; skipping leaves today's defaults, so someone who skips everything gets exactly
today's app.

| Step | Content | Writes | Skipped gives |
|---|---|---|---|
| 1. Welcome | Language (this device, and the switch for everyone when more than one is ticked); farm name shown in the title and on full screen (new, optional) | `pref` on the device, `lang_switch`, `farm.name` | browser language; title "printfarm" |
| 2. Access | Who must log in (off / outside only / everyone) with one plain line each; add more users | `access.mode` (new, see below), users | the installer's choice |
| 3. Printers | Three buttons: **Search the network**, **Add by hand**, **Import from file**: the existing pages, opened inside the step, returning to it. A list of what was added | printers | no printers; Status links here |
| 4. How you work | Questions in words (Feedback and Slicing are left out on purpose: Feedback is on by default and rarely turned off, Slicing is an add-on with its own page; Projects and Slicer link are asked only with the job system), each a feature switch with its default ticked: "Do you print orders with counts?" (Projects), "Keep track of filament and spare parts?" (Stock), "Racks in rows?" (Rows), "Send from OrcaSlicer on a PC?" (Slicer link), "Power relays / firmware?" (Power, Firmware). Slicing shows its add-on state and a link to Add-ons | features | the defaults in `app/features.py` |
| 5. Done | What was set, three next steps (print a file, open full screen on a TV, read the guide), "Open Status" | `setup.done` | — |

**The administrator and the login mode (the hard part).**
- The first administrator stays in the installer, as today. Creating an administrator in the browser on first
  visit lets whoever on the network comes first take the farm. If the installer was run without one, the
  wizard asks for a **setup code**: a one-time code the installer (and `printfarm setup-code`) prints on the
  machine. With the code the browser may create the first administrator. Without users and without a code,
  the login page stays as today.
- **Changed 2026-12-11 (operator, with the installer per platform):** the first account needs no code while the
  farm has no account at all, and only from a device on the local network (never from outside, or through a proxy
  the app does not trust). Such a device is an administrator already when login is "off" or "remote", the
  installer's default. The window closes when the first account exists; the account is written to the log and
  the audit log as made without a code. Every later case keeps the setup code (app/web/app.py,
  `first_account_open`).
- **Changed 2026-12-16 (operator, farm-46):** step 2 and Remote access ask two things instead of one of three: let
  people in from outside, and log in on the local network too ([camera-and-remote.md](../features/camera-and-remote.md#remote-access)).
- Who must log in is today an environment variable read at start. Proposal: the installer keeps asking (the
  default for a newcomer), and the app may **override** it from the database (`access.mode`), set in step 2
  and under People and access › Remote access. The env file stays the fallback and wins when set explicitly
  (a professional's lock). A change takes effect at once (no restart). Safety: lowering it ("everyone" → "off")
  needs the administrator's password again, and is logged.

**Costs:** the wizard page and its routing (M); `access.mode` in the database with the env value as
fallback and tests for all three modes (M, security review); setup code in the installer and CLI (S–M);
farm name (S); texts in `en.json` (~40) and the translation round; the user guide's section 1 and 2; tests that
the guide names the wizard. Total: L, about one feature branch.

### 2b. "Getting started" on Status

A card above the racks, for administrators only, with four lines that tick themselves off:

1. Add a printer (done when one exists)
2. Put the printers in racks (done when a printer has a rack)
3. Print a file (done when a job has finished)
4. Choose who must log in, and add people (done when the setup step was saved or more than one user exists)

Each line links to where it is done. It disappears when all four are done, or with **Hide** (saved for the farm,
not per device). It never shows on full screen and never for operators: the wall stays calm
([direction.md](../direction.md) b). The empty Status page ("No printers are registered.") gets a button
**Add printers** for administrators.

**Costs:** S. Four checks on data that exists, one setting, ~10 texts. It replaces part of the wizard for
those who skipped it, so it is useful also if 2a waits.

### 2c. Settings › Add-ons

One page that lists each add-on as a card:

- What it gives, in one sentence; size on disk; **what is fetched and from where** (ghcr.io, GitHub, lscr.io)
  or "from the USB stick, nothing fetched".
- State: **Installed** (with version and health, e.g. "slicer 1.0.12, answers") / **Not installed** /
  **Installed but not answering** (with what to check).
- The action, by how this machine was installed (the app knows: `.deb`, Docker, Docker from ghcr.io):
  - **Online:** one line to paste in a terminal on the printfarm machine, with a copy button:
    `sudo sh printfarm-installer.sh --add slicing` (the installer the machine keeps; where it is kept is decided when it is built). The line fetches, checks
    the checksum, writes the env values and restarts. `--remove slicing` undoes it.
  - **Offline:** "Fill a USB stick with `printfarm-stick` and tick the slicer; insert it and run
    `sudo sh printfarm-installer.sh --add slicing` from the stick." Nothing is fetched.
- **The app never gets root or the Docker socket.** It only shows the line; a person runs it on the machine. No
  button in the app installs anything.
- **Nothing is fetched by default** (CLAUDE.md). The page itself contacts nothing; the line fetches only when a
  person runs it, and the card says so before the line is shown.
- The Slicing feature switch (Features) and this card are linked: an add-on that is installed but switched off
  says so, and the other way round.

**The simple way (`.deb`) and slicing.** Today slicing needs Docker. Two options (question Q4):
- (i) The add-on step installs Docker and moves the slicer into a container beside the `.deb` app (the app
  stays native). Big download (Docker), but one slicer image for all ways.
- (ii) A native slicer service in the `.deb` (`printfarm-slicer` as a systemd unit, OrcaSlicer's AppImage
  fetched and checked against `slicer.lock`). Smaller, no Docker, but a second way to build and test the slicer,
  and the AppImage needs libraries a Pi may lack.
- (iii) Keep slicing for Docker only; the card says "needs the Docker way" and links the move (the installer
  already has `PRINTFARM_INSTALL_MOVE`).

The full OrcaSlicer stays Docker-only in every option (it is a container image).

**Costs:** the page (S–M); `--add` / `--remove` in the installer for Docker (M: compose edits, checksums,
restart, `--check` support, tests); the `.deb` choice above (iii: S, i: L, ii: L); the stick tool already
carries both images. Documents: install-usb, install-linux, docker, configuration, features/slicing.

### 2d. Grouping by task

**Settings, proposed groups** (the glossary words; *new* or *moved* marked):

| Group | Pages |
|---|---|
| — | General (*this device and my account*, as today) |
| Printers and racks | Printers (with Connect a new printer, Import from file), Racks, Bambu error codes, Firmware, Power |
| Printing | Start rules (*moved from Farm*), Slicing, Slicer link |
| People and access | Users, Remote access (with who must log in, *2a*), Notifications (*decided 2026-12-18: a normal setting under Administration*) |
| Add-ons and features | Features (*moved from System*), Add-ons (*new, 2c*) |
| Running the farm | Setup (*new, 2a*), Update, Backup, Texts, Log, Feedback, About |

What changes from today: Farm splits in two by task (the hardware vs. how prints go out); Features moves next to
the add-ons, where a newcomer looks for "can it do X?"; System becomes "Running the farm". Every page keeps its
address, so links in the guide and bookmarks still work.

**The top menu:** keep the seven entries and their order (Status, Attention, Files, Jobs, Projects, Stock,
Statistics). They already follow the core tasks in [direction.md](../direction.md) §1, and the optional ones are
already hidden by Features. Two small changes:
- On a **new** installation, Stock and Statistics follow step 4 of the wizard; skipped, they stay on as today.
- On a phone, Projects, Stock and Statistics go under "More" (today the bar scrolls sideways).

**Inside the pages (a newcomer finds things):**
- Every Settings page starts with its one-line help (most do already).
- A search box at the top of the Settings menu that matches page names and the settings on them (from `en.json`
  keys of each page), for the professional who knows the word but not the place. (Optional, Q6.)

**Costs:** the grouping is S (one template, six group texts, the guide, the test that checks the guide's page
names). "More" on phone is S. Search is M.

## Part 3. Checked against direction.md

| Proposal | Fits | Watch |
|---|---|---|
| 2a wizard | "Defaults carry a new user the whole way"; "everything adaptable in one place" | Must not become a gate: Skip on every step, and the app works with everything skipped (§6). Admin only, so the floor never sees it. Must be shown as a sketch first (§6 item 7) |
| 2a login mode in the app | Fewer trips to the env file | Security: a weaker mode from a browser. Password again, logged, env can lock it |
| 2b checklist | "Explain why", "do it where you are" | Calm wall (§2b): admin only, never on full screen, disappears |
| 2c add-ons | Local, no cloud; nothing fetched by default | The app never installs: a person runs the line. Offline way equal to online |
| 2d grouping | Short text, things where one looks | Rename churn: keep addresses; the user guide and tests follow in the same commit |
| Top menu unchanged | Core tasks in order | — |

All proposals scale with the farm size (none lists printers except step 3, which reuses the existing pages).

## Part 4. Open questions and the operator's decisions

Put to the operator on 2026-12-09; answered the same day.

| # | Question | Recommendation | Decision |
|---|---|---|---|
| Q1 | Build the wizard (2a), the checklist (2b), or both? | Both: checklist first (small), wizard in the same release | Both, as recommended |
| Q2 | Where are the first administrator and the login mode chosen? | Installer keeps both; the app may override the login mode; setup code when the installer made no administrator | As recommended: installer keeps both, the app may override the login mode, setup code |
| Q3 | Add-ons page with one line to paste (2c)? | Yes, Docker first | Yes |
| Q4 | Slicing on the simple way (`.deb`)? | (iii) Docker only for now, the card shows the move | (iii) Docker only for now |
| Q5 | Settings groups (2d)? | The six groups above | The six groups |
| Q6 | Search in Settings, "More" on phone? | "More" yes, search later | Both: "More" on phone and search in Settings |

## Part 5. The sketch

[sketches/first-run.html](sketches/first-run.html) is a clickable sketch, not app code. It borrows the app's
stylesheet from a simulator on port 8020 (`printfarm-sim-clean`) and is served by `design-preview` (port 8002) in
`.claude/launch.json`: open `http://localhost:8002/sketches/first-run.html`. Screens: Status with Getting started
(`#status`), the five wizard steps (`#wiz-1` … `#wiz-5`), Settings with the six groups and search (`#settings`),
and Add-ons with the online and USB ways (`#addons`). Below 700 px the bottom bar shows Status, Attention, Files,
Jobs and **More** (Projects, Stock, Statistics). Checked on desktop and at 375 px on 2026-12-09; the real Settings
menu folds on a phone (`settings-toggle`), which the sketch leaves out.

Not decided by the sketch and left for the build: the exact texts (they go through `en.json` and the translation
round), where the installer keeps itself for `--add`, and the setup code's format.
