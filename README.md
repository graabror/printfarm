# printfarm

Українською: [docs/uk/README.md](docs/uk/README.md)

A local web app for a print farm of Bambu Lab and Prusa printers. It talks to the printers directly on the local network: Bambu Lab over the local interfaces (Developer Mode), Prusa over PrusaLink. It needs no cloud account and no internet connection: start-up, login and everything the browser loads come from the farm's own machine.

Version 1.0.27. Download it from [Releases](https://github.com/graabror/printfarm/releases). What is not yet tried on real machines is in [docs/release-1.0.md](docs/release-1.0.md). The app is in English by default; Ukrainian can be chosen per device.

> **Safety.** A 3D printer that prints without anyone watching is a fire hazard. printfarm is not a safety device: it shows what the printers report, and it can be wrong or late. Follow the printer maker's instructions, and have smoke detection where the printers are. The program comes without any warranty.

## What it does

- **Status wall:** every printer in racks, with tile sizes S/M/L/XL, and Full screen for a TV on the wall: boards of boxes you put together, such as the printers, the queue, a camera and the clock. Unknown data is shown as unknown, never guessed.
- **Files and jobs:** a file archive with a file check (model, nozzle and material against the printer). A file sent to a printer starts when the printer is ready; the app warns first when something suggests it is not, for example a finished part that may still be on the plate. A confirmed transfer is a different state from a confirmed start, and an unresolved start is reconciled against the printer's own status.
- **Queue:** a send waits in the queue until it has started. Start rules stagger the starts, and the queue holds a printer and asks for a person when something goes wrong.
- **Slicing:** optional slicer service with OrcaSlicer, for files that do not fit the printer they are sent to.
- **Projects:** orders with parts and target counts; a printer pulls the next plate when its plate is cleared, and one tap says Accepted or Rejected.
- **Running the farm:** backups, signed updates installed from the app, users with roles, and remote access. Parts that not every farm needs, such as stock, statistics, projects, notifications and power relays, are switched on under Settings › Features.

Which printer models are tested, assumed or read-only: [docs/compat-matrix.md](docs/compat-matrix.md).

## Install

Two ways. Choose by the printfarm machine, the computer that will run printfarm: does it have internet? Not the computer you read this on, or the one that makes the USB stick.

### 1. The printfarm machine has internet

**A Linux PC or a Raspberry Pi 4 or 5** (Ubuntu 24.04 or 26.04, Debian 12 or 13, Raspberry Pi OS 64-bit). printfarm runs in Docker there, and the installer brings Docker when it is missing. Open Terminal on the machine and paste:

```bash
wget -O printfarm-install-linux.sh https://github.com/graabror/printfarm/releases/latest/download/printfarm-install-linux.sh && sudo sh printfarm-install-linux.sh
```

Press Enter for `1`, "Install printfarm on this machine". It shows what it found on the machine, recommends add-ons for it, which Enter accepts (automatic slicing: yes; the full OrcaSlicer in the browser: no; the camera for X1, H2 and P2S printers: yes), and lists what it will fetch from the internet. Nothing is fetched or changed before you press Enter there. Step by step, and what to do if it stops: [docs/operations/install-linux.md](docs/operations/install-linux.md).

**A Mac or a Windows PC** runs printfarm in Docker. With Docker Desktop installed and running, on a Mac in Terminal:

```bash
curl -fsSL https://raw.githubusercontent.com/graabror/printfarm/main/packaging/docker/install-docker.sh | sh
```

On Windows, in PowerShell (not yet tried on a Windows machine):

```powershell
irm https://raw.githubusercontent.com/graabror/printfarm/main/packaging/docker/install-docker.ps1 | iex
```

The same line works on Linux with Docker. Step by step, and other ports and folders: [docs/operations/install-docker.md](docs/operations/install-docker.md). Under Docker Desktop it asks for Login required by default. With no internet on that computer, the USB stick maker has a choice for a Mac or a Windows PC: [docs/operations/install-usb.md](docs/operations/install-usb.md).

### 2. The printfarm machine has no internet: use a USB stick

For a Linux PC or a Raspberry Pi, with the same systems as above.

1. On any other computer that is online, download the stick maker and double-click it: [for a Mac](https://github.com/graabror/printfarm/releases/latest/download/printfarm-stick-mac.zip) (open the zip, then `printfarm-stick.command`) or [for Windows](https://github.com/graabror/printfarm/releases/latest/download/printfarm-stick-windows.zip) (open the zip, then `printfarm-stick.cmd`). On Linux: `sh printfarm-install-linux.sh` from [printfarm-install-linux.sh](https://github.com/graabror/printfarm/releases/latest/download/printfarm-install-linux.sh), and `2`, "Make an installer USB stick for another machine". It fetches what the stick needs, checks every file, and writes it to the USB stick.
2. It asks which machines the stick should install on, and then which add-ons to bring; Enter alone gives the recommended answer both times. **All of them** (recommended): the stick works on every system and processor printfarm runs on, so you need not know what the printfarm machine has. Automatic slicing means printfarm makes the print file itself from a 3D model (STL, or 3MF without print settings); without it you send files you sliced yourself in OrcaSlicer, Bambu Studio or PrusaSlicer. **Yes** (recommended, the default). The full OrcaSlicer in the browser: no unless you ask for it. The camera, for pictures from X1, H2 and P2S printers: yes. The stick carries printfarm in Docker, Docker itself and the add-ons: about 1.9 GB with automatic slicing; the tool shows the size before it fetches anything big. Use a stick of at least 4 GB, formatted FAT32 or exFAT, as most new sticks are.
3. Put the stick in the printfarm machine, open Terminal there and paste the line. With windows and a mouse on that machine:

```bash
sudo sh /media/*/*/printfarm-install-linux.sh
```

With only text, no windows: the line for that is in step 3 of [install-usb.md](docs/operations/install-usb.md#install-from-the-stick-on-linux).

Press Enter for `1`, "Install printfarm on this machine", and Enter again for the recommended add-ons. Nothing is fetched from the internet.

printfarm without Docker, from the `.deb` package: copy [printfarm-deb-installer.sh](https://github.com/graabror/printfarm/releases/latest/download/printfarm-deb-installer.sh) to the top of a USB stick yourself ([docs/operations/deb.md](docs/operations/deb.md)). It has no add-ons: automatic slicing needs Docker, also without a network.

Step by step, with a guide to print: [docs/operations/install-usb.md](docs/operations/install-usb.md).

### Afterwards

Each way ends by printing the address where printfarm answers, for example `http://printfarm.local:8000` or `http://192.168.1.50:8000`. Open it in a browser, and make the first administrator there at once: until an administrator exists, the first person to open printfarm can make one. The first visit opens the setup wizard: the language, a name for the farm, who must log in, the first printers and which features to use; every step can be skipped, and printers can also be added later under Settings › Printers. If the login page asks for a setup code, run `docker compose exec printfarm printfarm setup-code` in printfarm's folder on the printfarm machine (`/opt/printfarm-docker`, with `sudo`; from the `.deb`: `sudo printfarm setup-code`). The [user guide](app/web/help/user-guide.md) takes it from there.

- Updates: [docs/operations/update.md](docs/operations/update.md). Changes per version: [CHANGELOG.md](CHANGELOG.md).
- Every setting: [docs/operations/configuration.md](docs/operations/configuration.md).
- Day-to-day operation, rolling back and removing: [docs/operations/deb.md](docs/operations/deb.md) without Docker, [docs/operations/docker.md](docs/operations/docker.md) with Docker. Docker from the release's files by hand, and the `.deb` package by hand, are there too. All files are on the [Releases](https://github.com/graabror/printfarm/releases) page.

A new installation lets in only the local network, and devices there need no login. The Linux installer sets that without asking; the Docker line for a Mac or Windows and `printfarm-deb-installer.sh` ask whether the local network should need a login instead (the Docker line under Docker Desktop suggests Login required, since every device may look local there). It can be changed later under Settings › Remote access, with two questions: access from outside the local network, Off or On (those outside always log in with their own account), and on the local network, No login or Login required. No login means every device on the network is an administrator and can change everything, so use it only on a closed printer network. Inside or outside goes by the device's address: a VPN that gives its devices private addresses is the local network. Actions are logged with device and network. For professionals: the starting value is `PRINTFARM_REQUIRE_LOGIN`, see [configuration.md](docs/operations/configuration.md). A `.deb` or a Docker Compose set-up made by hand, not through an installer, starts with `PRINTFARM_REQUIRE_LOGIN=off`, where every device on the network is an administrator: set it, or choose under Settings › Remote access, before the machine is on a network you do not trust.

## Development

The app uses simulated printers by default.

```bash
./scripts/start-sim.sh
```

The first run creates `.venv` and installs the locked dependencies from `requirements.txt` (this needs the network once). Create the first administrator:

```bash
.venv/bin/python -m app.cli create-admin
```

Then open <http://127.0.0.1:8000>.

Demo with 96 simulated printers in 6 racks, with files in the archive to print, printers with several AMS units, prints that end finished, stopped and failed while you look, and one warning shared by eight printers:

```bash
PRINTFARM_SIM_FLEET=config/demo-fleet.json PRINTFARM_DATA_DIR=/tmp/pf-demo ./scripts/start-sim.sh
```

Optional environment variables:

| Variable | Default | Meaning |
|---|---|---|
| `PRINTFARM_SIM_FLEET` | `config/sim-fleet.json` | The file with simulated printers. Set it to an empty value to run without them |
| `PRINTFARM_DATA_DIR` | `data/` | Database and key file (never in Git) |
| `PRINTFARM_SECRET_KEY_FILE` | `data/secret.key` | Encryption key for the printer secrets |
| `PRINTFARM_COOKIE_SECURE` | `0` | Set `1` behind HTTPS |
| `PRINTFARM_HOST` | `0.0.0.0` | Listen address. `0.0.0.0` answers on every network the machine is on; `127.0.0.1` keeps the app to this machine (`scripts/start-sim.sh` uses it unless set) |
| `PRINTFARM_PORT` | `8000` | Port, or several separated by commas (`8000,80`) |

### Tests

```bash
.venv/bin/pip install -r requirements-dev.txt
```

```bash
.venv/bin/python -m pytest
```

The tests run against simulated printers and fake protocol servers (TLS-MQTT and FTPS for Bambu Lab, PrusaLink with Digest). Load test:

```bash
.venv/bin/python scripts/loadtest.py --printers 700 --clients 10 --seconds 60
```

### Structure

```
app/domain/      status model, printer manager, jobs, queue, stock, statistics
app/adapters/    one adapter per protocol: bambu/ (MQTT, FTPS), prusalink/ (HTTP), sim/ (simulated printers)
app/files/       file profile from .gcode.3mf, .bgcode and .gcode, and the check against the printer
app/web/         FastAPI, Jinja templates, local CSS and JavaScript, translations in i18n/
app/orca_gate.py the gate in front of the full OrcaSlicer (optional, Docker only)
app/cli.py       the command line (sudo printfarm …)
slicer/          the optional slicer service (OrcaSlicer)
packaging/       .deb, Docker images, USB installer, signed update packages
docs/            operations, compatibility, design and plans
```

### Project documents

- For users: [app/web/help/user-guide.md](app/web/help/user-guide.md), [docs/operations/configuration.md](docs/operations/configuration.md)
- Before a release: [docs/release-checklist.md](docs/release-checklist.md)
- What printfarm is and its fixed requirements: [docs/requirements.md](docs/requirements.md). What is open: [docs/roadmap.md](docs/roadmap.md)
- Contributing: [CONTRIBUTING.md](CONTRIBUTING.md). Security problems: [SECURITY.md](SECURITY.md)
- Terms: [docs/glossary.md](docs/glossary.md)
- Operator tests: [docs/operations/checklist.md](docs/operations/checklist.md)

The repository is in English.

## Licence

printfarm is free software under the GNU Affero General Public License, version 3 or later: [LICENSE](LICENSE). What it is built with is listed in [THIRD_PARTY.md](THIRD_PARTY.md).

printfarm is not affiliated with Bambu Lab or Prusa Research. Their names are used only to say which printers it talks to.

Bug reports and requests: <https://github.com/graabror/printfarm/issues>.
