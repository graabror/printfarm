"""Install from a USB stick (packaging/usb) and start-up on several ports (app/serve.py)."""
from __future__ import annotations

import hashlib
import json
import re
import zipfile
import importlib.util
import socket
import subprocess
from pathlib import Path

import pytest

from app import serve

ROOT = Path(__file__).resolve().parents[1]
USB = ROOT / "packaging" / "usb"
_spec = importlib.util.spec_from_file_location("usb_build", USB / "build.py")
usb_build = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(usb_build)


def test_ports_are_parsed_in_order_without_duplicates():
    assert serve.ports(None) == [8000]
    assert serve.ports("") == [8000]
    assert serve.ports("8000,80") == [8000, 80]
    assert serve.ports(" 8000 , 80, 8000 ") == [8000, 80]
    for bad in ("http", "0", "70000", "80;81"):
        with pytest.raises(SystemExit):
            serve.ports(bad)


def _busy_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    s.listen(1)
    return s, s.getsockname()[1]


def test_first_port_is_required_and_the_others_are_optional(capsys):
    busy, port = _busy_port()
    try:
        with pytest.raises(SystemExit):
            serve.open_sockets("127.0.0.1", [port])
        socks = serve.open_sockets("127.0.0.1", [0, port])
        assert len(socks) == 1
        assert f"port {port} is not available" in capsys.readouterr().err
        for s in socks:
            s.close()
    finally:
        busy.close()


def _fake_debs(tmp: Path):
    debs = {}
    for arch in usb_build.ARCHES:
        p = tmp / f"printfarm_9.9.9~test_{arch}.deb"
        p.write_bytes(arch.encode() * 5000 + b"\n\x00\xff binary\n")
        debs[arch] = p
    return debs


def test_installer_carries_both_packages_and_unpacks_them_with_tail_and_tar(tmp_path):
    debs = _fake_debs(tmp_path)
    inst = tmp_path / "printfarm-installer.sh"
    inst.write_bytes(usb_build.installer("9.9.9~test", debs))
    text = inst.read_bytes().split(usb_build.MARKER)[0].decode()
    assert 'VERSION="9.9.9~test"' in text and "@" not in "".join(
        line for line in text.splitlines() if line.startswith(("VERSION=", "DEB_", "SHA_")))
    for arch, p in debs.items():
        assert f'SHA_{arch}="{hashlib.sha256(p.read_bytes()).hexdigest()}"' in text
    subprocess.run(["sh", "-n", str(inst)], check=True)
    # The same unpacking installer.sh does on the machine
    out = tmp_path / "ut"
    out.mkdir()
    skip = subprocess.run(["awk", "/^__PAYLOAD_BELOW__$/ { print NR + 1; exit }", str(inst)],
                          capture_output=True, text=True, check=True).stdout.strip()
    subprocess.run(f'tail -n +{skip} "{inst}" | tar -xf - -C "{out}" "{debs["arm64"].name}"', shell=True, check=True)
    assert (out / debs["arm64"].name).read_bytes() == debs["arm64"].read_bytes()
    assert not (out / debs["amd64"].name).exists()
    # The build is the same every time
    assert usb_build.installer("9.9.9~test", debs) == inst.read_bytes()


def test_help_runs_without_root():
    r = subprocess.run(["sh", str(USB / "installer.sh"), "--help"], capture_output=True, text=True, check=True)
    assert "sudo sh /media/*/*/printfarm-installer.sh" in r.stdout


def test_installer_never_fetches_from_the_net_and_keeps_settings():
    s = (USB / "installer.sh").read_text()
    assert "dpkg -i --force-confold" in s
    # The simple way never fetches anything. Only the Docker way does, and only when Docker is missing
    # (operator 2026-12-06, docs/design/installer-docker.md).
    a, b = s.index("# --- 1b."), s.index("# --- 2. the package from the file")
    simple = s[:a] + s[b:]
    # The address report asks the machine's own addresses, with whatever program the machine has. It is the
    # only place curl and wget are named outside the Docker way, and it asks for /healthz and nothing else.
    ask = simple[simple.index("answers() {"):simple.index("show_addresses() {")]
    assert re.findall(r'(?:curl|wget) [^|\n]*"(\$1[^"]*)"', ask) == ["$1/healthz", "$1/healthz"]
    simple = simple.replace(ask, "")
    for pick in ("elif command -v curl >/dev/null 2>&1; then ASK_WITH=curl", "elif command -v wget >/dev/null 2>&1; then ASK_WITH=wget"):
        simple = simple.replace(pick, "")
    for word in ("curl", "wget", "apt-get update", "apt-get install", "$APT ", "download.docker.com"):
        assert word not in simple, word
    docker = s[a:b]
    fetch = docker[docker.index('if [ "$NEED_DOCKER" = yes ]; then\n    step "Installing Docker'):docker.index('step "Setting up printfarm')]
    rest = docker.replace(fetch, "")
    for word in ("curl -", "wget", "$APT "):
        assert word in fetch or word == "wget"
        assert word not in rest, word
    assert s.endswith("__PAYLOAD_BELOW__\n")


