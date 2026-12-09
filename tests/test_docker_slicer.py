"""The slicer image (packaging/docker/build_slicer.py). Built with a fake AppImage, fake Ubuntu packages, a fake
Python and a fake base image, without network and without zstd.
"""
from __future__ import annotations

import gzip
import hashlib
import importlib.util
import io
import json
import lzma
import os
import re
import struct
import subprocess
import sys
import tarfile
import zlib
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DOCKER = ROOT / "packaging" / "docker"
sys.path.insert(0, str(ROOT / "tests"))
_spec = importlib.util.spec_from_file_location("build_slicer", DOCKER / "build_slicer.py")
bs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(bs)
squashfs, elfinfo = bs.squashfs, bs.elfinfo
from test_packaging import _python_tar, _site  # noqa: E402

TAG = "0.4.0-dev.1-gabc"


# --- falske ELF-filer --------------------------------------------------------------------------------
def make_elf(machine=62, needed=(), soname=None, runpath=None, interp=None, e_type=3) -> bytes:
    """The smallest ELF with PT_LOAD, PT_DYNAMIC (NEEDED, SONAME, RUNPATH, STRTAB) and possibly PT_INTERP."""
    strtab = bytearray(b"\0")

    def s(text):
        off = len(strtab)
        strtab.extend(text.encode() + b"\0")
        return off
    dyn = [(1, s(n)) for n in needed]
    if soname:
        dyn.append((14, s(soname)))
    if runpath:
        dyn.append((29, s(runpath)))
    phnum = 3 if interp else 2
    ph_off = 64
    interp_off = ph_off + 56 * phnum
    interp_b = (interp.encode() + b"\0") if interp else b""
    str_off = interp_off + len(interp_b)
    dyn_off = str_off + len(strtab)
    dyn.append((5, str_off))  # STRTAB: virtuell adresse = filposisjon (vaddr 0)
    dyn.append((0, 0))
    dyn_b = b"".join(struct.pack("<qQ", t, v) for t, v in dyn)
    total = dyn_off + len(dyn_b)
    head = b"\x7fELF\x02\x01\x01" + b"\0" * 9 + struct.pack("<HHIQQQIHHHHHH", e_type, machine, 1, 0, ph_off, 0, 0,
                                                             64, 56, phnum, 64, 0, 0)
    phs = struct.pack("<IIQQQQQQ", 1, 5, 0, 0, 0, total, total, 0x1000)
    phs += struct.pack("<IIQQQQQQ", 2, 6, dyn_off, dyn_off, dyn_off, len(dyn_b), len(dyn_b), 8)
    if interp:
        phs += struct.pack("<IIQQQQQQ", 3, 4, interp_off, interp_off, interp_off, len(interp_b), len(interp_b), 1)
    return head + phs + interp_b + bytes(strtab) + dyn_b


def test_elfinfo_reads_needed_soname_runpath_interp():
    data = make_elf(183, ["libc.so.6", "libgtk-3.so.0"], "libx.so.1", "$ORIGIN/../lib", "/lib/ld-linux-aarch64.so.1")
    info = elfinfo.read(data)
    assert info["machine"] == 183 and info["needed"] == ["libc.so.6", "libgtk-3.so.0"]
    assert info["soname"] == "libx.so.1" and info["runpath"] == ["$ORIGIN/../lib"]
    assert info["interp"] == "/lib/ld-linux-aarch64.so.1"
    assert elfinfo.read(b"#!/bin/sh\n" + b"\0" * 80) is None


# --- fake squashfs (gzip) and AppImage ---------------------------------------------------------------
def make_squashfs(tree: dict, block_size=4096) -> bytes:
    """A small squashfs 4.0 with gzip, without fragments. ``tree``: name → bytes, dict (folder) or ("link",
    target).
        Metadata is stored uncompressed, the data both compressed and uncompressed.
    """
    data = bytearray(96)
    inodes = bytearray()
    dirs = bytearray()
    counter = [0]

    def meta(buf):
        assert len(buf) <= 8192
        return struct.pack("<H", 0x8000 | len(buf)) + bytes(buf)

    def add(node, mode):
        counter[0] += 1
        num = counter[0]
        if isinstance(node, bytes):
            start = len(data)
            sizes = []
            for i in range(0, len(node), block_size):
                chunk = node[i:i + block_size]
                comp = zlib.compress(chunk)
                if i == 0 and len(comp) < len(chunk):
                    data.extend(comp)
                    sizes.append(len(comp))
                else:
                    data.extend(chunk)
                    sizes.append(len(chunk) | 0x1000000)
            off = len(inodes)
            inodes.extend(struct.pack("<HHHHII", 2, mode, 0, 0, 0, num))
            inodes.extend(struct.pack("<IIII", start, 0xFFFFFFFF, 0, len(node)) + struct.pack(f"<{len(sizes)}I", *sizes))
            return off, num, 2
        if isinstance(node, tuple):
            target = node[1].encode()
            off = len(inodes)
            inodes.extend(struct.pack("<HHHHII", 3, 0o777, 0, 0, 0, num) + struct.pack("<II", 1, len(target)) + target)
            return off, num, 3
        children = [(name,) + add(child, 0o755 if isinstance(child, (dict, tuple)) or name.endswith((".sh", "-slicer"))
                                  else 0o644) for name, child in sorted(node.items())]
        listing = bytearray()
        if children:
            base = children[0][2]
            listing += struct.pack("<IIi", len(children) - 1, 0, base)
            for name, ioff, inum, kind in children:
                listing += struct.pack("<HhHH", ioff, inum - base, kind, len(name) - 1) + name.encode()
        doff = len(dirs)
        dirs.extend(listing)
        off = len(inodes)
        inodes.extend(struct.pack("<HHHHII", 1, 0o755, 0, 0, 0, num))
        inodes.extend(struct.pack("<IIHHI", 0, 2, len(listing) + 3, doff, 0))
        return off, num, 1

    root_off, _, _ = add(tree, 0o755)
    inode_table = len(data)
    data.extend(meta(inodes))
    dir_table = len(data)
    data.extend(meta(dirs))
    id_table = len(data)
    data.extend(struct.pack("<Q", len(data) + 8) + meta(struct.pack("<I", 0)))
    none = 0xFFFFFFFFFFFFFFFF
    data[:96] = struct.pack("<IIIIIHHHHHHQQQQQQQQ", 0x73717368, counter[0], 0, block_size, 0, 1, 12, 0, 1, 4, 0,
                            root_off, len(data), id_table, none, inode_table, dir_table, none, none)
    return bytes(data)


