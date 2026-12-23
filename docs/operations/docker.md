# Docker Compose: operation, and installing from files

**To install on a machine that is online, use the one line in [install-docker.md](install-docker.md).** It fetches the image from ghcr.io. This page is for the machine afterwards (where things are, daily use, rolling back, the slicer), and for installing from image files on a machine without a network.

The image is available for **amd64** (ordinary PCs, servers and VMs) and **arm64** (Raspberry Pi 4 and 5 with a 64-bit OS). It is based on `debian:12-slim` and carries the same Python 3.12 and app as the [.deb package](deb.md). The machine fetches nothing from the network: the image is loaded from a file, and Compose has `pull_policy: never`. A Raspberry Pi 5 carries about 800 printers within the app's performance limits (measured with simulated printers, [tiles-and-control.md](../features/tiles-and-control.md#a-raspberry-pi-5)); keep to about 600 to leave room, and use an SSD rather than an SD card. A Pi 4 is not measured.

Needs Docker Engine with Compose v2 (`docker compose`).

## What is delivered

One folder, `printfarm-docker-<version>/`, which can be copied with a USB stick or `scp`:

| File | What |
|---|---|
| `printfarm-<version>-amd64.tar` | the image for amd64 |
| `printfarm-<version>-arm64.tar` | the image for arm64 |
| `compose.yaml` | the app, and the slicer as an optional profile |
| `printfarm.env` | operating options (time zone, login, network) |
| `printfarm-update`, `printfarm-update.path`, `printfarm-update.service` | the helper that installs updates approved in the app ([update.md](update.md)) |
| `compose.ghcr.yaml` | for running from the image on ghcr.io instead of a file ([ghcr.md](ghcr.md)) |
| `SHA256SUMS` | checksums for the files above |

## Install from files

The Linux installer, `printfarm-install-linux.sh`, does all of this, and installs Docker too: it takes this folder from beside it (a USB stick made with its option 2) or fetches it from its own release, and asks about the add-ons ([install-linux.md](install-linux.md), [usb.md](usb.md), "What printfarm-install-linux.sh does"). It then uses `/opt/printfarm-docker`. By hand:

1. Check the files in the folder:

   ```bash
   sha256sum -c SHA256SUMS
   ```

2. Load the image for the machine's architecture (`uname -m`: `x86_64` is amd64, `aarch64` is arm64):

   ```bash
   docker load -i printfarm-<version>-amd64.tar
   ```

3. Create the data folder. The app runs as uid 10001 and must own it:

   ```bash
   mkdir -p data && sudo chown 10001:10001 data
   ```

4. Start:

   ```bash
   docker compose up -d
   ```

The app answers on port 8000, for example `http://192.168.1.50:8000`. The first start creates the database and the key in `./data`.

## Where things are

| What | Where |
|---|---|
| Database, file archive, images, backups and the key `secret.key` | `./data` next to `compose.yaml` |
| Operating options | `printfarm.env` |
| Port on the host | `ports` in `compose.yaml` (`"0.0.0.0:8000:8000"`, the middle number is the host). With `compose.ghcr.yaml` (the lines in [install-docker.md](install-docker.md), `install-docker.sh` and `install-docker.ps1`, and a USB stick on a Mac or a Windows PC): `PRINTFARM_HOST_PORT` in `.env` next to it |
| The program | in the image, read-only |

Keep the whole folder. `./data` and `printfarm.env` are all you need when the app moves to another machine.

## Daily use

Status and health (`healthy` when the monitoring of the printers is running):

```bash
docker compose ps
```

The last lines of the log:

```bash
docker compose logs --tail 100 printfarm
```

After a change in `printfarm.env` or `compose.yaml`:

```bash
docker compose up -d
```

The command line runs in the container. Create an administrator:

```bash
docker compose exec printfarm printfarm create-admin
```

Or make it in the browser: the login page has **Make the first administrator** while there is none. On a new farm with no account, a device on the local network makes it without a code, so make it right after the installation; otherwise `docker compose exec printfarm printfarm setup-code` prints the one-time code it asks for.

Take a backup (ends up in `./data/backups`):

```bash
docker compose exec printfarm printfarm backup
```

Export the setup:

```bash
docker compose exec printfarm printfarm export-config /data/setup.json --with-secrets
```

Restoring a backup in the app works as usual: the app exits, and Docker starts it again with the restored data.

## Update

