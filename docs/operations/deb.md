# The .deb installation: operation, and installing the package by hand

**This is printfarm without Docker.** The usual way to install on Linux is printfarm in Docker, with the add-ons: [on Linux with internet](install-linux.md) or [from a USB stick](install-usb.md). The `.deb` is for a machine that should not run Docker, or has no systemd. It is installed with `printfarm-deb-installer.sh` (below) or by hand. This page is also for the machine afterwards: where things are, daily use, rolling back and removing.

The package is available for **amd64** (ordinary PCs and servers) and **arm64** (Raspberry Pi 4 and 5 with Pi OS 64-bit). It carries its own Python 3.12 and all dependencies, so the installation fetches nothing from the network. The slicer service is not included, see [slicing.md](../features/slicing.md). The Docker setup is in [docker.md](docker.md). A Raspberry Pi 5 carries about 800 printers within the app's performance limits (measured with simulated printers, [tiles-and-control.md](../features/tiles-and-control.md#a-raspberry-pi-5)); keep to about 600 to leave room, and use an SSD rather than an SD card. A Pi 4 is not measured.

Made for:
- Ubuntu 24.04 and 26.04
- Debian 12 and 13
- Raspberry Pi OS 64-bit, bookworm or newer (based on Debian 12 or 13)

The package needs glibc 2.28 or newer. 32-bit Pi OS is not supported.

## Install with printfarm-deb-installer.sh

`printfarm-deb-installer.sh` is on the release page: a shell script with the `.deb` packages for amd64 and arm64 inside. It installs printfarm, or updates it, and fetches nothing from the network. It has no add-ons: automatic slicing needs printfarm in Docker, and for the camera pictures from X1, H2 and P2S printers you add ffmpeg yourself ("The camera add-on" below). For a machine without internet, copy it to the top of a USB stick yourself; the stick maker makes only sticks for printfarm in Docker.

```bash
sudo sh /media/*/*/printfarm-deb-installer.sh
```

On a machine with internet, download it from the release page and run `sudo sh printfarm-deb-installer.sh`. `--check` checks the machine and changes nothing; `--help` says the same as this section.

What it does:

1. Asks for sudo if needed, and logs everything to `/var/log/printfarm-install.log`, with a copy as `printfarm-install.txt` next to the file on the USB stick.
2. Checks the machine: Debian, Ubuntu or Raspberry Pi OS, 64-bit, a new enough libc6, and enough space. 32-bit Pi OS gets its own message.
3. Unpacks the package for the architecture and checks the checksum.
4. New install, update or the same version:
   - **New:** stops if port 8000 is in use, and sets the machine name to `printfarm`, so `http://printfarm.local` works where avahi runs (Pi OS and Ubuntu with a desktop). With a second printfarm machine on the network, the name becomes `printfarm-2.local`; the last screen shows the right one.
   - **Update:** waits until no printer has a transfer or start from the app in progress (`starting` in `/healthz`, up to 5 minutes). Older versions that do not report this require the operator to press Enter. Prints in progress continue on the printers. The machine name is not changed.
   - **Newer version installed:** stops. Rolling back is done by hand ("Roll back" below).
5. **New install only:** asks "Who must log in to printfarm?", before anything is changed: on the local network, No login (the default, also when nobody answers the questions) or Login required. Access from outside the local network starts Off and is turned on under Settings › Remote access. With login it asks for the administrator's user name. The choice is written to `PRINTFARM_REQUIRE_LOGIN` in `printfarm.env` after the package is installed, and the administrator is made at the end with `printfarm create-admin`, which asks for the password itself. After a restore the users come from the backup, so none is made. Unattended, the answers come from environment variables: `PRINTFARM_INSTALL_LOGIN`, `PRINTFARM_INSTALL_ADMIN` and `PRINTFARM_ADMIN_PASSWORD`. An update asks nothing and keeps the setting.
6. `dpkg -i --force-confold` (never fetches anything from the network), so changes in `/etc/printfarm/printfarm.env` are kept. Waits up to 5 minutes if dpkg is locked by automatic updates.
7. Waits up to 2 minutes for `/healthz`. At the end it asks printfarm on every address of the machine and every port it should answer on, and prints the addresses in two groups: "printfarm answered at these addresses when tested from this machine", and "Addresses to try from your device (untested from this machine)": a `.local` name the machine could not look up itself, which other devices find on their own. A port that gave no answer is named, and so is an active firewall (`ufw`). An answer there says that printfarm answers on the machine; a firewall or a guest network between the machine and another device can still stop it. Addresses of Docker's own networks are left out.
8. **New install only:** finds backups (`.zip` from Settings › Backup or `sudo printfarm backup`) right next to the file on the USB stick with `printfarm backup-scan`, and shows them newest first in a numbered list with the date, the number of printers and jobs, and whether the key or the file archive is missing. `0` gives an empty printfarm. The chosen backup is copied to `/var/lib/printfarm/backups/from-usb-…`, the service is stopped, and `printfarm restore` checks and restores it (it asks for the passphrase if the backup has the key). If that fails, for example on a wrong passphrase, the list comes back. Without the key, the final message says the access codes must be entered again. On an update, the backups on the stick are never touched (operator 2026-12-06).