def make_appimage(tree: dict) -> bytes:
    """An ELF header without sections (e_shoff=64, no sections) and squashfs right after, the way AppImages are
    built.
    """
    head = b"\x7fELF\x02\x01\x01" + b"\0" * 9 + struct.pack("<HHIQQQIHHHHHH", 2, 62, 1, 0, 0, 64, 0, 64, 56, 0, 64, 0, 0)
    return head + make_squashfs(tree)


def test_squashfs_reads_appimage_tree(tmp_path):
    big = bytes(range(256)) * 40  # 10 240 byte: tre blokker
    img = tmp_path / "x.AppImage"
    img.write_bytes(make_appimage({"AppRun": b"#!/bin/sh\n", "bin": {"orca-slicer": big},
                                   ".DirIcon": ("link", "icon.png"), "empty": {}, "icon.png": b"png"}))
    out = tmp_path / "out"
    counts = squashfs.extract(img, out)
    assert counts == {"files": 3, "dirs": 2, "symlinks": 1, "skipped": 0, "bytes": len(big) + 13}
    assert (out / "bin" / "orca-slicer").read_bytes() == big
    assert os.access(out / "bin" / "orca-slicer", os.X_OK) and not os.access(out / "icon.png", os.X_OK)
    assert os.readlink(out / ".DirIcon") == "icon.png" and (out / "empty").is_dir()


def test_squashfs_rejects_other_data(tmp_path):
    p = tmp_path / "x"
    p.write_bytes(b"\0" * 200)
    with pytest.raises(SystemExit):
        squashfs.extract(p, tmp_path / "o")


# --- Debian versions and dependencies ---------------------------------------------------------------
@pytest.mark.parametrize("a,b,want", [
    ("1.0", "1.0", 0), ("1.0", "1.1", -1), ("1.10", "1.9", 1), ("1:0.1", "2.0", 1), ("1.0~rc1", "1.0", -1),
    ("2.39-0ubuntu8.6", "2.39-0ubuntu8", 1), ("1.0-1", "1.0-1build1", -1), ("1.0+dfsg", "1.0", 1),
    ("3.0.13-0ubuntu3.5", "3.0.13-0ubuntu3.10", -1), ("0.9", "0.9~", 1)])
def test_version_compare(a, b, want):
    assert bs.version_cmp(a, b) == want


def test_parse_deps_handles_alternatives_versions_and_arch():
    assert bs.parse_deps("libc6 (>= 2.38), a | b:any (<< 3), python3:any") == [
        [("libc6", ">=", "2.38")], [("a", None, None), ("b", "<<", "3")], [("python3", None, None)]]


def _st(name, version="1.0", depends="", provides="", pre=""):
    st = {"Package": name, "Version": version, "Filename": f"pool/{name}.deb", "SHA256": "0" * 64, "Size": "1"}
    if depends:
        st["Depends"] = depends
    if provides:
        st["Provides"] = provides
    if pre:
        st["Pre-Depends"] = pre
    return st


def test_resolve_follows_depends_alternatives_provides_and_upgrades():
    uni = bs.Universe([
        _st("app", depends="liba (>= 2), virt, x | y, libc6 (>= 2.39)"),
        _st("liba", "1.0"), _st("liba", "2.1", depends="libc6"),
        _st("impl", provides="virt (= 1)"), _st("x", depends="xdep"), _st("xdep"), _st("y"),
        _st("libc6", "2.39-0ubuntu8.6"), _st("unused")])
    installed = bs.installed_packages("Package: libc6\nStatus: install ok installed\nVersion: 2.39-0ubuntu8\n\n"
                                      "Package: y\nStatus: deinstall ok config-files\nVersion: 1.0\n")
    got = {st["Package"]: st["Version"] for st in bs.resolve(["app"], uni, installed)}
    # libc6 in the base image is too old for app (>= 2.39 is enough, but liba needs only libc6), y is not
    # installed
    assert got == {"app": "1.0", "liba": "2.1", "impl": "1.0", "x": "1.0", "xdep": "1.0"}
    uni2 = bs.Universe([_st("app", depends="libc6 (>= 2.39-0ubuntu8.6)"), _st("libc6", "2.39-0ubuntu8.6")])
    assert [st["Package"] for st in bs.resolve(["app"], uni2, installed)] == ["app", "libc6"]
    with pytest.raises(SystemExit, match="not found: nope"):
        bs.resolve(["nope"], uni, installed)


def test_parse_stanzas_keeps_continuation_lines():
    sts = bs.parse_stanzas("Package: a\nDescription: x\n more\n\nPackage: b\nVersion: 1\n")
    assert sts[0]["Description"] == "x\n more" and sts[1]["Version"] == "1"