1. Copy the new folder to the machine, and check it with `sha256sum -c SHA256SUMS`.
2. Load the new image:

   ```bash
   docker load -i printfarm-<new version>-amd64.tar
   ```

3. Use the new `compose.yaml` (it has the new version in `image:`). Keep your own `printfarm.env` and `./data`.
4. Start:

   ```bash
   docker compose up -d
   ```

Before the database is updated, the app takes a backup in `./data/backups/pre-upgrade-…` (see [update.md](update.md)). The previous image stays in Docker until you delete it, and you need it if you have to roll back.

## Roll back

1. Stop:

   ```bash
   docker compose down
   ```

2. Put the database and the key back from the backup. Replace the folder name with the backup you want to use:

   ```bash
   sudo cp data/backups/pre-upgrade-<time>-s21-s22/{printfarm.sqlite3,secret.key} data/
   ```

3. Delete the SQLite side files, and give the files back to uid 10001:

   ```bash
   sudo rm -f data/printfarm.sqlite3-wal data/printfarm.sqlite3-shm
   ```

   ```bash
   sudo chown 10001:10001 data/printfarm.sqlite3 data/secret.key
   ```

4. Put the previous version in `image:` in `compose.yaml` (or use the previous `compose.yaml`), and start:

   ```bash
   docker compose up -d
   ```

If an older version is started without the database being put back, it refuses to start. The container then stays `unhealthy` instead of restarting all the time, and the log says which backup fits (`docker compose logs printfarm`).

## Slicer (optional)

The slicer is OrcaSlicer 2.5.2 (AGPL-3.0; the version `packaging/docker/slicer.lock` pins, whatever OrcaSlicer is installed on your own computer) run by a small service of ours, in its own image, `printfarm-slicer`. It is a separate service in `compose.yaml` with the profile `slicer`, and only starts when you ask for it. The app talks to it over the Docker network. Port 8091 is not open to the host.

The slicer has **its own version**, not the app's (`packaging/docker/slicer.version`), and a new one is published only when the slicer has changed. The compose files name that version. Since 1.0.12 the image is published on ghcr.io only, and only the smaller edition without OrcaSlicer inside: the slicer fetches OrcaSlicer from OrcaSlicer's own releases the first time it starts ([ghcr.md](ghcr.md), "The slicer"). The full image with OrcaSlicer inside is no longer part of a release; it can still be built with `build_slicer.py --full`.

### Add it with one line

Automatic slicing can be added afterwards to printfarm in Docker, with one line in a terminal on the printfarm machine. It keeps the installation's data and settings, adds only the slicer's address and key (`printfarm.env`), the slicer profile (`.env`) and the folder `slicer-data`, and restarts printfarm. The slicer image must be the one printfarm pins by its image ID (`packaging/docker/slicer.version`); another one is removed again. The ID is the image's config digest. Docker's classic image store shows it as the image's ID; the containerd image store (Docker Desktop's default, and new installs of Docker Engine 29) shows the ID of the index or manifest instead, so there the installers and the update helper read the config from what `docker save` writes. That takes a second and writes nothing to disk. Every stop says nothing was changed, and a second run changes nothing.

| How printfarm was installed | The line |
|---|---|
| With `printfarm-install-linux.sh`, from the USB stick or the line (`/opt/printfarm-docker`) | `wget -O printfarm-install-linux.sh https://github.com/graabror/printfarm/releases/latest/download/printfarm-install-linux.sh && sudo sh printfarm-install-linux.sh --add slicer` (`--add slicing`, the older word, works too). Since 1.0.13 the installation keeps the pin of its slicer beside its `compose.yaml` (`slicer.txt`), so the installer of any later release adds the slicer that belongs there. The installer of exactly that slicer's version works too: `https://github.com/graabror/printfarm/releases/download/v<slicer version>/printfarm-installer.sh`, as releases before the split named it. A slicer from before 1.0.13 has no pin, and this line cannot add it ("Enable by hand" below). From a USB stick made with automatic slicing (`sudo sh /media/*/*/printfarm-install-linux.sh --add slicer`) nothing is fetched: the image and OrcaSlicer come from the stick. Otherwise the image is fetched from ghcr.io |
| With the Docker line from ghcr.io (`~/printfarm`) | `curl -fsSL https://raw.githubusercontent.com/graabror/printfarm/main/packaging/docker/install-docker.sh \| sh -s -- --add slicing`. In PowerShell, first `$env:PRINTFARM_ADD = "slicing"` on a line of its own, then the usual `irm … \| iex` line |
| The simple way, without Docker (`.deb`) | Automatic slicing needs Docker. The installer says so, and how to move printfarm to Docker with its printers, jobs, files and users: run `printfarm-install-linux.sh` on the machine and answer `2`, "Move it to Docker" ([usb.md](usb.md), "Moving an installation to Docker") |

