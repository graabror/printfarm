"""The slicer image's own version (docs/operations/ghcr.md, "The slicer image").

The slicer is built and published only when it has changed (operator 2026-12-08). What it is built from has a
fingerprint, kept with the version in ``packaging/docker/slicer.version``:

    python3 scripts/slicer_version.py check            # 0: the file fits the tree; 1: bump it (says how)
    python3 scripts/slicer_version.py bump 1.0.13      # new version: writes it and the new fingerprint
    python3 scripts/slicer_version.py show             # the version, for build and publish scripts
    python3 scripts/slicer_version.py fingerprint      # the fingerprint of the tree as it is now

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
# checksum in slicer.lock, so a new OrcaSlicer or new profiles change that file. build.py and the Debian helper
# it uses are shared with the app's image and are left out; a change there that matters to the slicer needs a
# bump by hand.
INPUTS = ("slicer", "packaging/docker/build_slicer.py", "packaging/docker/slicer.lock",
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
    if not VERSION_RE.match(v) or not data.get("fingerprint"):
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


def _newer(a: str, b: str) -> bool:
    return tuple(int(x) for x in a.split(".")) > tuple(int(x) for x in b.split("."))


def bump(new: str, root: Path = ROOT) -> str:
    """Sets the version (in the service and the file) and the fingerprint of the tree as it is now."""
    if not VERSION_RE.match(new):
        raise SystemExit(f"not a version: {new} (like 1.0.12)")
    old = read(root).get("version")
    if old and VERSION_RE.match(old) and not _newer(new, old) and new != old:
        raise SystemExit(f"{new} is older than {old}")
    if old == new and fingerprint(root) != read(root).get("fingerprint"):
        # The same number for other content would give two different images the same tag on ghcr.io: only while
        # the version is not published yet.
        print(f"Note: {new} again for changed content. Use a new version if {new} is already on ghcr.io "
              f"(python3 scripts/publish_ghcr.py --slicer-published).", file=sys.stderr)
    init = root / INIT
    text = init.read_text(encoding="utf-8")
    init.write_text(re.sub(r'^__version__ = "[^"]*"', f'__version__ = "{new}"', text, count=1, flags=re.M),
                    encoding="utf-8")
    for c in COMPOSE:
        p = root / c
        p.write_text(IMAGE_RE.sub(lambda m: m.group(1) + new, p.read_text(encoding="utf-8")), encoding="utf-8")
    (root / VERSION_FILE).write_text(json.dumps({"version": new, "fingerprint": fingerprint(root)}, indent=1) + "\n",
                                     encoding="utf-8")
    return new


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check")
    sub.add_parser("show")
    sub.add_parser("fingerprint")
    b = sub.add_parser("bump")
    b.add_argument("version")
    a = ap.parse_args(argv)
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
