"""Signed update packages for self-update (app/updates.py).

    python3 packaging/release.py keygen                 # once: makes secrets/release-signing.key
    python3 packaging/release.py bundle dist/…          # packs and signs what is in the folder(s)
    python3 packaging/release.py sign-sums upload/SHA256SUMS    # SHA256SUMS.sig and .sshsig beside it, for the release page
    python3 packaging/release.py verify-sums upload/SHA256SUMS  # checks it, and every file it lists that is there
    python3 packaging/release.py public-ssh                     # the public key as ssh-keygen's allowed_signers wants it

``keygen`` makes an Ed25519 key in ``secrets/`` (outside Git, readable only by the owner) and writes the
public part to ``app/update_key.py``. The secret key must have a backup in a safe place: without it installed
servers cannot be updated from the app (only by hand).

``sign-sums`` signs a release's ``SHA256SUMS`` with the same key: a detached Ed25519 signature over the file's
bytes, 64 raw bytes in ``SHA256SUMS.sig``. Anyone can check it with OpenSSL 3 and the public key in
``packaging/printfarm-release-key.pem`` (docs/operations/update.md, "Checking a download"), and the installer
checks it when both files lie beside it. It also writes ``SHA256SUMS.sshsig``: the same key's signature in the
format of ``ssh-keygen -Y sign`` (namespace ``printfarm-release``), which macOS and Windows can check with the
ssh-keygen they come with, where they have no OpenSSL 3 (the stick maker does so).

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


PEM = ROOT / "packaging" / "printfarm-release-key.pem"
# The DER head of an Ed25519 public key (SubjectPublicKeyInfo, RFC 8410), before the 32 bytes of the key.
_ED25519_SPKI = bytes.fromhex("302a300506032b6570032100")


def public_pem(b64: str) -> str:
    """The release key as PEM, for OpenSSL and the installer."""
    der = base64.b64encode(_ED25519_SPKI + base64.b64decode(b64)).decode()
    return f"-----BEGIN PUBLIC KEY-----\n{der}\n-----END PUBLIC KEY-----\n"


SSH_NAMESPACE = "printfarm-release"


def public_ssh(b64: str) -> str:
    """The release key as an OpenSSH public key line ("ssh-ed25519 AAAA..."), for ssh-keygen -Y verify."""
    blob = _ssh_string(b"ssh-ed25519") + _ssh_string(base64.b64decode(b64))
    return "ssh-ed25519 " + base64.b64encode(blob).decode()


def _ssh_string(b: bytes) -> bytes:
    return len(b).to_bytes(4, "big") + b


def _sshsig_signed_data(data: bytes) -> bytes:
    """What an SSH signature signs (OpenSSH PROTOCOL.sshsig): the namespace and the SHA-512 of the file."""
    import hashlib
    return (b"SSHSIG" + _ssh_string(SSH_NAMESPACE.encode()) + _ssh_string(b"")
            + _ssh_string(b"sha512") + _ssh_string(hashlib.sha512(data).digest()))


def sshsig(data: bytes, key) -> str:
    """An armoured SSH signature over data, as ssh-keygen -Y sign -n printfarm-release writes it."""
    from cryptography.hazmat.primitives import serialization
    pub = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    blob = (b"SSHSIG" + (1).to_bytes(4, "big")
            + _ssh_string(_ssh_string(b"ssh-ed25519") + _ssh_string(pub))
            + _ssh_string(SSH_NAMESPACE.encode()) + _ssh_string(b"") + _ssh_string(b"sha512")
            + _ssh_string(_ssh_string(b"ssh-ed25519") + _ssh_string(key.sign(_sshsig_signed_data(data)))))
    b64 = base64.b64encode(blob).decode()
    return ("-----BEGIN SSH SIGNATURE-----\n" + "\n".join(b64[i:i + 70] for i in range(0, len(b64), 70))
            + "\n-----END SSH SIGNATURE-----\n")


def sshsig_ok(data: bytes, armoured: str, public_b64: str) -> bool:
    """True when armoured is an SSH signature over data by the release key, in printfarm's namespace."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    lines = [ln.strip() for ln in armoured.strip().splitlines()]
    if len(lines) < 3 or lines[0] != "-----BEGIN SSH SIGNATURE-----" or lines[-1] != "-----END SSH SIGNATURE-----":
        return False
    try:
        blob = base64.b64decode("".join(lines[1:-1]), validate=True)
    except ValueError:
        return False
    if blob[:6] != b"SSHSIG" or int.from_bytes(blob[6:10], "big") != 1:
        return False
    parts, i = [], 10
    while i < len(blob):
        n = int.from_bytes(blob[i:i + 4], "big")
        parts.append(blob[i + 4:i + 4 + n])
        i += 4 + n
    if len(parts) != 5 or i != len(blob):
        return False
    pubkey, namespace, _reserved, hashalg, signature = parts
    want = _ssh_string(b"ssh-ed25519") + _ssh_string(base64.b64decode(public_b64))
    if pubkey != want or namespace != SSH_NAMESPACE.encode() or hashalg != b"sha512":
        return False
    if signature[:4 + 11] != _ssh_string(b"ssh-ed25519"):
        return False
    raw = signature[4 + 11:]
    raw = raw[4:4 + int.from_bytes(raw[:4], "big")]
    try:
        Ed25519PublicKey.from_public_bytes(base64.b64decode(public_b64)).verify(raw, _sshsig_signed_data(data))
    except InvalidSignature:
        return False
    return True


