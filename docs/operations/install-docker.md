# Install with Docker Compose

**For:** a machine that already runs Docker, or someone who wants printfarm next to other Docker apps.
**You need:** Docker with Docker Compose 2.24 or newer, and internet while the image is downloaded (about 60 MB).
**Time:** about one minute.

**Which guide?** Choose by the printfarm machine, the computer that will run printfarm: does it have internet? Not the computer you read this on, or the one that makes the USB stick.

- The printfarm machine has no internet: [install from a USB stick](install-usb.md).
- Docker is already there (a Mac or a Windows PC with Docker Desktop, or Linux with Docker): this guide.
- Linux without Docker, with internet: [install on Linux](install-linux.md), the one `wget` line.

Pick your system and paste the one line. Every system gets the same result: a folder `printfarm` in your home folder, and printfarm on port 8000.

## Linux

Open Terminal, paste this line and press Enter:

```bash
curl -fsSL https://raw.githubusercontent.com/graabror/printfarm/main/packaging/docker/install-docker.sh | sh
```

It asks for your password once, to give the data folder to the app's user.

## Mac

Start Docker Desktop and wait until it is running. Open Terminal (press `Cmd` and Space, type `Terminal`, press Enter), paste this line and press Enter:

```bash
curl -fsSL https://raw.githubusercontent.com/graabror/printfarm/main/packaging/docker/install-docker.sh | sh
```

## Windows

Start Docker Desktop and wait until it is running. Open PowerShell (press the Windows key, type `PowerShell`, press Enter), paste this line and press Enter:

```powershell
irm https://raw.githubusercontent.com/graabror/printfarm/main/packaging/docker/install-docker.ps1 | iex
```

## What it asks

On a new install it asks, in this order, before anything is downloaded. An update usually runs without questions.

