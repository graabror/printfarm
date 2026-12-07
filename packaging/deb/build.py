"""Build a .deb for Ubuntu, Debian and Raspberry Pi OS 64-bit (amd64 and arm64).

The package has its own Python (python-build-standalone, locked in python.lock) and all dependencies from
requirements.txt. The installation therefore fetches nothing from the network. The build needs the network
once (Python and Linux wheels from PyPI), and everything is cached in ``--cache``. With ``--offline`` only
what has already been downloaded is used.

Run from the project root (Mac or Linux, no dpkg-deb needed):

    .venv/bin/python packaging/deb/build.py --arch amd64,arm64 --cache <folder> --out dist

Result: ``dist/printfarm_<version>_<architecture>.deb``, ``.sha256`` and ``.build.json`` (sources and
checksums).
"""
from __future__ import annotations

import argparse
import fnmatch
import hashlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
PBS_URL = "https://github.com/astral-sh/python-build-standalone/releases/download/{release}/{name}"
PY = "3.12"
MACHINE = {"amd64": ("x86_64", 62), "arm64": ("aarch64", 183)}  # pip-plattform, ELF e_machine
GLIBC_TAGS = ("2_17", "2_28", "2_31", "2_34", "2_35", "2_36")  # Debian 12 and Pi OS bookworm have glibc 2.36
# Parts of Python the app does not use (test suite, Tk interface, C headers and terminal data). Patterns from
# python/.
DROP = ("lib/python3.12/test", "lib/python3.12/idlelib", "lib/python3.12/tkinter", "lib/python3.12/turtledemo",
        "lib/python3.12/lib2to3", "lib/python3.12/ensurepip", "lib/python3.12/lib-dynload/_tkinter*",
        "lib/itcl*", "lib/tcl*", "lib/tk*", "lib/libtcl*", "lib/libtk*", "lib/thread*", "include", "share")
CONFFILES = ("/etc/printfarm/printfarm.env",)


# --- versjon --------------------------------------------------------------------------------------
def deb_version(upstream: str, count: Optional[int], sha: Optional[str], dev: bool = False) -> str:
    """0.4.0-dev → 0.4.0~dev.<number of commits>+g<sha>. "~" sorts before 0.4.0, and the number makes each commit
        sort after the previous one, so apt upgrades in the right direction.

    ``dev``: a build from another branch than the release branch gets ``~dev`` before the number
    (0.4.0~beta.10~dev.245+g…). It sorts before every release build of the same version, whatever the number
    of commits, so the self-update and apt never take a dev build for newer than a release (docs/direction.md,
    branches).
    """
    v = upstream.replace("-", "~")
    if dev:
        v += "~dev"
    if count is not None:
        v += f".{count}"
    if sha:
        v += f"+g{sha}"
    if not re.fullmatch(r"[0-9][A-Za-z0-9.+~]*", v):
        raise ValueError(f"invalid Debian version: {v}")
    return v


RELEASE_BRANCH = "main"


def dev_build() -> bool:
    """Is this a build from another branch than the release branch? ``PRINTFARM_CHANNEL=release|dev`` decides
    when set. A detached HEAD counts as a release only on a release tag (v…). Without Git: a release, as before.
    """
    env = os.environ.get("PRINTFARM_CHANNEL", "").strip().lower()
    if env in ("release", "dev"):
        return env == "dev"

    def run(*a: str) -> str:
        return subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    try:
        branch = run("rev-parse", "--abbrev-ref", "HEAD")
        if branch == "HEAD":
            return not any(t.startswith("v") for t in run("tag", "--points-at", "HEAD").split())
        return branch != RELEASE_BRANCH
    except (OSError, subprocess.CalledProcessError):
        return False


def git_info() -> Tuple[Optional[int], Optional[str], bool, int]:
    def run(*a: str) -> str:
        return subprocess.run(["git", *a], cwd=ROOT, capture_output=True, text=True, check=True).stdout.strip()
    try:
        count = int(run("rev-list", "--count", "HEAD"))
        sha = run("rev-parse", "--short", "HEAD")
        dirty = bool(run("status", "--porcelain", "--untracked-files=no"))
        epoch = int(run("log", "-1", "--format=%ct"))
        return count, sha, dirty, epoch
    except (OSError, subprocess.CalledProcessError):
        return None, None, True, int(time.time())


