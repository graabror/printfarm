"""Builds the USB installer: one printfarm-installer.sh with the .deb for amd64 and arm64 inside.

    .venv/bin/python packaging/usb/build.py              # uses the .deb for this tree in dist/ (build them first)
    .venv/bin/python packaging/usb/build.py --build-deb  # builds the .deb for both architectures first

The result goes to ``dist/usb-<version>/``:

| File | What |
|---|---|
| ``printfarm-installer.sh`` | the only thing that goes on the USB stick |
| ``Printfarm-guide.pdf`` | the guide, to read or print (made with Google Chrome if it is installed) |
| ``Printfarm-guide.html`` | the same guide as a web page |
| ``printfarm-stick.sh`` | the build tool for a stick with Docker's packages, for macOS and Linux |
| ``printfarm-stick.ps1`` | the same tool for Windows |
| ``SHA256SUMS`` | checksums |

See docs/operations/usb.md.
"""
from __future__ import annotations

import argparse
import hashlib
import io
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


def installer(version: str, debs: Dict[str, Path]) -> bytes:
    text = (HERE / "installer.sh").read_text(encoding="utf-8")
    subs = {"@VERSION@": version}
    for arch in ARCHES:
        subs[f"@DEB_{arch}@"] = debs[arch].name
        subs[f"@SHA_{arch}@"] = sha256(debs[arch])
    for k, v in subs.items():
        assert k in text, k
        text = text.replace(k, v)
    assert "@" not in "".join(line for line in text.splitlines() if line.startswith(("VERSION=", "DEB_", "SHA_")))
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


# The build tool for scenario B (docs/design/installer-docker.md, I3b): copied as it is.
STICK_TOOLS = ("printfarm-stick.sh", "printfarm-stick.ps1")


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
    inst = out / "printfarm-installer.sh"
    inst.write_bytes(installer(version, debs))
    inst.chmod(0o755)
    html = out / "Printfarm-guide.html"
    html.write_text(guide(version), encoding="utf-8")
    made = pdf(html, out / "Printfarm-guide.pdf")
    tools = []
    for name in STICK_TOOLS:
        (out / name).write_bytes((HERE / name).read_bytes())
        tools.append(out / name)
    files = [inst, html] + ([made] if made else []) + tools
    (out / "SHA256SUMS").write_text("".join(f"{sha256(p)}  {p.name}\n" for p in files), encoding="utf-8")
    print(f"{inst} ({inst.stat().st_size // 1048576} MB)")
    print(made or "PDF not made (Google Chrome not found). Print the HTML file instead.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
