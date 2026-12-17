"""The slicer after an update (docs/operations/docker.md, "The slicer after an update"; operator 2026-12-11).

The slicer has its own version (packaging/docker/slicer.version), which the build puts into the app's image as
``/opt/printfarm/slicer.version``. This module compares it with what the slicer reports, and keeps the files the
update helper on the host reads and writes for the slicer:

- ``updates/staged/printfarm-slicer-<version>-<arch>.tar``: a slicer image uploaded with the app (``docker save``).
  Checked here against the pin before it is kept; the helper checks it again from the new app image and once more
  after ``docker load``. When it lies there, an app update switches the slicer by itself.
- ``updates/approved/slicer.json``: an administrator pressed "Update the slicer" (may pull from ghcr.io) or "Go
  back" (to the slicer from before the last switch, already on the machine).
- ``updates/slicer-hold``: while the helper waits to switch, new slice jobs stay in the queue. A hold older than
  ``HOLD_MAX_S`` is ignored, so a helper that stopped half way never holds the queue for good.
- ``updates/slicer-status.json``: the helper's last word on the slicer.
- ``updates/helper.json``: written by a helper that switches the slicer (``{"slicer": 1}``); without it, an older
  helper runs, and the app does not promise a switch.

Nothing here fetches anything: only the helper on the host pulls, and only on an administrator's request.
"""
from __future__ import annotations

import json
import os
import re
import tarfile
import time
from pathlib import Path
from typing import Any, Dict, Optional

from app.i18n import Msg

IMAGE = "ghcr.io/graabror/printfarm-slicer"
TAR = re.compile(r"^printfarm-slicer-([0-9][A-Za-z0-9.+~-]{0,40})-(amd64|arm64)\.tar$")
DIGEST = re.compile(r"^sha256:([0-9a-f]{64})$")
HOLD_MAX_S = 40 * 60  # the helper waits at most 15 min for slicing to finish and 15 min for the new slicer
ACTIONS = ("update", "back")
MAX_TAR = 2 << 30
_ROOT = Path(__file__).resolve().parents[1]


class SlicerTarError(Exception):
    def __init__(self, msg: Msg) -> None:
        super().__init__(msg.key)
        self.msg = msg


def pin(root: Path = _ROOT) -> Optional[Dict[str, Any]]:
    """The slicer this printfarm belongs with: ``{"version", "images": {arch: "sha256:…"}}``, from the image
    (``/opt/printfarm/slicer.version``) or, in development, from packaging/docker/slicer.version."""
    for p in (root / "slicer.version", root / "packaging" / "docker" / "slicer.version"):
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if isinstance(d, dict) and isinstance(d.get("version"), str):
            images = d.get("images") if isinstance(d.get("images"), dict) else {}
            return {"version": d["version"], "images": {a: v for a, v in images.items()
                                                        if isinstance(v, str) and DIGEST.match(v)}}
    return None


def compare(running: Optional[str], want: Optional[Dict[str, Any]]) -> str:
    """``same``, ``older`` (the slicer in use is older than the one this printfarm belongs with), ``newer`` or
    ``unknown``."""
    if not running or not want:
        return "unknown"
    from app.updates import version_cmp
    c = version_cmp(running, want["version"])
    return "same" if c == 0 else "older" if c < 0 else "newer"


