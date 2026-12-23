# Update and roll back

What the app does when it is updated, and how to go back. The commands for `.deb` are in [deb.md](deb.md). The commands for Docker are in [docker.md](docker.md). The principle is the same.

## What happens on an update

1. **Backup:** the new version sees that the database has an older schema. Before anything changes, the database and `secret.key` are copied to `<data folder>/backups/pre-upgrade-<time>-s<from>-s<to>/`. The log says "Updating the database from schema X to Y. Backup before the update: …".
2. **Migration:** the database is updated. Each migration is all or nothing. If one fails, it is rolled back, and the app does not start.
3. **Version mark:** the database is marked with the app version.
4. **The backups:** the last five backups from before updates are kept. They are listed under Settings › Backup, with the type "Before update".

Nothing in the setup has to be entered again: printers, racks, users, settings, start rules, jobs and the queue are left untouched. The test suite checks this from every earlier schema version (`tests/test_upgrade.py`).

**Docker, from 1.0.11 or earlier, with the slicer:** the update changes only the app. Move the slicer once by hand, as [docker.md](docker.md) says under "From 1.0.11 or earlier: move the slicer"; until then Strong, Fast and Adjust do not slice.

## If an older version is started against a newer database

The app does not start and changes nothing. The log and the console show:
- which version the database is from
- which backup from before the update fits the older version

## Roll back

1. Stop the app (the service or the container).
2. Find the backup in `backups/pre-upgrade-…`. The message from the older version says which one. The folder name ends with the schema versions, for example `-s21-s22`, and the older version needs the backup with `s21` first.
3. Copy `printfarm.sqlite3` and `secret.key` from the backup to the data folder. Delete `printfarm.sqlite3-wal` and `printfarm.sqlite3-shm` in the data folder if they exist.
4. Install or start the previous version.

What was done after the update (new jobs, changes to the setup) is not in the backup. Export the setup before rolling back if you have changed it since. Import it after the rollback if that version accepts it.

