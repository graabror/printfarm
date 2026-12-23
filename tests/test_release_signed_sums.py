"""A signed SHA256SUMS on the release (operator 2026-12-09): packaging/release.py signs it
with the release key, anyone can check it with OpenSSL 3 and packaging/printfarm-release-key.pem, and the
installer checks it when both files lie beside it."""
from __future__ import annotations

import base64
import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packaging"))
import release  # noqa: E402  packaging/release.py

from app.update_key import PUBLIC_KEY  # noqa: E402


def _key():
    k = Ed25519PrivateKey.generate()
    pub = k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return k, base64.b64encode(pub).decode()


def _sums(folder: Path, files: dict) -> Path:
    for name, data in files.items():
        (folder / name).write_bytes(data)
    sums = folder / "SHA256SUMS"
    sums.write_text("".join(f"{hashlib.sha256(d).hexdigest()}  {n}\n" for n, d in files.items()))
    return sums


def test_the_pem_in_the_repository_is_the_release_key():
    assert (ROOT / "packaging" / "printfarm-release-key.pem").read_text() == release.public_pem(PUBLIC_KEY)


def test_sign_and_verify_sums(tmp_path):
    key, pub = _key()
    sums = _sums(tmp_path, {"printfarm-installer.sh": b"installer", "Printfarm-guide.pdf": b"guide"})
    sig = release.sign_sums(sums, key)
    assert sig.name == "SHA256SUMS.sig" and len(sig.read_bytes()) == 64
    assert release.verify_sums(sums, pub) == ["printfarm-installer.sh", "Printfarm-guide.pdf"]
    (tmp_path / "Printfarm-guide.pdf").write_bytes(b"changed")
    with pytest.raises(SystemExit, match="does not match SHA256SUMS"):
        release.verify_sums(sums, pub)
    sums.write_text(sums.read_text() + "0" * 64 + "  extra\n")
    with pytest.raises(SystemExit, match="signature does not match"):
        release.verify_sums(sums, pub)


def _openssl3():
    exe = shutil.which("openssl")
    if not exe:
        return None
    out = subprocess.run([exe, "version"], capture_output=True, text=True).stdout
    return exe if out.startswith("OpenSSL 3") or out.startswith("OpenSSL 4") else None


@pytest.mark.skipif(_openssl3() is None, reason="needs OpenSSL 3 (Linux has it; macOS has LibreSSL)")
def test_openssl_checks_the_signature_as_the_docs_say(tmp_path):
    key, pub = _key()
    sums = _sums(tmp_path, {"a": b"a"})
    release.sign_sums(sums, key)
    (tmp_path / "key.pem").write_text(release.public_pem(pub))
    cmd = [_openssl3(), "pkeyutl", "-verify", "-pubin", "-inkey", str(tmp_path / "key.pem"), "-rawin",
           "-in", str(sums), "-sigfile", str(sums) + ".sig"]
    assert subprocess.run(cmd, capture_output=True).returncode == 0
    sums.write_text("changed\n")
    assert subprocess.run(cmd, capture_output=True).returncode != 0