# --- layers and file system --------------------------------------------------------------------------------
def test_layer_paths_follow_symlinks_in_base(tmp_path):
    layer = bs.Layer(tmp_path / "l.tar.gz", 0, {"lib": "usr/lib", "bin": "usr/bin", "var/run": "run"})
    assert layer.canon("./lib/x86_64-linux-gnu/libx.so.1") == "usr/lib/x86_64-linux-gnu/libx.so.1"
    assert layer.canon("var/run/dbus/") == "run/dbus" and layer.canon("./lib/") == "usr/lib"
    assert layer.canon("usr/lib/a") == "usr/lib/a"
    layer.symlink("./lib", "usr/lib")  # exists in the base image: skipped
    layer.dir("./lib/udev")
    layer.file("./bin/xvfb-run", b"#!/bin/sh\n", 0o4755)
    info = layer.close()
    with tarfile.open(info["path"]) as t:
        names = {m.name: m for m in t.getmembers()}
    assert set(names) == {"usr", "usr/lib", "usr/lib/udev", "usr/bin", "usr/bin/xvfb-run"}
    assert names["usr/bin/xvfb-run"].mode == 0o755  # setuid fjernes
    raw = gzip.decompress(info["path"].read_bytes())
    assert info["diff_id"] == "sha256:" + hashlib.sha256(raw).hexdigest()
    with pytest.raises(SystemExit):
        layer.canon("usr/../etc/passwd")


def test_fileview_resolves_links_and_finds_libraries():
    v = bs.FileView()

    def ti(name, kind="file", link=""):
        t = tarfile.TarInfo(name)
        t.type = {"file": tarfile.REGTYPE, "dir": tarfile.DIRTYPE, "sym": tarfile.SYMTYPE}[kind]
        t.linkname = link
        return t
    v.add_layer([ti("usr", "dir"), ti("usr/lib", "dir"), ti("lib", "sym", "usr/lib"), ti("lib64", "sym", "usr/lib64"),
                 ti("usr/lib64", "dir"), ti("usr/lib64/ld-linux-x86-64.so.2", "sym", "../lib/x86_64-linux-gnu/ld.so"),
                 ti("usr/lib/x86_64-linux-gnu", "dir"), ti("usr/lib/x86_64-linux-gnu/ld.so"),
                 ti("usr/lib/x86_64-linux-gnu/libc.so.6"), ti("usr/lib/x86_64-linux-gnu/libold.so.1")])
    v.add_layer([ti("usr/lib/x86_64-linux-gnu/.wh.libold.so.1")]
                + [ti(d, "dir") for d in ("opt", "opt/orcaslicer", "opt/orcaslicer/lib", "opt/orcaslicer/lib/orca-runtime",
                                          "opt/orcaslicer/bin")]
                + [ti("opt/orcaslicer/lib/orca-runtime/libz.so.1"),
                 ti("opt/orcaslicer/bin/orca-slicer")])
    assert v.resolve("/lib64/ld-linux-x86-64.so.2") == "usr/lib/x86_64-linux-gnu/ld.so"
    assert v.is_file("lib/x86_64-linux-gnu/libc.so.6") and not v.resolve("usr/lib/x86_64-linux-gnu/libold.so.1")
    interp = "/lib64/ld-linux-x86-64.so.2"
    elves = {"opt/orcaslicer/bin/orca-slicer": elfinfo.read(make_elf(needed=["libc.so.6", "libz.so.1"], interp=interp)),
             "usr/lib/x86_64-linux-gnu/libgtk.so": elfinfo.read(make_elf(needed=["libz.so.1", "libold.so.1"]))}
    assert bs.check_libraries(v, elves, "amd64") == ["usr/lib/x86_64-linux-gnu/libgtk.so: missing libz.so.1",
                                                    "usr/lib/x86_64-linux-gnu/libgtk.so: missing libold.so.1"]


# --- hele bygget -------------------------------------------------------------------------------------
def _tar_gz(files: dict, links=(), dirs=()) -> bytes:
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w") as t:
        for d in dirs:
            ti = tarfile.TarInfo(d)
            ti.type, ti.mode = tarfile.DIRTYPE, 0o755
            t.addfile(ti)
        for name, data in files.items():
            ti = tarfile.TarInfo(name)
            ti.size, ti.mode = len(data), 0o755 if "/bin/" in name else 0o644
            t.addfile(ti, io.BytesIO(data))
        for name, target in links:
            ti = tarfile.TarInfo(name)
            ti.type, ti.linkname = tarfile.SYMTYPE, target
            t.addfile(ti)
    return raw.getvalue()


def _base(tmp: Path, machine: int, trip: str):
    lib = f"usr/lib/{trip}"
    ld = "ld-linux-x86-64.so.2" if machine == 62 else "ld-linux-aarch64.so.1"
    data = _tar_gz({"etc/passwd": b"root:x:0:0:root:/root:/bin/bash\n", "etc/group": b"root:x:0:\n",
                    "var/lib/dpkg/status": b"Package: libc6\nStatus: install ok installed\nVersion: 2.39-0ubuntu8\n",
                    f"{lib}/{ld}": make_elf(machine), f"{lib}/libc.so.6": make_elf(machine, soname="libc.so.6"),
                    "usr/bin/env": make_elf(machine, ["libc.so.6"]), "usr/bin/mcookie": make_elf(machine, ["libc.so.6"])},
                   links=[("lib", "usr/lib"), ("bin", "usr/bin"), ("lib64", "usr/lib64"),
                          (f"usr/lib64/{ld}", f"../lib/{trip}/{ld}")],
                   dirs=["usr", "usr/lib", "usr/bin", "usr/lib64", lib, "etc", "var", "var/lib", "var/lib/dpkg"])
    # tar_gz above gives an uncompressed tar; the base image's layers are gzip
    gz = gzip.compress(data, mtime=0)
    p = tmp / ("sha256-" + hashlib.sha256(gz).hexdigest())
    p.write_bytes(gz)
    cfg = {"architecture": "amd64", "os": "linux", "config": {"Env": ["PATH=/usr/bin:/bin"]},
           "rootfs": {"type": "layers", "diff_ids": ["sha256:" + hashlib.sha256(data).hexdigest()]},
           "history": [{"created_by": "base"}]}
    return cfg, [p]


