"""Uploads a build to ghcr.io, so it can be fetched with docker compose pull (docs/operations/ghcr.md).

Uses crane (tools/bin/crane) to upload the image files from the build directly, without Docker:

    dist/printfarm-docker-<tag>/printfarm-<tag>-<arch>.tar                  -> ghcr.io/<owner>/printfarm:<tag>
    dist/printfarm-docker-<tag>/printfarm-slicer-ghcr-<version>-<arch>.tar  -> ghcr.io/<owner>/printfarm-slicer:<version>

The slicer has its own version (packaging/docker/slicer.version) and is built only when it has changed, so a
build folder often has no slicer image: the script then says so and uploads the app only. Only the slicer image
without OrcaSlicer is uploaded; it fetches OrcaSlicer itself the first time it starts. A slicer image whose
version is not the one in slicer.version, or that was built from changed slicer code ("-unversioned"), is refused.

With two architectures (amd64 and arm64) each is uploaded separately and gathered in one tag, so Docker
chooses the right one itself. Finally ``latest`` is moved to the new build (not with --no-latest, and never
for a build with changes that are not committed). A new package starts private on ghcr.io and is made public once on its page; it is tied to the repo via the
label org.opencontainers.image.source.

Login: crane uses ~/.docker/config.json. Log in once with a token that has write:packages:
    tools/bin/crane auth login ghcr.io -u <github-user> --password-stdin
or set GHCR_TOKEN when the script is run. The token is never printed.

Usage:  python scripts/publish_ghcr.py [dist/printfarm-docker-<tag>] [--owner name] [--no-latest] [--dry-run]
        python scripts/publish_ghcr.py --slicer-published [--owner name]
            exit 0 when the slicer version in slicer.version is on ghcr.io already (then do not build it),
            1 when it is not (build and publish it), 2 when that cannot be found out
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
CRANE = ROOT / "tools" / "bin" / "crane"
REGISTRY = "ghcr.io"
APP, SLICER = "printfarm", "printfarm-slicer"  # packages on ghcr.io
SLICER_FILE = re.compile(r"^printfarm-slicer-ghcr-(.+)-(amd64|arm64)\.tar$")


def slicer_version() -> str:
    data = json.loads((ROOT / "packaging" / "docker" / "slicer.version").read_text(encoding="utf-8"))
    return str(data["version"])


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
    """{package: {architecture: file}} for the images in the build. The slicer's file name carries its own
    version; a slicer image of another version than slicer.version is refused."""
    tag = folder.name.removeprefix("printfarm-docker-")
    out: Dict[str, Dict[str, Path]] = {}
    for arch in ("amd64", "arm64"):
        p = folder / f"printfarm-{tag}-{arch}.tar"
        if p.is_file():
            out.setdefault(APP, {})[arch] = p
    want = slicer_version()
    for p in sorted(folder.glob("printfarm-slicer-ghcr-*.tar")):
        m = SLICER_FILE.match(p.name)
        if not m:
            continue
        if m.group(1) != want:
            raise SystemExit(f"{p.name} is not slicer version {want} (packaging/docker/slicer.version). "
                             "Build the slicer again, or set its version with scripts/slicer_version.py bump.")
        out.setdefault(SLICER, {})[m.group(2)] = p
    return out


class Registry:
    """What ghcr.io has, asked with crane (read only). ``crane`` is a path, so the tests can give a fake one."""

    def __init__(self, crane: Path = CRANE) -> None:
        self.crane = crane

    def _run(self, *args: str) -> "subprocess.CompletedProcess[str]":
        if not self.crane.is_file():
            raise SystemExit(f"Cannot check ghcr.io: {self.crane} is missing (docs/operations/ghcr.md).")
        return subprocess.run([str(self.crane), *args], capture_output=True, text=True)

    @staticmethod
    def _absent(r: "subprocess.CompletedProcess[str]") -> bool:
        err = r.stderr.lower()
        return "manifest_unknown" in err or "name_unknown" in err or "not found" in err

    def digest(self, ref: str) -> Optional[str]:
        """The manifest digest of ``ref``, or None when it is not there. Stops when it cannot be found out."""
        r = self._run("digest", ref)
        if r.returncode == 0:
            return r.stdout.strip()
        if self._absent(r):
            return None
        raise SystemExit(f"Cannot tell whether {ref} is on {REGISTRY}: {r.stderr.strip()[-200:]}")

    def config_digest(self, ref: str) -> str:
        """sha256 of the image's config: the image itself, whichever manifest format the push wrote."""
        r = self._run("config", ref)
        if r.returncode != 0:
            raise SystemExit(f"Cannot read the image {ref}: {r.stderr.strip()[-200:]}")
        return "sha256:" + hashlib.sha256(r.stdout.encode("utf-8")).hexdigest()

    def tags(self, repo: str) -> List[str]:
        r = self._run("ls", repo)
        if r.returncode == 0:
            return r.stdout.split()
        if self._absent(r):
            return []
        raise SystemExit(f"Cannot list the tags of {repo}: {r.stderr.strip()[-200:]}")