def sign_sums(path: Path, key=None) -> Path:
    """A detached signature over SHA256SUMS: 64 raw bytes in SHA256SUMS.sig beside it, and the same as an SSH
    signature in SHA256SUMS.sshsig (for ssh-keygen -Y verify on macOS and Windows)."""
    key = key or load_private()
    data = Path(path).read_bytes()
    sig = Path(str(path) + ".sig")
    sig.write_bytes(key.sign(data))
    Path(str(path) + ".sshsig").write_text(sshsig(data, key), encoding="ascii")
    return sig


def verify_sums(path: Path, public_b64: str = "") -> list:
    """Check the signature, then every file SHA256SUMS lists that lies beside it. Returns the files checked."""
    import hashlib

    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    if not public_b64:
        from app.update_key import PUBLIC_KEY as public_b64
    path = Path(path)
    try:
        Ed25519PublicKey.from_public_bytes(base64.b64decode(public_b64)).verify(
            Path(str(path) + ".sig").read_bytes(), path.read_bytes())
    except (InvalidSignature, FileNotFoundError) as exc:
        raise SystemExit(f"{path}: the signature does not match the release key ({type(exc).__name__})") from None
    ssh = Path(str(path) + ".sshsig")
    if ssh.is_file() and not sshsig_ok(path.read_bytes(), ssh.read_text(encoding="ascii", errors="replace"), public_b64):
        raise SystemExit(f"{ssh}: the SSH signature does not match the release key")
    checked = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        digest, _, name = line.partition(" ")
        name = name.lstrip(" ").removeprefix("*")  # "<sum>  name" (text) or "<sum> *name" (binary), as sha256sum writes
        if not name or "/" in name or name.startswith("."):
            raise SystemExit(f"SHA256SUMS: a line that is not \"<sha256>  <file>\": {line[:80]!r}")
        f = path.parent / name
        if f.is_file():
            if hashlib.sha256(f.read_bytes()).hexdigest() != digest:
                raise SystemExit(f"{name}: does not match SHA256SUMS")
            checked.append(name)
    if not checked:
        raise SystemExit(f"{path}: none of the files it lists are beside it")
    return checked


def write_public(b64: str) -> None:
    PEM.write_text(public_pem(b64), encoding="utf-8")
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
    for name in ("sign-sums", "verify-sums"):
        sub.add_parser(name).add_argument("sums")
    sub.add_parser("public-ssh")
    a = ap.parse_args()
    if a.cmd == "public-ssh":
        sys.path.insert(0, str(ROOT))
        from app.update_key import PUBLIC_KEY
        print(public_ssh(PUBLIC_KEY))
        return 0
    if a.cmd == "sign-sums":
        print(sign_sums(Path(a.sums)))
        print(str(a.sums) + ".sshsig")
        return 0
    if a.cmd == "verify-sums":
        print(f"OK: the signature matches, and {len(verify_sums(Path(a.sums)))} files match SHA256SUMS")
        return 0
    return keygen() if a.cmd == "keygen" else bundle(a.folders)


if __name__ == "__main__":
    raise SystemExit(main())
