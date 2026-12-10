# Install from a USB stick: the printfarm machine has no internet

**For:** a printfarm machine that is not online, or someone who would rather carry a file than type an address.
**Systems:** Ubuntu 24.04 or 26.04, Debian 12 or 13, Raspberry Pi OS 64-bit, on a PC or a Raspberry Pi 4 or 5.
**You need:** a USB stick (4 GB with automatic slicing, the default; 100 MB without it), and any computer that is online to make it. Use a stick formatted as FAT32 or exFAT, as most new sticks are; other formats may not open on the printfarm machine.

This is way 2 of two: the printfarm machine has no internet. Choose by the printfarm machine, the computer that will run printfarm: does it have internet? Not the computer you read this on, or the one that makes the USB stick. If it has: [way 1](install-linux.md) (and [Docker on a Mac or Windows](install-docker.md)).

A guide to print, with pictures of each step: [Printfarm-guide.pdf](https://github.com/graabror/printfarm/releases/latest/download/Printfarm-guide.pdf).

## Simple, or with automatic slicing

Automatic slicing means printfarm makes the print file itself from a 3D model (an STL, or a 3MF without print settings). Without it, you send files you sliced yourself in OrcaSlicer, Bambu Studio or PrusaSlicer, which is how most farms start.

The stick maker asks one question: **Automatic slicing?**

- **Yes (recommended, the default):** the stick carries printfarm in Docker, Docker itself and the slicer, for every system and processor printfarm runs on, so you need not know what the printfarm machine has: about 1.7 GB. On the printfarm machine, Enter alone installs printfarm with automatic slicing.
- **No:** printfarm itself, one file of about 50 MB. Automatic slicing can be added later with a new stick made with it: the installer then offers to move printfarm to Docker, with its printers, jobs, files and users.

A smaller stick for one machine (about 700 MB), or one with the full OrcaSlicer for the browser: `sh printfarm-stick.sh --help` says how ([usb.md](usb.md)).

## Make the stick

1. **On any computer that is online,** download the stick maker:
   - Mac: [printfarm-stick-mac.zip](https://github.com/graabror/printfarm/releases/latest/download/printfarm-stick-mac.zip). Open it, then double-click `printfarm-stick.command`. The first time macOS says it cannot be opened because it is from an unidentified developer. Then open the Mac's System Settings, under Privacy & Security, and choose **Open Anyway** at the bottom; on macOS 14 and older, right-clicking the file and choosing **Open** also works.
   - Windows: [printfarm-stick-windows.zip](https://github.com/graabror/printfarm/releases/latest/download/printfarm-stick-windows.zip). Right-click it, choose **Extract All**, then double-click `printfarm-stick.cmd` in the folder that opens (double-clicking it inside the zip does not work, and it says so). The first time Windows may say it protected your PC: choose **More info**, then **Run anyway**. On a PC whose PowerShell is locked by the organisation (Group Policy), the tool cannot run there: use another computer.
   - Linux, or in a terminal: [printfarm-stick.sh](https://github.com/graabror/printfarm/releases/latest/download/printfarm-stick.sh) and `sh printfarm-stick.sh` (on Windows: [printfarm-stick.ps1](https://github.com/graabror/printfarm/releases/latest/download/printfarm-stick.ps1) and `powershell -ExecutionPolicy Bypass -File printfarm-stick.ps1`).

2. **Put a USB stick in that computer, and answer the questions.** The tool lists the USB sticks and other external disks it finds, with their names and sizes, and you choose; with more than one there is no default. It never lists the computer's own disk, never formats, and never deletes anything. On a Mac it stops before writing to a stick formatted for Macs only (APFS or Mac OS Extended), which Linux cannot read, and says how to erase it as ExFAT in Disk Utility; on Windows it says so when a stick has another format than FAT32 or exFAT; a stick that cannot be written to is named and not used. Without a stick it writes to its own folder, and you copy that to a stick afterwards. Then it asks whether to bring automatic slicing; Enter alone gives yes.

3. **It fetches and checks.** Everything comes from printfarm's release page for the tool's own version (and for slicing, Docker's packages from Docker and the slicer from printfarm's image registry). Every file is checked against the release's `SHA256SUMS`, and that list against the release key's signature where the computer can check it (with OpenSSL 3; it says so when it cannot). This is the only step that uses the internet. At the end it reads the stick back, checks it, and says to eject it.

**Without the stick maker, for the simple way:** download [printfarm-installer.sh](https://github.com/graabror/printfarm/releases/latest/download/printfarm-installer.sh) and copy it to the top of the USB stick, not inside a folder. Eject the stick.

## Install from the stick

1. **Insert the stick in the printfarm machine** and wait about five seconds. Close the window that appears.

2. **Open Terminal.** On Ubuntu: hold down `Ctrl` and `Alt` and press `T`. On Debian: press the Windows key, type `Terminal` and press Enter. On a Raspberry Pi: click the black icon `>_` at the top of the screen.

3. **Paste or type the line for your machine and press Enter.** Type it exactly, with the spaces and the stars.

   **Do you see windows and a mouse on the printfarm machine?** Use line A:

   ```bash
   sudo sh /media/*/*/printfarm-installer.sh
   ```

   **Only text, with no windows?** The machine does not open the stick by itself. Use line B, which finds the stick (the first removable partition), opens it, runs the installer and closes the stick again:

   ```bash
   sudo mount "$(lsblk -rpno NAME,RM,TYPE | awk '$2==1 && $3=="part" {print $1; exit}')" /mnt && sudo sh /mnt/printfarm-installer.sh; sudo umount /mnt
   ```

   If line B says "mount: … can't find" or opens the wrong disk, list the disks with `lsblk -o NAME,SIZE,RM,LABEL`, find the line with the stick's size (often `RM` 1), and use its name, for example `sudo mount /dev/sdb1 /mnt && sudo sh /mnt/printfarm-installer.sh; sudo umount /mnt`.

4. **Type your password if you are asked.** It is the password you log in to the machine with. Nothing is shown while you type; that is normal. Press Enter.

5. **Answer the question about who must log in.** Enter alone gives the default: login only from outside the local network. **Nobody** means every device on the network is an administrator and can change everything: choose it only for a closed printer network.

6. **Choose the administrator's user name and password**, unless you chose Nobody: then there is no such question. Enter alone gives the user name `admin`. The password is asked at the end, twice, with at least 10 characters; nothing is shown while you type.

## When it is done

The installer prints the addresses where printfarm answers, for example `http://printfarm.local` and `http://192.168.1.50:8000`. Open one of them in a browser on a device on the same network. The first visit (after logging in, if you must) opens the setup wizard: the language, a name for the farm, who must log in, the first printers and which features to use. Every step can be skipped, and printers can also be added later under Settings › Printers. If no administrator was made and the login page asks for a setup code, run `sudo printfarm setup-code` on the printfarm machine and type the code it shows. The [user guide](../../app/web/help/user-guide.md) takes it from there.

The same stick updates a machine that already has printfarm: make it again with a newer stick maker, and do steps 1 to 4 of "Install from the stick". It then asks nothing and keeps your settings and data.

## If it does not work

| What you see | Do this |
|---|---|
| "No such file or directory" | The machine did not open the stick by itself, which is normal on a machine without a desktop. Use line B in step 3 of "Install from the stick". |
| "is not in the sudoers file", or "may not run sudo" | The installer then prints the lines below with the file's real path. Debian installed with a root password gives your user no `sudo`. Use this line instead, and type the root password: `su -c "sh /media/*/*/printfarm-installer.sh"` |
| "Permission denied", or anything else that stops it before it starts | Copy the file to your home folder first and run it from there: `cp /media/*/*/printfarm-installer.sh ~ && sudo sh ~/printfarm-installer.sh` (Debian without `sudo`: `cp /media/*/*/printfarm-installer.sh ~ && su -c "sh $HOME/printfarm-installer.sh"`). |
| "The program adduser is missing" | A trimmed system may lack it. On a machine with internet, download adduser for this system (`apt download adduser`, or from packages.debian.org or packages.ubuntu.com), put `adduser_<version>_all.deb` next to the installer on the stick, and run the line again: the installer installs it from there. |
| "The clock on this machine says …" | The machine has the wrong time (a Raspberry Pi with no network). printfarm works, but times are wrong: set the clock as the note says. See [deb.md](deb.md), "The clock". |
| "More than one installer was found" | Two sticks, or two copies, are in the machine. The installer names the one it uses and its version. Remove the other stick, or use the copy line above. |
| "Port 8000 is in use" | Another program, or printfarm in Docker, uses the port. Stop it first. |
| The system is not supported | The installer names the system it found. 32-bit Raspberry Pi OS cannot be used: install the 64-bit version. |

With line B, `umount` closes the stick, with the installer's log on it, so it can be removed.

The installer writes what it did to `/var/log/printfarm-install.log`, with a copy as `printfarm-install.txt` on the stick.

With `SHA256SUMS` and `SHA256SUMS.sig` from the release page beside it, the installer compares itself with the signed list, which catches a wrong or damaged download. To check that the file is the one printfarm released, use the manual check with the key from the repository: [update.md](update.md), "Checking a download".

## More that the stick can carry

- **A backup to restore:** put the `.zip` from Settings › Backup next to the installer. A new installation offers to restore it.
- **printfarm in Docker with automatic slicing:** the stick maker's second way, above. What it puts on the stick and what the installer does with it: [usb.md](usb.md), "The Docker way" and "A stick for a machine without a network".

## Afterwards

- Daily use, where things are, rolling back and removing: [deb.md](deb.md).
- Updates: [update.md](update.md).
- What the installer does, step by step: [usb.md](usb.md).