1. **"Who must log in to printfarm?"** Remote access, login on the local network and the first administrator are three separate things:
   - **Access from outside the local network** is always Off at first: only devices on the local network can connect, until you turn it on under Settings › Remote access, where each remote user must log in.
   - **On the local network:** `1` No login (every device treated as local has full administrator access), or `2` Login required (each user's role controls access). On Linux, press Enter for `1`, as in the other Linux installers. **Under Docker Desktop (Mac and Windows), press Enter for `2`, Login required**, because there even a device outside the local network may appear local to printfarm.
2. **The first administrator's username**, only with login required (letters, digits, `.`, `-`, `_` and `@`). Pressing Enter skips account creation. If you skip it, open printfarm immediately and create the first administrator account. Whoever opens it first can create it; no code is needed for that on the local network.
3. **Add-ons.** It lists what it recommends: automatic slicing yes when the machine has 2 GB of memory in Docker and 2.5 GB free (else no, with the reason), the camera add-on yes, the full OrcaSlicer in the browser no. When printfarm itself is in place, before any add-on is loaded, it looks at the room where Docker keeps its images (under Docker Desktop that is Docker Desktop's own disk, not the folder's): automatic slicing needs about 2.5 GB, the full OrcaSlicer about 5 GB, the camera about 100 MB; only what is not in place already counts. Under Docker Desktop, slicing also needs about 0.6 GB on the folder's drive for OrcaSlicer's files in `slicer-data`. The look is taken with printfarm's own image and never fetches anything. What does not fit is left out and said, the full OrcaSlicer first, with how to add it later; printfarm is installed anyway. Press Enter for `1`, "Use the recommended choices", or type `2`, "Let me choose", to answer each with `y` or `n`. Each can be added later with `--add` ([docker.md](docker.md)).
4. **The administrator's password**, at the end, if you gave a username. Nothing is shown while you type it.

Without a keyboard, for example when the line runs from a script, it asks nothing and takes the defaults: on Linux no login, under Docker Desktop login required, and the recommended add-ons. It says so on the screen. Make the administrator afterwards in the browser, or with `docker compose exec printfarm printfarm create-admin` in the folder. The settings under [Other choices](#other-choices) answer the questions ahead.

## When it is done

The installer shows two addresses:

```
==> printfarm is running
    On this machine:         http://localhost:8000
    From other devices:      http://192.168.1.50:8000
```

On the printfarm machine, open the address beside `On this machine:`. On a phone on the same network, use `From other devices:`.

If no administrator was made, create the first administrator account now: until one exists, anyone who can open the address can make one. If the login page asks for a setup code, run `docker compose exec printfarm printfarm setup-code` in printfarm's folder and type the code it shows.

The first visit (after logging in, if you must) opens the setup wizard: the language, a name for the farm, who must log in, the first printers and which features to use. You can skip any step in the setup wizard, and printers can also be added later under Settings › Printers. The [user guide](../../app/web/help/user-guide.md) takes it from there.

## What the line does

- Checks that Docker answers and that Docker Compose is new enough.
- Makes the folder `printfarm` in your home folder, with `compose.yaml`, `printfarm.env` (settings) and `data` (everything printfarm stores).
- Asks the questions above, on a new install only.
- Downloads the image `ghcr.io/graabror/printfarm` and starts it. The image is public: there is nothing to log in to.
- Waits until printfarm answers, makes the administrator, and prints the address and who must log in.
- On a Mac or a Windows PC: sets up the small update helper, so that Settings › Update can also install a signed update file from a USB stick or an upload ([update.md](update.md), "A Mac or a Windows PC with Docker Desktop"). A problem with it never stops the installation; the end says so.
- Keeps what it said in `install-log.txt` in printfarm's folder (added to at every run), and names the file at the end. Passwords are never shown, so never in it; the machine's address on the network and (on Windows) PowerShell's header with the user's and the computer's names are left out; the administrator's name shows as `[name left out]`, so the log still says whether one was made; and the home folder is written as `~`, also where Docker Desktop writes it its own way (`/run/desktop/mnt/host/c/Users/~/…`). On Windows the log holds the installer's own lines and what `docker load` and `docker pull` print; Windows PowerShell 5.1 does not keep the rest of Docker's output, and no log is written when its header cannot be found.

The line never changes files that are already in the folder. If login is on and printfarm has no administrator yet (one was skipped, or a first run stopped half-way, for example because the port was in use), each run asks for one again (press Enter to skip it) and says who must log in. It stops without doing anything if the folder holds a printfarm installed from files, or if Docker already runs a printfarm from another folder.

## Update

Paste the same line again. It downloads the newest image and starts it; your settings and data are kept, and printfarm takes a copy of the database before it changes it. By hand, in the folder: `docker compose pull && docker compose up -d`.

On a Mac or a Windows PC without internet: put the signed update file on a USB stick and press "Check USB stick" under Settings › Update. Nothing holds the version afterwards: the line above still brings the newest ([update.md](update.md), "A Mac or a Windows PC with Docker Desktop").

## Other choices

On Linux and Mac, put the setting between `|` and `sh`, as shown below:

```bash
curl -fsSL https://raw.githubusercontent.com/graabror/printfarm/main/packaging/docker/install-docker.sh | PRINTFARM_HOST_PORT=8080 sh
```

In PowerShell, on a line of its own first: `$env:PRINTFARM_HOST_PORT = "8080"`.

| Setting | What | Default |
|---|---|---|
| `PRINTFARM_HOST_PORT` | the port on this machine; a port in `.env` that is not a number stops the line before it changes anything | `8000`, or the port already in `.env` |
| `PRINTFARM_DIR` | the folder | `printfarm` in your home folder |
| `PRINTFARM_TAG` | a specific version; a version held in `.env` is taken out, with a line that says so, when the line runs without it | the newest |
| `PRINTFARM_INSTALL_LOGIN` | who must log in on a new install, answered ahead: `off` or `remote` (no login on the local network) or `all` (login required) | asked; without a keyboard `off` on Linux, `all` under Docker Desktop |
| `PRINTFARM_INSTALL_ADMIN` | the first administrator's user name, without a keyboard (letters, digits, `.`, `-`, `_` and `@`) | none |
| `PRINTFARM_ADDONS` | the add-ons on a new install, answered ahead: `none`, or any of `slicing`, `camera` and `orca` joined by commas | asked; without a keyboard `slicing,camera` (slicing only where it fits) |

The administrator's password can come from `PRINTFARM_ADMIN_PASSWORD` too, for a script. Do not type it in front of the line: it would land in the shell's history. Read it first, without showing it, and then paste the line:

```bash
read -rs PRINTFARM_ADMIN_PASSWORD && export PRINTFARM_ADMIN_PASSWORD
```

With `sudo docker` it is passed on to Docker by name; it is never written to a file.

## If it does not work

| What you see | Do this |
|---|---|
| "Docker is not installed" | Install Docker first: [Get Docker](https://docs.docker.com/get-started/get-docker/). Then paste the line again. |
| "Docker is installed, but it does not answer" | Start Docker Desktop and wait until it says it is running. On Linux: `sudo systemctl start docker`. |
| "Docker Compose … is too old" | Update Docker and paste the line again. |
| The port is in use | Choose another with `PRINTFARM_HOST_PORT`, see above. |
| The address does not open from another device | Check that the device is on the same network, and that the firewall allows connections from that network on the port the installer showed. |

## Good to know

- **A PC or a Mac that sleeps stops printfarm.** For a farm that runs all day, use a machine that stays on, preferably with Linux.
- **Without internet on the machine,** Docker can run printfarm from files instead: [docker.md](docker.md), or the USB stick with the Docker folder ([usb.md](usb.md)). On a Mac or a Windows PC with Docker Desktop, the stick maker's third choice makes a stick to double-click: [install-usb.md](install-usb.md), "Install from the stick on a Mac or Windows PC". It runs this same installer with the stick as its source (`--from <folder>`, or `PRINTFARM_INSTALL_FROM` in PowerShell): the image is loaded from the stick instead of downloaded, and named as on ghcr.io, so a later run of the line updates it.
- **Add-ons later:** `--add slicing`, `--add camera` and `--add orca` ([docker.md](docker.md)), under Docker Desktop too; the full OrcaSlicer needs about 4 GB of memory in Docker. An add-on that cannot be added never stops the installation. **Automatic slicing** is an optional extra container: [ghcr.md](ghcr.md), "The slicer".
- **What has been tried.** The line on a Mac with Docker Desktop (2026-12-07). The install from a USB stick, which runs these same installers with the stick as their source, on a real Mac and on a real Windows PC (2026-12-20): installed to the end, opened in the browser, and the printers visible on both. The Linux line is the same script and is tried against a stand-in for Docker, not yet on a Linux machine. The Windows line over the internet has not been run on its own on a Windows PC. The add-on question of the line is only simulated so far, with a stand-in for Docker.

## Afterwards

- Daily use, where things are, rolling back and removing: [docker.md](docker.md).
- Updates: [update.md](update.md).
- Every setting: [configuration.md](configuration.md).
