"""Step 8: the Docker image (packaging/docker). Built with a fake Python and a fake base image, without network.
"""
from __future__ import annotations

import gzip
import io
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DOCKER = ROOT / "packaging" / "docker"
sys.path.insert(0, str(DOCKER))
sys.path.insert(0, str(ROOT / "tests"))
import importlib.util  # noqa: E402

_spec = importlib.util.spec_from_file_location("docker_build", DOCKER / "build.py")
dbuild = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(dbuild)
from test_packaging import _python_tar, _site  # noqa: E402


def _base(tmp: Path):
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w") as t:
        for name, data in {"etc/passwd": b"root:x:0:0:root:/root:/bin/bash\n", "etc/group": b"root:x:0:\n",
                           "usr/share/zoneinfo/Europe/Oslo": b"TZif"}.items():
            ti = tarfile.TarInfo(name)
            ti.size = len(data)
            t.addfile(ti, io.BytesIO(data))
    data = raw.getvalue()
    gz = gzip.compress(data, mtime=0)
    p = tmp / ("sha256-" + dbuild.hashlib.sha256(gz).hexdigest())
    p.write_bytes(gz)
    cfg = {"architecture": "amd64", "os": "linux", "config": {"Env": ["PATH=/usr/bin:/bin"]},
           "rootfs": {"type": "layers", "diff_ids": [dbuild._digest(data)]}, "history": [{"created_by": "base"}]}
    return cfg, [p]


@pytest.fixture
def fake_lock(monkeypatch, tmp_path):
    cfg, layers = _base(tmp_path)
    lock = {"image": "docker.io/library/debian:12-slim", "arch": {a: {
        "manifest": "sha256:" + "0" * 64, "config": "sha256:" + "1" * 64,
        "layers": [{"digest": "sha256:" + layers[0].name[7:], "size": layers[0].stat().st_size}]}
        for a in ("amd64", "arm64")}}
    monkeypatch.setattr(dbuild, "read_base_lock", lambda: lock)
    return cfg, layers


def _build(tmp: Path, base, arch="amd64", machine=62, out="out"):
    tmp = tmp / ("w-" + out)
    tmp.mkdir()
    return dbuild.build(arch, tmp / "cache", tmp / out, True, "0.4.0-dev.1-gabc", "0.4.0~dev.1+gabc", "abc", "abc",
                        1_700_000_000, py_tar=_python_tar(tmp, machine), site=_site(tmp, machine), base=base)


def _image(path: Path):
    with tarfile.open(path) as t:
        files = {m.name: t.extractfile(m).read() for m in t.getmembers() if m.isreg()}
    index = json.loads(files["index.json"])
    man = json.loads(files["blobs/sha256/" + index["manifests"][0]["digest"][7:]])
    cfg = json.loads(files["blobs/sha256/" + man["config"]["digest"][7:]])
    own = tarfile.open(fileobj=io.BytesIO(gzip.decompress(files["blobs/sha256/" + man["layers"][-1]["digest"][7:]])))
    return files, index, cfg, own


def test_image_is_valid_oci_and_loadable_layout(tmp_path, fake_lock):
    path = _build(tmp_path, fake_lock)
    assert path.name == "printfarm-0.4.0-dev.1-gabc-amd64.tar"
    files, index, cfg, own = _image(path)
    assert {"oci-layout", "index.json", "manifest.json"} <= set(files)
    assert index["manifests"][0]["annotations"]["io.containerd.image.name"] == "docker.io/library/printfarm:0.4.0-dev.1-gabc"
    c = cfg["config"]
    assert c["User"] == "10001:10001" and c["Entrypoint"] == ["/opt/printfarm/bin/docker-entrypoint"]
    assert "PRINTFARM_DATA_DIR=/data" in c["Env"] and "PRINTFARM_SUPERVISED=1" in c["Env"]
    assert c["Healthcheck"]["Test"][1] == "/opt/printfarm/bin/docker-healthcheck" and "8000/tcp" in c["ExposedPorts"]
    assert len(cfg["rootfs"]["diff_ids"]) == 2 and len(cfg["history"]) == 2
    names = {m.name: m for m in own.getmembers()}
    assert names["data"].uid == 10001 and names["data"].mode == 0o750
    assert all(m.uid == 0 for n, m in names.items() if n != "data")
    for exe in ("opt/printfarm/bin/docker-entrypoint", "opt/printfarm/bin/docker-healthcheck", "usr/local/bin/printfarm"):
        assert names[exe].mode == 0o755, exe
        assert "@BUILD@" not in own.extractfile(exe).read().decode()
    assert not any(n.startswith(("lib/systemd", "etc/printfarm", "usr/bin/")) for n in names)  # only .deb
    passwd = own.extractfile("etc/passwd").read().decode()
    assert passwd.startswith("root:x:0:0:") and "printfarm:x:10001:10001:printfarm:/data:/usr/sbin/nologin" in passwd


