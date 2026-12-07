# Install with Docker Compose

**For:** a machine that already runs Docker, or someone who wants printfarm next to other Docker apps.
**You need:** Docker with Docker Compose 2.24 or newer, and internet while the image is fetched (about 60 MB).
**Time:** about one minute.

The other ways: [on Linux with internet](install-linux.md) and [from a USB stick, without internet](install-usb.md).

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

## When it is done

The last lines say where printfarm answers:

```
==> printfarm is running
    On this machine:         http://localhost:8000
    From other devices:      http://192.168.1.50:8000
```

Open the address in a browser and add printers under Settings › Printers. The [user guide](../../app/web/help/user-guide.md) takes it from there.

## What the line does

- Checks that Docker answers and that Docker Compose is new enough.
- Makes the folder `printfarm` in your home folder, with `compose.yaml`, `printfarm.env` (settings) and `data` (everything printfarm stores).
- Fetches the image `ghcr.io/graabror/printfarm` and starts it. The image is public: there is nothing to log in to.
- Waits until printfarm answers, and prints the address.

It asks nothing, and it never changes files that are already in the folder. It stops without doing anything if the folder holds a printfarm installed from files, or if Docker already runs a printfarm from another folder.

## Update

Paste the same line again. It fetches the newest image and starts it; your settings and data are kept, and printfarm takes a copy of the database before it changes it. By hand, in the folder: `docker compose pull && docker compose up -d`.

## Other choices

Set these in front of the line. On Linux and a Mac, between the `|` and `sh`:

```bash
curl -fsSL https://raw.githubusercontent.com/graabror/printfarm/main/packaging/docker/install-docker.sh | PRINTFARM_HOST_PORT=8080 sh
```

In PowerShell, on a line of its own first: `$env:PRINTFARM_HOST_PORT = "8080"`.

| Setting | What | Default |
|---|---|---|
| `PRINTFARM_HOST_PORT` | the port on this machine | `8000` |
| `PRINTFARM_DIR` | the folder | `printfarm` in your home folder |
| `PRINTFARM_TAG` | a specific version | the newest |

## If it does not work

| What you see | Do this |
|---|---|
| "Docker is not installed" | Install Docker first: [Get Docker](https://docs.docker.com/get-started/get-docker/). Then paste the line again. |
| "Docker is installed, but it does not answer" | Start Docker Desktop and wait until it says it is running. On Linux: `sudo systemctl start docker`. |
| "Docker Compose … is too old" | Update Docker and paste the line again. |
| The port is in use | Choose another with `PRINTFARM_HOST_PORT`, see above. |
| The address does not open from another device | Check that the device is on the same network, and that the machine's firewall lets port 8000 through. |

## Good to know

- **Tried on a Mac with Docker Desktop (2026-12-07).** The Linux line is the same script and is tried against a stand-in for Docker, not yet on a Linux machine. The Windows line is written to do the same, but nobody has run it on a Windows machine yet.
- **A PC or a Mac that sleeps stops printfarm.** For a farm that runs all day, use a machine that stays on, preferably with Linux.
- **Without internet on the machine,** Docker can run printfarm from files instead: [docker.md](docker.md), or the USB stick with the Docker folder ([usb.md](usb.md)).
- **Automatic slicing** is an optional extra container: [ghcr.md](ghcr.md), "The slicer".

## Afterwards

- Daily use, where things are, rolling back and removing: [docker.md](docker.md).
- Updates: [update.md](update.md).
- Every setting: [configuration.md](configuration.md).
