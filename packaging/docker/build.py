"""Builds the Docker image for printfarm (step 8) without Docker: an OCI archive that is loaded with ``docker
load``.

The image is debian:12-slim (locked by digest in base.lock) plus one layer with the same content as the .deb
package: its own Python 3.12 and the app in /opt/printfarm. The result is a folder that can be copied to a
machine without network:

    dist/printfarm-docker-<tag>/
        printfarm-<tag>-amd64.tar     the image for amd64 (docker load -i …)
        printfarm-<tag>-arm64.tar     the image for arm64 (Raspberry Pi 4/5, 64-bit)
        compose.yaml                  the app, and the slicer as an optional profile
        printfarm.env                 operating options
        SHA256SUMS                    sha256sum -c SHA256SUMS

Usage:  python packaging/docker/build.py [--arch amd64,arm64] [--offline] [--pyc-python <python3.12>]
        python packaging/docker/build.py --pin-base     (looks up debian:12-slim again and writes base.lock)
"""
from __future__ import annotations

import argparse
import functools
import gzip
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
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(HERE.parent / "deb"))
import build as deb  # noqa: E402  (the same Python, wheels and app content as the .deb)

UID = GID = 10001
REGISTRY = "https://registry-1.docker.io"
AUTH = "https://auth.docker.io/token?service=registry.docker.io&scope=repository:library/debian:pull"
BASE_TAG = "12-slim"
PLATFORM = {"amd64": {"architecture": "amd64", "os": "linux"},
            "arm64": {"architecture": "arm64", "os": "linux", "variant": "v8"}}
MT_MANIFEST = "application/vnd.oci.image.manifest.v1+json"
MT_CONFIG = "application/vnd.oci.image.config.v1+json"
MT_LAYER = "application/vnd.oci.image.layer.v1.tar+gzip"
ACCEPT = ", ".join(["application/vnd.oci.image.index.v1+json", MT_MANIFEST,
                    "application/vnd.docker.distribution.manifest.list.v2+json",
                    "application/vnd.docker.distribution.manifest.v2+json"])
NS = 1_000_000_000


def image_tag(version: str) -> str:
    """The Debian version (0.4.0~dev.94+g738d5dc) as a valid Docker tag (0.4.0-dev.94-g738d5dc)."""
    tag = version.replace("~", "-").replace("+", "-")
    assert re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}", tag), tag
    return tag


# --- grunnbildet -------------------------------------------------------------------------------------
def read_base_lock() -> Dict[str, Any]:
    return json.loads((HERE / "base.lock").read_text(encoding="utf-8"))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a: Any, **k: Any) -> None:  # the blob address is fetched without a token
        return None


def _get(url: str, token: Optional[str] = None, accept: Optional[str] = None) -> Tuple[bytes, Dict[str, str]]:
    req = urllib.request.Request(url)
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    if accept:
        req.add_header("Accept", accept)
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(req, timeout=120) as r:  # noqa: S310 (faste adresser)
            return r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        if e.code in (301, 302, 303, 307, 308) and e.headers.get("Location"):
            with urllib.request.urlopen(e.headers["Location"], timeout=300) as r:  # noqa: S310
                return r.read(), dict(r.headers)
        raise


def _token() -> str:
    return json.loads(_get(AUTH)[0])["token"]


def pin_base() -> Dict[str, Any]:
    """Look up debian:12-slim and write the digests for amd64 and arm64 to base.lock (needs the network)."""
    tok = _token()
    raw, _ = _get(f"{REGISTRY}/v2/library/debian/manifests/{BASE_TAG}", tok, ACCEPT)
    index = json.loads(raw)
    lock: Dict[str, Any] = {"image": f"docker.io/library/debian:{BASE_TAG}",
                            "index_digest": "sha256:" + hashlib.sha256(raw).hexdigest(), "arch": {}}
    for arch, plat in PLATFORM.items():
        m = next(m for m in index["manifests"] if all(m.get("platform", {}).get(k) == v for k, v in plat.items()))
        mraw, _ = _get(f"{REGISTRY}/v2/library/debian/manifests/{m['digest']}", tok, ACCEPT)
        man = json.loads(mraw)
        lock["arch"][arch] = {"manifest": m["digest"], "config": man["config"]["digest"],
                              "layers": [{"digest": l["digest"], "size": l["size"]} for l in man["layers"]]}
    (HERE / "base.lock").write_text(json.dumps(lock, indent=1) + "\n", encoding="utf-8")
    return lock


