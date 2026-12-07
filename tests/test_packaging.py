"""Step 7: the .deb package (packaging/deb). The tests build with a small fake Python, without network."""
from __future__ import annotations

import io
import re
import subprocess
import sys
import tarfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DEB = ROOT / "packaging" / "deb"
sys.path.insert(0, str(DEB))
import build  # noqa: E402


def _elf(machine: int) -> bytes:
    head = bytearray(b"\x7fELF" + b"\x02\x01\x01" + b"\0" * 9)
    head += (2).to_bytes(2, "little") + machine.to_bytes(2, "little")
    return bytes(head) + b"\0" * 100


def _python_tar(tmp: Path, machine: int, extra=()) -> Path:
    p = tmp / "py.tar.gz"
    files = {"python/bin/python3.12": _elf(machine), "python/lib/libpython3.12.so.1.0": _elf(machine),
             "python/lib/python3.12/os.py": b"# os\n", "python/lib/python3.12/test/test_x.py": b"x",
             "python/share/terminfo/n/ncr": b"t", "python/include/python3.12/Python.h": b"h",
             "python/lib/libtcl9.0.so": _elf(machine), **dict(extra)}
    with tarfile.open(p, "w:gz") as t:
        for name, data in files.items():
            ti = tarfile.TarInfo(name)
            ti.size = len(data)
            ti.mode = 0o755 if "/bin/" in name else 0o644
            t.addfile(ti, io.BytesIO(data))
        link = tarfile.TarInfo("python/bin/python3")
        link.type = tarfile.SYMTYPE
        link.linkname = "python3.12"
        t.addfile(link)
    return p


def _site(tmp: Path, machine: int) -> Path:
    s = tmp / "site"
    (s / "fastapi").mkdir(parents=True)
    (s / "fastapi" / "__init__.py").write_text("")
    (s / "pydantic_core").mkdir()
    (s / "pydantic_core" / "_pydantic_core.so").write_bytes(_elf(machine))
    (s / "pydantic_core-2.dist-info").mkdir()
    (s / "pydantic_core-2.dist-info" / "WHEEL").write_text("Tag: cp312-cp312-manylinux_2_28_x86_64\n")
    (s / "bin").mkdir()
    (s / "bin" / "uvicorn").write_text("#!/Users/someone/.venv/bin/python\n")
    return s


def _members(deb: Path):
    parts = dict(build.read_ar(deb.read_bytes()))
    ctl = tarfile.open(fileobj=io.BytesIO(parts["control.tar.xz"]))
    data = tarfile.open(fileobj=io.BytesIO(parts["data.tar.xz"]))
    return ctl, data


def test_package_layout_modes_and_control(tmp_path):
    deb = build.build("amd64", tmp_path / "cache", tmp_path / "out", True,
                      py_tar=_python_tar(tmp_path, 62), site=_site(tmp_path, 62))
    assert re.fullmatch(r"printfarm_\d+\.\d+\.\d+(~[a-z]+(\.\d+)*)?(~dev)?\.\d+\+g[0-9a-f]+_amd64\.deb", deb.name)
    ctl, data = _members(deb)
    control = ctl.extractfile("./control").read().decode()
    assert "Depends: libc6 (>= 2.28), adduser" in control and "Architecture: amd64" in control
    assert ctl.extractfile("./conffiles").read().decode().split() == ["/etc/printfarm/printfarm.env"]
    assert all(ctl.getmember(f"./{s}").mode == 0o755 for s in ("postinst", "prerm", "postrm"))
    names = {m.name: m for m in data.getmembers()}
    assert all(m.uid == 0 and m.gid == 0 and m.uname == "root" for m in names.values())
    assert names["./usr/bin/printfarm"].mode == 0o755 and names["./opt/printfarm/bin/printfarm-server"].mode == 0o755
    assert names["./etc/printfarm/printfarm.env"].mode == 0o644
    assert names["./opt/printfarm/python/bin/python3"].issym()
    sp = "./opt/printfarm/python/lib/python3.12/site-packages/"
    assert data.extractfile(sp + "printfarm.pth").read() == b"/opt/printfarm\n"
    assert sp + "bin/uvicorn" not in names  # console scripts with a Mac path are not included
    for gone in ("python/lib/python3.12/test", "python/share", "python/include", "python/lib/libtcl9.0.so"):
        assert not any(n.startswith("./opt/printfarm/" + gone) for n in names), gone
    assert "./opt/printfarm/app/main.py" in names and not any("__pycache__" in n for n in names)
    assert "./opt/printfarm/docs/operations/update.md" in names
    server = data.extractfile("./opt/printfarm/bin/printfarm-server").read().decode()
    assert "@BUILD@" not in server and "PRINTFARM_BUILD=" in server
    md5 = ctl.extractfile("./md5sums").read().decode()
    assert "opt/printfarm/app/main.py" in md5 and "etc/printfarm/printfarm.env" not in md5
    assert (deb.parent / (deb.name + ".sha256")).read_text().startswith(build.sha256(deb))