The ghcr.io line reads the pin from the tag of the slicer version its `compose.yaml` names, never from `main`. From 1.0.21 an update can change that line to the slicer it belongs with ("The slicer after an update" below). If that slicer is from before 1.0.13 it says that adding slicing needs a newer printfarm first, which is an update, and names a `PRINTFARM_TAG` hold. printfarm restarts for about a minute; prints in progress carry on at the printers.

Without the stick, OrcaSlicer is fetched by the slicer at its first start, from OrcaSlicer's GitHub release, and checked against the lock inside the pinned image. `--check` with the installer says what it would do and changes nothing.

### Enable by hand

1. Fetch the image (needs the network once):

   ```bash
   docker compose --profile slicer pull
   ```

   **Without internet:** the release download has no slicer file; the slicer is only on ghcr.io. The easiest way is the USB stick: `printfarm-stick` puts the slicer and OrcaSlicer for the farm's processor on it, and `printfarm-install-linux.sh` adds them ([usb.md](usb.md)). By hand, on a machine that has internet, run `docker pull --platform linux/amd64 ghcr.io/graabror/printfarm-slicer:<version>` (`<version>` is the slicer's own version, from the `image:` line under `slicer:` in `compose.yaml`; pick the farm's architecture, not that machine's: `linux/arm64` for an arm64 farm such as a Raspberry Pi; an image for the wrong one fails on the farm with "exec format error") and `docker save -o printfarm-slicer.tar ghcr.io/graabror/printfarm-slicer:<version>`, copy the file, and run `docker load -i printfarm-slicer.tar` on the farm. `docker image ls ghcr.io/graabror/printfarm-slicer` must then list that version; otherwise the slicer tries to fetch it from ghcr.io and waits. Then put the OrcaSlicer AppImage named in `slicer.lock` (for amd64 `OrcaSlicer_Linux_AppImage_Ubuntu2404_V2.5.2.AppImage`) in `./slicer-data/` by hand, before the slicer is started. It is used when its checksum matches.

2. Create the data folder. The slicer also runs as uid 10001:

   ```bash
   mkdir -p slicer-data && sudo chown 10001:10001 slicer-data
   ```

3. Set the address and a shared key in `printfarm.env`. The same file is read by both containers:

   ```
   PRINTFARM_SLICER_URL=http://slicer:8091
   PRINTFARM_SLICER_KEY=<long random text, for example from openssl rand -hex 32>
   ```

4. Start both:

   ```bash
   docker compose --profile slicer up -d
   ```

Without a key the slicer refuses to start, and the log says what is missing (`docker compose logs slicer`). `docker compose ps` shows `healthy` when OrcaSlicer and the profiles are in place. The app shows the slicer version under Settings › Slicing, and says so there when the slicer is older than the app needs.

### From 1.0.11 or earlier: move the slicer

A farm set up before 1.0.12 names its own slicer image in `compose.yaml` (`image: printfarm-slicer:<version>` with `pull_policy: never`), loaded from a file that came with the release. Releases no longer have that file, and an update never changes this old kind of line: the old slicer keeps running. It slices with Standard, but Strong, Fast, Fine detail where it adds thinner layers, and Adjust fail with "The slicing service is too old", and Settings › Slicing says so. The update helper says it too, in the update's status. Move it once:

1. In `compose.yaml`, under `slicer:`, change the image line to `image: ghcr.io/graabror/printfarm-slicer:<version>`, where `<version>` is the slicer's own version, not printfarm's: the one the `compose.yaml` of the printfarm you run names and replace `pull_policy: never` with `pull_policy: missing`.
2. **With internet:**

   ```bash
   docker compose --profile slicer pull
   ```

   **Without internet:** the release download has no slicer file; the slicer is only on ghcr.io. The easiest way is the USB stick: `printfarm-stick` puts the slicer and OrcaSlicer for the farm's processor on it, and `printfarm-install-linux.sh` adds them ([usb.md](usb.md)). By hand, on a machine that has internet, run `docker pull --platform linux/amd64 ghcr.io/graabror/printfarm-slicer:<version>` (pick the farm's architecture, not that machine's: `linux/arm64` for an arm64 farm such as a Raspberry Pi; an image for the wrong one fails on the farm with "exec format error") and `docker save -o printfarm-slicer.tar ghcr.io/graabror/printfarm-slicer:<version>`, copy the file, and run `docker load -i printfarm-slicer.tar` on the farm. `docker image ls ghcr.io/graabror/printfarm-slicer` must then list that version; otherwise the slicer tries to fetch it from ghcr.io and waits. Then put the OrcaSlicer AppImage named in `slicer.lock` (for amd64 `OrcaSlicer_Linux_AppImage_Ubuntu2404_V2.5.2.AppImage`) in `./slicer-data/` by hand, before the slicer is started. It is used when its checksum matches. The old image had OrcaSlicer inside; the new one takes it from there.
