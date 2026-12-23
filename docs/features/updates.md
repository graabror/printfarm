# Updates

How the app updates itself with signed packages. Operator commands, backup before migration and rollback: [operations/update.md](../operations/update.md). The network add-ons that are not built are in [roadmap.md](../roadmap.md).

## Ground rules

- **Nothing requires a network.** The app works fully without one, and asks nothing outside the house until an administrator chooses an update channel.
- **Only signed packages are installed.** Each release has `release.json` and an Ed25519 signature `release.sig`. The public key is in `app/update_key.py`. The private key is outside Git. A package with a wrong or missing signature is rejected with a clear message, wherever it comes from.
- **Never a downgrade by accident.** Only newer versions for the same setup (Docker or .deb) and architecture are offered.
- **Never in the middle of a start.** "Install" is blocked while the app is busy with a transfer or a start on any printer, and the operator sees which. Prints already running continue on the printers during the restart. The USB installer (`packaging/usb`) likewise waits until `/healthz` reports no starts in progress.
- **No telemetry.** The app sends nothing about the farm out. With an update channel on, the request for the list of versions carries the app's version in `User-Agent` and nothing else.

## The package

One file, `printfarm-update-<version>-<setup>-<architecture>.tar`, with `release.json` (version, image tag, setup, architecture, changelog and sha256 per file), `release.sig`, and the Docker image or the `.deb`. Built and signed by `packaging/release.py`.

## Sources

1. **Upload from a PC** under Settings › Update.
2. **USB stick:** the app looks for `printfarm-update/` on mounted sticks (`PRINTFARM_UPDATE_DIRS`) and shows "New version on USB stick". Under Docker Desktop (a Mac or a Windows PC) the container sees no stick: the helper on the computer copies the file for this processor into `updates/usb/` when asked (`updates/approved/usb.json`, answered in `updates/usb/done.json`), and the app checks it the same way.
3. **Docker pull** from the image on ghcr.io ([operations/ghcr.md](../operations/ghcr.md)).
4. **Update channel** (off by default), described below.

## Update channels

Settings › Update › "Look for new versions" has three choices (`app/release_feed.py`):

| Channel | What the app does |
|---|---|
| **Off** (default) | Never contacts the internet. New versions come by file or USB stick |
| **Stable** | Asks for the list of releases once a day and on "Check now". Shows finished versions only |
| **Beta** | The same, and also release candidates and betas: a tag with `-`, or a release marked pre-release |

- The list is the GitHub Releases of the project, read without an account or a token. `PRINTFARM_UPDATE_FEED` points the app at another list in the same format, for example a mirror inside the house.
- When a newer version exists the page says "Version X is available" with a link to the release page. Nothing more happens by itself.
- **Download** fetches the update file for this setup and architecture (the release asset named `printfarm-update-…-<setup>-<architecture>.tar`) into the update store. The file is treated exactly like an uploaded one: the signature and the checksums are checked, a file that fails is deleted, and the administrator presses "Install" as before. The download is over https only, never larger than the list said, and never larger than an update can be.
- A release without a file for this setup shows the link only. An installation pulled from ghcr.io gets the notice and the `docker compose pull` command.
- No network, or an answer that is not a list: the page says so, and everything else works as before. Turning the channel off forgets what the last check found.

## Old update files

An update file that is not newer than the running version can never be installed. The app removes those by itself when it starts, so the store holds no more than the files that are still of use, and "Remove old versions" under "Ready to install" does the same at once. A file that is waiting to be installed is never removed. In development nothing is removed automatically.

The backups taken before an update (`preupdate-…zip`) are kept five back. With Docker, the helper removes printfarm images older than the previous one after an update that took; the image that runs and the one before it stay.

## Install

- The operator presses "Install". The app takes a backup of the database and the key and writes `updates/approved/request.json`.
- The app runs without root and cannot replace itself. A helper does it, and checks the package again with `printfarm update-verify`:
  - **.deb:** `printfarm-updater.service` (root), started by a `.path` unit, runs `apt install ./package.deb`.
  - **Docker:** `printfarm-update` on the host runs `docker load`, sets the new tag in `compose.yaml` and runs `docker compose up -d`. The app has no access to the Docker socket.
  - **Docker Desktop on a Mac or a Windows PC** (from 1.0.27, operator 2026-12-22): `printfarm-update-desktop` (a LaunchAgent) or `printfarm-update-desktop.ps1` (a shortcut in the Startup folder), set up by the installers, runs as the user. It does the same as `printfarm-update`, but names the image `ghcr.io/graabror/printfarm:<tag>` and `:latest` (the one before stays as `:previous`, and `:latest` goes back to it on a rollback), and takes a `PRINTFARM_TAG` out of `.env`, so nothing holds the version (as after an install from a stick). An installation from ghcr.io (`PRINTFARM_UPDATE_MODE=pull`) takes packages only while the helper has said it is there (`updates/helper.json`, `"desktop": 1`); without it, nothing changes.
- A request whose version, or a newer one, already runs is old: for example one made before the helper was installed, after which the same version was installed by hand. The app removes it by itself when it starts and when the Update page opens, and says so; it is kept while the helper is installing it. If the helper meets one first, `update-verify --request` answers with code 4, and the helper writes "Not needed" instead of "Failed" (2026-12-08).
- After the restart the helper checks `/healthz`. If the app does not answer within 2 minutes, the previous version and the backup are put back, and the app shows what happened.

## Verified

- Simulated: signature, version and setup checks, staging from upload and USB, the approval flow. Update channels: against a stand-in for the release list in the tests (`tests/test_release_feed.py`). Not yet tried against the release list on GitHub.
- Verified on the Ubuntu VM (2026-11-26): beta.1 → beta.2 by the helper, and beta.2 → beta.3 with "Install" in the app while 44 printers were printing (`ok` in about 40 s).
- Verified on the Ubuntu VM (2026-12-07): `1.0.0-rc.1` → `1.0.0` with the signed update file from the public release and "Install" in the app (`ok` in about 40 s).
- Found on the Ubuntu VM (2026-12-07): the helper from 1.0.0 and 1.0.1 could not check a package where the app's service has a fixed network address. Corrected in 1.0.2: the check runs in a container of its own without a network.
- Simulated (2026-12-08): an old request is removed by the app, the Docker helper writes "Not needed" for a package that is not newer, and "Close" removes a finished message. Not yet tried on a server.
- Open: rollback with a package that fails on purpose ([roadmap.md](../roadmap.md)).
