# The installer: a Docker way, and a stick built on another machine (design 2026-12-06)

Asked for by the operator on 2026-12-06 and built the same week, except the move from the `.deb` to Docker (I5). This page keeps the decisions and the reasons. How the installer works now: [usb.md](../operations/usb.md). Docker by hand: [docker.md](../operations/docker.md). The build log is in Git history.

## Decided with the operator

1. The installer offers **both ways**: simple (the `.deb`) or with Docker.
2. **Scenario A:** the server is online for a while and fetches what it needs itself.
3. **Scenario B:** the stick is built on another machine that is online, and carried to a server without a network.
4. **Systems in scenario B:** Ubuntu 24.04 and 26.04, Debian 12 and 13, Raspberry Pi OS 64-bit.
5. **The build tool** runs on Windows, macOS and Linux.
6. **The stick holds what is chosen.** The tool asks what the target is. **"Everything" is a choice** for someone who does not know what the target is: every system and both architectures.
7. **Login is asked at installation.** The default is only from outside (`remote`), and the first user is made there.
8. **The slicer service:** the installer asks, with OrcaSlicer inside the image, or the smaller image that fetches it.
9. **The full OrcaSlicer in the browser** is a choice in the Docker way only, fetched from its source, and follows the app's login.

## What the installer asks

In this order. Enter takes the default. Everything is shown again before anything is changed, and `--check` runs the checks and the questions without changing anything.

| # | Question | Choices | Default |
|---|---|---|---|
| 1 | How to install | Simple (no Docker) · With Docker | Simple |
| 2 | Who must log in | Nobody · Only from outside · Everyone | Only from outside |
| 3 | The first user (when 2 is not "Nobody") | User name and password, typed twice | – |
| 4 | Automatic slicing (Docker way) | No · Yes, complete · Yes, fetched from its source | No |
| 5 | The full OrcaSlicer in the browser (Docker way) | No · Yes | No |

- Questions 4 and 5 show only what the stick holds or the network can give. A choice that cannot be met is shown as not available, with the reason.
- On a Raspberry Pi, question 5 adds that it can be slow.
- An update of an existing installation asks nothing. It keeps what is there.
- A machine that has printfarm as the `.deb` can be moved to Docker by the installer ("Moving from the `.deb` to Docker" below). The other direction is done by hand.

## The Docker way on the server

1. **Checks first,** as today: system, 64-bit, space, the port, and that no printer has a start in progress on an update.
2. **Docker:** if Docker Engine with Compose v2 is there already, it is used as it is and not changed. Otherwise it is installed (below).
3. **Images:** ours are loaded from the tar files and checked against the checksums. Third-party images are loaded from the stick (scenario B) or pulled (scenario A).
4. **Files:** `/opt/printfarm-docker/` gets `compose.yaml`, `printfarm.env` and `.env` with the chosen profiles. Data folders are made and owned by uid 10001.
5. **Start:** `docker compose up -d`, then the wait for `/healthz` and the address, as today.
6. **Updates** then come the usual way for Docker: the signed package under Settings › Update.

### Installing Docker

Read from Docker's documentation on 2026-12-06. Nothing of this is tried by us.

| | Docker's packages for the system (`.deb`) | Docker's static binaries |
|---|---|---|
| What | Five packages per system and architecture: `containerd.io`, `docker-ce`, `docker-ce-cli`, `docker-buildx-plugin`, `docker-compose-plugin` | One archive per architecture (about 75 MB for amd64 and 67 MB for arm64 in version 29.10.1), and the Compose plugin as its own file |
| Systems | Ubuntu 24.04 and 26.04, Debian 12 and 13 are listed. Raspberry Pi OS 64-bit uses the Debian arm64 packages | Any 64-bit Linux |
| Service | Comes with the packages | We write the systemd units ourselves |
| What Docker says | The normal way | "We do not recommend installing Docker using binaries in production environments as they don't have automatic security updates" |
| Without a network | Their dependencies from the system (for example `iptables`) must already be there. The page does not list them | Needs `iptables`, `xz` and `ps` on the machine |

