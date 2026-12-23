"""Builds the Linux installers: printfarm-install-linux.sh (Docker) and printfarm-deb-installer.sh (the .deb).

    .venv/bin/python packaging/usb/build.py              # uses the .deb for this tree in dist/ (build them first)
    .venv/bin/python packaging/usb/build.py --build-deb  # builds the .deb for both architectures first

The result goes to ``dist/usb-<version>/``:

| File | What |
|---|---|
| ``printfarm-install-linux.sh`` | printfarm in Docker on Linux, with the stick maker inside (option 2) |
| ``printfarm-installer.sh`` | the same file under its old name, kept so that old links and guides work |
| ``printfarm-deb-installer.sh`` | printfarm without Docker: the .deb for amd64 and arm64 inside |
| ``Printfarm-guide.pdf`` | the guide, to read or print (made with Google Chrome if it is installed) |
| ``Printfarm-guide.html`` | the same guide as a web page |
| ``printfarm-stick.sh`` | the build tool for a stick with Docker's packages, for macOS and Linux |
| ``printfarm-stick.ps1`` | the same tool for Windows |
| ``printfarm-stick-mac.zip`` | the tool with ``printfarm-stick.command``, to double-click in Finder |
| ``printfarm-stick-windows.zip`` | the tool with ``printfarm-stick.cmd``, to double-click in Explorer |
| ``SHA256SUMS`` | checksums |

See docs/operations/usb.md.
"""
from __future__ import annotations

import argparse
import hashlib
import io
import re
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path
from typing import Dict, Optional

ROOT = Path(__file__).resolve().parents[1].parent
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "packaging" / "deb"))
import build as deb_build  # noqa: E402

ARCHES = ("amd64", "arm64")
MARKER = b"__PAYLOAD_BELOW__\n"
STICK_MARKER = "__STICK_TOOL_BELOW__\n"
LINUX = "printfarm-install-linux.sh"
DEB = "printfarm-deb-installer.sh"
# The old name, kept (operator 2026-12-22) so that old links ("releases/latest/download/printfarm-installer.sh") and printed
# guides still work: the same bytes as printfarm-install-linux.sh, which accepts the old options.
OLD = "printfarm-installer.sh"
CHROME = ("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome", "google-chrome", "chromium", "chromium-browser")


def sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def current_version() -> str:
    count, sha, _dirty, _epoch = deb_build.git_info()
    return deb_build.deb_version(deb_build.upstream_version(), count, sha, deb_build.dev_build())


def find_debs(dist: Path, version: str) -> Dict[str, Path]:
    found = {}
    for arch in ARCHES:
        p = dist / f"printfarm_{version}_{arch}.deb"
        if not p.is_file():
            raise SystemExit(f"{p} not found. Build first: .venv/bin/python packaging/usb/build.py --build-deb")
        check = p.with_name(p.name + ".sha256")
        if check.is_file() and check.read_text().split()[0] != sha256(p):
            raise SystemExit(f"{p.name} does not match {check.name}")
        found[arch] = p
    return found


def payload(debs: Dict[str, Path]) -> bytes:
    """Uncompressed tar (the packages are already compressed), with fixed times and owners so the build is reproducible."""
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.USTAR_FORMAT) as t:
        for arch in ARCHES:
            p = debs[arch]
            info = tarfile.TarInfo(p.name)
            info.size = p.stat().st_size
            info.mode, info.mtime, info.uid, info.gid, info.uname, info.gname = 0o644, 0, 0, 0, "root", "root"
            with p.open("rb") as f:
                t.addfile(info, f)
    return buf.getvalue()


