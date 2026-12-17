"""Install from a USB stick (packaging/usb) and start-up on several ports (app/serve.py)."""
from __future__ import annotations

import hashlib
import json
import re
import zipfile
import importlib.util
import socket
import os
import shutil
import signal
import subprocess
import time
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
    inst = tmp_path / "printfarm-deb-installer.sh"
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


def test_the_linux_installer_carries_the_stick_maker_and_runs_it_for_option_2(tmp_path):
    """Operator 2026-12-11: one file per platform; its option 2 makes a USB stick with the stick maker inside it."""
    inst = tmp_path / "printfarm-install-linux.sh"
    inst.write_bytes(usb_build.linux_installer("1.0.13"))
    text = inst.read_text()
    head, tool = text.split("\n__STICK_TOOL_BELOW__\n")
    assert 'VERSION="1.0.13"' in head and 'RELEASE_TAG="v1.0.13"' in head and "@SLICER_TXT@" not in head
    assert "@RELEASE_KEY@" not in head and "BEGIN PUBLIC KEY" in head
    assert tool == usb_build.stick_tool("printfarm-stick.sh", "1.0.13")
    subprocess.run(["sh", "-n", str(inst)], check=True)
    # The release ships it under its new name and, for one release, under the old one (S9)
    assert usb_build.RELEASE_FILES[:3] == ("printfarm-install-linux.sh", "printfarm-installer.sh", "printfarm-deb-installer.sh")
    r = subprocess.run(["sh", str(inst), "--stick", "--help"], capture_output=True, text=True, check=True)
    assert "Make an installer USB stick: printfarm in Docker" in r.stdout
    # Option 2 runs the tool from inside the file, with the folder it was given and the add-ons named
    bins = _fake_bins(tmp_path, {"curl": "exit 7\n"})
    dest = tmp_path / "STICK"
    dest.mkdir()
    r = subprocess.run(["sh", str(inst), "--stick", str(dest), "--without", "slicer"], capture_output=True, text=True,
                       stdin=subprocess.DEVNULL, env={"PATH": f"{bins}:/usr/bin:/bin", "PRINTFARM_STICK_VOLUMES": ""})
    assert "==> Make an installer USB stick" in r.stdout and f"Writing to: {dest}" in r.stdout, r.stdout + r.stderr
    assert r.returncode == 1 and "Could not fetch SHA256SUMS" in r.stderr  # curl is a stand-in that fails


def test_help_runs_without_root():
    r = subprocess.run(["sh", str(USB / "installer.sh"), "--help"], capture_output=True, text=True, check=True)
    assert "sudo sh /media/*/*/printfarm-deb-installer.sh" in r.stdout and "printfarm-install-linux.sh" in r.stdout
    r = subprocess.run(["sh", str(USB / "install-linux.sh"), "--help"], capture_output=True, text=True, check=True)
    for words in ("--this-machine", "--stick", "--add slicer", "--with", "--without", "--offline", "--yes",
                  "printfarm-deb-installer.sh"):
        assert words in r.stdout, words


def test_installer_never_fetches_from_the_net_and_keeps_settings():
    s = (USB / "installer.sh").read_text()
    assert "dpkg -i --force-confold" in s
    # The .deb installer never fetches anything (S2, operator 2026-12-11).
    # The address report asks the machine's own addresses, with whatever program the machine has. It is the
    # only place curl and wget are named, and it asks for /healthz and nothing else.
    ask = s[s.index("answers() {"):s.index("show_addresses() {")]
    assert re.findall(r'(?:curl|wget) [^|\n]*"(\$1[^"]*)"', ask) == ["$1/healthz", "$1/healthz"]
    simple = s.replace(ask, "")
    for pick in ("elif command -v curl >/dev/null 2>&1; then ASK_WITH=curl", "elif command -v wget >/dev/null 2>&1; then ASK_WITH=wget"):
        simple = simple.replace(pick, "")
    for word in ("curl", "wget", "apt-get update", "apt-get install", "$APT ", "download.docker.com", "docker pull",
                 "docker compose"):
        assert word not in simple, word
    assert s.endswith("__PAYLOAD_BELOW__\n")

    # The Linux installer fetches only after the screen that lists what is fetched, and the yes to it (S1).
    s = (USB / "install-linux.sh").read_text()
    yes = s.index("  # --- printfarm's own files from its release (only after the yes above)")
    before = s[s.index("# --- 1b."):yes]
    for word in ("curl -", "wget -", "$APT ", "docker pull", " pull orca-gui"):
        assert word not in before, word
    ready = before[before.index('step "Ready to install"'):]
    assert 'elif [ -n "$NETFETCH" ] && [ -z "$YES" ]; then' in ready and "Nothing is fetched without an answer" in ready
    assert ready.index('if [ "$MODE" = check ]; then') < ready.index("Press Enter to install")
    # The add-ons a person asks for afterwards (--add) fetch only with "docker pull" or "compose pull", and only
    # when the image is not on the stick.
    addon = s[s.index("# --- 1a."):s.index("# --- 1b.")]
    assert addon.count("docker pull") == 1 and addon.count("pull orca-gui") == 1
    assert "curl -" not in addon.replace('"curl -fsSL https://raw.githubusercontent.com', "")
    assert s.endswith("__STICK_TOOL_BELOW__\n")


def test_guide_and_deb_agree_on_the_command_and_ports():
    guide = (USB / "guide.html").read_text()
    assert "sudo sh /media/*/*/printfarm-install-linux.sh" in guide and "@VERSION@" in guide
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
    # Operator 2026-12-11: the guide's installer (printfarm-install-linux.sh) asks no login; the browser makes the administrator
    assert "Choose who must log in" not in guide and "until it is done, the first person to open printfarm can do it" in guide


def test_docker_way_is_a_choice_and_never_touches_an_existing_installation():
    """Operator 2026-12-06 (docs/design/installer-docker.md, I2) and 2026-12-11 (one installer per platform):
    printfarm-install-linux.sh installs printfarm in Docker, an installation in Docker is left alone, and no
    program is removed. The .deb installer never installs beside printfarm in Docker.
    """
    s = (USB / "install-linux.sh").read_text()
    d = s[s.index("# --- 1b."):]
    # an installation in Docker is found and left alone, before any question
    found = d[:d.index("# --- 1c.")]
    assert 'if [ "$DEB_HERE" = no ]; then' in found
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
    for marker in ("|| check_bundle\n", "ask_login\n", 'step "Add-on 1 of 3: automatic slicing"', 'if [ "$MODE" = check ]; then',
                   "Press Enter to install"):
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
    # the .deb installer stops before it unpacks anything where printfarm runs in Docker
    deb = (USB / "installer.sh").read_text()
    guard = deb[deb.index("# --- 1b."):deb.index("# --- 2. the package from the file")]
    assert '[ -f "$DDIR/.installed" ] || [ -f "$DDIR/data/printfarm.sqlite3" ] || [ -f "$DDIR/compose.yaml" ]' in guard
    assert "does not change an installation in Docker" in guard and "exit 0" in guard


def _fake_docker_source(root: Path, dist: str, code: str, arch: str, versions, size=None) -> None:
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
                f"Filename: dists/{code}/pool/stable/{arch}/{name}\nSize: {size or (pool / name).stat().st_size}\n"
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


def test_stick_tool_refuses_a_package_size_that_is_not_a_number(tmp_path):
    """Review 2026-12-11: a Size from Docker's package list reached $(( )), where bash runs a[$(...)]."""
    source = tmp_path / "source"
    _fake_docker_source(source, "ubuntu", "noble", "arm64", ["5:29.10.1-1~ubuntu.24.04~noble"], size="a[$(touch${IFS}pwned)]")
    folder = tmp_path / "stick"
    bundle = folder / "printfarm-docker-9.9.9"
    bundle.mkdir(parents=True)
    (bundle / "SHA256SUMS").write_text("")
    (bundle / "printfarm-9.9.9-arm64.tar").write_bytes(b"x")
    (folder / "printfarm-install-linux.sh").write_text("#!/bin/sh\n")
    (folder / "printfarm-stick.sh").write_bytes((USB / "printfarm-stick.sh").read_bytes())
    r = _run_stick(folder, source, PRINTFARM_STICK_SYSTEM="ubuntu-24.04", PRINTFARM_STICK_ARCH="arm64")
    assert r.returncode == 1 and "names a size or checksum oddly" in r.stderr, r.stdout + r.stderr
    assert not list(tmp_path.rglob("pwned"))


def _one_docker_source(root: Path) -> Path:
    """Docker's packages for Ubuntu 24.04 on arm64 only, for a stick narrowed to that machine."""
    source = root / "dsource"
    if not source.exists():
        _fake_docker_source(source, "ubuntu", "noble", "arm64", ["5:29.10.1-1~ubuntu.24.04~noble"])
    return source


ONE_MACHINE = dict(PRINTFARM_STICK_SYSTEM="ubuntu-24.04", PRINTFARM_STICK_ARCH="arm64")


def _run_stick(folder: Path, source: Path, **env):
    full = {"PATH": "/usr/bin:/bin:/usr/sbin:/sbin", "PRINTFARM_STICK_SOURCE": f"file://{source}", "PRINTFARM_STICK_YES": "1",
            "PRINTFARM_STICK_SLICER": "no", "PRINTFARM_STICK_VOLUMES": ""}  # never a real disk in a test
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
    assert r.returncode == 1 and "printfarm-install-linux.sh is not in " in r.stderr
    assert not (folder / "docker").exists()
    (folder / "printfarm-install-linux.sh").write_text("#!/bin/sh\n")

    # No system or processor given: it takes everything, and says so (E2, operator 2026-12-10). This test's
    # source has Ubuntu 24.04 for arm64 only, so it stops at the first list it cannot fetch.
    r = _run_stick(folder, source)
    assert r.returncode == 1 and "Fetching for: Ubuntu 24.04 and 26.04, Debian 12 and 13, Raspberry Pi OS; PC and ARM." in r.stdout
    assert "Could not fetch Docker's package list for ubuntu noble (amd64)." in r.stderr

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
    (folder / "printfarm-install-linux.sh").write_text("#!/bin/sh\n")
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
    (folder / "printfarm-install-linux.sh").write_text("#!/bin/sh\n")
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


def _fake_registry(root: Path, repo: str, tag: str, archs=("amd64", "arm64")) -> dict:
    """A registry as a folder: the tag gives a list with one image per processor."""
    reg = root / "v2" / repo
    (reg / "manifests").mkdir(parents=True)
    (reg / "blobs").mkdir()

    def blob(data: bytes) -> str:
        digest = "sha256:" + hashlib.sha256(data).hexdigest()
        (reg / "blobs" / digest).write_bytes(data)
        return digest

    out, entries = {}, []
    for arch in archs:
        config = json.dumps({"architecture": arch, "os": "linux"}).encode()
        layers = [f"{repo} one {arch}".encode(), f"{repo} two {arch}".encode()]
        manifest = json.dumps({
            "schemaVersion": 2, "mediaType": "application/vnd.oci.image.manifest.v1+json",
            "config": {"mediaType": "application/vnd.oci.image.config.v1+json", "digest": blob(config), "size": len(config)},
            "layers": [{"mediaType": "application/vnd.oci.image.layer.v1.tar+gzip", "digest": blob(x), "size": len(x)} for x in layers],
        }, indent=2).encode()
        digest = "sha256:" + hashlib.sha256(manifest).hexdigest()
        (reg / "manifests" / digest).write_bytes(manifest)
        out[arch] = (digest, layers, "sha256:" + hashlib.sha256(config).hexdigest())
        entries.append({"mediaType": "application/vnd.oci.image.manifest.v1+json", "digest": digest, "size": len(manifest),
                        "platform": {"architecture": arch, "os": "linux"}})
    (reg / "manifests" / tag).write_text(json.dumps({"schemaVersion": 2, "mediaType": "application/vnd.oci.image.index.v1+json",
                                                      "manifests": entries}, indent=2))
    return out