def test_guide_and_deb_agree_on_the_command_and_ports():
    guide = (USB / "guide.html").read_text()
    assert "sudo sh /media/*/*/printfarm-installer.sh" in guide and "@VERSION@" in guide
    env = (ROOT / "packaging" / "deb" / "files" / "printfarm.env").read_text()
    assert "PRINTFARM_PORT=8000,80" in env
    unit = (ROOT / "packaging" / "deb" / "files" / "printfarm.service").read_text()
    assert "AmbientCapabilities=CAP_NET_BIND_SERVICE" in unit and "CapabilityBoundingSet=CAP_NET_BIND_SERVICE" in unit
    assert "app.serve" in (ROOT / "packaging" / "deb" / "files" / "printfarm-server").read_text()


def test_backup_scan_lists_printfarm_copies_newest_first_and_skips_the_rest(tmp_path, capsys):
    from app import cli
    from tests.test_backup import _setup
    data, _db, b = _setup(tmp_path)
    usb = tmp_path / "usb"
    usb.mkdir()
    old = b.create(["settings"], kind="manual")
    new = b.create(["settings", "history", "files"], passphrase="riktig passordfrase", kind="auto")
    for p, when in ((old, "2026-11-01T08:00:00+00:00"), (new, "2026-12-01T20:30:00+00:00")):
        with zipfile.ZipFile(p) as z:
            items = {n: z.read(n) for n in z.namelist()}
        m = json.loads(items["manifest.json"])
        m["created_at"] = when
        items["manifest.json"] = json.dumps(m).encode()
        with zipfile.ZipFile(usb / p.name, "w") as z:
            for n, v in items.items():
                z.writestr(n, v)
    (usb / "ferie.zip").write_bytes(b"ikke en zip")
    with zipfile.ZipFile(usb / "annet.zip", "w") as z:
        z.writestr("manifest.json", json.dumps({"format": "noe-annet"}))
    (usb / ("._" + new.name)).write_bytes(b"\x00\x05\x16\x07")  # Mac leftovers on FAT

    found = cli.scan_backups(usb)
    assert [f["path"].name for f in found] == [new.name, old.name]
    assert found[0]["key"] is True and found[0]["files"] is True and found[0]["printers"] == 1
    assert found[1]["key"] is False and found[1]["files"] is False
    assert cli.main(["backup-scan", str(usb)]) == 0
    lines = capsys.readouterr().out.strip().split("\n")
    assert len(lines) == 2 and lines[0].split("\t")[0].endswith(new.name)
    assert re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d", lines[0].split("\t")[1])  # 24 t
    assert lines[0].split("\t")[2:] == ["1", "0", "yes", "yes"]
    assert cli.scan_backups(tmp_path / "finnes-ikke") == []


def test_installer_is_in_english():
    """Operator 2026-12-06: the installer and guide are English only."""
    s = (USB / "installer.sh").read_text()
    for word in ("--sjekk", "--hjelp", "installasjon.log", "minnepinne", "STOPP", "Ferdig", "Kontrollerer"):
        assert word not in s, word
    assert "--check" in s and "printfarm-install.log" in s and "printfarm-install.txt" in s
    guide = (USB / "guide.html").read_text()
    assert '<html lang="en">' in guide
    for word in ("Veiledning", "minnepinne", "skriver"):
        assert word not in guide, word


def test_installer_offers_backups_only_on_a_fresh_install():
    s = (USB / "installer.sh").read_text()
    block = s[s.index("# --- 6b."):s.index("# --- 7.")]
    assert 'if [ "$ACTION" = install ]; then' in block
    assert "backup-scan" in block and "printfarm restore --yes" in block and "0) Do not restore anything" in block


def test_installer_matches_the_cli_output():
    """The installer reads backup-scan's yes/no and the restore warning from app/cli.py of the same version."""
    s = (USB / "installer.sh").read_text()
    cli = (ROOT / "app" / "cli.py").read_text()
    assert '$5 == "no"' in s and '"yes" if f["key"] else "no"' in cli
    assert 'grep -q "must be entered again"' in s and "They must be entered again." in cli


def test_printers_whose_codes_cannot_be_read_do_not_stop_the_app(tmp_path):
    """A backup restored without the key: the code cannot be read with the key on the new machine. The app must start,
    and the printer gets an empty code until it is entered again."""
    from cryptography.fernet import Fernet
    from app.adapters.base import PrinterConfig
    from app.adapters.registry import AdapterFactory
    from app.secretbox import SecretBox

    old, new = SecretBox(Fernet.generate_key()), SecretBox(Fernet.generate_key())
    blob = old.seal({"access_code": "12345678"})
    with pytest.raises(RuntimeError):
        new.open(blob)
    with pytest.raises(RuntimeError):
        new.open(new._f.encrypt(b"ikke json"))  # damaged content

    class Repo:
        def secret(self, pid):
            return new.open(blob)

        def fingerprint(self, pid):
            return None

        def set_fingerprint(self, pid, fp):
            pass

    cfg = PrinterConfig(id="p1", name="P1S", vendor="bambu", model="P1S", transport="bambu_lan", host="192.0.2.5",
                        serial="01P00A000000000", stale_after_s=30.0)
    assert AdapterFactory(Repo())(cfg) is not None


def _func(s: str, name: str) -> str:
    start = s.index(f"\n{name}() {{\n")
    return s[start:s.index("\n}\n", start)]


