# The full OrcaSlicer beside the app (design 2026-12-06)

Asked for by the operator on 2026-12-06. B1–B4 are built (2026-12-07). This page keeps the design, the decisions and what is still open; how it works now is in [features/slicing.md](../features/slicing.md) and [docker.md](../operations/docker.md), and the build log is in Git history. It continues part A of [manual-slicing.md](manual-slicing.md): when automatic slicing fails, a person fixes the model in OrcaSlicer and gives the result back to the queue.

## Goal

1. A choice in the installation that adds the full OrcaSlicer to the same Docker Compose setup. The user fetches the image from its source; it is not in our packages.
2. The two work together: the project of a failed job is already there when OrcaSlicer opens, and the sliced file comes back to the job without download and upload.
3. The app says clearly that this is possible, and what it means to turn it on.

## The image (read from its documentation 2026-12-06, not tried by us)

The default is `lscr.io/linuxserver/orcaslicer`, the same kind of container the operator already runs on the VM.

| Fact | Value |
|---|---|
| Architectures | amd64 and arm64 |
| Ports | 3001 HTTPS with a self-signed certificate; 3000 HTTP, only meant to sit behind a proxy |
| HTTPS | Required: the picture in the browser only works in a secure context |
| Data | `/config` is the user's home folder in the container: settings and files |
| User | `PUID` and `PGID` set who owns the files |
| Login | None by default. `CUSTOM_USER` and `PASSWORD` turn on HTTP basic auth, "suitable only for a trusted local network" |
| Warning from its own documentation | The web interface includes a terminal with passwordless `sudo`: anyone who can reach it is root inside the container |
| OrcaSlicer version | Fetched when the image is built, so it follows the image tag. Their documentation shows only `latest` |
| Memory | `shm_size: 1gb` is recommended |
| Licence | The packaging is marked GPL-3.0 on GitHub. Not read in full, and OrcaSlicer's own licence was not checked on this page |

Consequences for the design:

- **The container is not trusted.** Anyone on the network who reaches the port can do anything inside it. Everything that comes back from it is treated as an upload from an unknown person: the same checks as "Upload sliced file", and never an automatic step into the queue.
- **It gets only its own folder.** It shares one exchange folder with the app. It never sees the app's data folder, the database, the archive or `printfarm.env`.
- **The port is bound to the local network**, and the installation asks for a user name and password for the basic auth. Without them the profile does not start.
- **The address is HTTPS with a self-signed certificate.** The browser warns the first time. The link from the app opens a new tab, so the app itself is not affected.

## Design

### 1. A Compose profile

A new optional service in `compose.yaml`, like the slicer:

```yaml
  orca-gui:
    profiles: [orca-gui]
    image: ${ORCA_GUI_IMAGE:-lscr.io/linuxserver/orcaslicer:latest}
    restart: unless-stopped
    environment:
      PUID: "10001"
      PGID: "10001"
      TZ: ${TZ:-Etc/UTC}
      CUSTOM_USER: ${ORCA_GUI_USER:?set ORCA_GUI_USER in .env}
      PASSWORD: ${ORCA_GUI_PASSWORD:?set ORCA_GUI_PASSWORD in .env}
    ports:
      - "${ORCA_GUI_BIND:-127.0.0.1}:${ORCA_GUI_PORT:-3001}:3001"
    shm_size: 1gb
    volumes:
      - ./orca-gui-data:/config
      - ./orca-exchange:/config/printfarm
```

- **Turned on with one choice:** `COMPOSE_PROFILES=slicer,orca-gui` in `.env`, and `docker compose pull orca-gui` on a machine with internet. `pull_policy` stays the default for this service only, so the image comes from its source. Our own images keep `pull_policy: never`.
- **Another image:** `ORCA_GUI_IMAGE` in `.env`. The exchange folder is the only contract, so any OrcaSlicer container that can mount a folder works. The basic auth variables are specific to the linuxserver image.
- **uid 10001** is the app's user, so both sides can read and write the exchange folder.
- **The password is in `.env`**, which is not in Git and not in backups from the app. The app never reads it.

### 2. The exchange folder

`./orca-exchange` on the host, mounted in the app as `/exchange` and in OrcaSlicer as `/config/printfarm`.