def test_stick_tool_brings_the_slicer_and_orcaslicer_for_the_farms_processor(tmp_path):
    """L3 and L6 of the install review (the operator approved it): printfarm's slicer image for the farm's
    processor, from ghcr.io without Docker, and the OrcaSlicer AppImage locked in slicer.txt, checked."""
    import tarfile

    source = tmp_path / "source"
    _fake_docker_source(source, "ubuntu", "noble", "arm64", ["5:29.10.1-1~ubuntu.24.04~noble"])
    images = _fake_registry(tmp_path / "ghcr", "graabror/printfarm-slicer", "1.0.13")
    release = tmp_path / "orca-release"
    release.mkdir()
    app = b"an AppImage for arm64"
    (release / "Orca_aarch64.AppImage").write_bytes(app)
    folder = tmp_path / "stick"
    bundle = folder / "printfarm-docker-9.9.9"
    bundle.mkdir(parents=True)
    (bundle / "SHA256SUMS").write_text("")
    (bundle / "printfarm-9.9.9-arm64.tar").write_bytes(b"x")
    (bundle / "slicer.txt").write_text(
        "SLICER_IMAGE=ghcr.io/graabror/printfarm-slicer:1.0.13\nORCA_VERSION=2.5.2\nORCA_RELEASE=https://example.invalid/\n"
        f"APPIMAGE_amd64=Orca_amd64.AppImage 5 {'0' * 64}\n"
        f"APPIMAGE_arm64=Orca_aarch64.AppImage {len(app)} {hashlib.sha256(app).hexdigest()}\n")
    (folder / "printfarm-install-linux.sh").write_text("#!/bin/sh\n")
    (folder / "printfarm-stick.sh").write_bytes((USB / "printfarm-stick.sh").read_bytes())
    env = dict(PRINTFARM_STICK_SYSTEM="ubuntu-24.04", PRINTFARM_STICK_ARCH="arm64", PRINTFARM_STICK_SLICER="yes",
               PRINTFARM_STICK_SLICER_REGISTRY=f"file://{tmp_path / 'ghcr'}", PRINTFARM_STICK_ORCA_RELEASE=f"file://{release}/")
    r = _run_stick(folder, source, **env)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "printfarm's own files are fetched and checked already." in r.stdout and "The USB stick needs " in r.stdout
    tar_path = folder / "slicer" / "printfarm-slicer-1.0.13-arm64.tar"
    with tarfile.open(tar_path) as tar:
        index = json.load(tar.extractfile("index.json"))
        legacy = json.load(tar.extractfile("manifest.json"))
        assert index["manifests"][0]["digest"] == images["arm64"][0]
        assert index["manifests"][0]["annotations"]["io.containerd.image.name"] == "ghcr.io/graabror/printfarm-slicer:1.0.13"
        assert legacy[0]["RepoTags"] == ["ghcr.io/graabror/printfarm-slicer:1.0.13"]
        assert [tar.extractfile(n).read() for n in legacy[0]["Layers"]] == images["arm64"][1]
    text = (folder / "slicer" / "printfarm-slicer-1.0.13-arm64.txt").read_text()
    assert f"SHA256: {hashlib.sha256(tar_path.read_bytes()).hexdigest()}  printfarm-slicer-1.0.13-arm64.tar" in text
    assert (folder / "third-party" / "Orca_aarch64.AppImage").read_bytes() == app
    assert not (folder / "slicer" / "printfarm-slicer-1.0.13-amd64.tar").exists()  # only the farm's processor

    # Again: nothing is fetched twice. An AppImage that does not match slicer.txt is refused.
    r = _run_stick(folder, source, **env)
    assert r.returncode == 0 and "already here, and still the newest" in r.stdout and "OrcaSlicer 2.5.2 for arm64: already here" in r.stdout
    (folder / "third-party" / "Orca_aarch64.AppImage").unlink()
    (release / "Orca_aarch64.AppImage").write_bytes(b"something else of the same len")
    r = _run_stick(folder, source, **env)
    assert r.returncode == 1 and "does not match the checksum in slicer.txt" in r.stderr
    assert not (folder / "third-party" / "Orca_aarch64.AppImage").exists()

    # Kvalitet L4: with the digest locked in slicer.txt, only that image is taken; N2: a name with "/" is refused.
    (release / "Orca_aarch64.AppImage").write_bytes(app)
    txt = (bundle / "slicer.txt").read_text()
    (bundle / "slicer.txt").write_text(txt + f"SLICER_IMAGE_ID_arm64={images['arm64'][2]}\n")
    r = _run_stick(folder, source, **env)
    assert r.returncode == 0, r.stdout + r.stderr
    (bundle / "slicer.txt").write_text(txt + f"SLICER_IMAGE_ID_arm64=sha256:{'1' * 64}\n")
    r = _run_stick(folder, source, **env)
    assert r.returncode == 1 and "is not the one this printfarm names" in r.stderr
    (bundle / "slicer.txt").write_text(txt.replace("APPIMAGE_arm64=Orca_aarch64.AppImage", "APPIMAGE_arm64=../x/Orca_aarch64.AppImage"))
    r = _run_stick(folder, source, **env)
    assert r.returncode == 1 and "names OrcaSlicer for arm64 oddly" in r.stderr
    # A size or checksum that is not plain digits and hex is refused before any use ($(( )) in bash runs a[$(...)])
    (bundle / "slicer.txt").write_text(txt.replace(f"APPIMAGE_arm64=Orca_aarch64.AppImage {len(app)}",
                                                   "APPIMAGE_arm64=Orca_aarch64.AppImage a[$(touch${IFS}pwned)]"))
    r = _run_stick(folder, source, **env)
    assert r.returncode == 1 and "names OrcaSlicer for arm64 oddly" in r.stderr
    assert not list(tmp_path.rglob("pwned"))
    (bundle / "slicer.txt").write_text(txt.replace(f"APPIMAGE_arm64=Orca_aarch64.AppImage {len(app)} {hashlib.sha256(app).hexdigest()}",
                                                   f"APPIMAGE_arm64=Orca_aarch64.AppImage {len(app)} {'g' * 64}"))
    r = _run_stick(folder, source, **env)
    assert r.returncode == 1 and "names OrcaSlicer for arm64 oddly" in r.stderr
    (bundle / "slicer.txt").write_text(txt)

    # A Docker folder from before 1.0.13 has no slicer.txt: the stick is made without the slicer.
    (bundle / "slicer.txt").unlink()
    r = _run_stick(folder, source, **{**env, "PRINTFARM_STICK_SLICER": ""})
    assert r.returncode == 0, r.stdout + r.stderr


def test_stick_tools_agree_and_the_build_ships_them():
    sh = (USB / "printfarm-stick.sh").read_text()
    ps = (USB / "printfarm-stick.ps1").read_text()
    assert usb_build.STICK_TOOLS == ("printfarm-stick.sh", "printfarm-stick.ps1")
    for text in (sh, ps):
        for word in (
            "https://download.docker.com/linux", "containerd.io", "docker-ce-cli", "docker-buildx-plugin",
            "docker-compose-plugin", "ubuntu-noble", "ubuntu-resolute", "debian-bookworm", "debian-trixie",
            "ubuntu-24.04", "ubuntu-26.04", "debian-12", "debian-13", "pios", "stable/binary-",
            "Fetching for: Ubuntu 24.04 and 26.04, Debian 12 and 13, Raspberry Pi OS; PC and ARM.", "does not match its checksum",
            "docker.asc", "SOURCE.txt", "printfarm does not distribute them",
            "https://deb.debian.org/debian", "main/binary-", "Packages.gz", "iptables", "nftables", "libc6",
            "required", "Essential", "what they need",
            "lscr.io/linuxserver/orcaslicer:latest", "application/vnd.oci.image.index.v1+json",
            "application/vnd.docker.distribution.manifest.list.v2+json", "--format=ustar", "manifest.json",
            "oci-layout", "io.containerd.image.name", "third-party", "A smaller stick for one machine",
            "It needs twice that while it is put together", "already here, and still the newest",
            "It is their file, fetched by you from its source. printfarm does not distribute it.",
            "slicer.txt", "https://ghcr.io", ": automatic slicing", ": the full OrcaSlicer", "own files are fetched and checked already.",
            "The USB stick needs", "does not match the checksum in slicer.txt", "printfarm-slicer-",
            "Download the Docker folder of 1.0.13 or newer.", "printfarm's slicer for automatic slicing, fetched by printfarm-stick",
            "This fetches from the internet, on this computer and only now", "Nothing there is deleted, and nothing is formatted.",
            "No USB stick found. The files go to this folder", "already here and checked", "Read back and checked.",
            "is not from a release, so it fetches no printfarm files", "More than one USB stick is in",
            "does not match the release's SHA256SUMS", "@RELEASE_TAG@", "@RELEASE_KEY@", "releases/download/",
            "(Recommended: yes)", "It can be added later, from another stick or from the internet.",
            "so the signature on SHA256SUMS is not checked here", "Eject the USB stick before you remove it",
            "printfarm-install-linux.sh",
            "ffmpeg.txt", "does not match the checksum in ffmpeg.txt", "Download the Docker folder of 1.0.21 or newer.",
            "SOURCE-CODE.txt", "LICENSE.txt", "inside the archive and beside this file", "How it was built: ",
        ):
            assert word in text, word
    # The Pi answer settles the processor in both.
    assert '[ "$SYSTEM" = pios ] && ARCHS=arm64' in sh and "if ($System -eq 'pios') { $Arch = 'arm64' }" in ps


def test_installer_checks_dockers_packages_from_the_stick_before_it_changes_anything():
    text = (USB / "install-linux.sh").read_text()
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
    text = (USB / "install-linux.sh").read_text()
    assert "--with and --without know the add-ons slicer, orca and camera" in text and "PRINTFARM_INSTALL_ORCA" in text
    assert "PRINTFARM_ORCA_GATE_KEY=%s" in text and "PRINTFARM_ORCA_EXCHANGE=/exchange" in text
    assert 'PROFILES=${PROFILES:+$PROFILES,}orca-gui' in text
    assert 'docker load -i "$OTAR" > "$DTMP/load.log" 2>&1 || ORCA=failed' in text
    assert "docker compose pull orca-gui" in text and "printfarm is installed without it" in text
    assert text.index('does not match its checksum') < text.index('docker load -i "$OTAR"')
    assert "On a Raspberry Pi it can be slow." in text
    code = [ln for ln in text.splitlines() if not ln.lstrip().startswith("#")]
    # never started on its own, with a port ("docker run" is only printfarm's own image)
    runs = [ln for ln in code if "docker run" in ln]
    assert runs and all(" -p " not in ln and "orca" not in ln.lower() for ln in runs)
    # the key is made on the machine and never printed
    assert not any("echo" in ln and "$KEY" in ln for ln in code)
    # when it could not be added the key is turned off too, so the app shows no button that leads nowhere
    assert "s/^PRINTFARM_ORCA_GATE_KEY=/#PRINTFARM_ORCA_GATE_KEY=/" in text


def test_moving_to_docker_is_asked_for_and_never_removes_the_old_installation():
    """Operator 2026-12-07 (docs/design/installer-docker.md, I5; docs/operations/usb.md, "Moving an installation
    to Docker"). Tried end to end in a container; this keeps the promises in the text of the installer.
    """
    s = (ROOT / "packaging" / "usb" / "install-linux.sh").read_text(encoding="utf-8")
    ask = s[s.index("# --- 1d. move an installation"):s.index('if [ "$WAY" = docker ]; then')]
    # only on a machine with the package; Enter alone, and no keyboard, leave it as it is (S3, operator 2026-12-11)
    assert 'if [ "$DEB_HERE" = yes ]; then' in ask and "''|1) MOVE=no ;;" in ask and "2) MOVE=yes ;;" in ask
    assert "MOVE=${MOVE:-no}" in ask and 'step "printfarm stays as it is"' in ask and "exit 0" in ask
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


def test_two_installers_found_by_the_glob_are_named_with_their_versions(tmp_path):
    """L2 of the install review: "sudo sh /media/*/*/printfarm-deb-installer.sh" with two sticks runs the first match and
    gets the other as an argument. The installer says which one it uses, and both versions (check only, as root)."""
    bin_dir, a, b = tmp_path / "bin", tmp_path / "A", tmp_path / "B"
    for d in (bin_dir, a, b):
        d.mkdir()
    (bin_dir / "id").write_text('#!/bin/sh\n[ "$1" = -u ] && echo 0 || /usr/bin/id "$@"\n')
    (bin_dir / "id").chmod(0o755)
    src = (USB / "installer.sh").read_text()
    (a / "printfarm-deb-installer.sh").write_text(src.replace("@VERSION@", "1.0.13"))
    (b / "printfarm-deb-installer.sh").write_text(src.replace("@VERSION@", "1.0.11"))
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "PRINTFARM_INSTALL_CHILD": "1"}
    r = subprocess.run(["sh", str(a / "printfarm-deb-installer.sh"), str(b / "printfarm-deb-installer.sh"), "--check"],
                       env=env, capture_output=True, text=True, timeout=60)
    assert "More than one installer was found. Using " + str(a / "printfarm-deb-installer.sh") + " (version 1.0.13)" in r.stdout
    assert "Not used: " + str(b / "printfarm-deb-installer.sh") + " (version 1.0.11)" in r.stdout



