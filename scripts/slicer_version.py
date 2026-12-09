"""The slicer image's own version (docs/operations/ghcr.md, "The slicer image").

The slicer is built and published only when it has changed (operator 2026-12-08). What it is built from has a
fingerprint, kept with the version in ``packaging/docker/slicer.version``:

    python3 scripts/slicer_version.py check            # 0: the file fits the tree; 1: bump it (says how)
    python3 scripts/slicer_version.py bump 1.0.13      # new version: writes it and the new fingerprint
    python3 scripts/slicer_version.py show             # the version, for build and publish scripts
    python3 scripts/slicer_version.py fingerprint      # the fingerprint of the tree as it is now
    python3 scripts/slicer_version.py pin              # build the slicer here (no Docker) and lock its image IDs
    python3 scripts/slicer_version.py pin --from dist/printfarm-docker-…        # the same, from a build already made

``pin`` builds the slicer image for both architectures with build_slicer.py into a scratch folder (no Docker; about
half a minute once its downloads are cached in build/cache/slicer) and writes each one's image ID (the config
digest, which names every layer's content) into the same file. One slicer version is one image whatever commit
builds it, so this is done on dev BEFORE the release, and publish_ghcr.py later refuses a built image whose ID differs
from the pin: that is the proof the build is reproducible. The Docker folder's ``slicer.txt`` carries the IDs, so
printfarm-stick and the installer take only that image (install review L4). ``scripts/release_check.py`` reminds
while they are missing, and with ``--release`` fails when the slicer version changed since main without a pin.

``bump`` also writes the version into ``slicer/printfarm_slicer/__init__.py``, which the service reports in
``GET /health``, and into the slicer image's tag in both compose files. Nothing here uses the network.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
VERSION_FILE = "packaging/docker/slicer.version"
INIT = "slicer/printfarm_slicer/__init__.py"
# The compose files name the slicer image with this version (the one-line installer fetches compose.ghcr.yaml as
# it is in Git, so the tag is written in, not filled in at build time).
COMPOSE = ("packaging/docker/compose.yaml", "packaging/docker/compose.ghcr.yaml")
IMAGE_RE = re.compile(r"(image: ghcr\.io/[\w.-]+/printfarm-slicer:)(\S+)")
# What the slicer image is built from. The OrcaSlicer program, its source and so its profiles are locked by
# checksum in slicer.lock, so a new OrcaSlicer or new profiles change that file; the Python in the image is locked
# in packaging/deb/python.lock. build.py and the Debian helper it uses are shared with the app's image and are left
# out; a change there that matters to the slicer needs a bump by hand.
INPUTS = ("slicer", "packaging/docker/build_slicer.py", "packaging/docker/slicer.lock", "packaging/deb/python.lock",
          "packaging/docker/slicer-files", "packaging/docker/slicer-requirements.txt",
          "packaging/docker/squashfs.py", "packaging/docker/elfinfo.py")
# Outside a Git checkout the folders are walked, leaving out what Git ignores in this project, so a clean tree
# gives the same fingerprint both ways (quality review L1).
SKIP_DIRS = {"__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", "build", "dist"}
SKIP_SUFFIXES = (".pyc", ".pyo")
SKIP_NAMES = {".DS_Store"}
VERSION_RE = re.compile(r"^\d+\.\d+\.\d+(\.\d+)?$")


def _tracked(root: Path) -> Optional[List[str]]:
    """The inputs Git tracks, or None when ``root`` is not the top of a Git checkout (or Git is missing)."""
    try:
        top = subprocess.run(["git", "-C", str(root), "rev-parse", "--show-toplevel"], capture_output=True, text=True)
        if top.returncode != 0 or Path(top.stdout.strip()).resolve() != root.resolve():
            return None
        out = subprocess.run(["git", "-C", str(root), "ls-files", "-z", "--", *INPUTS], capture_output=True,
                             check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return None
    return sorted(x for x in out.decode("utf-8").split("\0") if x)


def _walked(root: Path) -> List[str]:
    out = []
    for item in INPUTS:
        p = root / item
        if p.is_file():
            out.append(item)
        elif p.is_dir():
            for f in p.rglob("*"):
                rel = f.relative_to(root)
                if f.is_file() and not SKIP_DIRS & set(rel.parts) and not f.name.endswith(SKIP_SUFFIXES) \
                        and f.name not in SKIP_NAMES and not any(x.endswith(".egg-info") for x in rel.parts):
                    out.append(rel.as_posix())
    return sorted(out)


def _files(root: Path) -> Iterator[Tuple[str, Path]]:
    """The files the slicer is built from: those Git tracks (an untracked or ignored file never counts), or
    outside Git the folders without caches and build output."""
    rels = _tracked(root)
    for rel in (rels if rels is not None else _walked(root)):
        p = root / rel
        if p.is_file():  # a tracked file deleted in the working tree is left out, as it is from the build
            yield rel, p


def fingerprint(root: Path = ROOT) -> str:
    """sha256 over the inputs' paths and contents, with line endings made alike (a checkout on Windows)."""
    h = hashlib.sha256()
    for rel, path in _files(root):
        data = path.read_bytes().replace(b"\r\n", b"\n")
        h.update(rel.encode() + b"\0" + hashlib.sha256(data).hexdigest().encode() + b"\n")
    return h.hexdigest()


