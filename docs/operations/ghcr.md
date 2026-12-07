# Docker image on ghcr.io

The image can be fetched like other Docker apps, with `docker compose pull && docker compose up -d`, from GitHub Container Registry (`ghcr.io`). The images are public: no account and no login are needed to fetch them. Once the image has been fetched, the app runs without the network, exactly as from a file.

Both ways exist side by side:

| | From a file ([docker.md](docker.md)) | From ghcr.io (this page) |
|---|---|---|
| Compose file | `compose.yaml` | `compose.ghcr.yaml` |
| Fetching | `docker load -i …` | `docker compose pull` |
| Update | signed package under Settings › Update | `docker compose pull && docker compose up -d` |
| Network | never | only when the image is fetched |

## One-time setup for the person who publishes: tool and token

1. **crane** is in `tools/bin/crane` (kept outside Git). If it is missing, download `go-containerregistry_Darwin_arm64.tar.gz` from [Google's releases](https://github.com/google/go-containerregistry/releases), check it against `checksums.txt` and put `crane` in `tools/bin/`.
2. **Token:** GitHub › Settings › Developer settings › Personal access tokens › Tokens (classic) › Generate new token. Tick `write:packages` (also gives `read:packages`). A short lifetime is fine.
3. **Log in** (stored in `~/.docker/config.json`, not in the project):

   ```bash
   tools/bin/crane auth login ghcr.io -u <github-user> --password-stdin
   ```

   Paste the token and press Ctrl-D.

## Publish a build

1. Build as usual from a committed tree:

   ```bash
   python packaging/docker/build.py --arch amd64
   ```

2. See what will be uploaded:

   ```bash
   python scripts/publish_ghcr.py --dry-run
   ```

3. Upload. The script takes the newest build in `dist/`, uploads the images with a version tag and moves `latest`:

   ```bash
   python scripts/publish_ghcr.py
   ```

   With `--no-latest`, `latest` stays where it is. A build with uncommitted changes (its tag ends in `-dirty`) never gets `latest`.

The first time: a new package starts private. Open it under github.com › your profile › Packages › Package settings, check that it is linked to the repository `printfarm`, and change the visibility to **Public**. This is done once per package (`printfarm` and `printfarm-slicer`).

## Set up a machine that fetches the image

**The short way is one line: [install-docker.md](install-docker.md).** It does the steps below. By hand:

Needs Docker Engine with Docker Compose 2.24 or newer (`docker compose version`). Older versions do not understand the optional `env_file` in the compose file.

1. Nothing to log in to: the images are public.
2. Make a folder with `compose.ghcr.yaml` (it is in every build folder and in `packaging/docker/`), preferably renamed to `compose.yaml`. `printfarm.env` is optional and is in the same place.
3. Give the data folder the right owner and start:

   ```bash
   mkdir -p data && sudo chown 10001:10001 data
   ```

   ```bash
   docker compose pull && docker compose up -d
   ```

The app answers on port 8000. The update page shows that this installation is updated with `docker compose pull` (`PRINTFARM_UPDATE_MODE=pull` in the compose file), and it does not accept packages. The app backs up the database before changing it at start-up, as with an update from a package.

**A specific version** instead of the newest: set `PRINTFARM_TAG=<version>` in `.env` next to the compose file. The versions are listed on the package's page on GitHub.

**The update helper** (`printfarm-update` with systemd) is not used here. It is for packages.

## The slicer

`compose.ghcr.yaml` has the slicer as an optional profile (`--profile slicer`). The image on ghcr.io is a smaller edition of the slicer image: it has the service, the profiles and the system libraries, but not OrcaSlicer itself (about 240 MB smaller). The full slicer image, with OrcaSlicer, is still delivered as a file ([docker.md](docker.md)).

The first time the slicer starts, it fetches OrcaSlicer from OrcaSlicer's own releases on GitHub. The file is checked against the size and checksum in `slicer.lock` and unpacked into `./slicer-data/orcaslicer-app/<version>`. After that, slicing works without the network, also after a restart and `docker compose pull` with the same OrcaSlicer version. While OrcaSlicer is being fetched, Settings › Slicing shows how far the download has come, and the slice jobs wait.

**Without the network:** download the AppImage file named in `slicer.lock` (for amd64 `OrcaSlicer_Linux_AppImage_Ubuntu2404_V2.5.2.AppImage`) on another machine and put it in `./slicer-data/` before the slicer is started. It is used if the checksum matches. If the slicer was started first and could not fetch the file, put the file there and restart the slicer (`docker compose restart slicer`): it looks for the file only when it starts.

**Tried on the Ubuntu VM (amd64) on 2026-12-06,** with the image `printfarm-slicer-ghcr-0.4.0-beta.10.237-g43f58a3-amd64.tar` (227 MB, against 458 MB for the full image), in its own folder without touching the slicer in operation. The VM has no route to GitHub: the download timed out after about 45 s, and the service kept answering and said why. With the AppImage put in the data folder by hand and a restart, OrcaSlicer 2.5.2 was checked and unpacked, and the slicer was healthy within 15 s. Sliced: a P1S 0.4 PETG cube (`.gcode.3mf` with `plate_1.gcode`) and a CORE One 0.4 PETG cube (`.gcode`). A model too large for the P1S failed as it should (`not_inside`) and left the project for "Open in OrcaSlicer", with the chosen profiles and plate. Not tried: the download from GitHub with the network, and arm64.

Set `PRINTFARM_SLICER_URL=http://slicer:8091` and the same `PRINTFARM_SLICER_KEY` in `printfarm.env`, and start with:

```bash
docker compose --profile slicer pull && docker compose --profile slicer up -d
```