def test_installer_adds_automatic_slicing_from_the_stick_with_no_internet():
    """L3 of the install review: the dead lookup of printfarm-slicer-<app tag>-<arch>.tar in the Docker folder is
    gone. The slicer image comes from slicer/ and OrcaSlicer from third-party/, named in slicer.txt and checked."""
    s = (USB / "install-linux.sh").read_text()
    step = s[s.index("  # --- the add-ons (operator"):s.index("  # --- what will be done, before anything is changed")]
    assert "The smaller slicer image cannot be chosen" not in s and 'STAR="printfarm-slicer-$TAG-$ARCH.tar"' not in s
    assert "check_sum slicer.txt" in s and 'STAR="$HERE/slicer/printfarm-slicer-${SIMAGE##*:}-$ARCH.tar"' in step
    assert '"$HERE/third-party/$APPNAME"' in step and "does not match the checksum in slicer.txt" in step
    assert 'app_file 0640 "$HERE/third-party/$APPNAME" "$DDIR/slicer-data/$APPNAME"' in s
    assert 'docker load -i "$STAR"' in s and "It is on the USB stick: nothing is fetched." in step



def _check_run(tmp_path: Path, built: int) -> subprocess.CompletedProcess:
    bin_dir, stick = tmp_path / "bin", tmp_path / "stick"
    bin_dir.mkdir(parents=True)
    stick.mkdir(parents=True)
    (bin_dir / "id").write_text('#!/bin/sh\n[ "$1" = -u ] && echo 0 || /usr/bin/id "$@"\n')
    (bin_dir / "id").chmod(0o755)
    inst = stick / "printfarm-deb-installer.sh"
    inst.write_text((USB / "installer.sh").read_text().replace("@VERSION@", "1.0.13").replace("@BUILT@", str(built)))
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "PRINTFARM_INSTALL_CHILD": "1"}
    return subprocess.run(["sh", str(inst), "--check"], env=env, capture_output=True, text=True, timeout=60)


def test_installer_says_when_the_machines_clock_is_before_it_was_made(tmp_path):
    """A Raspberry Pi with no network starts with the last saved time (Kvalitet's offline weighing). The installer
    says so, with the fix, and goes on; a clock after the build says nothing."""
    import time
    r = _check_run(tmp_path / "behind", int(time.time()) + 10 * 86400)
    assert "NOTE: The clock on this machine says" in r.stdout and "sudo date -s 'YYYY-MM-DD HH:MM'" in r.stdout
    assert "*** STOP" not in r.stdout.split("==> Checking the machine")[0]
    r = _check_run(tmp_path / "fine", int(time.time()) - 86400)
    assert "The clock on this machine" not in r.stdout


def test_a_missing_adduser_is_installed_from_the_stick_or_said_what_to_bring():
    """Never online, "sudo apt install adduser" is a dead end: adduser_<version>_all.deb next to the installer is
    installed with dpkg, and without it the text says where to get it."""
    s = (USB / "installer.sh").read_text()
    start = s.index("if ! command -v adduser")
    part = s[start:s.index("NEED_KB=", start)]
    assert "(needs the network)" not in s
    assert '"$(dirname "$SELF")"/adduser_*_all.deb' in part and 'dpkg -i "$ADDUSER_DEB"' in part
    assert "packages.debian.org or packages.ubuntu.com" in part and "apt download adduser" in part
    assert 'if [ "$MODE" = check ]' in part  # --check installs nothing



def test_installer_takes_only_the_slicer_image_slicer_txt_names():
    """Kvalitet L4: the image on the stick must be the one slicer.txt (in the folder's SHA256SUMS) names by digest,
    not only match the note the stick tool wrote beside it; N2: an AppImage name with "/" is refused."""
    s = (USB / "install-linux.sh").read_text()
    step = s[s.index("  # --- the add-ons (operator"):s.index("  # --- what will be done, before anything is changed")]
    assert 'SPIN=$(sltxt "SLICER_IMAGE_ID_$ARCH")' in step and "sltxt() {" in s
    assert 'slicer_is_pinned "$STAR" "$SPIN"' in step and "is not the slicer image this printfarm names" in step
    assert 'case "$APPNAME" in */*|.*|*..*)' in step


def _adduser_run(tmp_path: Path, deb_name: str, fields: dict, lists: str, env_extra: dict) -> subprocess.CompletedProcess:
    """The installer's adduser step on its own, with stand-ins for dpkg-deb and dpkg (Kvalitet L7, N6)."""
    s = (USB / "installer.sh").read_text()
    start = s.index("if ! command -v adduser >/dev/null 2>&1; then")
    part = s[start:s.index("NEED_KB=", start)].replace("APT_LISTS=/var/lib/apt/lists", f"APT_LISTS={tmp_path / 'lists'}")
    stick, bin_dir = tmp_path / "stick", tmp_path / "bin"
    for d in (stick, bin_dir, tmp_path / "lists", tmp_path / "tmp"):
        d.mkdir(parents=True, exist_ok=True)
    deb = stick / deb_name
    deb.write_bytes(b"adduser package")
    (stick / (deb_name + ".fields")).write_text("".join(f"{k}={v}\n" for k, v in fields.items()))
    if lists:
        (tmp_path / "lists" / "deb.debian.org_debian_dists_trixie_main_binary-arm64_Packages").write_text(lists)
    (bin_dir / "dpkg-deb").write_text('#!/bin/sh\nsed -n "s/^$3=//p" "$2.fields"\n')
    (bin_dir / "dpkg").write_text('#!/bin/sh\necho "dpkg: error: something it said"\nexit 1\n')
    if shutil.which("sha256sum", path="/usr/bin:/bin") is None:
        (bin_dir / "sha256sum").write_text('#!/bin/sh\nshasum -a 256 "$@"\n')
    for f in bin_dir.iterdir():
        f.chmod(0o755)
    script = ("note() { printf '    %s\\n' \"$*\"; }\nfail() { printf 'STOP: %s\\n' \"$1\"; exit 1; }\n"
              f"SELF={stick / 'printfarm-deb-installer.sh'}\nMODE=install\nHAVE_TTY=no\nTMP={tmp_path / 'tmp'}\nCHANGED=no\n"
              + part)
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin", **env_extra}
    return subprocess.run(["sh", "-c", script], env=env, capture_output=True, text=True, timeout=30)


def test_a_missing_adduser_from_the_stick_must_be_the_systems_own(tmp_path):
    import hashlib
    import shutil  # noqa: F401  used by _adduser_run
    good = {"Package": "adduser", "Architecture": "all", "Version": "3.137"}
    digest = hashlib.sha256(b"adduser package").hexdigest()
    listed = f"Package: adduser\nVersion: 3.137\nSHA256: {digest}\n\n"
    # Listed by the system's package list: installed (here dpkg fails, and its own words are shown: N6)
    r = _adduser_run(tmp_path / "a", "adduser_3.137_all.deb", good, listed, {})
    assert "matches this system's package list" in r.stdout and "dpkg: error: something it said" in r.stdout
    # Not what the list names: refused before dpkg
    r = _adduser_run(tmp_path / "b", "adduser_3.137_all.deb", good, listed.replace(digest, "0" * 64), {})
    assert "is not the adduser this system's package lists name" in r.stdout and "dpkg: error" not in r.stdout
    # Another architecture, or a name that does not fit: not taken at all
    r = _adduser_run(tmp_path / "c", "adduser_3.137_all.deb", {**good, "Architecture": "arm64"}, listed, {})
    assert "The program adduser is missing" in r.stdout
    r = _adduser_run(tmp_path / "d", "adduser_9.9_all.deb", good, listed, {})
    assert "The program adduser is missing" in r.stdout
    # No lists and no keyboard: refused, unless the expected checksum is given
    r = _adduser_run(tmp_path / "e", "adduser_3.137_all.deb", good, "", {})
    assert f"Its SHA256 is: {digest}" in r.stdout and "Cannot ask (no keyboard)" in r.stdout
    r = _adduser_run(tmp_path / "f", "adduser_3.137_all.deb", good, "", {"PRINTFARM_INSTALL_ADDUSER_SHA256": digest})
    assert "Cannot ask" not in r.stdout and "installing it from adduser_3.137_all.deb" in r.stdout



def _fake_release(root: Path, tamper: bool = False) -> Path:
    """A release page as a folder: SHA256SUMS, the installer and the Docker archive (no .sig)."""
    import io
    import tarfile
    rel = root / "release"
    rel.mkdir(parents=True)
    (rel / "printfarm-install-linux.sh").write_bytes(b"#!/bin/sh\necho installer 9.9.9\n")
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as t:
        for name, data in (("printfarm-docker-9.9.9-gabc/printfarm-9.9.9-arm64.tar", b"image"),):
            ti = tarfile.TarInfo(name); ti.size = len(data); t.addfile(ti, io.BytesIO(data))
        sums = f"{hashlib.sha256(b'image').hexdigest()}  printfarm-9.9.9-arm64.tar\n".encode()
        ti = tarfile.TarInfo("printfarm-docker-9.9.9-gabc/SHA256SUMS"); ti.size = len(sums); t.addfile(ti, io.BytesIO(sums))
    (rel / "printfarm-docker-9.9.9-gabc.tar.gz").write_bytes(buf.getvalue())
    names = ["printfarm-install-linux.sh", "printfarm-docker-9.9.9-gabc.tar.gz"]
    (rel / "SHA256SUMS").write_text("".join(f"{hashlib.sha256((rel / n).read_bytes()).hexdigest()}  {n}\n" for n in names))
    if tamper:
        (rel / "printfarm-install-linux.sh").write_bytes(b"#!/bin/sh\necho something else\n")
    return rel


def _released_tool(folder: Path) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    text = (USB / "printfarm-stick.sh").read_text().replace("@RELEASE_TAG@", "v9.9.9")
    (folder / "printfarm-stick.sh").write_text(text)


def test_the_stick_maker_fetches_its_own_release_and_writes_to_the_stick(tmp_path):
    """B and D (the operator approved it): only printfarm-stick is downloaded; it fetches its own release's files,
    checks each against SHA256SUMS, writes them to the removable volume, and reads them back."""
    rel = _fake_release(tmp_path)
    tool, stick = tmp_path / "Downloads", tmp_path / "STICK"
    _released_tool(tool)
    stick.mkdir()
    env = dict(PRINTFARM_STICK_RELEASE=f"file://{rel}", PRINTFARM_STICK_VOLUMES=str(stick), **ONE_MACHINE)
    source = _one_docker_source(tmp_path)
    r = _run_stick(tool, source, **env)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "This fetches from the internet, on this computer and only now" in r.stdout
    assert f"Writing to: {stick}" in r.stdout and "Nothing there is deleted, and nothing is formatted." in r.stdout
    assert (stick / "printfarm-install-linux.sh").read_bytes() == (rel / "printfarm-install-linux.sh").read_bytes()
    assert (stick / "SHA256SUMS").exists() and (stick / "docker" / "ubuntu-noble" / "arm64").is_dir()
    assert "The release has no SHA256SUMS.sig" in r.stdout and "Read back and checked." in r.stdout
    assert "Eject the USB stick before you remove it." in r.stdout and not (tool / "printfarm-install-linux.sh").exists()
    # Again: nothing is fetched twice
    r = _run_stick(tool, source, **env)
    assert r.returncode == 0 and "already here and checked: printfarm-install-linux.sh" in r.stdout

    # A file that does not match the release's SHA256SUMS is refused and not left on the stick
    bad = _fake_release(tmp_path / "bad", tamper=True)
    stick2 = tmp_path / "STICK2"
    stick2.mkdir()
    r = _run_stick(tool, source, **{**env, "PRINTFARM_STICK_RELEASE": f"file://{bad}",
                                                 "PRINTFARM_STICK_VOLUMES": str(stick2)})
    assert r.returncode == 1 and "does not match the release's SHA256SUMS" in r.stderr
    assert not (stick2 / "printfarm-install-linux.sh").exists() and not (stick2 / "printfarm-install-linux.sh.part").exists()