`--check` does steps 1 to 4 without changing anything.

**Never beside printfarm in Docker.** If printfarm runs in Docker on the machine, the installer says so and changes nothing: printfarm in Docker is updated under Settings › Update. A `.deb` installation can be moved to Docker with `printfarm-install-linux.sh`, which keeps the printers, jobs, files, users and settings ([usb.md](usb.md), "Moving an installation to Docker").

**"The program adduser is missing":** a trimmed system may lack it. On a machine with internet, download adduser for this system (`apt download adduser`, or from packages.debian.org or packages.ubuntu.com), put `adduser_<version>_all.deb` next to the installer on the stick, and run the installer again: it installs it from there.

## Install the package by hand

Copy `printfarm_<version>_<architecture>.deb` to the machine, for example with a USB stick or `scp`. Check the file and install:

```bash
sha256sum -c printfarm_*.deb.sha256
```

```bash
sudo apt install ./printfarm_*.deb
```

The package does this:
- Creates the system user `printfarm` and the data folder `/var/lib/printfarm` (only `printfarm` has access).
- Starts the service `printfarm`, and prints the address, for example `http://192.168.1.50:8000`. New installs also answer on port 80 (`PRINTFARM_PORT=8000,80`).

## Where things are

| What | Where | Owned by |
|---|---|---|
| The program and Python | `/opt/printfarm` | the package (replaced on update) |
| Operating options (port, network, login) | `/etc/printfarm/printfarm.env` | you: apt never overwrites your changes |
| Database, file archive, images, backups and the key `secret.key` | `/var/lib/printfarm` | you: never touched by the package |
| The service | `printfarm.service` | the package |
| The command line | `sudo printfarm …` | the package |

## Daily use

Status of the service:

```bash
sudo systemctl status printfarm
```

The last lines of the log:

```bash
journalctl -u printfarm -n 100
```

After a change in `/etc/printfarm/printfarm.env`:

```bash
sudo systemctl restart printfarm
```

The command line runs as the user `printfarm`. Create an administrator:

```bash
sudo printfarm create-admin
```

Or make it in the browser: the login page has **Make the first administrator** while there is none. On a new farm with no account, a device on the local network makes it without a code, so make it right after the installation; otherwise `sudo printfarm setup-code` prints the one-time code it asks for.

Take a backup:

```bash
sudo printfarm backup
```

Export the setup:

```bash
sudo printfarm export-config /var/lib/printfarm/setup.json --with-secrets
```

## The camera add-on: ffmpeg and live view

The camera pictures from X1, H2 and P2S printers need the program ffmpeg; P1 and A1 printers do not. The `.deb` does not bring it. On a machine with internet, install Linux's own package, which Linux's updates keep up to date:

```bash
sudo apt install ffmpeg
```

Without internet, put an ffmpeg file on the machine by hand and point `PRINTFARM_FFMPEG` in `/etc/printfarm/printfarm.env` at it, then restart. The app uses `PRINTFARM_FFMPEG` when it is set, and otherwise `ffmpeg` on the path. Settings › Add-ons shows whether it found one, and its version ([camera-addon.md](../features/camera-addon.md)).

Live view ([camera-addon.md](../features/camera-addon.md), "Live view") sends each viewer a stream of JPEG pictures over one HTTP connection that stays open while the view is live (at most 5 minutes at a time).

- **Behind a reverse proxy, use HTTP/2 towards the browsers.** Over HTTP/1.1 a browser opens about six connections to one address, across all its tabs, and every live view holds one of them; the app's own live updates hold another. With HTTP/2 all of them share one connection, and the limit does not apply. Caddy uses HTTP/2 by itself; in nginx it is `http2 on;` (or `listen 443 ssl http2;` in older versions) in the `server` block.
- **The proxy must not hold the pictures back.** The app sends `X-Accel-Buffering: no`, which nginx follows; another proxy needs its response buffering off for `/api/printers/`. A time limit for a response is no problem as long as it is longer than the gap between two pictures (a second or less); nginx's `proxy_read_timeout` of 60 s is fine.
- **The process list.** For an X1, H2 or P2S printer, live view runs ffmpeg, which reads the camera through a small proxy inside the app. ffmpeg's command line, which every user on the machine can read in the process list, holds only a local address and a one-time token, never the printer's access code; the proxy takes one connection, ffmpeg's, and only with that token. To hide even that from other users on the machine, mount `/proc` with `hidepid=invisible` (Linux 5.8 or later):

  ```bash
  echo 'proc /proc proc defaults,hidepid=invisible 0 0' | sudo tee -a /etc/fstab && sudo mount -o remount /proc
  ```

  It is a setting for the whole machine; printfarm runs as its own user, so other users would otherwise see its processes. A setting such as `ProtectProc=` in a systemd unit does not do this: it limits what that service itself sees, not who sees it. On a machine with a desktop, check afterwards that its tools still work (some need the `gid=` option to see processes); on a server without one it is usually fine. Leaving it off is safe: the token is worth nothing once ffmpeg has connected.

