# Install from a USB stick, without internet

**For:** a printfarm machine that is not online, or someone who would rather carry a file than type an address.
**Systems:** Ubuntu 24.04 or 26.04, Debian 12 or 13, Raspberry Pi OS 64-bit, on a PC or a Raspberry Pi 4 or 5.
**You need:** a USB stick with 100 MB free, and any PC, Mac or phone that is online to download one file.

The other ways: [on Linux with internet](install-linux.md) and [with Docker Compose](install-docker.md).

A guide to print, with pictures of each step: [Printfarm-guide.pdf](https://github.com/graabror/printfarm/releases/latest/download/Printfarm-guide.pdf).

## Do this

1. **On a machine that is online,** download this file: [printfarm-installer.sh](https://github.com/graabror/printfarm/releases/latest/download/printfarm-installer.sh) (about 46 MB).

2. **Copy the file to the USB stick.** Put it straight on the stick, not inside a folder. Eject the stick.

3. **Insert the stick in the printfarm machine** and wait about five seconds. Close the window that appears.

4. **Open Terminal.** On Ubuntu: hold down `Ctrl` and `Alt` and press `T`. On a Raspberry Pi: click the black icon `>_` at the top of the screen.

5. **Paste or type this line and press Enter.** Type it exactly, with the spaces and the stars:

   ```bash
   sudo sh /media/*/*/printfarm-installer.sh
   ```

6. **Type your password if you are asked.** Nothing is shown while you type; that is normal. Press Enter.

7. **Answer the question about who must log in.** Enter alone gives the default: login only from outside the local network.

## When it is done

The installer prints the addresses where printfarm answers, for example `http://printfarm.local` and `http://192.168.1.50:8000`. Open one of them in a browser on a device on the same network and add printers under Settings › Printers. The [user guide](../../app/web/help/user-guide.md) takes it from there.

The same stick updates a machine that already has printfarm: do steps 3 to 6 again with a newer file. It then asks nothing and keeps your settings and data.

## If it does not work

| What you see | Do this |
|---|---|
| "No such file or directory" | The machine did not open the stick by itself, which is normal on a machine without a desktop. Use the line below instead. |
| "Port 8000 is in use" | Another program, or printfarm in Docker, uses the port. Stop it first. |
| The system is not supported | The installer names the system it found. 32-bit Raspberry Pi OS cannot be used: install the 64-bit version. |

On a machine without a desktop, the stick is usually `/dev/sda1`:

```bash
sudo mount /dev/sda1 /mnt && sudo sh /mnt/printfarm-installer.sh
```

The installer writes what it did to `/var/log/printfarm-install.log`, with a copy as `printfarm-install.txt` on the stick.

## More that the stick can carry

- **A backup to restore:** put the `.zip` from Settings › Backup next to the installer. A new installation offers to restore it.
- **printfarm in Docker, also without internet:** put the Docker folder and Docker's own packages on the stick. See [usb.md](usb.md), "The Docker way" and "A stick for a machine without a network".

## Afterwards

- Daily use, where things are, rolling back and removing: [deb.md](deb.md).
- Updates: [update.md](update.md).
- What the installer does, step by step: [usb.md](usb.md).