```
orca-exchange/
  to-slice/   <job>-<model>-<nozzle>-<material>.3mf   written by the app
  sliced/     anything the person exports              read by the app
```

- **Out:** when a slice job fails and has a project, the app also writes it to `to-slice/`. In OrcaSlicer it is under Home › printfarm › to-slice. The file is removed when the job is no longer failed.
- **In:** the person exports the sliced file to `sliced/`. The app does not watch the folder. It reads it when someone opens a file page with a failed job, and lists each file there with the result of the usual check (model, nozzle, material).
- **One click, by a logged-in operator:** next to a file that fits is "Use this file". That runs the same code as "Upload sliced file" (`attach_manual`), with the operator's name on it. A file that does not fit is shown with the reason and cannot be used.
- **Nothing is automatic.** A file in the folder never becomes a variant on its own. The container has no login the app can trust, so a person in the app takes the step. This keeps "who added this file" true in the log.
- **Limits:** only `.3mf`, `.gcode` and `.bgcode`, only regular files directly in `sliced/` (no links, no subfolders), and the same size limit as uploads. A file is copied into the archive and then removed from the folder.

### 3. Settings › Slicing

The section "OrcaSlicer in the browser" gets a second part:

- **Status of the exchange folder:** found or not found, and how many files wait in `sliced/`.
- **The address** as today. With the profile on, the page suggests `https://<this host>:<port>` and the administrator saves it.
- **How to turn it on:** the three lines for `.env` and the pull command, and the warning below.

The warning, shown before the address field:

> Anyone who can reach this OrcaSlicer can do anything inside its container. Keep it on the local network, with a user name and password. It only sees the exchange folder, not the app's data.

### 4. The installer

The installers get one question, after the slicer question: "Add the full OrcaSlicer in the browser? It is fetched from the internet and is not part of printfarm." The size of the image is read and stated when this step is built. A yes asks for a user name and a password, writes the lines to `.env` and pulls the image. With no internet the question explains that and goes on without it.

## Without WAN

The fixed requirement is that operation, start-up, login and browser assets work without WAN. This keeps it: the image is fetched once, on the operator's choice, and everything works offline after that. An installation without internet can load the image from a tar file the operator makes with `docker save`. The documentation says so.

## Steps

| Step | What | Size |
|---|---|---|
| B1 | The Compose profile, `.env` lines and documentation. No code in the app | S |
| B2 | The exchange folder: project out, list and "Use this file" in, with tests | M |
| B3 | Settings › Slicing: status and the how-to text | S |
| B4 | The question in the installers, also on a Raspberry Pi with a sentence that it can be slow | S |
| B5 | The gate: login through printfarm in front of OrcaSlicer (see below) | M |

B1 can be tried on the VM before the rest is built: the operator's existing OrcaSlicer container there is replaced by the profile.

## Decided with the operator 2026-12-06

1. **The image tag:** follow `latest`.
2. **The container already on the VM** (port 3001) is replaced by the profile.
3. **Raspberry Pi:** the question is offered there too, with a sentence that it can be slow.
4. **The licence** was read before anything is built: [licence-slicing.md](licence-slicing.md), "The full OrcaSlicer in the browser". We name the image and never put it in our packages.
5. **Login:** the operator asked whether it can use printfarm's own login. It can, with a gate in front (below). Not decided yet.

## Login through printfarm (asked by the operator 2026-12-06)

Yes, but not by configuration alone. The OrcaSlicer container knows nothing about printfarm's users, so something in front of it has to ask the app. Not tried; this is the design.

**A gate in front of OrcaSlicer.** A small proxy of our own:

- The OrcaSlicer container gets no port on the host. Only the gate reaches it, over the Docker network, on its HTTP port 3000 (the one their documentation says "must be proxied").
- The gate listens on the host with HTTPS and passes web pages and WebSocket through.
- "Open OrcaSlicer" in the app makes a ticket that is valid for a short time and for one use, and opens the gate with it. The gate asks the app whether the ticket is good, and then keeps its own session cookie.
- Without a good ticket the gate shows "Open OrcaSlicer from printfarm" and nothing else.

What it gives:

- No second password. Whoever can open OrcaSlicer is whoever is an operator in printfarm, and it stops when the account is removed.
- The app's log says who opened OrcaSlicer and when.
- The basic auth of the image is not needed, and its port is closed to the network.

What it costs, and the limits:

- **Our own proxy code that must be right:** HTTPS, WebSocket and the ticket check. Size M, and it needs a review of its own.
- **HTTPS is still needed.** The picture needs a secure context, and the app is usually on plain HTTP. So the gate has its own self-signed certificate and its own port, and the browser warns the first time.
- **It is only as strong as printfarm's login.** On an installation where login is turned off, every device counts as an administrator, and the gate lets everyone in. There the password of the image is still the only lock.
- **Inside the container nothing changes.** Whoever gets in is still root in that container, so the exchange folder rules stay as they are.

**Recommendation:** two steps. First the profile with the image's own user name and password, required (B1). Then the gate as its own step (B5); when it is on, the password is dropped and the port closed. That way the first version is not open while the gate is built.

## Changed by the operator later on 2026-12-06

These replace the recommendation above and the basic auth in the Compose sketch.

1. **OrcaSlicer follows the app's login.** Where the app needs no password, OrcaSlicer needs none either. Where people log in to the app, OrcaSlicer takes its login from the app. The image's own user name and password are not used.
2. **So the gate is part of the first version**, not a later step. It always stands in front of OrcaSlicer and is the only way in. With login off in the app it lets the local network in, as the app does. With login on it asks the app (the ticket). With login only from outside, the app decides per address, as it does for itself.
3. **Login is asked at installation:** nobody, only from outside, or everyone. Today this is `PRINTFARM_REQUIRE_LOGIN` in `printfarm.env`, which must be edited by hand. Remote access and Notifications stay in the settings menu for those who run the app on an open network.
4. **What that means where login is off:** anyone on that network can open OrcaSlicer and is root inside its container. The operator accepts this for a closed network. The container still sees only the exchange folder, and a file from it still needs a click in the app.

The steps become:

| Step | What | Size |
|---|---|---|
| B1 | The Compose profile with the gate in front, following the app's login. No port for OrcaSlicer on the host | M |
| B2 | The exchange folder: project out, list and "Use this file" in | M |
| B3 | Settings › Slicing: status and the how-to text | S |
| B4 | The installers: the login question, and the OrcaSlicer question | M |

## Fetching OrcaSlicer when the installation is made (asked by the operator 2026-12-06)

The operator's point: everyone is online at least once, to download what goes on the USB stick. Can OrcaSlicer be fetched then?

Yes for the Docker installation. The limit is the USB installer, which installs the `.deb` and has no Docker.

| Installation | The slicer service (automatic slicing) | The full OrcaSlicer in the browser |
|---|---|---|
| Docker (`compose.yaml`) | Our image today. With the smaller image, OrcaSlicer is fetched from its source | A container: can be fetched from its source in the same step |
| USB stick (`.deb`, no Docker) | Not included today | Needs Docker, so not possible as the installer is now |

Two ways to fetch, both from the source, so we still distribute nothing:

- **On the printfarm machine, if it is online during the installation.** The installer asks, and pulls the image there. Simple, and the first thing to build.
- **On the person's own PC, onto the USB stick.** A fetch tool gathers our files and OrcaSlicer from their sources. An image for Docker cannot be fetched with a plain download: it needs Docker on that PC or a small fetch program of our own. More work, and it is no longer "download one file".

What must be decided first: whether the USB installer should set up Docker instead of the `.deb`. Only then can it carry the full OrcaSlicer. That is a larger change to the installer and its guide, and Docker itself would have to be on the stick or fetched online.

## Decided with the operator, third round 2026-12-06

1. **The installer offers both ways:** simple (the `.deb`, as today) or with Docker. The full OrcaSlicer in the browser is a choice in the Docker way only.
2. **Two scenarios for fetching, both supported:**
   - **A, the server is online for a while:** the installer fetches what it needs on the machine itself.
   - **B, the server has no network:** the USB stick is built on another machine that is online, and carried to the server.