def test_same_commit_gives_same_image(tmp_path, fake_lock):
    a = _build(tmp_path, fake_lock, out="a")
    b = _build(tmp_path, fake_lock, out="b")
    assert dbuild.deb.sha256(a) == dbuild.deb.sha256(b)


def test_wrong_architecture_is_caught(tmp_path, fake_lock):
    with pytest.raises(AssertionError):
        dbuild.build("arm64", tmp_path / "c", tmp_path / "o", True, "t", "v", "b", None, 0,
                     py_tar=_python_tar(tmp_path, 62), site=_site(tmp_path, 62), base=fake_lock)


def test_tampered_blob_is_caught(tmp_path, fake_lock):
    path = _build(tmp_path, fake_lock)
    with tarfile.open(path) as t:
        members = [(m, t.extractfile(m).read() if m.isreg() else None) for m in t.getmembers()]
    bad = tmp_path / "bad.tar"
    with tarfile.open(bad, "w") as t:
        for m, data in members:
            if m.name == "manifest.json":
                data = data.replace(b"printfarm:", b"annet:")
                m.size = len(data)
            t.addfile(m, io.BytesIO(data) if data is not None else None)
    with pytest.raises(AssertionError):
        dbuild.verify(bad, "amd64", "0.4.0-dev.1-gabc")


def test_tags():
    assert dbuild.image_tag("0.4.0~dev.94+g738d5dc") == "0.4.0-dev.94-g738d5dc"
    assert dbuild.image_tag("1.0.0") == "1.0.0"