def read(root: Path = ROOT) -> Dict[str, str]:
    try:
        data = json.loads((root / VERSION_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def service_version(root: Path = ROOT) -> Optional[str]:
    m = re.search(r'^__version__ = "([^"]+)"', (root / INIT).read_text(encoding="utf-8"), re.M)
    return m.group(1) if m else None


def check(root: Path = ROOT) -> Tuple[bool, str]:
    """Whether the version file fits what the slicer is built from now. The message says what to do."""
    data = read(root)
    v = data.get("version", "")
    if not VERSION_RE.match(v) or not data.get("fingerprint") or not isinstance(data.get("epoch"), int):
        return False, f"{VERSION_FILE} is missing or broken; write it with: python3 scripts/slicer_version.py bump <version>"
    if service_version(root) != v:
        return False, (f"the service says {service_version(root)} in {INIT}, the file says {v}; "
                       f"run: python3 scripts/slicer_version.py bump {v}")
    for c in COMPOSE:
        tags = [m.group(2) for m in IMAGE_RE.finditer((root / c).read_text(encoding="utf-8"))]
        if tags != [v]:
            return False, f"{c} names the slicer image {', '.join(tags) or 'nowhere'}, the file says {v}; " \
                          f"run: python3 scripts/slicer_version.py bump {v}"
    if fingerprint(root) != data["fingerprint"]:
        return False, (f"the slicer changed since version {v} without a new version; "
                       f"run: python3 scripts/slicer_version.py bump <new version>")
    return True, f"version {v}, unchanged since it was set"


DIGEST_RE = re.compile(r"^sha256:[0-9a-f]{64}$")
ARCHES = ("amd64", "arm64")


def pinned(root: Path = ROOT) -> Tuple[bool, str]:
    """Whether the image IDs of the slicer version in the file are locked."""
    data = read(root)
    d = data.get("images") or {}
    missing = [a for a in ARCHES if not DIGEST_RE.match(str(d.get(a, "")))]
    if missing:
        return False, (f"no image ID of slicer {data.get('version')} for {', '.join(missing)} in {VERSION_FILE}; "
                       f"run: python3 scripts/slicer_version.py pin (a local build, about half a minute), and commit")
    return True, f"slicer {data.get('version')}: image IDs locked for {', '.join(ARCHES)}"


def pin(images: Dict[str, str], root: Path = ROOT) -> Dict[str, str]:
    """Writes the image IDs into the version file, keeping the rest."""
    for a in ARCHES:
        if not DIGEST_RE.match(images.get(a, "")):
            raise SystemExit(f"not an image ID for {a}: {images.get(a)!r}")
    data = read(root)
    data.pop("digests", None)
    data["images"] = {a: images[a] for a in ARCHES}
    (root / VERSION_FILE).write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
    return data["images"]


def built_images(folder: Path, version: str) -> Dict[str, str]:
    """The image IDs of printfarm-slicer-ghcr-<version>-<arch>.tar from build_slicer.py in ``folder``."""
    sys.path.insert(0, str(ROOT / "scripts"))
    import publish_ghcr
    out = {}
    for a in ARCHES:
        hits = sorted(Path(folder).glob(f"**/printfarm-slicer-ghcr-{version}-{a}.tar"))
        if not hits:
            raise SystemExit(f"no printfarm-slicer-ghcr-{version}-{a}.tar in {folder} (built for another version, or "
                             f"with changes since the version was set?)")
        out[a] = publish_ghcr.local_config_digest(hits[-1])
    return out


def build_and_read(version: str, offline: bool = False) -> Dict[str, str]:
    """Builds the slicer for both architectures into a scratch folder and reads the image IDs."""
    import tempfile
    with tempfile.TemporaryDirectory(prefix="slicer-pin-") as tmp:
        cmd = [sys.executable, str(ROOT / "packaging" / "docker" / "build_slicer.py"), "--out", tmp]
        if offline:
            cmd.append("--offline")
        subprocess.run(cmd, check=True)
        return built_images(Path(tmp), version)


def _newer(a: str, b: str) -> bool:
    return tuple(int(x) for x in a.split(".")) > tuple(int(x) for x in b.split("."))


def bump(new: str, root: Path = ROOT) -> str:
    """Sets the version (in the service and the file) and the fingerprint of the tree as it is now."""
    if not VERSION_RE.match(new):
        raise SystemExit(f"not a version: {new} (like 1.0.12)")
    old = read(root).get("version")
    if old and VERSION_RE.match(old) and not _newer(new, old) and new != old:
        raise SystemExit(f"{new} is older than {old}")
    init_app = root / "app" / "__init__.py"
    app = re.search(r'^__version__ = "([^"]+)"', init_app.read_text(encoding="utf-8"), re.M) if init_app.is_file() else None
    if app and app.group(1) != new:
        # The rule: slicer <v> comes with release v<v>, where the Docker line looks for its pin (Kvalitet L1).
        print(f"Note: the app is {app.group(1)}. A new slicer version must equal the version it is released with, or "
              f"scripts/release_check.py --release fails: use {app.group(1)}.", file=sys.stderr)
    if old == new and fingerprint(root) != read(root).get("fingerprint"):
        # The same number for other content would give two different images the same tag on ghcr.io: only while
        # the version is not published yet.
        print(f"Note: {new} again for changed build inputs. That is right only when {new} is not on ghcr.io yet, or "
              f"the image itself is the same (publish_ghcr.py then has nothing to upload, and refuses another "
              f"image under {new}).", file=sys.stderr)
    init = root / INIT
    text = init.read_text(encoding="utf-8")
    init.write_text(re.sub(r'^__version__ = "[^"]*"', f'__version__ = "{new}"', text, count=1, flags=re.M),
                    encoding="utf-8")
    for c in COMPOSE:
        p = root / c
        p.write_text(IMAGE_RE.sub(lambda m: m.group(1) + new, p.read_text(encoding="utf-8")), encoding="utf-8")
    # The image's time ("created", and every file's time in it) is fixed when the version is set, so the same
    # version builds the same image from any commit (packaging/docker/build_slicer.py, slicer_identity).
    # The same version keeps its time: a second bump of it must not give another image (quality review N3).
    stored = read(root).get("epoch")
    epoch = stored if old == new and isinstance(stored, int) else int(time.time())
    data = {"version": new, "fingerprint": fingerprint(root), "epoch": epoch}
    # The digests belong to a published image: kept for the same version and content, dropped for a new one.
    if old == new and read(root).get("fingerprint") == data["fingerprint"] and read(root).get("images"):
        data["images"] = read(root)["images"]
    (root / VERSION_FILE).write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")
    return new


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    sub.add_parser("show")
    sub.add_parser("fingerprint")
    b = sub.add_parser("bump")
    b.add_argument("version")
    pp = sub.add_parser("pin")
    pp.add_argument("--from", dest="folder", help="read a build already made instead of building")
    pp.add_argument("--offline", action="store_true", help="build only from what build/cache/slicer has")
    a = ap.parse_args(argv)
    if a.cmd == "pin":
        ok, msg = check()
        if not ok:
            raise SystemExit("FAIL: " + msg)
        v = read().get("version", "")
        images = built_images(Path(a.folder), v) if a.folder else build_and_read(v, a.offline)
        for arch, d in pin(images).items():
            print(f"{arch}: {d}")
        print(f"commit {VERSION_FILE}")
        return 0
    if a.cmd == "check":
        ok, msg = check()
        print(("ok: " if ok else "FAIL: ") + msg)
        return 0 if ok else 1
    if a.cmd == "show":
        v = read().get("version")
        if not v:
            print(f"no version in {VERSION_FILE}", file=sys.stderr)
            return 1
        print(v)
        return 0
    if a.cmd == "fingerprint":
        print(fingerprint())
        return 0
    print(f"slicer version {bump(a.version)}; commit {VERSION_FILE}, {INIT} and the compose files")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