3. Start it: `docker compose --profile slicer up -d`. Settings › Slicing then shows the new version and no warning.

The old image can be removed afterwards: `docker image rm printfarm-slicer:<old version>`. A plain `docker compose up -d` without the slicer profile, and the update helper, never fetch the slicer: only `--profile slicer` (or `COMPOSE_PROFILES=slicer`) does.

### What is in the image

- `ubuntu:24.04`, locked by digest. OrcaSlicer for Linux is built for Ubuntu 24.04, so the image does not use `debian:12-slim` like the app.
- The system libraries OrcaSlicer needs (GTK 3, WebKitGTK 4.1, OpenGL, Xvfb and more). They are ordinary Ubuntu packages from snapshot.ubuntu.com at a fixed point in time, locked by version and checksum. The packages' own install scripts are not run.
- OrcaSlicer, unchanged from the official AppImage (amd64 and aarch64), unpacked without FUSE: fetched or taken from `./slicer-data` the first time the slicer starts, into `./slicer-data/orcaslicer-app/<version>` (in the full image, built with `--full`, it is in `/opt/orcaslicer`).
- The service `printfarm-slicer` in `/opt/printfarm-slicer`, with the system profiles for Bambu Lab and Prusa from the source code of the same version.
- Licences in `/opt/printfarm-slicer/licenses`: the AGPL text, `SOURCE-CODE.txt` with version, checksum and where the source code is, and `ubuntu-packages.txt` with all the Ubuntu packages and their source packages.

See the licences in the image:

```bash
docker compose exec slicer cat /opt/printfarm-slicer/licenses/SOURCE-CODE.txt
```

### The slicer after an update