def local_config_digest(path: Path) -> str:
    """The config digest of an OCI archive from build_slicer.py (its image ID): the same after a push."""
    import tarfile  # noqa: PLC0415
    with tarfile.open(path) as t:
        index = json.loads(t.extractfile("index.json").read())  # type: ignore[union-attr]
        manifest = json.loads(t.extractfile("blobs/sha256/" + index["manifests"][0]["digest"][7:]).read())  # type: ignore[union-attr]
    return str(manifest["config"]["digest"])


def _version(t: str) -> Optional[tuple]:
    return tuple(int(x) for x in t.split(".")) if re.fullmatch(r"\d+(\.\d+){1,3}", t) else None


def _slicer_pins() -> Dict[str, str]:
    """The pinned image IDs per architecture (packaging/docker/slicer.version, "images")."""
    data = json.loads((Path(__file__).resolve().parents[1] / "packaging" / "docker" / "slicer.version").read_text(encoding="utf-8"))
    return dict(data.get("images") or {})


def slicer_steps(repo: str, version: str, arches: Dict[str, Path], latest: bool,
                 registry: Optional[Registry]) -> List[List[str]]:
    """The crane commands for the slicer. A version already on ghcr.io is never written again (quality review
    L2): the same image is not pushed again, another image under the same version is refused. What a stopped run
    left out is finished: the shared tag ``:<version>`` when only the architecture tags got there, and ``latest``
    (2026-12-09). ``latest`` moves only to a version at least as new as every version there. Without ``registry``
    (the plan alone) nothing is asked."""
    multi = len(arches) > 1
    refs = {arch: f"{repo}:{version}-{arch}" if multi else f"{repo}:{version}" for arch in arches}
    # The built image must be the one slicer.version pins (scripts/slicer_version.py pin, done on dev before the
    # release): that is the proof the build is reproducible, and what printfarm-stick and the installer accept.
    pins = _slicer_pins()
    for arch, path in sorted(arches.items()):
        built = local_config_digest(path)
        if not pins.get(arch):
            raise SystemExit(f"printfarm-slicer {version} ({arch}) has no pinned image ID in packaging/docker/slicer.version: "
                             "run python3 scripts/slicer_version.py pin on dev, commit, and build again. Nothing was uploaded.")
        if built != pins[arch]:
            raise SystemExit(f"The built printfarm-slicer {version} ({arch}) is not the pinned image (built {built}, pinned "
                             f"{pins[arch]}): the build is not reproducible, or the pin belongs to another version. "
                             "Nothing was uploaded.")
    cmds: List[List[str]] = []
    there = {a: registry.digest(refs[a]) if registry is not None else None for a in arches}
    pushed = any(there.values())
    for arch, path in sorted(arches.items()):
        if not there[arch]:
            cmds.append(["push", str(path), refs[arch]])  # also an architecture a stopped run did not reach
        elif registry is not None and registry.config_digest(refs[arch]) != local_config_digest(path):
            raise SystemExit(f"printfarm-slicer {version} ({arch}) is on {REGISTRY} already, with another image. A "
                             "published version is never overwritten: set a new one with scripts/slicer_version.py "
                             "bump <version>, and build the slicer again.")
    if pushed and not cmds:
        print(f"printfarm-slicer {version} is on {REGISTRY} already, the same image: not uploaded again.")
    if multi and (not pushed or registry is None or registry.digest(f"{repo}:{version}") is None):
        index = ["index", "append", "-t", f"{repo}:{version}"]
        for arch in sorted(arches):
            index += ["-m", refs[arch]]
        cmds.append(index)
    if latest:
        newest = max((v for v in map(_version, registry.tags(repo) if registry else []) if v), default=None)
        if newest is not None and _version(version) < newest:
            print(f"printfarm-slicer {version} is older than {'.'.join(map(str, newest))} on {REGISTRY}: "
                  "\"latest\" stays where it is.")
        elif cmds or registry is None or registry.digest(f"{repo}:latest") != registry.digest(f"{repo}:{version}"):
            cmds.append(["tag", f"{repo}:{version}", "latest"])
    return cmds


