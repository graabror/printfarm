"""How this printfarm was installed, and the lines to run on its machine for that way.

The app never runs these lines itself: it has no root and no Docker socket. It shows the line, and a person runs
it on the printfarm machine (docs/design/first-run-and-settings.md, 2c). Every line per way of installing is
in this one file, so a change to an installer changes one place.

The ways:

- ``deb``: the simple way, the .deb package (online line or USB stick). Its service sets PRINTFARM_SUPERVISED=1
  (and so does the image, which is why a container is recognised first).
- ``docker``: Docker set up by the installer from a USB stick or the release files, in /opt/printfarm-docker.
- ``ghcr``: Docker from the one-line Docker installer, in ~/printfarm; compose.ghcr.yaml sets
  PRINTFARM_UPDATE_MODE=pull.
- ``dev``: anything else (a development machine, the simulator).
"""
from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Dict, List, Optional

from app import __version__

DOCKER_DIR = "/opt/printfarm-docker"
REPO = "https://github.com/graabror/printfarm"
RAW = "https://raw.githubusercontent.com/graabror/printfarm/main/packaging/docker"


def track(env: Optional[Dict[str, str]] = None, dockerenv: Path = Path("/.dockerenv")) -> str:
    env = os.environ if env is None else env
    if env.get("PRINTFARM_UPDATE_MODE", "").strip().lower() == "pull":
        return "ghcr"
    # The printfarm image sets PRINTFARM_SUPERVISED=1 as well (packaging/docker/build.py), so the container is
    # tested first (quality review, H1).
    if dockerenv.exists():
        return "docker"
    if env.get("PRINTFARM_SUPERVISED") == "1":
        return "deb"
    return "dev"


def release_tag(version: str = __version__) -> Optional[str]:
    """The GitHub release of a version, as the release is tagged (packaging/usb/build.py, release_tag)."""
    if "~dev" in version:
        return None
    m = re.fullmatch(r"(\d+\.\d+\.\d+)((?:~[A-Za-z]+\.\d+)?)(?:\.\d+)?", version.split("+")[0])
    return f"v{m.group(1)}{m.group(2).replace('~', '-')}" if m else None


def setup_code_lines(way: str) -> List[Dict[str, str]]:
    """Where to get the setup code (app/setup_code.py), for the login page: the line for this machine first,
    then the others, since the person may stand at another machine than the one the app guesses."""
    lines = {
        "deb": {"label": "install.way.deb", "line": "sudo printfarm setup-code"},
        "docker": {"label": "install.way.docker",
                   "line": f"cd {DOCKER_DIR} && sudo docker compose exec printfarm printfarm setup-code"},
        "ghcr": {"label": "install.way.ghcr", "line": "cd ~/printfarm && docker compose exec printfarm printfarm setup-code"},
        "ghcr_win": {"label": "install.way.ghcr_win",
                     "line": "cd $HOME\\printfarm; docker compose exec printfarm printfarm setup-code"},
    }
    order = {"deb": ["deb", "docker", "ghcr", "ghcr_win"], "docker": ["docker", "deb", "ghcr", "ghcr_win"],
             "ghcr": ["ghcr", "ghcr_win", "docker", "deb"]}.get(way, ["deb", "docker", "ghcr", "ghcr_win"])
    return [lines[k] for k in order]


def add_slicing(way: str) -> Dict[str, object]:
    """How to add automatic slicing on this machine: the line to paste when it is online, the steps without
    internet, or why it cannot be added here. The installer modes are `--add slicer` in printfarm-install-linux.sh,
    `--add slicing` in install-docker.sh, and PRINTFARM_ADD=slicing in install-docker.ps1."""
    if way == "docker":
        online = (f"wget -O printfarm-install-linux.sh {REPO}/releases/latest/download/printfarm-install-linux.sh "
                  "&& sudo sh printfarm-install-linux.sh --add slicer")
        return {"online": [online], "online_note": "addons.before_1013", "offline": "addons.offline.stick",
                "offline_line": "sudo sh /media/*/*/printfarm-install-linux.sh --add slicer"}
    if way == "ghcr":
        return {"online": [f"curl -fsSL {RAW}/install-docker.sh | sh -s -- --add slicing"],
                "online_win": ["$env:PRINTFARM_ADD = \"slicing\"", f"irm {RAW}/install-docker.ps1 | iex"],
                "offline": "addons.offline.ghcr"}
    if way == "deb":
        return {"needs_docker": True, "offline": "addons.offline.move"}
    return {"dev": True}


def add_camera(way: str) -> Dict[str, object]:
    """How to add the camera add-on, ffmpeg (docs/features/camera-addon.md): ``--add camera`` in
    printfarm-install-linux.sh, Linux's own package beside the .deb, and by hand with the Docker line from ghcr.io."""
    if way == "docker":
        online = (f"wget -O printfarm-install-linux.sh {REPO}/releases/latest/download/printfarm-install-linux.sh "
                  "&& sudo sh printfarm-install-linux.sh --add camera")
        return {"online": [online], "offline": "addons.camera_offline.stick",
                "offline_line": "sudo sh /media/*/*/printfarm-install-linux.sh --add camera"}
    if way == "deb":
        return {"online": ["sudo apt install ffmpeg"], "offline": "addons.camera_offline.file"}
    if way == "ghcr":
        return {"by_hand": True}
    return {"dev": True}