def test_installer_asks_who_must_log_in_only_on_a_fresh_install():
    """Operator 2026-12-06 (docs/design/installer-docker.md, I1): the default is login only from outside, the first
    administrator is made with the app's own command, and an update keeps what is there.
    """
    s = (USB / "installer.sh").read_text()
    ask = _func(s, "ask_login")
    assert "''|2) LOGIN=remote ;;" in ask and "1) LOGIN=off ;;" in ask and "3) LOGIN=all ;;" in ask
    assert "LOGIN=remote\n    note \"Cannot ask (no keyboard)" in ask
    simple = s[s.index("# --- 3b."):s.index("# --- 4.")]
    assert 'if [ "$ACTION" = install ]; then\n  ask_login\nfi' in simple
    # asked after the check-only exit of the simple way and before its first change to the machine
    assert s.rindex('if [ "$MODE" = check ]; then') < s.index("# --- 3b.") < s.index("# --- 4.")
    env = s[s.index("# The login choice goes into printfarm.env"):s.index("# --- 6. is it running?")]
    assert '[ "$ACTION" = install ]' in env and "PRINTFARM_REQUIRE_LOGIN=$LOGIN" in env
    make = s[s.index("# --- 6c."):s.index("# --- 7.")]
    assert 'printfarm create-admin --username "$ADMIN"' in make and '[ -z "$RESTORED" ]' in make
    # the installer never reads or stores the password itself
    assert "read -r PASS" not in s and "read -rs" not in s and "stty -echo" not in s
    from app.web.access import MODES
    assert MODES == ("off", "remote", "all")
    cli = (ROOT / "app" / "cli.py").read_text()
    assert '"create-admin"' in cli and 'PRINTFARM_ADMIN_PASSWORD' in cli
    guide = (USB / "guide.html").read_text()
    assert "Choose who must log in" in guide


def test_docker_way_is_a_choice_and_never_touches_an_existing_installation():
    """Operator 2026-12-06 (docs/design/installer-docker.md, I2): simple is the default, the Docker way needs the
    delivery folder next to the file, an installation in Docker is left alone, and no program is removed.
    """
    s = (USB / "installer.sh").read_text()
    d = s[s.index("# --- 1b."):s.index("# --- 2. the package from the file")]
    # only where the .deb is not installed, and before the package is unpacked
    assert 'if [ "$DEB_HERE" = no ]; then' in d and "''|1) WAY=simple ;;" in d and "2) WAY=docker ;;" in d
    assert 'WAY=simple\n    note "Simple: printfarm is installed directly on the machine, without Docker."' in d
    # an installation in Docker is found and left alone, before any question
    found = d[:d.index('step "How to install"')]
    assert "docker ps -a --format" in found and "This file does not change an installation in Docker." in found
    assert "exit 0" in found
    # left alone: finished by this file, has a database, or set up by hand in another folder
    assert '[ -f "$DDIR/.installed" ] || [ -f "$DDIR/data/printfarm.sqlite3" ]' in found
    assert "com.docker.compose.project.working_dir" in found
    # an attempt that never answered is set up again, and the mark is written only after printfarm answers
    assert "UNFINISHED=yes" in found and "did not finish. It is set up again." in d
    assert d.index('note "printfarm answers."') < d.index('> "$DDIR/.installed"')
    # Docker that is there is used as it is; another Docker is never removed
    assert "It is used as it is." in d and "This file never removes programs." in d
    for word in ("apt-get remove", "apt remove", "apt-get purge", "docker rm", "docker rmi", "docker system prune",
                 "compose down", "rm -rf /"):
        # the move to Docker prints how to remove the old package, and takes its own half-made installation
        # down when it goes back (test_moving_to_docker_... below)
        rest = s.replace('echo "        sudo apt-get remove printfarm"', "").replace(
            '( cd "$DDIR" && docker compose down ) > /dev/null 2>&1 || true', "").replace(
            'echo "        cd $DDIR && sudo docker compose down"', "")
        assert word not in rest, word
    # Docker's own instructions (docs.docker.com/engine/install, read 2026-12-06)
    for line in ("https://download.docker.com/linux/$DREPO/gpg", "/etc/apt/keyrings/docker.asc",
                 "/etc/apt/sources.list.d/docker.sources", "Signed-By: /etc/apt/keyrings/docker.asc",
                 "docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin",
                 "ubuntu/noble|ubuntu/resolute|debian/bookworm|debian/trixie"):
        assert line in d, line
    # the questions and the checks come before the first change
    first_change = d.index("CHANGED=yes")
    for marker in ("check_sum \"$f\"", "|| ask_login\n", 'step "Automatic slicing"', 'if [ "$MODE" = check ]; then'):
        assert d.index(marker) < first_change, marker
    # the files the installer copies are the ones the Docker delivery has (packaging/docker)
    docker = ROOT / "packaging" / "docker"
    for name in ("compose.yaml", "printfarm.env"):
        assert (docker / name).exists() and name in d
    for name in ("printfarm-update.path", "printfarm-update.service"):
        assert (docker / "systemd" / name).exists() and name in d
    assert (docker / "files" / "printfarm-update").exists()
    compose = (docker / "compose.yaml").read_text()
    assert "image: printfarm:@TAG@" in compose and "profiles: [slicer]" in compose and "./data:/data" in compose
    assert "PRINTFARM_REQUIRE_LOGIN=" in (docker / "printfarm.env").read_text()
    # the slicer key is made on the machine and never printed
    assert "PRINTFARM_SLICER_KEY=%s" in d and "/dev/urandom" in d and 'note "$KEY' not in d and "echo \"$KEY" not in d