def plan(folder: Path, owner: str, latest: bool, registry: Optional[Registry] = None) -> List[List[str]]:
    """The crane commands to run, in order. With ``registry`` the slicer is checked against ghcr.io first."""
    tag = folder.name.removeprefix("printfarm-docker-")
    images = find_images(folder)
    if not images:
        raise SystemExit(f"Found no image files in {folder}")
    if latest and tag.endswith("-dirty"):
        raise SystemExit("The build has uncommitted changes. Commit and build again, or use --no-latest.")
    cmds: List[List[str]] = []
    for name, arches in images.items():
        repo = f"{REGISTRY}/{owner}/{name}"
        if name == SLICER:
            cmds += slicer_steps(repo, slicer_version(), arches, latest, registry)
            continue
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


def slicer_published(owner: str, registry: Optional[Registry] = None) -> int:
    """0: slicer.version's version is on ghcr.io; 1: it is not; 2: it could not be found out (no crane, no net)."""
    v = slicer_version()
    registry = registry or Registry()
    if not registry.crane.is_file():
        print(f"Cannot tell: {registry.crane} is missing (docs/operations/ghcr.md).", file=sys.stderr)
        return 2
    try:
        there = registry.digest(f"{REGISTRY}/{owner}/{SLICER}:{v}")
    except SystemExit as exc:
        print(exc, file=sys.stderr)
        return 2
    if there:
        print(f"printfarm-slicer {v} is on {REGISTRY}/{owner}: nothing to build.")
        return 0
    print(f"printfarm-slicer {v} is not on {REGISTRY}/{owner}: build it (packaging/docker/build_slicer.py) "
          "and publish it.")
    return 1


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("folder", nargs="?", help="the build folder (default: the newest in dist/)")
    ap.add_argument("--owner", help="GitHub user or organisation (default: from git remote origin)")
    ap.add_argument("--no-latest", action="store_true", help="do not move \"latest\" to this build")
    ap.add_argument("--dry-run", action="store_true", help="show what would be done, without uploading")
    ap.add_argument("--slicer-published", action="store_true",
                    help="only say whether the slicer version in slicer.version is on ghcr.io (exit 0) or not (1)")
    a = ap.parse_args(argv)
    owner = (a.owner or owner_from_git() or "").lower()
    if not owner:
        raise SystemExit("Owner not found. Use --owner <github-user>.")
    if a.slicer_published:
        return slicer_published(owner)
    folder = Path(a.folder).resolve() if a.folder else newest_build()
    # The slicer is checked against ghcr.io before anything is uploaded, also in a dry run.
    has_slicer = SLICER in find_images(folder)
    cmds = plan(folder, owner, latest=not a.no_latest, registry=Registry() if has_slicer else None)
    print(f"Build: {folder.name}\nTarget: {REGISTRY}/{owner}/…")
    if not has_slicer:
        print(f"No slicer image in this build: the slicer is published only when it has changed "
              f"(version {slicer_version()}). Only the app is uploaded.")
    for c in cmds:
        print("  crane " + " ".join(Path(x).name if x.endswith(".tar") else x for x in c))
    if a.dry_run:
        return 0
    if not CRANE.is_file():
        raise SystemExit(f"Missing {CRANE.relative_to(ROOT)}. See docs/operations/ghcr.md.")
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