def _run_installer(tmp_path: Path, openssl_version: str, openssl_rc: int, list_right: bool,
                   source: str = "installer.sh", name: str = "printfarm-deb-installer.sh",
                   listed: str = "") -> subprocess.CompletedProcess:
    """The installer, check only, as root (a stand-in for id), with SHA256SUMS and .sig beside it and a stand-in
    for openssl that says which version it is and whether the signature matched."""
    bin_dir, stick = tmp_path / "bin", tmp_path / "stick"
    bin_dir.mkdir(parents=True)
    stick.mkdir(parents=True)
    (bin_dir / "id").write_text('#!/bin/sh\n[ "$1" = -u ] && echo 0 || /usr/bin/id "$@"\n')
    (bin_dir / "openssl").write_text(f'#!/bin/sh\n[ "$1" = version ] && echo "{openssl_version}" && exit 0\nexit {openssl_rc}\n')
    if shutil.which("sha256sum") is None:  # macOS: the installer uses sha256sum, as Linux has
        (bin_dir / "sha256sum").write_text('#!/bin/sh\nshasum -a 256 "$@"\n')
    for f in bin_dir.iterdir():
        f.chmod(0o755)
    inst = stick / name
    inst.write_text((ROOT / "packaging" / "usb" / source).read_text().replace("@VERSION@", "1.0.13"))
    digest = hashlib.sha256(inst.read_bytes()).hexdigest() if list_right else "0" * 64
    (stick / "SHA256SUMS").write_text(f"{digest}  {listed or name}\n")
    (stick / "SHA256SUMS.sig").write_bytes(b"x" * 64)
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "PRINTFARM_INSTALL_CHILD": "1"}
    return subprocess.run(["sh", str(inst), "--check"], env=env, capture_output=True, text=True, timeout=60)


@pytest.mark.parametrize("source,name,listed", [
    ("installer.sh", "printfarm-deb-installer.sh", ""),
    ("install-linux.sh", "printfarm-install-linux.sh", ""),
    # the same file under its old name, kept so old links and guides still work (S9): the list names it by its new name too
    ("install-linux.sh", "printfarm-installer.sh", "printfarm-install-linux.sh"),
])
def test_the_installer_checks_the_signed_sums_beside_it(tmp_path, source, name, listed):
    kw = dict(source=source, name=name, listed=listed)
    r = _run_installer(tmp_path / "ok", "OpenSSL 3.0.13 30 Jan 2024", 0, True, **kw)
    assert "This installer matches its entry in the signed SHA256SUMS beside it" in r.stdout and "Checking a download" in r.stdout
    r = _run_installer(tmp_path / "badsig", "OpenSSL 3.0.13 30 Jan 2024", 1, True, **kw)
    assert r.returncode != 0 and "does not match printfarm's release key" in r.stdout
    assert "Nothing on the machine has been changed." in r.stdout
    r = _run_installer(tmp_path / "other", "OpenSSL 3.0.13 30 Jan 2024", 0, False, **kw)
    assert r.returncode != 0 and "that the signed SHA256SUMS beside it lists" in r.stdout
    r = _run_installer(tmp_path / "old", "LibreSSL 3.3.6", 1, True, **kw)
    assert "no OpenSSL 3 to check it" in r.stdout and "does not match" not in r.stdout


def test_the_installer_says_so_when_the_list_is_not_beside_it(tmp_path):
    """Kvalitet M1: without SHA256SUMS and .sig the installer says so in one line, as update.md says."""
    r = _run_installer(tmp_path, "OpenSSL 3.0.13 30 Jan 2024", 0, True)
    (tmp_path / "stick" / "SHA256SUMS.sig").unlink()
    env = {**os.environ, "PATH": f"{tmp_path / 'bin'}:{os.environ['PATH']}", "PRINTFARM_INSTALL_CHILD": "1"}
    r = subprocess.run(["sh", str(tmp_path / "stick" / "printfarm-deb-installer.sh"), "--check"], env=env,
                       capture_output=True, text=True, timeout=60)
    assert "Cannot check this download against the signed release list." in r.stdout
    doc = (ROOT / "docs" / "operations" / "update.md").read_text()
    assert "It cannot prove that the file is printfarm's" in doc and "says so in one line" in doc


def test_the_installer_is_built_with_the_release_key():
    sys.path.insert(0, str(ROOT / "packaging" / "usb"))
    text = (ROOT / "packaging" / "usb" / "installer.sh").read_text()
    build = (ROOT / "packaging" / "usb" / "build.py").read_text()
    assert "RELEASE_KEY='@RELEASE_KEY@'" in text and '"@RELEASE_KEY@"' in build and "printfarm-release-key.pem" in build
    assert "openssl pkeyutl -verify -pubin" in text and "-rawin" in text