def _fake_docker_source(root: Path, dist: str, code: str, arch: str, versions) -> None:
    """A folder laid out like download.docker.com, with one file per package and version."""
    pool = root / dist / "dists" / code / "pool" / "stable" / arch
    pool.mkdir(parents=True)
    paras = []
    for pkg in ("containerd.io", "docker-ce", "docker-ce-cli", "docker-buildx-plugin", "docker-compose-plugin"):
        for ver in versions:
            name = f"{pkg}_{ver.split(':')[-1]}_{arch}.deb"
            (pool / name).write_bytes(f"{pkg} {ver} {arch}".encode())
            paras.append(
                f"Package: {pkg}\nArchitecture: {arch}\nVersion: {ver}\n"
                f"Filename: dists/{code}/pool/stable/{arch}/{name}\nSize: {(pool / name).stat().st_size}\n"
                f"SHA256: {hashlib.sha256((pool / name).read_bytes()).hexdigest()}\nDescription: test\n"
            )
    lists = root / dist / "dists" / code / "stable" / f"binary-{arch}"
    lists.mkdir(parents=True)
    (lists / "Packages").write_text("\n".join(paras))
    digest = hashlib.sha256((lists / "Packages").read_bytes()).hexdigest()
    size = (lists / "Packages").stat().st_size
    (root / dist / "dists" / code / "InRelease").write_text(
        "-----BEGIN PGP SIGNED MESSAGE-----\nHash: SHA512\n\nOrigin: Docker\nMD5Sum:\n"
        f" 00 {size} stable/binary-{arch}/Packages\nSHA256:\n {digest} {size} stable/binary-{arch}/Packages\n"
        "-----BEGIN PGP SIGNATURE-----\n\nxxxx\n-----END PGP SIGNATURE-----\n"
    )
    (root / dist / "gpg").write_text("key")


def _run_stick(folder: Path, source: Path, **env):
    full = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "PRINTFARM_STICK_SOURCE": f"file://{source}", "PRINTFARM_STICK_YES": "1"}
    full.update(env)
    return subprocess.run(
        ["sh", str(folder / "printfarm-stick.sh")], env=full, capture_output=True, text=True, stdin=subprocess.DEVNULL
    )


def test_stick_tool_fetches_the_newest_packages_and_checks_them(tmp_path):
    source = tmp_path / "source"
    _fake_docker_source(source, "ubuntu", "noble", "arm64", ["5:29.9.2-1~ubuntu.24.04~noble", "5:29.10.1-1~ubuntu.24.04~noble"])
    folder = tmp_path / "stick"
    (folder / "printfarm-docker-9.9.9").mkdir(parents=True)
    (folder / "printfarm-docker-9.9.9" / "SHA256SUMS").write_text("")
    (folder / "printfarm-docker-9.9.9" / "printfarm-9.9.9-arm64.tar").write_bytes(b"x")
    (folder / "printfarm-stick.sh").write_bytes((USB / "printfarm-stick.sh").read_bytes())

    # Without the installer next to it the tool stops and fetches nothing.
    r = _run_stick(folder, source, PRINTFARM_STICK_SYSTEM="ubuntu-24.04", PRINTFARM_STICK_ARCH="arm64")
    assert r.returncode == 1 and "printfarm-installer.sh is not in this folder" in r.stderr
    assert not (folder / "docker").exists()
    (folder / "printfarm-installer.sh").write_text("#!/bin/sh\n")

    # Nobody at the keyboard and no answer given: it stops instead of guessing.
    r = _run_stick(folder, source)
    assert r.returncode == 1 and "PRINTFARM_STICK_SYSTEM is not set" in r.stderr

    r = _run_stick(folder, source, PRINTFARM_STICK_SYSTEM="ubuntu-24.04", PRINTFARM_STICK_ARCH="arm64")
    assert r.returncode == 0, r.stdout + r.stderr
    got = folder / "docker" / "ubuntu-noble" / "arm64"
    debs = sorted(p.name for p in got.glob("*.deb"))
    assert len(debs) == 5 and all("29.10.1" in d for d in debs)  # 29.10 is newer than 29.9
    assert (got / "InRelease").exists() and (got / "Packages").exists()
    assert (folder / "docker" / "docker.asc").read_text() == "key"
    assert "docker-ce_29.10.1" in (folder / "docker" / "SOURCE.txt").read_text()

    # A second run keeps what is there, and an older package left in the folder is removed.
    (got / "docker-ce_29.9.2-1~ubuntu.24.04~noble_arm64.deb").write_bytes(b"old")
    r = _run_stick(folder, source, PRINTFARM_STICK_SYSTEM="ubuntu-24.04", PRINTFARM_STICK_ARCH="arm64")
    assert r.returncode == 0 and "already here" in r.stdout and "Removing an older package" in r.stdout
    assert len(list(got.glob("*.deb"))) == 5

    # A package that does not match Docker's list is refused and not kept.
    pool = source / "ubuntu" / "dists" / "noble" / "pool" / "stable" / "arm64"
    (pool / "docker-ce_29.10.1-1~ubuntu.24.04~noble_arm64.deb").write_bytes(b"tampered")
    (got / "docker-ce_29.10.1-1~ubuntu.24.04~noble_arm64.deb").unlink()
    r = _run_stick(folder, source, PRINTFARM_STICK_SYSTEM="ubuntu-24.04", PRINTFARM_STICK_ARCH="arm64")
    assert r.returncode == 1 and "does not match its checksum" in r.stderr
    assert not (got / "docker-ce_29.10.1-1~ubuntu.24.04~noble_arm64.deb").exists()