3. **Login, the default at installation:** only from outside (`remote`). The local network gets in without a password, and everything from outside must log in. The first user is made during the installation.
4. **The slicer service:** the installer asks. With OrcaSlicer inside the image (works offline), or the smaller image that fetches OrcaSlicer from its source.

What this means for the installer. It becomes the larger part of the work:

| Step | What | Size |
|---|---|---|
| I1 | The login question in today's installer, with the first user. Default `remote` | S |
| I2 | The Docker way in the installer, scenario A: sets up Docker from the distribution's packages, loads our images, starts Compose | L |
| I3 | A build tool for the USB stick, scenario B: run on an online machine, it gathers our files, Docker for the target, and the chosen third-party images from their sources | L |
| I4 | The questions for the slicer service and the full OrcaSlicer, in both scenarios | M |

Order: B1 and B2 (the profile with the gate, and the exchange folder) are built and tried on the VM first, where Docker already runs. The installer steps follow, I1 first because it stands alone.

## Decided with the operator, fourth round 2026-12-06

1. **Systems the stick carries Docker for** (scenario B): Ubuntu 24.04 and 26.04, Debian 12 and 13, Raspberry Pi OS 64-bit. Ubuntu 26.04 is new on the list; the VM runs it.
2. **The build tool runs on Windows, macOS and Linux.** So it cannot rely on Docker being on that machine: it needs a fetch program of our own for the images.
3. **The stick holds only what is chosen.** The tool asks for the target's system and what is to be on it, and fetches only that. A stick then fits that one kind of machine.
4. **Order: the installer first.** The Docker way (I2) and the build tool (I3) are built before the OrcaSlicer profile and the exchange folder (B1, B2). The installer has its own design: [installer-docker.md](installer-docker.md).

## The archive in OrcaSlicer (operator 2026-12-07)

Asked after the first use: it was not clear where to save for a file to reach printfarm, and the archive's folders should be in OrcaSlicer and the other way round.

