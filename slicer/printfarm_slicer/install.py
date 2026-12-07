"""Fetches OrcaSlicer the first time the slicer starts, in the image for ghcr.io that does not include OrcaSlicer
(docs/operations/ghcr.md).

What is fetched is in ``orca.json`` in the image (version, file name, address, size and sha256 from
slicer.lock). If the AppImage file is already in the data folder (put there by hand, without network), it is
used. Otherwise it is downloaded from OrcaSlicer's own releases. The file is used only if the size and
checksum match. It is unpacked with the AppImage's own ``--appimage-extract`` (does not need FUSE) and moved
into place only when everything is unpacked, so an interrupted installation never looks finished.
"""
from __future__ import annotations

import hashlib
import logging
import os
import shutil
import subprocess
import threading
import urllib.request
from pathlib import Path
from typing import Any, Callable, Dict, Optional

log = logging.getLogger(__name__)
CHUNK = 1 << 20
MARK = ".ok"


class InstallError(Exception):
    pass


def _download(url: str, dest: Path, progress: Callable[[int], None]) -> None:
    if not url.startswith("https://"):
        raise InstallError(f"only https is allowed: {url}")
    with urllib.request.urlopen(url, timeout=60) as r, open(dest, "wb") as f:  # noqa: S310 (https over)
        done = 0
        while chunk := r.read(CHUNK):
            f.write(chunk)
            done += len(chunk)
            progress(done)


def _extract(appimage: Path, into: Path) -> Path:
    r = subprocess.run([str(appimage), "--appimage-extract"], cwd=into, capture_output=True, text=True, timeout=900)
    root = into / "squashfs-root"
    if r.returncode != 0 or not root.is_dir():
        tail = (r.stderr or r.stdout or "").strip().splitlines()[-1:] or [f"kode {r.returncode}"]
        raise InstallError(f"utpakkingen feilet: {tail[0]}")
    return root


class OrcaInstall:
    """State: missing (not started), downloading, extracting, ready or failed (with ``error``)."""

    def __init__(self, spec: Dict[str, Any], app_dir: Path, *,
                 download: Callable[[str, Path, Callable[[int], None]], None] = _download,
                 extract: Callable[[Path, Path], Path] = _extract) -> None:
        self.spec = spec
        self.app_dir = Path(app_dir)
        self.home = self.app_dir.parent
        self._download, self._extract = download, extract
        self.state = "ready" if self.ready() else "missing"
        self.done, self.error = 0, None  # type: int, Optional[str]
        self._thread: Optional[threading.Thread] = None

    @property
    def binary(self) -> Path:
        return self.app_dir / "bin" / "orca-slicer"

    def ready(self) -> bool:
        mark = self.app_dir / MARK
        return mark.is_file() and mark.read_text().strip() == self.spec["sha256"] and self.binary.is_file()

    def view(self) -> Dict[str, Any]:
        return {"state": self.state, "version": self.spec["version"], "file": self.spec["name"],
                "done": self.done, "total": self.spec["size"], "error": self.error}

    def start(self) -> None:
        if self.state == "ready" or (self._thread and self._thread.is_alive()):
            return
        self._thread = threading.Thread(target=self.run, name="orca-install", daemon=True)
        self._thread.start()

    def run(self) -> None:
        try:
            self._install()
            self.state, self.error = "ready", None
            log.warning("OrcaSlicer %s is ready in %s", self.spec["version"], self.app_dir)
        except Exception as exc:  # noqa: BLE001  the service must continue and show the error
            self.state, self.error = "failed", str(exc) or type(exc).__name__
            log.error("OrcaSlicer could not be installed: %s", self.error)

    def _check(self, path: Path) -> None:
        size = path.stat().st_size
        if size != self.spec["size"]:
            raise InstallError(f"{path.name} has the wrong size ({size}, expected {self.spec['size']})")
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(CHUNK), b""):
                h.update(chunk)
        if h.hexdigest() != self.spec["sha256"]:
            raise InstallError(f"{path.name} has the wrong checksum")

    def _install(self) -> None:
        if self.ready():
            return
        self.home.mkdir(parents=True, exist_ok=True)
        work = self.home / f".arbeid-{os.getpid()}"
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir()
        try:
            appimage = work / self.spec["name"]
            manual = [p for p in (self.home / self.spec["name"], self.home.parent / self.spec["name"]) if p.is_file()]
            if manual:  # put in the data folder by hand: check the original, unpack from a copy with execute permission
                self.state = "extracting"
                self._check(manual[0])
                shutil.copyfile(manual[0], appimage)
            else:
                self.state = "downloading"

                def progress(n: int) -> None:
                    self.done = n

                self._download(self.spec["url"], appimage, progress)
            self._check(appimage)
            self.state = "extracting"
            appimage.chmod(0o755)
            root = self._extract(appimage, work)
            if not (root / "bin" / "orca-slicer").is_file():
                raise InstallError("bin/orca-slicer not found in the AppImage file")
            (root / MARK).write_text(self.spec["sha256"] + "\n")
            old = self.home / f".gammel-{os.getpid()}"
            if self.app_dir.exists():
                self.app_dir.rename(old)
            root.rename(self.app_dir)
            shutil.rmtree(old, ignore_errors=True)
        finally:
            shutil.rmtree(work, ignore_errors=True)


def from_env() -> Optional[OrcaInstall]:
    """The installation when the image asks for it (PRINTFARM_SLICER_ORCA_SPEC and _DIR), otherwise ``None``.
    """
    import json
    spec, app_dir = os.environ.get("PRINTFARM_SLICER_ORCA_SPEC"), os.environ.get("PRINTFARM_SLICER_ORCA_DIR")
    if not spec or not app_dir:
        return None
    return OrcaInstall(json.loads(Path(spec).read_text(encoding="utf-8")), Path(app_dir))