def test_stick_tool_brings_what_docker_needs_from_debian(tmp_path):
    import gzip

    source = tmp_path / "source"
    _fake_docker_source(source, "debian", "trixie", "arm64", ["5:29.10.1-1~debian.13~trixie"])
    # Debian's own list: iptables needs a library, libc6 and a required package; nftables needs an
    # important one and offers an alternative that must not be followed.
    debian = tmp_path / "debian"
    pool = debian / "pool" / "main"
    pool.mkdir(parents=True)
    entries = {
        "iptables": ("optional", "libip4tc2 (= 1.8.11-2), libc6 (>= 2.38), base-thing"),
        "nftables": ("important", "netbase (>= 6.0) | other-thing, libip4tc2"),
        "libip4tc2": ("optional", "libc6 (>= 2.38)"),
        "libc6": ("optional", ""),
        "base-thing": ("required", ""),
        "netbase": ("important", ""),
        "other-thing": ("optional", ""),
        "unrelated": ("optional", ""),
    }
    paras = []
    for name, (priority, depends) in entries.items():
        deb = pool / f"{name}_1_arm64.deb"
        deb.write_bytes(name.encode())
        paras.append(
            f"Package: {name}\nVersion: 1\nPriority: {priority}\n" + (f"Depends: {depends}\n" if depends else "")
            + f"Filename: pool/main/{deb.name}\nSize: {deb.stat().st_size}\n"
            f"SHA256: {hashlib.sha256(deb.read_bytes()).hexdigest()}\n"
        )
    lists = debian / "dists" / "trixie" / "main" / "binary-arm64"
    lists.mkdir(parents=True)
    (lists / "Packages.gz").write_bytes(gzip.compress("\n".join(paras).encode()))
    digest = hashlib.sha256((lists / "Packages.gz").read_bytes()).hexdigest()
    (debian / "dists" / "trixie" / "InRelease").write_text(
        "-----BEGIN PGP SIGNED MESSAGE-----\n\nSHA256:\n"
        f" {digest} {(lists / 'Packages.gz').stat().st_size} main/binary-arm64/Packages.gz\n"
        "-----BEGIN PGP SIGNATURE-----\n"
    )
    folder = tmp_path / "stick"
    (folder / "printfarm-docker-9.9.9").mkdir(parents=True)
    (folder / "printfarm-docker-9.9.9" / "SHA256SUMS").write_text("")
    (folder / "printfarm-installer.sh").write_text("#!/bin/sh\n")
    (folder / "printfarm-stick.sh").write_bytes((USB / "printfarm-stick.sh").read_bytes())

    r = _run_stick(folder, source, PRINTFARM_STICK_SYSTEM="debian-13", PRINTFARM_STICK_ARCH="arm64",
                   PRINTFARM_STICK_SYSTEM_SOURCE=f"file://{debian}")
    assert r.returncode == 0, r.stdout + r.stderr
    system = folder / "docker" / "debian-trixie" / "arm64" / "system"
    assert sorted(p.name.split("_")[0] for p in system.glob("*.deb")) == ["iptables", "libip4tc2", "netbase", "nftables"]
    assert (system / "InRelease").exists() and (system / "Packages.gz").read_bytes() == (lists / "Packages.gz").read_bytes()
    assert len(list((system.parent).glob("*.deb"))) == 5  # Docker's own stay beside, not in system/
    assert "debian-trixie/arm64/system/iptables_1_arm64.deb" in (folder / "docker" / "SOURCE.txt").read_text()

    # Ubuntu has both programs, so nothing of the system's is brought there.
    _fake_docker_source(source, "ubuntu", "noble", "arm64", ["5:29.10.1-1~ubuntu.24.04~noble"])
    r = _run_stick(folder, source, PRINTFARM_STICK_SYSTEM="ubuntu-24.04", PRINTFARM_STICK_ARCH="arm64",
                   PRINTFARM_STICK_SYSTEM_SOURCE=f"file://{debian}")
    assert r.returncode == 0, r.stdout + r.stderr
    assert not (folder / "docker" / "ubuntu-noble" / "arm64" / "system").exists()