def docker_txt(which: str) -> str:
    """slicer.txt or ffmpeg.txt of the release's Docker folder (packaging/docker/build.py): the slicer and the camera
    add-on this installer belongs to."""
    import importlib.util
    spec = importlib.util.spec_from_file_location("docker_build", HERE.parent / "docker" / "build.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)  # type: ignore[union-attr]
    return getattr(mod, which)().strip()


def linux_installer(version: str) -> bytes:
    """printfarm-install-linux.sh: install-linux.sh filled in, and the stick maker (filled in too) after its marker."""
    text = (HERE / "install-linux.sh").read_text(encoding="utf-8")
    subs = {"@VERSION@": version, "@BUILT@": str(deb_build.git_info()[3]), "@RELEASE_TAG@": release_tag(version) or "",
            "@RELEASE_KEY@": (HERE.parent / "printfarm-release-key.pem").read_text(encoding="utf-8").strip(),
            "@SLICER_TXT@": docker_txt("slicer_txt"), "@FFMPEG_TXT@": docker_txt("ffmpeg_txt")}
    for k, v in subs.items():
        assert k in text, k
        text = text.replace(k, v)
    assert "@" not in "".join(line for line in text.splitlines() if line.startswith(("VERSION=", "BUILT=", "RELEASE_TAG=", "RELEASE_KEY=")))
    assert text.endswith(STICK_MARKER), "install-linux.sh must end with __STICK_TOOL_BELOW__"
    return (text + stick_tool("printfarm-stick.sh", version)).encode("utf-8")


def installer(version: str, debs: Dict[str, Path]) -> bytes:
    """printfarm-deb-installer.sh: installer.sh filled in, and the two .deb after its marker."""
    text = (HERE / "installer.sh").read_text(encoding="utf-8")
    subs = {"@VERSION@": version, "@BUILT@": str(deb_build.git_info()[3]),
            "@RELEASE_KEY@": (HERE.parent / "printfarm-release-key.pem").read_text(encoding="utf-8").strip()}
    for arch in ARCHES:
        subs[f"@DEB_{arch}@"] = debs[arch].name
        subs[f"@SHA_{arch}@"] = sha256(debs[arch])
    for k, v in subs.items():
        assert k in text, k
        text = text.replace(k, v)
    assert "@" not in "".join(line for line in text.splitlines() if line.startswith(("VERSION=", "BUILT=", "DEB_", "SHA_", "RELEASE_KEY=")))
    head = text.encode("utf-8")
    assert head.endswith(MARKER), "installer.sh must end with __PAYLOAD_BELOW__"
    return head + payload(debs)


def guide(version: str) -> str:
    return (HERE / "guide.html").read_text(encoding="utf-8").replace("@VERSION@", version)


def pdf(html: Path, out: Path) -> Optional[Path]:
    for c in CHROME:
        exe = c if Path(c).is_file() else shutil.which(c)
        if not exe:
            continue
        subprocess.run([exe, "--headless=new", "--disable-gpu", "--no-pdf-header-footer",
                        f"--print-to-pdf={out}", html.resolve().as_uri()],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120)
        return out if out.is_file() else None
    return None


# The stick maker (docs/operations/usb.md): it fetches the files of its own release, so the tag and the release key
# are filled in here.
STICK_TOOLS = ("printfarm-stick.sh", "printfarm-stick.ps1")


def release_tag(version: str) -> Optional[str]:
    """The GitHub release a build belongs to, named as the release is tagged: v<upstream version>. "1.0.13.5+gabc"
    gives v1.0.13 and "0.4.0~beta.10.12+gabc" gives v0.4.0-beta.10 (round 4, L1). A development build ("~dev") is
    no release and gets no tag: its stick maker fetches nothing and says so."""
    if "~dev" in version:
        return None
    m = re.fullmatch(r"(\d+\.\d+\.\d+)((?:~[A-Za-z]+\.\d+)?)(?:\.\d+)?", version.split("+")[0])
    return f"v{m.group(1)}{m.group(2).replace('~', '-')}" if m else None


# To double-click (operator 2026-12-09): one zip per system, so that one download holds the tool and
# its starter, and the Mac starter keeps its execute bit (a .command downloaded on its own loses it).
STICK_ZIPS = {
    "printfarm-stick-mac.zip": (("printfarm-stick.command", 0o755, None), ("printfarm-stick.sh", 0o755, "printfarm-stick.sh")),
    "printfarm-stick-windows.zip": (("printfarm-stick.cmd", 0o644, None), ("printfarm-stick.ps1", 0o644, "printfarm-stick.ps1")),
}


# What goes from dist/usb-<version>/ onto the release page (docs/operations/usb.md, "Release"; round 4, M1).
RELEASE_FILES = (LINUX, OLD, DEB, "Printfarm-guide.pdf") + STICK_TOOLS + tuple(STICK_ZIPS)


def stick_zip(name: str, version: str, out: Path) -> Path:
    """The zip for one system: the starter as it is, and the tool with its release filled in."""
    import zipfile
    path = out / name
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for member, mode, tool in STICK_ZIPS[name]:
            data = stick_tool(tool, version).encode("utf-8") if tool else (HERE / member).read_bytes()
            info = zipfile.ZipInfo(f"printfarm-stick/{member}", date_time=(2026, 1, 1, 0, 0, 0))
            info.external_attr = (0o100000 | mode) << 16  # a regular file with this mode, as Archive Utility reads it
            info.compress_type = zipfile.ZIP_DEFLATED
            z.writestr(info, data)
    return path


def release_ssh_key() -> str:
    """The release key as an OpenSSH public key line, from printfarm-release-key.pem: the stick maker checks
    SHA256SUMS.sshsig with it (ssh-keygen -Y verify) where the computer has no OpenSSL 3."""
    import base64
    pem = (HERE.parent / "printfarm-release-key.pem").read_text(encoding="utf-8")
    der = base64.b64decode("".join(line for line in pem.splitlines() if not line.startswith("-----")))
    assert len(der) == 44 and der[:12] == bytes.fromhex("302a300506032b6570032100"), "not an Ed25519 public key"
    blob = b"".join(len(b).to_bytes(4, "big") + b for b in (b"ssh-ed25519", der[12:]))
    return "ssh-ed25519 " + base64.b64encode(blob).decode()


def stick_tool(name: str, version: str) -> str:
    text = (HERE / name).read_text(encoding="utf-8")
    key = (HERE.parent / "printfarm-release-key.pem").read_text(encoding="utf-8").strip()
    for k, v in (("@RELEASE_TAG@", release_tag(version) or ""), ("@RELEASE_KEY@", key),
                 ("@RELEASE_SSH_KEY@", release_ssh_key())):
        assert k in text, (name, k)
        text = text.replace(k, v)
    return text


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--dist", default=str(ROOT / "dist"))
    ap.add_argument("--build-deb", action="store_true", help="Build the .deb for amd64 and arm64 first")
    ap.add_argument("--version", help="Use the .deb with this version instead of the version of this tree")
    a = ap.parse_args(argv)
    dist = Path(a.dist)
    if a.build_deb:
        deb_build.main(["--arch", ",".join(ARCHES), "--out", str(dist)])
    version = a.version or current_version()
    debs = find_debs(dist, version)
    out = dist / f"usb-{version}"
    out.mkdir(parents=True, exist_ok=True)
    inst = out / LINUX
    inst.write_bytes(linux_installer(version))
    inst.chmod(0o755)
    old = out / OLD
    old.write_bytes(inst.read_bytes())
    old.chmod(0o755)
    deb = out / DEB
    deb.write_bytes(installer(version, debs))
    deb.chmod(0o755)
    html = out / "Printfarm-guide.html"
    html.write_text(guide(version), encoding="utf-8")
    made = pdf(html, out / "Printfarm-guide.pdf")
    tools = []
    for name in STICK_TOOLS:
        (out / name).write_text(stick_tool(name, version), encoding="utf-8")
        tools.append(out / name)
    for name in STICK_ZIPS:
        tools.append(stick_zip(name, version, out))
    files = [inst, old, deb, html] + ([made] if made else []) + tools
    (out / "SHA256SUMS").write_text("".join(f"{sha256(p)}  {p.name}\n" for p in files), encoding="utf-8")
    print(f"{inst} ({inst.stat().st_size // 1024} KB)")
    print(f"{deb} ({deb.stat().st_size // 1048576} MB)")
    print(made or "PDF not made (Google Chrome not found). Print the HTML file instead.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
