"""Uploads a build to ghcr.io, so it can be fetched with docker compose pull (docs/operations/ghcr.md).

Uses crane (tools/bin/crane) to upload the image files from the build directly, without Docker:

    dist/printfarm-docker-<tag>/printfarm-<tag>-<arch>.tar          -> ghcr.io/<owner>/printfarm:<tag>
    dist/printfarm-docker-<tag>/printfarm-slicer-ghcr-<tag>-<arch>.tar   -> ghcr.io/<owner>/printfarm-slicer:<tag>

The slicer is uploaded in the smaller edition without OrcaSlicer, which fetches OrcaSlicer itself the first
time it starts. The full slicer image (printfarm-slicer-<tag>-<arch>.tar) is for delivery as a file and is not
uploaded.

With two architectures (amd64 and arm64) each is uploaded separately and gathered in one tag, so Docker
chooses the right one itself. Finally ``latest`` is moved to the new build (not with --no-latest, and never
for a build with changes that are not committed). A new package starts private on ghcr.io and is made public once on its page; it is tied to the repo via the
label org.opencontainers.image.source.

Login: crane uses ~/.docker/config.json. Log in once with a token that has write:packages:
    tools/bin/crane auth login ghcr.io -u <github-user> --password-stdin
or set GHCR_TOKEN when the script is run. The token is never printed.

Usage:  python scripts/publish_ghcr.py [dist/printfarm-docker-<tag>] [--owner name] [--no-latest] [--dry-run]
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
CRANE = ROOT / "tools" / "bin" / "crane"
REGISTRY = "ghcr.io"
IMAGES = {"printfarm": "printfarm", "printfarm-slicer": "printfarm-slicer-ghcr"}  # package on ghcr.io: file in the build


def owner_from_git() -> Optional[str]:
    try:
        url = subprocess.run(["git", "-C", str(ROOT), "remote", "get-url", "origin"], capture_output=True, text=True,
                             check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None
    m = re.match(r"^(?:git@github\.com:|https://github\.com/)([\w.-]+)/", url)
    return m.group(1).lower() if m else None


def newest_build() -> Path:
    builds = sorted((ROOT / "dist").glob("printfarm-docker-*"), key=lambda p: p.stat().st_mtime)
    if not builds:
        raise SystemExit("Found no build in dist/. Build first: python packaging/docker/build.py")
    return builds[-1]


def find_images(folder: Path) -> Dict[str, Dict[str, Path]]:
    """{bildenavn: {arkitektur: fil}} for bildene i bygget."""
    tag = folder.name.removeprefix("printfarm-docker-")
    out: Dict[str, Dict[str, Path]] = {}
    for name, prefix in IMAGES.items():
        for arch in ("amd64", "arm64"):
            p = folder / f"{prefix}-{tag}-{arch}.tar"
            if p.is_file():
                out.setdefault(name, {})[arch] = p
    return out


def plan(folder: Path, owner: str, latest: bool) -> List[List[str]]:
    """The crane commands to run, in order."""
    tag = folder.name.removeprefix("printfarm-docker-")
    images = find_images(folder)
    if not images:
        raise SystemExit(f"Found no image files in {folder}")
    if latest and tag.endswith("-dirty"):
        raise SystemExit("The build has uncommitted changes. Commit and build again, or use --no-latest.")
    cmds: List[List[str]] = []
    for name, arches in images.items():
        repo = f"{REGISTRY}/{owner}/{name}"
        if len(arches) == 1:
            [(arch, path)] = arches.items()
            cmds.append(["push", str(path), f"{repo}:{tag}"])
        else:
            for arch, path in sorted(arches.items()):
                cmds.append(["push", str(path), f"{repo}:{tag}-{arch}"])
            index = ["index", "append", "-t", f"{repo}:{tag}"]
            for arch in sorted(arches):
                index += ["-m", f"{repo}:{tag}-{arch}"]
            cmds.append(index)
        if latest:
            cmds.append(["tag", f"{repo}:{tag}", "latest"])
    return cmds


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("folder", nargs="?", help="the build folder (default: the newest in dist/)")
    ap.add_argument("--owner", help="GitHub user or organisation (default: from git remote origin)")
    ap.add_argument("--no-latest", action="store_true", help="do not move \"latest\" to this build")
    ap.add_argument("--dry-run", action="store_true", help="show what would be done, without uploading")
    a = ap.parse_args(argv)
    folder = Path(a.folder).resolve() if a.folder else newest_build()
    owner = (a.owner or owner_from_git() or "").lower()
    if not owner:
        raise SystemExit("Owner not found. Use --owner <github-user>.")
    cmds = plan(folder, owner, latest=not a.no_latest)
    print(f"Build: {folder.name}\nTarget: {REGISTRY}/{owner}/…")
    for c in cmds:
        print("  crane " + " ".join(Path(x).name if x.endswith(".tar") else x for x in c))
    if a.dry_run:
        return 0
    if not CRANE.is_file():
        raise SystemExit(f"Mangler {CRANE.relative_to(ROOT)}. Se docs/operations/ghcr.md.")
    token = os.environ.get("GHCR_TOKEN")
    if token:
        user = os.environ.get("GHCR_USER") or owner
        subprocess.run([str(CRANE), "auth", "login", REGISTRY, "-u", user, "--password-stdin"], input=token,
                       text=True, check=True, stdout=subprocess.DEVNULL)
    for c in cmds:
        print("crane " + c[0] + " …", flush=True)
        r = subprocess.run([str(CRANE), *c])
        if r.returncode != 0:
            print(f"Failed: crane {c[0]}. Logged in with write:packages? See docs/operations/ghcr.md.", file=sys.stderr)
            return r.returncode
    print("Done. Fetch with: docker compose pull && docker compose up -d (compose.ghcr.yaml in the build folder)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