def write_release(opt: Path, arch: str, kind: str) -> None:
    """``/opt/printfarm/release.json``: version, setup and architecture for the self-update (app/updates.py).
    """
    count, sha, _dirty, _epoch = git_info()
    info = {"version": deb_version(upstream_version(), count, sha, dev_build()), "kind": kind, "arch": arch}
    (opt / "release.json").write_text(json.dumps(info) + "\n", encoding="utf-8")


def upstream_version() -> str:
    m = re.search(r'__version__\s*=\s*"([^"]+)"', (ROOT / "app" / "__init__.py").read_text(encoding="utf-8"))
    assert m
    return m.group(1)


# --- nedlasting ------------------------------------------------------------------------------------
def read_lock() -> Dict[str, str]:
    out: Dict[str, str] = {}
    for line in (HERE / "python.lock").read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if not parts or parts[0].startswith("#"):
            continue
        if parts[0] in ("release", "version"):
            out[parts[0]] = parts[1]
        else:
            out[parts[0]] = parts[1]
            out[parts[0] + ".sha256"] = parts[2]
    return out


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def fetch_python(key: str, cache: Path, offline: bool) -> Path:
    lock = read_lock()
    name, want = lock[key], lock[key + ".sha256"]
    dest = cache / "python" / name
    if not dest.exists():
        if offline:
            raise SystemExit(f"missing {dest} (without --offline it is downloaded)")
        dest.parent.mkdir(parents=True, exist_ok=True)
        url = PBS_URL.format(release=lock["release"], name=name.replace("+", "%2B"))
        print(f"Downloading {name} …", flush=True)
        part = dest.with_suffix(".part")
        with urllib.request.urlopen(url, timeout=120) as r, open(part, "wb") as f:  # noqa: S310 (fast adresse)
            shutil.copyfileobj(r, f)
        part.rename(dest)
    got = sha256(dest)
    if got != want:
        dest.unlink()
        raise SystemExit(f"wrong checksum for {name}: {got} (expected {want}). The file has been deleted.")
    return dest


def wheels(arch: str, cache: Path, offline: bool, target: Path) -> List[Dict[str, str]]:
    """Install the dependencies for Linux/arch and Python 3.12 in ``target`` without running the target Python.
    """
    m = MACHINE[arch][0]
    plats: List[str] = []
    for tag in GLIBC_TAGS:
        plats += ["--platform", f"manylinux_{tag}_{m}"]
    plats += ["--platform", f"manylinux2014_{m}"]
    dl = cache / "wheels" / arch
    dl.mkdir(parents=True, exist_ok=True)
    common = [*plats, "--implementation", "cp", "--python-version", PY, "--only-binary=:all:", "--no-deps"]
    if not offline:
        subprocess.run([sys.executable, "-m", "pip", "download", "-q", "-d", str(dl), *common,
                        "-r", str(ROOT / "requirements.txt")], check=True)
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--no-index", "--find-links", str(dl), "--target",
                    str(target), "--no-compile", *common, "-r", str(ROOT / "requirements.txt")], check=True)
    pinned = {re.split(r"==", l.strip())[0].lower().replace("-", "_") for l in
              (ROOT / "requirements.txt").read_text().splitlines() if l.strip() and not l.startswith("#")}
    used = []
    for w in sorted(dl.glob("*.whl")):
        if w.name.split("-")[0].lower() in pinned:
            used.append({"file": w.name, "sha256": sha256(w)})
    return used


# --- pakkeinnhold ----------------------------------------------------------------------------------
def dropped(name: str) -> bool:
    parts = name.split("/")
    if parts[0] != "python":
        return False
    rel = parts[1:]
    for pat in DROP:
        pp = pat.split("/")
        if len(rel) >= len(pp) and all(fnmatch.fnmatchcase(a, b) for a, b in zip(rel, pp)):
            return True
    return False



