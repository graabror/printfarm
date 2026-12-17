# Install from a USB stick: the printfarm machine has no internet

**For:** a printfarm machine that is not online, or someone who would rather carry the files than type an address.
**Systems:** Ubuntu 24.04 or 26.04, Debian 12 or 13, Raspberry Pi OS 64-bit, on a PC or a Raspberry Pi 4 or 5.
**You need:** a USB stick of at least 4 GB (8 GB with the full OrcaSlicer for the browser), and any computer that is online to make it. Use a stick formatted as FAT32 or exFAT, as most new sticks are; other formats may not open on the printfarm machine.

This is way 2 of two: the printfarm machine has no internet. Choose by the printfarm machine, the computer that will run printfarm: does it have internet? Not the computer you read this on, or the one that makes the USB stick. If it has: [way 1](install-linux.md) (and [Docker on a Mac or Windows](install-docker.md)).

A guide to print, with pictures of each step: [Printfarm-guide.pdf](https://github.com/graabror/printfarm/releases/latest/download/Printfarm-guide.pdf).

## What goes on the stick

printfarm runs in Docker, and the stick carries all of it: printfarm, Docker itself, and the add-ons you choose. The printfarm machine then needs no internet.

The stick maker asks two questions, and Enter alone always gives the recommended answer:

- **Which machines should the stick install on?** `1` All of them (recommended): every system and processor printfarm runs on, so you need not know what the printfarm machine has. `2` Let me choose: then it asks for the system and the processor, and the stick gets smaller (about 700 MB for one machine).
- **Add-ons.** `1` Use the recommended choices, as listed below. `2` Let me choose: then it asks about each, and you type `y` or `n`.
  - **Automatic slicing: yes.** printfarm makes the print file itself from a 3D model (an STL, or a 3MF without print settings). Without it, you send files you sliced yourself in OrcaSlicer, Bambu Studio or PrusaSlicer.
  - **The full OrcaSlicer in the browser: no.** OrcaSlicer itself, opened from printfarm, to fix a model when automatic slicing fails. It is not part of printfarm, and adds about 1.3 GB for each processor.
  - **The camera: yes.** ffmpeg, for pictures from X1, H2 and P2S printers; P1 and A1 do not need it. It is not part of printfarm, and adds about 60 MB for each processor.

With the answers Enter gives, the stick holds about 1.9 GB. With the full OrcaSlicer too, about 4.5 GB.

## Make the stick

1. **On any computer that is online,** download the stick maker:
   - Mac: [printfarm-stick-mac.zip](https://github.com/graabror/printfarm/releases/latest/download/printfarm-stick-mac.zip). Open it, then double-click `printfarm-stick.command`. The first time macOS says it cannot be opened because it is from an unidentified developer. Then open the Mac's System Settings, under Privacy & Security, and choose **Open Anyway** at the bottom; on macOS 14 and older, right-clicking the file and choosing **Open** also works.
   - Windows: [printfarm-stick-windows.zip](https://github.com/graabror/printfarm/releases/latest/download/printfarm-stick-windows.zip). Right-click it, choose **Extract All**, then double-click `printfarm-stick.cmd` in the folder that opens (double-clicking it inside the zip does not work, and it says so). The first time Windows may say it protected your PC: choose **More info**, then **Run anyway**. On a PC whose PowerShell is locked by the organisation (Group Policy), the tool cannot run there: use another computer.
   - Linux: [printfarm-install-linux.sh](https://github.com/graabror/printfarm/releases/latest/download/printfarm-install-linux.sh), then `sh printfarm-install-linux.sh` and `2`, "Make an installer USB stick for another machine". Or [printfarm-stick.sh](https://github.com/graabror/printfarm/releases/latest/download/printfarm-stick.sh) and `sh printfarm-stick.sh` (on Windows in a terminal: [printfarm-stick.ps1](https://github.com/graabror/printfarm/releases/latest/download/printfarm-stick.ps1) and `powershell -ExecutionPolicy Bypass -File printfarm-stick.ps1`).

2. **Put a USB stick in that computer, and answer the questions** above. Then the tool lists the USB sticks and other external disks it finds, with their names and sizes, and you choose; with more than one there is no default. It never lists the computer's own disk, never formats, and never deletes anything. On a Mac it stops before writing to a stick formatted for Macs only (APFS or Mac OS Extended), which Linux cannot read, and says how to erase it as ExFAT in Disk Utility; on Windows it says so when a stick has another format than FAT32 or exFAT; a stick that cannot be written to is named and not used. Without a stick it writes to its own folder, and you copy that to a stick afterwards.

3. **It fetches and checks.** It shows what it will fetch and the free space, and fetches when you press Enter. printfarm's files come from printfarm's release page for the tool's own version, Docker's packages from Docker, the slicer from printfarm's image registry, and the full OrcaSlicer from its own publisher. Every file is checked against its checksum, and printfarm's against the release's `SHA256SUMS`, whose signature is checked where the computer can (with OpenSSL 3; it says so when it cannot). This is the only step that uses the internet. At the end it reads the stick back, checks it, and says to eject it.

**printfarm without Docker** (the `.deb`, with no add-ons): copy [printfarm-deb-installer.sh](https://github.com/graabror/printfarm/releases/latest/download/printfarm-deb-installer.sh) to the top of a USB stick yourself, and run it with `sudo sh /media/*/*/printfarm-deb-installer.sh` ([deb.md](deb.md)).

## Install from the stick

1. **Insert the stick in the printfarm machine** and wait about five seconds. Close the window that appears.

2. **Open Terminal.** On Ubuntu: hold down `Ctrl` and `Alt` and press `T`. On Debian: press the Windows key, type `Terminal` and press Enter. On a Raspberry Pi: click the black icon `>_` at the top of the screen.

3. **Paste or type the line for your machine and press Enter.** Type it exactly, with the spaces and the stars.

   **Do you see windows and a mouse on the printfarm machine?** Use line A:

   ```bash
   sudo sh /media/*/*/printfarm-install-linux.sh
   ```

   **Only text, with no windows?** The machine does not open the stick by itself. Use line B, which finds the stick (the first removable partition), opens it, runs the installer and closes the stick again:

   ```bash
   sudo mount "$(lsblk -rpno NAME,RM,TYPE | awk '$2==1 && $3=="part" {print $1; exit}')" /mnt && sudo sh /mnt/printfarm-install-linux.sh; sudo umount /mnt
   ```

   If line B says "mount: … can't find" or opens the wrong disk, list the disks with `lsblk -o NAME,SIZE,RM,LABEL`, find the line with the stick's size (often `RM` 1), and use its name, for example `sudo mount /dev/sdb1 /mnt && sudo sh /mnt/printfarm-install-linux.sh; sudo umount /mnt`.

4. **Type your password if you are asked.** It is the password you log in to the machine with. Nothing is shown while you type; that is normal. Press Enter.

5. **Press Enter for `1`, "Install printfarm on this machine".** It then shows what it found under "This machine", and where printfarm's files come from: the folder `printfarm-docker-<version>` on the stick.

6. **Press Enter for the recommended add-ons.** It lists what it recommends for this machine: automatic slicing (no on a machine with too little room for it, and it says why) and the camera, but not the full OrcaSlicer in the browser. Type `2`, "Let me choose", to answer each with `y` or `n`: do that if you made the stick with the full OrcaSlicer and want it here. Nothing is fetched for what the stick carries.

7. **Check "Ready to install", and press Enter.** It lists what will be done; with a stick made for this machine it says "Nothing is fetched from the internet." Type `n` and press Enter to stop instead. Nothing is changed before this.

## When it is done

The installer prints the addresses where printfarm answers, for example `http://printfarm.local:8000` and `http://192.168.1.50:8000`. Open one of them in a browser on a device on the same network.

Make the first administrator there at once: until an administrator exists, the first person to open printfarm can make one. If the page asks for a setup code, run `cd /opt/printfarm-docker && sudo docker compose exec printfarm printfarm setup-code` on the printfarm machine and type the code it shows. Login is needed only from outside the local network to begin with; that is changed under Settings › Remote access.

The first visit opens the setup wizard: the language, a name for the farm, who must log in, the first printers and which features to use. Every step can be skipped, and printers can also be added later under Settings › Printers. The [user guide](../../app/web/help/user-guide.md) takes it from there.

A machine where printfarm already runs in Docker is not changed by the stick: update printfarm under Settings › Update, with the signed update file on a USB stick ([update.md](update.md)).

## If it does not work

| What you see | Do this |
|---|---|
| "No such file or directory" | The machine did not open the stick by itself, which is normal on a machine without a desktop. Use line B in step 3 of "Install from the stick". |
| "is not in the sudoers file", or "may not run sudo" | The installer then prints the lines below with the file's real path. Debian installed with a root password gives your user no `sudo`. Copy the file to your home folder, and type the root password: `cp /media/*/*/printfarm-install-linux.sh ~ && su -c "sh $HOME/printfarm-install-linux.sh --this-machine"` |
| "Permission denied", or anything else that stops it before it starts | Copy the file to your home folder first and run it from there: `cp /media/*/*/printfarm-install-linux.sh ~ && sudo sh ~/printfarm-install-linux.sh` (Debian without `sudo`: the line in the row above). |
| "The clock on this machine says …" | The machine has the wrong time (a Raspberry Pi with no network). printfarm works, but times are wrong: set the clock as the note says. See [deb.md](deb.md), "The clock". |
| "More than one installer was found" | Two sticks, or two copies, are in the machine. The installer names the one it uses and its version. Remove the other stick, or use the copy line above. |
| "This machine is not connected to a network" | printfarm is installed. Connect the machine to the network, then type `hostname -I` on it to see its address. Addresses that begin with 172.17, 172.18 or 172.19 are usually Docker's own; do not use those. |
| "Port 8000 is in use" | Press Enter to use the port it offers, for example 8001. The address of printfarm then ends with that number. |
| "Port 8000 is already used by another program" | Stop that program first, or choose another port with `--port`. |
| "Docker needs programs that are not on this machine" | The stick was made for another system. Make it again, with "All of them" or with the system the text names. |
| The system is not supported | The installer names the system it found. 32-bit Raspberry Pi OS cannot be used: install the 64-bit version. |

With line B, `umount` closes the stick, with the installer's log on it, so it can be removed.

The installer writes what it did to `/var/log/printfarm-install.log`, with a copy as `printfarm-install.txt` on the stick.

With `SHA256SUMS` and `SHA256SUMS.sig` from the release page beside it, the installer compares itself with the signed list, which catches a wrong or damaged download. To check that the file is the one printfarm released, use the manual check with the key from the repository: [update.md](update.md), "Checking a download".

## More about the stick

- **A backup to restore:** keep the `.zip` from Settings › Backup on the old printfarm, and restore it in the new one under Settings › Backup.
- **printfarm installed from the `.deb` already:** the installer asks whether to leave it as it is (Enter alone) or move it to Docker, with its printers, jobs, files, users and settings ([usb.md](usb.md), "Moving an installation to Docker").
- What the installer does step by step, and what the stick holds: [usb.md](usb.md).

## Afterwards

- Daily use, where things are, the add-ons, rolling back and removing: [docker.md](docker.md).
- Updates: [update.md](update.md).
- What the installer does, step by step: [usb.md](usb.md).
