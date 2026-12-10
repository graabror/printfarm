# The installer: what it does, and what more a USB stick can carry

**To install, follow the short pages:** [from a USB stick](install-usb.md) or [on Linux with internet](install-linux.md). Both run the same file, `printfarm-installer.sh`. This page is for the person who builds the stick or helps with the installation: what the installer does step by step, the Docker way, moving an installation to Docker, and a stick for a machine without a network.

The guide to print for the person at the machine is `Printfarm-guide.pdf` (source: `packaging/usb/guide.html`).

The installer and the guide are in English only.

## What the installer does

`printfarm-installer.sh` is a shell script with the `.deb` packages for amd64 and arm64 inside ([deb.md](deb.md)). It fetches nothing from the network.

1. Asks for sudo if needed, and logs everything to `/var/log/printfarm-install.log`, with a copy as `printfarm-install.txt` next to the file on the USB stick.
2. Checks the machine: Debian, Ubuntu or Raspberry Pi OS, 64-bit, a new enough libc6, and enough space. 32-bit Pi OS gets its own message.
3. Unpacks the package for the architecture and checks the checksum.
4. New install, update or the same version:
   - **New:** stops if port 8000 is in use (for example by printfarm in Docker), and sets the machine name to `printfarm`, so `http://printfarm.local` works where avahi runs (Pi OS and Ubuntu with a desktop).
   - **Update:** waits until no printer has a transfer or start from the app in progress (`starting` in `/healthz`, up to 5 minutes). Older versions that do not report this require the operator to press Enter. Prints in progress continue on the printers. The machine name is not changed.
   - **Newer version installed:** stops. Rolling back is done by hand ([deb.md](deb.md)).
5. **New install only:** asks who must log in, before anything is changed: nobody, only from outside the local network (the default, also when nobody answers the questions), or everyone. With login it asks for the administrator's user name. The choice is written to `PRINTFARM_REQUIRE_LOGIN` in `printfarm.env` after the package is installed, and the administrator is made at the end with `printfarm create-admin`, which asks for the password itself. After a restore the users come from the backup, so none is made. Unattended, the answers come from environment variables: `PRINTFARM_INSTALL_LOGIN`, `PRINTFARM_INSTALL_ADMIN` and `PRINTFARM_ADMIN_PASSWORD`. An update asks nothing and keeps the setting.
6. `dpkg -i --force-confold` (never fetches anything from the network), so changes in `/etc/printfarm/printfarm.env` are kept. Waits up to 5 minutes if dpkg is locked by automatic updates.
7. Waits up to 2 minutes for `/healthz`. At the end it asks printfarm on every address of the machine and every port it should answer on, and prints the addresses in two groups. **Confirmed:** printfarm answered there just now, asked from the machine itself. **Not confirmed:** a `.local` name the machine could not look up itself, which other devices find on their own. A port that gave no answer is named, and so is an active firewall (`ufw`). Confirmed says that printfarm answers on the machine; a firewall or a guest network between the machine and another device can still stop it. Addresses of Docker's own networks are left out. The Docker way and the move to Docker end the same way.
8. **New install only:** finds backups (`.zip` from Settings › Backup or `sudo printfarm backup`) right next to the file on the USB stick with `printfarm backup-scan`, and shows them newest first in a numbered list with the date, the number of printers and jobs, and whether the key or the file archive is missing. `0` gives an empty printfarm. The chosen backup is copied to `/var/lib/printfarm/backups/from-usb-…`, the service is stopped, and `printfarm restore` checks and restores it (it asks for the passphrase if the backup has the key). If that fails, for example on a wrong passphrase, the list comes back. Without the key, the final message says the access codes must be entered again. On an update, the backups on the stick are never touched (operator 2026-12-06).

`--check` does steps 1 to 4 without changing anything.

## The Docker way (scenario A)

