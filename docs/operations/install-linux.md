# Install on Linux: the printfarm machine has internet

**For:** a PC or a Raspberry Pi 4 or 5 that is online and will be the printfarm machine.
**Systems:** Ubuntu 24.04 or 26.04, Debian 12 or 13, Raspberry Pi OS 64-bit.
**Time:** about ten minutes, mostly for downloads.

**Which guide?** Choose by the printfarm machine, the computer that will run printfarm: does it have internet? Not the computer you read this on, or the one that makes the USB stick.

- The printfarm machine has no internet: [install from a USB stick](install-usb.md).
- Docker is already there (a Mac or a Windows PC with Docker Desktop, or Linux with Docker): [install with Docker](install-docker.md).
- Linux without Docker, with internet: this guide.

## Do this

1. Open Terminal on the printfarm machine. On Ubuntu: hold down `Ctrl` and `Alt` and press `T`. On Debian: press the Windows key, type `Terminal` and press Enter. On a Raspberry Pi: click the black icon `>_` at the top of the screen.

2. Paste this line and press Enter:

   ```bash
   wget -O printfarm-install-linux.sh https://github.com/graabror/printfarm/releases/latest/download/printfarm-install-linux.sh && sudo sh printfarm-install-linux.sh
   ```

3. Type your password if you are asked. It is the password you log in to the machine with. Your password will not appear as you type. Press Enter when finished.

4. It asks what to do. Press Enter for `1`, "Install printfarm on this machine". (`2` makes an installer USB stick for another machine: [install-usb.md](install-usb.md).)

5. It shows what it found under "This machine": the system, the processor, the memory, free disk space, Docker, whether printfarm is there already, the port, and where printfarm's files come from. Nothing has been changed yet.

6. **Add-ons.** It lists what it recommends for this machine. Press Enter for `1`, "Use the recommended choices":

   - **Automatic slicing: yes.** printfarm makes the print file itself from a 3D model. On a machine with too little room for it (2.5 GB free disk space on top of what printfarm needs, and 2 GB memory) it is no, and it says why.
   - **OrcaSlicer in the browser: no.** The full OrcaSlicer, for those who want to fix a model by hand.
   - **Camera add-on: yes.** Provides pictures from X1, H2 and P2S printers.

   With `2`, "Let me choose", it asks about each: type `y` or `n`. All three can be added later.

7. **Ready to install** lists what will be done, and what is downloaded from the internet. The installer waits for confirmation before downloading packages or installing printfarm. Press Enter only if the list matches what you want; type `n` and press Enter to stop without changing anything.

## When it is done

The installer prints the addresses where printfarm answers, for example `http://printfarm.local:8000` and `http://192.168.1.50:8000`. Open one of them in a browser, on this machine or on another device on the same network.

Create the first administrator account now. Until an administrator exists, the first person to open printfarm can make one. On a device on the local network printfarm asks for it before anything else, then opens the setup wizard; from outside, the login page asks. If the page asks for a setup code, run `cd /opt/printfarm-docker && sudo docker compose exec printfarm printfarm setup-code` on the printfarm machine and type the code it shows.

Login is a separate choice: to begin with, it is needed only from outside the local network, and access from outside is off until you turn it on under Settings › Remote access.

The first visit opens the setup wizard: the language, a name for the farm, who must log in, the first printers and which features to use. You can skip any step in the setup wizard, and printers can also be added later under Settings › Printers. The [user guide](../../app/web/help/user-guide.md) takes it from there.

## If it does not work