def test_stick_tool_fetches_the_full_orcaslicer_from_a_registry_without_docker(tmp_path):
    import tarfile

    source = tmp_path / "source"
    _fake_docker_source(source, "ubuntu", "noble", "arm64", ["5:29.10.1-1~ubuntu.24.04~noble"])
    # A registry as a folder: the tag gives a list with one image per processor and an attestation.
    reg = tmp_path / "registry" / "v2" / "linuxserver" / "orcaslicer"
    (reg / "manifests").mkdir(parents=True)
    (reg / "blobs").mkdir()

    def blob(data: bytes) -> str:
        digest = "sha256:" + hashlib.sha256(data).hexdigest()
        (reg / "blobs" / digest).write_bytes(data)
        return digest

    def image(arch: str):
        config = json.dumps({"architecture": arch, "os": "linux"}).encode()
        layers = [f"layer one {arch}".encode(), f"layer two {arch}".encode()]
        manifest = json.dumps({
            "schemaVersion": 2, "mediaType": "application/vnd.oci.image.manifest.v1+json",
            "config": {"mediaType": "application/vnd.oci.image.config.v1+json", "digest": blob(config), "size": len(config)},
            "layers": [{"mediaType": "application/vnd.oci.image.layer.v1.tar+gzip", "digest": blob(x), "size": len(x)} for x in layers],
            "annotations": {"org.opencontainers.image.source": "https://example.invalid/x"},
        }, indent=2).encode()
        digest = "sha256:" + hashlib.sha256(manifest).hexdigest()
        (reg / "manifests" / digest).write_bytes(manifest)
        return digest, len(manifest), layers

    arm, arm_size, arm_layers = image("arm64")
    amd, amd_size, _ = image("amd64")
    (reg / "manifests" / "latest").write_text(json.dumps({
        "schemaVersion": 2, "mediaType": "application/vnd.oci.image.index.v1+json",
        "manifests": [
            {"mediaType": "application/vnd.oci.image.manifest.v1+json", "digest": amd, "size": amd_size,
             "platform": {"architecture": "amd64", "os": "linux"}},
            {"mediaType": "application/vnd.oci.image.manifest.v1+json", "digest": "sha256:" + "0" * 64, "size": 1,
             "platform": {"architecture": "unknown", "os": "unknown"},
             "annotations": {"vnd.docker.reference.type": "attestation-manifest"}},
            {"mediaType": "application/vnd.oci.image.manifest.v1+json", "digest": arm, "size": arm_size,
             "platform": {"architecture": "arm64", "os": "linux"}},
        ],
    }, indent=2))

    folder = tmp_path / "stick"
    (folder / "printfarm-docker-9.9.9").mkdir(parents=True)
    (folder / "printfarm-docker-9.9.9" / "SHA256SUMS").write_text("")
    (folder / "printfarm-installer.sh").write_text("#!/bin/sh\n")
    (folder / "printfarm-stick.sh").write_bytes((USB / "printfarm-stick.sh").read_bytes())
    env = dict(PRINTFARM_STICK_SYSTEM="ubuntu-24.04", PRINTFARM_STICK_ARCH="arm64",
               PRINTFARM_STICK_REGISTRY=f"file://{tmp_path / 'registry'}")

    # Not asked for: nothing of OrcaSlicer is fetched.
    r = _run_stick(folder, source, **env)
    assert r.returncode == 0 and not (folder / "third-party").exists()

    r = _run_stick(folder, source, PRINTFARM_STICK_ORCA="yes", **env)
    assert r.returncode == 0, r.stdout + r.stderr
    tp = folder / "third-party"
    assert sorted(p.name for p in tp.iterdir()) == ["orcaslicer-arm64.tar", "orcaslicer-arm64.txt"]
    with tarfile.open(tp / "orcaslicer-arm64.tar") as tar:
        names = set(tar.getnames())
        index = json.load(tar.extractfile("index.json"))
        legacy = json.load(tar.extractfile("manifest.json"))
        layout = json.load(tar.extractfile("oci-layout"))
        # What `docker load` needs without the containerd image store: the list beside the layout.
        assert layout == {"imageLayoutVersion": "1.0.0"}
        assert index["manifests"][0]["digest"] == arm and index["manifests"][0]["size"] == arm_size
        assert index["manifests"][0]["platform"] == {"architecture": "arm64", "os": "linux"}
        assert index["manifests"][0]["annotations"]["io.containerd.image.name"] == "lscr.io/linuxserver/orcaslicer:latest"
        assert legacy[0]["RepoTags"] == ["lscr.io/linuxserver/orcaslicer:latest"]
        assert [tar.extractfile(n).read() for n in legacy[0]["Layers"]] == arm_layers  # in order
        assert json.load(tar.extractfile(legacy[0]["Config"]))["architecture"] == "arm64"
        assert f"blobs/sha256/{arm[7:]}" in names and f"blobs/sha256/{amd[7:]}" not in names
    text = (tp / "orcaslicer-arm64.txt").read_text()
    assert f"Manifest: {arm}" in text and "printfarm does not distribute it" in text and "AGPL-3.0" in text
    assert hashlib.sha256((tp / "orcaslicer-arm64.tar").read_bytes()).hexdigest() in text

    # The same image again is not fetched again.
    r = _run_stick(folder, source, PRINTFARM_STICK_ORCA="yes", **env)
    assert r.returncode == 0 and "already here, and still the newest" in r.stdout

    # A part that does not match its digest stops the tool, and no file is made from it.
    (tp / "orcaslicer-arm64.tar").unlink()
    layer = "sha256:" + hashlib.sha256(arm_layers[1]).hexdigest()
    (reg / "blobs" / layer).write_bytes(b"something else")
    r = _run_stick(folder, source, PRINTFARM_STICK_ORCA="yes", **env)
    assert r.returncode == 1 and "does not match its checksum" in r.stderr
    assert not (tp / "orcaslicer-arm64.tar").exists()


