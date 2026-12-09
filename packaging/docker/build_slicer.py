"""Builds the Docker image printfarm-slicer without Docker: an OCI archive that is loaded with ``docker load``.

The image runs the slicer sidecar (slicer/printfarm_slicer). It has its own version, kept in
packaging/docker/slicer.version (scripts/slicer_version.py), and is built and published only when it has changed
(operator 2026-12-08). Everything is fetched locked in slicer.lock, and the result ends up in the same folder as
the app's image:

    dist/printfarm-docker-<app tag>/
        printfarm-slicer-ghcr-<slicer version>-<arch>.tar   the image without OrcaSlicer, for ghcr.io (see below)
        printfarm-slicer-<slicer version>-<arch>.tar        the full image with OrcaSlicer 2.5.2, only with --full
        OrcaSlicer-2.5.2-source.tar.gz                      the source code (AGPL-3.0) for exactly that version
        SHA256SUMS                                          rewritten for all the files in the folder

When the slicer changed since its version was set, the tag is "<version>-unversioned", and publish_ghcr.py
refuses it. A release publishes only the image without OrcaSlicer.

The base image is ubuntu:24.04, since the AppImages are built for Ubuntu 24.04. On top of it are three layers:
  1. the system libraries OrcaSlicer needs, as Ubuntu packages from snapshot.ubuntu.com (locked time and
     checksum)
  2. OrcaSlicer in /opt/orcaslicer, unpacked from the AppImage with squashfs.py (without FUSE)
  3. the service in /opt/printfarm-slicer: Python 3.12, printfarm_slicer, the profiles from the source code,
     licences and scripts

Usage:  python packaging/docker/build_slicer.py [--arch amd64,arm64] [--offline] [--full]
        python packaging/docker/build_slicer.py --pin     (looks up the base image and packages again, writes slicer.lock)

The smaller image for ghcr.io (docs/operations/ghcr.md) has layers 1 and 3, but not OrcaSlicer. The service
fetches the AppImage the first time it starts (or takes it from the data folder), checks it against the lock
and unpacks it in /data/orcaslicer-app/<version> (slicer/printfarm_slicer/install.py). The layers are the same
as in the full image, so the library check there applies to this one too.

The Ubuntu packages and the AppImage are compressed with zstd. If the Python the builder is started with lacks
``compression.zstd`` (Python 3.14), it restarts itself with Python 3.14 from python-build-standalone (locked
in slicer.lock).
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import importlib.util
import io
import json
import os
import platform
import posixpath
import re
import shutil
import sys
import tarfile
import tempfile
import urllib.request
from pathlib import Path
from typing import Any, BinaryIO, Dict, Iterable, Iterator, List, Optional, Set, Tuple

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
_spec = importlib.util.spec_from_file_location("docker_build", HERE / "build.py")
img = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(img)  # type: ignore[union-attr]
deb = img.deb
sys.path.insert(0, str(HERE))
import elfinfo  # noqa: E402
import squashfs  # noqa: E402

LOCK = HERE / "slicer.lock"
FILES = HERE / "slicer-files"
REQUIREMENTS = HERE / "slicer-requirements.txt"
UID = GID = 10001
NAME = "printfarm-slicer"
GHCR = "ghcr"            # in the file name of the image without OrcaSlicer (its tag is compose.yaml's name)
ORCA_SPEC = "opt/printfarm-slicer/orca.json"
ORCA_HOME = "/data/orcaslicer-app"
OPT = "opt/printfarm-slicer"
ORCA = "opt/orcaslicer"
PORT = 8091
TRIPLET = {"amd64": "x86_64-linux-gnu", "arm64": "aarch64-linux-gnu"}
EXEC_RE = re.compile(rf"^{OPT}/bin/[^/]+$")
NS = img.NS


def ghcr_repo() -> str:
    """The name the compose files give the slicer image ("ghcr.io/graabror/printfarm-slicer"). The image without
    OrcaSlicer carries it in the archive, so `docker load` on a farm without internet gives the image compose.yaml
    asks for (found when a farm moved its slicer, 2026-12-09). Comment lines are skipped; Docker refuses a name
    with capitals, so such a name stops the build."""
    for line in (HERE / "compose.yaml").read_text(encoding="utf-8").splitlines():
        if line.lstrip().startswith("#"):
            continue
        m = re.match(r"\s*image:\s*(ghcr\.io/[^\s:/]+/printfarm-slicer):", line)
        if m:
            if m.group(1) != m.group(1).lower():
                raise SystemExit(f"compose.yaml names the slicer image {m.group(1)}: Docker needs lower case")
            return m.group(1)
    raise SystemExit("compose.yaml names no ghcr.io slicer image")


def image_ref(tag: str, lean: bool) -> str:
    """The name and tag the archive carries: compose.yaml's name for a versioned image without OrcaSlicer. The
    full image (only with --full, not delivered) and a build of changed slicer code ("-unversioned", never
    published) keep a local name, so they never look like the published image."""
    if lean and not tag.endswith("-unversioned"):
        return f"{ghcr_repo()}:{tag}"
    return f"{NAME}:{tag}-{GHCR}" if lean else f"{NAME}:{tag}"


def source_repo() -> str:
    """The repository the package on ghcr.io belongs to, from compose.yaml's owner (not from this checkout's
    origin, which may be a private copy): the label is then the same whichever checkout builds the slicer."""
    owner = ghcr_repo().split("/")[1]
    return f"https://github.com/{owner}/printfarm"


def slicer_identity(sv: Any) -> Tuple[str, str, str, int]:
    """(tag, build id, revision, epoch) of the slicer image, from packaging/docker/slicer.version alone, so one
    slicer version is one image whatever commit of the app builds it (quality review, 2026-12-09). Changed slicer
    code that has no version yet gives "<version>-unversioned" and the fingerprint of the tree as it is."""
    ok, why = sv.check()
    data = sv.read()
    version, epoch = data["version"], int(data.get("epoch") or 0)
    fp = data["fingerprint"] if ok else sv.fingerprint()
    tag = version if ok else f"{version}-unversioned"
    if not ok:
        print(f"Note: {why}", flush=True)
    return tag, f"{tag}+{fp[:12]}", f"slicer-{fp}", epoch


# --- the lock file ----------------------------------------------------------------------------------------
def read_lock() -> Dict[str, Any]:
    return json.loads(LOCK.read_text(encoding="utf-8"))


def write_lock(lock: Dict[str, Any]) -> None:
    LOCK.write_text(json.dumps(lock, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")


def sha256_file(path: Path) -> str:
    return deb.sha256(path)


def fetch(url: str, dest: Path, sha256: str, offline: bool, size: Optional[int] = None) -> Path:
    """Fetch ``url`` to ``dest`` if it is missing, and check the checksum every time."""
    if not dest.exists():
        if offline:
            raise SystemExit(f"missing {dest} (without --offline it is downloaded)")
        dest.parent.mkdir(parents=True, exist_ok=True)
        print(f"Downloading {dest.name} …", flush=True)
        part = dest.with_name(dest.name + ".part")
        with urllib.request.urlopen(url, timeout=300) as r, open(part, "wb") as f:  # noqa: S310 (locked addresses)
            shutil.copyfileobj(r, f, 1 << 20)
        part.rename(dest)
    if size is not None and dest.stat().st_size != size:
        dest.unlink()
        raise SystemExit(f"wrong size for {dest.name}. The file has been deleted.")
    got = sha256_file(dest)
    if got != sha256:
        dest.unlink()
        raise SystemExit(f"wrong checksum for {dest.name}: {got} (expected {sha256}). The file has been deleted.")
    return dest


# --- Python 3.14 for zstd ----------------------------------------------------------------------------
def has_zstd() -> bool:
    try:
        import compression.zstd  # type: ignore[import-not-found]  # noqa: F401
    except ImportError:
        return False
    return True


def tool_python(cache: Path, offline: bool) -> Path:
    """Locked Python 3.14 for this machine, fetched and unpacked in the cache when needed."""
    lock = read_lock()["tool_python"]
    key = f"{platform.system().lower()}-{platform.machine().lower().replace('amd64', 'x86_64')}"
    key = key.replace("arm64", "aarch64")
    if key not in lock["files"]:
        raise SystemExit(f"no locked Python 3.14 for {key}. Start the builder with a Python 3.14 yourself.")
    name, want = lock["files"][key]["name"], lock["files"][key]["sha256"]
    folder = cache / "tools"
    exe = folder / name.split(".tar")[0] / "python" / "bin" / "python3"
    if not exe.exists():
        tar = fetch(lock["url"].format(name=name.replace("+", "%2B")), folder / name, want, offline)
        dest = exe.parents[2]
        with tarfile.open(tar) as t:
            for m in t.getmembers():
                if m.name.startswith("/") or ".." in Path(m.name).parts:
                    raise SystemExit(f"utrygg sti i {name}: {m.name}")
            t.extractall(dest)  # noqa: S202 (checked above, locked checksum)
    return exe


# --- grunnbildet (ubuntu:24.04) ----------------------------------------------------------------------
def _token(repo: str) -> str:
    url = f"https://auth.docker.io/token?service=registry.docker.io&scope=repository:{repo}:pull"
    return json.loads(img._get(url)[0])["token"]


def pin_base(image: str) -> Dict[str, Any]:
    repo, tag = image.split(":")
    tok = _token(repo)
    raw, _ = img._get(f"{img.REGISTRY}/v2/{repo}/manifests/{tag}", tok, img.ACCEPT)
    index = json.loads(raw)
    out: Dict[str, Any] = {"image": f"docker.io/{image}", "index_digest": img._digest(raw), "arch": {}}
    for arch, plat in img.PLATFORM.items():
        m = next(m for m in index["manifests"] if all(m.get("platform", {}).get(k) == v for k, v in plat.items()))
        man = json.loads(img._get(f"{img.REGISTRY}/v2/{repo}/manifests/{m['digest']}", tok, img.ACCEPT)[0])
        out["arch"][arch] = {"manifest": m["digest"], "config": man["config"]["digest"],
                             "layers": [{"digest": l["digest"], "size": l["size"]} for l in man["layers"]]}
    return out


def fetch_base(arch: str, cache: Path, offline: bool) -> Tuple[Dict[str, Any], List[Path]]:
    base = read_lock()["base"]
    repo = base["image"].split("/", 1)[1].split(":")[0]
    pin = base["arch"][arch]
    folder = cache / "ubuntu"
    folder.mkdir(parents=True, exist_ok=True)
    tok: Optional[str] = None
    paths = []
    for digest in [pin["config"], *[l["digest"] for l in pin["layers"]]]:
        p = folder / digest.replace(":", "-")
        if not p.exists():
            if offline:
                raise SystemExit(f"missing {p} (without --offline the base image is downloaded)")
            tok = tok or _token(repo)
            print(f"Downloading {base['image']} {arch} {digest[:19]} …", flush=True)
            data, _ = img._get(f"{img.REGISTRY}/v2/{repo}/blobs/{digest}", tok)
            img._check(data, digest)
            p.write_bytes(data)
        img._check(p.read_bytes(), digest)
        paths.append(p)
    return json.loads(paths[0].read_bytes()), paths[1:]


# --- Ubuntu packages: indexes, versions and dependencies --------------------------------------------
def parse_stanzas(text: str) -> List[Dict[str, str]]:
    out = []
    for block in text.split("\n\n"):
        fields: Dict[str, str] = {}
        key = None
        for line in block.splitlines():
            if line[:1] in (" ", "\t") and key:
                fields[key] += "\n" + line
            elif ":" in line:
                key, _, val = line.partition(":")
                fields[key] = val.strip()
        if fields.get("Package"):
            out.append(fields)
    return out


def _order(c: str) -> int:
    if c == "~":
        return -1
    if c.isalpha():
        return ord(c)
    return ord(c) + 256


def _cmp_part(a: str, b: str) -> int:
    while a or b:
        na = re.match(r"[^0-9]*", a).group()  # type: ignore[union-attr]
        nb = re.match(r"[^0-9]*", b).group()  # type: ignore[union-attr]
        for i in range(max(len(na), len(nb))):
            ca = _order(na[i]) if i < len(na) else 0
            cb = _order(nb[i]) if i < len(nb) else 0
            if ca != cb:
                return -1 if ca < cb else 1
        a, b = a[len(na):], b[len(nb):]
        da = re.match(r"[0-9]*", a).group()  # type: ignore[union-attr]
        db = re.match(r"[0-9]*", b).group()  # type: ignore[union-attr]
        ia, ib = int(da or 0), int(db or 0)
        if ia != ib:
            return -1 if ia < ib else 1
        a, b = a[len(da):], b[len(db):]
    return 0


def version_cmp(a: str, b: str) -> int:
    """Debian versions (epoch:upstream-revision), like dpkg --compare-versions."""
    def split(v: str) -> Tuple[int, str, str]:
        epoch, _, rest = v.rpartition(":") if ":" in v else ("0", "", v)
        up, _, rev = rest.rpartition("-") if "-" in rest else (rest, "", "0")
        return int(epoch or 0), up, rev
    ea, ua, ra = split(a)
    eb, ub, rb = split(b)
    if ea != eb:
        return -1 if ea < eb else 1
    return _cmp_part(ua, ub) or _cmp_part(ra, rb)


def satisfies(version: str, op: Optional[str], want: Optional[str]) -> bool:
    if not op or want is None:
        return True
    c = version_cmp(version, want)
    return {"<<": c < 0, "<=": c <= 0, "=": c == 0, ">=": c >= 0, ">>": c > 0}[op]


DEP_RE = re.compile(r"^\s*([a-z0-9][a-z0-9+.\-]*)(?::[a-z0-9]+)?\s*(?:\(\s*(<<|<=|=|>=|>>)\s*([^)\s]+)\s*\))?")


def parse_deps(field: str) -> List[List[Tuple[str, Optional[str], Optional[str]]]]:
    groups = []
    for group in (field or "").split(","):
        alts = []
        for alt in group.split("|"):
            alt = re.sub(r"\[.*?\]|<.*?>", "", alt).strip()
            if not alt:
                continue
            m = DEP_RE.match(alt)
            if not m:
                raise SystemExit(f"unknown dependency: {alt!r}")
            alts.append((m.group(1), m.group(2), m.group(3)))
        if alts:
            groups.append(alts)
    return groups


class Universe:
    """The newest version of each package in the indexes, and who provides which virtual names."""

    def __init__(self, stanzas: Iterable[Dict[str, str]]) -> None:
        self.best: Dict[str, Dict[str, str]] = {}
        for st in stanzas:
            old = self.best.get(st["Package"])
            if old is None or version_cmp(st["Version"], old["Version"]) > 0:
                self.best[st["Package"]] = st
        self.providers: Dict[str, List[Tuple[str, Optional[str]]]] = {}
        for st in self.best.values():
            for (name, _op, ver), *_ in parse_deps(st.get("Provides", "")):
                self.providers.setdefault(name, []).append((st["Package"], ver))


def installed_packages(status_text: str) -> Dict[str, Dict[str, str]]:
    return {st["Package"]: st for st in parse_stanzas(status_text)
            if st.get("Status", "").endswith(" installed")}


def resolve(roots: Iterable[str], universe: Universe, installed: Dict[str, Dict[str, str]]) -> List[Dict[str, str]]:
    """The packages that must be added for ``roots`` (Depends and Pre-Depends, not Recommends). A package that
    exists in
        the base image is included only when a dependency requires a newer version.
    """
    chosen: Dict[str, Dict[str, str]] = {}
    inst_provides: Dict[str, List[Tuple[str, Optional[str]]]] = {}
    for st in installed.values():
        for (name, _op, ver), *_ in parse_deps(st.get("Provides", "")):
            inst_provides.setdefault(name, []).append((st["Package"], ver))

    def have(name: str, op: Optional[str], want: Optional[str]) -> bool:
        for pool, prov in ((chosen, universe.providers), (installed, inst_provides)):
            if name in pool and satisfies(pool[name]["Version"], op, want):
                return True
            for pkg, pver in prov.get(name, []):
                if pkg in pool and (not op or (pver and satisfies(pver, op, want))):
                    return True
        return False

    def candidate(name: str, op: Optional[str], want: Optional[str]) -> Optional[Dict[str, str]]:
        st = universe.best.get(name)
        if st and satisfies(st["Version"], op, want):
            return st
        for pkg, pver in universe.providers.get(name, []):
            if not op or (pver and satisfies(pver, op, want)):
                return universe.best[pkg]
        return None

    queue: List[Tuple[str, Optional[str], Optional[str], str]] = [(r, None, None, "rot") for r in roots]
    while queue:
        name, op, want, why = queue.pop(0)
        if have(name, op, want):
            continue
        st = candidate(name, op, want)
        if st is None:
            raise SystemExit(f"not found: {name} {op or ''} {want or ''} (needed by {why})")
        chosen[st["Package"]] = st
        for field in ("Pre-Depends", "Depends"):
            for alts in parse_deps(st.get(field, "")):
                if any(have(*a) for a in alts):
                    continue
                pick = next((a for a in alts if candidate(*a)), alts[0])
                queue.append((*pick, st["Package"]))
    return [chosen[k] for k in sorted(chosen)]


def _index_url(snap: Dict[str, Any], suite: str, comp: str, arch: str) -> str:
    return f"{snap['url']}/dists/{suite}/{comp}/binary-{arch}/Packages.xz"


def read_indexes(arch: str, cache: Path, offline: bool, lock: Dict[str, Any]) -> Universe:
    import lzma
    snap = lock["snapshot"]
    stanzas: List[Dict[str, str]] = []
    for key, pin in lock["indexes"][arch].items():
        suite, comp = key.split("/")
        p = fetch(_index_url(snap, suite, comp, arch), cache / "ubuntu-index" / snap["stamp"] / f"{suite}-{comp}-{arch}.xz",
                  pin["sha256"], offline, pin["size"])
        stanzas += parse_stanzas(lzma.decompress(p.read_bytes()).decode("utf-8"))
    return Universe(stanzas)


def pin(cache: Path) -> Dict[str, Any]:
    """Look up the base image, fetch the package indexes for the snapshot time in slicer.lock and resolve the
    dependencies for
        "roots". Writes base, indexes and packages in slicer.lock (needs the network).
    """
    lock = read_lock()
    lock["base"] = pin_base(lock["base"]["image"].split("/", 1)[1])
    snap = lock["snapshot"]
    lock["indexes"], lock["packages"] = {}, {}
    for arch in img.PLATFORM:
        lock["indexes"][arch] = {}
        for suite in snap["suites"]:
            for comp in snap["components"]:
                url = _index_url(snap, suite, comp, arch)
                dest = cache / "ubuntu-index" / snap["stamp"] / f"{suite}-{comp}-{arch}.xz"
                if not dest.exists():
                    dest.parent.mkdir(parents=True, exist_ok=True)
                    print(f"Downloading {suite}/{comp} {arch} …", flush=True)
                    with urllib.request.urlopen(url, timeout=300) as r:  # noqa: S310
                        dest.write_bytes(r.read())
                lock["indexes"][arch][f"{suite}/{comp}"] = {"sha256": sha256_file(dest), "size": dest.stat().st_size}
        write_lock(lock)
        _cfg, layers = fetch_base(arch, cache, False)
        status = img.base_file(layers, "var/lib/dpkg/status") or b""
        pkgs = resolve(lock["roots"], read_indexes(arch, cache, False, lock), installed_packages(status.decode()))
        lock["packages"][arch] = [{"package": st["Package"], "version": st["Version"],
                                   "source": st.get("Source", st["Package"]).split(" ")[0],
                                   "filename": st["Filename"], "sha256": st["SHA256"], "size": int(st["Size"])}
                                  for st in pkgs]
        print(f"{arch}: {len(pkgs)} pakker, {sum(p['size'] for p in lock['packages'][arch]) >> 20} MB")
    write_lock(lock)
    return lock


def fetch_debs(arch: str, cache: Path, offline: bool) -> List[Tuple[Dict[str, Any], Path]]:
    lock = read_lock()
    out = []
    for p in lock["packages"][arch]:
        dest = cache / "ubuntu-pool" / Path(p["filename"]).name
        out.append((p, fetch(f"{lock['snapshot']['url']}/{p['filename']}", dest, p["sha256"], offline, p["size"])))
    return out


# --- .deb-filer --------------------------------------------------------------------------------------
def _open_member(name: str, data: bytes) -> tarfile.TarFile:
    if name.endswith(".zst"):
        from compression import zstd  # type: ignore[import-not-found]
        return tarfile.open(fileobj=io.BytesIO(zstd.decompress(data)))
    return tarfile.open(fileobj=io.BytesIO(data))  # xz, gz and uncompressed are recognised by tarfile


def read_deb(path: Path) -> Tuple[str, tarfile.TarFile]:
    """The control file and the data part of a .deb (an ar archive with control.tar.* and data.tar.*)."""
    members = dict(deb.read_ar(path.read_bytes()))
    ctl_name = next(n for n in members if n.startswith("control.tar"))
    data_name = next(n for n in members if n.startswith("data.tar"))
    with _open_member(ctl_name, members[ctl_name]) as ct:
        control = next(ct.extractfile(m).read() for m in ct.getmembers()  # type: ignore[union-attr]
                       if m.name.lstrip("./") == "control").decode("utf-8")
    return control, _open_member(data_name, members[data_name])


# --- lagene ------------------------------------------------------------------------------------------
class _HashWriter:
    def __init__(self, f: BinaryIO) -> None:
        self.f, self.h, self.n = f, hashlib.sha256(), 0

    def write(self, data: bytes) -> int:
        self.h.update(data)
        self.n += len(data)
        return self.f.write(data)

    def flush(self) -> None:
        self.f.flush()


class Layer:
    """A layer is written straight to a gzip file, with fixed owners and times. Keeps track of paths, links and
        which files are ELF, so the builder can check the libraries without unpacking anything on disk.
    """

    def __init__(self, path: Path, epoch: int, base_links: Dict[str, str]) -> None:
        self.path, self.epoch, self.base_links = path, epoch, base_links
        self._raw = open(path, "wb")
        self._gzh = _HashWriter(self._raw)
        self._gz = gzip.GzipFile(fileobj=self._gzh, mode="wb", compresslevel=6, mtime=0)  # type: ignore[arg-type]
        self._tarh = _HashWriter(self._gz)  # type: ignore[arg-type]
        self._tar = tarfile.open(fileobj=self._tarh, mode="w|", format=tarfile.PAX_FORMAT)  # type: ignore[arg-type]
        self.entries: Dict[str, Tuple[str, str]] = {}  # path → (type, link target)
        self.skipped: List[str] = []

    def canon(self, name: str) -> str:
        """Ubuntu has /lib → usr/lib, /var/run → /run etc. A folder with the same name in a new layer would hide
                the link in the base image, so paths through such links are rewritten to the target.
        """
        name = norm(name)
        if any(p in ("", ".", "..") for p in name.split("/")) and name:
            raise SystemExit(f"ugyldig sti i laget: {name!r}")
        for _ in range(40):
            parts = name.split("/")
            for i in range(1, len(parts) + 1):
                link = "/".join(parts[:i])
                if link in self.base_links:
                    name = "/".join([self.base_links[link]] + parts[i:])
                    break
            else:
                return name
        raise SystemExit(f"link loop in the base image: {name}")

    def _parents(self, name: str) -> None:
        parts = name.split("/")
        for i in range(1, len(parts)):
            d = "/".join(parts[:i])
            if d not in self.entries:
                self.dir(d)

    def _info(self, name: str, mode: int, uid: int = 0) -> tarfile.TarInfo:
        ti = tarfile.TarInfo(name)
        ti.mode, ti.mtime = mode, self.epoch
        ti.uid = ti.gid = uid
        ti.uname = ti.gname = "root" if uid == 0 else NAME
        return ti

    def dir(self, name: str, mode: int = 0o755, uid: int = 0) -> None:
        name = self.canon(name)
        if not name or name in self.entries:
            return
        self._parents(name)
        ti = self._info(name, mode, uid)
        ti.type = tarfile.DIRTYPE
        self._tar.addfile(ti)
        self.entries[name] = ("dir", "")

    def file(self, name: str, data: bytes, mode: int = 0o644) -> None:
        name = self.canon(name)
        if name in self.entries:
            self.skipped.append(name)
            return
        self._parents(name)
        ti = self._info(name, mode & 0o777)
        ti.size = len(data)
        self._tar.addfile(ti, io.BytesIO(data))
        self.entries[name] = ("file", "")

    def symlink(self, name: str, target: str) -> None:
        if norm(name) in self.base_links:  # the link already exists in the base image
            return
        name = self.canon(name)
        if name in self.entries:
            self.skipped.append(name)
            return
        self._parents(name)
        ti = self._info(name, 0o777)
        ti.type, ti.linkname = tarfile.SYMTYPE, target
        self._tar.addfile(ti)
        self.entries[name] = ("symlink", target)

    def tree(self, src: Path, prefix: str) -> None:
        """A folder on disk (Python, wheels, profiles) under ``prefix``."""
        for rel, path in deb.walk(src):
            name = f"{prefix}/{rel}" if rel else prefix
            if path.is_symlink():
                self.symlink(name, os.readlink(path))
            elif path.is_dir():
                self.dir(name)
            else:
                mode = 0o755 if os.access(path, os.X_OK) or ".so" in path.name else 0o644
                self.file(name, path.read_bytes(), mode)

    def close(self) -> Dict[str, Any]:
        self._tar.close()
        self._gz.close()
        self._raw.close()
        return {"path": self.path, "diff_id": "sha256:" + self._tarh.h.hexdigest(),
                "digest": "sha256:" + self._gzh.h.hexdigest(), "size": self._gzh.n}


def add_deb(layer: Layer, path: Path) -> str:
    control, data = read_deb(path)
    with data:
        for m in data:
            if m.isdir():
                layer.dir(m.name, 0o755)
            elif m.issym():
                layer.symlink(m.name, m.linkname)
            elif m.islnk():  # hard link: a copy of the target (rare in the packages we use)
                src = data.extractfile(data.getmember(m.linkname))
                layer.file(m.name, src.read() if src else b"", m.mode)  # type: ignore[union-attr]
            elif m.isreg():
                layer.file(m.name, data.extractfile(m).read(), m.mode & 0o777)  # type: ignore[union-attr]
    return control


def add_appimage(layer: Layer, appimage: Path) -> Dict[str, int]:
    fs = squashfs.SquashFS(appimage.read_bytes())
    counts = {"files": 0, "symlinks": 0}
    layer.dir(ORCA)
    for rel, node in fs.walk():
        name = f"{ORCA}/{rel}"
        if node["kind"] == "dir":
            layer.dir(name)
        elif node["kind"] == "file":
            layer.file(name, b"".join(fs.read_file(node)), 0o755 if int(node["mode"]) & 0o111 else 0o644)
            counts["files"] += 1
        elif node["kind"] == "symlink":
            layer.symlink(name, str(node["target"]))
            counts["symlinks"] += 1
    return counts


def source_member(src: Path, rel: str) -> bytes:
    with tarfile.open(src) as t:
        for m in t:
            if m.isreg() and m.name.split("/", 1)[-1] == rel:
                return t.extractfile(m).read()  # type: ignore[union-attr]
    raise SystemExit(f"{rel} not found in {src.name}")


def add_profiles(layer: Layer, src: Path, vendors: Iterable[str]) -> int:
    """The system profiles for the chosen vendors, unchanged from the source code (resources/profiles)."""
    want = tuple(f"resources/profiles/{v}" for v in vendors)
    n = 0
    with tarfile.open(src) as t:
        for m in t:
            rel = m.name.split("/", 1)[-1]
            if not rel.startswith(want) or not (m.isreg() or m.isdir()):
                continue
            tail = rel[len("resources/profiles/"):]
            if not (tail.split("/")[0] in vendors or tail in tuple(f"{v}.json" for v in vendors)):
                continue
            if ".." in Path(tail).parts:
                raise SystemExit(f"utrygg sti i kildekoden: {m.name}")
            if m.isdir():
                layer.dir(f"{OPT}/profiles/{tail}")
            else:
                layer.file(f"{OPT}/profiles/{tail}", t.extractfile(m).read())  # type: ignore[union-attr]
                n += 1
    return n


def wheels(arch: str, cache: Path, offline: bool, target: Path) -> None:
    """The dependencies of printfarm_slicer for Linux/arch and Python 3.12 (the same locked versions as the app).
    """
    m = deb.MACHINE[arch][0]
    plats: List[str] = []
    for tag in deb.GLIBC_TAGS:
        plats += ["--platform", f"manylinux_{tag}_{m}"]
    plats += ["--platform", f"manylinux2014_{m}"]
    dl = cache / "wheels" / arch
    dl.mkdir(parents=True, exist_ok=True)
    # --require-hashes: each wheel is locked by sha256 in slicer-requirements.txt, so another file under the same
    # version (a new build on PyPI, or another wheel in the shared cache) stops the build.
    common = [*plats, "--implementation", "cp", "--python-version", deb.PY, "--only-binary=:all:", "--no-deps",
              "--require-hashes"]
    import subprocess
    if not offline:
        subprocess.run([sys.executable, "-m", "pip", "download", "-q", "-d", str(dl), *common, "-r", str(REQUIREMENTS)],
                       check=True)
    subprocess.run([sys.executable, "-m", "pip", "install", "-q", "--no-index", "--find-links", str(dl), "--target",
                    str(target), "--no-compile", *common, "-r", str(REQUIREMENTS)], check=True)


def norm(name: str) -> str:
    """A path in a layer without "./" in front and "/" at the end."""
    while name.startswith("./"):
        name = name[2:]
    name = name.strip("/")
    return "" if name == "." else name


def base_links(layers: List[Path]) -> Dict[str, str]:
    """All symbolic links in the base image, with the target as a full path without "/" in front (lib → usr/lib,
    var/run → run).
    """
    out = {}
    for p in layers:
        with tarfile.open(p, "r:gz") as t:
            for m in t.getmembers():
                name = norm(m.name)
                if m.issym():
                    target = m.linkname if m.linkname.startswith("/") else posixpath.join("/" + posixpath.dirname(name),
                                                                                       m.linkname)
                    out[name] = posixpath.normpath(target).strip("/")
                else:
                    out.pop(name, None)
    return out


def fill_template(text: str, values: Dict[str, str]) -> str:
    for k, v in values.items():
        text = text.replace(f"@{k}@", v)
    return text


PIP_OWN = {"INSTALLER", "REQUESTED", "RECORD", "direct_url.json"}


def service_files() -> List[Tuple[str, bytes]]:
    """The service's code as it goes into the image: exactly the files the slicer's fingerprint counts
    (scripts/slicer_version.py, Git-tracked), with LF line endings, so a Windows checkout or a stray file in the
    folder never gives another image under the same version (quality review, 2026-12-09)."""
    spec = importlib.util.spec_from_file_location("slicer_version", ROOT / "scripts" / "slicer_version.py")
    sv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sv)  # type: ignore[union-attr]
    pkg = "slicer/printfarm_slicer/"
    counted = {rel for rel, _p in sv._files(ROOT) if rel.startswith(pkg)}
    here = {f"{pkg}{p.name}" for p in (ROOT / pkg).glob("*.py")}
    extra = sorted(here - counted)
    if extra:
        raise SystemExit("not in Git, so not in the slicer's version: " + ", ".join(extra)
                         + ". Add them (and bump the slicer version), or remove them.")
    return [(rel[len(pkg):], (ROOT / rel).read_bytes().replace(b"\r\n", b"\n"))
            for rel in sorted(counted) if rel.endswith(".py") and "/" not in rel[len(pkg):]]


def service_layer(layer: Layer, arch: str, cache: Path, offline: bool, base_layers: List[Path], build_id: str,
                  values: Dict[str, str], src: Path, tmp: Path, py_tar: Optional[Path] = None,
                  site: Optional[Path] = None) -> None:
    py_tar = py_tar or deb.fetch_python(arch, cache, offline)
    with tarfile.open(py_tar) as t:
        for m in t:
            if deb.dropped(m.name) or not m.name.startswith("python"):
                continue
            name = f"{OPT}/{m.name}"
            if ".." in Path(m.name).parts:
                raise SystemExit(f"utrygg sti i Python-arkivet: {m.name}")
            if m.isdir():
                layer.dir(name)
            elif m.issym():
                layer.symlink(name, m.linkname)
            elif m.isreg():
                layer.file(name, t.extractfile(m).read(), m.mode & 0o777)  # type: ignore[union-attr]
    if site is None:
        site = tmp / "site"
        wheels(arch, cache, offline, site)
    sp = f"{OPT}/python/lib/python{deb.PY}/site-packages"
    # What pip writes about the install itself depends on the builder's pip, not on the wheels: left out, so one
    # slicer version is one image whichever pip installs it. Nothing at run time reads them.
    for f in sorted(site.glob("*.dist-info/*")):
        if f.name in PIP_OWN:
            f.unlink()
    for item in sorted(site.iterdir()):
        if item.name != "bin":  # console scripts with the build machine's path; the service is started with -m
            layer.tree(item, f"{sp}/{item.name}")
    layer.file(f"{sp}/printfarm-slicer.pth", f"/{OPT}\n".encode())
    for rel, data in service_files():
        layer.file(f"{OPT}/printfarm_slicer/{rel}", data)
    layer.file(f"{OPT}/VERSION", f"{build_id}\n".encode())
    layer.file(ORCA_SPEC, (json.dumps(orca_spec(arch), indent=1) + "\n").encode())
    for name in ("orca-slicer", "docker-entrypoint", "docker-healthcheck"):
        layer.file(f"{OPT}/bin/{name}", fill_template((FILES / name).read_text(encoding="utf-8"), values).encode(), 0o755)
    lic = f"{OPT}/licenses"
    layer.file(f"{lic}/OrcaSlicer-LICENSE.txt", source_member(src, "LICENSE.txt"))
    layer.file(f"{lic}/SOURCE-CODE.txt", fill_template((FILES / "SOURCE-CODE.txt").read_text(encoding="utf-8"),
                                                     values).encode())
    lines = [f"{p['package']} {p['version']} {arch} kilde={p['source']} sha256={p['sha256']}"
             for p in read_lock()["packages"][arch]]
    layer.file(f"{lic}/ubuntu-packages.txt", ("\n".join(lines) + "\n").encode())
    for name, line in (("passwd", f"{NAME}:x:{UID}:{GID}:{NAME}:/data:/usr/sbin/nologin\n"),
                       ("group", f"{NAME}:x:{GID}:\n")):
        old = img.base_file(base_layers, f"etc/{name}")
        if old is None:
            raise SystemExit(f"/etc/{name} not found in the base image")
        text = old.decode()
        layer.file(f"etc/{name}", ((text if text.endswith("\n") else text + "\n") + line).encode())
    layer.dir("data", 0o750, uid=UID)


# --- bildet ------------------------------------------------------------------------------------------
def orca_spec(arch: str) -> Dict[str, Any]:
    """What the service needs to fetch and check OrcaSlicer itself (only used in the image without OrcaSlicer).
    """
    orca = read_lock()["orcaslicer"]
    a = orca["appimage"][arch]
    return {"version": orca["version"], "name": a["name"], "url": orca["release"] + a["name"], "size": a["size"],
            "sha256": a["sha256"]}


def image_config(base_cfg: Dict[str, Any], arch: str, layers: List[Dict[str, Any]], version: str, build_id: str,
                 revision: Optional[str], epoch: int, lean: bool = False) -> Dict[str, Any]:
    from datetime import datetime, timezone
    lock = read_lock()
    created = datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    base_env = [e for e in base_cfg.get("config", {}).get("Env", []) if e.startswith("PATH=")]
    orca = lock["orcaslicer"]
    cfg = {
        "created": created, "architecture": arch, "os": "linux",
        "config": {
            "User": f"{UID}:{GID}",
            "Env": base_env + ["LANG=C.UTF-8", "HOME=/data", "PYTHONDONTWRITEBYTECODE=1",
                               f"PRINTFARM_SLICER_PORT={PORT}",
                               f"PRINTFARM_SLICER_BIN=/{OPT}/bin/orca-slicer",
                               f"PRINTFARM_SLICER_PROFILES=/{OPT}/profiles",
                               "PRINTFARM_SLICER_USER_PROFILES=/data/user-profiles",
                               "PRINTFARM_SLICER_DATADIR=/data/orcaslicer",
                               "PRINTFARM_SLICER_XVFB=0", f"PRINTFARM_BUILD={build_id}"]
                   + ([f"PRINTFARM_SLICER_ORCA_SPEC=/{ORCA_SPEC}",
                       f"PRINTFARM_SLICER_ORCA_DIR={ORCA_HOME}/{orca['version']}"] if lean else []),
            "Entrypoint": [f"/{OPT}/bin/docker-entrypoint"],
            "WorkingDir": f"/{OPT}",
            "ExposedPorts": {f"{PORT}/tcp": {}},
            "Volumes": {"/data": {}},
            "StopSignal": "SIGTERM",
            "Healthcheck": {"Test": ["CMD", f"/{OPT}/bin/docker-healthcheck"], "Interval": 60 * NS,
                            "Timeout": 10 * NS, "StartPeriod": (20 * 60 if lean else 60) * NS, "Retries": 3},
            "Labels": {"org.opencontainers.image.title": NAME,
                       "org.opencontainers.image.version": version,
                       "org.opencontainers.image.revision": revision or "unknown",
                       "org.opencontainers.image.licenses": "AGPL-3.0 (OrcaSlicer), se /opt/printfarm-slicer/licenses",
                       "org.opencontainers.image.base.name": lock["base"]["image"],
                       "org.opencontainers.image.base.digest": lock["base"]["arch"][arch]["manifest"],
                       "no.printfarm.orcaslicer.version": orca["version"],
                       "no.printfarm.orcaslicer.bundled": "no" if lean else "yes",
                       "org.opencontainers.image.source": source_repo(),
                       "no.printfarm.orcaslicer.appimage.sha256": orca["appimage"][arch]["sha256"],
                       "no.printfarm.orcaslicer.source.sha256": orca["source"]["sha256"]},
        },
        "rootfs": {"type": "layers", "diff_ids": list(base_cfg["rootfs"]["diff_ids"]) + [l["diff_id"] for l in layers]},
        "history": list(base_cfg.get("history", [])) + [
            {"created": created, "created_by": "packaging/docker/build_slicer.py", "comment": c}
            for c in ("Ubuntu packages from snapshot", *(() if lean else (f"OrcaSlicer {orca['version']}",)),
                      f"printfarm-slicer {version}")],
    }
    if arch == "arm64":
        cfg["variant"] = "v8"
    return cfg


def assemble(arch: str, tag: str, base_cfg: Dict[str, Any], base_layers: List[Path], layers: List[Dict[str, Any]],
             version: str, build_id: str, revision: Optional[str], epoch: int, out: Path, lean: bool = False) -> Path:
    """OCI archive (oci-layout + index.json) with manifest.json in addition, like img.assemble, but with several
    layers
        that are copied from file instead of being held in memory.
    """
    cfg = json.dumps(image_config(base_cfg, arch, layers, version, build_id, revision, epoch, lean),
                     separators=(",", ":"), sort_keys=True).encode()
    pin = read_lock()["base"]["arch"][arch]
    mlayers = [{"mediaType": img.MT_LAYER, "digest": l["digest"], "size": l["size"]} for l in pin["layers"]]
    mlayers += [{"mediaType": img.MT_LAYER, "digest": l["digest"], "size": l["size"]} for l in layers]
    manifest = json.dumps({"schemaVersion": 2, "mediaType": img.MT_MANIFEST,
                           "config": {"mediaType": img.MT_CONFIG, "digest": img._digest(cfg), "size": len(cfg)},
                           "layers": mlayers}, separators=(",", ":")).encode()
    ref = image_ref(tag, lean)
    full_ref = ref if "/" in ref.split(":", 1)[0] else f"docker.io/library/{ref}"
    index = {"schemaVersion": 2, "mediaType": "application/vnd.oci.image.index.v1+json",
             "manifests": [{"mediaType": img.MT_MANIFEST, "digest": img._digest(manifest), "size": len(manifest),
                            "platform": img.PLATFORM[arch],
                            "annotations": {"io.containerd.image.name": full_ref,
                                            "org.opencontainers.image.ref.name": ref.split(":", 1)[1]}}]}
    legacy = [{"Config": "blobs/sha256/" + img._digest(cfg)[7:], "RepoTags": [ref],
               "Layers": ["blobs/sha256/" + l["digest"][7:] for l in mlayers]}]
    files: List[Tuple[str, Path]] = [("sha256:" + p.name.split("-", 1)[1], p) for p in base_layers]
    files += [(l["digest"], l["path"]) for l in layers]
    out.mkdir(parents=True, exist_ok=True)
    path = out / (f"{NAME}-{GHCR}-{tag}-{arch}.tar" if lean else f"{NAME}-{tag}-{arch}.tar")
    with tarfile.open(path, "w", format=tarfile.PAX_FORMAT) as t:
        def add(name: str, data: bytes) -> None:
            ti = tarfile.TarInfo(name)
            ti.size, ti.mtime, ti.mode = len(data), epoch, 0o644
            t.addfile(ti, io.BytesIO(data))
        for d in ("blobs", "blobs/sha256"):
            ti = tarfile.TarInfo(d)
            ti.type, ti.mode, ti.mtime = tarfile.DIRTYPE, 0o755, epoch
            t.addfile(ti)
        add("blobs/sha256/" + img._digest(cfg)[7:], cfg)
        add("blobs/sha256/" + img._digest(manifest)[7:], manifest)
        seen: Set[str] = set()
        for digest, p in files:
            if digest in seen:
                continue
            seen.add(digest)
            ti = tarfile.TarInfo("blobs/sha256/" + digest[7:])
            ti.size, ti.mtime, ti.mode = p.stat().st_size, epoch, 0o644
            with open(p, "rb") as f:
                t.addfile(ti, f)
        add("oci-layout", b'{"imageLayoutVersion":"1.0.0"}')
        add("index.json", json.dumps(index, separators=(",", ":")).encode())
        add("manifest.json", json.dumps(legacy, separators=(",", ":")).encode())
    return path


# --- check of the finished image ------------------------------------------------------------------------
class FileView:
    """The file system as the container sees it: all the layers laid over each other (paths, types and link
    targets).
    """

    def __init__(self) -> None:
        self.entries: Dict[str, Tuple[str, str]] = {}

    def add_layer(self, members: Iterable[tarfile.TarInfo]) -> None:
        for m in members:
            name = norm(m.name)
            base = name.rsplit("/", 1)[-1]
            if base.startswith(".wh."):
                gone = name[: -len(base)] + base[4:]
                for k in [k for k in self.entries if k == gone or k.startswith(gone + "/")]:
                    del self.entries[k]
                continue
            self.entries[name] = ("dir" if m.isdir() else "symlink" if m.issym() else "file", m.linkname)

    def resolve(self, path: str) -> Optional[str]:
        """Follow links (also in the folders on the way). ``None`` if the path does not exist."""
        parts = [p for p in path.strip("/").split("/") if p]
        done: List[str] = []
        hops = 0
        while parts:
            part = parts.pop(0)
            if part == ".":
                continue
            if part == "..":
                if done:
                    done.pop()
                continue
            cur = "/".join(done + [part])
            kind = self.entries.get(cur)
            if kind is None:
                return None
            if kind[0] == "symlink":
                hops += 1
                if hops > 40:
                    return None
                target = kind[1]
                if target.startswith("/"):
                    done = []
                parts = [p for p in target.split("/") if p] + parts
                continue
            done.append(part)
        return "/".join(done)

    def is_file(self, path: str) -> bool:
        real = self.resolve(path)
        return real is not None and self.entries.get(real, ("",))[0] == "file"


def check_libraries(view: FileView, elves: Dict[str, Dict[str, Any]], arch: str) -> List[str]:
    """Each NEEDED library must exist where the dynamic linker looks: RUNPATH, LD_LIBRARY_PATH from
        the start-up script (only for OrcaSlicer) and the system folders. ld.so.cache is not built, so other folders do not count.
    """
    trip = TRIPLET[arch]
    system = [f"lib/{trip}", f"usr/lib/{trip}", "lib", "usr/lib", "lib64", "usr/lib64"]
    orca = [f"{ORCA}/lib/orca-runtime", f"{ORCA}/bin"]
    problems = []
    for path, info in sorted(elves.items()):
        here = path.rsplit("/", 1)[0]
        if info.get("interp") and not view.is_file(str(info["interp"])):
            problems.append(f"{path}: missing program loader {info['interp']}")
        dirs = [r.replace("$ORIGIN", "/" + here).replace("${ORIGIN}", "/" + here) for r in info["runpath"]]
        dirs = [d.lstrip("/") for d in dirs if d.startswith("/")]
        if path.startswith(ORCA + "/"):
            dirs = orca + dirs
        dirs += system
        for lib in info["needed"]:
            if "/" in lib:  # a path instead of a name: used as it is, with $ORIGIN
                found = view.is_file(lib.replace("$ORIGIN", "/" + here).replace("${ORIGIN}", "/" + here))
            else:
                found = any(view.is_file(f"{d}/{lib}") for d in dirs)
            if not found:
                problems.append(f"{path}: missing {lib}")
    return problems


REQUIRED = (f"{OPT}/python/bin/python3", f"{OPT}/printfarm_slicer/server.py", f"{OPT}/bin/orca-slicer",
            f"{OPT}/bin/docker-entrypoint", f"{OPT}/bin/docker-healthcheck", f"{OPT}/licenses/OrcaSlicer-LICENSE.txt",
            f"{OPT}/licenses/SOURCE-CODE.txt", f"{OPT}/licenses/ubuntu-packages.txt", f"{OPT}/profiles/BBL.json",
            f"{OPT}/profiles/Prusa.json", f"{ORCA}/bin/orca-slicer", f"{ORCA}/AppRun",
            "usr/bin/xvfb-run", "usr/bin/Xvfb", "usr/bin/xauth", "usr/bin/mcookie", "usr/bin/env",
            "etc/passwd", "etc/group", "data",
            f"{OPT}/python/lib/python{deb.PY}/site-packages/fastapi/__init__.py",
            f"{OPT}/python/lib/python{deb.PY}/site-packages/uvicorn/__init__.py",
            f"{OPT}/python/lib/python{deb.PY}/site-packages/multipart/__init__.py")


def verify(path: Path, arch: str, tag: str, allow_missing: Iterable[str] = (), lean: bool = False) -> Dict[str, int]:
    """Read the archive back without holding it in memory: digests, config and layers fit together, the required
    files
        exist, all machine code in the new layers is for the right architecture, and all the libraries it asks for exist.
    """
    want_machine = deb.MACHINE[arch][1]
    with tarfile.open(path) as t:
        members = {m.name: m for m in t.getmembers() if m.isreg()}

        def blob(digest: str) -> tarfile.TarInfo:
            return members["blobs/sha256/" + digest.split(":", 1)[1]]

        def small(name: str) -> bytes:
            return t.extractfile(members[name]).read()  # type: ignore[union-attr]

        for name, m in members.items():
            if name.startswith("blobs/sha256/"):
                h = hashlib.sha256()
                f = t.extractfile(m)
                for chunk in iter(lambda: f.read(1 << 20), b""):  # type: ignore[union-attr]
                    h.update(chunk)
                assert h.hexdigest() == name.rsplit("/", 1)[1], f"wrong digest: {name}"
        assert json.loads(small("oci-layout")) == {"imageLayoutVersion": "1.0.0"}
        index = json.loads(small("index.json"))
        assert len(index["manifests"]) == 1 and index["manifests"][0]["platform"]["architecture"] == arch
        manifest = json.loads(t.extractfile(blob(index["manifests"][0]["digest"])).read())  # type: ignore[union-attr]
        cfg = json.loads(t.extractfile(blob(manifest["config"]["digest"])).read())  # type: ignore[union-attr]
        assert cfg["architecture"] == arch and cfg["os"] == "linux"
        assert len(cfg["rootfs"]["diff_ids"]) == len(manifest["layers"])
        legacy = json.loads(small("manifest.json"))
        assert legacy[0]["RepoTags"] == [image_ref(tag, lean)]
        assert [p.rsplit("/", 1)[1] for p in legacy[0]["Layers"]] == [l["digest"][7:] for l in manifest["layers"]]
        n_base = len(read_lock()["base"]["arch"][arch]["layers"])
        view = FileView()
        elves: Dict[str, Dict[str, Any]] = {}
        own: Dict[str, tarfile.TarInfo] = {}
        elf = wrong = 0
        for i, (l, diff) in enumerate(zip(manifest["layers"], cfg["rootfs"]["diff_ids"])):
            m = blob(l["digest"])
            assert m.size == l["size"]
            raw = hashlib.sha256()
            mine = i >= n_base
            seen = []

            class _Tee:
                def __init__(self, f: Any) -> None:
                    self.f = f

                def read(self, n: int = -1) -> bytes:
                    data = self.f.read(n)
                    raw.update(data)
                    return data

            with gzip.GzipFile(fileobj=t.extractfile(m)) as gz:  # type: ignore[arg-type]
                tee = _Tee(gz)
                with tarfile.open(fileobj=tee, mode="r|") as lt:  # type: ignore[arg-type]
                    for e in lt:
                        seen.append(e)
                        if not mine:
                            continue
                        name = norm(e.name)
                        own[name] = e
                        if e.isreg() and e.size >= 64:
                            f = lt.extractfile(e)
                            head = f.read(4)  # type: ignore[union-attr]
                            if head == b"\x7fELF":
                                info = elfinfo.read(head + f.read())  # type: ignore[union-attr, operator]
                                if info is None:
                                    continue
                                elf += 1
                                if info["machine"] != want_machine:
                                    wrong += 1
                                    print(f"FEIL ARKITEKTUR: {name}", file=sys.stderr)
                                elif info["type"] in (2, 3):
                                    elves[name] = info
                            elif head in (b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe"):
                                wrong += 1
                                print(f"MAC BINARY IN THE IMAGE: {name}", file=sys.stderr)
                    while tee.read(1 << 20):
                        pass
            assert "sha256:" + raw.hexdigest() == diff, f"diff_id does not match for {l['digest']}"
            view.add_layer(seen)
    for need in REQUIRED:
        if lean and need.startswith(ORCA + "/"):
            assert view.resolve(need) is None, f"OrcaSlicer must not be included: {need}"
        else:
            assert view.resolve(need) is not None, f"missing in the image: {need}"
    if lean:
        assert view.resolve(ORCA_SPEC) is not None, f"missing in the image: {ORCA_SPEC}"
    assert own["data"].uid == UID and own["data"].mode == 0o750
    assert elf > 0 and wrong == 0, f"{wrong} files with the wrong architecture"
    problems = [p for p in check_libraries(view, elves, arch)
                if not any(re.search(a, p) for a in allow_missing)]
    for p in problems[:50]:
        print(f"BIBLIOTEK: {p}", file=sys.stderr)
    assert not problems, f"{len(problems)} manglende biblioteker (se over)"
    return {"elf": elf, "checked": len(elves), "files": len(view.entries), "layers": len(manifest["layers"])}


# --- bygget ------------------------------------------------------------------------------------------
def fetch_orca(arch: str, cache: Path, offline: bool, appimage: bool = True) -> Tuple[Optional[Path], Path]:
    """The AppImage (only for the full image) and the source code (the profiles come from it)."""
    orca = read_lock()["orcaslicer"]
    a = orca["appimage"][arch]
    folder = cache / "orcaslicer"
    app = fetch(orca["release"] + a["name"], folder / a["name"], a["sha256"], offline, a["size"]) if appimage else None
    src = fetch(orca["source"]["url"], folder / orca["source"]["name"], orca["source"]["sha256"], offline)
    return app, src


def template_values(arch: str, tag: str) -> Dict[str, str]:
    lock = read_lock()
    orca = lock["orcaslicer"]
    return {"TAG": tag, "ORCA_VERSION": orca["version"], "ORCA_TAG": orca["tag"],
            "APPIMAGE": orca["appimage"][arch]["name"], "APPIMAGE_SHA256": orca["appimage"][arch]["sha256"],
            "RELEASE_URL": orca["release"], "SOURCE_NAME": orca["source"]["name"],
            "SOURCE_SHA256": orca["source"]["sha256"], "SOURCE_URL": orca["source"]["url"],
            "PY_VERSION": deb.read_lock()["version"], "BASE_IMAGE": lock["base"]["image"],
            "BASE_DIGEST": lock["base"]["arch"][arch]["manifest"], "SNAPSHOT": lock["snapshot"]["url"]}


def build(arch: str, cache: Path, folder: Path, offline: bool, tag: str, version: str, build_id: str,
          revision: Optional[str], epoch: int, *, base: Optional[Tuple[Dict[str, Any], List[Path]]] = None,
          orca: Optional[Tuple[Path, Path]] = None, debs: Optional[List[Tuple[Dict[str, Any], Path]]] = None,
          py_tar: Optional[Path] = None, site: Optional[Path] = None,
          full: bool = True) -> Tuple[Optional[Path], Path]:
    """The images for ``arch``: the full one (only with ``full``) and the one without OrcaSlicer (for ghcr.io),
    with the same layers otherwise. A release builds only the one without (operator 2026-12-08).
        The tests give fake inputs (base, orca, debs, py_tar, site).
    """
    lock = read_lock()
    base_cfg, base_layers = base or fetch_base(arch, cache, offline)
    appimage, src = orca or fetch_orca(arch, cache, offline, appimage=full)
    debs = fetch_debs(arch, cache, offline) if debs is None else debs
    links = base_links(base_layers)
    cache.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=cache) as tmp:
        tmpd = Path(tmp)
        layers = []
        # 1. the Ubuntu packages, and the dpkg status so dpkg -l and scanners see them
        l1 = Layer(tmpd / "debs.tar.gz", epoch, links)
        status = (img.base_file(base_layers, "var/lib/dpkg/status") or b"").decode()
        for p, path in debs:
            control = add_deb(l1, path).strip()
            control = re.sub(r"^(Package: .*)$", r"\1\nStatus: install ok installed", control, count=1, flags=re.M)
            status = status.rstrip("\n") + "\n\n" + control + "\n"
        l1.file("var/lib/dpkg/status", status.encode())
        layers.append(l1.close())
        print(f"  {arch}: {len(debs)} Ubuntu-pakker ({layers[-1]['size'] >> 20} MB)", flush=True)
        # 2. OrcaSlicer, unchanged (only in the full image)
        if full:
            l2 = Layer(tmpd / "orca.tar.gz", epoch, links)
            add_appimage(l2, appimage)
            layers.append(l2.close())
            print(f"  {arch}: OrcaSlicer {lock['orcaslicer']['version']} ({layers[-1]['size'] >> 20} MB)", flush=True)
        # 3. tjenesten
        l3 = Layer(tmpd / "service.tar.gz", epoch, links)
        n = add_profiles(l3, src, ("BBL", "Prusa"))
        service_layer(l3, arch, cache, offline, base_layers, build_id, template_values(arch, tag), src, tmpd,
                      py_tar, site)
        layers.append(l3.close())
        print(f"  {arch}: the service and {n} profile files ({layers[-1]['size'] >> 20} MB)", flush=True)
        path = assemble(arch, tag, base_cfg, base_layers, layers, version, build_id, revision, epoch, folder) \
            if full else None
        lean = assemble(arch, tag, base_cfg, base_layers, [layers[0], layers[-1]], version, build_id, revision,
                        epoch, folder, lean=True)
    allow = [a["pattern"] for a in lock.get("allow_missing", [])]
    if path is not None:
        print(f"  {arch}: checking {path.name} …", flush=True)
        print(f"  {arch}: {verify(path, arch, tag, allow)}", flush=True)
    print(f"  {arch}: checking {lean.name} …", flush=True)
    print(f"  {arch}: {verify(lean, arch, tag, allow, lean=True)}", flush=True)
    return path, lean


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--arch", default="amd64,arm64")
    ap.add_argument("--cache", default=str(ROOT / "build" / "cache" / "slicer"))
    ap.add_argument("--out", default=str(ROOT / "dist"))
    ap.add_argument("--offline", action="store_true", help="Only what has already been downloaded")
    ap.add_argument("--pin", action="store_true", help="Look up the base image and packages again and write slicer.lock")
    ap.add_argument("--full", action="store_true",
                    help="Also the full image with OrcaSlicer inside (not part of a release; for delivery as a file)")
    a = ap.parse_args(argv)
    cache = Path(a.cache)
    if not has_zstd():
        if os.environ.get("PRINTFARM_SLICER_REEXEC"):
            raise SystemExit("Python 3.14 with compression.zstd is needed")
        exe = tool_python(cache, a.offline)
        os.environ["PRINTFARM_SLICER_REEXEC"] = "1"
        print(f"Restarting with {exe}", flush=True)
        os.execv(str(exe), [str(exe), "-I", str(Path(__file__).resolve()), *(argv if argv is not None else sys.argv[1:])])
    if a.pin:
        pin(cache)
        return 0
    count, sha, dirty, _epoch = deb.git_info()
    app_version = deb.deb_version(deb.upstream_version(), count, sha, deb.dev_build())
    app_tag = img.image_tag(app_version) + ("-dirty" if dirty else "")  # only the build folder's name
    # The slicer has its own version (packaging/docker/slicer.version): its tag, build id, revision and time come
    # from that file alone, never from the app's commit. When the slicer changed since that version was set, the
    # tag says so ("-unversioned"), and publish_ghcr.py refuses it.
    spec = importlib.util.spec_from_file_location("slicer_version", ROOT / "scripts" / "slicer_version.py")
    sv = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(sv)  # type: ignore[union-attr]
    tag, build_id, sha, epoch = slicer_identity(sv)
    version = sv.read()["version"]
    folder = Path(a.out) / f"printfarm-docker-{app_tag}"
    folder.mkdir(parents=True, exist_ok=True)
    for arch in a.arch.split(","):
        if arch not in deb.MACHINE:
            raise SystemExit(f"unknown architecture: {arch}")
        for p in build(arch, cache, folder, a.offline, tag, version, build_id, sha, epoch, full=a.full):
            if p is not None:
                print(f"{p} ({p.stat().st_size >> 20} MB)", flush=True)
    orca = read_lock()["orcaslicer"]
    shutil.copy2(fetch(orca["source"]["url"], cache / "orcaslicer" / orca["source"]["name"],
                       orca["source"]["sha256"], True), folder / orca["source"]["name"])
    img.bundle_files(folder, app_tag)  # compose.yaml, printfarm.env and SHA256SUMS for everything in the folder
    print(f"{folder}/SHA256SUMS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