def _ar(members) -> bytes:
    out = bytearray(b"!<arch>\n")
    for name, data in members:
        out += f"{name:<16}{0:<12}{0:<6}{0:<6}{'100644':<8}{len(data):<10}`\n".encode() + data
        if len(data) % 2:
            out += b"\n"
    return bytes(out)


def _deb(tmp: Path, name: str, files: dict, links=()) -> Path:
    control = f"Package: {name}\nVersion: 1.0\nArchitecture: amd64\nDescription: test\n".encode()
    ctl = lzma.compress(_tar_gz({"./control": control}))
    data = lzma.compress(_tar_gz({"./" + k: v for k, v in files.items()}, links=[("./" + a, b) for a, b in links]))
    p = tmp / f"{name}.deb"
    p.write_bytes(_ar([("debian-binary", b"2.0\n"), ("control.tar.xz", ctl), ("data.tar.xz", data)]))
    return p


def _source(tmp: Path) -> Path:
    p = tmp / "OrcaSlicer-2.5.2-source.tar.gz"
    p.write_bytes(gzip.compress(_tar_gz({
        "OrcaSlicer-2.5.2/LICENSE.txt": b"GNU AFFERO GENERAL PUBLIC LICENSE\n",
        "OrcaSlicer-2.5.2/resources/profiles/BBL.json": b"{}", "OrcaSlicer-2.5.2/resources/profiles/Prusa.json": b"{}",
        "OrcaSlicer-2.5.2/resources/profiles/BBL/machine/Bambu Lab P1S 0.4 nozzle.json": b"{}",
        "OrcaSlicer-2.5.2/resources/profiles/Creality/machine/x.json": b"{}",
        "OrcaSlicer-2.5.2/src/main.cpp": b"int main(){}"}), mtime=0))
    return p


@pytest.fixture
def fake(tmp_path, monkeypatch):
    def make(arch="amd64", machine=62, need_extra=(), full=True):
        trip = bs.TRIPLET[arch]
        w = tmp_path / f"w-{arch}-{len(list(tmp_path.iterdir()))}"
        w.mkdir()
        base = _base(w, machine, trip)
        lib = f"usr/lib/{trip}"
        ld = "/lib64/ld-linux-x86-64.so.2" if machine == 62 else f"/{lib}/ld-linux-aarch64.so.1"
        gtk = _deb(w, "libgtk-3-0t64", {f"lib/{trip}/libgtk-3.so.0": make_elf(machine, ["libc.so.6"], "libgtk-3.so.0"),
                                         "usr/share/doc/libgtk-3-0t64/copyright": b"LGPL"})
        xvfb = _deb(w, "xvfb", {"usr/bin/Xvfb": make_elf(machine, ["libc.so.6"], interp=ld),
                                "usr/bin/xvfb-run": b"#!/bin/sh\n", "usr/bin/xauth": make_elf(machine, ["libc.so.6"])})
        app = w / "orca.AppImage"
        app.write_bytes(make_appimage({
            "AppRun": b"#!/bin/bash\n", "bin": {"orca-slicer": make_elf(machine, ["libgtk-3.so.0", "libz.so.1",
                                                                                   "libc.so.6", *need_extra], interp=ld)},
            "lib": {"orca-runtime": {"libz.so.1": make_elf(machine, ["libc.so.6"], "libz.so.1")}}}))
        src = _source(w)
        pkgs = [({"package": "libgtk-3-0t64", "version": "1.0", "source": "gtk+3.0", "sha256": "a" * 64}, gtk),
                ({"package": "xvfb", "version": "1.0", "source": "xorg-server", "sha256": "b" * 64}, xvfb)]
        lock = json.loads((DOCKER / "slicer.lock").read_text())
        lock["base"] = {"image": "docker.io/library/ubuntu:24.04", "arch": {a: {
            "manifest": "sha256:" + "0" * 64, "config": "sha256:" + "1" * 64,
            "layers": [{"digest": "sha256:" + base[1][0].name[7:], "size": base[1][0].stat().st_size}]}
            for a in ("amd64", "arm64")}}
        lock["packages"] = {arch: [p for p, _ in pkgs]}
        lockfile = w / "slicer.lock"
        lockfile.write_text(json.dumps(lock))
        monkeypatch.setattr(bs, "LOCK", lockfile)
        site = _site(w, machine)
        (site / "demo-1.0.dist-info").mkdir(exist_ok=True)  # what pip writes about the install itself
        for n in ("METADATA", "INSTALLER", "RECORD", "REQUESTED"):
            (site / "demo-1.0.dist-info" / n).write_text(n)
        for mod in ("uvicorn", "multipart"):
            (site / mod).mkdir()
            (site / mod / "__init__.py").write_text("")
        return bs.build(arch, w / "cache", w / "out", True, TAG, "0.4.0~dev.1+gabc", "abc", "abc", 1_700_000_000,
                        base=base, orca=(app, src), debs=pkgs, py_tar=_python_tar(w, machine), site=site, full=full)
    return make


def _image(path: Path):
    with tarfile.open(path) as t:
        files = {m.name: t.extractfile(m).read() for m in t.getmembers() if m.isreg()}
    index = json.loads(files["index.json"])
    man = json.loads(files["blobs/sha256/" + index["manifests"][0]["digest"][7:]])
    cfg = json.loads(files["blobs/sha256/" + man["config"]["digest"][7:]])
    layers = [tarfile.open(fileobj=io.BytesIO(gzip.decompress(files["blobs/sha256/" + l["digest"][7:]])))
              for l in man["layers"]]
    return files, index, cfg, layers