| What you see | Do this |
|---|---|
| `wget: command not found` | Run `sudo apt install wget` and paste the line again. |
| "is not in the sudoers file" | Debian installed with a root password gives your user no `sudo`. The file is downloaded already: run `su -c "sh $HOME/printfarm-install-linux.sh --this-machine"` and type the root password. |
| Anything else that stops it before it starts | Run the downloaded file again from your home folder: `cd ~ && sudo sh printfarm-install-linux.sh` (Debian without `sudo`: `su -c "sh $HOME/printfarm-install-linux.sh --this-machine"`). |
| "Port 8000 is in use" | Press Enter to use the port it offers, for example 8001. The address of printfarm then ends with that number. |
| "Port 8000 is already used by another program" | Choose another port: `sudo sh printfarm-install-linux.sh --port 8080`. Stop the other program instead only if you know it can be interrupted. |
| The system is not supported | The installer names the system it found. 32-bit Raspberry Pi OS cannot be used: install the 64-bit version. |
| "printfarm in Docker needs systemd" | The machine does not run systemd. Install printfarm from the `.deb` instead: [deb.md](deb.md). |
| "This machine's only package source is its DVD or CD" | Debian installed from a DVD without a network mirror. Add the line the installer shows to `/etc/apt/sources.list`, and run it again. (A DVD beside a mirror is no problem: the installer leaves the DVD out.) |
| "Could not fetch …" | The machine lost the internet. Run the line again, or use [a USB stick](install-usb.md). |
| The address does not open from another device | Use the address with numbers, not `printfarm.local`. Check that the device is on the same network. If the installer said "ufw is on", allow only the port it showed: `sudo ufw allow 8000/tcp` (with your port). |

The installer writes what it did to `/var/log/printfarm-install.log`. To check the machine without changing anything: `sudo sh printfarm-install-linux.sh --check`.

## What is checked

- **Before the installer runs,** you can check the file yourself: download `SHA256SUMS` and `SHA256SUMS.sig` from the release page too, and use the manual check with the key from the repository: [update.md](update.md), "Checking a download". That is the only check that happens before the file runs.
- **When it starts,** with `SHA256SUMS` and `SHA256SUMS.sig` beside it, the installer checks its own signature and says "This installer matches its entry in the signed SHA256SUMS beside it." Without them it says it cannot check the download.
- **Before anything is installed,** every file of printfarm's is checked against the release's signed `SHA256SUMS`, and Docker's packages against Docker's own lists.

## What the line does

- Downloads one small file, `printfarm-install-linux.sh`, from the newest release.
- Installs printfarm in Docker, in `/opt/printfarm-docker`, as a service that starts with the machine, on port 8000. Docker Engine is installed too when the machine has none.
- Downloads, only after your yes on "Ready to install": printfarm's own files from the release page of the installer's own version (about 150 MB), Docker from `download.docker.com` when it is missing, and the add-ons you chose.
- Gives the machine the name `printfarm`, so `http://printfarm.local:8000` works where the network supports it. When another machine on the network already has that name, this one is found as `printfarm-2.local` (or `-3` and so on), and the last screen says so and shows that name.
- A machine where printfarm already runs in Docker is not changed: printfarm is updated in the app, under Settings › Update ([update.md](update.md)).
- On a machine with printfarm installed from the `.deb`, it asks: `1` leaves it as it is (press Enter for this), `2` moves it to Docker with its printers, jobs, files, users and settings. The earlier installation is stopped, backed up and kept; take a backup under Settings › Backup first all the same ([usb.md](usb.md), "Moving an installation to Docker").

With nobody at the keyboard it only looks at the machine, as `--check` does, and downloads nothing. `--yes` accepts the defaults and asks nothing, and downloads what that needs. Every option: `sh printfarm-install-linux.sh --help`, and [usb.md](usb.md).

Until the next release the same file is also on the release page under its old name, `printfarm-installer.sh`, so older links and printed guides still work.

**Without Docker:** `printfarm-deb-installer.sh` installs printfarm from the `.deb` package, downloads nothing, and has no add-ons ([deb.md](deb.md)). For the camera pictures from X1, H2 and P2S printers, add ffmpeg afterwards with `sudo apt install ffmpeg` ([deb.md](deb.md), "The camera add-on").

## Afterwards

- Daily use, where things are, the add-ons, rolling back and removing: [docker.md](docker.md).
- Updates: [update.md](update.md).
- Every setting: [configuration.md](configuration.md).
- What the installer does, step by step: [usb.md](usb.md).
