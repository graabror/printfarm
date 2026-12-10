# Install on Linux: the printfarm machine has internet

**For:** a PC or a Raspberry Pi 4 or 5 that is online and will be the printfarm machine.
**Systems:** Ubuntu 24.04 or 26.04, Debian 12 or 13, Raspberry Pi OS 64-bit.
**Time:** about two minutes.

This is way 1: the printfarm machine has internet. Choose by the printfarm machine, the computer that will run printfarm: does it have internet? Not the computer you read this on, or the one that makes the USB stick. On a Mac or Windows the same way uses [Docker](install-docker.md). If the printfarm machine has no internet: [way 2, with a USB stick](install-usb.md).

## Do this

1. Open Terminal on the printfarm machine. On Ubuntu: hold down `Ctrl` and `Alt` and press `T`. On Debian: press the Windows key, type `Terminal` and press Enter. On a Raspberry Pi: click the black icon `>_` at the top of the screen.

2. Paste this line and press Enter:

   ```bash
   wget -O printfarm-installer.sh https://github.com/graabror/printfarm/releases/latest/download/printfarm-installer.sh && sudo sh printfarm-installer.sh
   ```

3. Type your password if you are asked. It is the password you log in to the machine with. Nothing is shown while you type; that is normal. Press Enter.

4. Answer the question about who must log in. Enter alone gives the default: login only from outside the local network. **Nobody** means every device on the network is an administrator and can change everything: choose it only for a closed printer network.

5. Choose the administrator's user name and password, unless you chose Nobody: then there is no such question. Enter alone gives the user name `admin`. The password is asked at the end, twice, with at least 10 characters; nothing is shown while you type.

## When it is done

The installer prints the addresses where printfarm answers, for example `http://printfarm.local` and `http://192.168.1.50:8000`. Open one of them in a browser, on this machine or on another device on the same network. The first visit (after logging in, if you must) opens the setup wizard: the language, a name for the farm, who must log in, the first printers and which features to use. Every step can be skipped, and printers can also be added later under Settings › Printers. If no administrator was made and the login page asks for a setup code, run `sudo printfarm setup-code` on the printfarm machine and type the code it shows. The [user guide](../../app/web/help/user-guide.md) takes it from there.

## What the line does

- Downloads one file, `printfarm-installer.sh` (about 50 MB), from the newest release. It holds printfarm for both PCs and Raspberry Pi and fetches nothing more.
- Installs printfarm as a service that starts with the machine, on ports 8000 and 80.
- Gives the machine the name `printfarm`, so `http://printfarm.local` works where the network supports it.
- The same line updates a machine that already has printfarm. It then asks nothing and keeps your settings and data.

## If it does not work

| What you see | Do this |
|---|---|
| `wget: command not found` | Run `sudo apt install wget` and paste the line again. |
| "is not in the sudoers file" | Debian installed with a root password gives your user no `sudo`. The file is downloaded already: run `su -c "sh $HOME/printfarm-installer.sh"` and type the root password. |
| Anything else that stops it before it starts | Run the downloaded file again from your home folder: `cd ~ && sudo sh printfarm-installer.sh` (Debian without `sudo`: `su -c "sh $HOME/printfarm-installer.sh"`). |
| "Port 8000 is in use" | Another program, or printfarm in Docker, uses the port. Stop it, or use the [Docker way](install-docker.md) with another port. |
| The system is not supported | The installer names the system it found. 32-bit Raspberry Pi OS cannot be used: install the 64-bit version. |
| The address does not open from another device | Use the address with numbers, not `printfarm.local`. Check that the device is on the same network. |

The installer writes what it did to `/var/log/printfarm-install.log`. To check the machine without changing anything: `sudo sh printfarm-installer.sh --check`.

With `SHA256SUMS` and `SHA256SUMS.sig` from the release page beside it, the installer compares itself with the signed list, which catches a wrong or damaged download. To check that the file is the one printfarm released, use the manual check with the key from the repository: [update.md](update.md), "Checking a download".

## Afterwards

- Daily use, where things are, rolling back and removing: [deb.md](deb.md).
- Updates: [update.md](update.md).
- Every setting: [configuration.md](configuration.md).
- What the installer does, step by step: [usb.md](usb.md).