Since 1.0.21 every printfarm knows which slicer version it belongs with (the slicer's own version, pinned by its image ID for each processor), and the update helper brings the slicer along. Nothing is fetched by itself.

- **Settings › Slicing** shows the slicer in use and the one this printfarm belongs with, and says so when a newer one belongs with it. Slicing goes on meanwhile with the slicer in use.
- **With the update, without internet:** upload the slicer file under Settings › Update, beside the update file. It is the file `docker save` makes, named `printfarm-slicer-<version>-<amd64|arm64>.tar` (how to make it: "Enable by hand" above, step 1). The app keeps it only if it is exactly the pinned image and carries no other name. When the update is installed, the helper switches the slicer by itself.
- **Update the slicer** (Settings › Slicing, administrators): asks the helper to switch now. It uses an uploaded slicer file, or the image if it is on the machine already, and otherwise fetches it from ghcr.io (needs the network).
- **How the helper switches:** new slice jobs wait in the queue, and the helper waits until no slicing runs, at most 15 minutes; if one still runs, nothing is changed and it says so. It checks the image ID, keeps the previous file as `compose.yaml.before-slicer`, changes only the slicer's image line, and starts the slicer. If the new slicer has not answered "healthy" with the pinned image within 15 minutes, the previous line comes back and the previous slicer runs again. The previous slicer image is never removed.
- **Go back to …** (Settings › Slicing, after a switch): switches back to the slicer from before, which is still on the machine. By hand: `cp compose.yaml.before-slicer compose.yaml` and `docker compose up -d slicer`.
- The result is under Settings › Slicing and in the update's status. After every update the helper writes it anew, also when the slicer was already the right one, so a message from an earlier run does not stay. A new OrcaSlicer that the new slicer needs is fetched by the slicer at its first start, as when it was added; without internet, put the AppImage named in its `slicer.lock` in `./slicer-data` first, or the new slicer does not become healthy and the helper goes back.
- **The helper from 1.0.21 is needed**, and it is not replaced by an update: copy `printfarm-update`, `printfarm-update.path` and `printfarm-update.service` from the new Docker folder over the old ones and run `sudo ./printfarm-update install` once. Until then Settings › Slicing says the slicer cannot be switched from there, shows no buttons, and Settings › Update takes no slicer file (the new helper leaves `data/updates/helper.json` to say it can). A request to the helper that is more than an hour old is not carried out late; ask again.
- **Set up with the Docker line from ghcr.io:** the helper is not used there. Change the slicer's image line in `compose.yaml` to the version Settings › Slicing names, then `docker compose --profile slicer pull` and `docker compose --profile slicer up -d`.
- A farm from before 1.0.12 (`image: printfarm-slicer:<version>`) is left alone; move it as described above first.

### Data and display

- `./slicer-data` has uploaded custom profiles (`user-profiles`) and OrcaSlicer's data folder. The slice jobs are kept temporarily in `/tmp` in the container.
- The slicer runs without a display. If OrcaSlicer still needs one (messages about `DISPLAY` or GTK in `docker compose logs slicer`), add `PRINTFARM_SLICER_XVFB=1` to `printfarm.env` and run `docker compose --profile slicer up -d`. OrcaSlicer then gets an invisible X display (Xvfb), which is already in the image.

### Remove the slicer

```bash
docker compose --profile slicer down
docker image rm ghcr.io/graabror/printfarm-slicer:<version>
```

Also remove `PRINTFARM_SLICER_URL` from `printfarm.env`, so the app does not try to slice.

## The camera add-on (optional)

Camera pictures from X1, H2 and P2S printers need the program ffmpeg; P1 and A1 do not. printfarm does not ship it. "LAN-only liveview" must also be on at the printer.

**With one line,** on printfarm installed with `printfarm-install-linux.sh`: `sudo sh printfarm-install-linux.sh --add camera`. It takes ffmpeg from a USB stick made with it, or else from its release page on GitHub (about 60 MB), checks it, puts it in `addons/` beside `compose.yaml`, and restarts printfarm. The folder is mounted read-only as `/opt/addons`.

**With the Docker line from ghcr.io** (`~/printfarm`, also under Docker Desktop on a Mac or Windows): `curl -fsSL https://raw.githubusercontent.com/graabror/printfarm/main/packaging/docker/install-docker.sh | sh -s -- --add camera` (in PowerShell: `$env:PRINTFARM_ADD = "camera"` on a line of its own, then the install line). It fetches ffmpeg from its release page as `ffmpeg.lock` names it, checks the archive and the program in it, unpacks it with the Python in printfarm's own image (so a Mac or Windows needs no `xz`), runs it once in the container, and puts it in `addons/`. The mount goes in `compose.override.yaml`, made from `compose.addons.yaml`, so `compose.yaml` stays as the line gave it; a `compose.override.yaml` of your own is never replaced, and the line says so. Installed from a USB stick for a Mac or a Windows PC, it is added from the stick.

**By hand:** put an ffmpeg program for the machine's processor in `addons/ffmpeg` beside `compose.yaml` (`chmod 755 addons/ffmpeg`), add the line `- ./addons:/opt/addons:ro` under `volumes:` of the service `printfarm`, and run `docker compose up -d`. Settings › Add-ons then shows its version. `ffmpeg.lock` in `packaging/docker/` names the build printfarm is tested with.

Another file: `PRINTFARM_FFMPEG=<path inside the container>` in `printfarm.env`. When it is set, only that file is used.

**Remove it:** delete `addons/ffmpeg`. The camera box then says what is missing.

### Live view: a reverse proxy, and the process list

Live view ([camera-addon.md](../features/camera-addon.md), "Live view") sends each viewer a stream of JPEG pictures over one HTTP connection that stays open while the view is live (at most 5 minutes at a time).

- **Behind a reverse proxy, use HTTP/2 towards the browsers.** Over HTTP/1.1 a browser opens about six connections to one address, across all its tabs, and every live view holds one of them; the app's own live updates hold another. With HTTP/2 all of them share one connection, and the limit does not apply. Caddy uses HTTP/2 by itself; in nginx it is `http2 on;` (or `listen 443 ssl http2;` in older versions) in the `server` block.
- **The proxy must not hold the pictures back.** The app sends `X-Accel-Buffering: no`, which nginx follows; another proxy needs its response buffering off for `/api/printers/`. A time limit for a response is no problem as long as it is longer than the gap between two pictures (a second or less); nginx's `proxy_read_timeout` of 60 s is fine.
- **The process list.** For an X1, H2 or P2S printer, live view runs ffmpeg, which reads the camera through a small proxy inside the app. ffmpeg's command line, which every user on the machine can read in the process list, holds only a local address and a one-time token, never the printer's access code; the proxy takes one connection, ffmpeg's, and only with that token. To hide even that from other users on the machine, mount `/proc` with `hidepid=invisible` (Linux 5.8 or later):

  ```bash
  echo 'proc /proc proc defaults,hidepid=invisible 0 0' | sudo tee -a /etc/fstab && sudo mount -o remount /proc
  ```

  In Docker the container's processes are listed on the host too, so this is a setting on the host, not in the container. A setting such as `ProtectProc=` in a systemd unit does not do this: it limits what that service itself sees, not who sees it. On a machine with a desktop, check afterwards that its tools still work (some need the `gid=` option to see processes); on a server without one it is usually fine. Leaving it off is safe: the token is worth nothing once ffmpeg has connected.

## The full OrcaSlicer in the browser (optional)

The slicer service above has no screen: it runs OrcaSlicer from the command line. The full OrcaSlicer, to fix a model when automatic slicing fails, can run beside printfarm in the same Compose setup. It is the profile `orca-gui` in `compose.yaml`, with two services:

| Service | What it is |
|---|---|
| `orca-gui` | The OrcaSlicer image (`lscr.io/linuxserver/orcaslicer` by default). Not part of printfarm and not in our packages: Docker fetches it from its own source, or you load it from a file. It has no port on the host and sits on a network with no way out |
| `orca-gate` | A small gate from the printfarm image. It is the only way in, on port 8443 with HTTPS, and it follows printfarm's login |

**Add it with one line,** on printfarm installed with `printfarm-install-linux.sh`: `sudo sh printfarm-install-linux.sh --add orca`. It takes the image from a USB stick made with it (`third-party/orcaslicer-<arch>.tar`, checked against its checksum), or else fetches it from its source (about 1.3 GB), adds the gate's key and the profile, and restarts printfarm. By hand: "Turn it on" below.

**With the Docker line from ghcr.io** (also under Docker Desktop): the same line with `--add orca` (in PowerShell `$env:PRINTFARM_ADD = "orca"`). It puts the two services in `compose.override.yaml` (from `compose.addons.yaml`), fetches the OrcaSlicer image for this computer's processor (arm64 on a Mac with an Apple chip), adds the gate's key and the `orca-gui` profile, and starts it. **It needs about 4 GB of memory in Docker**; under Docker Desktop the line says when Docker has less, and where to give it more (Resources, then Memory, in Docker Desktop's settings). Installed from a USB stick that carries it, it is added from the stick.

**What the login means.** OrcaSlicer has no login of its own, and its web interface has a terminal that is root inside its container. The gate lets in exactly those printfarm lets in as operators:

- Login required in printfarm: only a logged-in operator gets in, through the button "Open OrcaSlicer". Logging out, or removing the account, closes OrcaSlicer within a minute.
- No login in printfarm (`PRINTFARM_REQUIRE_LOGIN=off`, or the local network with `remote`): every device on that network gets in, as in printfarm itself.
- Whoever gets in can do anything inside that one container. It sees only the exchange folder below. It cannot reach printfarm, the printers or the internet.

### Turn it on

```
mkdir -p orca-gui-data orca-gate-data orca-exchange
sudo chown 10001:10001 orca-gui-data orca-gate-data orca-exchange
```

In `printfarm.env`, remove the `#` and fill in the key (`openssl rand -hex 24` makes one):

```
PRINTFARM_ORCA_GATE_KEY=<at least 24 random characters>
PRINTFARM_ORCA_GATE_PORT=8443
PRINTFARM_ORCA_EXCHANGE=/exchange
```

Then:

```
docker compose --profile orca-gui up -d
```

- **The image** is fetched from its source the first time (about 1.3 GB). On a server without a network, load it first: `docker load -i orcaslicer-<arch>.tar`. The build tool `printfarm-stick` can put that file on a USB stick ([usb.md](usb.md), "A stick for a machine without a network").
- **Another image:** `ORCA_GUI_IMAGE=<image>` in a file `.env` next to `compose.yaml`. It must serve plain HTTP on port 3000 inside the Docker network.
- **The certificate.** The picture in the browser needs HTTPS, so the gate makes its own certificate in `./orca-gate-data`. The browser warns the first time, on each device; accept it for this address. `ORCA_GATE_NAMES=farm.lan,10.0.0.5` in `printfarm.env` puts the server's names in the certificate (remove the two files in `./orca-gate-data` and restart the gate to make a new one).
- **Another port:** change the left number of `"8443:8443"` in `compose.yaml` and set the same in `PRINTFARM_ORCA_GATE_PORT`.
- Without the key the gate refuses to start, and `docker compose logs orca-gate` says what is missing.

### Use it

- "Open OrcaSlicer" is on the Files page and on a failed slice job. It opens a new tab.
- **The archive is in OrcaSlicer.** The folder `printfarm/archive` in OrcaSlicer's home folder shows the file archive with its folders. Open any model, project or sliced file from there. Save a file in one of the folders, and it is in the archive, in that folder, a few seconds after the save is finished, marked "From OrcaSlicer". A folder you make there becomes a folder in the archive when a file is saved in it. A file saved right in `printfarm`, beside `archive`, goes to the top of the archive.
  - Nothing you delete, move or overwrite inside OrcaSlicer changes the archive. The archive's files are read only there, and the folder is put back as the archive is.
  - The file was added by "OrcaSlicer (browser)", not by a named person: the OrcaSlicer container has no login the app can trust. Whoever sends it to a printer is named as always.
- **The exchange folder** (`./orca-exchange`) is shared by the two. In OrcaSlicer it is the folder `printfarm` in the home folder:
  - `printfarm/to-slice` has the project of each failed slice job, with the profiles the app chose. Open it there.
  - Export the sliced file to `printfarm/sliced`. The file page of the failed job then lists it with "Use this file", or with the reason when it does not fit the job's model, nozzle and material.
- "Use this file" does what "Upload sliced file" does: the file goes through the same check, into the archive as the variant, with your name on it, and the queue goes on. Nothing in the folder is ever used without that click.
- Settings › Slicing shows whether the folder is found, how many files wait and how many files the archive shows in OrcaSlicer.
- Closing OrcaSlicer's window does not end it: the image starts it again within a few seconds (`RESTART_APP` in `compose.yaml`).

**An installation made before 2026-12-07** has a `compose.yaml` without two lines under `orca-gui`. Without the first, the files under `printfarm/archive` cannot be opened; without the second, a closed OrcaSlicer stays closed. Add them and run `docker compose --profile orca-gui up -d`:

```yaml
    environment:
      RESTART_APP: "true"
    volumes:
      - ./data/files:/printfarm-store:ro
```

### Turn it off

```
docker compose --profile orca-gui down
```

Comment out the three lines in `printfarm.env` and run `docker compose up -d`. `./orca-gui-data` holds OrcaSlicer's own settings; remove it if you do not want them.

### Your own OrcaSlicer on another address

Without the gate key, an administrator can instead write the address of any OrcaSlicer with a web interface under Settings › Slicing. The app then only links to it: the project is downloaded and the result uploaded by hand, and that web interface has no login, so keep it on the local network.

## Security in the setup

- The app runs as uid 10001, not root, without extra privileges (`cap_drop: ALL`, `no-new-privileges`).
- The program is read-only. Only `/data` and a temporary in-memory `/tmp` are writable.
- The logs are rotated (5 files of 10 MB).
- printfarm is published on IPv4 only (`"0.0.0.0:8000:8000"`). Docker keeps the source address of browsers on the local network, so telling the local network from outside (Settings › Remote access) works as with .deb.
- Why not IPv6: with `"8000:8000"` Docker also answers on the machine's IPv6 address, and when its network has no IPv6 it hands those connections on from its own gateway, a private address. A visitor from the internet then looks like a device on the local network, and with "only from outside" needs no password. `0.0.0.0` closes that path.
- Pasting the one-line install again (the update for an installation from ghcr.io) changes a port line that is as it was shipped, and says so; a port line you changed yourself is left alone. An installation from files or a USB stick keeps its `compose.yaml` through updates under Settings › Update, and the installer on a USB stick never changes an installation in Docker. Made before 1.0.16, change the line by hand, in the folder with `compose.yaml` (`/opt/printfarm-docker` after a USB stick):

  ```bash
  sudo sed -i 's/"8000:8000"/"0.0.0.0:8000:8000"/' compose.yaml && sudo docker compose up -d
  ```

  A port you changed yourself, and a port in `compose.override.yaml` (written when an installation was moved to Docker), is changed the same way: put `0.0.0.0:` in front of it. On Linux, the app writes a warning in the log and on Attention the first time after a start that a request comes from Docker's gateway. That is also what opening printfarm on the machine itself (`localhost`) looks like, so it is harmless once `compose.yaml` has `0.0.0.0`. A health check on `/healthz` from the machine itself (Docker, monitoring, `curl` after an install) does not count; every other address does. Once you have checked the port, an administrator can press **Seen, hide** on the line. The log entry stays, and the log says who hid it. The next request from Docker's gateway shows the line again and writes a new log entry, so a visitor who comes later is never hidden by an earlier press. On a page opened on the machine itself (`localhost`), which also comes from the gateway, the line would come back at once, so the button is left out there and a note says to open printfarm by the machine's address on the network to hide it. Docker Desktop on a Mac or a Windows PC hands every device on that way, so it gives no warning there.

## Remove

```bash
docker compose down
```

Delete the image with `docker image rm printfarm:<version>`. `./data` is never touched by Docker. Delete the folder yourself if the data is not to be used again.

## Build (development machine with network)

The image is built without Docker, with the same Python and wheels as the .deb package. The base image is locked by digest in `packaging/docker/base.lock`.

```bash
.venv/bin/python packaging/docker/build.py --arch amd64,arm64 --pyc-python <python3.12>
```

- `--offline` uses only what has already been downloaded.
- `--pyc-python` points to a Python 3.12 that produces precompiled bytecode. Without it the app compiles everything on every start, since the image is read-only.
- `--pin-base` looks up `debian:12-slim` again and writes a new `base.lock` (for security updates in Debian).

The build reads the image back before accepting it. It stops if a digest does not match, a required file is missing, or machine code is for the wrong architecture. The same commit gives a byte-identical image.

### The slicer image

The slicer is built only when its version in `packaging/docker/slicer.version` is not on ghcr.io yet:

```bash
python3 scripts/publish_ghcr.py --slicer-published
```

```bash
python3 packaging/docker/build_slicer.py --arch amd64,arm64
```

The images are tagged with the slicer's version, `printfarm-slicer-ghcr-<slicer version>-<arch>.tar`, on the machine that builds: they go to ghcr.io, not into the release download. One slicer version is one image whichever commit or machine builds it: its build id, revision and time come from `slicer.version`, the wheels are locked by sha256 in `slicer-requirements.txt` (pip refuses another file), what pip writes about the install itself is left out, the service's code is exactly the Git-tracked files the version counts (an untracked `.py` in `slicer/printfarm_slicer` stops the build) with LF line endings, and a second `bump` of the same version keeps its time. When the slicer changed since that version was set, the tag ends in `-unversioned`, and `publish_ghcr.py` refuses it. `--full` also builds the full image with OrcaSlicer inside, which is not part of a release.

**A change to the slicer needs a new version.** `scripts/slicer_version.py` keeps a fingerprint of what the image is built from (`slicer/`, `build_slicer.py`, `slicer.lock`, `slicer-files/`, `slicer-requirements.txt`, `squashfs.py` and `elfinfo.py`; the OrcaSlicer program, its source and so the profiles are locked in `slicer.lock`). `scripts/release_check.py` fails with "the slicer changed since version … without a new version" until it is bumped:

```bash
python3 scripts/slicer_version.py bump 1.0.13
```

That writes the version into `slicer.version`, the service (`slicer/printfarm_slicer/__init__.py`) and both compose files. `build.py` and the Debian helper are shared with the app's image and are not in the fingerprint: a change there that matters to the slicer needs a bump by hand.

Everything is locked in `packaging/docker/slicer.lock`: the OrcaSlicer files (AppImage and source code) with checksums from the GitHub release, the base image, the point in time in snapshot.ubuntu.com, the package lists and every package with its checksum. Downloads go to `build/cache/slicer`. The archives, the source tarball and a new `SHA256SUMS` go into the same folder as the app image.

- `--offline` uses only what has already been downloaded.
- `--pin` looks up `ubuntu:24.04` and the package lists again and resolves the dependencies for `roots` in `slicer.lock`. Change `stamp` and `url` under `snapshot` first to get newer Ubuntu packages.
- The Ubuntu packages and the AppImage are compressed with zstd. If the Python lacks `compression.zstd`, the builder restarts itself with a locked Python 3.14 (for the build only; it does not go into the image).

The build reads the image back before accepting it, as for the app. It also checks that every library a binary in the new layers asks for exists in the image where the program loader looks.