def test_slicer_image_layout_config_and_licenses(fake):
    path, _lean = fake()
    assert path.name == f"printfarm-slicer-{TAG}-amd64.tar"
    files, index, cfg, layers = _image(path)
    assert index["manifests"][0]["annotations"]["io.containerd.image.name"] == f"docker.io/library/printfarm-slicer:{TAG}"
    assert json.loads(files["manifest.json"])[0]["RepoTags"] == [f"printfarm-slicer:{TAG}"]
    c = cfg["config"]
    assert c["User"] == "10001:10001" and c["Entrypoint"] == ["/opt/printfarm-slicer/bin/docker-entrypoint"]
    assert "8091/tcp" in c["ExposedPorts"] and c["Volumes"] == {"/data": {}}
    env = dict(e.split("=", 1) for e in c["Env"])
    assert env["PRINTFARM_SLICER_BIN"] == "/opt/printfarm-slicer/bin/orca-slicer"
    assert env["PRINTFARM_SLICER_PROFILES"] == "/opt/printfarm-slicer/profiles" and env["PRINTFARM_SLICER_XVFB"] == "0"
    assert env["PRINTFARM_SLICER_DATADIR"].startswith("/data/") and env["HOME"] == "/data"
    assert "PRINTFARM_SLICER_KEY" not in env  # the key comes only from printfarm.env
    assert c["Labels"]["no.printfarm.orcaslicer.version"] == "2.5.2"
    assert len(cfg["rootfs"]["diff_ids"]) == 4 and len(cfg["history"]) == 4
    debs, orca, service = (dict((m.name, m) for m in l.getmembers()) for l in layers[1:])
    assert "usr/lib/x86_64-linux-gnu/libgtk-3.so.0" in debs and "lib" not in debs  # /lib → usr/lib i grunnbildet
    status = layers[1].extractfile("var/lib/dpkg/status").read().decode()
    assert status.startswith("Package: libc6") and "Package: xvfb\nStatus: install ok installed" in status
    assert orca["opt/orcaslicer/bin/orca-slicer"].mode == 0o755 and "opt/orcaslicer/AppRun" in orca
    assert all(m.uid == 0 for l in layers[1:] for m in l.getmembers() if m.name != "data")
    assert service["data"].uid == 10001 and service["data"].mode == 0o750
    for exe in ("orca-slicer", "docker-entrypoint", "docker-healthcheck"):
        m = service[f"opt/printfarm-slicer/bin/{exe}"]
        text = layers[3].extractfile(m).read().decode()
        assert m.mode == 0o755 and not re.search(r"@[A-Z_]+@", text), exe
    kilde = layers[3].extractfile("opt/printfarm-slicer/licenses/SOURCE-CODE.txt").read().decode()
    assert not re.search(r"@[A-Z_]+@", kilde)
    for need in ("OrcaSlicer-2.5.2-source.tar.gz", "a2ee2af4ed708e04ef073c2d1d820150ed9b213779e409b6cbb99613e67416a6",
                 "AGPL-3.0", "snapshot.ubuntu.com", "v2.5.2"):
        assert need in kilde, need
    assert b"AFFERO" in layers[3].extractfile("opt/printfarm-slicer/licenses/OrcaSlicer-LICENSE.txt").read()
    assert b"xvfb 1.0 amd64 kilde=xorg-server" in layers[3].extractfile(
        "opt/printfarm-slicer/licenses/ubuntu-packages.txt").read()
    assert "opt/printfarm-slicer/profiles/BBL/machine/Bambu Lab P1S 0.4 nozzle.json" in service
    assert not any("Creality" in n for n in service)  # only BBL and Prusa
    assert "opt/printfarm-slicer/printfarm_slicer/server.py" in service
    pth = layers[3].extractfile("opt/printfarm-slicer/python/lib/python3.12/site-packages/printfarm-slicer.pth").read()
    assert pth == b"/opt/printfarm-slicer\n"
    assert not any(n.startswith("opt/printfarm-slicer/python/lib/python3.12/site-packages/bin") for n in service)
    passwd = layers[3].extractfile("etc/passwd").read().decode()
    assert passwd.startswith("root:x:0:0:") and "printfarm-slicer:x:10001:10001:" in passwd


def test_same_input_gives_same_image(fake):
    a, b = fake(), fake()
    assert [bs.sha256_file(p) for p in a] == [bs.sha256_file(p) for p in b]


def test_ghcr_image_has_same_layers_without_orcaslicer(fake):
    """The image for ghcr.io: layers 1 and 3 are the same as in the full image, OrcaSlicer is missing, and the
    service is told
        what to fetch (orca.json from the lock) and where to unpack it.
    """
    full, lean = fake()
    assert lean.name == f"printfarm-slicer-ghcr-{TAG}-amd64.tar"
    _f, _i, fcfg, _fl = _image(full)
    files, index, cfg, layers = _image(lean)
    # The name compose.yaml asks for, so `docker load` on a farm without internet is all it takes (2026-12-09).
    assert json.loads(files["manifest.json"])[0]["RepoTags"] == [f"{bs.ghcr_repo()}:{TAG}"]
    assert index["manifests"][0]["annotations"]["io.containerd.image.name"] == f"{bs.ghcr_repo()}:{TAG}"
    assert cfg["rootfs"]["diff_ids"] == fcfg["rootfs"]["diff_ids"][:2] + fcfg["rootfs"]["diff_ids"][3:]
    env = dict(e.split("=", 1) for e in cfg["config"]["Env"])
    assert env["PRINTFARM_SLICER_ORCA_SPEC"] == "/opt/printfarm-slicer/orca.json"
    assert env["PRINTFARM_SLICER_ORCA_DIR"] == "/data/orcaslicer-app/2.5.2"
    assert "PRINTFARM_SLICER_ORCA_DIR" not in dict(e.split("=", 1) for e in fcfg["config"]["Env"])
    assert cfg["config"]["Labels"]["no.printfarm.orcaslicer.bundled"] == "no"
    assert not any(m.name.startswith("opt/orcaslicer") for l in layers for m in l.getmembers())
    spec = json.loads(layers[2].extractfile("opt/printfarm-slicer/orca.json").read())
    lock = json.loads(bs.LOCK.read_text())["orcaslicer"]
    assert spec == {"version": "2.5.2", "name": lock["appimage"]["amd64"]["name"], "size": lock["appimage"]["amd64"]["size"],
                    "sha256": lock["appimage"]["amd64"]["sha256"], "url": lock["release"] + lock["appimage"]["amd64"]["name"]}
    assert spec["url"].startswith("https://github.com/OrcaSlicer/OrcaSlicer/releases/download/")