def _check(data: bytes, digest: str) -> None:
    got = "sha256:" + hashlib.sha256(data).hexdigest()
    if got != digest:
        raise SystemExit(f"wrong checksum: {got} (expected {digest})")


def fetch_base(arch: str, cache: Path, offline: bool) -> Tuple[Dict[str, Any], List[Path]]:
    """The base image's config and layers from the cache, fetched when needed. Everything is checked against
    base.lock.
    """
    pin = read_base_lock()["arch"][arch]
    folder = cache / "debian"
    folder.mkdir(parents=True, exist_ok=True)
    tok: Optional[str] = None
    paths = []
    for digest in [pin["config"], *[l["digest"] for l in pin["layers"]]]:
        p = folder / digest.replace(":", "-")
        if not p.exists():
            if offline:
                raise SystemExit(f"missing {p} (without --offline the base image is downloaded)")
            tok = tok or _token()
            print(f"Downloading debian:{BASE_TAG} {arch} {digest[:19]} …", flush=True)
            data, _ = _get(f"{REGISTRY}/v2/library/debian/blobs/{digest}", tok)
            _check(data, digest)
            p.write_bytes(data)
        _check(p.read_bytes(), digest)
        paths.append(p)
    return json.loads(paths[0].read_bytes()), paths[1:]


def base_file(layers: List[Path], name: str) -> Optional[bytes]:
    """The latest version of a file in the base image's layers (for /etc/passwd and /etc/group)."""
    found = None
    for p in layers:
        with tarfile.open(p, "r:gz") as t:
            for m in t.getmembers():
                if m.name.lstrip("./") == name and m.isreg():
                    found = t.extractfile(m).read()
    return found


def base_has(layers: List[Path], name: str) -> bool:
    for p in layers:
        with tarfile.open(p, "r:gz") as t:
            if any(n.lstrip("./") == name for n in t.getnames()):
                return True
    return False


# --- the app's layer --------------------------------------------------------------------------------------
def stage(arch: str, build_id: str, py_tar: Path, site: Path, dest: Path, layers: List[Path],
          pyc_python: Optional[str]) -> None:
    """The same /opt/printfarm as the .deb, plus the start-up script, command line, user and data folder."""
    tmp = dest.parent / "deb-root"
    deb.stage(arch, build_id, py_tar, site, tmp)
    shutil.move(str(tmp / "opt"), str(dest / "opt"))
    shutil.rmtree(tmp)
    opt = dest / "opt" / "printfarm"
    deb.write_release(opt, arch, "docker")
    # The slicer this version belongs with (app/slicer_update.py): the app compares, the update helper switches to it
    shutil.copy2(HERE / "slicer.version", opt / "slicer.version")
    for name in ("docker-entrypoint", "docker-healthcheck", "orca-gate"):
        (opt / "bin" / name).write_text((HERE / "files" / name).read_text(encoding="utf-8").replace("@BUILD@", build_id),
                                        encoding="utf-8")
    (dest / "usr" / "local" / "bin").mkdir(parents=True)
    (dest / "usr" / "local" / "bin" / "printfarm").write_text(
        (HERE / "files" / "printfarm").read_text(encoding="utf-8").replace("@BUILD@", build_id), encoding="utf-8")
    etc = dest / "etc"
    etc.mkdir()
    for name, line in (("passwd", f"printfarm:x:{UID}:{GID}:printfarm:/data:/usr/sbin/nologin\n"),
                       ("group", f"printfarm:x:{GID}:\n")):
        old = base_file(layers, f"etc/{name}")
        if old is None:
            raise SystemExit(f"/etc/{name} not found in the base image")
        text = old.decode()
        if not text.endswith("\n"):
            text += "\n"
        (etc / name).write_text(text + line, encoding="utf-8")
    (dest / "data").mkdir()
    if pyc_python:  # precompiled bytecode, since the image runs read-only
        ver = subprocess.run([pyc_python, "-I", "-c", "import sys; print('%d.%d' % sys.version_info[:2])"],
                             capture_output=True, text=True, check=True).stdout.strip()
        if ver != deb.PY:
            raise SystemExit(f"--pyc-python is Python {ver}, but the image has {deb.PY}")
        lib = f"lib/python{deb.PY}"
        for sub in ("app", f"python/{lib}"):  # errors in single files (for example templates for lib2to3) do not stop the build
            subprocess.run([pyc_python, "-I", "-m", "compileall", "-q", "-j", "0", "--invalidation-mode",
                            "unchecked-hash", "-d", f"/opt/printfarm/{sub}", str(opt / sub)],
                           check=False, stdout=subprocess.DEVNULL)