def test_the_stick_maker_never_picks_a_disk_by_itself_among_several_and_falls_back_to_a_folder(tmp_path):
    rel = _fake_release(tmp_path)
    tool = tmp_path / "Downloads"
    _released_tool(tool)
    a, b = tmp_path / "A", tmp_path / "B"
    a.mkdir(); b.mkdir()
    env = dict(PRINTFARM_STICK_RELEASE=f"file://{rel}", **ONE_MACHINE)
    source = _one_docker_source(tmp_path)
    r = _run_stick(tool, source, PRINTFARM_STICK_VOLUMES=f"{a}\n{b}", **env)
    assert r.returncode == 1 and "More than one USB stick is in" in r.stderr
    assert not (a / "printfarm-install-linux.sh").exists() and not (b / "printfarm-install-linux.sh").exists()
    r = _run_stick(tool, source, PRINTFARM_STICK_VOLUMES="", **env)
    assert r.returncode == 0 and "No USB stick found. The files go to this folder" in r.stdout
    assert (tool / "printfarm-install-linux.sh").exists() and "Copy everything in this folder to the top of a USB stick" in r.stdout


def test_the_stick_maker_brings_the_docker_way_from_its_release(tmp_path):
    rel = _fake_release(tmp_path)
    source = tmp_path / "source"
    _fake_docker_source(source, "ubuntu", "noble", "arm64", ["5:29.10.1-1~ubuntu.24.04~noble"])
    tool, stick = tmp_path / "Downloads", tmp_path / "STICK"
    _released_tool(tool)
    stick.mkdir()
    r = _run_stick(tool, source, PRINTFARM_STICK_RELEASE=f"file://{rel}", PRINTFARM_STICK_VOLUMES=str(stick),
                   PRINTFARM_STICK_SYSTEM="ubuntu-24.04", PRINTFARM_STICK_ARCH="arm64")
    assert r.returncode == 0, r.stdout + r.stderr
    assert (stick / "printfarm-docker-9.9.9-gabc" / "printfarm-9.9.9-arm64.tar").read_bytes() == b"image"
    assert (stick / "docker" / "ubuntu-noble" / "arm64" / "InRelease").exists()
    assert "Read back and checked." in r.stdout and f"Everything is on {stick}" in r.stdout
    assert not (stick / "printfarm-docker-9.9.9-gabc.tar.gz").exists()  # round 4, N2: not needed once unpacked
    r = _run_stick(tool, source, PRINTFARM_STICK_RELEASE=f"file://{rel}", PRINTFARM_STICK_VOLUMES=str(stick),
                   PRINTFARM_STICK_SYSTEM="ubuntu-24.04", PRINTFARM_STICK_ARCH="arm64")
    assert r.returncode == 0 and "already here and checked: printfarm-docker-9.9.9-gabc" in r.stdout


def test_an_unreleased_stick_maker_uses_the_files_beside_it():
    """A copy from the repository has no tag filled in: it fetches no printfarm files and says so."""
    text = (USB / "printfarm-stick.sh").read_text()
    assert 'RELEASE_TAG="@RELEASE_TAG@"' in text and "is not from a release, so it fetches no printfarm files" in text
    assert "releases/download/$RELEASE_TAG" in text and "latest" not in text.split("RELEASE=")[1].split("\n")[0]



def test_the_build_fills_in_the_stick_makers_release(tmp_path):
    text = usb_build.stick_tool("printfarm-stick.sh", "1.0.13.4+gabc1234")
    assert 'RELEASE_TAG="v1.0.13"' in text and "@RELEASE" not in text and "BEGIN PUBLIC KEY" in text
    assert usb_build.release_tag("1.0.13") == "v1.0.13"
    # Round 4, L1: a pre-release keeps its tag, and a development build has none (it fetches nothing).
    assert usb_build.release_tag("0.4.0~beta.10.12+gabc") == "v0.4.0-beta.10"
    assert usb_build.release_tag("1.0.14~rc.1.3+gabc") == "v1.0.14-rc.1"
    assert usb_build.release_tag("1.0.13~dev.595+ged5a0f5") is None
    assert 'RELEASE_TAG=""' in usb_build.stick_tool("printfarm-stick.sh", "1.0.13~dev.5+gabc")
    assert "@RELEASE" not in usb_build.stick_tool("printfarm-stick.ps1", "1.0.13")


def test_the_stick_maker_can_be_double_clicked(tmp_path):
    """C: one zip per system, holding the starter and the tool with its release filled in. The Mac starter keeps
    its execute bit; the Windows one bypasses the execution policy for that process only, and both keep the window
    open at the end."""
    import zipfile
    mac = usb_build.stick_zip("printfarm-stick-mac.zip", "1.0.13", tmp_path)
    win = usb_build.stick_zip("printfarm-stick-windows.zip", "1.0.13", tmp_path)
    with zipfile.ZipFile(mac) as z:
        assert sorted(z.namelist()) == ["printfarm-stick/printfarm-stick.command", "printfarm-stick/printfarm-stick.sh"]
        for n in z.namelist():
            assert (z.getinfo(n).external_attr >> 16) & 0o111  # executable
        cmd = z.read("printfarm-stick/printfarm-stick.command").decode()
        assert 'cd "$(dirname "$0")"' in cmd and "sh ./printfarm-stick.sh" in cmd and "Press Enter to close" in cmd
        assert 'RELEASE_TAG="v1.0.13"' in z.read("printfarm-stick/printfarm-stick.sh").decode()
    with zipfile.ZipFile(win) as z:
        assert sorted(z.namelist()) == ["printfarm-stick/printfarm-stick.cmd", "printfarm-stick/printfarm-stick.ps1"]
        cmd = z.read("printfarm-stick/printfarm-stick.cmd").decode()
        assert 'powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0printfarm-stick.ps1"' in cmd and "pause" in cmd
        assert "\r\n" in cmd and "$ReleaseTag = 'v1.0.13'" in z.read("printfarm-stick/printfarm-stick.ps1").decode()



def _small_oci(path: Path, arch: str, legacy_layers=None, legacy_config=None) -> str:
    """A small OCI archive as build_slicer.py and printfarm-stick write it (index.json, blobs, manifest.json).
    Returns the image ID (the config digest)."""
    import io
    import tarfile
    def d(b): return "sha256:" + hashlib.sha256(b).hexdigest()
    config = json.dumps({"architecture": arch, "os": "linux"}).encode()
    layers = [f"layer one {arch}".encode(), f"layer two {arch}".encode()]
    manifest = json.dumps({"schemaVersion": 2, "config": {"digest": d(config), "size": len(config)},
                           "layers": [{"digest": d(x), "size": len(x)} for x in layers]}).encode()
    files = {"oci-layout": b'{"imageLayoutVersion":"1.0.0"}',
             "index.json": json.dumps({"manifests": [{"digest": d(manifest), "size": len(manifest)}]}).encode()}
    for b in [config, manifest] + layers:
        files["blobs/sha256/" + d(b)[7:]] = b
    files["manifest.json"] = json.dumps([{"Config": legacy_config or "blobs/sha256/" + d(config)[7:],
                                          "Layers": legacy_layers or ["blobs/sha256/" + d(x)[7:] for x in layers]}]).encode()
    with tarfile.open(path, "w") as t:
        for name, data in files.items():
            ti = tarfile.TarInfo(name); ti.size = len(data); t.addfile(ti, io.BytesIO(data))
    return d(config)


def test_the_installer_checks_both_lists_of_the_slicer_archive_against_the_pin(tmp_path):
    """Kvalitet L4 and round 3 L1: the config blob must hash to the pinned image ID, and both the OCI index's
    manifest and the classic manifest.json (which Docker's classic store loads from) must name it and the same
    layers."""
    s = (USB / "install-linux.sh").read_text()
    start = s.index("slicer_is_pinned() {")
    fn = s[start:s.index("\n}\n", start) + 3]
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    if shutil.which("sha256sum", path="/usr/bin:/bin") is None:
        (bin_dir / "sha256sum").write_text('#!/bin/sh\nshasum -a 256 "$@"\n')
        (bin_dir / "sha256sum").chmod(0o755)

    def check(path, pin):
        r = subprocess.run(["sh", "-c", fn + f'\nslicer_is_pinned "{path}" "{pin}"'],
                           env={"PATH": f"{bin_dir}:/usr/bin:/bin"}, capture_output=True, text=True)
        return r.returncode == 0

    good = tmp_path / "good.tar"
    pin = _small_oci(good, "arm64")
    assert check(good, pin)
    assert not check(good, "sha256:" + "1" * 64)  # another image
    swapped = tmp_path / "swapped.tar"
    _small_oci(swapped, "arm64", legacy_layers=["blobs/sha256/" + "2" * 64])  # manifest.json names other layers
    assert not check(swapped, pin)
    other = tmp_path / "other.tar"
    _small_oci(other, "arm64", legacy_config="blobs/sha256/" + "3" * 64)  # manifest.json names another config
    assert not check(other, pin)



def test_the_release_upload_names_every_file_the_docs_link_to():
    """Round 4, M1: the upload line ships what packaging/usb/build.py makes for the release page, and the docs
    name all 19 files, so the README's and the guide's links to the stick zips are not 404."""
    import re
    usb = (ROOT / "docs" / "operations" / "usb.md").read_text()
    line = next(l for l in usb.splitlines() if l.startswith("gh release upload"))
    assert [p.removeprefix("dist/usb-<version>/") for p in line.split()[4:]] == list(usb_build.RELEASE_FILES)
    checklist = (ROOT / "docs" / "release-checklist.md").read_text()
    for name in list(usb_build.RELEASE_FILES) + ["SHA256SUMS", "SHA256SUMS.sig", "printfarm-docker-<version>.tar.gz"]:
        assert name in usb and name in checklist, name
    assert "19 files" in usb and "19 files" in checklist
    readme = (ROOT / "README.md").read_text()
    for name in re.findall(r"releases/latest/download/([\w.-]+)", readme):
        assert name in usb_build.RELEASE_FILES, name



def test_round_4_volumes_signatures_and_names(tmp_path):
    """Round 4: a read-only stick is named and not used (N4); a signature from an earlier release does not stay
    beside the new list (L6); a file name from SHA256SUMS with ".." is refused (L4)."""
    rel = _fake_release(tmp_path)
    tool = tmp_path / "Downloads"
    _released_tool(tool)
    ro, rw = tmp_path / "LOCKED", tmp_path / "STICK"
    ro.mkdir(); rw.mkdir()
    ro.chmod(0o555)
    (rw / "SHA256SUMS.sig").write_bytes(b"x" * 64)  # left by an earlier release
    try:
        r = _run_stick(tool, _one_docker_source(tmp_path), PRINTFARM_STICK_RELEASE=f"file://{rel}",
                       PRINTFARM_STICK_VOLUMES=f"{ro}\n{rw}", **ONE_MACHINE)
    finally:
        ro.chmod(0o755)
    assert r.returncode == 0, r.stdout + r.stderr
    assert f"at {ro}, but it is read-only and cannot be used" in r.stdout and f"Writing to: {rw}" in r.stdout
    assert not (rw / "SHA256SUMS.sig").exists() and (rw / "printfarm-install-linux.sh").exists()
    assert "Removed SHA256SUMS.sig from an earlier release" in r.stdout

    odd = _fake_release(tmp_path / "odd")
    (odd / "printfarm-docker-..evil.tar.gz").write_bytes(b"x")
    (odd / "SHA256SUMS").write_text((odd / "SHA256SUMS").read_text().replace("printfarm-docker-9.9.9-gabc.tar.gz",
                                                                             "printfarm-docker-..evil.tar.gz"))
    stick = tmp_path / "S3"
    stick.mkdir()
    r = _run_stick(tool, tmp_path / "unused", PRINTFARM_STICK_RELEASE=f"file://{odd}", PRINTFARM_STICK_VOLUMES=str(stick))
    assert r.returncode == 1 and "names a file oddly" in r.stderr


