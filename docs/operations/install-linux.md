# Install on Linux with internet

**For:** a PC or a Raspberry Pi 4 or 5 that is online and will be the printfarm machine.
**Systems:** Ubuntu 24.04 or 26.04, Debian 12 or 13, Raspberry Pi OS 64-bit.
**Time:** about two minutes.

The other ways: [with Docker Compose](install-docker.md) and [from a USB stick, without internet](install-usb.md).

## Do this

1. Open Terminal on the printfarm machine. On Ubuntu: hold down `Ctrl` and `Alt` and press `T`. On a Raspberry Pi: click the black icon `>_` at the top of the screen.

2. Paste this line and press Enter:

   ```bash
   wget -O printfarm-installer.sh https://github.com/graabror/printfarm/releases/latest/download/printfarm-installer.sh && sudo sh printfarm-installer.sh
   ```

3. Type your password if you are asked. It is the password you log in to the machine with. Nothing is shown while you type; that is normal. Press Enter.

4. Answer the question about who must log in. Enter alone gives the default: login only from outside the local network.

## When it is done

The installer prints the addresses where printfarm answers, for example `http://printfarm.local` and `http://192.168.1.50:8000`. Open one of them in a browser, on this machine or on another device on the same network, and add printers under Settings › Printers. The [user guide](../../app/web/help/user-guide.md) takes it from there.

## What the line does

- Downloads one file, `printfarm-installer.sh` (about 46 MB), from the newest release. It holds printfarm for both PCs and Raspberry Pi and fetches nothing more.
- Installs printfarm as a service that starts with the machine, on ports 8000 and 80.
- Gives the machine the name `printfarm`, so `http://printfarm.local` works where the network supports it.
- The same line updates a machine that already has printfarm. It then asks nothing and keeps your settings and data.

## If it does not work

| What you see | Do this |
|---|---|
| `wget: command not found` | Run `sudo apt install wget` and paste the line again. |
| "Port 8000 is in use" | Another program, or printfarm in Docker, uses the port. Stop it, or use the [Docker way](install-docker.md) with another port. |
| The system is not supported | The installer names the system it found. 32-bit Raspberry Pi OS cannot be used: install the 64-bit version. |
| The address does not open from another device | Use the address with numbers, not `printfarm.local`. Check that the device is on the same network. |

The installer writes what it did to `/var/log/printfarm-install.log`. To check the machine without changing anything: `sudo sh printfarm-installer.sh --check`.

## Afterwards

- Daily use, where things are, rolling back and removing: [deb.md](deb.md).
- Updates: [update.md](update.md).
- Every setting: [configuration.md](configuration.md).
- What the installer does, step by step: [usb.md](usb.md).