def test_verify_sums_reads_what_sha256sum_writes_and_fails_on_nothing(tmp_path):
    key, pub = _key()
    (tmp_path / "a").write_bytes(b"a")
    sums = tmp_path / "SHA256SUMS"
    sums.write_text(f"{hashlib.sha256(b'a').hexdigest()} *a\n\n")  # binary marker and a blank line
    release.sign_sums(sums, key)
    assert release.verify_sums(sums, pub) == ["a"]
    (tmp_path / "a").unlink()
    with pytest.raises(SystemExit, match="none of the files"):
        release.verify_sums(sums, pub)


def test_sign_sums_also_writes_an_ssh_signature(tmp_path):
    """Operator 2026-12-18: SHA256SUMS.sshsig, the same key's signature in ssh-keygen's format, for a Mac or a
    Windows PC without OpenSSL 3 (the stick maker checks it there)."""
    key, pub = _key()
    sums = _sums(tmp_path, {"printfarm-install-linux.sh": b"installer"})
    release.sign_sums(sums, key)
    ssh = (tmp_path / "SHA256SUMS.sshsig").read_text()
    assert ssh.startswith("-----BEGIN SSH SIGNATURE-----\n") and ssh.rstrip().endswith("-----END SSH SIGNATURE-----")
    assert all(len(line) <= 70 for line in ssh.splitlines())
    assert release.sshsig_ok(sums.read_bytes(), ssh, pub)
    assert not release.sshsig_ok(sums.read_bytes() + b"x", ssh, pub)
    assert not release.sshsig_ok(sums.read_bytes(), ssh, _key()[1])
    assert not release.sshsig_ok(sums.read_bytes(), "not a signature", pub)
    # verify_sums refuses a .sshsig that does not match, also when the .sig does
    other, _ = _key()
    (tmp_path / "SHA256SUMS.sshsig").write_text(release.sshsig(sums.read_bytes(), other))
    with pytest.raises(SystemExit, match="SSH signature does not match"):
        release.verify_sums(sums, pub)


def _ssh_keygen_verifies() -> bool:
    exe = shutil.which("ssh-keygen")
    if not exe:
        return False
    r = subprocess.run([exe, "-Y", "verify"], capture_output=True, text=True)
    return "illegal option" not in r.stderr and "unknown option" not in r.stderr


@pytest.mark.skipif(not _ssh_keygen_verifies(), reason="needs ssh-keygen with -Y verify (OpenSSH 8.1 or newer)")
def test_ssh_keygen_checks_the_signature_as_the_docs_say(tmp_path):
    key, pub = _key()
    sums = _sums(tmp_path, {"a": b"a"})
    release.sign_sums(sums, key)
    (tmp_path / "allowed_signers").write_text(f"printfarm {release.public_ssh(pub)}\n")
    cmd = ["ssh-keygen", "-Y", "verify", "-f", str(tmp_path / "allowed_signers"), "-I", "printfarm",
           "-n", "printfarm-release", "-s", str(tmp_path / "SHA256SUMS.sshsig")]
    r = subprocess.run(cmd, input=sums.read_bytes(), capture_output=True)
    assert r.returncode == 0 and r.stdout.startswith(b"Good"), r.stderr
    r = subprocess.run(cmd, input=sums.read_bytes() + b"changed", capture_output=True)
    assert r.returncode != 0


def test_the_stick_makers_ssh_key_is_the_release_key():
    from tests.test_usb import usb_build as build  # packaging/usb/build.py, by its path (another "build" may be loaded)
    assert build.release_ssh_key() == release.public_ssh(PUBLIC_KEY)
    out = subprocess.run([sys.executable, str(ROOT / "packaging" / "release.py"), "public-ssh"], capture_output=True,
                         text=True, check=True).stdout.strip()
    assert out == release.public_ssh(PUBLIC_KEY)