def stage(arch: str, build: str, py_tar: Path, site: Path, dest: Path) -> None:
    opt = dest / "opt" / "printfarm"
    opt.mkdir(parents=True)
    with tarfile.open(py_tar) as t:
        keep = [m for m in t.getmembers() if not dropped(m.name)]
        seen: Dict[str, str] = {}
        for m in keep:  # Mac disks do not distinguish upper and lower case: stop before anything is overwritten
            if m.name.lower() in seen and seen[m.name.lower()] != m.name:
                raise SystemExit(f"navnekollisjon i Python-arkivet: {m.name} / {seen[m.name.lower()]}")
            seen[m.name.lower()] = m.name
            if m.name.startswith("/") or ".." in Path(m.name).parts:
                raise SystemExit(f"utrygg sti i Python-arkivet: {m.name}")
        t.extractall(opt, members=keep)  # noqa: S202 (checked above, locked checksum)
    pyroot = opt / "python"
    sp = pyroot / "lib" / f"python{PY}" / "site-packages"
    sp.mkdir(parents=True, exist_ok=True)
    for item in site.iterdir():
        if item.name == "bin":
            continue  # console scripts with a Mac path; the app is started with -m
        (shutil.copytree if item.is_dir() else shutil.copy2)(item, sp / item.name)
    (sp / "printfarm.pth").write_text("/opt/printfarm\n", encoding="utf-8")
    shutil.copytree(ROOT / "app", opt / "app", ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store"))
    (opt / "docs" / "operations").mkdir(parents=True)
    for p in (ROOT / "docs" / "operations").glob("*.md"):
        shutil.copy2(p, opt / "docs" / "operations" / p.name)
    (opt / "VERSION").write_text(build + "\n", encoding="utf-8")
    write_release(opt, arch, "deb")
    bins = opt / "bin"
    bins.mkdir()
    for name in ("printfarm-server", "printfarm-updater"):
        text = (HERE / "files" / name).read_text(encoding="utf-8").replace("@BUILD@", build)
        (bins / name).write_text(text, encoding="utf-8")
    usr = dest / "usr" / "bin"
    usr.mkdir(parents=True)
    (usr / "printfarm").write_text((HERE / "files" / "printfarm").read_text(encoding="utf-8").replace("@BUILD@", build),
                                   encoding="utf-8")
    unit = dest / "lib" / "systemd" / "system"
    unit.mkdir(parents=True)
    for name in ("printfarm.service", "printfarm-updater.path", "printfarm-updater.service"):
        shutil.copy2(HERE / "files" / name, unit / name)
    etc = dest / "etc" / "printfarm"
    etc.mkdir(parents=True)
    shutil.copy2(HERE / "files" / "printfarm.env", etc / "printfarm.env")
    doc = dest / "usr" / "share" / "doc" / "printfarm"
    doc.mkdir(parents=True)
    shutil.copy2(HERE / "files" / "copyright", doc / "copyright")


EXEC = re.compile(r"^(opt/printfarm/(bin|python/bin)/[^/]+|usr/bin/printfarm)$")


def _mode(rel: str, path: Path) -> int:
    if path.is_dir():
        return 0o755
    if EXEC.match(rel) or path.suffix == ".so" or ".so." in path.name or os.access(path, os.X_OK) and rel.startswith("opt/printfarm/python/bin"):
        return 0o755
    return 0o644


def tar_xz(files: Iterable[Tuple[str, Path]], epoch: int) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:xz", format=tarfile.GNU_FORMAT) as t:
        for rel, path in files:
            ti = t.gettarinfo(str(path), arcname="./" + rel if rel else ".")
            ti.uid = ti.gid = 0
            ti.uname = ti.gname = "root"
            ti.mtime = epoch
            if ti.isreg():
                ti.mode = _mode(rel, path)
                with open(path, "rb") as f:
                    t.addfile(ti, f)
            else:
                if ti.isdir():
                    ti.mode = 0o755
                t.addfile(ti)
    return buf.getvalue()


def walk(root: Path) -> List[Tuple[str, Path]]:
    out = [("", root)]
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames.sort()
        for n in sorted(dirnames) + sorted(filenames):
            p = Path(dirpath) / n
            out.append((p.relative_to(root).as_posix(), p))
    return out


def control_text(version: str, arch: str, installed_kb: int, glibc: str) -> str:
    return "\n".join([
        "Package: printfarm",
        f"Version: {version}",
        f"Architecture: {arch}",
        "Maintainer: Printfarm <printfarm@localhost>",
        f"Installed-Size: {installed_kb}",
        f"Depends: libc6 (>= {glibc}), adduser",
        "Recommends: systemd",
        "Suggests: ffmpeg",
        "Section: misc",
        "Priority: optional",
        "Description: Local print farm for Bambu Lab and Prusa",
        " Status wall, queue and job control for printers on the local network. Connects directly",
        " to the printers (Bambu Developer Mode and PrusaLink) and works without internet.",
        " Its own Python is included, so the installation fetches nothing from the network.",
        "",
    ])


def max_glibc(site: Path) -> str:
    """The highest glibc requirement among the wheels (from the WHEEL tags), at least 2.17 (the Python build).
    """
    best = (2, 17)
    for wheel in site.glob("*.dist-info/WHEEL"):
        for m in re.finditer(r"manylinux_(\d+)_(\d+)_", wheel.read_text(encoding="utf-8")):
            best = max(best, (int(m.group(1)), int(m.group(2))))
    return f"{best[0]}.{best[1]}"


def ar(members: List[Tuple[str, bytes]], epoch: int) -> bytes:
    out = bytearray(b"!<arch>\n")
    for name, data in members:
        hdr = f"{name:<16}{epoch:<12}{0:<6}{0:<6}{100644:<8}{len(data):<10}`\n".encode("ascii")
        assert len(hdr) == 60
        out += hdr + data
        if len(data) % 2:
            out += b"\n"
    return bytes(out)


def read_ar(data: bytes) -> List[Tuple[str, bytes]]:
    assert data[:8] == b"!<arch>\n", "not an ar archive"
    pos, out = 8, []
    while pos < len(data):
        hdr = data[pos:pos + 60]
        name = hdr[:16].decode().strip().rstrip("/")
        size = int(hdr[48:58].decode().strip())
        assert hdr[58:60] == b"`\n"
        out.append((name, data[pos + 60:pos + 60 + size]))
        pos += 60 + size + (size % 2)
    return out


def assemble(staging: Path, version: str, arch: str, epoch: int, out: Path, glibc: str) -> Path:
    data_files = walk(staging)
    size_kb = sum(p.lstat().st_size for _, p in data_files if not p.is_symlink() and p.is_file()) // 1024 + 1
    ctl = Path(tempfile.mkdtemp())
    try:
        (ctl / "control").write_text(control_text(version, arch, size_kb, glibc), encoding="utf-8")
        (ctl / "conffiles").write_text("\n".join(CONFFILES) + "\n", encoding="utf-8")
        md5 = []
        for rel, p in data_files:
            if p.is_file() and not p.is_symlink() and "./" + rel not in [("." + c) for c in CONFFILES]:
                md5.append(f"{hashlib.md5(p.read_bytes()).hexdigest()}  {rel}")  # noqa: S324 (dpkg-format)
        (ctl / "md5sums").write_text("\n".join(md5) + "\n", encoding="utf-8")
        for s in ("postinst", "prerm", "postrm"):
            shutil.copy2(HERE / "maint" / s, ctl / s)
        ctl_files = [(rel, p) for rel, p in walk(ctl)]
        ctl_tar = io.BytesIO()
        with tarfile.open(fileobj=ctl_tar, mode="w:xz", format=tarfile.GNU_FORMAT) as t:
            for rel, p in ctl_files:
                ti = t.gettarinfo(str(p), arcname="./" + rel if rel else ".")
                ti.uid = ti.gid = 0
                ti.uname = ti.gname = "root"
                ti.mtime = epoch
                ti.mode = 0o755 if (p.is_dir() or rel in ("postinst", "prerm", "postrm")) else 0o644
                if ti.isreg():
                    with open(p, "rb") as f:
                        t.addfile(ti, f)
                else:
                    t.addfile(ti)
    finally:
        shutil.rmtree(ctl, ignore_errors=True)
    deb = ar([("debian-binary", b"2.0\n"), ("control.tar.xz", ctl_tar.getvalue()),
              ("data.tar.xz", tar_xz(data_files, epoch))], epoch)
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"printfarm_{version}_{arch}.deb"
    path.write_bytes(deb)
    return path


# --- check of the finished package -------------------------------------------------------------------------
def verify(deb: Path, arch: str) -> Dict[str, int]:
    """Read the package back: order, control fields, required files and that all machine code is for the right
    architecture.
    """
    members = read_ar(deb.read_bytes())
    assert [n for n, _ in members] == ["debian-binary", "control.tar.xz", "data.tar.xz"], [n for n, _ in members]
    assert members[0][1] == b"2.0\n"
    with tarfile.open(fileobj=io.BytesIO(members[1][1])) as t:
        control = t.extractfile("./control").read().decode()
        names = set(t.getnames())
    assert {"./postinst", "./prerm", "./postrm", "./conffiles", "./md5sums"} <= names
    assert f"Architecture: {arch}" in control and "Package: printfarm" in control
    want = MACHINE[arch][1]
    elf = wrong = 0
    with tarfile.open(fileobj=io.BytesIO(members[2][1])) as t:
        names = set(t.getnames())
        for need in ("./opt/printfarm/python/bin/python3", "./opt/printfarm/app/main.py", "./usr/bin/printfarm",
                     "./lib/systemd/system/printfarm.service", "./etc/printfarm/printfarm.env",
                     "./opt/printfarm/bin/printfarm-server", f"./opt/printfarm/python/lib/python{PY}/site-packages/printfarm.pth",
                     f"./opt/printfarm/python/lib/python{PY}/site-packages/fastapi/__init__.py"):
            assert need in names, need
        for m in t.getmembers():
            if not m.isreg() or m.size < 64:
                continue
            head = t.extractfile(m).read(20)
            if head[:4] == b"\x7fELF":
                elf += 1
                if int.from_bytes(head[18:20], "little") != want:
                    wrong += 1
                    print(f"FEIL ARKITEKTUR: {m.name}", file=sys.stderr)
            elif head[:4] in (b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe"):
                wrong += 1
                print(f"MAC BINARY IN THE PACKAGE: {m.name}", file=sys.stderr)
    assert elf > 0 and wrong == 0, f"{wrong} files with the wrong architecture"
    return {"elf": elf, "files": len(names)}


def build(arch: str, cache: Path, out: Path, offline: bool, py_tar: Optional[Path] = None,
          site: Optional[Path] = None) -> Path:
    count, sha, dirty, epoch = git_info()
    version = deb_version(upstream_version(), count, sha, dev_build())
    build_id = f"{sha or 'unknown'}{'-dirty' if dirty else ''}"
    with tempfile.TemporaryDirectory() as tmp:
        tmpd = Path(tmp)
        used: List[Dict[str, str]] = []
        py_tar = py_tar or fetch_python(arch, cache, offline)
        if site is None:
            site = tmpd / "site"
            used = wheels(arch, cache, offline, site)
        staging = tmpd / "root"
        stage(arch, build_id, py_tar, site, staging)
        deb = assemble(staging, version, arch, epoch, out, max_glibc(site))
    info = verify(deb, arch)
    digest = sha256(deb)
    (deb.parent / (deb.name + ".sha256")).write_text(f"{digest}  {deb.name}\n", encoding="utf-8")
    meta = {"package": deb.name, "version": version, "arch": arch, "build": build_id, "dirty": dirty,
            "sha256": digest, "size": deb.stat().st_size, "python": {"file": py_tar.name, "sha256": sha256(py_tar)},
            "wheels": used, "elf_files": info["elf"], "files": info["files"]}
    (deb.parent / (deb.name.replace(".deb", ".build.json"))).write_text(json.dumps(meta, indent=1), encoding="utf-8")
    return deb


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--arch", default="amd64,arm64")
    ap.add_argument("--cache", default=str(ROOT / "build" / "cache"))
    ap.add_argument("--out", default=str(ROOT / "dist"))
    ap.add_argument("--offline", action="store_true", help="Only what has already been downloaded")
    a = ap.parse_args(argv)
    for arch in a.arch.split(","):
        if arch not in MACHINE:
            raise SystemExit(f"unknown architecture: {arch}")
        deb = build(arch, Path(a.cache), Path(a.out), a.offline)
        print(f"{deb} ({deb.stat().st_size // 1048576} MB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