def test_stick_tools_agree_and_the_build_ships_them():
    sh = (USB / "printfarm-stick.sh").read_text()
    ps = (USB / "printfarm-stick.ps1").read_text()
    assert usb_build.STICK_TOOLS == ("printfarm-stick.sh", "printfarm-stick.ps1")
    for text in (sh, ps):
        for word in (
            "https://download.docker.com/linux", "containerd.io", "docker-ce-cli", "docker-buildx-plugin",
            "docker-compose-plugin", "ubuntu-noble", "ubuntu-resolute", "debian-bookworm", "debian-trixie",
            "ubuntu-24.04", "ubuntu-26.04", "debian-12", "debian-13", "pios", "stable/binary-",
            "I do not know: take everything", "I do not know: take both", "does not match its checksum",
            "docker.asc", "SOURCE.txt", "printfarm does not distribute them",
            "https://deb.debian.org/debian", "main/binary-", "Packages.gz", "iptables", "nftables", "libc6",
            "required", "Essential", "what they need",
            "lscr.io/linuxserver/orcaslicer:latest", "application/vnd.oci.image.index.v1+json",
            "application/vnd.docker.distribution.manifest.list.v2+json", "--format=ustar", "manifest.json",
            "oci-layout", "io.containerd.image.name", "third-party", "The installer asks about it in the Docker way",
            "It needs twice that while it is put together", "already here, and still the newest",
            "It is their file, fetched by you from its source. printfarm does not distribute it.",
        ):
            assert word in text, word
    # The Pi answer settles the processor in both.
    assert '[ "$SYSTEM" = pios ] && ARCHS=arm64' in sh and "if ($System -eq 'pios') { $Arch = 'arm64' }" in ps


def test_installer_checks_dockers_packages_from_the_stick_before_it_changes_anything():
    text = (USB / "installer.sh").read_text()
    docker = text[text.index("# --- 1b."):text.index('  [ "$MOVE" = yes ] || ask_login\n')]
    # Docker's documented key is pinned, and the list must be signed by it.
    assert "DOCKER_KEY=9DC858229FC7DD38854AE2D88D81803C0EBFCD88" in docker
    assert "gpgv --status-fd 1" in docker and "VALIDSIG" in docker
    assert "sqv --keyring" in docker  # Debian 13 has sqv and no gpgv
    assert 'grep -q -x "$DOCKER_KEY"' in docker
    # Signature, then the list's checksum, then each package, then apt's own answer about dependencies:
    # all before the login question, which is the first step that leads to changes.
    order = [docker.index(s) for s in (
        "is not signed by Docker", "does not match its signed checksum", "is damaged, or is not the one in Docker's list",
        "are not signed by Debian's keys on this machine", "is damaged, or is not the one in Debian's list",
        "apt-get -s --no-download --no-install-recommends install", "Docker needs programs that are not on this machine",
    )]
    assert order == sorted(order)
    assert "CHANGED=yes" not in docker
    # The system's packages are checked against the keys the machine already has, and a package that is
    # installed is never replaced from the stick.
    assert "/usr/share/keyrings/debian-archive-keyring.gpg" in docker
    assert """grep -q "install ok installed" && continue""" in docker
    # From the stick nothing is fetched and no package source is added.
    stick = text[text.index('step "Installing Docker from the USB stick"'):text.index('step "Installing Docker from download.docker.com')]
    assert "curl" not in stick and "sources.list.d" not in stick and " update" not in stick


def test_installer_adds_the_full_orcaslicer_only_behind_the_gate():
    """The full OrcaSlicer has no login of its own (orca-gui.md). The installer turns it on only as the Compose
    profile with the gate, with a key of its own, from the stick (checked) or from its source. A failure there
    never stops the installation.
    """
    text = (USB / "installer.sh").read_text()
    assert 'PRINTFARM_INSTALL_ORCA must be no or yes' in text
    assert "PRINTFARM_ORCA_GATE_KEY=%s" in text and "PRINTFARM_ORCA_EXCHANGE=/exchange" in text
    assert 'PROFILES=${PROFILES:+$PROFILES,}orca-gui' in text
    assert 'docker load -i "$OTAR" > "$DTMP/load.log" 2>&1 || ORCA=failed' in text
    assert "docker compose pull orca-gui" in text and "printfarm is installed without it" in text
    assert text.index('does not match its checksum') < text.index('docker load -i "$OTAR"')
    assert "On a Raspberry Pi it can be slow." in text
    code = [ln for ln in text.splitlines() if not ln.lstrip().startswith("#")]
    # never started on its own, with a port (the one "docker run" is printfarm's own image, asked for its version)
    assert not any(re.search(r"docker run", ln) for ln in code if '"printfarm:$TAG"' not in ln)
    # the key is made on the machine and never printed
    assert not any("echo" in ln and "$KEY" in ln for ln in code)
    # when it could not be added the key is turned off too, so the app shows no button that leads nowhere
    assert "s/^PRINTFARM_ORCA_GATE_KEY=/#PRINTFARM_ORCA_GATE_KEY=/" in text