def test_the_installer_takes_the_newest_docker_folder_on_a_reused_stick(tmp_path):
    """Round 4, L5: "1.0.9" sorts after "1.0.13" by name; the installer takes the newest by version and names the
    other."""
    s = (USB / "install-linux.sh").read_text()
    part = s[s.index("BUNDLE= TAG= OTHERS="):s.index('[ -z "$OTHERS" ] || note')] + '[ -z "$OTHERS" ] || note "Also on the USB stick, not used (older): $OTHERS"\n'
    for v in ("1.0.9", "1.0.13"):
        d = tmp_path / f"printfarm-docker-{v}-gabc"
        d.mkdir()
        (d / "compose.yaml").write_text(f"services:\n  printfarm:\n    image: printfarm:{v}\n")
        (d / f"printfarm-{v}-arm64.tar").write_bytes(b"x")
        (d / "SHA256SUMS").write_text("")
    script = f"note() {{ printf '    %s\\n' \"$*\"; }}\nHERE={tmp_path}\nARCH=arm64\n" + part + 'echo "TAG=$TAG"\n'
    r = subprocess.run(["sh", "-c", script], capture_output=True, text=True)
    assert "TAG=1.0.13" in r.stdout and "not used (older): printfarm-docker-1.0.9-gabc" in r.stdout, r.stdout + r.stderr


def test_the_windows_starter_and_tool_are_plain_for_windows_powershell():
    """Round 4: the .cmd says to extract the zip first when the .ps1 is not beside it (L3), and the .ps1 is ASCII
    only, since Windows PowerShell 5.1 reads a file without a BOM as ANSI (N3)."""
    cmd = (USB / "printfarm-stick.cmd").read_bytes().decode()
    assert 'if not exist "%~dp0printfarm-stick.ps1"' in cmd and '"Extract All"' in cmd
    assert all(b < 128 for b in (USB / "printfarm-stick.ps1").read_bytes())
    assert all(b < 128 for b in (USB / "printfarm-stick.cmd").read_bytes())



def _fake_bins(tmp_path: Path, bins: dict) -> Path:
    d = tmp_path / "bin"
    d.mkdir(exist_ok=True)
    for name, body in bins.items():
        (d / name).write_text("#!/bin/sh\n" + body)
        (d / name).chmod(0o755)
    return d


def test_the_volume_detection_with_the_systems_own_answers(tmp_path):
    """Round 4, L2: canned diskutil and lsblk answers. macOS: a USB stick and an external disk are listed, the
    internal disk is not; Linux: a removable partition and a whole disk without a partition table are, / and /boot
    are not."""
    s = (USB / "printfarm-stick.sh").read_text()
    fn = s[s.index("removable() {"):s.index("vol_line() {")]
    vols = tmp_path / "Volumes"
    for v in ("STICK", "Backup HDD", "Macintosh HD"):
        (vols / v).mkdir(parents=True)
    bins = _fake_bins(tmp_path, {
        "uname": 'echo "$FAKE_OS"\n',
        "diskutil": 'case "$2" in\n'
                    '  */STICK) printf "Removable Media:  Removable\\nProtocol:  USB\\n" ;;\n'
                    '  */Backup\\ HDD|*"Backup HDD") printf "Removable Media:  Fixed\\nDevice Location:  External\\n" ;;\n'
                    '  *) printf "Removable Media:  Fixed\\nInternal:  Yes\\nDevice Location:  Internal\\n" ;;\n'
                    'esac\n',
        "lsblk": 'printf "0 part /\\n1 part /boot\\n1 part /media/pi/STICK\\n1 disk /media/pi/WHOLE\\n0 part /media/pi/HDD\\n1 part \\n"\n',
    })
    env = {"PATH": f"{bins}:/usr/bin:/bin", "VOLROOT": str(vols)}
    run = lambda os_name: subprocess.run(["sh", "-c", fn + "\nremovable"], env={**env, "FAKE_OS": os_name},
                                         capture_output=True, text=True).stdout.splitlines()
    assert run("Darwin") == [str(vols / "Backup HDD"), str(vols / "STICK")]
    assert run("Linux") == ["/media/pi/STICK", "/media/pi/WHOLE"]


def test_the_stick_maker_checks_the_releases_signature_where_it_can(tmp_path):
    """With OpenSSL 3 (a stand-in here) the release's SHA256SUMS.sig is checked: a good one is said, a bad one
    stops before anything is written; without OpenSSL 3 it says the signature is not checked."""
    rel = _fake_release(tmp_path)
    (rel / "SHA256SUMS.sig").write_bytes(b"s" * 64)
    tool = tmp_path / "Downloads"
    _released_tool(tool)
    for name, version, rc, expect in (("good", "OpenSSL 3.0.13 30 Jan 2024", 0, "the release key's signature matches"),
                                      ("bad", "OpenSSL 3.0.13 30 Jan 2024", 1, "does not match printfarm's release key"),
                                      ("old", "LibreSSL 3.3.6", 1, "so the signature on SHA256SUMS is not checked here")):
        stick = tmp_path / name
        stick.mkdir()
        bins = _fake_bins(tmp_path / name, {"openssl": f'[ "$1" = version ] && echo "{version}" && exit 0\nexit {rc}\n'})
        r = subprocess.run(["sh", str(tool / "printfarm-stick.sh")], capture_output=True, text=True, stdin=subprocess.DEVNULL,
                           env={"PATH": f"{bins}:/usr/bin:/bin:/usr/sbin:/sbin", "PRINTFARM_STICK_RELEASE": f"file://{rel}",
                                "PRINTFARM_STICK_VOLUMES": str(stick), "PRINTFARM_STICK_SLICER": "no", "PRINTFARM_STICK_YES": "1",
                                "PRINTFARM_STICK_SOURCE": f"file://{_one_docker_source(tmp_path)}", **ONE_MACHINE})
        assert expect in r.stdout + r.stderr, (name, r.stdout, r.stderr)
        if name == "bad":
            assert r.returncode == 1 and not (stick / "printfarm-install-linux.sh").exists()
        else:
            assert r.returncode == 0 and (stick / "SHA256SUMS.sig").exists()


def test_the_stick_maker_moves_older_docker_folders_to_old(tmp_path):
    """Round 4, L5: on a reused stick the folder of this release is used and the older ones go to old/ (never
    deleted), so that neither the tool nor the installer picks 1.0.9 over 1.0.13 by the order of the names."""
    rel = _fake_release(tmp_path)
    source = tmp_path / "source"
    _fake_docker_source(source, "ubuntu", "noble", "arm64", ["5:29.10.1-1~ubuntu.24.04~noble"])
    tool, stick = tmp_path / "Downloads", tmp_path / "STICK"
    _released_tool(tool)
    old = stick / "printfarm-docker-1.0.9-gold"
    old.mkdir(parents=True)
    (old / "SHA256SUMS").write_text("")
    (old / "printfarm-1.0.9-arm64.tar").write_bytes(b"old")
    r = _run_stick(tool, source, PRINTFARM_STICK_RELEASE=f"file://{rel}", PRINTFARM_STICK_VOLUMES=str(stick),
                   PRINTFARM_STICK_SYSTEM="ubuntu-24.04", PRINTFARM_STICK_ARCH="arm64")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Moved a Docker folder from another version to old/: printfarm-docker-1.0.9-gold" in r.stdout
    assert (stick / "old" / "printfarm-docker-1.0.9-gold" / "printfarm-1.0.9-arm64.tar").read_bytes() == b"old"
    assert [p.name for p in stick.glob("printfarm-docker-*")] == ["printfarm-docker-9.9.9-gabc"]


def _plain_run(tmp_path: Path, bins: dict, args=(), env_extra=None, link=("id", "dirname", "basename", "mktemp"),
               folder_name="Downloads"):
    """The installer as an ordinary user, with only the named programs (and stand-ins) on PATH."""
    import shutil as _sh
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(parents=True)
    for name in link:
        (bin_dir / name).symlink_to(_sh.which(name))
    for name, body in bins.items():
        (bin_dir / name).write_text("#!/bin/sh\n" + body)
        (bin_dir / name).chmod(0o755)
    folder = tmp_path / folder_name
    folder.mkdir()
    inst = folder / "printfarm-deb-installer.sh"
    inst.write_text((USB / "installer.sh").read_text().replace("@VERSION@", "1.0.13"))
    return subprocess.run(["/bin/sh", str(inst), *args], env={"PATH": str(bin_dir), **(env_extra or {})},
                          capture_output=True, text=True, timeout=60), inst


def test_a_user_who_may_not_use_sudo_is_told_what_works_instead(tmp_path):
    """Found on a real Ubuntu machine (2026-12-09): sudo's own refusal was the last word. Now the installer says
    nothing was changed, and gives su -c and the copy-home line with this file's real path."""
    r, inst = _plain_run(tmp_path / "refused", {"sudo": 'echo "Sorry, user ola may not run sudo on printfarm." >&2\nexit 1\n'})
    assert r.returncode == 1
    assert "This user may not use sudo" in r.stdout and "Nothing on the machine has been changed." in r.stdout
    assert f"su -c \"sh '{inst}'\"" in r.stdout and f"cp '{inst}' ~ && su -c \"sh $HOME/'printfarm-deb-installer.sh'\"" in r.stdout
    r, inst = _plain_run(tmp_path / "none", {})
    assert r.returncode == 1 and "The program sudo is not on this machine" in r.stdout and f"su -c \"sh '{inst}'\"" in r.stdout


def test_the_log_copy_is_said_to_be_on_the_stick_only_when_it_is():
    s = (USB / "installer.sh").read_text()
    assert "printfarm-install.txt on the USB stick)" not in s and "on the USB stick to whoever" not in s
    assert '/media/*|/mnt/*|/run/media/*) LOGCOPY="printfarm-install.txt on the USB stick"' in s
    assert 'printf \'    The full log is in %s (and as %s).\\n\\n\' "$LOG" "$LOGCOPY"' in s



def test_a_path_with_quotes_gets_no_su_line_and_sudo_for_other_commands_is_refused(tmp_path):
    """Kvalitet L1: a quote or $ in the folder ("Bob's USB") must not be pasted into su -c; the lines then use the
    file name only. L2: sudo allowed for other commands only is said, with the same lines."""
    r, inst = _plain_run(tmp_path / "odd", {"sudo": "exit 1\n"}, folder_name="Bob's $USB")
    assert r.returncode == 1 and "Nothing on the machine has been changed." in r.stdout
    assert "Bob's" not in r.stdout.split("STOP:")[1]  # no line that pastes the path
    assert "copy the file to your" in r.stdout and 'su -c "sh $HOME/printfarm-deb-installer.sh"' in r.stdout
    r, inst = _plain_run(tmp_path / "limited", {"sudo": 'case "$1" in -v) exit 0 ;; -l) exit 1 ;; esac\nexit 9\n'})
    assert r.returncode == 1 and "may use sudo, but not to run the installer" in r.stdout
    assert f"su -c \"sh '{inst}'\"" in r.stdout
    s = (USB / "installer.sh").read_text()
    assert 'echo "      cp /media/*/*/printfarm-deb-installer.sh ~ && su -c \\"sh \\$HOME/printfarm-deb-installer.sh\\"" ;;' in s