**VPN ranges** set under **Using a VPN?** on Settings › Remote access in 1.0.21 are deleted at the first start of a later version: every private address is the local network now ([configuration.md](configuration.md#login-and-networks)). Going back to 1.0.21 does not bring them back; set them again there if you need them.

## Export and import of the setup

Under Settings › Backup › "Move the setup to another farm", or from the command line on the printfarm machine. With the `.deb`:

```bash
sudo printfarm export-config /var/lib/printfarm/setup.json --with-secrets
```

```bash
sudo systemctl stop printfarm && sudo printfarm import-config /var/lib/printfarm/setup.json; sudo systemctl start printfarm
```

The import on the command line wants the app stopped; on a farm that runs, use Settings › Backup instead. In Docker, export in the folder with `compose.yaml`, with the file in the data folder: `docker compose exec printfarm printfarm export-config /data/setup.json --with-secrets`. In development it is `python -m app.cli export-config …` and `python -m app.cli import-config …`.

**The export** includes:
- printers with address and serial number
- racks
- settings, with the start rules
- users without passwords
- custom texts and error codes
- approved firmware
- power relays

**Chosen printers only:** tick them under Settings › Printers and press "Export chosen", or give their ids on the command line:

```bash
sudo printfarm export-config /var/lib/printfarm/printers.json --with-secrets --printers bambu-1234,prusa-5678
```

That file has the printers with address, serial number and, with a passphrase, access code. It leaves out their place in a rack, whether they are archived, and every other part of the setup. The import is the same; the printers arrive unplaced and connected when they have their code. They are still connected on this farm too until you archive them here. An id on the command line that is not a printer here stops the export, and nothing is written.

Access codes, API keys and relay passwords are only included when you give a passphrase, and then encrypted with it. The farm's notification receiver is included without address and key; each person's own notification settings are left out, and each sets theirs again on the new farm. The file contains the printers' addresses: keep it as connection data, and never in Git.

**Printers and relays already here** (1.0.16): an import that gives one of them another address keeps its stored access code, password or relay password only when the file brings it; otherwise it is removed, so it is never sent to the new address. The check before the import says so, and the log has the old and the new address. A printer's certificate is not in the file: it is learnt again at the first connection.

**A file from before 1.0.16** says nothing about the features that were on by default then (Statistics, Stock, the Feedback button; Texts and the floor map were not features yet). Imported, each feature the file says nothing about gets what that version had, as an updated installation does. Notifications is not a feature (since 2026-12-18): a `feature.notify` in a file is kept but changes nothing. A file from a farm that had it off (`feature.notify` "0", or none in a file from 1.0.16 on) brings its receivers switched off, so an import never starts sending. A file from 1.0.16 on is taken as it is.

**The import:**
- First shows what will be added and changed.
- Then takes a backup (`preimport-…zip`) and merges:
  - New printers and racks are added.
  - What exists is updated. A rack is recognised by the same name, and a printer by the same vendor and address.
  - Nothing is deleted.
- Existing users are not changed. New users get no password: set it under Users.
- New printers without an access code are archived until the code has been entered (Settings › Printers, Edit, then Restore).

## Update from the app (from 0.4.0-beta.1)

New versions are delivered as one signed file, `printfarm-update-<version>-<docker|deb>-<architecture>.tar`. The app only installs files that are signed with the release key (Ed25519), are for the same setup and architecture, and are newer than the running version.

**Installed from ghcr.io** (the lines in [install-docker.md](install-docker.md), `install-docker.sh` and `install-docker.ps1`, and every installation on a Mac or a Windows PC): this section does not apply. The installation has `PRINTFARM_UPDATE_MODE=pull`, Settings › Update shows the commands `docker compose pull` and `docker compose up -d` to run in its folder, takes no update files, and has no helper. Pasting the install line again does the same. See [ghcr.md](ghcr.md). An installation from a USB stick on a Mac or a Windows PC is not held at the stick's version and updates the same way; a stick from before 1.0.27 wrote `PRINTFARM_TAG=<version>` into `.env`, which a newer stick or the line takes out (and says so), and which you delete yourself before a plain `docker compose pull`. Without internet, make a USB stick with the newer version and double-click its install file again: it loads the newer image and keeps `printfarm.env`, `compose.yaml` and the data.

**How the operator updates:**
1. Settings › Update › "Upload and check", or insert a USB stick with the file in the folder `printfarm-update/` and press "Check USB stick". The button is there only when `PRINTFARM_UPDATE_DIRS` names the folders to look in: Docker from files has it (`/usb`); with the `.deb`, remove the `#` in front of `PRINTFARM_UPDATE_DIRS=/media` in `/etc/printfarm/printfarm.env` and restart first ([configuration.md](configuration.md#updates)).
2. The app checks the signature and checksum and shows "What's new".
3. "Install" is blocked while the app is transferring a file to a printer or starting a print, and the page says which printers. Prints that are already running carry on during the restart; the app asks you to confirm when printers are printing, and the queue starts nothing new until the new version runs.
4. The app takes a backup (`backups/preupdate-<time>.zip`) and asks the helper on the server to install. The wall is gone for up to 2 minutes. The five newest of these backups are kept.
5. If the new version does not answer within 2 minutes, the helper puts back the previous version and the backup. The result is shown under "Last update". A message that says Failed, Rolled back or Not needed can be removed with **Close**; it is still in the log.
6. A waiting installation whose version already runs, for example because the same version was installed by hand meanwhile, is removed by the app, which says so. A helper that meets such a request writes "Not needed", not "Failed". A server with a helper from before 1.0.10 gets this by copying the new `printfarm-update` (Docker) over the old one, or with the new .deb.

**Looking for new versions (off by default):** under Settings › Update, "Look for new versions" can be set to Stable or Beta. The app then asks GitHub for the list of releases once a day and shows "Version X is available". "Download" fetches the update file to the server, where it is checked like an uploaded file and waits for "Install". The server needs https access to `api.github.com`, `github.com` and `objects.githubusercontent.com`. Without it, leave the channel Off and use a file or a USB stick. Details: [features/updates.md](../features/updates.md).

**What is tidied after an update:** the app removes update files that are not newer than the version that runs, and keeps the five newest backups from before an update. With Docker, the helper removes printfarm images older than the previous one; the image that runs and the one before it stay, so you can go back by hand. A server that has the helper from before 1.0.1 gets the new one by copying `printfarm-update` from the new Docker folder over the old file (the systemd units are the same).

**The helper** runs outside the app, because the app does not have the rights to replace itself:
- **Docker:** `printfarm-update` is in the folder with `compose.yaml`. It is installed once with `sudo ./printfarm-update install`, which sets up `printfarm-update.path` in systemd. Since 1.0.21 it also brings the slicer along ([docker.md](docker.md), "The slicer after an update"); a server with an older helper gets that by copying the three helper files from the new Docker folder and running the install line again, since `printfarm-update.path` changed. It can also be run by hand with `sudo ./printfarm-update`. USB sticks are read from `/media` on the host (mounted as `/usb` in the container, read-only).
- **.deb:** `printfarm-updater.path` comes with the package and is enabled on install. USB sticks are read from the folders in `PRINTFARM_UPDATE_DIRS` in `/etc/printfarm/printfarm.env`, for example `/media`. The package's file has that line with a `#` in front, so USB sticks are not read until you remove it and restart.
- **A Mac or a Windows PC with Docker Desktop:** see the next section.

The helper first asks the installed version whether the package is in order (`printfarm update-verify --request`). A package that has been changed or is not signed is never installed.

### A Mac or a Windows PC with Docker Desktop (from 1.0.27)

printfarm installed with [install-docker.md](install-docker.md) or from a stick ([install-usb.md](install-usb.md)) is updated the same way: Settings › Update, "Check USB stick" or "Upload and check", then "Install". The file is the same as on Linux with Docker: `printfarm-update-<version>-docker-<architecture>.tar`, from the release page, in the folder `printfarm-update/` on the stick. `arm64` is a Mac with an Apple chip (M1 or newer); `amd64` an Intel Mac or a Windows PC. A file for the other processor is not copied, and the page says which file the computer needs.

**The helper** is set up by the installer, in printfarm's folder (`printfarm` in the home folder). It runs as the user who installed printfarm, while that user is logged in, as Docker Desktop does, and needs no administrator:
- **Mac:** `printfarm-update-desktop`, started by a LaunchAgent (`~/Library/LaunchAgents/printfarm.update.plist`) when the app writes a request, and every 30 seconds. Its messages are in `update-helper.log` in printfarm's folder. Removed with `sh ~/printfarm/printfarm-update-desktop uninstall`.
- **Windows:** `printfarm-update-desktop.ps1`, started hidden from a shortcut in the user's Startup folder ("printfarm update helper"). It looks for a request every 3 seconds. Its messages are in `update-helper.log`. Removed with `powershell -ExecutionPolicy Bypass -File "$HOME\printfarm\printfarm-update-desktop.ps1" -Uninstall`.

An installation from before 1.0.27 has no helper, and Settings › Update shows `docker compose pull` as before. Run the installer of 1.0.27 or newer once (the line in [install-docker.md](install-docker.md), or the file to double-click on a new stick): it installs that version and sets up the helper. The app sees the helper by `data/updates/helper.json`.

**How "Check USB stick" works there:** the container cannot see a USB stick under Docker Desktop. The app writes a request, and the helper copies the update file for this processor from every stick (on a Mac the volumes under `/Volumes`, on Windows every USB or internal drive but the system drive) into `data/updates/usb/`. The app then checks the signature as for an upload and empties that folder; the helper deletes nothing there. At most 4 update files are taken from one check, and none when the disk of printfarm's folder would have less than 2 GiB free afterwards. Folders on the stick that are links are not read. While an update is being installed, the page says so instead of waiting. The page waits up to 3 minutes for the helper. A slicer file on the stick (`slicer/printfarm-slicer-<version>-<architecture>.tar`, as a stick from printfarm-stick has it, or the same name in `printfarm-update/`) is kept in `.update-work/` in printfarm's folder for the slicer switch, and the OrcaSlicer file beside it in `third-party/` waits there too: it goes into `slicer-data/` only when the slicer pinned by the new version is switched to, and that slicer checks it against its lock. The first time, macOS may ask whether the helper may open files on a removable volume: allow it. If the stick is still not found, use "Upload and check" with the same file.

**Install** is as on Linux: the helper asks the app which file was approved, copies it to `.update-work/` where the app cannot write, and checks the copy with a new container from the version that runs, without a network: signature, checksum, setup, processor and version. A file that is not signed with the release key, or is for another processor, is never installed. What is loaded (the image in the package, its version and tag) is read from the checked package; when the app's answer names another tag or image, nothing is installed. The loaded image is named by its ID. Then it names that image `ghcr.io/graabror/printfarm:<version>` and as `ghcr.io/graabror/printfarm:latest`, which `compose.yaml` names, keeps the image that ran as `ghcr.io/graabror/printfarm:previous`, and restarts printfarm. If the new version is not healthy within 2 minutes, `latest` is put back on the image ID that ran before, the database comes back from the backup taken at the approval, and printfarm is started without fetching anything. The page says "rolled back" only when the restore worked and the previous version runs and is healthy again; otherwise it says that going back did not finish. After an update the slicer is switched as on Linux, from the slicer file the stick carried; without one, Settings › Slicing says which file it needs.

**Everything under `data/` can be written by the app**, so the helper trusts nothing there: before each file it writes or deletes there it checks that the folder is the real one inside printfarm's folder and not a link put there, and it never writes through a link. On Windows that check comes right before each step, which leaves a very short moment in between; a fully watertight helper would need its own program, which printfarm does not have.

**Nothing holds the version afterwards**, as after an install from a stick: a later `docker compose pull`, or the install line, brings the newest version. A `PRINTFARM_TAG` line in `.env` (from an older install from a stick, or set by hand) is taken out at the update, since it would keep the old version running; the page says so, and the previous `.env` is kept as `.env.before-update`. The helper removes printfarm images older than the previous version; the one that runs, `previous` and `latest` stay.

**For the developers:** the packages are made with `python3 packaging/release.py bundle dist/<folder>` after the build. For the update channels, attach the `printfarm-update-….tar` files to the GitHub release of the tag `v<version>`, and mark a release candidate or a beta as pre-release. The secret key is in `secrets/release-signing.key` on the development machine, outside Git. Back it up. Without the key, servers can only be updated by hand.

**The first time:** a server running a version from before 0.4.0-beta.1 has neither the update page nor the helper. It is updated by hand once as described above and in [docker.md](docker.md). After that it can be updated from the app.

## Checking a download

Every file on a release page is listed with its SHA-256 checksum in `SHA256SUMS`, and `SHA256SUMS.sig` is the release key's signature over that list (Ed25519, the same key the update files are signed with). The public key is [packaging/printfarm-release-key.pem](../../packaging/printfarm-release-key.pem) in this repository; fetch it from here, not from the release page.

Put the downloaded files, `SHA256SUMS`, `SHA256SUMS.sig` and the key in one folder, and on Linux (OpenSSL 3; on a Mac, the OpenSSL from Homebrew):

```bash
openssl pkeyutl -verify -pubin -inkey printfarm-release-key.pem -rawin -in SHA256SUMS -sigfile SHA256SUMS.sig
```

```bash
sha256sum --ignore-missing -c SHA256SUMS
```

The first says `Signature Verified Successfully`, the second `OK` for each file you have. On a Mac, use `shasum -a 256 --ignore-missing -c SHA256SUMS` for the second.

**Without OpenSSL 3** (a Mac, or Windows): `SHA256SUMS.sshsig` is the same key's signature over the same list, in the format `ssh-keygen` checks (OpenSSH 8.1 or newer, which macOS and Windows 10 and 11 have). Make a file `allowed_signers` with one line, `printfarm ` followed by the line `python3 packaging/release.py public-ssh` prints (or the key as `ssh-ed25519 AAAA…`), and run:

```bash
ssh-keygen -Y verify -f allowed_signers -I printfarm -n printfarm-release -s SHA256SUMS.sshsig < SHA256SUMS
```

It says `Good "printfarm-release" signature for printfarm`.

**The installers also compare themselves** with `SHA256SUMS` and `SHA256SUMS.sig` when they lie beside `printfarm-install-linux.sh` or `printfarm-deb-installer.sh`, for example on the USB stick: it checks the signature with OpenSSL 3 and itself against the list, and stops before anything is changed if either does not match. That catches a wrong or damaged download, or a list for another version. It cannot prove that the file is printfarm's, since the key and the check are inside the file being checked: only the manual check above, with the key from the repository, does that. Without the two files, or without OpenSSL 3 on the machine, the installer says so in one line and goes on. `printfarm-deb-installer.sh` always checks its own payload against the checksums inside it, and `printfarm-install-linux.sh` checks printfarm's files against the release's `SHA256SUMS`: the folder's own list on a USB stick, and the signed list when it fetches them from the release.

For whoever makes the release: `python3 packaging/release.py sign-sums upload/SHA256SUMS` writes `SHA256SUMS.sig` and `SHA256SUMS.sshsig` with the release key, and `python3 packaging/release.py verify-sums upload/SHA256SUMS` checks the signature and every file it lists.