def test_moving_to_docker_is_asked_for_and_never_removes_the_old_installation():
    """Operator 2026-12-07 (docs/design/installer-docker.md, I5; docs/operations/usb.md, "Moving an installation
    to Docker"). Tried end to end in a container; this keeps the promises in the text of the installer.
    """
    s = (ROOT / "packaging" / "usb" / "installer.sh").read_text(encoding="utf-8")
    ask = s[s.index("# --- 1c. move an installation"):s.index('if [ "$WAY" = docker ]; then')]
    # only on a machine with the package, only with the folder on the stick, and Enter alone updates
    assert 'if [ "$DEB_HERE" = yes ]; then' in ask and "''|1) MOVE=no ;;" in ask and "2) MOVE=yes ;;" in ask
    assert 'if [ -z "$BUNDLE" ]; then' in ask and "MOVE=${MOVE:-no}" in ask
    move = s[s.index("# --- the move: everything in Docker is in place"):s.index('  step "Starting printfarm"')]
    # the order: the new image can read the data, no start in progress, stop, backup, restore, the same counts
    order = ["Checking that the new printfarm can read the data", "Waiting until no printer is starting a job",
             "systemctl stop printfarm ", "printfarm backup", "printfarm backup-scan", "restore --yes",
             'give_up "The new printfarm does not have the same data']
    at = [move.index(x) for x in order]
    assert at == sorted(at), at
    # before the stop a failure changes nothing; after it every failure goes back to the old installation
    stop = move.index("systemctl stop printfarm ")
    assert "give_up" not in move[move.index("Checking that the new"):move.index("WAS_ENABLED=no")]
    assert 'fail "' not in move[stop:].replace('fail "$@"', "")
    back = move[move.index("    give_up() {"):move.index("    step \"Stopping printfarm")]
    assert "docker compose down" in back and "systemctl start printfarm" in back and "systemctl enable printfarm" in back
    # the key goes along as a file, with the container's owner, and is never printed
    assert 'cp "$OKEY" "$DDIR/data/secret.key"' in move and "chmod 0600" in move and "cat \"$OKEY\"" not in s
    # nothing of the old installation is removed, and the printed advice removes the package only
    for word in ("apt-get purge", "dpkg -r", "dpkg --purge", 'rm -r "$ODATA"', "rm -rf"):
        assert word not in s.replace('rm -rf "$DTMP"', "").replace('rm -rf "$TMP"', ""), word
    assert 'echo "        sudo apt-get remove printfarm"' in s
    # a machine that was moved is a Docker installation: the old package is never updated or started again
    moved = s[s.index("# A machine that was moved to Docker"):s.index('if [ "$DEB_HERE" = no ]; then\n  FOUND=')]
    assert '[ -f "$DDIR/.installed" ]' in moved and "exit 0" in moved
    # the documents say the same
    usb = (ROOT / "docs" / "operations" / "usb.md").read_text(encoding="utf-8")
    assert "## Moving an installation to Docker" in usb and "PRINTFARM_INSTALL_MOVE=yes" in usb
    assert "move it to Docker" in (ROOT / "packaging" / "usb" / "guide.html").read_text(encoding="utf-8")


def test_the_address_report_tells_confirmed_from_not_confirmed(tmp_path):
    """Operator 2026-12-07: at the end the installer asks every address itself and says which answered.
    Run here for real, against a small server on this machine, with the installer's own two functions."""
    import http.server
    import threading
    s = (USB / "installer.sh").read_text()
    funcs = s[s.index("answers() {"):s.index("# --- 1. the machine")]

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            body = b'{"status": "ok", "starting": 0}' if self.path == "/healthz" else b"no"
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    port, dead = srv.server_address[1], _busy_port_free()
    # the machine's addresses come from "ip"; here one address is given through the fallback, hostname -I
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    for name, body in (("ip", "exit 1"), ("hostname", '[ "$1" = -I ] && echo "127.0.0.1 fe80::1" || echo box'),
                       ("ufw", 'echo "Status: active"')):
        (bin_ / name).write_text("#!/bin/sh\n" + body + "\n")
        (bin_ / name).chmod(0o755)
    script = f'SYSTEMD=no\n{funcs}\nshow_addresses {port} {dead}\n'
    import os
    p = subprocess.run(["sh", "-c", script], capture_output=True, text=True,
                       env={**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}"})
    srv.shutdown()
    srv.server_close()
    out = p.stdout
    assert p.returncode == 0, p.stderr
    confirmed = out[out.index("Confirmed: printfarm answered"):out.index("No answer:")]
    assert f"http://127.0.0.1:{port}" in confirmed and str(dead) not in confirmed
    assert f"No answer: http://127.0.0.1:{dead}" in out
    assert "fe80" not in out  # only addresses that were tried or can be typed
    assert f"sudo ufw allow {port}/tcp" in out and "can still stop it" in out
    # without a program to ask with, nothing is called confirmed
    assert "Not confirmed: these should work, but could not be tried from here." in s


def _busy_port_free() -> int:
    """A port nothing listens on."""
    k = socket.socket()
    k.bind(("127.0.0.1", 0))
    port = k.getsockname()[1]
    k.close()
    return port