def test_a_release_builds_only_the_image_without_orcaslicer(fake):
    """Operator 2026-12-08: only the small image goes on ghcr.io. Without --full the full image is not made, and
    the small one is the same as the one made beside a full build."""
    _full, lean_beside = fake()
    none, lean = fake(full=False)
    assert none is None and lean.name == f"printfarm-slicer-ghcr-{TAG}-amd64.tar"
    assert not list(lean.parent.glob(f"printfarm-slicer-{TAG}-*.tar"))
    assert _image(lean)[2]["rootfs"]["diff_ids"] == _image(lean_beside)[2]["rootfs"]["diff_ids"]


def test_the_archive_loads_as_the_image_compose_asks_for(fake, monkeypatch):
    """docker load of the archive gives exactly compose.yaml's slicer image (name and the slicer version the
    release tags it with), and the name is only a label: config and manifest, which are what ghcr.io gets, are
    the same with another name."""
    v = json.loads((DOCKER / "slicer.version").read_text())["version"]
    compose = (DOCKER / "compose.yaml").read_text()
    assert f"image: {bs.image_ref(v, lean=True)}\n" in compose
    _none, lean = fake(full=False)
    files, index, cfg, _l = _image(lean)
    src = bs.source_repo()  # the package's repository label stays; only the name in the archive changes
    monkeypatch.setattr(bs, "source_repo", lambda: src)
    monkeypatch.setattr(bs, "ghcr_repo", lambda: "ghcr.io/someone/printfarm-slicer")
    _none, other = fake(full=False)
    ofiles, oindex, ocfg, _l = _image(other)
    assert index["manifests"][0]["digest"] == oindex["manifests"][0]["digest"] and cfg == ocfg
    assert json.loads(ofiles["manifest.json"])[0]["RepoTags"] == [f"ghcr.io/someone/printfarm-slicer:{TAG}"]


def test_one_slicer_version_is_one_image_whichever_commit_builds_it(tmp_path, monkeypatch):
    """The image's tag, build id, revision and time come from slicer.version alone, never from the app's commit
    (quality review 2026-12-09): main() hands build() the same values when it runs on two different commits."""
    seen = []
    (tmp_path / "x").write_bytes(b"x")
    monkeypatch.setattr(bs, "has_zstd", lambda: True)
    monkeypatch.setattr(bs, "fetch", lambda *a, **k: tmp_path / "src.tar.gz")
    monkeypatch.setattr(bs.shutil, "copy2", lambda *a, **k: None)
    monkeypatch.setattr(bs.img, "bundle_files", lambda *a, **k: None)
    monkeypatch.setattr(bs, "build", lambda arch, cache, folder, offline, tag, version, build_id, revision, epoch, **k:
                        seen.append((tag, version, build_id, revision, epoch, folder.name)) or (None, tmp_path / "x"))
    for sha, when in (("aaaaaaa", 1_800_000_000), ("bbbbbbb", 1_900_000_000)):
        monkeypatch.setattr(bs.deb, "git_info", lambda sha=sha, when=when: (7, sha, False, when))
        assert bs.main(["--arch", "amd64", "--offline", "--out", str(tmp_path / "out")]) == 0
    (a, b) = seen
    assert a[:5] == b[:5] and a[5] != b[5]  # only the app's build folder differs
    data = json.loads((DOCKER / "slicer.version").read_text())
    assert a[:5] == (data["version"], data["version"], f"{data['version']}+{data['fingerprint'][:12]}",
                     f"slicer-{data['fingerprint']}", data["epoch"])
    assert bs.source_repo() == "https://github.com/" + bs.ghcr_repo().split("/")[1] + "/printfarm"


def test_the_compose_name_is_read_safely(tmp_path, monkeypatch):
    monkeypatch.setattr(bs, "HERE", tmp_path)
    c = tmp_path / "compose.yaml"
    c.write_text("  # image: ghcr.io/other/printfarm-slicer:9\n  slicer:\n    image: ghcr.io/owner/printfarm-slicer:1.0.13\n")
    assert bs.ghcr_repo() == "ghcr.io/owner/printfarm-slicer"  # the comment line is not read
    c.write_text("  slicer:\n    image: ghcr.io/Owner/printfarm-slicer:1.0.13\n")
    with pytest.raises(SystemExit, match="lower case"):
        bs.ghcr_repo()
    c.write_text("  # image: ghcr.io/owner/printfarm-slicer:1.0.13\n")
    with pytest.raises(SystemExit, match="names no ghcr.io slicer image"):
        bs.ghcr_repo()


def test_an_unversioned_build_never_carries_the_published_name():
    assert bs.image_ref("1.0.13-unversioned", lean=True) == "printfarm-slicer:1.0.13-unversioned-ghcr"
    assert bs.image_ref("1.0.13", lean=False) == "printfarm-slicer:1.0.13"