def _add_run(tmp_path: Path, *, deb=False, installed=True, image_id_after_pull="", stick=True, env_text=None,
             already=False, dotenv=None, opt_slicer_txt=False, embedded_version="1.0.13", want="1.0.13"):
    """The installer's --add slicing step on its own (packaging/usb/installer.sh, 1a), with /opt/printfarm-docker
    in a temporary folder and stand-ins for docker, dpkg-query and install."""
    import shutil as _sh
    s = (USB / "install-linux.sh").read_text()
    fn = s[s.index("add_slicing() {"):s.index("\n}\n", s.index("add_slicing() {")) + 3]
    pinned_fn = s[s.index("slicer_is_pinned() {"):s.index("\n}\n", s.index("slicer_is_pinned() {")) + 3]
    owner_fns = s[s.index("APP_UID=10001"):s.index("\n}\n", s.index("app_file() {")) + 3]  # app_dir, app_file (A1)
    ddir, here, bins, state = tmp_path / "opt", tmp_path / "stick", tmp_path / "bin", tmp_path / "image-id"
    for d in (here, bins):
        d.mkdir(parents=True)
    star = here / "slicer" / "printfarm-slicer-1.0.13-arm64.tar"
    star.parent.mkdir()
    pin = _small_oci(star, "arm64")
    if not stick:
        star.unlink()
    app = b"orca appimage"
    (here / "third-party").mkdir()
    (here / "third-party" / "Orca.AppImage").write_bytes(app)
    slicer_txt = (f"SLICER_IMAGE=ghcr.io/graabror/printfarm-slicer:1.0.13\nSLICER_IMAGE_ID_arm64={pin}\n"
                  f"APPIMAGE_arm64=Orca.AppImage {len(app)} {hashlib.sha256(app).hexdigest()}")
    embedded = slicer_txt.replace("printfarm-slicer:1.0.13", f"printfarm-slicer:{embedded_version}")
    if installed:
        ddir.mkdir()
        (ddir / "compose.yaml").write_text(f"services:\n  slicer:\n    image: ghcr.io/graabror/printfarm-slicer:{want}\n")
        (ddir / "printfarm.env").write_text(env_text if env_text is not None else "PRINTFARM_REQUIRE_LOGIN=remote\n")
        if already:
            (ddir / ".env").write_text("COMPOSE_PROFILES=slicer\n")
            state.write_text(pin + "\n")
        if dotenv is not None:
            (ddir / ".env").write_text(dotenv)
        if opt_slicer_txt:
            (ddir / "slicer.txt").write_text(slicer_txt + "\n")
    log = tmp_path / "calls"
    (bins / "docker").write_text(f'#!/bin/sh\necho "docker $*" >> "{log}"\n'
                                 f'case "$1 $2" in\n'
                                 f'  "compose version") exit 0 ;;\n'
                                 f'  "image inspect") [ -f "{state}" ] && cat "{state}" && exit 0; exit 1 ;;\n'
                                 f'  "image rm") rm -f "{state}" ;;\n'
                                 f'esac\n'
                                 f'case "$1" in load) echo "{pin}" > "{state}" ;; pull) echo "{image_id_after_pull or pin}" > "{state}" ;; esac\n')
    (bins / "dpkg-query").write_text("#!/bin/sh\n" + ('echo "install ok installed"\n' if deb else "exit 1\n"))
    (bins / "chown").write_text(f'#!/bin/sh\necho "chown $*" >> "{log}"\n')  # the folders for uid 10001 (A1)
    (bins / "install").write_text('#!/bin/sh\nd=no; a=; b=\nwhile [ $# -gt 0 ]; do case "$1" in -d) d=yes ;; -o|-g|-m) shift ;; '
                                  '*) if [ -z "$a" ]; then a=$1; else b=$1; fi ;; esac; shift; done\n'
                                  'if [ "$d" = yes ]; then mkdir -p "$a"; else cp "$a" "$b"; fi\n')
    if _sh.which("sha256sum", path="/usr/bin:/bin") is None:
        (bins / "sha256sum").write_text('#!/bin/sh\nshasum -a 256 "$@"\n')
    for f in bins.iterdir():
        f.chmod(0o755)
    script = ("note() { printf '    %s\\n' \"$*\"; }\nstep() { printf '\\n==> %s\\n' \"$*\"; }\n"
              "fail() { printf 'STOP: %s\\n' \"$1\"; shift; for l in \"$@\"; do printf '    %s\\n' \"$l\"; done; "
              "[ \"$CHANGED\" = no ] && echo 'Nothing on the machine has been changed.'; exit 1; }\n"
              "have_compose() { docker compose version >/dev/null 2>&1; }\n" + pinned_fn + owner_fns +
              f"CHANGED=no\nMODE=install\nARCH=arm64\nSELF={here / 'printfarm-install-linux.sh'}\nSLICER_TXT='{embedded}'\n"
              + fn.replace("DDIR=/opt/printfarm-docker", f"DDIR={ddir}").replace("sed -i ", "sed -i.bak ") + "\nadd_slicing\n")
    r = subprocess.run(["sh", "-c", script], env={"PATH": f"{bins}:/usr/bin:/bin"}, capture_output=True, text=True, timeout=60)
    return r, ddir, (log.read_text() if log.exists() else ""), pin


def test_add_slicing_to_the_usb_docker_way(tmp_path):
    """Operator 2026-12-09 (the Add-ons page): sudo sh printfarm-install-linux.sh --add slicing takes over the
    installation in /opt/printfarm-docker without touching its data or settings, loads the pinned slicer from the
    stick, puts OrcaSlicer in slicer-data, adds the key and the profile, restarts, and a second run changes nothing."""
    r, ddir, calls, pin = _add_run(tmp_path / "stick")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "docker load -i" in calls and "docker pull" not in calls and "docker compose up -d" in calls
    env = (ddir / "printfarm.env").read_text()
    assert env.startswith("PRINTFARM_REQUIRE_LOGIN=remote\n")  # the settings kept
    assert "PRINTFARM_SLICER_URL=http://slicer:8091" in env and len(env.split("PRINTFARM_SLICER_KEY=")[1].strip()) == 64
    assert (ddir / ".env").read_text().strip() == "COMPOSE_PROFILES=slicer"
    assert (ddir / "slicer-data" / "Orca.AppImage").read_bytes() == b"orca appimage"
    assert "Automatic slicing is added" in r.stdout and "OrcaSlicer was copied from the USB stick." in r.stdout
    assert (tmp_path / "stick" / "image-id").read_text().strip() == pin  # the pinned image is the one loaded


def test_add_slicing_refuses_what_it_cannot_do_and_changes_nothing(tmp_path):
    # The simple way: say plainly that slicing needs Docker, and how to move
    r, ddir, calls, _ = _add_run(tmp_path / "deb", deb=True, installed=False)
    assert r.returncode == 1 and "needs printfarm in Docker" in r.stdout and "answer 2" in r.stdout
    assert "Nothing on the machine has been changed." in r.stdout
    # Online: a pulled image that is not the pinned one is removed again, and nothing else is touched
    r, ddir, calls, _ = _add_run(tmp_path / "wrong", stick=False, image_id_after_pull="sha256:" + "9" * 64)
    assert r.returncode == 1 and "docker pull ghcr.io/graabror/printfarm-slicer:1.0.13" in calls and "docker image rm" in calls
    assert "Nothing on the machine has been changed." in r.stdout and "PRINTFARM_SLICER" not in (ddir / "printfarm.env").read_text()
    assert not (ddir / ".env").exists() and "compose up" not in calls
    # Already added (the image, the profile and the address there): nothing is done
    r, ddir, calls, _ = _add_run(tmp_path / "again", already=True,
                                 env_text="PRINTFARM_SLICER_URL=http://slicer:8091\nPRINTFARM_SLICER_KEY=" + "a" * 64 + "\n")
    assert r.returncode == 0 and "Automatic slicing is added already" in r.stdout
    assert "load" not in calls and "pull" not in calls and "compose up" not in calls



def test_add_slicing_on_the_usb_track_keeps_lines_whole_and_reads_the_pin_beside_compose(tmp_path):
    """Kvalitet L3: a .env without a final line break gets the profile on a line of its own. L4: the pin kept beside
    compose.yaml (slicer.txt) is used, so an installer of a later release adds the slicer that belongs there. L2: a key
    set by hand is kept and the address added."""
    r, ddir, calls, _ = _add_run(tmp_path / "a", dotenv="TZ=Europe/Oslo", opt_slicer_txt=True, embedded_version="1.0.99",
                                 env_text="PRINTFARM_SLICER_KEY=" + "k" * 64)
    assert r.returncode == 0, r.stdout + r.stderr
    assert (ddir / ".env").read_text() == "TZ=Europe/Oslo\nCOMPOSE_PROFILES=slicer\n"
    env = (ddir / "printfarm.env").read_text()
    assert env == "PRINTFARM_SLICER_KEY=" + "k" * 64 + "\nPRINTFARM_SLICER_URL=http://slicer:8091\n"
    assert "restarts printfarm for about a minute" in r.stdout
    # Without slicer.txt beside compose.yaml, an installer of another slicer stops, and gives the exact line of the
    # installer that belongs to that slicer (Kvalitet M1)
    r, ddir, calls, _ = _add_run(tmp_path / "b", embedded_version="1.0.99")
    assert r.returncode == 1 and "Nothing on the machine has been changed." in r.stdout
    assert "releases/download/v1.0.13/printfarm-installer.sh && sudo sh printfarm-installer.sh --add slicing" in r.stdout
    # A slicer from before 1.0.13: never advice to run an old installer with --add (it would install instead)
    r, ddir, calls, _ = _add_run(tmp_path / "c", want="1.0.12")
    assert r.returncode == 1 and "from before 1.0.13, which has no pinned image" in r.stdout
    assert "--add" not in r.stdout and "Enable by hand" in r.stdout



def test_the_docker_way_keeps_the_slicer_pin_beside_compose():
    """Kvalitet L4: --add slicing reads the pin kept in /opt/printfarm-docker, so the installer of any later release
    adds the slicer that installation's compose.yaml names (the update helper never changes that line)."""
    s = (USB / "install-linux.sh").read_text()
    assert '[ ! -f "$BUNDLE/slicer.txt" ] || cp "$BUNDLE/slicer.txt" "$DDIR/slicer.txt"' in s
    assert 'if [ -f "$DDIR/slicer.txt" ]; then\n    SLICER_TXT=$(cat "$DDIR/slicer.txt")' in s
    helper = (ROOT / "packaging" / "docker" / "files" / "printfarm-update").read_text()
    assert "printfarm-slicer" not in helper.split("sed ")[1].split("\n")[0]  # the update rewrites only the app's line


def test_the_stick_maker_refuses_a_stick_formatted_for_macs_only(tmp_path):
    """1.0.14: on a Mac, a volume formatted APFS or Mac OS Extended stops the stick maker before anything is written,
    with how to erase it as ExFAT in Disk Utility; FAT32 and exFAT pass; it never formats anything itself. The volume
    is the one holding the destination, so a folder on the stick is checked too (Kvalitet N1)."""
    s = (USB / "printfarm-stick.sh").read_text()
    block = s[s.index("# The stick's file system (1.0.14)"):s.index('OUT=$HERE/docker')]
    assert not re.search(r"diskutil +erase|mkfs|newfs", s)  # it only reads the file system
    vols = tmp_path / "Volumes"
    stick = vols / "MY STICK"
    (stick / "printfarm" / "sub").mkdir(parents=True)

    def run(name, fs, here, vol):
        d = tmp_path / name
        d.mkdir()
        bins = _fake_bins(d, {
            "uname": "echo Darwin\n",
            # df -P: the volume (mount point, with a space in it) that holds the path
            "df": f'printf "Filesystem 512-blocks Used Available Capacity Mounted on\\n/dev/disk4s1 100 1 99 1%% {vol}\\n"\n',
            "diskutil": f'[ "$2" = "{vol}" ] || exit 1\nprintf "   File System Personality:  {fs}\\n"\n'})
        prog = ('fail() { for l in "$@"; do echo "$l" >&2; done; exit 1; }\n'
                f'HERE="{here}"\n' + block + "echo passed\n")
        return subprocess.run(["sh", "-c", prog], env={"PATH": f"{bins}:/usr/bin:/bin", "VOLROOT": str(vols)},
                              capture_output=True, text=True)

    for i, fs in enumerate(("APFS", "Journaled HFS+")):
        for j, here in enumerate((stick, stick / "printfarm" / "sub")):
            r = run(f"mac{i}{j}", fs, here, stick)
            assert r.returncode == 1 and "MY STICK is formatted for Macs only" in r.stderr and "ExFAT" in r.stderr, (fs, here, r.stderr)
            assert "never formats a stick itself" in r.stderr and "Erasing deletes everything" in r.stderr
    for i, fs in enumerate(("ExFAT", "MS-DOS FAT32")):
        r = run(f"ok{i}", fs, stick / "printfarm", stick)
        assert r.returncode == 0 and "passed" in r.stdout, (fs, r.stderr)
    # A folder on the Mac's own disk (the tool's own folder) is never checked
    r = run("own", "APFS", tmp_path, "/System/Volumes/Data")
    assert r.returncode == 0 and "passed" in r.stdout
    # Windows: another format than FAT32 or exFAT is said, not refused; nothing is formatted
    ps = (USB / "printfarm-stick.ps1").read_text()
    assert "Fs = $_.FileSystem" in ps and "The printfarm machine may not open it." in ps and "Format-Volume" not in ps
    assert "NTFS" not in ps


