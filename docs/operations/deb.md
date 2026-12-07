# The .deb installation: operation, and installing the package by hand

**To install, use one of the one-line ways:** [on Linux with internet](install-linux.md) or [from a USB stick](install-usb.md). Both install this package. This page is for the machine afterwards: where things are, daily use, rolling back and removing. It also shows how to install the package by hand, for those who want to.

The package is available for **amd64** (ordinary PCs and servers) and **arm64** (Raspberry Pi 4 and 5 with Pi OS 64-bit). It carries its own Python 3.12 and all dependencies, so the installation fetches nothing from the network. The slicer service is not included, see [slicing.md](../features/slicing.md). The Docker setup is in [docker.md](docker.md).

Made for:
- Ubuntu 24.04 and 26.04
- Debian 12 and 13
- Raspberry Pi OS 64-bit (bookworm)

The package needs glibc 2.28 or newer. 32-bit Pi OS is not supported.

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

Take a backup:

```bash
sudo printfarm backup
```

Export the setup:

```bash
sudo printfarm export-config /var/lib/printfarm/setup.json --with-secrets
```

## Update

Install the new package the same way. The service is stopped and started again. Before the database is updated, the app takes a backup in `/var/lib/printfarm/backups/pre-upgrade-…` (see [update.md](update.md)).

```bash
sudo apt install ./printfarm_<new version>_<architecture>.deb
```

Keep the previous `.deb`. You need it if you have to roll back.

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