def check_tar(path: Path, version: str, image_id: str) -> None:
    """Is this ``docker save`` file the pinned slicer and nothing else? One image, whose config is ``image_id``,
    tagged as the slicer of ``version`` or not at all. Anything else is refused, so that loading it can never
    put another name (such as the app's own image) on other content. Raises ``SlicerTarError``."""
    m = DIGEST.match(image_id or "")
    if not m:
        raise SlicerTarError(Msg("slicer.up.err.no_pin"))
    want_hex, want_tag = m.group(1), f"{IMAGE}:{version}"
    try:
        if Path(path).stat().st_size > MAX_TAR:
            raise SlicerTarError(Msg("slicer.up.err.format"))
        t = tarfile.open(path, "r:")
    except (OSError, tarfile.TarError):
        raise SlicerTarError(Msg("slicer.up.err.format")) from None
    with t:
        members: Dict[str, tarfile.TarInfo] = {}
        for x in t.getmembers():
            name = x.name[2:] if x.name.startswith("./") else x.name
            if name.startswith("/") or ".." in name.split("/") or not (x.isfile() or x.isdir()):
                raise SlicerTarError(Msg("slicer.up.err.format"))
            members[name] = x

        def read(name: str) -> Any:
            if name not in members or not members[name].isfile() or members[name].size > 1 << 20:
                raise SlicerTarError(Msg("slicer.up.err.format"))
            try:
                return json.loads(t.extractfile(members[name]).read())  # type: ignore[union-attr]
            except ValueError:
                raise SlicerTarError(Msg("slicer.up.err.format")) from None

        manifest = read("manifest.json")
        if not isinstance(manifest, list) or len(manifest) != 1 or not isinstance(manifest[0], dict):
            raise SlicerTarError(Msg("slicer.up.err.format"))
        config = str(manifest[0].get("Config") or "")
        if config not in (f"{want_hex}.json", f"blobs/sha256/{want_hex}"):
            raise SlicerTarError(Msg("slicer.up.err.not_pinned", version=version))
        tags = manifest[0].get("RepoTags") or []
        if not isinstance(tags, list) or any(tag != want_tag for tag in tags):
            raise SlicerTarError(Msg("slicer.up.err.not_pinned", version=version))
        if "index.json" in members:  # the OCI layout of newer Docker: its names must be the slicer's too
            index = read("index.json")
            entries = index.get("manifests") if isinstance(index, dict) else None
            if not isinstance(entries, list) or len(entries) != 1 or not isinstance(entries[0], dict):
                raise SlicerTarError(Msg("slicer.up.err.format"))
            notes = entries[0].get("annotations") or {}
            if not isinstance(notes, dict):
                raise SlicerTarError(Msg("slicer.up.err.format"))
            if notes.get("io.containerd.image.name", want_tag) != want_tag or \
                    notes.get("org.opencontainers.image.ref.name", version) != version:
                raise SlicerTarError(Msg("slicer.up.err.not_pinned", version=version))


def _write(path: Path, data: Dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".part")
    tmp.unlink(missing_ok=True)
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    os.replace(tmp, path)


def _read(path: Path) -> Optional[Dict[str, Any]]:
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else None
    except (OSError, ValueError):
        return None


class SlicerStore:
    """The slicer's files under ``data/updates`` (see the module text)."""

    def __init__(self, updates_root: Path) -> None:
        self.root = Path(updates_root)
        self.staged = self.root / "staged"
        self.req = self.root / "approved" / "slicer.json"
        self.hold_file = self.root / "slicer-hold"
        self.status_file = self.root / "slicer-status.json"
        self.helper_file = self.root / "helper.json"  # written by the update helper from 1.0.21

    def helper_can(self) -> bool:
        """Has the update helper on the host said that it switches the slicer?"""
        d = _read(self.helper_file) or {}
        return isinstance(d.get("slicer"), int) and d["slicer"] >= 1

    def add(self, src: Path, arch: str, want: Optional[Dict[str, Any]]) -> Dict[str, str]:
        """Checks an uploaded slicer file against the pin and keeps it in ``staged`` (only the newest one)."""
        image_id = ((want or {}).get("images") or {}).get(arch, "")
        if not want or not image_id:
            raise SlicerTarError(Msg("slicer.up.err.no_pin"))
        check_tar(src, want["version"], image_id)
        name = f"printfarm-slicer-{want['version']}-{arch}.tar"
        if not TAR.match(name):
            raise SlicerTarError(Msg("slicer.up.err.format"))
        self.staged.mkdir(parents=True, exist_ok=True)
        for old in self.staged.glob("printfarm-slicer-*.tar"):
            if old.name != name:
                old.unlink(missing_ok=True)
        tmp = self.staged / (name + ".part")
        os.replace(src, tmp)
        os.replace(tmp, self.staged / name)
        return {"version": want["version"], "file": name}

    def staged_file(self) -> Optional[str]:
        names = sorted(p.name for p in self.staged.glob("printfarm-slicer-*.tar") if TAR.match(p.name)) \
            if self.staged.is_dir() else []
        return names[-1] if names else None

    def ask(self, action: str, user: str) -> Dict[str, Any]:
        if action not in ACTIONS:
            raise ValueError(action)
        req = {"action": action, "by": user, "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        _write(self.req, req)
        return req

    def request(self) -> Optional[Dict[str, Any]]:
        return _read(self.req)

    def cancel(self) -> None:
        self.req.unlink(missing_ok=True)

    def status(self) -> Optional[Dict[str, Any]]:
        return _read(self.status_file)

    def held(self, now: Optional[float] = None) -> bool:
        """Should new slice jobs wait? Only while the helper's hold is fresh."""
        try:
            age = (time.time() if now is None else now) - self.hold_file.stat().st_mtime
        except OSError:
            return False
        return age < HOLD_MAX_S