def test_the_stick_maker_asks_which_machines_and_then_the_add_ons_one_at_a_time():
    """Operator 2026-12-11: everything by default and it can be narrowed ("1) All of them ... 2) Let me choose"), then
    the add-ons one at a time: automatic slicing (yes by default) and the full OrcaSlicer (no by default)."""
    sh = (USB / "printfarm-stick.sh").read_text()
    assert 'step "Which machines should the stick install on?"' in sh and 'note "2) Let me choose"' in sh
    assert sh.index("Which machines should the stick install on?") < sh.index("Add-on 1 of 3: automatic slicing") \
        < sh.index("Add-on 2 of 3: the full OrcaSlicer in the browser") < sh.index("# --- where to write")
    for name in ("printfarm-stick.sh", "printfarm-stick.ps1"):
        s = (USB / name).read_text()
        assert "printfarm makes the print file itself from a 3D model (STL, or 3MF without print settings)" in s, name
        assert "Add-on 1 of 3: automatic slicing" in s and "Add-on 2 of 3: the full OrcaSlicer in the browser" in s, name
        assert "Add-on 3 of 3: the camera" in s and "Needed for the camera pictures from X1, H2 and P2S printers" in s, name
        for gone in ("Bring the full OrcaSlicer for the browser?", "Unsure? Choose 1.",
                     "WAY=simple", "'simple'"):
            assert gone not in s, (name, gone)
        assert "A smaller stick for one machine" in s, name
    # slicing yes by default, the full OrcaSlicer no by default
    # (the answers themselves: tests/test_installer_questions.py)
    assert "PRINTFARM_STICK_SLICER=yes PRINTFARM_STICK_ORCA=no PRINTFARM_STICK_CAMERA=yes" in sh
    assert "SYSTEM=${PRINTFARM_STICK_SYSTEM:-all}" in sh and "ARCHS=${PRINTFARM_STICK_ARCH:-both}" in sh
    ps = (USB / "printfarm-stick.ps1").read_text()
    assert "if (-not $System) { $System = 'all' }" in ps and "if (-not $Arch) { $Arch = 'both' }" in ps
    # The installer offers to move a .deb installation to Docker
    assert "Move it to Docker." in (USB / "install-linux.sh").read_text()


def test_folders_for_the_container_user_are_made_without_install_o_a_number():
    """Ubuntu 26.04's install (uutils) refuses `install -o 10001` because uid 10001 has no name on the host, and the
    Docker way then left data/ to root, so printfarm could not start (1.0.17, A1). chown takes the number."""
    s = (USB / "install-linux.sh").read_text()
    code = "\n".join(l for l in s.splitlines() if not l.lstrip().startswith("#"))
    assert not re.search(r"\binstall\b[^\n]*\s-[a-zA-Z]*o\s+[0-9]", code), "install -o <number> is back"
    assert not re.search(r"\binstall\b[^\n]*\s-[a-zA-Z]*g\s+[0-9]", code), "install -g <number> is back"
    assert not re.search(r"\binstall\b[^\n]*--(owner|group)[= ]+[0-9]", code), "install --owner=<number> is back"
    calls = [l for l in code.splitlines() if re.search(r"\bapp_(dir|file) [0-9]", l)]
    assert sum("app_dir " in l for l in calls) == 9 and sum("app_file " in l for l in calls) == 2


