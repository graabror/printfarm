# Install on Linux: the printfarm machine has internet

**For:** a PC or a Raspberry Pi 4 or 5 that is online and will be the printfarm machine.
**Systems:** Ubuntu 24.04 or 26.04, Debian 12 or 13, Raspberry Pi OS 64-bit.
**Time:** about ten minutes, most of it fetching.

This is way 1: the printfarm machine has internet. Choose by the printfarm machine, the computer that will run printfarm: does it have internet? Not the computer you read this on, or the one that makes the USB stick. On a Mac or Windows the same way uses [Docker](install-docker.md). If the printfarm machine has no internet: [way 2, with a USB stick](install-usb.md).

## Do this

1. Open Terminal on the printfarm machine. On Ubuntu: hold down `Ctrl` and `Alt` and press `T`. On Debian: press the Windows key, type `Terminal` and press Enter. On a Raspberry Pi: click the black icon `>_` at the top of the screen.

2. Paste this line and press Enter:

   ```bash
   wget -O printfarm-install-linux.sh https://github.com/graabror/printfarm/releases/latest/download/printfarm-install-linux.sh && sudo sh printfarm-install-linux.sh
   ```

3. Type your password if you are asked. It is the password you log in to the machine with. Nothing is shown while you type; that is normal. Press Enter.

4. It asks what to do. Press Enter for `1`, "Install printfarm on this machine". (`2` makes an installer USB stick for another machine: [install-usb.md](install-usb.md).)

5. It shows what it found under "This machine": the system, the processor, the memory, the free disk, Docker, whether printfarm is there already, the port, and where printfarm's files come from. Nothing has been changed yet.

6. **Add-ons.** It lists what it recommends for this machine. Press Enter for `1`, "Use the recommended choices":

   - **Automatic slicing: yes.** printfarm makes the print file itself from a 3D model. On a machine with too little room for it (2.5 GB free disk on top of what printfarm needs, and 2 GB memory) it is no, and it says why.
   - **The full OrcaSlicer in the browser: no.** For those who want to fix a model by hand.
   - **The camera: yes.** Needed for pictures from X1, H2 and P2S printers.

   With `2`, "Let me choose", it asks about each: type `y` or `n`. All three can be added later.

7. **Ready to install** lists what will be done, and what is fetched from the internet. Press Enter to install, or type `n` and press Enter to stop. Nothing is fetched or changed before this.

## When it is done

The installer prints the addresses where printfarm answers, for example `http://printfarm.local:8000` and `http://192.168.1.50:8000`. Open one of them in a browser, on this machine or on another device on the same network.

Make the first administrator there at once: until an administrator exists, the first person to open printfarm can make one. If the page asks for a setup code, run `cd /opt/printfarm-docker && sudo docker compose exec printfarm printfarm setup-code` on the printfarm machine and type the code it shows. Login is needed only from outside the local network to begin with; that is changed under Settings › Remote access.

The first visit opens the setup wizard: the language, a name for the farm, who must log in, the first printers and which features to use. Every step can be skipped, and printers can also be added later under Settings › Printers. The [user guide](../../app/web/help/user-guide.md) takes it from there.

## What the line does

- Downloads one small file, `printfarm-install-linux.sh`, from the newest release.
- Installs printfarm in Docker, in `/opt/printfarm-docker`, as a service that starts with the machine, on port 8000. Docker Engine is installed too when the machine has none.
- Fetches, only after your yes on "Ready to install": printfarm's own files from the release page of the installer's own version (about 150 MB), Docker from `download.docker.com` when it is missing, and the add-ons you chose. Every file of printfarm's is checked against the release's signed `SHA256SUMS`.
- Gives the machine the name `printfarm`, so `http://printfarm.local:8000` works where the network supports it.
- A machine where printfarm already runs in Docker is not changed: printfarm is updated in the app, under Settings › Update ([update.md](update.md)).
- On a machine with printfarm installed from the `.deb`, it asks: `1` leaves it as it is (Enter alone), `2` moves it to Docker with its printers, jobs, files, users and settings. The earlier installation is stopped and kept ([usb.md](usb.md), "Moving an installation to Docker").

With nobody at the keyboard it only looks at the machine, as `--check` does, and fetches nothing. `--yes` answers every question with its default and fetches what that needs. Every option: `sh printfarm-install-linux.sh --help`, and [usb.md](usb.md).

Until the next release the same file is also on the release page under its old name, `printfarm-installer.sh`, so older links and printed guides still work.

**Without Docker:** `printfarm-deb-installer.sh` installs printfarm from the `.deb` package, fetches nothing, and has no add-ons ([deb.md](deb.md)).

## If it does not work

| What you see | Do this |
|---|---|
| `wget: command not found` | Run `sudo apt install wget` and paste the line again. |
| "is not in the sudoers file" | Debian installed with a root password gives your user no `sudo`. The file is downloaded already: run `su -c "sh $HOME/printfarm-install-linux.sh --this-machine"` and type the root password. |
| Anything else that stops it before it starts | Run the downloaded file again from your home folder: `cd ~ && sudo sh printfarm-install-linux.sh` (Debian without `sudo`: `su -c "sh $HOME/printfarm-install-linux.sh --this-machine"`). |
| "Port 8000 is in use" | Press Enter to use the port it offers, for example 8001. The address of printfarm then ends with that number. |
| "Port 8000 is already used by another program" | Stop that program, or choose another port: `sudo sh printfarm-install-linux.sh --port 8080`. |
| The system is not supported | The installer names the system it found. 32-bit Raspberry Pi OS cannot be used: install the 64-bit version. |
| "printfarm in Docker needs systemd" | The machine does not run systemd. Install printfarm from the `.deb` instead: [deb.md](deb.md). |
| "Could not fetch …" | The machine lost the internet. Run the line again, or use [a USB stick](install-usb.md). |
| The address does not open from another device | Use the address with numbers, not `printfarm.local`. Check that the device is on the same network. |

The installer writes what it did to `/var/log/printfarm-install.log`. To check the machine without changing anything: `sudo sh printfarm-install-linux.sh --check`.

With `SHA256SUMS` and `SHA256SUMS.sig` from the release page beside it, the installer compares itself with the signed list, which catches a wrong or damaged download. To check that the file is the one printfarm released, use the manual check with the key from the repository: [update.md](update.md), "Checking a download".

## Afterwards

- Daily use, where things are, the add-ons, rolling back and removing: [docker.md](docker.md).
- Updates: [update.md](update.md).
- Every setting: [configuration.md](configuration.md).
- What the installer does, step by step: [usb.md](usb.md).