def test_wrong_architecture_and_mac_binaries_are_caught(tmp_path):
    with pytest.raises(AssertionError):
        build.build("arm64", tmp_path / "c", tmp_path / "o1", True, py_tar=_python_tar(tmp_path, 62),
                    site=_site(tmp_path, 183))  # amd64-Python i arm64-pakke
    t2 = tmp_path / "b"
    t2.mkdir()
    mac = {"python/lib/python3.12/site-packages/x.so": b"\xcf\xfa\xed\xfe" + b"\0" * 100}
    with pytest.raises(AssertionError):
        build.build("amd64", tmp_path / "c", tmp_path / "o2", True, py_tar=_python_tar(t2, 62, mac.items()),
                    site=_site(t2, 62))


def test_case_collisions_and_unsafe_paths_stop_the_build(tmp_path):
    for extra in ({"python/lib/A.txt": b"a", "python/lib/a.txt": b"b"}, {"python/../evil": b"x"}):
        t = tmp_path / str(len(extra))
        t.mkdir()
        with pytest.raises(SystemExit):
            build.build("amd64", tmp_path / "c", t / "o", True, py_tar=_python_tar(t, 62, extra.items()),
                        site=_site(t, 62))


def test_ar_roundtrip_and_versions():
    members = [("debian-binary", b"2.0\n"), ("odd", b"abc"), ("x", b"")]
    assert build.read_ar(build.ar(members, 0)) == members
    assert build.deb_version("0.4.0-dev", 93, "e19197e") == "0.4.0~dev.93+ge19197e"
    assert build.deb_version("1.0.0", None, None) == "1.0.0"


def test_dev_builds_sort_before_every_release_build_of_the_same_version(monkeypatch):
    """Two branches (docs/direction.md): a dev build with more commits must never look newer than a release."""
    from app.updates import version_cmp
    dev = build.deb_version("0.4.0-beta.10", 260, "abc1234", dev=True)
    assert dev == "0.4.0~beta.10~dev.260+gabc1234"
    assert version_cmp(dev, build.deb_version("0.4.0-beta.10", 237, "43f58a3")) < 0  # main, fewer commits
    assert version_cmp(dev, build.deb_version("0.4.0-beta.10", 261, "def5678", dev=True)) < 0  # the next dev build
    assert version_cmp(build.deb_version("0.4.0-beta.11", 300, "aaa1111", dev=True),
                       build.deb_version("0.4.0-beta.10", 310, "bbb2222")) > 0  # the next version is newer
    assert version_cmp(dev, "0.4.0") < 0
    monkeypatch.setenv("PRINTFARM_CHANNEL", "dev")
    assert build.dev_build() is True
    monkeypatch.setenv("PRINTFARM_CHANNEL", "release")
    assert build.dev_build() is False


def test_the_package_scripts_keep_the_data_and_the_user():
    post = (DEB / "maint" / "postrm").read_text()
    assert "/var/lib/printfarm" in post and "rm -rf /var/lib" not in post.replace("sudo rm -rf /var/lib", "")


def test_service_matches_the_app():
    unit = (DEB / "files" / "printfarm.service").read_text()
    code = re.search(r"EXIT_SCHEMA_TOO_NEW = (\d+)", (ROOT / "app" / "main.py").read_text()).group(1)
    assert f"RestartPreventExitStatus={code}" in unit
    assert "User=printfarm" in unit and "ReadWritePaths=/var/lib/printfarm" in unit and "Restart=always" in unit
    env = (DEB / "files" / "printfarm.env").read_text()
    assert "PRINTFARM_DATA_DIR=/var/lib/printfarm" in env
    known = set(re.findall(r"PRINTFARM_[A-Z_]+", "".join(p.read_text() for p in (ROOT / "app").rglob("*.py"))))
    known |= {"PRINTFARM_HOST", "PRINTFARM_PORT"}  # read by printfarm-server
    assert set(re.findall(r"PRINTFARM_[A-Z_]+", env)) <= known


def test_python_is_pinned_with_checksums():
    lock = build.read_lock()
    assert lock["version"].startswith("3.12.")
    for arch in ("amd64", "arm64", "macos-arm64"):
        assert re.fullmatch(r"[0-9a-f]{64}", lock[arch + ".sha256"]), arch
        assert lock["release"] in lock[arch]