def test_app_dir_and_app_file_make_the_folder_and_give_it_to_uid_10001(tmp_path):
    """The two helpers run as they would on the machine; chown is a stand-in that records what it was given."""
    s = (USB / "install-linux.sh").read_text()
    start = s.index("APP_UID=10001")
    end = s.index("\n}\n", s.index("app_file()")) + 3
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    (bin_ / "chown").write_text('#!/bin/sh\necho "chown $*" >> "$LOGF"\n')
    (bin_ / "chown").chmod(0o755)
    (tmp_path / "src.bin").write_text("x")
    script = ("fail() { echo FAIL; exit 1; }\n" + s[start:end] +
              f'app_dir 0750 "{tmp_path}/d/data" "{tmp_path}/d/slicer"\n'
              f'app_file 0640 "{tmp_path}/src.bin" "{tmp_path}/d/slicer/app.bin"\n')
    env = dict(os.environ, PATH=f"{bin_}:{os.environ['PATH']}", LOGF=str(tmp_path / "log"))
    r = subprocess.run(["sh", "-c", script], capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stdout + r.stderr
    assert (tmp_path / "d/data").is_dir() and (tmp_path / "d/slicer/app.bin").read_text() == "x"
    assert oct((tmp_path / "d/data").stat().st_mode & 0o777) == "0o750"
    assert oct((tmp_path / "d/slicer/app.bin").stat().st_mode & 0o777) == "0o640"
    log = (tmp_path / "log").read_text().split("\n")
    assert f"chown 10001:10001 {tmp_path}/d/data" in log and f"chown -h 10001:10001 {tmp_path}/d/slicer/app.bin" in log


@pytest.mark.parametrize("free_kb,mem_kb,want,says", [
    (9_000_000, 8_000_000, "yes", "No keyboard: added, as the USB stick was made with it."),
    (1_000_000, 8_000_000, "no", "The default here is no: with it, printfarm needs about"),
    (2_900_000, 8_000_000, "no", "printfarm needs about 2.9 GB free"),  # 2.5 GB is not enough when printfarm needs 500 MB too
    (9_000_000, 1_000_000, "no", "at least 2 GB of memory"),
])
def test_a_stick_with_the_slicer_installs_it_without_asking(tmp_path, free_kb, mem_kb, want, says):
    """Operator 2026-12-10 (A2): the stick was made with automatic slicing, so with no keyboard it is added. A
    machine with too little room or memory gets printfarm without it, with the reason (the scan measured both)."""
    s = (USB / "install-linux.sh").read_text()
    a, b = s.index("  SL_WHY=\n"), s.index('    step "Add-on 1 of 3: automatic slicing"')
    block = s[a:s.index("  # The full OrcaSlicer in the browser", a)] + s[b:s.index('    step "Add-on 2 of 3', b)]
    block = s[s.index("gb() {"):s.index("\n", s.index("gb() {")) + 1] + block
    script = ("note() { printf '    %s\\n' \"$*\"; }\nfail() { echo \"STOP: $1\"; exit 1; }\n"
              f"SLICER=\nSL_FROM=stick\nASKING=no\nMODE=install\nNEED_KB=500000\nFREE_KB={free_kb}\nMEM_KB={mem_kb}\n"
              + block + 'echo "SLICER=$SLICER"\n')
    r = subprocess.run(["sh", "-c", script], env={"PATH": "/usr/bin:/bin"}, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert f"SLICER={want}" in r.stdout and says in r.stdout, r.stdout


def test_app_file_replaces_a_symlink_at_the_destination_and_app_dir_refuses_one(tmp_path):
    """Kvalitet F1: cp writes through a symlink and chown follows it. A slicer container that once ran could leave
    one in slicer-data, and root would then overwrite its target. install unlinked first; app_file does too."""
    s = (USB / "install-linux.sh").read_text()
    helpers = s[s.index("APP_UID=10001"):s.index("\n}\n", s.index("app_file()")) + 3]
    bins = tmp_path / "bin"
    bins.mkdir()
    (bins / "chown").write_text('#!/bin/sh\necho "chown $*" >> "$LOGF"\n')
    (bins / "chown").chmod(0o755)
    outside = tmp_path / "outside.conf"
    outside.write_text("keep me")
    d = tmp_path / "slicer-data"
    d.mkdir()
    (d / "Orca.AppImage").symlink_to(outside)
    (tmp_path / "src.bin").write_text("appimage")
    (tmp_path / "linkdir").symlink_to(tmp_path / "elsewhere")
    env = dict(os.environ, PATH=f"{bins}:{os.environ['PATH']}", LOGF=str(tmp_path / "log"))
    base = "fail() { echo \"FAIL: $1\"; exit 1; }\n" + helpers
    r = subprocess.run(["sh", "-c", base + f'app_file 0640 "{tmp_path}/src.bin" "{d}/Orca.AppImage"\n'],
                       capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stdout + r.stderr
    assert outside.read_text() == "keep me"
    assert not (d / "Orca.AppImage").is_symlink() and (d / "Orca.AppImage").read_text() == "appimage"
    r = subprocess.run(["sh", "-c", base + f'app_dir 0750 "{tmp_path}/linkdir"\n'], capture_output=True, text=True, env=env)
    assert r.returncode == 1 and "is a link, not a folder" in r.stdout
    assert not (tmp_path / "elsewhere").exists()


def test_the_installer_has_no_unused_address_line():
    """A4: shellcheck SC2034, an address read with hostname -I that nothing used."""
    s = (USB / "install-linux.sh").read_text()
    assert not re.search(r"^\s*IP=\$\(hostname -I", s, re.M)


def _run_scan(tmp_path, slicing, compose=True, free_kb=9_000_000, mem_kb=8_000_000):
    """Runs the installer's scan (1c) with stand-ins, and returns what it printed and STICK_SLICING."""
    s = (USB / "install-linux.sh").read_text()
    part = s[s.index("# --- 1c. the scan"):s.index("WAY=docker\n# --- 1d.")]
    here = tmp_path / "stick"
    bundle = here / "printfarm-docker-1.0.17"
    bundle.mkdir(parents=True)
    if slicing:
        (bundle / "slicer.txt").write_text(
            "SLICER_IMAGE=ghcr.io/x/printfarm-slicer:1.2\nAPPIMAGE_amd64=Orca.AppImage 10 " + "0" * 64 + "\n")
        (here / "slicer").mkdir()
        (here / "slicer" / "printfarm-slicer-1.2-amd64.tar").write_text("x")
        (here / "third-party").mkdir()
        (here / "third-party" / "Orca.AppImage").write_text("x")
    meminfo = tmp_path / "meminfo"
    meminfo.write_text(f"MemTotal:       {mem_kb} kB\n")
    bins = _fake_bins(tmp_path, {
        "df": f"echo 'Filesystem 1024-blocks Used Available Capacity Mounted'\necho '/dev/x 99999999 1 {free_kb} 1% /var/lib'\n",
        "docker": 'case "$1" in --version) echo "Docker version 29.1.0, build x" ;; compose) echo 2.40.0 ;; esac\n',
        "ss": "exit 0\n"})
    script = (s[s.index("gb() {"):s.index("\n", s.index("gb() {")) + 1]
              + "note() { echo \"$*\"; }\nstep() { echo \"==> $*\"; }\nfail() { echo \"FAIL $1\"; exit 1; }\n"
              f"have_compose() {{ return {0 if compose else 1}; }}\n"
              "sltxt() { sed -n \"s/^$1=//p\" \"$BUNDLE/slicer.txt\" 2>/dev/null; }\n"
              f'HERE="{here}"\nBUNDLE="{bundle}"\nBUNDLE_FROM=stick\nTAG=1.0.17\nARCH=amd64\nKIND="PC (amd64)"\n'
              'OSNAME="Ubuntu 24.04"\nDEB_HERE=no\nUNFINISHED=no\nHOST_PORT=8000\nDDIR=/opt/printfarm-docker\n'
              + part.replace("/proc/meminfo", str(meminfo)) + '\necho "STICK_SLICING=$STICK_SLICING"\n')
    r = subprocess.run(["sh", "-c", script], capture_output=True, text=True, env={"PATH": f"{bins}:/usr/bin:/bin"})
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout


def test_the_installer_shows_what_it_found_on_the_machine_before_it_asks(tmp_path):
    """Operator 2026-12-11: "install on this machine" starts with a scan of the machine, shown on one screen."""
    out = _run_scan(tmp_path / "a", slicing=True)
    for line in ("==> This machine", "System:      Ubuntu 24.04", "Processor:   PC (amd64)", "Memory:      7.6 GB",
                 "Free disk:   8.6 GB\n", "Docker:      Docker version 29.1.0, with Compose 2.40.0",
                 "printfarm:   not installed", "Port 8000:   free",
                 "Files:       printfarm 1.0.17, from printfarm-docker-1.0.17 beside this file", "STICK_SLICING=yes"):
        assert line in out, (line, out)
    out = _run_scan(tmp_path / "b", slicing=False, compose=False)
    assert "Docker:      installed, without Docker Compose v2" in out and "STICK_SLICING=no" in out


def test_the_installer_asks_the_add_ons_one_at_a_time_and_fetches_only_after_the_yes():
    """Operator 2026-12-11 (S1): the add-ons are asked one at a time, slicing yes by default where it fits, the
    full OrcaSlicer no by default; then one screen says what is installed and what is fetched, before any change."""
    s = (USB / "install-linux.sh").read_text()
    one = s[s.index('step "Add-on 1 of 3: automatic slicing"'):s.index('step "Add-on 2 of 3: the full OrcaSlicer')]
    assert 'if [ "$SL_DEF" = yes ]; then yesno y; else yesno n; fi' in one
    two = s[s.index('step "Add-on 2 of 3: the full OrcaSlicer'):s.index('step "Ready to install"')]
    assert "yesno n\n      ORCA=$ANSWER" in two
    ready = s[s.index('step "Ready to install"'):s.index("  # --- printfarm's own files from its release")]
    assert "From the internet:" in ready and "Nothing is fetched from the internet." in ready
    assert "Press Enter to install, or type n and press Enter to stop" in ready
    assert "CHANGED=yes" not in s[s.index("# --- 1b."):s.index("  # --- printfarm's own files from its release")]


def _first_choice(**env):
    """The installer's first choice on its own, with no keyboard: prints TARGET, MODE and NOANSWER."""
    s = (USB / "install-linux.sh").read_text()
    part = s[s.index("# --- the first choice"):s.index('if [ "$TARGET" = stick ]; then')]
    pre = "".join(f"{k}='{v}'\n" for k, v in {"TARGET": "", "MODE": "install", "ADD": "", "YES": "", "HAVE_TTY": "no",
                                                **env}.items())
    r = subprocess.run(["sh", "-c", pre + part + 'echo "$TARGET $MODE ${NOANSWER:-}"'], capture_output=True, text=True,
                       env={"PATH": "/usr/bin:/bin"})
    return r.stdout.strip()


def test_yes_alone_installs_and_no_answer_stays_a_look_after_sudo():
    """Kvalitet M1: --yes alone (or PRINTFARM_INSTALL_YES=1) is an answer: install on this machine. L1: a run with
    no answer stays --check after sudo, which does not pass NOANSWER on."""
    assert _first_choice() == "machine check yes"
    assert _first_choice(YES="1") == "machine install"
    s = (USB / "install-linux.sh").read_text()
    assert 'exec sudo sh "$SELF" ${NOANSWER:+--check} --this-machine "$@"' in s
    assert "sudo sh $(basename \"$SELF\") --this-machine --yes" in s


def test_a_release_without_its_signature_is_not_installed():
    """Kvalitet L2: the installer fetches only its own release, which is always signed: no .sig stops it."""
    s = (USB / "install-linux.sh").read_text()
    fetch = s[s.index('step "Fetching printfarm $TAG from its release page"'):s.index('TGZ=$(awk', s.index('step "Fetching printfarm $TAG'))]
    assert "Could not fetch SHA256SUMS.sig from $RELEASE" in fetch and "fail" in fetch
    assert "The release has no SHA256SUMS.sig" not in s


def test_a_run_with_no_keyboard_and_no_answer_only_looks(tmp_path):
    """S1: with no keyboard and no answer the installer changes and fetches nothing: it looks at the machine."""
    s = (USB / "install-linux.sh").read_text()
    first = s[s.index("# --- the first choice"):s.index('if [ "$TARGET" = stick ]; then')]
    assert "TARGET=machine\n    MODE=check\n    NOANSWER=yes" in first
    assert '[ "${NOANSWER:-}" = yes ] && MODE=check' in s


def test_the_stick_makers_help_names_the_add_ons_without_questions():
    sh = (USB / "printfarm-stick.sh").read_text()
    assert "The add-ons without questions: --with slicer,orca,camera and --without slicer,orca,camera" in sh
    ps = (USB / "printfarm-stick.ps1").read_text()
    assert "'The add-ons without questions: -Slicer yes or no, -Orca yes or no, -Camera yes or no.'," in ps


def _run_move(tmp_path, *, prepare="", bins=None, shell="sh", stdout=subprocess.PIPE, env=None):
    """The installer's own move, from the check of the data to the proof of the same counts, with stand-ins for
    systemd, Docker and the installed printfarm. Returns the run and what systemctl was asked to do."""
    s = (USB / "install-linux.sh").read_text()
    says = s[s.index("CHANGED=no\nstep()"):s.index("\n}\n", s.index("\nfail() {")) + 3]
    helpers = s[s.index("APP_UID=10001"):s.index("\n}\n", s.index("app_file()")) + 3]
    move = s[s.index("  # --- the move: everything in Docker is in place"):s.index('  step "Starting printfarm"')]
    calls = tmp_path / "systemctl.log"
    backup = tmp_path / "old" / "printfarm-backup.zip"
    for d in ("old", "stick", "tmp", "docker/data"):
        (tmp_path / d).mkdir(parents=True)
    backup.write_text("zip")
    (tmp_path / "old" / "secret.key").write_text("key")
    _fake_bins(tmp_path, {
        # is-active says no, so the move does not wait for a start in progress; is-enabled says yes
        "systemctl": f'echo "$*" >> "{calls}"\n[ "$1" != is-active ]\n',
        "printfarm": f'case "$1" in\n  backup) echo "Backup: {backup}" ;;\n  backup-scan) printf "%s\\t1\\n" "{backup}" ;;\nesac\n',
        "docker": 'case "$*" in *SCHEMA*) echo 9 ;; *sqlite3*) echo "3 12" ;; esac\n',
        "chown": "exit 0\n",
        **(bins or {}),
    })
    script = (f'set -u\nexport MAIN=$$\nLOG=log LOGCOPY=copy MOVE=yes TAG=1.0.21 OLDVER=1.0.20 OPORT=8000 HAVE_TTY=no BEFORE="3 12 9"\n'
              f'DDIR="{tmp_path}/docker" HERE="{tmp_path}/stick" DTMP="{tmp_path}/tmp" ODB=db OKEY="{tmp_path}/old/secret.key"\n'
              + says + helpers
              + "old_health() { echo '{\"status\": \"ok\"}'; }\ncounts() { echo '3 12 9'; }\n"
              + prepare + "\n" + move + 'echo "MOVED"\n')
    r = subprocess.run([shell, "-c", script], stdout=stdout, stderr=subprocess.PIPE, text=True, timeout=60,
                       env=dict(os.environ, PATH=f"{tmp_path / 'bin'}:{os.environ['PATH']}", **(env or {})))
    return r, calls.read_text().splitlines()


def test_a_move_that_goes_well_leaves_the_old_printfarm_stopped(tmp_path):
    r, calls = _run_move(tmp_path, bins={"du": "exit 1\n"})  # the size in the message is never a reason to stop
    assert r.returncode == 0 and "MOVED" in r.stdout, r.stdout + r.stderr
    assert (tmp_path / "docker/data/backups/printfarm-backup.zip").is_file()
    assert "stop printfarm" in calls and "start printfarm" not in calls


@pytest.mark.parametrize("prepare,bins,reason", [
    ('rmdir "$DDIR/data" && : > "$DDIR/data"', {}, "Could not make the folder"),
    ('ln -s /nowhere "$DDIR/data/backups"', {}, "is a link, not a folder"),
    ("", {"mktemp": "exit 1\n"}, "Could not make a temporary file."),
])
def test_a_move_that_fails_after_the_stop_starts_the_old_printfarm_again(tmp_path, prepare, bins, reason):
    """2026-12-12: the folder for the backup is made after the old service is stopped. When it could not be made, the
    installer ended there, and the farm stayed stopped."""
    r, calls = _run_move(tmp_path, prepare=prepare, bins=bins)
    assert r.returncode == 1 and "MOVED" not in r.stdout, r.stdout + r.stderr
    stop = calls.index("stop printfarm")
    assert "enable printfarm" in calls[stop:] and "start printfarm" in calls[stop:], calls
    assert "enable --now printfarm-updater.path" in calls[stop:]
    assert r.stdout.count("*** STOP:") == 1 and r.stdout.count(reason) == 1, r.stdout
    assert "printfarm 1.0.20 is running again" in r.stdout


SHELLS = [s for s in ("sh", "dash") if shutil.which(s)]


@pytest.mark.parametrize("shell", SHELLS)
@pytest.mark.parametrize("sig", ["HUP", "INT", "TERM"])
def test_a_move_that_is_stopped_starts_the_old_printfarm_again(tmp_path, sig, shell):
    """Kvalitet M1 (2026-12-16): Ctrl-C, a lost SSH session or a kill after the stop left the farm stopped. The signal
    comes again on the way back, and changes nothing."""
    bins = {"chown": f'kill -{sig} "$MAIN"\n',
            "docker": f'case "$*" in *SCHEMA*) echo 9 ;; *sqlite3*) echo "3 12" ;; *down*) kill -{sig} "$MAIN" ;; esac\n'}
    r, calls = _run_move(tmp_path, bins=bins, shell=shell)
    assert r.returncode == 1 and "MOVED" not in r.stdout, r.stdout + r.stderr
    after = calls[calls.index("stop printfarm"):]
    assert "enable printfarm" in after and "start printfarm" in after and "enable --now printfarm-updater.path" in after
    assert r.stdout.count("*** STOP: The installer was stopped") == 1 and "is running again" in r.stdout
    assert not (tmp_path / "docker/.moving").exists()


@pytest.mark.parametrize("shell", SHELLS)
def test_a_stopped_move_goes_back_when_nobody_reads_its_output(tmp_path, shell):
    """Ctrl-C can end the program that shows the messages too."""
    rd, wr = os.pipe()
    reader = subprocess.Popen(["cat"], stdin=rd, stdout=subprocess.DEVNULL)
    os.close(rd)
    try:
        r, calls = _run_move(tmp_path, bins={"chown": 'kill -9 "$READER"\nsleep 0.2\nkill -INT "$MAIN"\n'}, shell=shell,
                             stdout=wr, env={"READER": str(reader.pid)})
    finally:
        os.close(wr)
        reader.kill()
        reader.wait()
    after = calls[calls.index("stop printfarm"):]
    assert r.returncode == 1 and "enable printfarm" in after and "start printfarm" in after, r.stderr


def test_a_second_move_remembers_what_the_first_one_turned_off(tmp_path):
    """After kill -9 or a power cut both are turned off already; they are turned on again all the same."""
    calls = tmp_path / "systemctl.log"
    bins = {"mktemp": "exit 1\n", "systemctl": f'echo "$*" >> "{calls}"\ncase "$1" in is-*) exit 1 ;; esac\n'}
    r, calls = _run_move(tmp_path, bins=bins, prepare='printf "printfarm=yes\\nupdater=yes\\n" > "$DDIR/.moving"')
    assert r.returncode == 1 and "enable printfarm" in calls and "enable --now printfarm-updater.path" in calls


@pytest.mark.parametrize("shell", SHELLS)
def test_ctrl_c_waits_for_the_installer_and_keeps_its_messages(tmp_path, shell):
    """The outer run starts the installer again with its output through tee. All three get Ctrl-C."""
    s = (USB / "install-linux.sh").read_text()
    outer = s[s.index('if [ -z "${PRINTFARM_INSTALL_CHILD:-}" ]; then'):]
    outer = outer[:outer.index("\nfi\n") + 4]
    me = tmp_path / "printfarm-install-linux.sh"
    me.write_text(f'SELF="{me}" LOG="{tmp_path}/log"\n{outer}'
                  "trap 'sleep 0.5; echo went back; exit 1' INT HUP\necho ready\nsleep 30\n")
    p = subprocess.Popen([shell, str(me)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, start_new_session=True)
    assert p.stdout.readline() == "ready\n"
    time.sleep(0.5)  # until its sleep has started: a signal in between the two is lost
    os.killpg(p.pid, signal.SIGINT)
    out = p.communicate(timeout=20)[0]
    assert "went back" in out and p.returncode == 1
    assert "went back" in (tmp_path / "log").read_text()


@pytest.mark.parametrize("shell", SHELLS)
def test_a_signal_when_the_move_is_done_does_not_lose_the_mark_of_it(tmp_path, shell):
    """Kvalitet L5 (2026-12-16): with neither .moving nor .installed, the next run offered the move again."""
    s = (USB / "install-linux.sh").read_text()
    end = s[s.index('  note "printfarm answers."\n'):]
    end = end[:end.index("  if ( cd ")]
    (tmp_path / ".moving").write_text("printfarm=yes\n")
    _fake_bins(tmp_path, {n: f'kill -HUP "$MAIN"\nexec /bin/{n} "$@"\n' for n in ("date", "rm")})
    r = subprocess.run([shell, "-c", f'export MAIN=$$ DDIR="{tmp_path}"\nnote() {{ :; }}\n{end}echo DONE\n'],
                       capture_output=True, text=True, env=dict(os.environ, PATH=f"{tmp_path / 'bin'}:{os.environ['PATH']}"))
    assert "DONE" in r.stdout and (tmp_path / ".installed").read_text().strip() and not (tmp_path / ".moving").exists()