def test_compose_and_env(tmp_path):
    folder = tmp_path / "b"
    folder.mkdir()
    (folder / "printfarm-x-amd64.tar").write_bytes(b"x")
    dbuild.bundle_files(folder, "1.2.3")
    compose = (folder / "compose.yaml").read_text()
    assert "image: printfarm:1.2.3" in compose and "@TAG@" not in compose
    main = compose.split("  slicer:")[0]
    for need in ("pull_policy: never", "restart: unless-stopped", "./data:/data", "read_only: true", "init: true",
                 "env_file: printfarm.env", "cap_drop: [ALL]"):
        assert need in main, need
    slicer = compose.split("  slicer:")[1]
    assert "profiles: [slicer]" in slicer and "pull_policy: never" in slicer
    # The full OrcaSlicer: the archive's files read only (what printfarm > archive links to), the exchange
    # folder as the only shared folder it can write to, and the image's own restart of a closed OrcaSlicer.
    gui = compose.split("  orca-gui:")[1].split("  orca-gate:")[0]
    from app.domain.orca_mirror import STORE
    assert f"- ./data/files:{STORE}:ro" in gui and 'RESTART_APP: "true"' in gui
    assert [l.split("#")[0].strip() for l in gui.splitlines() if l.strip().startswith("- ./")] == [
        "- ./orca-gui-data:/config", "- ./orca-exchange:/config/printfarm", f"- ./data/files:{STORE}:ro"]
    sums = (folder / "SHA256SUMS").read_text().splitlines()
    assert sorted(l.split("  ")[1] for l in sums) == sorted([
        "compose.ghcr.yaml", "compose.yaml", "ffmpeg.txt", "printfarm-update", "printfarm-update.path",
        "printfarm-update.service", "printfarm-x-amd64.tar", "printfarm.env", "slicer.txt",
        # A Mac or a Windows PC from a USB stick (operator 2026-12-18)
        "install-docker.sh", "install-docker.ps1", "printfarm-install-mac.command", "printfarm-install-windows.cmd",
        "compose.addons.yaml",
        # The update helper for Docker Desktop (operator 2026-12-22)
        "printfarm-update-desktop", "printfarm-update-desktop.ps1"])
    # slicer.txt names the slicer image compose.yaml asks for, and the locked AppImages (printfarm-stick reads it)
    txt = (folder / "slicer.txt").read_text()
    image = re.search(r"^SLICER_IMAGE=(.+)$", txt, re.M).group(1)
    assert f"image: {image}\n" in compose
    lock = json.loads((DOCKER / "slicer.lock").read_text())["orcaslicer"]["appimage"]
    for arch in ("amd64", "arm64"):
        assert f"APPIMAGE_{arch}={lock[arch]['name']} {lock[arch]['size']} {lock[arch]['sha256']}\n" in txt
    assert (folder / "printfarm-update").stat().st_mode & 0o111  # the helper is executable
    env = (DOCKER / "printfarm.env").read_text()
    known = set(re.findall(r"PRINTFARM_[A-Z_]+", "".join(p.read_text() for p in (ROOT / "app").rglob("*.py"))))
    assert set(re.findall(r"PRINTFARM_[A-Z_]+", env)) <= known
    assert not re.search(r"https?://(?!slicer:)", env + compose)  # no addresses on the network




def _entrypoint(tmp: Path, code: int) -> list:
    """The start-up script with a fake app that exits with ``code``."""
    fake = tmp / "fakeapp"
    fake.write_text(f"#!/bin/sh\nsleep 0.2\nexit {code}\n")
    fake.chmod(0o755)
    data = tmp / "data"
    data.mkdir(exist_ok=True)
    text = (DOCKER / "files" / "docker-entrypoint").read_text()
    text = text.replace("/opt/printfarm/python/bin/python3 -I -m uvicorn app.main:app", str(fake))
    text = text.replace("cd /opt/printfarm", f"cd {tmp}").replace("/data", str(data))
    script = tmp / "entry"
    script.write_text(text)
    return ["sh", str(script)]


def test_entrypoint_passes_exit_codes(tmp_path):
    assert subprocess.run(_entrypoint(tmp_path, 0), timeout=10).returncode == 0
    assert subprocess.run(_entrypoint(tmp_path, 3), timeout=10).returncode == 3


def test_entrypoint_holds_on_schema_too_new(tmp_path):
    log = open(tmp_path / "err.log", "wb")
    p = subprocess.Popen(_entrypoint(tmp_path, 78), stderr=log)
    time.sleep(1.5)
    assert p.poll() is None  # no restart loop: the container stays up
    p.send_signal(signal.SIGTERM)
    assert p.wait(timeout=10) == 78
    log.close()
    assert "does not restart" in (tmp_path / "err.log").read_text()


def test_entrypoint_stops_when_data_is_not_writable(tmp_path):
    cmd = _entrypoint(tmp_path, 0)
    os.chmod(tmp_path / "data", 0o500)
    try:
        r = subprocess.run(cmd, timeout=10, capture_output=True, text=True)
    finally:
        os.chmod(tmp_path / "data", 0o700)
    assert r.returncode == 1 and "chown -R 10001:10001" in r.stderr


def test_base_is_pinned():
    lock = json.loads((DOCKER / "base.lock").read_text())
    assert lock["image"].endswith("debian:12-slim")
    for arch in ("amd64", "arm64"):
        a = lock["arch"][arch]
        assert all(re.fullmatch(r"sha256:[0-9a-f]{64}", d) for d in (a["manifest"], a["config"]))
        assert a["layers"] and all(re.fullmatch(r"sha256:[0-9a-f]{64}", l["digest"]) for l in a["layers"])