- **Decided:** the OrcaSlicer container may read every file in the archive (read-only mount of `data/files` at `/printfarm-store`). It still never sees the database, the key or anything about the printers. This replaces "it sees only the exchange folder".
- **Decided:** a file saved in the tree goes straight into the archive, marked "From OrcaSlicer" and added by "OrcaSlicer (browser)". This replaces "nothing is automatic" for the archive tree; `sliced/` and "Use this file" for a failed slice job are as before, since that step also says which job the file answers.
- **How:** `app/domain/orca_mirror.py`. The tree `archive/` in the exchange folder holds folders and links, never copies. The app walks it every 5 seconds: takes in regular files that have rested 5 seconds, then makes the tree match the archive. Deletes and changes from OrcaSlicer are undone, never carried to the archive.
- **The image restarts OrcaSlicer** when its window is closed (`RESTART_APP=true`, the image's own watchdog). Found by the operator the same day: a closed OrcaSlicer left an empty screen.
- Not tried by a person yet: opening and saving through OrcaSlicer's own file dialog on the VM.

## Still open

1. **The size** of a stick with Docker, our images and the full OrcaSlicer. Measured when I3 is built.
2. **How Docker's packages are fetched for each system** in scenario B, and their licence (Docker Engine is Apache-2.0; not read for this purpose yet). Part of the installer design.

## Upload from OrcaSlicer to the app, and ready-made profiles (asked by the operator 2026-12-06; design only, nothing built)

The operator asked three things: can OrcaSlicer set itself up for the printers on the server, can it slice for several models at once, and can it send jobs to the printers through the app?

**Slicing for several models at once** is the app's job, and it does it: the slice form has every model and nozzle with "Select all", and a send of a source file to a mixed group slices one variant per model. OrcaSlicer itself slices for one printer at a time.

### What OrcaSlicer can send to (read from its source 2026-12-07)

Read from `src/libslic3r/PrintConfig.cpp` and `src/slic3r/Utils/OctoPrint.cpp` on the main branch. Part of each file was read word for word; what was not is marked.

- **Host types:** `prusalink`, `prusaconnect`, `octoprint`, `crealityprint`, `duet`, `ultimaker`, `flashair`, `astrobox`, `repetier`, `mks`, `esp3d`, `obico`, `flashforge`, `simplyprint`, `elegoolink`, `3dprinteros`, `moonraker`.
- **The OctoPrint type** is the simple one to stand in for:
  - Test: `GET api/version`. The answer must be JSON with the key `api`. If it has `text`, that must start with `OctoPrint`.
  - Upload: `POST api/files/local`, the key in the header `X-Api-Key`, a multipart form with `file`, `path`, `print` (`true` when the person chose "upload and print", otherwise `false`) and sometimes `plateindex`.
- **The settings** are `print_host`, `printhost_apikey`, `printhost_cafile`, `printhost_authorization_type` (`key` or `user`), `printhost_user`, `printhost_password`.
- **Bambu printers:** OrcaSlicer normally talks to them through Bambu's own network plugin, not a print host. Two vendors' guides (3DPrinterOS and SimplyPrint) describe a setting "Use 3rd-party print host" in the printer's settings that turns the print host on for a Bambu profile. We did not read that line in the source ourselves, and did not try it. **This must be tried in OrcaSlicer before anything is built on it.**

### Proposal 1: the app as a print host for OrcaSlicer on people's own PCs

The app answers as an OctoPrint host: `GET /api/version` and `POST /api/files/local`.

- **A key per person.** An operator makes an upload key for themself under their account. The app stores only its hash, the log names that person, and the key can be removed. A key gives upload and nothing else.
- **The file goes to the archive**, through the same check as any upload. That alone removes "export, find the file, upload" for everyone who slices on a PC.
- **"Upload and print"** (`print=true`) cannot start a print. Two choices for the operator: (a) it is ignored, and the file only lands in the archive; (b) it makes a print request in the queue for that file's model, which then follows the queue's own rules and safeguards, as if the person had pressed "Print" in the app. (b) is what was asked for, and it stays inside the fixed rule that a confirmed transfer and a confirmed start are different states.
- **Where login is off** there are no accounts, so there is nobody to own a key. One shared key made by an administrator would do; the log then says "print host" and the address.
- **Risk:** a second way in to the archive, reachable by anything on the network that has a key. Limits as for uploads (size, type), a failed-key limiter like the login's, and off until an administrator turns it on.

Size: M. Hands-on: one real OrcaSlicer on a PC against the app, with a Prusa profile and, if the setting exists, a Bambu profile.

### Proposal 2: nothing new for the OrcaSlicer in the browser

The browser OrcaSlicer is in a container nobody is logged in to, on a network with no way to the app. Giving it a key to the app would let anyone who gets in put files in the archive without the click by a named operator that the exchange folder requires. So for it the exchange folder stays the way in, and "Use this file" stays the step a person takes.

### Proposal 3: ready-made profiles

- **Already there:** the project of a failed slice job, in `to-slice/`, carries the printer, process and filament profiles the app chose. Opening it sets OrcaSlicer up for that job.
- **A small step:** a starter project per model and nozzle in the farm, in `to-slice/` (an empty plate with the farm's default profiles). The slicer service would make them; whether its OrcaSlicer can export a project with no model is not tried.
- **Not proposed: writing into OrcaSlicer's own settings folder.** Its presets are files in its config folder, in a format that follows the OrcaSlicer version, and in the browser set-up that folder belongs to the untrusted container. The app shares only the exchange folder with it, and that boundary is worth more than the convenience.
- **Never:** printer addresses, serial numbers or access codes in anything the app gives OrcaSlicer. OrcaSlicer does not talk to the printers here; the app does.

The study of every connection OrcaSlicer has, in both directions, is in [orca-link.md](orca-link.md) (2026-12-07). It confirms that the setting "Use 3rd-party print host" exists in the source.

### To decide with the operator

1. Build proposal 1? And if so, does "upload and print" make a queue request (b) or only an archive file (a)?
2. Try "Use 3rd-party print host" on a Bambu profile in the operator's own OrcaSlicer, with any OctoPrint-type address, to see whether the upload button appears.
3. Starter projects per model (proposal 3): wanted?

Sources: OrcaSlicer's source on GitHub (SoftFever/OrcaSlicer, the two files above); 3DPrinterOS, "Connect OrcaSlicer to 3DPrinterOS"; SimplyPrint, "The OrcaSlicer SimplyPrint integration".