## The clock

printfarm takes the time from the machine. A Raspberry Pi has no clock of its own: with no network it starts with the time saved at the last shutdown (`fake-hwclock`), or one from long ago, so its clock can be behind by as long as it was off.

- **What stays working:** printing, the printers' connections (a Bambu Lab printer's certificate is checked by its fingerprint, not its dates), update files (their signature has no date) and logging in.
- **What gets the wrong time:** the log, jobs, plates and statistics, the names of backups, "Last contact" on a tile, and the pace and forecast of a project. When the clock is set later and jumps, logins may end at once, and cleanups that go by age (hidden jobs, feedback) may run early.
- **How you see it:** every page compares the machine's clock with the device you open it on, and says so when they differ by more than five minutes. Either may be the wrong one; operators and administrators also get the line that sets the machine's clock if the device is right. The installer says so when the clock is before the installer was made.
- **The fix:** set the time on the machine, for example `sudo date -s '2026-12-09 14:30'` (24-hour clock, the machine's time zone), or `sudo date -u -s '…'` in UTC as the page gives it. A Raspberry Pi 5 has a clock that keeps the time with a small battery on its RTC connector; on a Pi 4 an RTC module does the same. A network with a time server (NTP) sets it by itself.

## Update

Install the new package the same way. The service is stopped and started again. Before the database is updated, the app takes a backup in `/var/lib/printfarm/backups/pre-upgrade-…` (see [update.md](update.md)).

```bash
sudo apt install ./printfarm_<new version>_<architecture>.deb
```

Keep the previous `.deb`. You need it if you have to roll back.

An update can also be installed from the app, Settings › Update, with the signed update file ([update.md](update.md), "Update from the app"). "Check USB stick" there is off until you remove the `#` in front of `PRINTFARM_UPDATE_DIRS=/media` in `/etc/printfarm/printfarm.env` and restart.

## Roll back

1. Stop the service:

   ```bash
   sudo systemctl stop printfarm
   ```

2. Put the database and the key back from the backup. Replace the folder name with the backup you want to use:

   ```bash
   sudo cp /var/lib/printfarm/backups/pre-upgrade-<time>-s21-s22/{printfarm.sqlite3,secret.key} /var/lib/printfarm/
   ```

3. Delete the SQLite side files:

   ```bash
   sudo rm -f /var/lib/printfarm/printfarm.sqlite3-wal /var/lib/printfarm/printfarm.sqlite3-shm
   ```

4. Give the files back to `printfarm`:

   ```bash
   sudo chown printfarm:printfarm /var/lib/printfarm/printfarm.sqlite3 /var/lib/printfarm/secret.key
   ```

5. Install the previous package. `--allow-downgrades` is needed because the version is lower:

   ```bash
   sudo apt install --allow-downgrades ./printfarm_<previous version>_<architecture>.deb
   ```

If an older version is started without the database being put back, it refuses to start and says which backup fits (`journalctl -u printfarm`).

## Remove

Remove the program, but keep the settings in `/etc/printfarm`:

```bash
sudo apt remove printfarm
```

Remove both the program and the settings in `/etc/printfarm`:

```bash
sudo apt purge printfarm
```

**In both cases the data and the key in `/var/lib/printfarm` are kept** (operator 2026-11-25). Delete them by hand only when you are sure:

```bash
sudo rm -rf /var/lib/printfarm && sudo deluser printfarm
```

## Build the packages

From the project root on Mac or Linux. No `dpkg-deb` is needed.

The first time needs the network:
- Python 3.12 for Linux, locked with a checksum in `packaging/deb/python.lock`
- wheels from PyPI, with the versions from `requirements.txt`

```bash
.venv/bin/python packaging/deb/build.py --arch amd64,arm64 --cache build/cache --out dist
```

Later builds can be done without the network with `--offline`.

The build script reads the package back and stops if:
- machine code is for the wrong architecture, or is Mac code
- a required file is missing

`dist/*.build.json` shows sources and checksums.