**Proposed:**

- **Scenario A:** add Docker's package source and install with `apt`. The machine then gets security updates for Docker the same way as for the rest of the system, whenever it is online.
- **Scenario B:** Docker's `.deb` packages for the chosen system, from the stick. Before anything is installed, the installer checks that every dependency is already on the machine. If one is missing, it stops, names it and changes nothing.
- **Static binaries are not used.** They would make "everything" two files instead of eight sets, but Docker advises against them in production, and we would own the service setup.

"Everything" in scenario B is then eight sets of packages (four systems, two architectures) and our images for both architectures.

**Licence:** Docker Engine, Compose and containerd are Apache-2.0 (the label on their GitHub pages; the licence files were not opened). In scenario B the user's own machine fetches the packages from Docker, as with OrcaSlicer, so we still distribute nothing of theirs.

## The build tool (scenario B)

Run on a machine that is online. It asks, fetches, checks and writes a folder that is copied to the stick.

It asks:

1. **The target's system:** Ubuntu 24.04 · Ubuntu 26.04 · Debian 12 · Debian 13 · Raspberry Pi OS 64-bit · **I do not know: take everything**.
2. **The target's processor**, when the system does not settle it: ordinary PC (amd64) · Raspberry Pi or other ARM (arm64) · **I do not know: both**.
3. **What to bring:** Docker itself · automatic slicing (complete, or fetched from its source) · the full OrcaSlicer in the browser.

Then it shows the size of what was chosen before it fetches anything, and the free space where it writes.

What it fetches, and from where:

| Part | From | How |
|---|---|---|
| Our installer, images, Compose file and checksums | Our release | A plain download |
| Docker's packages | `download.docker.com` | A plain download per file |
| OrcaSlicer for the smaller slicer image | OrcaSlicer's releases | A plain download |
| The full OrcaSlicer in the browser | `lscr.io` | From an image registry: not a plain download |

Only the last one needs more than downloading files. The tool must speak to the registry itself: get a token, read the list of images, pick the one for the architecture, fetch each layer, check each against its digest, and write a file the server can load. The steps are in the registry's specification. Both points that were not verified are settled by the try-out I3a ("The registry try-out" below).

**What the tool is written in** is the hardest choice, because it must run on three systems without anything installed first:

| | Two scripts: PowerShell for Windows, shell for macOS and Linux | One program built from Python for each system |
|---|---|---|
| Needs on the machine | Nothing: PowerShell and `curl` come with the systems | Nothing |
| The user does | Pastes one line in PowerShell or Terminal | Downloads and opens a program |
| The catch | The logic is written twice and must be kept the same. Reading the registry's answers in plain shell on macOS is awkward | Windows and macOS warn about, or block, programs that are not signed. Signing needs developer accounts with Microsoft and Apple, and a build for three systems |

**Proposed:** two scripts. It matches today's "type one line", and nothing has to be signed. The registry part was tried first in both (I3a): the shell version works on macOS with only what the system comes with.

**Checks:** our files against our signed checksums, as today. Registry layers against their digests. Docker's packages against the checksums in Docker's own signed package list.

### The stick

```
printfarm-installer.sh        as today, now with the questions
Printfarm-guide.pdf
SHA256SUMS
images/                       ours, per architecture
docker/<system>/<arch>/       Docker's packages
third-party/                  OrcaSlicer, with a file that says where each came from and when
```

The installer needs no build tool to have been used: with only `printfarm-installer.sh` on the stick it works as today, and offers the Docker way only if Docker is on the machine or the network is there.

## Login at installation

- The installer writes `PRINTFARM_REQUIRE_LOGIN` and makes the first administrator with the existing command (`printfarm create-admin`), in both ways.
- With "Nobody", it says once what that means: every device on the network is an administrator and can change everything. That is right for a closed printer network, and wrong for an open one.
- The mode can still be changed in `printfarm.env`. Changing it from Settings › Remote access is a separate, later step: it must not be possible to lock oneself out.