EXEC_EXTRA = re.compile(r"^(opt/printfarm/bin/[^/]+|usr/local/bin/printfarm)$")


def layer_tar(root: Path, epoch: int) -> bytes:
    """An uncompressed layer with fixed owners and times, so the same commit gives the same layer."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as t:
        for rel, path in deb.walk(root):
            if not rel:
                continue
            ti = t.gettarinfo(str(path), arcname=rel)
            ti.uid = ti.gid = 0
            ti.uname = ti.gname = "root"
            ti.mtime = epoch
            ti.pax_headers = {}
            if rel == "data":
                ti.uid, ti.gid, ti.uname, ti.gname, ti.mode = UID, GID, "printfarm", "printfarm", 0o750
                t.addfile(ti)
            elif ti.isreg():
                ti.mode = 0o755 if EXEC_EXTRA.match(rel) else deb._mode(rel, path)
                with open(path, "rb") as f:
                    t.addfile(ti, f)
            else:
                if ti.isdir():
                    ti.mode = 0o755
                t.addfile(ti)
    return buf.getvalue()


def _gzip(data: bytes) -> bytes:
    out = io.BytesIO()
    with gzip.GzipFile(fileobj=out, mode="wb", compresslevel=9, mtime=0) as g:
        g.write(data)
    return out.getvalue()


@functools.lru_cache(maxsize=None)
def source_url() -> Optional[str]:
    """The repo the image is built from (https://github.com/owner/name), from ``origin``. On ghcr.io the label
        org.opencontainers.image.source ties the package to the repo, so those with access to the repo can fetch the image.
    """
    try:
        url = subprocess.run(["git", "-C", str(ROOT), "remote", "get-url", "origin"], capture_output=True,
                             text=True, check=True).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None
    m = re.match(r"^(?:git@github\.com:|https://github\.com/)([\w.-]+)/([\w.-]+?)(?:\.git)?/?$", url)
    return f"https://github.com/{m.group(1)}/{m.group(2)}" if m else None


def _digest(data: bytes) -> str:
    return "sha256:" + hashlib.sha256(data).hexdigest()


def image_config(base_cfg: Dict[str, Any], arch: str, diff_id: str, version: str, build_id: str,
                 revision: Optional[str], epoch: int) -> Dict[str, Any]:
    from datetime import datetime, timezone
    created = datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    base_env = [e for e in base_cfg.get("config", {}).get("Env", []) if e.startswith("PATH=")]
    cfg = {
        "created": created, "architecture": arch, "os": "linux",
        "config": {
            "User": f"{UID}:{GID}",
            "Env": base_env + ["LANG=C.UTF-8", "PRINTFARM_DATA_DIR=/data", "PRINTFARM_HOST=0.0.0.0",
                               "PRINTFARM_PORT=8000", "PRINTFARM_SUPERVISED=1", f"PRINTFARM_BUILD={build_id}",
                               "PYTHONDONTWRITEBYTECODE=1"],
            "Entrypoint": ["/opt/printfarm/bin/docker-entrypoint"],
            "WorkingDir": "/opt/printfarm",
            "ExposedPorts": {"8000/tcp": {}},
            "Volumes": {"/data": {}},
            "StopSignal": "SIGTERM",
            "Healthcheck": {"Test": ["CMD", "/opt/printfarm/bin/docker-healthcheck"], "Interval": 30 * NS,
                            "Timeout": 5 * NS, "StartPeriod": 60 * NS, "Retries": 3},
            "Labels": {"org.opencontainers.image.title": "printfarm",
                       "org.opencontainers.image.version": version,
                       "org.opencontainers.image.revision": revision or "unknown",
                       "org.opencontainers.image.base.name": read_base_lock()["image"],
                       "org.opencontainers.image.base.digest": read_base_lock()["arch"][arch]["manifest"],
                       **({"org.opencontainers.image.source": src} if (src := source_url()) else {})},
        },
        "rootfs": {"type": "layers", "diff_ids": list(base_cfg["rootfs"]["diff_ids"]) + [diff_id]},
        "history": list(base_cfg.get("history", [])) + [{"created": created, "created_by": "packaging/docker/build.py",
                                                          "comment": f"printfarm {version}"}],
    }
    if arch == "arm64":
        cfg["variant"] = "v8"
    return cfg


def assemble(arch: str, tag: str, base_cfg: Dict[str, Any], base_layers: List[Path], layer: bytes,
             version: str, build_id: str, revision: Optional[str], epoch: int, out: Path) -> Path:
    """Write the OCI archive (oci-layout + index.json) with manifest.json in addition, so both new and older
        Docker versions can load it with ``docker load``.
    """
    gz = _gzip(layer)
    diff_id, layer_digest = _digest(layer), _digest(gz)
    cfg = json.dumps(image_config(base_cfg, arch, diff_id, version, build_id, revision, epoch),
                     separators=(",", ":"), sort_keys=True).encode()
    pin = read_base_lock()["arch"][arch]
    layers = [{"mediaType": MT_LAYER, "digest": l["digest"], "size": l["size"]} for l in pin["layers"]]
    layers.append({"mediaType": MT_LAYER, "digest": layer_digest, "size": len(gz)})
    manifest = json.dumps({"schemaVersion": 2, "mediaType": MT_MANIFEST,
                           "config": {"mediaType": MT_CONFIG, "digest": _digest(cfg), "size": len(cfg)},
                           "layers": layers}, separators=(",", ":")).encode()
    ref = f"printfarm:{tag}"
    index = {"schemaVersion": 2, "mediaType": "application/vnd.oci.image.index.v1+json",
             "manifests": [{"mediaType": MT_MANIFEST, "digest": _digest(manifest), "size": len(manifest),
                            "platform": PLATFORM[arch],
                            "annotations": {"io.containerd.image.name": f"docker.io/library/{ref}",
                                            "org.opencontainers.image.ref.name": tag}}]}
    blobs: List[Tuple[str, bytes]] = [(_digest(cfg), cfg), (_digest(manifest), manifest)]
    for p in base_layers:
        blobs.append(("sha256:" + p.name.split("-", 1)[1], p.read_bytes()))
    blobs.append((layer_digest, gz))
    legacy = [{"Config": "blobs/sha256/" + _digest(cfg)[7:], "RepoTags": [ref],
               "Layers": ["blobs/sha256/" + l["digest"][7:] for l in layers]}]
    out.mkdir(parents=True, exist_ok=True)
    path = out / f"printfarm-{tag}-{arch}.tar"
    with tarfile.open(path, "w", format=tarfile.PAX_FORMAT) as t:
        def add(name: str, data: bytes, mode: int = 0o644) -> None:
            ti = tarfile.TarInfo(name)
            ti.size, ti.mtime, ti.mode = len(data), epoch, mode
            t.addfile(ti, io.BytesIO(data))
        for d in ("blobs", "blobs/sha256"):
            ti = tarfile.TarInfo(d)
            ti.type, ti.mode, ti.mtime = tarfile.DIRTYPE, 0o755, epoch
            t.addfile(ti)
        for digest, data in blobs:
            add("blobs/sha256/" + digest[7:], data)
        add("oci-layout", b'{"imageLayoutVersion":"1.0.0"}')
        add("index.json", json.dumps(index, separators=(",", ":")).encode())
        add("manifest.json", json.dumps(legacy, separators=(",", ":")).encode())
    return path


# --- check of the finished image ------------------------------------------------------------------------
def verify(path: Path, arch: str, tag: str) -> Dict[str, int]:
    """Read the archive back: all digests match, the layers fit together with the config, the required files
    exist
        and all machine code in the app's layer is for the right architecture.
    """
    with tarfile.open(path) as t:
        files = {m.name: t.extractfile(m).read() for m in t.getmembers() if m.isreg()}
    for name, data in files.items():
        if name.startswith("blobs/sha256/"):
            assert hashlib.sha256(data).hexdigest() == name.rsplit("/", 1)[1], f"wrong digest: {name}"
    blob = lambda d: files["blobs/sha256/" + d.split(":", 1)[1]]  # noqa: E731
    assert json.loads(files["oci-layout"]) == {"imageLayoutVersion": "1.0.0"}
    index = json.loads(files["index.json"])
    assert len(index["manifests"]) == 1 and index["manifests"][0]["platform"]["architecture"] == arch
    manifest = json.loads(blob(index["manifests"][0]["digest"]))
    cfg = json.loads(blob(manifest["config"]["digest"]))
    assert cfg["architecture"] == arch and cfg["os"] == "linux"
    assert len(cfg["rootfs"]["diff_ids"]) == len(manifest["layers"])
    for l, diff in zip(manifest["layers"], cfg["rootfs"]["diff_ids"]):
        raw = gzip.decompress(blob(l["digest"]))
        assert len(blob(l["digest"])) == l["size"]
        assert _digest(raw) == diff, f"diff_id does not match for {l['digest']}"
    legacy = json.loads(files["manifest.json"])
    assert legacy[0]["RepoTags"] == [f"printfarm:{tag}"]
    assert [p.rsplit("/", 1)[1] for p in legacy[0]["Layers"]] == [l["digest"][7:] for l in manifest["layers"]]
    own = tarfile.open(fileobj=io.BytesIO(gzip.decompress(blob(manifest["layers"][-1]["digest"]))))
    names = {m.name: m for m in own.getmembers()}
    for need in ("opt/printfarm/python/bin/python3", "opt/printfarm/app/main.py", "opt/printfarm/bin/docker-entrypoint",
                 "opt/printfarm/bin/docker-healthcheck", "usr/local/bin/printfarm", "etc/passwd", "etc/group", "data",
                 f"opt/printfarm/python/lib/python{deb.PY}/site-packages/fastapi/__init__.py"):
        assert need in names, need
    assert names["data"].uid == UID and names["data"].mode == 0o750
    assert b"printfarm:x:10001:10001:" in own.extractfile("etc/passwd").read()
    assert b"root:x:0:0:" in own.extractfile("etc/passwd").read()
    want = deb.MACHINE[arch][1]
    elf = wrong = 0
    for m in own.getmembers():
        if not m.isreg() or m.size < 64:
            continue
        head = own.extractfile(m).read(20)
        if head[:4] == b"\x7fELF":
            elf += 1
            if int.from_bytes(head[18:20], "little") != want:
                wrong += 1
                print(f"FEIL ARKITEKTUR: {m.name}", file=sys.stderr)
        elif head[:4] in (b"\xcf\xfa\xed\xfe", b"\xca\xfe\xba\xbe"):
            wrong += 1
            print(f"MAC BINARY IN THE IMAGE: {m.name}", file=sys.stderr)
    assert elf > 0 and wrong == 0, f"{wrong} files with the wrong architecture"
    return {"elf": elf, "files": len(names), "layers": len(manifest["layers"])}


def slicer_txt() -> str:
    """What printfarm-stick fetches for automatic slicing without internet, and what the installer checks it
    against: the slicer image on ghcr.io (its own version, slicer.version) and the locked OrcaSlicer AppImage per
    architecture (slicer.lock). Plain lines, so that sh and PowerShell read it without a JSON tool."""
    version = json.loads((HERE / "slicer.version").read_text(encoding="utf-8"))["version"]
    orca = json.loads((HERE / "slicer.lock").read_text(encoding="utf-8"))["orcaslicer"]
    lines = ["# Automatic slicing without internet: read by printfarm-stick and printfarm-install-linux.sh.",
             f"SLICER_IMAGE=ghcr.io/graabror/printfarm-slicer:{version}",
             f"ORCA_VERSION={orca['version']}",
             f"ORCA_RELEASE={orca['release']}"]
    images = json.loads((HERE / "slicer.version").read_text(encoding="utf-8")).get("images") or {}
    for arch in ("amd64", "arm64"):
        a = orca["appimage"][arch]
        lines.append(f"APPIMAGE_{arch}={a['name']} {a['size']} {a['sha256']}")
        # The slicer image's ID for this processor (scripts/slicer_version.py pin): only that image is taken.
        if images.get(arch):
            lines.append(f"SLICER_IMAGE_ID_{arch}={images[arch]}")
    return "\n".join(lines) + "\n"


def ffmpeg_txt() -> str:
    """The camera add-on (ffmpeg.lock): what the installer and printfarm-stick fetch, and what they check it against.
    The archive's checksum and that of the program inside it. Plain lines, as slicer.txt."""
    lock = json.loads((HERE / "ffmpeg.lock").read_text(encoding="utf-8"))
    lines = ["# The camera add-on (ffmpeg): read by printfarm-stick and printfarm-install-linux.sh.",
             f"FFMPEG_VERSION={lock['version']}", f"FFMPEG_RELEASE={lock['release']}",
             f"FFMPEG_SOURCE={lock['source']}", f"FFMPEG_BUILD_SOURCE={lock['build_source']}",
             f"FFMPEG_LICENCE={lock['licence']}"]
    for arch in ("amd64", "arm64"):
        a = lock["archive"][arch]
        lines.append(f"FFMPEG_{arch}={a['name']} {a['size']} {a['sha256']} {a['ffmpeg_sha256']}")
    return "\n".join(lines) + "\n"


def bundle_files(folder: Path, tag: str) -> None:
    (folder / "compose.yaml").write_text((HERE / "compose.yaml").read_text(encoding="utf-8").replace("@TAG@", tag),
                                         encoding="utf-8")
    shutil.copy2(HERE / "printfarm.env", folder / "printfarm.env")
    shutil.copy2(HERE / "compose.ghcr.yaml", folder / "compose.ghcr.yaml")  # setup with pull from ghcr.io
    shutil.copy2(HERE / "compose.addons.yaml", folder / "compose.addons.yaml")  # its camera and full OrcaSlicer
    # A Mac or a Windows PC with Docker Desktop, from a USB stick (operator 2026-12-18): the installers of the one-line
    # way, run with the stick as their source, and the files to double-click, which printfarm-stick puts at the top.
    for name in ("install-docker.sh", "install-docker.ps1"):
        shutil.copy2(HERE / name, folder / name)
    for name in ("printfarm-install-mac.command", "printfarm-install-windows.cmd"):
        shutil.copy2(HERE.parent / "usb" / name, folder / name)
    for name in ("printfarm-update", "printfarm-update.path", "printfarm-update.service"):
        shutil.copy2(HERE / ("files" if name == "printfarm-update" else "systemd") / name, folder / name)
    (folder / "printfarm-update").chmod(0o755)
    # The update helper for Docker Desktop, which install-docker.sh and .ps1 set up from here (docs/operations/update.md)
    for name in ("printfarm-update-desktop", "printfarm-update-desktop.ps1"):
        shutil.copy2(HERE / "files" / name, folder / name)
    (folder / "printfarm-update-desktop").chmod(0o755)
    (folder / "slicer.txt").write_text(slicer_txt(), encoding="utf-8")
    (folder / "ffmpeg.txt").write_text(ffmpeg_txt(), encoding="utf-8")
    sums = [f"{deb.sha256(p)}  {p.name}" for p in sorted(folder.iterdir())
            if p.is_file() and p.name != "SHA256SUMS"]
    (folder / "SHA256SUMS").write_text("\n".join(sums) + "\n", encoding="utf-8")


def build(arch: str, cache: Path, folder: Path, offline: bool, tag: str, version: str, build_id: str,
          revision: Optional[str], epoch: int, pyc_python: Optional[str] = None, py_tar: Optional[Path] = None,
          site: Optional[Path] = None, base: Optional[Tuple[Dict[str, Any], List[Path]]] = None) -> Path:
    base_cfg, base_layers = base or fetch_base(arch, cache, offline)
    if not base_has(base_layers, "usr/share/zoneinfo/Europe/Oslo"):
        print("Warning: the base image has no time zones (tzdata); TZ in printfarm.env has no effect", file=sys.stderr)
    with tempfile.TemporaryDirectory() as tmp:
        tmpd = Path(tmp)
        py_tar = py_tar or deb.fetch_python(arch, cache, offline)
        if site is None:
            site = tmpd / "site"
            deb.wheels(arch, cache, offline, site)
        root = tmpd / "root"
        root.mkdir()
        stage(arch, build_id, py_tar, site, root, base_layers, pyc_python)
        layer = layer_tar(root, epoch)
    path = assemble(arch, tag, base_cfg, base_layers, layer, version, build_id, revision, epoch, folder)
    verify(path, arch, tag)
    return path


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--arch", default="amd64,arm64")
    ap.add_argument("--cache", default=str(ROOT / "build" / "cache"))
    ap.add_argument("--out", default=str(ROOT / "dist"))
    ap.add_argument("--offline", action="store_true", help="Only what has already been downloaded")
    ap.add_argument("--pyc-python", help="Python 3.12 that makes precompiled bytecode (recommended; the image is read-only)")
    ap.add_argument("--pin-base", action="store_true", help="Look up debian:12-slim again and write base.lock")
    a = ap.parse_args(argv)
    if a.pin_base:
        print(json.dumps(pin_base(), indent=1))
        return 0
    count, sha, dirty, epoch = deb.git_info()
    version = deb.deb_version(deb.upstream_version(), count, sha, deb.dev_build())
    tag = image_tag(version) + ("-dirty" if dirty else "")
    build_id = f"{sha or 'unknown'}{'-dirty' if dirty else ''}"
    folder = Path(a.out) / f"printfarm-docker-{tag}"
    if folder.exists():
        shutil.rmtree(folder)
    for arch in a.arch.split(","):
        if arch not in deb.MACHINE:
            raise SystemExit(f"unknown architecture: {arch}")
        p = build(arch, Path(a.cache), folder, a.offline, tag, version, build_id, sha, epoch, a.pyc_python)
        print(f"{p} ({p.stat().st_size // 1048576} MB)")
    bundle_files(folder, tag)
    print(f"{folder}/SHA256SUMS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