def test_wheels_are_locked_by_hash_and_pip_must_check_them(monkeypatch, tmp_path):
    """Every wheel in slicer-requirements.txt has its sha256 (amd64 and arm64), and pip is told to require them, so
    another file under the same version stops the build (quality review L3, 2026-12-09)."""
    text = (DOCKER / "slicer-requirements.txt").read_text()
    blocks = re.split(r"\n(?=[A-Za-z])", "\n".join(l for l in text.splitlines() if not l.startswith("#")).strip())
    assert blocks and all(re.search(r"--hash=sha256:[0-9a-f]{64}", b) for b in blocks), blocks
    core = next(b for b in blocks if b.startswith("pydantic_core=="))
    assert len(re.findall("--hash=", core)) == 2  # its own wheel for each architecture
    runs = []
    monkeypatch.setattr("subprocess.run", lambda cmd, **k: runs.append(cmd))
    bs.wheels("amd64", tmp_path, False, tmp_path / "site")
    assert len(runs) == 2 and all("--require-hashes" in cmd for cmd in runs)


def test_what_pip_writes_about_itself_stays_out_of_the_image(fake):
    _none, lean = fake(full=False)
    names = [m.name for l in _image(lean)[3] for m in l.getmembers()]
    assert any(n.endswith("demo-1.0.dist-info/METADATA") for n in names)
    assert not any(n.endswith(("dist-info/INSTALLER", "dist-info/RECORD", "dist-info/REQUESTED")) for n in names)