## Steps

| Step | What | Size |
|---|---|---|
| I1 | The login question and the first user, in today's installer. **Built 2026-12-06** | S |
| I2 | The Docker way, scenario A: questions 1, 4 and 5, Docker from its package source, images, Compose, start. **Built 2026-12-06** for a new machine, with the Docker delivery folder next to the installer. Question 4 offers the complete slicer image only, and question 5 is shown as not available yet. Described in [usb.md](../operations/usb.md) | L |
| I3a | Try-out: fetch an image from a registry without Docker in PowerShell and in shell, and load it on a server. **Done 2026-12-06**. Not run on Windows | S |
| I3b | The build tool with our files and Docker's packages, and the installer reading them from the stick. **Built 2026-12-06**: `printfarm-stick.sh` and `printfarm-stick.ps1`. Not run on Windows, and tried on Ubuntu 24.04 arm64 only | L |
| I3c | The full OrcaSlicer in the build tool. **Built 2026-12-06**. The installer turns it on behind the gate since B4 (2026-12-07, [orca-gui.md](orca-gui.md)) | M |
| I4 | The guide: the two ways and the two scenarios, with pictures. **Written 2026-12-07**: the page "Simple, or with Docker?" in `packaging/usb/guide.html`, with a picture of the stick. Not read by a first-time user yet | M |
| I5 | Moving a `.deb` installation to Docker from the installer. **Built 2026-12-07**, tried in a container only. Described in [usb.md](../operations/usb.md), "Moving an installation to Docker" | M |
| I6 | Ubuntu 26.04 in the simple way: try the `.deb` in a container, then add it to the list. **Done 2026-12-06**: it works unchanged | S |

Then B1 and B2 from [orca-gui.md](orca-gui.md): the OrcaSlicer profile with the gate, and the exchange folder. The installer's question about the full OrcaSlicer was to wait until B1 existed. B1–B4 were built 2026-12-07, and the question is there now.

## Decided with the operator, second round 2026-12-06

1. **Docker in scenario B:** Docker's packages for the system, with the dependency check. No static binaries.
2. **The build tool:** two scripts, PowerShell for Windows and shell for macOS and Linux.
3. **Our own files:** the person downloads our installer by hand first, as today. The tool finds it and fetches only the rest.
4. **Moving from the `.deb` to Docker is done by the installer,** not by hand (below).
5. **Ubuntu 26.04** is added to the simple way too, after the `.deb` is tried there.

## Moving from the `.deb` to Docker

The operator wants the installer to do this. It is the step with the most to lose, because it runs on a machine in operation, so it is built last and never deletes anything.

1. **Asked for, never assumed:** the installer finds the `.deb` installation and offers "Move this installation to Docker". An ordinary update never moves anything.
2. **Waits** until no printer has a transfer or start from the app in progress, as an update does. Prints in progress go on at the printers.
3. **Backup:** a full backup with `printfarm backup`, checked that it can be read, and copied next to the installer on the stick as well.
4. **Docker side prepared first:** Docker, the images and the files, all in place before the old service is touched. If any of it fails, nothing has changed.
5. **Switch:** the old service is stopped and disabled, not removed. The data is restored into the Docker installation from the backup, with the same key, port and `printfarm.env` choices.
6. **Proof:** the wait for `/healthz`, and a check that the number of printers and jobs is the same as before.
7. **Back out:** if step 5 or 6 fails, the Docker installation is stopped and the old service is started again, and the installer says what went wrong. The old package and its data stay on the machine until the operator removes them with a command the installer prints.

Built 2026-12-07 as described in [usb.md](../operations/usb.md). Two things differ from the list above. The backup is taken after the old service is stopped, not before the Docker side is prepared, so that nothing printfarm writes in between is lost. And the data is copied, not shared: the old data folder is the untouched copy to go back to.

