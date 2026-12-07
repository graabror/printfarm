"""Signed update packages for self-update (app/updates.py).

    python3 packaging/release.py keygen                 # once: makes secrets/release-signing.key
    python3 packaging/release.py bundle dist/…          # packs and signs what is in the folder(s)

``keygen`` makes an Ed25519 key in ``secrets/`` (outside Git, readable only by the owner) and writes the
public part to ``app/update_key.py``. The secret key must have a backup in a safe place: without it installed
servers cannot be updated from the app (only by hand).

``bundle`` takes a folder from the build scripts and makes one
``printfarm-update-<version>-<setup>-<arch>.tar`` per Docker image (``printfarm-<tag>-<arch>.tar``) and per
``.deb``, with ``release.json`` and ``release.sig``. The changelog is taken from ``CHANGELOG.md`` (the section
for the version, or the top of the file).
"""
from __future__ import annotations

import argparse
import base64
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
KEY = ROOT / "secrets" / "release-signing.key"


def load_private(path: Path = KEY):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    if not path.is_file():
        raise SystemExit(f"{path} not found. Run: python3 packaging/release.py keygen")
    return Ed25519PrivateKey.from_private_bytes(base64.b64decode(path.read_text().strip()))


def keygen() -> int:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    if KEY.exists():
        raise SystemExit(f"{KEY} already exists. Delete it only if you want to make a new one (old servers then reject new packages).")
    k = Ed25519PrivateKey.generate()
    raw = k.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw, serialization.NoEncryption())
    pub = k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    KEY.parent.mkdir(mode=0o700, exist_ok=True)
    KEY.touch(mode=0o600)
    KEY.write_text(base64.b64encode(raw).decode() + "\n")
    write_public(base64.b64encode(pub).decode())
    print(f"New key: {KEY} (take a backup). Public key written to app/update_key.py.")
    return 0


def write_public(b64: str) -> None:
    (ROOT / "app" / "update_key.py").write_text(
        '"""Public key for the releases (Ed25519). Made with packaging/release.py keygen.\n\n'
        'The app installs only updates signed with the secret part (secrets/release-signing.key, outside Git). If the\n'
        'key is changed, new packages must be installed by hand once.\n"""\n'
        f'PUBLIC_KEY = "{b64}"\n', encoding="utf-8")


def changelog(version: str) -> str:
    p = ROOT / "CHANGELOG.md"
    if not p.is_file():
        return ""
    text = p.read_text(encoding="utf-8")
    parts = re.split(r"(?m)^## ", text)
    for part in parts[1:]:
        head = part.split("\n", 1)[0]
        if version.split("+")[0].replace("~", "-") in head or version.split("+")[0] in head:
            return ("## " + part).strip()[:4000]
    return ("## " + parts[1]).strip()[:4000] if len(parts) > 1 else ""


def bundle(folders) -> int:
    from app.updates import sign_release
    sys.path.insert(0, str(ROOT / "packaging" / "deb"))
    import build as deb  # packaging/deb/build.py
    key = load_private()
    count, sha, dirty, epoch = deb.git_info()
    version = deb.deb_version(deb.upstream_version(), count, sha, deb.dev_build())
    if dirty:
        print("Warning: the working tree has uncommitted changes. The package is not marked differently from the image.")
    made = []
    for folder in map(Path, folders):
        for img in sorted(folder.glob("printfarm-*-amd64.tar")) + sorted(folder.glob("printfarm-*-arm64.tar")):
            if img.name.startswith(("printfarm-slicer-", "printfarm-update-")):
                continue
            m = re.fullmatch(r"printfarm-(.+)-(amd64|arm64)\.tar", img.name)
            tag, arch = m.group(1), m.group(2)
            info = {"version": version, "tag": tag, "kind": "docker", "arch": arch, "image": img.name,
                    "changelog": changelog(version), "epoch": epoch}
            out = folder / f"printfarm-update-{version}-docker-{arch}.tar"
            made.append(sign_release(info, {img.name: img}, key, out))
        for d in sorted(folder.glob("printfarm_*_*.deb")):
            arch = d.stem.rsplit("_", 1)[1]
            ver = d.stem.split("_")[1]
            if ver != version:
                continue  # older builds in the same folder are not packed
            info = {"version": ver, "tag": "", "kind": "deb", "arch": arch, "deb": d.name,
                    "changelog": changelog(ver), "epoch": epoch}
            out = folder / f"printfarm-update-{ver}-deb-{arch}.tar"
            made.append(sign_release(info, {d.name: d}, key, out))
    for p in made:
        print(f"{p} ({p.stat().st_size // 1048576} MB)")
    if not made:
        raise SystemExit("found no images or .deb to pack")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("keygen")
    b = sub.add_parser("bundle")
    b.add_argument("folders", nargs="+")
    a = ap.parse_args()
    return keygen() if a.cmd == "keygen" else bundle(a.folders)


if __name__ == "__main__":
    raise SystemExit(main())