def test_the_service_code_is_exactly_what_the_version_counts(tmp_path, monkeypatch):
    """Only Git-tracked service files go in, with LF line endings; an untracked .py stops the build."""
    import shutil
    import subprocess
    root = tmp_path / "repo"
    shutil.copytree(ROOT / "slicer", root / "slicer", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    (root / "scripts").mkdir()
    shutil.copy2(ROOT / "scripts" / "slicer_version.py", root / "scripts")
    pkg = root / "slicer" / "printfarm_slicer"
    (pkg / "jobs.py").write_bytes((pkg / "jobs.py").read_bytes().replace(b"\n", b"\r\n"))
    git = ["git", "-C", str(root), "-c", "user.email=t@example.invalid", "-c", "user.name=t"]
    subprocess.run([*git, "init", "-q"], check=True)
    subprocess.run([*git, "add", "-A"], check=True)
    monkeypatch.setattr(bs, "ROOT", root)
    files = dict(bs.service_files())
    assert "jobs.py" in files and b"\r\n" not in files["jobs.py"]
    assert sorted(files) == sorted(p.name for p in (ROOT / "slicer" / "printfarm_slicer").glob("*.py"))
    (pkg / "extra.py").write_text("x = 1\n")
    with pytest.raises(SystemExit, match="not in Git.*extra.py"):
        bs.service_files()


def test_missing_library_stops_build(fake):
    with pytest.raises(AssertionError, match="manglende biblioteker"):
        fake(need_extra=["libwebkit2gtk-4.1.so.0"])


def test_arm64_image(fake):
    path, _lean = fake("arm64", 183)
    _files, index, cfg, _layers = _image(path)
    assert index["manifests"][0]["platform"] == {"architecture": "arm64", "os": "linux", "variant": "v8"}
    assert cfg["architecture"] == "arm64" and cfg["variant"] == "v8"


def test_wrong_architecture_is_caught(fake, monkeypatch):
    with pytest.raises(AssertionError):
        fake("arm64", 62)


# --- the lock and the files ---------------------------------------------------------------------------------
def test_lock_pins_everything():
    lock = json.loads((DOCKER / "slicer.lock").read_text())
    sha = re.compile(r"[0-9a-f]{64}")
    orca = lock["orcaslicer"]
    assert orca["version"] == "2.5.2" and orca["tag"] == "v2.5.2"
    assert orca["source"]["sha256"] == "a2ee2af4ed708e04ef073c2d1d820150ed9b213779e409b6cbb99613e67416a6"
    for arch in ("amd64", "arm64"):
        assert sha.fullmatch(orca["appimage"][arch]["sha256"]) and "V2.5.2.AppImage" in orca["appimage"][arch]["name"]
        b = lock["base"]["arch"][arch]
        assert all(re.fullmatch(r"sha256:[0-9a-f]{64}", d) for d in (b["manifest"], b["config"]))
        assert lock["indexes"][arch] and all(sha.fullmatch(i["sha256"]) for i in lock["indexes"][arch].values())
        pkgs = lock["packages"][arch]
        names = {p["package"] for p in pkgs}
        assert {"libwebkit2gtk-4.1-0", "libgtk-3-0t64", "xvfb", "xauth", "libopengl0"} <= names
        assert all(sha.fullmatch(p["sha256"]) and p["filename"].startswith("pool/") and p["size"] > 0 for p in pkgs)
    assert lock["base"]["image"] == "docker.io/library/ubuntu:24.04"
    assert re.fullmatch(r"https://snapshot\.ubuntu\.com/ubuntu/\d{8}T\d{6}Z", lock["snapshot"]["url"])
    assert lock["snapshot"]["url"].endswith(lock["snapshot"]["stamp"])
    assert all(sha.fullmatch(f["sha256"]) for f in lock["tool_python"]["files"].values())


def test_slicer_requirements_match_app_pins():
    def pins(p):
        return {l.split("==")[0].lower().replace("-", "_"): l.split("==")[1].split()[0]
                for l in p.read_text().splitlines() if "==" in l and not l.startswith("#")}
    app, slicer = pins(ROOT / "requirements.txt"), pins(DOCKER / "slicer-requirements.txt")
    assert slicer and all(app.get(k) == v for k, v in slicer.items()), set(slicer.items()) - set(app.items())
    imports = " ".join(p.read_text() for p in (ROOT / "slicer" / "printfarm_slicer").glob("*.py"))
    for mod in set(re.findall(r"^(?:from|import) (\w+)", imports, re.M)) - {"printfarm_slicer", "__future__"}:
        if mod in ("fastapi", "uvicorn", "starlette", "pydantic"):
            assert mod in slicer




def _run_wrapper(tmp: Path, env: dict) -> str:
    """The start-up script for OrcaSlicer with a fake slicer and a fake xvfb-run that print what they got."""
    app = tmp / "opt" / "orcaslicer" / "bin"
    app.mkdir(parents=True, exist_ok=True)
    (app / "orca-slicer").write_text('#!/bin/sh\necho "orca LD=$LD_LIBRARY_PATH LC=$LC_ALL args=$*"\n')
    (app / "orca-slicer").chmod(0o755)
    fakebin = tmp / "fakebin"
    fakebin.mkdir(exist_ok=True)
    (fakebin / "xvfb-run").write_text('#!/bin/sh\necho "xvfb LD=${LD_LIBRARY_PATH:-}"\nshift 3\nexec "$@"\n')
    (fakebin / "xvfb-run").chmod(0o755)
    text = (DOCKER / "slicer-files" / "orca-slicer").read_text().replace("APPDIR=/opt/orcaslicer",
                                                                       f"APPDIR={tmp}/opt/orcaslicer")
    script = tmp / "wrapper"
    script.write_text(text)
    full = {"PATH": f"{fakebin}:/usr/bin:/bin", **env}
    return subprocess.run(["sh", str(script), "--slice", "0"], env=full, capture_output=True, text=True,
                          timeout=10, check=True).stdout


def test_wrapper_uses_unpacked_orca_when_image_has_none(tmp_path):
    app = tmp_path / "data" / "orcaslicer-app" / "2.5.2" / "bin"
    app.mkdir(parents=True)
    (app / "orca-slicer").write_text('#!/bin/sh\necho "data LD=$LD_LIBRARY_PATH"\n')
    (app / "orca-slicer").chmod(0o755)
    text = (DOCKER / "slicer-files" / "orca-slicer").read_text().replace("APPDIR=/opt/orcaslicer",
                                                                       f"APPDIR={tmp_path}/opt/orcaslicer")
    (tmp_path / "w").write_text(text)
    d = app.parent
    out = subprocess.run(["sh", str(tmp_path / "w")], env={"PATH": "/usr/bin:/bin", "PRINTFARM_SLICER_ORCA_DIR": str(d)},
                         capture_output=True, text=True, timeout=10, check=True).stdout
    assert out == f"data LD={d}/lib/orca-runtime:{d}/bin\n"


def test_wrapper_sets_library_path_and_optional_xvfb(tmp_path):
    out = _run_wrapper(tmp_path, {})
    assert "xvfb" not in out and f"LD={tmp_path}/opt/orcaslicer/lib/orca-runtime:{tmp_path}/opt/orcaslicer/bin" in out
    assert "LC=C" in out and "args=--slice 0" in out
    out = _run_wrapper(tmp_path, {"PRINTFARM_SLICER_XVFB": "1"})
    assert out.startswith("xvfb LD=\n") and "orca LD=" + str(tmp_path) in out  # Xvfb does not get OrcaSlicer's libraries
    out = _run_wrapper(tmp_path, {"PRINTFARM_SLICER_XVFB": "1", "DISPLAY": ":5"})
    assert "xvfb" not in out


def _entry(tmp: Path, env: dict):
    data = tmp / "data"
    data.mkdir(exist_ok=True)
    fake = tmp / "fakeserver"
    fake.write_text("#!/bin/sh\necho started\n")
    fake.chmod(0o755)
    text = (DOCKER / "slicer-files" / "docker-entrypoint").read_text()
    text = text.replace("/opt/printfarm-slicer/python/bin/python3 -I -m uvicorn printfarm_slicer.server:app", str(fake))
    text = text.replace("cd /opt/printfarm-slicer", f"cd {tmp}").replace("/data", str(data))
    script = tmp / "entry"
    script.write_text(text)
    full = {"PATH": "/usr/bin:/bin", "PRINTFARM_SLICER_DATADIR": str(data / "orca"),
            "PRINTFARM_SLICER_USER_PROFILES": str(data / "user-profiles"), **env}
    return subprocess.run(["sh", str(script)], env=full, capture_output=True, text=True, timeout=10)


def test_entrypoint_requires_key_and_writable_data(tmp_path):
    r = _entry(tmp_path, {})
    assert r.returncode == 1 and "PRINTFARM_SLICER_KEY is missing" in r.stderr
    r = _entry(tmp_path, {"PRINTFARM_SLICER_KEY": "k"})
    assert r.returncode == 0 and "started" in r.stdout and (tmp_path / "data" / "user-profiles").is_dir()
    os.chmod(tmp_path / "data", 0o500)
    try:
        r = _entry(tmp_path, {"PRINTFARM_SLICER_KEY": "k"})
    finally:
        os.chmod(tmp_path / "data", 0o700)
    assert r.returncode == 1 and "chown -R 10001:10001 ./slicer-data" in r.stderr


def test_compose_points_to_slicer_image():
    compose = (DOCKER / "compose.yaml").read_text()
    slicer = compose.split("  slicer:")[1].split("\n\n")[0]
    # The slicer image from ghcr.io, with the slicer's own version (packaging/docker/slicer.version), not the app's.
    v = json.loads((DOCKER / "slicer.version").read_text())["version"]
    assert f"image: ghcr.io/graabror/printfarm-slicer:{v}" in slicer and "@TAG@" not in slicer
    assert "8091" in slicer and "./slicer-data:/data" in slicer
    ghcr = (DOCKER / "compose.ghcr.yaml").read_text().split("  slicer:")[1].split("\n\n")[0]
    assert f"image: ghcr.io/graabror/printfarm-slicer:{v} " in ghcr and "PRINTFARM_TAG" not in ghcr
    assert "env_file: printfarm.env" in slicer