## One installer per platform (operator 2026-12-11)

The second design: one file per platform, Docker only. Linux is built first; Mac and Windows follow on their own
branches. The `.deb` keeps a separate installer.

| | Before | Now (Linux) |
|---|---|---|
| Files | `printfarm-installer.sh` (`.deb` or Docker, both `.deb` inside), `install-docker.sh`, the stick tool | `printfarm-install-linux.sh` (Docker, the stick tool inside); `printfarm-deb-installer.sh` (the `.deb` only) |
| First question | Simple or with Docker | 1) Install on this machine, 2) Make an installer USB stick |
| Before the questions | Nothing | A scan of the machine on one screen: system, processor, memory, free disk, Docker, printfarm, port, files |
| Add-ons | Slicing as the way; the full OrcaSlicer only from a stick | One at a time: automatic slicing (yes where it fits), the full OrcaSlicer (no). The camera add-on comes later |
| printfarm's files | The folder beside the file | The folder beside the file, or the release of the installer's own version, fetched after the yes |
| Login | Asked; the administrator made in Terminal | Not asked: only from outside the local network (`remote`); the first administrator is made in the browser |
| No keyboard | The default way | Looks only, like `--check`; `--yes` installs with the defaults and fetches what they need |
| A `.deb` installation | Enter updates it; 2 moves it | Enter leaves it as it is; 2 moves it |

The decisions (S1–S11, in Norwegian with the operator): the installer is small and fetches its own version only after
a yes (S1); the `.deb` way is today's installer trimmed (S2); a `.deb` installation is offered the move and Enter
leaves it (S3); updates stay with the small helper that runs `docker pull` and `up -d` (S4); Docker Desktop is not on
the stick, as its terms do not allow it to be passed on (S5); the first account is made in the browser and login is
"only from outside" by default on every platform (S6); a machine that is too small is warned about and nothing is
changed (S7); Windows keeps the data in a Docker volume (S8); the old file names stay for one release (S9); no code
signing for now (S10); the order is Linux, Mac, Windows (S11).

**Status 2026-12-22.** The table and the decisions above are the plan of 2026-12-11; some of it changed later. The
Mac and Windows installers were built in 1.0.22–1.0.26, and a stick install has been run on a real Mac and a real
Windows PC. Login is two questions, from outside and on the local network, with Login required by default under
Docker Desktop (1.0.22). The installers offer the camera add-on, also under Docker Desktop (1.0.22). Docker Desktop's
own installer can go on a stick for one Mac or Windows PC when asked (default no); the stick for any computer has none
(1.0.25). `printfarm-installer.sh` is kept, not dropped after one release. The steps as they are now:
[install-usb.md](../operations/install-usb.md) and [install-linux.md](../operations/install-linux.md).

The stick keeps the layout the stick tool writes (`printfarm-docker-<version>/`, `docker/`, `slicer/`,
`third-party/`), so that the checks the installer already makes on it are reused. The stick tool asks which
machines the stick is for (all by default), and then for the add-ons.

**The questions (operator 2026-12-16).** One question for the add-ons, in the installer and in the stick maker: the
recommended choices, or one at a time. A yes or no is always `y` or `n`, and numbers only choose between things. A
taken port gives the next free one as a choice; with nobody to ask, it stops, as an address is never changed unseen.

## Still open

1. **The size** of the stick, and of "everything": Docker's packages are about 70 MB per system and processor (85 MB for Debian with the system's packages and list), and 650 MB for everything (measured in I3b). Our images come on top.
2. **The PowerShell script on Windows.** I3a ran it in PowerShell 7 on Linux only. Windows PowerShell 5.1 and the `tar` that comes with Windows are tried on a Windows PC before I3c is called done.
3. **The size of the full OrcaSlicer** on a stick with "everything": about 1.3 GB per architecture as fetched, and 3.7 GB on the server's disk when loaded (arm64).

