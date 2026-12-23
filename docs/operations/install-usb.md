# Install from a USB stick: the printfarm machine has no internet

**For:** a printfarm machine that is not online, or someone who would rather carry the files than type an address.
**Systems:** Ubuntu 24.04 or 26.04, Debian 12 or 13, Raspberry Pi OS 64-bit, on a PC or a Raspberry Pi 4 or 5. Or a Mac or a Windows PC with Docker Desktop installed.
**You need:** a USB stick of at least 4 GB (8 GB with the full OrcaSlicer for the browser), and any computer that is online to make it. Use a stick formatted as FAT32 or exFAT, as most new sticks are.

**Which guide?** Choose by the printfarm machine, the computer that will run printfarm: does it have internet? Not the computer you read this on, or the one that makes the USB stick.

- The printfarm machine has no internet: this guide.
- Docker is already there and the machine is online (a Mac or a Windows PC with Docker Desktop, or Linux with Docker): [install with Docker](install-docker.md).
- Linux without Docker, with internet: [install on Linux](install-linux.md).

Two computers take part. **The computer making the stick** is any computer that is online: a Mac, a Windows PC or a Linux PC. **The printfarm machine** runs printfarm afterwards and needs no internet.

A guide to print, with pictures of each step: [Printfarm-guide.pdf](https://github.com/graabror/printfarm/releases/latest/download/Printfarm-guide.pdf).

## What goes on the stick

printfarm runs in Docker, and the stick carries all of it: printfarm, Docker itself, and the add-ons you choose. The printfarm machine then needs no internet. On a Mac or a Windows PC, printfarm runs in Docker Desktop, which must be installed there first: see [Install from the stick on a Mac or Windows PC](#install-from-the-stick-on-a-mac-or-windows-pc).

The stick maker first asks about the printfarm machine and the add-ons. Check each prompt before pressing Enter.

**Which computer will run printfarm?**

- `1` Any computer: Linux, a Mac or a Windows PC (recommended), so you need not know which. Press Enter for this. The stick brings Docker for Linux, and the files to double-click on a Mac or a Windows PC, where Docker Desktop must be installed first (it is not on this stick). About 1.9 GB with automatic slicing and the camera.
- `2` Choose one Linux system to save space (the files take about 750 MB). It then asks which: `1` a PC with Ubuntu, `2` a PC with Debian, `3` a Raspberry Pi 4 or 5 with Raspberry Pi OS, `4` a Raspberry Pi 4 or 5 with Ubuntu or Debian. Press Enter to go back.
- `3` A Mac or a Windows PC with Docker Desktop. It then asks which: `1` a Mac with an Apple chip (M1 or newer), `2` a Mac with an Intel processor, `3` a Windows PC, or `4` not sure, or more than one (the stick then works on all of them, and takes about 450 MB more). Press Enter to go back.

A stick is made for the computer you choose here, not for the computer you make it on: a stick made on a Mac can install printfarm on a Linux PC, and the other way round. With `1` it installs on any of them. A smaller stick from `2` or `3` installs only on the computer chosen: for another kind of computer, make another stick. `READ-ME-FIRST.txt` at the top of every stick says which computer it is for and what to do there.

**Add-ons.** It lists what the stick will bring, `yes` or `no` for each. `1` Yes, as listed (press Enter for this). `2` Change the list: then it asks about each, and you type `y` or `n`.

- **Automatic slicing: yes.** printfarm makes the print file itself from a 3D model (an STL, or a 3MF without print settings). Without it, you send files you sliced yourself in OrcaSlicer, Bambu Studio or PrusaSlicer.
- **OrcaSlicer in the browser: no.** OrcaSlicer itself, opened from printfarm, to fix a model when automatic slicing fails. It is not part of printfarm, and adds about 1.3 GB for each processor.
- **Camera add-on: yes.** ffmpeg, for pictures from X1, H2 and P2S printers; P1 and A1 do not need it. It is not part of printfarm, and adds about 60 MB for each processor.

The recommended choices use about 1.9 GB on the stick. With the full OrcaSlicer too, about 4.5 GB.

## Make the stick

1. **On the computer making the stick, choose the download for its operating system:**
   - Mac: [printfarm-stick-mac.zip](https://github.com/graabror/printfarm/releases/latest/download/printfarm-stick-mac.zip). Open it, then double-click `printfarm-stick.command`. The first time macOS says it cannot be opened because it is from an unidentified developer. Check that the name it gives is `printfarm-stick.command`, then open the Mac's System Settings, under Privacy & Security, and choose **Open Anyway** at the bottom; on macOS 14 and older, right-clicking the file and choosing **Open** also works.
   - Windows: [printfarm-stick-windows.zip](https://github.com/graabror/printfarm/releases/latest/download/printfarm-stick-windows.zip). Right-click it, choose **Extract All**, then double-click `printfarm-stick.cmd` in the folder that opens (double-clicking it inside the zip does not work, and it says so). The first time Windows may say it protected your PC: check that the app named is `printfarm-stick.cmd`, then choose **More info**, then **Run anyway**. On a PC whose PowerShell is locked by the organisation (Group Policy), the tool cannot run there: use another computer.
   - Linux: [printfarm-install-linux.sh](https://github.com/graabror/printfarm/releases/latest/download/printfarm-install-linux.sh), then `sh printfarm-install-linux.sh` and `2`, "Make an installer USB stick for another machine". Or [printfarm-stick.sh](https://github.com/graabror/printfarm/releases/latest/download/printfarm-stick.sh) and `sh printfarm-stick.sh`.

   For someone who runs scripts in a terminal on Windows: [printfarm-stick.ps1](https://github.com/graabror/printfarm/releases/latest/download/printfarm-stick.ps1) with `powershell -ExecutionPolicy Bypass -File printfarm-stick.ps1`. The bypass applies to this one run of this one file; it is not a way past a policy your organisation has set.

2. **Answer the questions** above.

3. **Put a USB stick in that computer, and choose it.** The tool lists the USB sticks it finds, with their names, sizes and free space; with more than one there is no default. It never lists the computer's own disk. Selecting a stick does not erase it. Formatting it does.

   With no stick in, it waits: put one in and press Enter, or type `0` to put the files in a folder and copy them to a stick later. A stick that cannot be written to is named and not used. An NTFS stick is used, with a note.

4. **If it offers to format the stick.** A stick the Linux computer cannot read is offered for formatting: on a Mac one formatted for Macs only (APFS or Mac OS Extended), on Windows one formatted as ReFS, on Linux one formatted for Macs only or with no file system. It asks whether to erase the stick and format it as exFAT named PRINTFARM, and names the stick with its size. Check the name and size before typing `y`. Formatting erases the whole stick on Mac and Linux, or the selected drive on Windows. Press Enter to decline.

   With `y`: right after your yes it looks at the stick again, and formats nothing if it changed. On Windows, Windows asks for permission first. On Linux it names every partition on the stick, and sudo asks for your password. When you decline, it shows how to do it yourself (Disk Utility on a Mac, File Explorer on Windows, Disks on Linux) and waits. Without a keyboard it never formats.

   It is offered only for a USB stick the tool found, and never touches the computer's own disk. It is not offered for a disk with more than one volume or partition holding data, a Time Machine disk, a USB disk over 256 GB that is not marked removable, or, on Linux, a disk with any part in use by the computer, or holding anything but a file system for Macs (an encrypted container, LVM, RAID, swap, or a file system Linux reads); the log says why. On Linux it needs the program `mkfs.exfat` (the package `exfatprogs`), and says so when it is missing, downloading nothing.

5. **Ready to make the stick.** It shows what you chose, the stick, and how much it will download. Press Enter to start the download. One progress line shows how far it has come, and about how long is left. printfarm itself is fetched first, before this screen, and the amount shown is what is left to download. Leave the stick plugged in until the files have been checked. If a download breaks off, it says so and tries again from where it stopped. If the internet goes away, or a download stalls for a minute, it waits: files already downloaded are kept, and Enter goes on from the file it stopped at. A file that fails its check is downloaded again. This is the only step that uses the internet.

6. **The end.** It reads back the files written to the stick, checks them, and says what to do next. **What it did, file by file,** is in `printfarm-stick.txt` on the stick: what was downloaded and from where, each check, and any error in full. The screen keeps to what you need.

**What is checked, and where.** printfarm's files come from printfarm's release page for the tool's own version, Docker's packages from Docker, the slicer from printfarm's image registry, and OrcaSlicer from its own publisher. Every file is checked against its checksum before it is kept, and printfarm's against the release's `SHA256SUMS`. The signature on `SHA256SUMS` is checked where the computer making the stick can (with OpenSSL 3, or else with `ssh-keygen`, which comes with macOS and Windows); where it cannot, it says so, and the installer checks the signature again on the printfarm machine before anything is installed. Docker Desktop's installer is the exception: Docker gives no checksum for it, so only its size is checked, and macOS and Windows check Docker's own signature when you run it.

### Other files on the same stick

printfarm need not have the stick to itself. It can go into a folder of its own, for example `printfarm` inside a course folder: choose that folder instead of the stick (`PRINTFARM_STICK_DEST`, or type `0` and copy the files there later). The installer finds its files beside itself in any folder, and so do the files to double-click on a Mac or Windows PC.

- **Written straight into a folder on the stick:** the end of the stick maker and `READ-ME-FIRST.txt` name that folder. The Linux line becomes `sudo sh /media/*/*/Course/printfarm/printfarm-install-linux.sh`; a folder name with a space is put in quotes, `sudo sh /media/*/*/"3D course/printfarm"/printfarm-install-linux.sh`, and the Mac and Windows steps say "in the folder Course/printfarm on the stick".
- **Made in a folder on this computer and copied onto a stick later** (a shared course folder, for one): the tool cannot know where the files will end up, so the Linux line is one that finds the installer anywhere on the stick: `sudo sh "$(find /media /run/media -path '*/.Trash*' -prune -o -name printfarm-install-linux.sh -print 2>/dev/null | head -n 1)"` (it skips the stick's trash). It is the same for a folder name it cannot write safely in a line even in quotes (one with `"`, `$`, `` ` ``, `\` or `!`); any other name with a space or a sign such as `&` or `(` is put in quotes. To get the shorter line, say where the folder will be: `PRINTFARM_STICK_SUBDIR=Course/printfarm` (`-SubDir Course\printfarm` on Windows; `/` for the top of the stick).
- Keep only one copy of printfarm on a stick: with two, the line takes the first it finds, and the installer names the one it uses and its version.

**printfarm without Docker** (the `.deb`, with no add-ons): copy [printfarm-deb-installer.sh](https://github.com/graabror/printfarm/releases/latest/download/printfarm-deb-installer.sh) to the top of a USB stick yourself, and run it with `sudo sh /media/*/*/printfarm-deb-installer.sh` ([deb.md](deb.md)).

## Install from the stick on Linux

Before you install on a machine that already runs a printfarm, or move printfarm to a new system: take a backup under Settings › Backup and keep the `.zip` somewhere other than that machine.

1. **Insert the stick in the printfarm machine** and wait about five seconds. Close the window that appears.

2. **Open Terminal.** On Ubuntu: hold down `Ctrl` and `Alt` and press `T`. On Debian: press the Windows key, type `Terminal` and press Enter. On a Raspberry Pi: click the black icon `>_` at the top of the screen.

3. **Paste or type the line for your machine and press Enter.** Type it exactly, with the spaces and the stars.

   **Do you see a desktop with windows on the printfarm machine?** Use line A:

   ```bash
   sudo sh /media/*/*/printfarm-install-linux.sh
   ```

   **Only text, with no windows?** The machine does not open the stick by itself. Use line B, which opens the stick, runs the installer and closes the stick again. Line B uses the first removable partition it finds. If other removable disks are connected, unplug them, or use the line below with the stick's partition name.

   ```bash
   sudo mount "$(lsblk -rpno NAME,RM,TYPE | awk '$2==1 && $3=="part" {print $1; exit}')" /mnt && sudo sh /mnt/printfarm-install-linux.sh; sudo umount /mnt
   ```

   If line B says "mount: … can't find" or opens the wrong disk, list the disks with `lsblk -o NAME,SIZE,RM,LABEL`. Match the stick by size and label. Use its partition name. The command below is an example: replace `/dev/sdb1` with the name you found.

   ```bash
   sudo mount /dev/sdb1 /mnt && sudo sh /mnt/printfarm-install-linux.sh; sudo umount /mnt
   ```

4. **Type your password if you are asked.** It is the password you log in to the machine with. Your password will not appear as you type. Press Enter when finished.

5. **Press Enter for `1`, "Install printfarm on this machine".** It then shows what it found under "This machine", and where printfarm's files come from: the folder `printfarm-docker-<version>` on the stick.

6. **Press Enter for the recommended add-ons.** It lists what it recommends for this machine: automatic slicing (no on a machine with too little room for it, and it says why) and the camera add-on, but not the full OrcaSlicer in the browser. Type `2`, "Let me choose", to answer each with `y` or `n`: do that if you made the stick with the full OrcaSlicer and want it here. The installer uses the copies on the stick. The full OrcaSlicer needs about 5 GB free on top of printfarm and slicing; where there is less, it is left out, with the reason and the line that adds it later.

7. **Review "Ready to install".** It lists what will be done; with a stick made for this machine it says "Nothing is fetched from the internet." Press Enter only if the choices match. Type `n` and press Enter to stop instead. Nothing is changed before this.

### When it is done

The installer prints the addresses where printfarm answers, for example `http://printfarm.local:8000` and `http://192.168.1.50:8000`. On a device on the same network, open an address shown by your installer.

Create the first administrator account now. Until an administrator exists, the first person to open printfarm can make one. If the page asks for a setup code, run `cd /opt/printfarm-docker && sudo docker compose exec printfarm printfarm setup-code` on the printfarm machine and type the code it shows.

Login is a separate choice: to begin with, it is needed only from outside the local network, and access from outside is off until you turn it on under Settings › Remote access.

The first visit opens the setup wizard: the language, a name for the farm, who must log in, the first printers and which features to use. You can skip any step in the setup wizard, and printers can also be added later under Settings › Printers. The [user guide](../../app/web/help/user-guide.md) takes it from there.

A machine where printfarm already runs in Docker is not changed by the stick: update printfarm under Settings › Update, with the signed update file on a USB stick ([update.md](update.md)). A machine with printfarm installed from the `.deb` is asked whether to leave it as it is (press Enter for this) or move it to Docker, with its printers, jobs, files, users and settings ([usb.md](usb.md), "Moving an installation to Docker").

## Install from the stick on a Mac or Windows PC

A stick made with `1` (any computer) works here as it is. A smaller one: make the stick with `3` at "Which computer will run printfarm?", then choose the Mac or Windows PC. The stick then holds printfarm and the add-ons for that computer's processor (for both kinds with "not sure"), the add-ons as for Linux (press Enter for automatic slicing and the camera add-on, not OrcaSlicer in the browser), and two files to double-click at the top: `printfarm-install-mac.command` and `printfarm-install-windows.cmd`. The end of the stick maker, and `READ-ME-FIRST.txt` on the stick, name the one for the computer you chose. It brings no Docker packages: **Docker Desktop must be installed and running on that computer.**

The stick maker then asks whether to put **Docker Desktop's own installer** on the stick too, for a computer with no internet (about 600 MB; press Enter for no). With `y` it is the installer for the computer you chose; only after "not sure" does it ask which computer will run Docker Desktop. Docker Desktop is Docker's, not printfarm's: [Docker's own terms](https://www.docker.com/legal/docker-subscription-service-agreement/) say who may use it for free and who needs a paid subscription. It is downloaded over HTTPS from desktop.docker.com, into `third-party/docker-desktop/`, with a note of where it came from.

To install:

1. Insert the stick in the printfarm machine. If needed, install Docker Desktop first, from `third-party/docker-desktop/` on the stick or from Docker.
2. Start Docker Desktop, wait until it is running, then double-click `printfarm-install-mac.command` (on a Mac; the first time, check that the name given is `printfarm-install-mac.command` and choose **Open Anyway** under Privacy & Security in the Mac's System Settings) or `printfarm-install-windows.cmd` (on Windows; the first time, check that the app named is `printfarm-install-windows.cmd`, then choose **More info**, then **Run anyway**).
3. It asks who must log in. **Login required is the default there** (press Enter for it), since under Docker Desktop even a device outside the local network may appear local to printfarm. With login required it asks for the first administrator's username; press Enter to create the account later in the browser.
4. It adds what the stick carries (automatic slicing, the camera add-on, OrcaSlicer in the browser, each for this computer's processor). A problem with an add-on never stops the installation: the end says what was not added.

It is the one-line installer of [install-docker.md](install-docker.md), with the stick as its source: it needs no internet, and checks every file against the stick's `SHA256SUMS` before it is used. When it is done, open the address it shows and create the first administrator account now, if you did not make one in step 3: until one exists, anyone who can open the address can make one. printfarm goes in the folder `printfarm` in your home folder. OrcaSlicer in the browser needs about 4 GB of memory for Docker Desktop (Resources, then Memory, in its settings).

### Updating it later

The installation is the same as one made with the line from [install-docker.md](install-docker.md): it writes no version into `.env`, so it is not held at the stick's version.

- **Without internet:** put the update file `printfarm-update-<version>-docker-<architecture>.tar` from the release page in the folder `printfarm-update` on a stick (`arm64` for a Mac with an Apple chip, `amd64` for an Intel Mac or a Windows PC), insert it, and press "Check USB stick" under Settings › Update. A slicer file on the same stick goes with the update. The installer (from 1.0.27) sets up the small helper that does this ([update.md](update.md), "A Mac or a Windows PC with Docker Desktop"). Or make a USB stick with the newer version, the same way, and double-click its install file again: it loads the newer printfarm from the stick and keeps `printfarm.env`, `compose.yaml` and the data.
- **With internet:** paste the line from [install-docker.md](install-docker.md) again, or run `docker compose pull` and `docker compose up -d` in that folder, as Settings › Update shows. Both bring the newest printfarm.

A stick from before 1.0.27 wrote `PRINTFARM_TAG=<version>` into `.env`, which holds that version. Running a newer stick or the line takes it out and says so in one line, once the newer printfarm is in place (after a failed or interrupted run (Ctrl-C) before that, `.env` is left as it was); if you update with `docker compose pull` instead, delete that line from `.env` first. A port you set in `.env` (`PRINTFARM_HOST_PORT`) is kept by both.

## If it does not work

| What you see | Do this |
|---|---|
| "No such file or directory" | The machine did not open the stick by itself, which is normal on a machine without a desktop. Use line B in step 3 of "Install from the stick on Linux". |
| "is not in the sudoers file", or "may not run sudo" | The installer then prints the lines below with the file's real path. Debian installed with a root password gives your user no `sudo`. Copy the file to your home folder, and type the root password: `cp /media/*/*/printfarm-install-linux.sh ~ && su -c "sh $HOME/printfarm-install-linux.sh --this-machine"` |
| "Permission denied", or anything else that stops it before it starts | Copy the file to your home folder first and run it from there: `cp /media/*/*/printfarm-install-linux.sh ~ && sudo sh ~/printfarm-install-linux.sh` (Debian without `sudo`: the line in the row above). |
| "The clock on this machine says …" | The machine has the wrong time (a Raspberry Pi with no network). printfarm works, but times are wrong: set the clock as the note says. See [deb.md](deb.md), "The clock". |
| "More than one installer was found" | Two sticks, or two copies, are in the machine. The installer names the one it uses and its version. Remove the other stick, or use the copy line above. |
| "This machine is not connected to a network" | printfarm is installed. Connect the machine to the network, then type `hostname -I` on it to see its address. Choose the machine's local network address. Addresses starting with 172.17, 172.18 or 172.19 often belong to Docker. |
| "Port 8000 is in use" | Press Enter to use the port it offers, for example 8001. The address of printfarm then ends with that number. |
| "Port 8000 is already used by another program" | Choose another port with `--port`, or stop the other program if you know it can be interrupted. |
| "Docker needs programs that are not on this machine" | The stick was made for another system. Make it again, with `1` (every Linux system) or with the system the text names. |
| "apt did not finish within … minutes" | Another installation or update is running: wait for it, and run the installer again. If the text names a DVD or CD (a line with `cdrom:`), put the disc in, or put `#` in front of that line in `/etc/apt/sources.list`. |
| The system is not supported | The installer names the system it found. 32-bit Raspberry Pi OS cannot be used: install the 64-bit version. |
| The address does not open from another device | Check that the device is on the same network. If the installer said "ufw is on", allow only the port it showed: `sudo ufw allow 8000/tcp` (with your port). |

With line B, `umount` closes the stick, with the installer's log on it, so it can be removed.

The installer writes what it did to `/var/log/printfarm-install.log`, with a copy as `printfarm-install.txt` on the stick.

With `SHA256SUMS` and `SHA256SUMS.sig` from the release page beside it, the installer checks itself against the signed list when it starts. To check that the file is the one printfarm released before you run it, use the manual check with the key from the repository: [update.md](update.md), "Checking a download".

## Good to know

- **A backup to restore:** keep the `.zip` from Settings › Backup on the old printfarm, and restore it in the new one under Settings › Backup.
- **A Mac or a Windows PC:** the install from a stick was tried on a real Mac and on a real Windows PC on 2026-12-20: installed to the end, opened in the browser, and the printers visible on both. The update helper has been tried only against a stand-in for Docker so far.
- What the installer does step by step, and what the stick holds: [usb.md](usb.md).

## Afterwards

- Daily use, where things are, the add-ons, rolling back and removing: [docker.md](docker.md).
- Updates: [update.md](update.md).
- What the installer does, step by step: [usb.md](usb.md).