The design is in [installer-docker.md](../design/installer-docker.md). It is offered on a new machine, and as a move for a machine that has printfarm installed the simple way ("Moving an installation to Docker" below), when the Docker delivery folder (`printfarm-docker-<version>/` from `packaging/docker/build.py`, with the image for the machine's architecture and `SHA256SUMS`) lies next to the installer on the stick. Without the folder the installer works as before and asks nothing about it.

1. **The question:** when the stick carries automatic slicing for this machine's processor (`slicer/` and `third-party/`, as `slicer.txt` names them), "Automatic slicing?": with it (the Docker way; the default, also when nobody answers) or without (the simple way). When the stick carries the Docker folder without slicing, "Simple / With Docker", where simple is the default, also when nobody answers. Slicing is the default only when Docker can be had without the internet (it is on the machine with Compose v2, or its packages for this system and processor are in `docker/` on the stick) and the machine has the space and memory step 5 asks for; otherwise the default is without it, and the installer says why. Unattended, `PRINTFARM_INSTALL_WAY=simple|docker` decides (E2, 1.0.17).
2. **Checks, before anything is changed:** Ubuntu 24.04 or 26.04, Debian 12 or 13 (Raspberry Pi OS 64-bit counts as Debian), port 8000 free, enough space, and the checksums of the files in the folder. `--check` stops here.
3. **An existing installation is never touched.** If printfarm already runs in Docker on the machine (the folder `/opt/printfarm-docker` with data, a Compose project elsewhere, or a `printfarm` container), the installer says so and changes nothing. A first attempt that stopped before printfarm answered is set up again.
4. **Login,** as in the simple way (step 5 above).
5. **Automatic slicing** (also afterwards: `sudo sh printfarm-installer.sh --add slicing`, see [docker.md](docker.md), "Add it with one line"): installed without a question when `printfarm-stick` put it on the stick, since that was the choice when the stick was made; left out, with a note, when the machine has less than about 2.5 GB free under `/var/lib` on top of what printfarm itself needs or less than 2 GB of memory, and with `PRINTFARM_INSTALL_SLICER=no`. What the stick carries for it: the slicer image for this processor in `slicer/printfarm-slicer-<slicer version>-<arch>.tar` and the OrcaSlicer AppImage in `third-party/`, as `slicer.txt` in the Docker folder names them. With yes, the image is checked against the checksum beside it and OrcaSlicer against `slicer.txt` (which is in the folder's `SHA256SUMS`), the image is loaded and OrcaSlicer is put in `slicer-data/`, where the slicer unpacks it at its first start. Nothing is fetched. Without it on the stick, slicing is added later as [docker.md](docker.md) says.
6. **The full OrcaSlicer in the browser:** asked only when it is on the stick (`third-party/orcaslicer-<arch>.tar`, put there by the build tool with `PRINTFARM_STICK_ORCA=yes`), and loaded from there after a check against its checksum. Otherwise it is not asked about: `PRINTFARM_INSTALL_ORCA=yes` fetches it from its source now, for which the machine must be online, or it is added later. `PRINTFARM_INSTALL_ORCA=no|yes`, default no. It runs behind a gate that follows printfarm's login, on port 8443 ([docker.md](docker.md), "The full OrcaSlicer in the browser"). If the image cannot be loaded or fetched, printfarm is installed without it.
7. **Docker:** one that is already there, with Compose v2, is used as it is. Otherwise it is installed from the stick, when the folder `docker/` there has Docker's packages for the machine's system ("A stick for a machine without a network" below). Without them, Docker Engine is installed from Docker's own package source (`download.docker.com`) the way Docker's documentation describes, and the machine **must be online** for this step. A Docker without Compose v2 stops the installer; it never removes programs.
8. **Files:** `/opt/printfarm-docker/` gets `compose.yaml`, `printfarm.env` (mode 0600, with the login choice and the machine's time zone), the update helper and `data/` owned by uid 10001. With slicing, a key for the slicer service is made on the machine and never shown.
9. **Start:** the image is loaded, `docker compose up -d`, and a wait of up to 3 minutes for the container to be healthy. Then the update helper is installed (Settings › Update), the administrator is made with `printfarm create-admin` inside the container, and the machine name is set to `printfarm`.

The address is `http://<IP>:8000`: there is no port 80 in the Docker way. A backup on the stick is not restored by the installer here; it is restored under Settings › Backup afterwards.

## Moving an installation to Docker

A printfarm installed the simple way can be moved to Docker on the same machine, for example to get automatic slicing. Put the folder `printfarm-docker-<version>/` next to the installer on the stick and run the installer as usual. It then asks: update, or move to Docker. Enter alone updates; the move happens only when it is chosen (unattended: `PRINTFARM_INSTALL_MOVE=yes`). The version on the stick must be the same as the installed one or newer.

What it does, in this order:

1. **Checks, before anything is changed:** the files on the stick, Docker (as in the Docker way above), and room on the disk for the data three more times. `--check` stops here.
2. **Sets up the Docker side:** Docker, `/opt/printfarm-docker/` and the images. `printfarm.env` there gets the choices of the installation that is moved: who must log in, the networks, the proxy settings and a slicer service on another machine. The installer names every other setting it did not carry over. The other ports printfarm answered on (port 80 in the default set-up) are written to `compose.override.yaml`, on IPv4 only like port 8000 (docs/operations/docker.md, "Security in the setup"), so the address stays the same.
3. **Waits** until no printer is in the middle of a transfer or a start, as an update does. Prints in progress go on at the printers.
4. **Stops the installed printfarm** and turns it off. It is not removed.
5. **Takes a full backup** with `printfarm backup`, checks that it can be read, and puts a copy next to the installer on the stick. It is taken after the stop, so nothing is lost between the backup and the switch.
6. **Restores the backup** into the Docker installation, with the same key file, so the printers' access codes still work. Users and passwords come with the data.
7. **Proof:** the number of printers and jobs must be the same as before, and printfarm must answer.

If anything from step 4 on fails, the installer stops the Docker side, turns the earlier installation on again, waits until it answers and says what went wrong. Its data is never changed by the move.

Afterwards printfarm runs from `/opt/printfarm-docker/` and is updated under Settings › Update as before. The earlier installation stays on the machine, stopped, with its data in `/var/lib/printfarm`. The installer prints how to go back to it, and how to remove the package when it is no longer needed. Run again on a machine that was moved, the installer says that printfarm runs in Docker and changes nothing.

Not carried over: a slicer service on the machine itself (`PRINTFARM_SLICER_URL` with `127.0.0.1` or `localhost`), the folders for update files (`PRINTFARM_UPDATE_DIRS`: Docker reads USB sticks under `/media`), and backups older than the one the move takes. They are still in `/var/lib/printfarm/backups`.

Simulated only: tried in a Debian 12 container (arm64) without a network, from 0.4.0-beta.10 to 1.0.0-rc.1, including a failed attempt that went back. Not tried on a machine in operation.

## A stick for a machine without a network (scenario B)

The build tool `printfarm-stick` runs on a machine that is online and puts Docker's own packages, and the slicer for automatic slicing, next to the installer, so the printfarm machine needs no network. Making the stick is the only step that uses the internet, and the tool says so. `sh printfarm-stick.sh --help` (`-Help`) says what it does. It comes in two forms that do the same: `printfarm-stick.sh` for macOS and Linux, and `printfarm-stick.ps1` for Windows. Both are in `dist/usb-<version>/` beside the installer.

1. Download only the tool: `printfarm-stick-mac.zip` (double-click `printfarm-stick.command`), `printfarm-stick-windows.zip` (double-click `printfarm-stick.cmd`, which runs the `.ps1` with the execution policy bypassed for that process only), or `printfarm-stick.sh` / `printfarm-stick.ps1` in a terminal. The release tag and the release key are filled in when the release is built (`packaging/usb/build.py`), so it fetches the files of its own version, never "latest": `SHA256SUMS` (+ `.sig`), `printfarm-installer.sh` and, for the Docker way, `printfarm-docker-<version>.tar.gz`, which it unpacks. Every file is checked against `SHA256SUMS`, and the signature with OpenSSL 3 where the computer has it (it says when it cannot). What is already there and checked is not fetched again. A copy from the repository (no tag filled in) fetches no printfarm files and uses the ones beside it.
2. It lists removable volumes (macOS: `/Volumes` whose `diskutil info` says removable, external or USB; Linux: `lsblk` with `RM` 1, mounted; Windows: `Get-Volume` with drive type Removable), asks which, and writes there; never to a non-removable disk, never formatting or deleting. With none found it writes to its own folder and says to copy it. Each is shown with its name and size; with several there is no default, and with several and no keyboard it stops. The system's own volume and `/boot` are never listed, and a stick that cannot be written to is named and not used. `PRINTFARM_STICK_DEST` (`-Dest`) is an expert's override: it writes to any folder given, with no check that it is a stick. Unattended, `PRINTFARM_STICK_WAY` (`simple`, `docker`) answers the first question. At the end everything written is read back and checked, and it says to eject.
3. It asks one question, "Automatic slicing?" (default yes, which is the Docker way with the slicer). It does not ask for the printfarm machine's system or processor: it takes every system (Ubuntu 24.04 and 26.04, Debian 12 and 13, Raspberry Pi OS 64-bit) and both processors, and says so (E2, 1.0.17). A smaller stick for one machine is made with `PRINTFARM_STICK_SYSTEM` and `PRINTFARM_STICK_ARCH` below. Raspberry Pi OS gets the Debian 12 and 13 packages for arm64.
4. It reads Docker's package lists from `download.docker.com`, picks the newest version of the five packages (`containerd.io`, `docker-ce`, `docker-ce-cli`, `docker-buildx-plugin`, `docker-compose-plugin`), shows the size and the free space, and fetches when you press Enter. Each file is checked against the checksum in Docker's list. A second run keeps what is already fetched.
5. **For Debian and Raspberry Pi OS it also brings what Docker needs from the system:** `iptables`, `nftables` and what they depend on, 17 small packages (about 2 MB) from Debian's own package source (`deb.debian.org`), with Debian's signed list. Ubuntu has both programs, so nothing more is brought there.
6. The result is the folder `docker/`: `docker.asc` (Docker's key), `SOURCE.txt` (what was fetched, from where and when) and `<system>/<processor>/` with the packages, `Packages` and the signed `InRelease`, and for Debian a folder `system/` inside it. One system and processor is about 70 MB (85 MB for Debian, where Debian's package list is 13 MB); "everything" is 108 packages and about 650 MB.

Settings, also for a run with no keyboard: `PRINTFARM_STICK_SYSTEM` (`ubuntu-24.04`, `ubuntu-26.04`, `debian-12`, `debian-13`, `pios`, `all`; default `all`), `PRINTFARM_STICK_ARCH` (`amd64`, `arm64`, `both`; default `both`), `PRINTFARM_STICK_SLICER` (`yes`, `no`; default yes, and `no` gives Docker without the slicer) and `PRINTFARM_STICK_YES=1`; in PowerShell `-System`, `-Arch`, `-Slicer` and `-Yes`. When the stick has too little room for everything, the tool says so before anything big is fetched and points to a stick for one machine.

**Automatic slicing (the default).** The tool fetches printfarm's slicer image (`ghcr.io/graabror/printfarm-slicer:<slicer version>`, as `slicer.txt` in the Docker folder names it) for the farm's processor, from ghcr.io without Docker, to `slicer/printfarm-slicer-<slicer version>-<processor>.tar` with a text file beside it (only the image `slicer.txt` locks by its ID; another one under the same tag is refused before anything big is fetched, and the installer checks the archive on the stick against that ID too, through both its OCI index and its `manifest.json`), and the OrcaSlicer AppImage that version uses from OrcaSlicer's GitHub release to `third-party/`, checked against the size and checksum in `slicer.txt` (taken from `slicer.lock`). About 400 MB per processor. A run that is cut off goes on where it stopped, and a second run keeps what is fetched. The installer adds slicing from these files (step 5 of the Docker way above). A Docker folder from before 1.0.13 has no `slicer.txt`; the stick is then made without the slicer.

**How large the stick gets.** At the end the tool says how many MB the stick needs: the installer (about 50 MB), the Docker folder, `docker/`, and `slicer/` and `third-party/` when they are there. For one system and processor with automatic slicing it is about 700 MB (measured with 1.0.16: 671 MB for Ubuntu 26.04 on a PC); for every system and both processors about 1.7 GB (measured: 1673 MB). The full OrcaSlicer for the browser adds about 1.3 GB per processor.

**The full OrcaSlicer (optional).** The tool brings the full OrcaSlicer for the browser only when asked to with `PRINTFARM_STICK_ORCA=yes` (`-Orca yes`); it no longer asks (E2, 1.0.17). With yes it fetches the image `lscr.io/linuxserver/orcaslicer:latest` from its registry, without Docker, to `third-party/orcaslicer-<processor>.tar` (about 1.3 GB per processor, and twice that free space while it is put together), with a text file beside it that says what it is and where it came from. A run that is cut off goes on where it stopped. The installer loads it from there when you answer yes to the full OrcaSlicer (step 6 of the Docker way above), after checking it against the checksum in the text file. The image has no login of its own, so it only ever runs behind printfarm's login ([orca-gui.md](../design/orca-gui.md)). To load it by hand: `docker load -i orcaslicer-<processor>.tar`.

**What the installer does with Docker's packages,** before anything on the machine is changed:

- **The signature.** `InRelease` must be signed by Docker's key, whose fingerprint (`9DC8 5822 9FC7 DD38 854A E2D8 8D81 803C 0EBF CD88`, from Docker's installation page) is written into the installer. It is checked with `gpgv`, or with `sqv` on Debian 13, which has no `gpgv`. The tool cannot check a signature on Windows or macOS, so this is where it is done.
- **The checksums.** The signed file names the checksum of `Packages`, and `Packages` names the checksum of each package. One package of each kind must be there.
- **The system's packages in `system/`** (Debian and Raspberry Pi OS). Their list must be signed by one of the Debian keys the machine already has (`/usr/share/keyrings/debian-archive-keyring.gpg`), and each package must match the list. Only packages that are **not installed** are taken; one that is installed is never replaced from the stick. On Raspberry Pi OS that is `iptables` and two libraries.
- **What Docker needs.** apt is asked, as a simulation, whether the machine then has every program the packages depend on. If not, the installer names them and stops; the machine must then be online once (`sudo apt-get install …`). By the systems' own package lists, Ubuntu 24.04 and 26.04 have `iptables` and `nftables`.

Then the five packages are installed with apt from the stick. No package source for Docker is added, so the system does not update Docker by itself: a newer stick does.

The tool does not fetch printfarm's own files. Get `printfarm-installer.sh` and `printfarm-docker-<version>` yourself first (see "Release" below).

## Ports 80 and 8000

New installs have `PRINTFARM_PORT=8000,80` in `printfarm.env`. The app opens the ports itself (`app/serve.py`), so the client address is the real one (login from outside, `app/web/access.py`). The service only has `CAP_NET_BIND_SERVICE` in addition. The first port must be free. If something else uses port 80, the app answers on 8000 only and says so in the log. The Docker setup is unchanged (port 8000).

Installs that have changed `printfarm.env` keep their port on update.

## Build

From the project root, from a committed tree:

```bash
.venv/bin/python packaging/usb/build.py --build-deb
```

Without `--build-deb`, the `.deb` packages for this tree that are already in `dist/` are used. The result goes to `dist/usb-<version>/`: `printfarm-installer.sh` (about 50 MB), the guide as PDF and HTML, the build tool `printfarm-stick.sh` and `printfarm-stick.ps1`, and `SHA256SUMS`. The PDF is made with Google Chrome if it is installed on the machine.

## Release

The files go on the version's release in GitHub Releases, next to the `.deb` packages, the Docker folder and the signed update files:

```bash
gh release upload v<version> dist/usb-<version>/printfarm-installer.sh dist/usb-<version>/Printfarm-guide.pdf dist/usb-<version>/printfarm-stick.sh dist/usb-<version>/printfarm-stick.ps1 dist/usb-<version>/printfarm-stick-mac.zip dist/usb-<version>/printfarm-stick-windows.zip
```

The release has 17 files in all (round 4, M1): these six; `SHA256SUMS` and `SHA256SUMS.sig` over all of them; the four signed update files `printfarm-update-<version>-deb-amd64.tar`, `-deb-arm64.tar`, `-docker-amd64.tar` and `-docker-arm64.tar`; `printfarm_<version>_amd64.deb` and `printfarm_<version>_arm64.deb` with their `.sha256`; and `printfarm-docker-<version>.tar.gz`. The stick maker fetches `SHA256SUMS`, `SHA256SUMS.sig`, the installer and the Docker archive from the release of its own tag, so all of them must be there before the stick maker is used.

GitHub replaces `+` and `~` in a file name with `.`, so a checksum file that names the package is written with the name the file gets there.

## Tested

