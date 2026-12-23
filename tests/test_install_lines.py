"""The one-line installations (README, docs/operations/install-*.md): the lines are the same everywhere they are
shown, they point at files that exist, and the Docker installer does what its page says against a stand-in for
Docker."""
from __future__ import annotations

import http.server
import os
import re
import stat
import subprocess
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OPS = ROOT / "docs" / "operations"
RAW = "https://raw.githubusercontent.com/graabror/printfarm/main/"
LATEST = "https://github.com/graabror/printfarm/releases/latest/download/"


def commands(path: Path) -> list:
    """The lines in the bash and powershell code blocks of a document."""
    text = path.read_text(encoding="utf-8")
    out = []
    for block in re.findall(r"```(?:bash|powershell)\n(.*?)```", text, flags=re.S):
        out += [line.strip() for line in block.splitlines() if line.strip()]
    return out


def test_the_readme_shows_the_same_lines_as_the_install_pages():
    readme = commands(ROOT / "README.md")
    for page, wanted in (("install-linux.md", "wget -O printfarm-install-linux.sh"),
                         ("install-docker.md", "install-docker.sh | sh"),
                         ("install-docker.md", "install-docker.ps1 | iex"),
                         ("install-usb.md", "sudo sh /media/*/*/printfarm-install-linux.sh")):
        in_readme = [c for c in readme if wanted in c]
        assert len(in_readme) == 1, (wanted, in_readme)
        assert in_readme[0] in commands(OPS / page), f"{page} does not show the README's line: {in_readme[0]}"


def test_every_address_in_an_install_line_points_at_a_file_we_ship():
    release_files = {"printfarm-install-linux.sh", "printfarm-installer.sh", "printfarm-deb-installer.sh", "Printfarm-guide.pdf", "printfarm-stick.sh", "printfarm-stick.ps1",
                     "printfarm-stick-mac.zip", "printfarm-stick-windows.zip"}  # packaging/usb/build.py, fixed names
    for doc in (ROOT / "README.md", OPS / "install-linux.md", OPS / "install-docker.md", OPS / "install-usb.md"):
        text = doc.read_text(encoding="utf-8")
        for path in re.findall(re.escape(RAW) + r"([\w./-]+)", text):
            assert (ROOT / path).is_file(), f"{doc.name}: {path} is not in the repository"
        for name in re.findall(re.escape(LATEST) + r"([\w.-]+)", text):
            assert name in release_files, f"{doc.name}: {name} is not a fixed file name in a release"


def test_the_usb_line_is_the_one_in_the_printed_guide():
    guide = (ROOT / "packaging" / "usb" / "guide.html").read_text(encoding="utf-8")
    assert "sudo sh /media/*/*/printfarm-install-linux.sh" in guide


def docker_save_tar(path: Path, *configs: str) -> Path:
    """What "docker save" writes, as far as the slicer check reads it: manifest.json naming each image's config, in the
    OCI layout Docker 25 and later write (blobs/sha256/<hex>) or the older one (<hex>.json)."""
    import io
    import json as _json
    import tarfile
    with tarfile.open(path, "w") as t:
        t.addfile(tarfile.TarInfo("blobs/sha256/"), None)
        body = _json.dumps([{"Config": c, "RepoTags": ["x:1"], "Layers": []} for c in configs]).encode()
        info = tarfile.TarInfo("manifest.json")
        info.size = len(body)
        t.addfile(info, io.BytesIO(body))
    return path


INDEX_ID = "sha256:" + "6" * 64  # what the containerd image store calls a pulled image: its index


def _fake(bin_dir: Path, name: str, body: str) -> None:
    p = bin_dir / name
    p.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    p.chmod(p.stat().st_mode | stat.S_IXUSR)


def _run_installer(tmp_path: Path, port: int, extra_env: dict, args=(), start=False):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    log = tmp_path / "docker.log"
    # docker: logs each call, and whether the administrator's password reached it; "info" fails without sudo when
    # FAKE_NEED_SUDO is set; "has-admin" answers FAKE_HAS_ADMIN (no administrator by default).
    _fake(bin_dir, "docker", f'echo "$* ${{PRINTFARM_ADMIN_PASSWORD:+[pw]}}" >> "{log}"\n'
                             'case "$*" in "compose version --short") echo "${FAKE_COMPOSE:-v2.27.0}" ;;\n'
                             '  info) if [ -n "${FAKE_NEED_SUDO:-}" ] && [ -z "${FAKE_SUDO:-}" ]; then exit 1; fi ;;\n'
                             '  *has-admin*) exit "${FAKE_HAS_ADMIN:-1}" ;;\n'
                             '  load*) echo "Loaded image: x" ;;\n'
                             '  "info --format {{.MemTotal}}") echo "${FAKE_MEM:-8000000000}" ;;\n'
                             '  "info --format {{.OperatingSystem}}") echo "${FAKE_OS:-Ubuntu 24.04 LTS}" ;;\n'
                             '  "info --format"*) echo "${FAKE_ARCH:-aarch64}" ;;\n'
                             # the room where Docker keeps its images, read with df in printfarm's image (FAKE_DF, in KB)
                             '  *"--entrypoint df"*) [ -z "${FAKE_DF:-}" ] || printf "Filesystem 1024-blocks Used Available Capacity Mounted on\\noverlay 1 1 %s 1%% /\\n" "$FAKE_DF" ;;\n'
                             # the camera add-on: unpacked with the Python in printfarm's image, then run once
                             '  run*python3*) cat > /dev/null; case "$*" in *" bin/ffmpeg") printf "ffmpeg program" ;;'
                             ' *) printf "licence text" ;; esac ;;\n'
                             '  run*-version*) exit "${FAKE_FF_FAIL:-0}" ;;\n'
                             '  "image inspect"*) [ -f "${FAKE_IMAGE:-/nonexistent}" ] && cat "$FAKE_IMAGE" && exit 0; exit 1 ;;\n'
                             # the containerd image store: "docker save" is how the config is read (FAKE_PULL_SAVE)
                             '  save*) [ -f "$FAKE_IMAGE.save" ] && cat "$FAKE_IMAGE.save" && exit 0; exit 1 ;;\n'
                             '  "image rm"*) rm -f "$FAKE_IMAGE" "$FAKE_IMAGE.save" ;;\n'
                             '  "compose --profile slicer pull slicer") echo "$FAKE_PULL_ID" > "$FAKE_IMAGE"\n'
                             '    [ -z "${FAKE_PULL_SAVE:-}" ] || cp "$FAKE_PULL_SAVE" "$FAKE_IMAGE.save" ;;\n'
                             '  "compose pull printfarm") [ -z "${FAKE_PULL_HANG:-}" ] || { : > "$FAKE_PULL_HANG"; sleep 60; }\n'
                             '    exit "${FAKE_PULL_FAIL:-0}" ;;\n'
                             '  "ps -a"*) [ -z "${FAKE_ELSEWHERE:-}" ] || echo "$FAKE_ELSEWHERE" ;; esac\n')
    # sudo: drops the environment as the real one does, except what --preserve-env names; runs docker, logs the rest
    _fake(bin_dir, "sudo", f'echo "sudo $*" >> "{log}"\n'
                           'keep=; case "$1" in --preserve-env=*) keep=${1#--preserve-env=}; shift ;; esac\n'
                           '[ "$keep" = PRINTFARM_ADMIN_PASSWORD ] || unset PRINTFARM_ADMIN_PASSWORD\n'
                           '[ "$1" = docker ] && FAKE_SUDO=1 exec "$@"\nexit 0\n')
    if extra_env.get("FAKE_LINUX"):
        _fake(bin_dir, "uname", '[ "$1" = -s ] && echo Linux || /usr/bin/uname "$@"\n')
        _fake(bin_dir, "stat", 'echo 10001\n')
    else:  # a Mac with Docker Desktop, also when the tests run on Linux (the public CI)
        _fake(bin_dir, "uname", '[ "$1" = -s ] && echo Darwin || /usr/bin/uname "$@"\n')
    # The update helper's LaunchAgent: never the real launchd of the machine the tests run on
    lclog = tmp_path / "launchctl.log"
    _fake(bin_dir, "launchctl", f'echo "launchctl $*" >> "{lclog}"\n')
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "HOME": str(tmp_path / "home"),
           "PRINTFARM_INSTALL_SOURCE": (ROOT / "packaging" / "docker").as_uri(),
           "PRINTFARM_ADDONS": "none",  # a test never fetches ffmpeg or OrcaSlicer from the internet
           "PRINTFARM_HOST_PORT": str(port), **extra_env}
    env = {k: v for k, v in env.items() if v is not None}  # None in extra_env: not set at all
    (tmp_path / "home").mkdir(exist_ok=True)
    script = (ROOT / "packaging" / "docker" / "install-docker.sh").read_text(encoding="utf-8")
    if start:  # running, in a process group of its own, as a terminal would start it (for Ctrl-C)
        p = subprocess.Popen(["sh", "-s", "--", *args], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.PIPE, env=env, text=True, start_new_session=True)
        p.stdin.write(script)
        p.stdin.close()
        return p
    return subprocess.run(["sh", "-s", "--", *args], input=script, env=env, capture_output=True, text=True, timeout=180)


class _Health(http.server.BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"status":"ok"}')

    def log_message(self, *a):
        pass


def test_the_docker_installer_sets_up_the_folder_and_starts_printfarm(tmp_path):
    """Run the way the page says, piped into sh, with a stand-in for docker and something that answers /healthz."""
    srv = http.server.HTTPServer(("127.0.0.1", 0), _Health)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        port = srv.server_address[1]
        r = _run_installer(tmp_path, port, {})
        assert r.returncode == 0, r.stdout + r.stderr
        folder = tmp_path / "home" / "printfarm"
        ghcr = (ROOT / "packaging" / "docker" / "compose.ghcr.yaml").read_text(encoding="utf-8")
        assert (folder / "compose.yaml").read_text(encoding="utf-8") == ghcr
        assert (folder / "printfarm.env").is_file() and (folder / "data").is_dir()
        assert (folder / ".env").read_text(encoding="utf-8") == f"PRINTFARM_HOST_PORT={port}\n"
        calls = (tmp_path / "docker.log").read_text(encoding="utf-8")
        assert "compose pull printfarm" in calls and "compose up -d printfarm" in calls
        assert f"http://localhost:{port}" in r.stdout and "printfarm is running" in r.stdout

        # A second run is an update: the files that are there are kept as they are.
        (folder / "compose.yaml").write_text(ghcr + "# mine\n", encoding="utf-8")
        r = _run_installer(tmp_path, port, {})
        assert r.returncode == 0, r.stdout + r.stderr
        assert (folder / "compose.yaml").read_text(encoding="utf-8").endswith("# mine\n")
        assert "left as it is" in r.stdout
        assert "IPv4 only" not in r.stdout  # the line as shipped now: nothing to change

        # An update of a compose.yaml from before 1.0.16: the port line as it was shipped becomes IPv4 only, the
        # rest stays (security review 2026-12-10, M3).
        old = ghcr.replace('"0.0.0.0:${PRINTFARM_HOST_PORT:-8000}:8000"', '"${PRINTFARM_HOST_PORT:-8000}:8000"')
        assert old != ghcr
        (folder / "compose.yaml").write_text(old + "# mine\n", encoding="utf-8")
        r = _run_installer(tmp_path, port, {})
        assert r.returncode == 0, r.stdout + r.stderr
        assert (folder / "compose.yaml").read_text(encoding="utf-8") == ghcr + "# mine\n"
        assert "IPv4 only (0.0.0.0)" in r.stdout

        # A port line someone changed is never touched.
        mine = ghcr.replace('"0.0.0.0:${PRINTFARM_HOST_PORT:-8000}:8000"', '"192.168.1.50:8000:8000"')
        (folder / "compose.yaml").write_text(mine, encoding="utf-8")
        r = _run_installer(tmp_path, port, {})
        assert r.returncode == 0, r.stdout + r.stderr
        assert (folder / "compose.yaml").read_text(encoding="utf-8") == mine
        assert "IPv4 only (0.0.0.0)" not in r.stdout
    finally:
        srv.shutdown()


def test_the_docker_installer_asks_who_must_log_in_like_the_linux_installer(tmp_path):
    """L5 of the install review (the operator approved it): a new install asks the same question with the same
    default. Piped with no terminal it takes the default (the local network, straight in; operator 2026-12-18) and says so; with the choices given in
    the environment it makes the administrator in the container. A second run asks nothing."""
    srv = http.server.HTTPServer(("127.0.0.1", 0), _Health)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        port = srv.server_address[1]
        r = _run_installer(tmp_path, port, {"FAKE_LINUX": "1"})
        assert r.returncode == 0, r.stdout + r.stderr
        env = (tmp_path / "home" / "printfarm" / "printfarm.env").read_text(encoding="utf-8")
        assert re.findall(r"^PRINTFARM_REQUIRE_LOGIN=.*$", env, re.M) == ["PRINTFARM_REQUIRE_LOGIN=off"]
        assert "Cannot ask (no keyboard). Using: No login on the local network." in r.stdout
        assert "No administrator was made. Settings for the whole farm need one:" in r.stdout
        assert "compose exec printfarm printfarm create-admin" in r.stdout
        (tmp_path / "docker.log").unlink()
        r = _run_installer(tmp_path, port, {"FAKE_LINUX": "1"})  # an update: printfarm.env is there, nothing is asked
        assert r.returncode == 0 and "Who must log in" not in r.stdout
        assert "create-admin" not in (tmp_path / "docker.log").read_text(encoding="utf-8")

        other = tmp_path / "other"
        other.mkdir()
        r = _run_installer(other, port, {"PRINTFARM_INSTALL_LOGIN": "all", "PRINTFARM_INSTALL_ADMIN": "kari",
                                         "PRINTFARM_ADMIN_PASSWORD": "a-long-test-password"})
        assert r.returncode == 0, r.stdout + r.stderr
        env = (other / "home" / "printfarm" / "printfarm.env").read_text(encoding="utf-8")
        assert re.findall(r"^PRINTFARM_REQUIRE_LOGIN=.*$", env, re.M) == ["PRINTFARM_REQUIRE_LOGIN=all"]
        calls = (other / "docker.log").read_text(encoding="utf-8")
        assert "compose exec -T -e PRINTFARM_ADMIN_PASSWORD printfarm printfarm create-admin --username kari" in calls
        assert "Administrator: kari" in r.stdout and "Chosen: Login required. Each user's role controls access." in r.stdout
        # Docker Desktop (a Mac): Login required by default (operator 2026-12-18); the first administrator is made
        # in the setup by whoever comes first, with no code, as on every new farm
        mac = tmp_path / "mac"
        mac.mkdir()
        r = _run_installer(mac, port, {})
        assert r.returncode == 0, r.stdout + r.stderr
        env = (mac / "home" / "printfarm" / "printfarm.env").read_text(encoding="utf-8")
        assert re.findall(r"^PRINTFARM_REQUIRE_LOGIN=.*$", env, re.M) == ["PRINTFARM_REQUIRE_LOGIN=all"]
        assert "PRINTFARM_FIRST_ADMIN" not in env and "setup-code" not in (mac / "docker.log").read_text()
        assert "Cannot ask (no keyboard). Using: Login required on the local network." in r.stdout
        assert "On the local network: Login required. Outside: Blocked." in r.stdout
        (tmp_path / "bad").mkdir()
        r = _run_installer(tmp_path / "bad", port, {"PRINTFARM_INSTALL_LOGIN": "maybe"})
        assert r.returncode != 0 and "must be off, remote or all" in r.stderr
    finally:
        srv.shutdown()


def test_an_unfinished_first_run_is_finished_on_the_next_and_sudo_keeps_the_password(tmp_path):
    """Kvalitet L1: a first run that stopped after printfarm.env was written left no administrator; the next run
    asks the app (printfarm has-admin) and makes one, with the login line. L2: with "sudo docker" the password still
    reaches docker (--preserve-env)."""
    srv = http.server.HTTPServer(("127.0.0.1", 0), _Health)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        port = srv.server_address[1]
        folder = tmp_path / "home" / "printfarm"
        folder.mkdir(parents=True)
        (folder / "compose.yaml").write_text((ROOT / "packaging" / "docker" / "compose.ghcr.yaml").read_text())
        env_text = (ROOT / "packaging" / "docker" / "printfarm.env").read_text()
        (folder / "printfarm.env").write_text(env_text.replace("PRINTFARM_REQUIRE_LOGIN=off", "PRINTFARM_REQUIRE_LOGIN=all"))
        pw = {"PRINTFARM_INSTALL_ADMIN": "kari", "PRINTFARM_ADMIN_PASSWORD": "a-long-test-password"}
        r = _run_installer(tmp_path, port, {**pw, "FAKE_HAS_ADMIN": "1", "FAKE_NEED_SUDO": "1", "FAKE_LINUX": "1"})
        assert r.returncode == 0, r.stdout + r.stderr
        calls = (tmp_path / "docker.log").read_text()
        assert "Who must log in" not in r.stdout  # printfarm.env is there: the choice is kept
        assert "sudo --preserve-env=PRINTFARM_ADMIN_PASSWORD docker compose exec -T -e PRINTFARM_ADMIN_PASSWORD" in calls
        assert "compose exec -T -e PRINTFARM_ADMIN_PASSWORD printfarm printfarm create-admin --username kari [pw]" in calls
        assert "On the local network: Login required. Outside: Blocked." in r.stdout and "Administrator: kari" in r.stdout
        assert "--preserve-env" not in r.stdout  # what a person is told to type is "sudo docker"

        (tmp_path / "docker.log").unlink()
        r = _run_installer(tmp_path, port, {**pw, "FAKE_HAS_ADMIN": "0"})  # there is one now: nothing is made
        assert r.returncode == 0 and "create-admin" not in (tmp_path / "docker.log").read_text()
        assert "On the local network: Login required. Outside: Blocked." in r.stdout and "no administrator" not in r.stdout.lower()
    finally:
        srv.shutdown()


def test_the_cli_says_whether_there_is_an_administrator(tmp_path, monkeypatch, capsys):
    from app import cli
    monkeypatch.setenv("PRINTFARM_DATA_DIR", str(tmp_path))
    assert cli.main(["has-admin"]) == 1 and capsys.readouterr().out.strip() == "no"
    monkeypatch.setenv("PRINTFARM_ADMIN_PASSWORD", "a-long-test-password")
    assert cli.main(["create-admin", "--username", "kari"]) == 0
    capsys.readouterr()
    assert cli.main(["has-admin"]) == 0 and capsys.readouterr().out.strip() == "yes"


def test_the_docker_installer_stops_on_an_old_compose_before_it_changes_anything(tmp_path):
    r = _run_installer(tmp_path, 8000, {"FAKE_COMPOSE": "2.20.3"})
    assert r.returncode != 0 and "too old" in r.stderr
    assert not (tmp_path / "home" / "printfarm").exists()


def test_the_docker_installer_never_takes_over_another_installation(tmp_path):
    """A folder with printfarm installed from files, or a printfarm that Docker runs from another folder."""
    folder = tmp_path / "home" / "printfarm"
    folder.mkdir(parents=True)
    (folder / "compose.yaml").write_text("services:\n  printfarm:\n    image: printfarm:1.0.1\n", encoding="utf-8")
    r = _run_installer(tmp_path, 8000, {})
    assert r.returncode != 0 and "installed from files" in r.stderr
    calls = (tmp_path / "docker.log").read_text(encoding="utf-8")
    assert "pull" not in calls and "up -d" not in calls

    # The real compose.yaml of an install from files names the slicer on ghcr.io too; it must still be refused
    # (quality review of the install methods, M1).
    real = (ROOT / "packaging" / "docker" / "compose.yaml").read_text(encoding="utf-8").replace("@TAG@", "1.0.12")
    assert "ghcr.io/graabror/printfarm-slicer" in real
    (folder / "compose.yaml").write_text(real, encoding="utf-8")
    (tmp_path / "docker.log").unlink(missing_ok=True)
    r = _run_installer(tmp_path, 8000, {})
    assert r.returncode != 0 and "installed from files" in r.stderr
    calls = (tmp_path / "docker.log").read_text(encoding="utf-8") if (tmp_path / "docker.log").exists() else ""
    assert "pull" not in calls and "up -d" not in calls
    ps = (ROOT / "packaging" / "docker" / "install-docker.ps1").read_text(encoding="utf-8")
    assert "-Pattern '^\\s*image:\\s*\"?ghcr\\.io/graabror/printfarm:'" in ps

    (folder / "compose.yaml").unlink()
    (tmp_path / "docker.log").unlink(missing_ok=True)
    r = _run_installer(tmp_path, 8000, {"FAKE_ELSEWHERE": "/srv/other"})
    assert r.returncode != 0 and "another folder: /srv/other" in r.stderr
    calls = (tmp_path / "docker.log").read_text(encoding="utf-8")
    assert "pull" not in calls and "up -d" not in calls


def test_the_two_docker_installers_fetch_the_same_files_and_say_the_same():
    sh = (ROOT / "packaging" / "docker" / "install-docker.sh").read_text(encoding="utf-8")
    ps = (ROOT / "packaging" / "docker" / "install-docker.ps1").read_text(encoding="utf-8")
    for text in ("compose.ghcr.yaml", "printfarm.env", "compose pull printfarm", "compose up -d printfarm", "/healthz",
                 "PRINTFARM_HOST_PORT", "PRINTFARM_TAG", "PRINTFARM_DIR", "PRINTFARM_INSTALL_SOURCE",
                 "printfarm is running", "is too old. printfarm needs 2.24 or newer.",
                 "installed from files", "from another folder", "Who must log in to printfarm?",
                 "or press Enter for", "Access from outside the local network: Off.",
                 "Cannot ask (no keyboard). Using: Login required on the local network.",
                 "Anyone who can open the address can do this until an account exists.",
                 "Recommended with Docker Desktop, where even a device", "PRINTFARM_INSTALL_FROM", "is missing or damaged.",
                 "docker load", "ghcr.io/graabror/printfarm:", "Installing from the USB stick", "SLICER_IMAGE_ID_",
                 "compose.addons.yaml", "compose.override.yaml", "PRINTFARM_ORCA_GATE_KEY=", "PRINTFARM_ORCA_GATE_PORT=8443",
                 "PRINTFARM_ORCA_EXCHANGE=/exchange", "orcaslicer-", "ffmpeg.lock", "/opt/printfarm/python/bin/python3",
                 "-hide_banner -version", "the full OrcaSlicer needs about", "Settings > Resources > Memory",
                 "Pictures from X1, H2 and P2S cameras now work.", "is your own, so it was left as it is.",
                 "1) No login. Every device treated as local has full administrator access.",
                 "PRINTFARM_INSTALL_LOGIN", "PRINTFARM_INSTALL_ADMIN", "PRINTFARM_ADMIN_PASSWORD",
                 "printfarm create-admin --username", "PRINTFARM_REQUIRE_LOGIN",
                 "compose.yaml: the port is now published on IPv4 only (0.0.0.0), as since 1.0.16."):
        assert text in sh and text in ps, text
    ghcr = (ROOT / "packaging" / "docker" / "compose.ghcr.yaml").read_text(encoding="utf-8")
    assert '"0.0.0.0:${PRINTFARM_HOST_PORT:-8000}:8000"' in ghcr


def test_every_if_it_stops_table_has_the_fallbacks():
    """M2, L1, L4 of the install review: Debian without sudo (su -c), the copy to the home folder, and a headless
    line that finds the stick instead of /dev/sda1. N2: how to open Terminal on Debian."""
    usb = (ROOT / "docs" / "operations" / "install-usb.md").read_text(encoding="utf-8")
    linux = (ROOT / "docs" / "operations" / "install-linux.md").read_text(encoding="utf-8")
    guide = (ROOT / "packaging" / "usb" / "guide.html").read_text(encoding="utf-8")
    for page in (usb, linux, guide):
        assert 'su -c "sh ' in page and "sudoers" in page and "On Debian" in page.replace("<b>Debian:</b>", "On Debian")
    for page in (usb, guide):
        assert "cp /media/*/*/printfarm-install-linux.sh ~ &" in page and "lsblk" in page and "/dev/sda1" not in page
        assert "More than one installer was found" in page
    assert "46 MB" not in usb + linux



def test_the_readme_has_two_ways_by_whether_the_machine_is_online():
    """The operator's answer (2026-12-09, final): two ways, online and with a USB stick; slicing needs Docker."""
    text = (ROOT / "README.md").read_text(encoding="utf-8")
    install = text[text.index("## Install"):text.index("### Afterwards")]
    assert [h for h in re.findall(r"^### (.+)$", install, re.M)] == ["1. The printfarm machine has internet", "2. The printfarm machine has no internet: use a USB stick"]
    assert "automatic slicing needs Docker, also without a network" in install
    assert "printfarm-stick-mac.zip" in install and "printfarm-stick-windows.zip" in install
    assert "printfarm-docker-" not in install  # the by-hand Docker path is in docker.md



def test_the_printfarm_machine_decides_the_way():
    """The operator (2026-12-09): what decides the way is whether the printfarm machine, the computer that will run
    printfarm, has internet; not the computer one reads on or makes the stick on. One term, in the glossary."""
    assert "| printfarm machine, the machine |" in (ROOT / "docs" / "glossary.md").read_text() and "**host**" in (ROOT / "docs" / "glossary.md").read_text()
    sentence = "Choose by the printfarm machine, the computer that will run printfarm: does it have internet? Not the computer you read this on, or the one that makes the USB stick."
    for page in (ROOT / "README.md", OPS / "install-linux.md", OPS / "install-usb.md", OPS / "install-docker.md"):
        assert sentence in page.read_text(encoding="utf-8"), page.name
    guide = (ROOT / "packaging" / "usb" / "guide.html").read_text()
    assert "the printfarm machine, the computer that will run printfarm, not the computer you make the USB stick on" in " ".join(guide.split())
    assert "chosen by the printfarm machine" in (ROOT / "app" / "web" / "help" / "user-guide.md").read_text()
    for tool in ("printfarm-stick.sh", "printfarm-stick.ps1"):
        text = (ROOT / "packaging" / "usb" / tool).read_text()
        assert "Which computer will run printfarm?" in text and "The computer that gets the stick, not this one." in text



def test_add_slicing_to_the_one_line_docker_way(tmp_path):
    """Operator 2026-12-09 (the Add-ons page): the same Docker line with "-s -- --add slicing" takes over ~/printfarm
    without touching its data or settings, pulls the slicer and keeps it only if it is the image slicer.version pins,
    adds the key and the profile, restarts, and a second run changes nothing."""
    import json as _json
    pin = _json.loads((ROOT / "packaging" / "docker" / "slicer.version").read_text())["images"]["arm64"]
    folder = tmp_path / "home" / "printfarm"
    folder.mkdir(parents=True)
    (folder / "compose.yaml").write_text((ROOT / "packaging" / "docker" / "compose.ghcr.yaml").read_text())
    (folder / "printfarm.env").write_text("PRINTFARM_REQUIRE_LOGIN=all\n")
    (folder / ".env").write_text("PRINTFARM_HOST_PORT=8090\n")
    image = tmp_path / "image-id"
    env = {"FAKE_IMAGE": str(image), "FAKE_PULL_ID": pin}
    r = _run_installer(tmp_path, 8000, env, args=("--add", "slicing"))
    assert r.returncode == 0, r.stdout + r.stderr
    calls = (tmp_path / "docker.log").read_text()
    assert "compose --profile slicer pull slicer" in calls and "compose up -d" in calls and "compose pull printfarm" not in calls
    penv = (folder / "printfarm.env").read_text()
    assert penv.startswith("PRINTFARM_REQUIRE_LOGIN=all\n") and "PRINTFARM_SLICER_URL=http://slicer:8091" in penv
    assert (folder / ".env").read_text() == "PRINTFARM_HOST_PORT=8090\nCOMPOSE_PROFILES=slicer\n"
    assert (folder / "slicer-data").is_dir() and "Automatic slicing is added" in r.stdout
    (tmp_path / "docker.log").unlink()
    r = _run_installer(tmp_path, 8000, env, args=("--add", "slicing"))
    assert r.returncode == 0 and "added already" in r.stdout and "compose up" not in (tmp_path / "docker.log").read_text()

    # Not the pinned image: removed again, nothing else changed
    other = tmp_path / "other"
    f2 = other / "home" / "printfarm"
    f2.mkdir(parents=True)
    (f2 / "compose.yaml").write_text((ROOT / "packaging" / "docker" / "compose.ghcr.yaml").read_text())
    (f2 / "printfarm.env").write_text("X=1\n")
    r = _run_installer(other, 8000, {"FAKE_IMAGE": str(other / "img"), "FAKE_PULL_ID": "sha256:" + "9" * 64},
                       args=("--add", "slicing"))
    assert r.returncode != 0 and "The installer removed the download." in r.stderr and "image rm" in (other / "docker.log").read_text()
    assert (f2 / "printfarm.env").read_text() == "X=1\n" and not (f2 / ".env").exists()
    # Not installed here
    none = tmp_path / "none"
    none.mkdir()
    r = _run_installer(none, 8000, {}, args=("--add", "slicing"))
    assert r.returncode != 0 and "printfarm is not installed in" in r.stderr



def test_add_slicing_pins_by_the_tag_of_the_slicer_compose_names_never_main(tmp_path):
    """Kvalitet L1: slicer.version is read from the tag of the slicer the installation's compose.yaml names
    (updates never change that line), not from main. A tag without it says an update is needed, plainly, and names a
    PRINTFARM_TAG hold. L2: the address is added even when a key was set by hand. ghcr's printfarm.env gets mode 600."""
    import json as _json
    real = _json.loads((ROOT / "packaging" / "docker" / "slicer.version").read_text())
    repo = tmp_path / "raw"
    main = repo / "main" / "packaging" / "docker"
    main.mkdir(parents=True)
    for f in ("compose.ghcr.yaml", "printfarm.env", "install-docker.sh"):
        (main / f).write_text((ROOT / "packaging" / "docker" / f).read_text())
    (main / "slicer.version").write_text(_json.dumps({"version": "9.9.9", "images": {"arm64": "sha256:" + "9" * 64}}))
    tag = repo / f"v{real['version']}" / "packaging" / "docker"
    tag.mkdir(parents=True)
    (tag / "slicer.version").write_text(_json.dumps(real))
    home = tmp_path / "a"
    folder = home / "home" / "printfarm"
    folder.mkdir(parents=True)
    (folder / "compose.yaml").write_text((ROOT / "packaging" / "docker" / "compose.ghcr.yaml").read_text())
    (folder / "printfarm.env").write_text("PRINTFARM_SLICER_KEY=" + "k" * 64 + "\n#PRINTFARM_SLICER_URL=http://slicer:8091")
    env = {"PRINTFARM_INSTALL_SOURCE": (main).as_uri(), "FAKE_IMAGE": str(home / "img"), "FAKE_PULL_ID": real["images"]["arm64"]}
    r = _run_installer(home, 8000, env, args=("--add", "slicing"))
    assert r.returncode == 0, r.stdout + r.stderr
    penv = (folder / "printfarm.env").read_text()
    assert penv.count("PRINTFARM_SLICER_KEY=") == 1 and ("k" * 64) in penv  # the key set by hand is kept
    assert "\nPRINTFARM_SLICER_URL=http://slicer:8091\n" in penv and "#PRINTFARM_SLICER_URL" in penv
    assert oct((folder / "printfarm.env").stat().st_mode & 0o777) == "0o600"
    assert "restarts printfarm for about a minute" in r.stdout

    # A 1.0.13-or-later tag without slicer.version: said neutrally, no advice to change anything
    (tag / "slicer.version").unlink()
    c = tmp_path / "c"
    f3 = c / "home" / "printfarm"
    f3.mkdir(parents=True)
    (f3 / "compose.yaml").write_text((ROOT / "packaging" / "docker" / "compose.ghcr.yaml").read_text())
    (f3 / "printfarm.env").write_text("X=1\n")
    r = _run_installer(c, 8000, {**env, "FAKE_IMAGE": str(c / "img")}, args=("--add", "slicing"))
    assert r.returncode != 0 and "has no slicer.version" in r.stderr and "newer printfarm" not in r.stderr

    # A slicer from before 1.0.13 (no pin anywhere): say an update is needed, and the hold
    b = tmp_path / "b"
    f2 = b / "home" / "printfarm"
    f2.mkdir(parents=True)
    old = (ROOT / "packaging" / "docker" / "compose.ghcr.yaml").read_text().replace(f"printfarm-slicer:{real['version']}", "printfarm-slicer:1.0.12")
    (f2 / "compose.yaml").write_text(old)
    (f2 / "printfarm.env").write_text("X=1\n")
    (f2 / ".env").write_text("PRINTFARM_TAG=1.0.12\n")
    r = _run_installer(b, 8000, {**env, "FAKE_IMAGE": str(b / "img")}, args=("--add", "slicing"))
    assert r.returncode != 0 and "has no pinned image" in r.stderr and "needs a newer printfarm first" in r.stderr
    assert "holds printfarm at version 1.0.12 (PRINTFARM_TAG)" in r.stderr and "Nothing was changed." in r.stderr
    assert (f2 / "printfarm.env").read_text() == "X=1\n" and "pull" not in (b / "docker.log").read_text()



def test_the_ghcr_install_keeps_the_slicer_pin_beside_compose(tmp_path):
    """Kvalitet L1 (optional, done): a new install fetches slicer.version with compose.yaml, and --add slicing reads
    it first, with nothing more to fetch for the pin."""
    srv = http.server.HTTPServer(("127.0.0.1", 0), _Health)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        r = _run_installer(tmp_path, srv.server_address[1], {})
        assert r.returncode == 0, r.stdout + r.stderr
        folder = tmp_path / "home" / "printfarm"
        assert (folder / "slicer.version").read_text() == (ROOT / "packaging" / "docker" / "slicer.version").read_text()
        s = (ROOT / "packaging" / "docker" / "install-docker.sh").read_text()
        assert "The pin fetched with compose.yaml at install (since 1.0.13), kept beside it, is read first." in s
    finally:
        srv.shutdown()


def test_a_new_compose_replaces_a_stale_slicer_pin(tmp_path):
    """Kvalitet nit: when compose.yaml is fetched new, slicer.version is replaced too, so the pin beside it always
    belongs to that compose.yaml; with compose.yaml kept, slicer.version is left as it is."""
    srv = http.server.HTTPServer(("127.0.0.1", 0), _Health)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        folder = tmp_path / "home" / "printfarm"
        folder.mkdir(parents=True)
        (folder / "slicer.version").write_text('{"version": "0.0.1", "images": {}}')
        r = _run_installer(tmp_path, srv.server_address[1], {})
        assert r.returncode == 0, r.stdout + r.stderr
        real = (ROOT / "packaging" / "docker" / "slicer.version").read_text()
        assert (folder / "slicer.version").read_text() == real
        # A second run keeps compose.yaml, so it leaves slicer.version alone
        (folder / "slicer.version").write_text("kept")
        r = _run_installer(tmp_path, srv.server_address[1], {})
        assert r.returncode == 0, r.stdout + r.stderr
        assert (folder / "slicer.version").read_text() == "kept"
    finally:
        srv.shutdown()


def _stick_bundle(stick: Path, slicer: bool = True, extras: bool = False) -> None:
    """A USB stick as printfarm-stick makes it for a Mac or a Windows PC: the Docker folder with its SHA256SUMS, and
    automatic slicing in slicer/ and third-party/ (operator 2026-12-18)."""
    import hashlib
    b = stick / "printfarm-docker-9.9.9"
    b.mkdir(parents=True)
    d = ROOT / "packaging" / "docker"
    (b / "compose.yaml").write_text("services:\n  printfarm:\n    image: printfarm:9.9.9\n", encoding="utf-8")
    (b / "compose.ghcr.yaml").write_bytes((d / "compose.ghcr.yaml").read_bytes())
    (b / "printfarm.env").write_bytes((d / "printfarm.env").read_bytes())
    (b / "printfarm-9.9.9-arm64.tar").write_bytes(b"image")
    app = b"orca appimage"
    (b / "slicer.txt").write_text(
        "SLICER_IMAGE=ghcr.io/graabror/printfarm-slicer:2.0.0\nSLICER_IMAGE_ID_amd64=sha256:aaa\n"
        "SLICER_IMAGE_ID_arm64=sha256:bbb\n"
        f"APPIMAGE_arm64=Orca-arm64.AppImage {len(app)} {hashlib.sha256(app).hexdigest()}\n", encoding="utf-8")
    names = ["compose.yaml", "compose.ghcr.yaml", "printfarm.env", "printfarm-9.9.9-arm64.tar", "slicer.txt"]
    if extras:  # the camera add-on and the full OrcaSlicer (operator 2026-12-18)
        arc = b"ffmpeg archive"
        (b / "compose.addons.yaml").write_bytes((d / "compose.addons.yaml").read_bytes())
        (b / "ffmpeg.txt").write_text(
            "FFMPEG_VERSION=9.1\nFFMPEG_RELEASE=https://example.invalid/\nFFMPEG_SOURCE=src\nFFMPEG_BUILD_SOURCE=build\n"
            "FFMPEG_LICENCE=LGPL-3.0\n"
            f"FFMPEG_arm64=ffmpeg-9.1-linuxarm64.tar.xz {len(arc)} {hashlib.sha256(arc).hexdigest()} "
            f"{hashlib.sha256(b'ffmpeg program').hexdigest()}\n")
        names += ["compose.addons.yaml", "ffmpeg.txt"]
        (stick / "third-party" / "ffmpeg" / "arm64").mkdir(parents=True)
        (stick / "third-party" / "ffmpeg" / "arm64" / "ffmpeg-9.1-linuxarm64.tar.xz").write_bytes(arc)
        orca = stick / "third-party" / "orcaslicer-arm64.tar"
        orca.write_bytes(b"orca gui image")
        orca.with_suffix(".txt").write_text(f"SHA256: {hashlib.sha256(b'orca gui image').hexdigest()}  {orca.name}\n")
    (b / "SHA256SUMS").write_text("".join(f"{hashlib.sha256((b / n).read_bytes()).hexdigest()}  {n}\n" for n in names))
    if slicer:
        (stick / "slicer").mkdir()
        tar = stick / "slicer" / "printfarm-slicer-2.0.0-arm64.tar"
        tar.write_bytes(b"slicer image")
        tar.with_suffix(".txt").write_text(f"SHA256: {hashlib.sha256(b'slicer image').hexdigest()}  {tar.name}\n")
        (stick / "third-party").mkdir(exist_ok=True)
        (stick / "third-party" / "Orca-arm64.AppImage").write_bytes(app)


def test_the_docker_installer_installs_from_a_usb_stick_with_no_internet(tmp_path):
    """A Mac or a Windows PC with Docker Desktop, from a stick (operator 2026-12-18): nothing fetched, the image loaded
    and named as on ghcr.io (so a later run of the line updates it), the version in .env, automatic slicing from the
    stick, and Login required, as always under Docker Desktop. Only simulated: a stand-in for docker on this Mac."""
    srv = http.server.HTTPServer(("127.0.0.1", 0), _Health)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        port = srv.server_address[1]
        stick = tmp_path / "STICK"
        _stick_bundle(stick)
        image = tmp_path / "slicer-image"
        image.write_text("sha256:bbb")  # what docker load of the slicer gives
        env = {"FAKE_IMAGE": str(image), "PRINTFARM_INSTALL_SOURCE": "http://127.0.0.1:9/nothing-here"}
        r = _run_installer(tmp_path, port, env, args=("--from", str(stick)))
        assert r.returncode == 0, r.stdout + r.stderr
        folder = tmp_path / "home" / "printfarm"
        calls = (tmp_path / "docker.log").read_text(encoding="utf-8")
        assert f"load -i {stick}/printfarm-docker-9.9.9/printfarm-9.9.9-arm64.tar" in calls
        assert "tag printfarm:9.9.9 ghcr.io/graabror/printfarm:9.9.9" in calls
        assert "tag printfarm:9.9.9 ghcr.io/graabror/printfarm:latest" in calls  # found by compose.yaml without a tag
        assert f"load -i {stick}/slicer/printfarm-slicer-2.0.0-arm64.tar" in calls
        assert "pull" not in calls.replace("--pull never", "") and "compose up -d slicer" in calls and "compose up -d printfarm" in calls
        assert (folder / "compose.yaml").read_bytes() == (ROOT / "packaging" / "docker" / "compose.ghcr.yaml").read_bytes()
        dotenv = (folder / ".env").read_text()
        # No hold on the stick's version (operator 2026-12-22): a later update over the internet brings the newest
        assert "PRINTFARM_TAG" not in dotenv and f"PRINTFARM_HOST_PORT={port}" in dotenv and "COMPOSE_PROFILES=slicer" in dotenv
        penv = (folder / "printfarm.env").read_text()
        assert "PRINTFARM_REQUIRE_LOGIN=all" in penv and "PRINTFARM_SLICER_URL=http://slicer:8091" in penv
        assert re.search(r"^PRINTFARM_SLICER_KEY=[0-9a-f]{64}$", penv, re.M)
        assert (folder / "slicer-data" / "Orca-arm64.AppImage").read_bytes() == b"orca appimage"
        assert '"version": "2.0.0"' in (folder / "slicer.version").read_text()
        assert "Installing from the USB stick" in r.stdout and "Automatic slicing is added from the USB stick" in r.stdout
        assert "Anyone who can open the address can do this until an account exists." in r.stdout
        assert "setup-code" not in r.stdout + calls
    finally:
        srv.shutdown()


def test_a_damaged_usb_stick_installs_nothing(tmp_path):
    stick = tmp_path / "STICK"
    _stick_bundle(stick, slicer=False)
    (stick / "printfarm-docker-9.9.9" / "printfarm.env").write_text("changed\n")
    r = _run_installer(tmp_path, 8000, {}, args=("--from", str(stick)))
    assert r.returncode != 0 and "printfarm.env on the USB stick is missing or damaged." in r.stderr
    calls = (tmp_path / "docker.log").read_text(encoding="utf-8")
    assert "load" not in calls and "up -d" not in calls
    # A stick for another processor: said plainly
    stick2 = tmp_path / "STICK2"
    _stick_bundle(stick2, slicer=False)
    (tmp_path / "b").mkdir()
    r = _run_installer(tmp_path / "b", 8000, {"FAKE_ARCH": "x86_64"}, args=("--from", str(stick2)))
    assert r.returncode != 0 and "no printfarm for this computer's processor (amd64)" in r.stderr
    # No slicing on the stick: printfarm alone, and where to add it later
    stick3 = tmp_path / "STICK3"
    _stick_bundle(stick3, slicer=False)
    srv = http.server.HTTPServer(("127.0.0.1", 0), _Health)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        (tmp_path / "c").mkdir()
        r = _run_installer(tmp_path / "c", srv.server_address[1], {}, args=("--from", str(stick3)))
        assert r.returncode == 0, r.stdout + r.stderr
        assert "The stick has no slicer for arm64." in r.stdout
        assert "up -d slicer" not in (tmp_path / "c" / "docker.log").read_text()
    finally:
        srv.shutdown()


def test_the_camera_and_the_full_orcaslicer_from_a_usb_stick_under_docker_desktop(tmp_path):
    """Operator 2026-12-18: under Docker Desktop the camera add-on and the full OrcaSlicer work too. From the stick:
    compose.override.yaml from compose.addons.yaml (compose.yaml stays as the line gives it), ffmpeg checked and
    unpacked in printfarm's own image, the OrcaSlicer image for this processor loaded, the gate's key and the
    orca-gui profile. Only simulated: a stand-in for docker on this Mac."""
    srv = http.server.HTTPServer(("127.0.0.1", 0), _Health)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        stick = tmp_path / "STICK"
        _stick_bundle(stick, slicer=False, extras=True)
        r = _run_installer(tmp_path, srv.server_address[1], {"FAKE_MEM": "2000000000"}, args=("--from", str(stick)))
        assert r.returncode == 0, r.stdout + r.stderr
        folder = tmp_path / "home" / "printfarm"
        calls = (tmp_path / "docker.log").read_text(encoding="utf-8")
        assert (folder / "compose.override.yaml").read_bytes() == (ROOT / "packaging" / "docker" / "compose.addons.yaml").read_bytes()
        assert (folder / "compose.yaml").read_bytes() == (ROOT / "packaging" / "docker" / "compose.ghcr.yaml").read_bytes()
        assert (folder / "addons" / "ffmpeg").read_bytes() == b"ffmpeg program" and os.access(folder / "addons" / "ffmpeg", os.X_OK)
        assert (folder / "addons" / "ffmpeg-LICENSE.txt").read_text() == "licence text"
        assert "LGPL-3.0" in (folder / "addons" / "ffmpeg-SOURCE-CODE.txt").read_text()
        assert f"load -i {stick}/third-party/orcaslicer-arm64.tar" in calls and "ghcr.io/graabror/printfarm:9.9.9" in calls
        assert "compose up -d orca-gui orca-gate" in calls and "pull" not in calls.replace("--pull never", "")
        penv = (folder / "printfarm.env").read_text()
        assert re.search(r"^PRINTFARM_ORCA_GATE_KEY=[0-9a-f]{64}$", penv, re.M)
        assert "PRINTFARM_ORCA_GATE_PORT=8443" in penv and "PRINTFARM_ORCA_EXCHANGE=/exchange" in penv
        assert "COMPOSE_PROFILES=orca-gui" in (folder / ".env").read_text()
        assert all((folder / d).is_dir() for d in ("orca-gui-data", "orca-gate-data", "orca-exchange"))
        # Docker Desktop with too little memory: said, with where to change it
        assert "the full OrcaSlicer needs about 4 GB of memory in Docker, and Docker has 2 GB." in r.stdout
        assert "Settings > Resources > Memory" in r.stdout
    finally:
        srv.shutdown()


def test_a_bad_camera_add_on_on_the_stick_never_stops_the_installation(tmp_path):
    srv = http.server.HTTPServer(("127.0.0.1", 0), _Health)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        stick = tmp_path / "STICK"
        _stick_bundle(stick, slicer=False, extras=True)
        (stick / "third-party" / "ffmpeg" / "arm64" / "ffmpeg-9.1-linuxarm64.tar.xz").write_bytes(b"changed")
        (stick / "third-party" / "orcaslicer-arm64.tar").unlink()
        r = _run_installer(tmp_path, srv.server_address[1], {}, args=("--from", str(stick)))
        assert r.returncode == 0, r.stdout + r.stderr
        assert "The camera add-on was not added: ffmpeg-9.1-linuxarm64.tar.xz does not match its checksum" in r.stdout
        assert not (tmp_path / "home" / "printfarm" / "addons" / "ffmpeg").exists()
        # A compose.override.yaml of the person's own is never replaced
        (tmp_path / "b").mkdir()
        own = tmp_path / "b" / "home" / "printfarm"
        own.mkdir(parents=True)
        (own / "compose.override.yaml").write_text("services: {}\n")
        stick2 = tmp_path / "STICK2"
        _stick_bundle(stick2, slicer=False, extras=True)
        r = _run_installer(tmp_path / "b", srv.server_address[1], {}, args=("--from", str(stick2)))
        assert r.returncode == 0, r.stdout + r.stderr
        assert (own / "compose.override.yaml").read_text() == "services: {}\n" and "is your own" in r.stdout
    finally:
        srv.shutdown()


def test_the_camera_and_the_full_orcaslicer_can_be_added_later_with_the_line(tmp_path):
    """--add camera and --add orca, online: ffmpeg from its release page as ffmpeg.lock names it (here a folder), and
    the OrcaSlicer image pulled for this processor."""
    import hashlib
    import json
    port = 8000
    r = _run_installer(tmp_path, port, {}, args=("--add", "camera"))
    assert r.returncode != 0 and "printfarm is not installed in" in r.stderr
    folder = tmp_path / "home" / "printfarm"
    folder.mkdir(parents=True)
    (folder / "compose.yaml").write_bytes((ROOT / "packaging" / "docker" / "compose.ghcr.yaml").read_bytes())
    (folder / "printfarm.env").write_text("PRINTFARM_REQUIRE_LOGIN=all\n")
    src = tmp_path / "src"
    src.mkdir()
    (src / "compose.addons.yaml").write_bytes((ROOT / "packaging" / "docker" / "compose.addons.yaml").read_bytes())
    rel = tmp_path / "rel"
    rel.mkdir()
    (rel / "ff-arm64.tar.xz").write_bytes(b"ffmpeg archive")
    lock = json.loads((ROOT / "packaging" / "docker" / "ffmpeg.lock").read_text())
    lock["release"] = rel.as_uri() + "/"
    lock["archive"]["arm64"] = {"name": "ff-arm64.tar.xz", "size": 14, "sha256": hashlib.sha256(b"ffmpeg archive").hexdigest(),
                                "ffmpeg_sha256": hashlib.sha256(b"ffmpeg program").hexdigest()}
    (src / "ffmpeg.lock").write_text(json.dumps(lock, indent=1))
    env = {"PRINTFARM_INSTALL_SOURCE": src.as_uri()}
    r = _run_installer(tmp_path, port, env, args=("--add", "camera"))
    assert r.returncode == 0, r.stdout + r.stderr
    assert (folder / "addons" / "ffmpeg").read_bytes() == b"ffmpeg program" and (folder / "compose.override.yaml").is_file()
    assert "Pictures from X1, H2 and P2S cameras now work." in r.stdout
    r = _run_installer(tmp_path, port, env, args=("--add", "orca"))
    assert r.returncode == 0, r.stdout + r.stderr
    calls = (tmp_path / "docker.log").read_text()
    assert "compose --profile orca-gui pull orca-gui" in calls and "COMPOSE_PROFILES=orca-gui" in (folder / ".env").read_text()
    assert "the full OrcaSlicer needs about" not in r.stdout  # 8 GB in Docker: enough
    r = _run_installer(tmp_path, port, env, args=("--add", "something"))
    assert r.returncode != 0 and "--add knows these add-ons: slicing, camera, orca" in r.stderr


def test_the_add_ons_file_is_the_bundles_orcaslicer_for_the_line():
    """compose.addons.yaml has the same OrcaSlicer and gate as the files' compose.yaml, with the gate from ghcr.io."""
    d = ROOT / "packaging" / "docker"
    add = (d / "compose.addons.yaml").read_text()
    files = (d / "compose.yaml").read_text()
    sect = lambda t, a, b: t[t.index(a):t.index(b)]
    assert sect(add, "  orca-gui:\n", "  orca-gate:\n") == sect(files, "  orca-gui:\n", "  orca-gate:\n")
    assert add[add.index("networks:\n  orca:"):] == files[files.index("networks:\n  orca:"):]
    gate, fgate = sect(add, "  orca-gate:\n", "\nnetworks:"), sect(files, "  orca-gate:\n", "\nnetworks:")
    assert "image: ghcr.io/graabror/printfarm:${PRINTFARM_TAG:-latest}" in gate and '"0.0.0.0:8443:8443"' in gate
    keep = lambda t: [l for l in t.splitlines() if not any(k in l for k in ("image:", "pull_policy", "env_file", "path: printfarm.env",
                                                                            "required: false", "8443:8443"))]
    assert keep(gate) == keep(fgate)
    assert "  printfarm:\n    volumes:\n      - ./addons:/opt/addons:ro" in add and "      - ./orca-exchange:/exchange" in add


def test_a_second_install_from_a_newer_stick_moves_to_its_version(tmp_path):
    import hashlib
    """Kvalitet M1: a second --from found compose.yaml there already and died on an unset variable. Now it goes on,
    and the newer stick's image is the one compose.yaml finds ("latest"); an old PRINTFARM_TAG hold is taken out."""
    srv = http.server.HTTPServer(("127.0.0.1", 0), _Health)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        stick = tmp_path / "STICK"
        _stick_bundle(stick, slicer=False)
        r = _run_installer(tmp_path, srv.server_address[1], {}, args=("--from", str(stick)))
        assert r.returncode == 0, r.stdout + r.stderr
        folder = tmp_path / "home" / "printfarm"
        assert "PRINTFARM_TAG" not in (folder / ".env").read_text()
        (folder / ".env").write_text((folder / ".env").read_text() + "PRINTFARM_TAG=9.9.9\n")  # an old hold
        b = next(stick.glob("printfarm-docker-*"))
        for f in b.iterdir():  # the same stick, made again for version 9.9.10
            if f.is_file() and f.suffix in (".yaml", ".txt", "") and f.name != "SHA256SUMS":
                f.write_text(f.read_text().replace("9.9.9", "9.9.10"))
        tar = b / "printfarm-9.9.9-arm64.tar"
        tar.rename(b / "printfarm-9.9.10-arm64.tar")
        sums = (b / "SHA256SUMS").read_text().replace("9.9.9", "9.9.10")
        lines = []
        for line in sums.splitlines():
            h, name = line.split(maxsplit=1)
            f = b / name.lstrip("*")
            lines.append(f"{hashlib.sha256(f.read_bytes()).hexdigest()}  {name}" if f.is_file() else line)
        (b / "SHA256SUMS").write_text("\n".join(lines) + "\n")
        b.rename(stick / "printfarm-docker-9.9.10")
        r = _run_installer(tmp_path, srv.server_address[1], {}, args=("--from", str(stick)))
        assert r.returncode == 0, r.stdout + r.stderr
        assert "unbound" not in r.stderr and "PRINTFARM_TAG" not in (folder / ".env").read_text()  # the hold is gone
        assert "tag printfarm:9.9.10 ghcr.io/graabror/printfarm:latest" in (tmp_path / "docker.log").read_text()
        assert "compose.yaml is here already and is left as it is." in r.stdout
    finally:
        srv.shutdown()


def test_a_rerun_with_no_port_keeps_the_port_in_env_and_drops_an_old_hold(tmp_path):
    """Kvalitet 2 M1, L1 (2026-12-22): run with no PRINTFARM_HOST_PORT, the line and the stick kept a pre-1.0.27
    PRINTFARM_TAG (so "docker compose pull" fetched the old version again), and the stick moved printfarm to port 8000.
    Now the port in .env stays and is checked, and a hold the run was not given is taken out with one line."""
    srv = http.server.HTTPServer(("127.0.0.1", 0), _Health)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        port = srv.server_address[1]
        r = _run_installer(tmp_path, port, {})
        assert r.returncode == 0, r.stdout + r.stderr
        folder = tmp_path / "home" / "printfarm"
        (folder / ".env").write_text(f"PRINTFARM_HOST_PORT={port}\nPRINTFARM_TAG=1.0.26\nCOMPOSE_PROFILES=slicer\n")
        r = _run_installer(tmp_path, port, {"PRINTFARM_HOST_PORT": None})  # the line, pasted again as it is
        assert r.returncode == 0, r.stdout + r.stderr
        assert (folder / ".env").read_text() == f"PRINTFARM_HOST_PORT={port}\nCOMPOSE_PROFILES=slicer\n"
        assert "Removed PRINTFARM_TAG=1.0.26 from .env" in r.stdout and f"http://localhost:{port}" in r.stdout
        (folder / ".env").write_text(f"PRINTFARM_TAG=1.0.20\nPRINTFARM_HOST_PORT={port}\n")
        r = _run_installer(tmp_path, port, {"PRINTFARM_HOST_PORT": None, "PRINTFARM_TAG": "1.0.20"})  # asked for
        assert r.returncode == 0, r.stdout + r.stderr
        assert "PRINTFARM_TAG=1.0.20" in (folder / ".env").read_text() and "Removed" not in r.stdout

        stick = tmp_path / "STICK"
        _stick_bundle(stick, slicer=False)
        r = _run_installer(tmp_path, port, {"PRINTFARM_HOST_PORT": None}, args=("--from", str(stick)))
        assert r.returncode == 0, r.stdout + r.stderr
        assert (folder / ".env").read_text().splitlines() == [f"PRINTFARM_HOST_PORT={port}"]
        assert "Removed PRINTFARM_TAG=1.0.20 from .env" in r.stdout and f"http://localhost:{port}" in r.stdout
    finally:
        srv.shutdown()


def test_a_failed_run_leaves_env_as_it_was_and_a_bad_port_in_env_stops_it(tmp_path):
    """Kvalitet 2 L1, N1 (2026-12-22): a hold taken out of .env before a damaged stick or a failed pull left an offline
    machine with no image to start; .env now goes back as it was. A port in .env that is not a number stops the run
    before anything changes, for the line and the stick alike (the last PRINTFARM_HOST_PORT line counts)."""
    folder = tmp_path / "home" / "printfarm"
    folder.mkdir(parents=True)
    (folder / "printfarm.env").write_text("PRINTFARM_REQUIRE_LOGIN=all\n")
    before = "PRINTFARM_HOST_PORT=8123\nPRINTFARM_TAG=1.0.26\n"
    (folder / ".env").write_text(before)
    r = _run_installer(tmp_path, 0, {"PRINTFARM_HOST_PORT": None, "FAKE_PULL_FAIL": "1"})  # the line, offline
    assert r.returncode != 0 and "Could not fetch the image" in r.stderr
    assert (folder / ".env").read_text() == before and not (folder / ".env.before-install").exists()
    assert "Removed" not in r.stdout
    stick = tmp_path / "STICK"
    _stick_bundle(stick, slicer=False)
    (stick / "printfarm-docker-9.9.9" / "printfarm.env").write_text("changed\n")  # a damaged stick
    r = _run_installer(tmp_path, 0, {"PRINTFARM_HOST_PORT": None}, args=("--from", str(stick)))
    assert r.returncode != 0 and "missing or damaged" in r.stderr
    assert (folder / ".env").read_text() == before and not (folder / ".env.before-install").exists()

    bad = "PRINTFARM_HOST_PORT=8123\nPRINTFARM_HOST_PORT=80 80\nPRINTFARM_TAG=1.0.26\n"
    (folder / ".env").write_text(bad)
    for args in ((), ("--from", str(stick))):
        r = _run_installer(tmp_path, 0, {"PRINTFARM_HOST_PORT": None}, args=args)
        assert r.returncode != 0 and "PRINTFARM_HOST_PORT in .env is not a number: 80 80." in r.stderr, r.stderr
        assert (folder / ".env").read_text() == bad and "load" not in (tmp_path / "docker.log").read_text()


def test_ctrl_c_before_the_image_is_in_place_leaves_env_as_it_was(tmp_path):
    """Kvalitet 2 L1 (2026-12-22): Ctrl-C during the pull left .env without its hold and no image to start."""
    import signal
    import time
    folder = tmp_path / "home" / "printfarm"
    folder.mkdir(parents=True)
    (folder / "printfarm.env").write_text("PRINTFARM_REQUIRE_LOGIN=all\n")
    before = "PRINTFARM_HOST_PORT=8123\nPRINTFARM_TAG=1.0.26\n"
    (folder / ".env").write_text(before)
    hang = tmp_path / "pulling"
    p = _run_installer(tmp_path, 0, {"PRINTFARM_HOST_PORT": None, "FAKE_PULL_HANG": str(hang)}, start=True)
    try:
        for _ in range(300):
            if hang.exists():
                break
            time.sleep(0.1)
        assert hang.exists(), p.stderr.read() if p.poll() is not None else "the pull never started"
        assert "PRINTFARM_TAG" not in (folder / ".env").read_text()  # taken out for the pull
        os.killpg(p.pid, signal.SIGINT)
        p.wait(timeout=90)
    finally:
        if p.poll() is None:
            os.killpg(p.pid, signal.SIGKILL)
    assert p.returncode != 0
    # dash (Ubuntu's sh) ends the outer shell on its trap at once, without waiting for main, whose own trap then puts
    # .env back a moment later (public CI, 1.0.27); bash waits. So the test waits for main, not for the shell.
    for _ in range(100):
        if not (folder / ".env.before-install").exists():
            break
        time.sleep(0.1)
    assert (folder / ".env").read_text() == before and not (folder / ".env.before-install").exists()


def test_the_windows_line_keeps_the_port_and_drops_an_old_hold_as_the_mac_line_does():
    """The same two rules in install-docker.ps1 (no PowerShell on the test machine: read only)."""
    ps1 = (ROOT / "packaging" / "docker" / "install-docker.ps1").read_text(encoding="utf-8")
    sh = (ROOT / "packaging" / "docker" / "install-docker.sh").read_text(encoding="utf-8")
    keep = ps1.index("if (-not $env:PRINTFARM_HOST_PORT)")
    assert keep < ps1.index("$stick = Stick-Files $from $port")
    assert "PRINTFARM_HOST_PORT in .env is not a number: $v." in ps1 and "is not a number: $P." in sh
    assert "if ($l -and ($from -or -not $env:PRINTFARM_TAG))" in ps1
    assert "finally {\n  Restore-Env" in ps1 and "trap 'restore_env; exit 130' INT TERM HUP" in sh
    assert "\nENV_KEEP= OLD_TAG_GONE=" in sh
    for words in ("Removed PRINTFARM_TAG=", "from .env: printfarm is no longer held at version", ".before-install"):
        assert words in ps1 and words in sh
    # .env goes back on a failure until the image is in place: after the stick's image and after the pull
    assert ps1.index("$slicerAdded = Stick-Images $stick\n    Env-Done") and "'Is this machine online?') }\n    Env-Done" in ps1
    assert "    stick_images\n    env_done" in sh and '"Is this machine online?"\n    env_done' in sh


def test_docker_desktop_for_linux_gets_login_required_too(tmp_path):
    """Kvalitet N2: Docker Desktop is found from docker info, not only from a Mac's uname."""
    srv = http.server.HTTPServer(("127.0.0.1", 0), _Health)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        r = _run_installer(tmp_path, srv.server_address[1], {"FAKE_LINUX": "1", "FAKE_OS": "Docker Desktop"})
        assert r.returncode == 0, r.stdout + r.stderr
        assert "PRINTFARM_REQUIRE_LOGIN=all" in (tmp_path / "home" / "printfarm" / "printfarm.env").read_text()
        r = _run_installer(tmp_path / "b", srv.server_address[1], {"FAKE_LINUX": "1"}) if (tmp_path / "b").mkdir() is None else None
        assert r.returncode == 0, r.stdout + r.stderr
        assert "PRINTFARM_REQUIRE_LOGIN=all" not in (tmp_path / "b" / "home" / "printfarm" / "printfarm.env").read_text()
    finally:
        srv.shutdown()


def test_a_new_install_with_the_line_adds_the_camera_unless_told_otherwise(tmp_path):
    import hashlib
    """Operator 2026-12-18: a new install with the line asks for the add-ons as the Linux installer does (camera yes,
    the full OrcaSlicer no); with no keyboard the recommended choices apply; PRINTFARM_ADDONS answers ahead. Here
    without a keyboard, ffmpeg from a release folder as ffmpeg.lock names it."""
    import json
    srv = http.server.HTTPServer(("127.0.0.1", 0), _Health)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        src = tmp_path / "src"
        src.mkdir()
        for f in (ROOT / "packaging" / "docker").iterdir():
            if f.is_file():
                (src / f.name).write_bytes(f.read_bytes())
        rel = tmp_path / "rel"
        rel.mkdir()
        (rel / "ff-arm64.tar.xz").write_bytes(b"ffmpeg archive")
        lock = json.loads((src / "ffmpeg.lock").read_text())
        lock["release"] = rel.as_uri() + "/"
        lock["archive"]["arm64"] = {"name": "ff-arm64.tar.xz", "size": 14,
                                    "sha256": hashlib.sha256(b"ffmpeg archive").hexdigest(),
                                    "ffmpeg_sha256": hashlib.sha256(b"ffmpeg program").hexdigest()}
        (src / "ffmpeg.lock").write_text(json.dumps(lock, indent=1))
        env = {"PRINTFARM_INSTALL_SOURCE": src.as_uri()}
        script = (ROOT / "packaging" / "docker" / "install-docker.sh").read_text()
        e = {k: v for k, v in env.items()}
        r = _run_installer(tmp_path, srv.server_address[1], {**e, "PRINTFARM_ADDONS": "camera"})
        assert r.returncode == 0, r.stdout + r.stderr
        folder = tmp_path / "home" / "printfarm"
        assert (folder / "addons" / "ffmpeg").read_bytes() == b"ffmpeg program"
        assert (folder / "compose.override.yaml").is_file() and "orca-gui" not in (folder / ".env").read_text() \
            if (folder / ".env").exists() else True
        calls = (tmp_path / "docker.log").read_text()
        assert calls.index("compose pull printfarm") < calls.index("python3")
        # PRINTFARM_ADDONS=none: nothing added, and no question
        (tmp_path / "b").mkdir()
        r = _run_installer(tmp_path / "b", srv.server_address[1], {**e, "PRINTFARM_ADDONS": "none"})
        assert r.returncode == 0 and not (tmp_path / "b" / "home" / "printfarm" / "addons").exists()
        r = _run_installer(tmp_path / "b", srv.server_address[1], {**e, "PRINTFARM_ADDONS": "printer"})
        assert "PRINTFARM_ADDONS knows: none, slicing, camera, orca" not in r.stderr  # not a new install: not asked
        # The question's words and defaults, and no question without a keyboard
        assert 'note "  The camera: yes. Pictures from X1, H2 and P2S printers (P1 and A1 do not need it)."' in script
        assert 'note "  The full OrcaSlicer in the browser: no. For those who want to fix a model by hand."' in script
        assert 'yn y "Add the camera' in script and 'yn n "Add the full OrcaSlicer' in script
        assert '[ -n "$FROM" ] || ask_addons' in script
    finally:
        srv.shutdown()


def test_the_powershell_line_survives_windows_powershell_5_1():
    """Kvalitet M2 and L: Windows PowerShell 5.1 passes a double quote inside an argument to a native program
    unescaped, and with ErrorActionPreference Stop turns a native program's redirected stderr into an error that stops
    the script. The ffmpeg unpacker goes as base64 with no double quote, and stderr is redirected only in Dk and
    Dk-Quiet, under Continue. Read only: there is no PowerShell here."""
    ps = (ROOT / "packaging" / "docker" / "install-docker.ps1").read_text()
    a = ps.index("$py = (@(")
    py = ps[a:ps.index("-join", a)]
    assert '"' not in py and "import shutil, sys, tarfile" in py
    run = next(l for l in ps.splitlines() if "/opt/printfarm/python/bin/python3" in l and "run --rm" in l)
    assert "-c \"exec(__import__('base64').b64decode('$b64'))\"" in run and "-c $script" not in ps
    helpers = [l for l in ps.splitlines() if re.search(r"2>\s*\$null|\*>\s*\$null", l)]
    assert helpers == ["  try { & docker @args 2>$null } finally { $ErrorActionPreference = $eap }",
                       "  try { & docker @args *> $null } finally { $ErrorActionPreference = $eap }"], helpers
    assert "'{{.Label \"" not in ps  # a format with double quotes inside does not reach docker on 5.1
    # the add-on question, as in the shell line
    for words in ("The camera: yes. Pictures from X1, H2 and P2S printers (P1 and A1 do not need it).",
                  "The full OrcaSlicer in the browser: no. For those who want to fix a model by hand.",
                  "PRINTFARM_ADDONS knows: none, slicing, camera, orca", "1) Use the recommended choices",
                  "Automatic slicing: $(if ($slDef)", "try { Add-Slicing $source $dir } catch",
                  "if (-not $from) { Ask-Addons $dir }", "$orcaAdded = Net-Extras $source $dir"):
        assert words in ps, words


def test_a_new_install_with_the_line_can_add_automatic_slicing_and_a_failure_never_stops_it(tmp_path):
    """Operator 2026-12-18: automatic slicing is in the add-on question too, as on Linux (yes unless the machine is
    too small). Added after the image is fetched, as --add slicing does it; when it cannot be added, printfarm is
    installed without it and the line says so."""
    import json as _json
    real = _json.loads((ROOT / "packaging" / "docker" / "slicer.version").read_text())
    srv = http.server.HTTPServer(("127.0.0.1", 0), _Health)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        env = {"PRINTFARM_ADDONS": "slicing", "FAKE_IMAGE": str(tmp_path / "img"), "FAKE_PULL_ID": real["images"]["arm64"]}
        r = _run_installer(tmp_path, srv.server_address[1], env)
        assert r.returncode == 0, r.stdout + r.stderr
        folder = tmp_path / "home" / "printfarm"
        assert "PRINTFARM_SLICER_URL=http://slicer:8091" in (folder / "printfarm.env").read_text()
        assert "COMPOSE_PROFILES=slicer" in (folder / ".env").read_text() and "Automatic slicing is added" in r.stdout
        assert "restarts printfarm for about a minute" not in r.stdout and "printfarm is running" in r.stdout
        calls = (tmp_path / "docker.log").read_text()
        assert calls.index("compose pull printfarm") < calls.index("compose --profile slicer pull slicer")
        # The image fetched is not the pinned one: removed, said, and printfarm is installed all the same
        (tmp_path / "b").mkdir()
        r = _run_installer(tmp_path / "b", srv.server_address[1], {**env, "FAKE_IMAGE": str(tmp_path / "b" / "img"),
                                                                     "FAKE_PULL_ID": "sha256:" + "0" * 64})
        assert r.returncode == 0, r.stdout + r.stderr
        assert "Automatic slicing was not added. printfarm is installed without it. Later: --add slicing" in r.stdout
        assert "printfarm is running" in r.stdout
    finally:
        srv.shutdown()


def test_automatic_slicing_is_asked_with_the_linux_installers_words():
    sh = (ROOT / "packaging" / "docker" / "install-docker.sh").read_text()
    assert 'note "  Automatic slicing: $SL_DEF. printfarm makes the print file itself from a 3D model."' in sh
    assert 'note "    Why not: $SL_WHY"' in sh and "-lt 1800000000" in sh and "-lt \"$SLICING_ROOM_KB\"" in sh and "SLICING_ROOM_KB=2500000" in sh
    linux = (ROOT / "packaging" / "usb" / "install-linux.sh").read_text()
    assert 'note "  Automatic slicing: $SL_DEF. printfarm makes the print file itself from a 3D model."' in linux


def test_add_slicing_takes_the_pinned_slicer_in_the_containerd_image_store(tmp_path):
    """Install test 2026-12-20: Docker Desktop's containerd image store calls the pulled slicer by its index
    (sha256:6360b51e…), not by the config the pin names, so the line removed the right image as "did not match". The
    config is now read from what docker save writes; another image is still refused and removed."""
    import json as _json
    pin = _json.loads((ROOT / "packaging" / "docker" / "slicer.version").read_text())["images"]["arm64"]
    hexpin = pin.split(":")[1]

    def install(home, saved):
        folder = home / "home" / "printfarm"
        folder.mkdir(parents=True)
        (folder / "compose.yaml").write_text((ROOT / "packaging" / "docker" / "compose.ghcr.yaml").read_text())
        (folder / "printfarm.env").write_text("X=1\n")
        env = {"FAKE_IMAGE": str(home / "img"), "FAKE_PULL_ID": INDEX_ID, "FAKE_PULL_SAVE": str(saved)}
        return _run_installer(home, 8000, env, args=("--add", "slicing")), folder

    r, folder = install(tmp_path / "a", docker_save_tar(tmp_path / "a.tar", f"blobs/sha256/{hexpin}"))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Automatic slicing is added" in r.stdout and "PRINTFARM_SLICER_URL=" in (folder / "printfarm.env").read_text()
    calls = (tmp_path / "a" / "docker.log").read_text()
    assert "save --platform linux/arm64 ghcr.io/graabror/printfarm-slicer:" in calls and "image rm" not in calls
    # The older docker save layout names the config <hex>.json
    r, _ = install(tmp_path / "b", docker_save_tar(tmp_path / "b.tar", f"{hexpin}.json"))
    assert r.returncode == 0, r.stdout + r.stderr
    # Another config, or the pinned one beside another, is refused and removed
    for name, cfgs in (("c", ["blobs/sha256/" + "9" * 64]), ("d", [f"blobs/sha256/{hexpin}", "blobs/sha256/" + "9" * 64])):
        r, folder = install(tmp_path / name, docker_save_tar(tmp_path / f"{name}.tar", *cfgs))
        assert r.returncode != 0 and "The installer removed the download." in r.stderr, name
        assert "image rm" in (tmp_path / name / "docker.log").read_text() and (folder / "printfarm.env").read_text() == "X=1\n"


def test_every_slicer_check_works_in_both_image_stores():
    """No script compares docker's image ID with the slicer pin by itself any more: each asks is_pinned (Test-Pinned in
    PowerShell), which reads the config in the containerd image store too."""
    scripts = {ROOT / "packaging" / "docker" / "install-docker.sh": 3, ROOT / "packaging" / "usb" / "install-linux.sh": 4,
               ROOT / "packaging" / "docker" / "files" / "printfarm-update": 5,
               ROOT / "packaging" / "docker" / "install-docker.ps1": 3}
    for path, uses in scripts.items():
        text = path.read_text(encoding="utf-8")
        name = "Test-Pinned" if path.suffix == ".ps1" else "is_pinned"
        assert len(re.findall(rf"(?<![\w-]){name} [\"$]", text)) == uses, path  # every check
        checks = [ln for ln in text.splitlines() if "{{.Id}}" in ln]
        assert all("= \"$2\"" in ln or "-eq $pin" in ln or ln.startswith("image_id()") for ln in checks), (path, checks)


def _is_pinned_run(tmp_path, script: Path, plain_id: str, saved, platform_ok=True):
    """is_pinned from ``script`` on its own, with a stand-in for docker: the image's ID, and what docker save writes."""
    text = script.read_text(encoding="utf-8")
    start = text.index("\nis_pinned() {") + 1
    fn = text[start:text.index("\n}\n", start) + 3]
    bins = tmp_path / "bin"
    bins.mkdir(parents=True)
    _fake(bins, "docker", f'echo "$*" >> "{tmp_path}/calls"\n'
                          f'case "$1 $2" in "image inspect") [ "$3" = --format ] && echo "{plain_id}"; exit 0 ;;\n'
                          f'  "save --platform") {"" if platform_ok else "exit 125"} ;; esac\n'
                          f'[ "$1" = save ] && {{ [ -n "{saved or ""}" ] && cat "{saved}"; exit $?; }}\nexit 0\n')
    pin = "sha256:" + "d" * 64
    sh = f'DOCKER=docker\nARCH=arm64\n{fn}\nis_pinned img:1 "{pin}" && echo YES || echo NO\nis_pinned img:1 "" && echo YES || echo NO\n'
    return subprocess.run(["sh", "-c", sh], env={**os.environ, "PATH": f"{bins}:{os.environ['PATH']}"},
                          capture_output=True, text=True, timeout=30).stdout.split()


def test_is_pinned_in_every_shell_script(tmp_path):
    pin_hex = "d" * 64
    for i, script in enumerate((ROOT / "packaging" / "docker" / "install-docker.sh", ROOT / "packaging" / "usb" / "install-linux.sh",
                                ROOT / "packaging" / "docker" / "files" / "printfarm-update")):
        t = tmp_path / str(i)
        t.mkdir()
        good = docker_save_tar(t / "good.tar", f"blobs/sha256/{pin_hex}")
        two = docker_save_tar(t / "two.tar", f"blobs/sha256/{pin_hex}", "blobs/sha256/" + "e" * 64)
        other = docker_save_tar(t / "other.tar", "blobs/sha256/" + "e" * 64)
        assert _is_pinned_run(t / "a", script, "sha256:" + pin_hex, None) == ["YES", "NO"], script  # classic store
        assert _is_pinned_run(t / "b", script, INDEX_ID, good) == ["YES", "NO"], script  # containerd store
        assert _is_pinned_run(t / "c", script, INDEX_ID, good, platform_ok=False) == ["YES", "NO"], script  # old docker
        assert _is_pinned_run(t / "d", script, INDEX_ID, two) == ["NO", "NO"], script
        assert _is_pinned_run(t / "e", script, INDEX_ID, other) == ["NO", "NO"], script
        assert _is_pinned_run(t / "f", script, INDEX_ID, None) == ["NO", "NO"], script


def test_add_ons_that_do_not_fit_in_docker_are_left_out_and_the_installation_is_logged(tmp_path):
    """Install test 2026-12-20. Under Docker Desktop the room that counts is Docker's own disk, not the folder's drive:
    it is read inside a container from printfarm's image, before any add-on is loaded. What does not fit is left out
    and said, the full OrcaSlicer first. What the installation said is kept in install-log.txt in printfarm's folder,
    without the machine's address."""
    srv = http.server.HTTPServer(("127.0.0.1", 0), _Health)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        stick = tmp_path / "STICK"
        _stick_bundle(stick, slicer=False, extras=True)
        r = _run_installer(tmp_path, srv.server_address[1], {"FAKE_DF": "3000000", "FAKE_OS": "Docker Desktop"},
                           args=("--from", str(stick)))
        assert r.returncode == 0, r.stdout + r.stderr
        calls = (tmp_path / "docker.log").read_text(encoding="utf-8")
        assert "--pull never --network none --entrypoint df ghcr.io/graabror/printfarm:latest -Pk /" in calls  # the stick image, named "latest" too
        assert calls.index("--entrypoint df") < calls.index("compose up -d printfarm")
        assert "orcaslicer-arm64.tar" not in calls and "compose up -d orca-gui" not in calls
        assert "The full OrcaSlicer is left out: Docker has 2.9 GB free, and the add-ons chosen need about 4.9 GB." in r.stdout
        assert "Give Docker Desktop more room under Settings > Resources, then add it with --add orca." in r.stdout
        folder = tmp_path / "home" / "printfarm"
        assert (folder / "addons" / "ffmpeg").is_file()  # the camera fits, and is added
        log = (folder / "install-log.txt").read_text()
        assert log.startswith("=== printfarm install-docker.sh, ") and ", ended with 0\n" in log.splitlines()[0] + "\n"
        assert "==> Checking Docker" in log and "The full OrcaSlicer is left out" in log
        assert "From other devices" not in log
        # Without the user's name (quality review 2026-12-20, L1): the home folder is ~ in the log
        home = str(tmp_path / "home")
        assert home not in log and "~/printfarm" in log and home in r.stdout
        assert f"The log of this installation: {folder}/install-log.txt" in r.stdout
        # Room enough: added as before
        (tmp_path / "b").mkdir()
        r = _run_installer(tmp_path / "b", srv.server_address[1], {"FAKE_DF": "90000000"}, args=("--from", str(stick)))
        assert r.returncode == 0 and "is left out" not in r.stdout, r.stdout + r.stderr
        # A stop is logged too, and still said on stderr
        (tmp_path / "c").mkdir()
        r = _run_installer(tmp_path / "c", srv.server_address[1], {"FAKE_COMPOSE": "v2.20.3"})
        assert r.returncode == 1 and "too old" in r.stderr
    finally:
        srv.shutdown()
    # --add orca: refused when Docker has too little room, before anything is fetched
    sh = (ROOT / "packaging" / "docker" / "install-docker.sh").read_text()
    add = sh[sh.index("add_orca() {"):]
    assert add.index("have_addon orca || OFREE=$(docker_free_kb)") < add.index("compose --profile orca-gui pull")
    # ...and the Windows installer does the same: read, not run (no PowerShell where the tests run)
    ps = (ROOT / "packaging" / "docker" / "install-docker.ps1").read_text()
    for t in ("Dk run --rm --pull never --network none --entrypoint df (Img-Tag) -Pk /", "function Room-Check", "Room-Check\n  if ($script:WantSlicing)",
              "$SlicingRoomKb = 2500000; $OrcaRoomKb = 5000000; $CamRoomKb = 100000", "if (-not $script:WantOrca) { $otar = '' }",
              "Start-Transcript -Path $logTmp", "if ($failed) { throw $failed }",
              "Join-Path $logDir 'install-log.txt'"):
        assert t in ps, t
    assert "Get-PSDrive" not in ps  # the folder's drive is not Docker's


def _room_funcs(tmp_path: Path, docker: str, df_kb: str, script: str, have: str = "") -> str:
    """room_check, have_addon and add_orca's room check from install-docker.sh, with stand-ins for docker and df."""
    sh = (ROOT / "packaging" / "docker" / "install-docker.sh").read_text()
    part = sh[sh.index("SLICING_ROOM_KB="):sh.index("  MEM=$($DOCKER info --format '{{.MemTotal}}' 2>/dev/null || true)\n  case \"$MEM\" in ''|*[!0-9]*) ;; *)\n    if [ \"$MEM\" -lt $((ORCA_MEM_GB")]
    d = tmp_path / "pf"
    (d / "addons").mkdir(parents=True)
    (d / "compose.yaml").write_text("    image: ghcr.io/graabror/printfarm-slicer:1.0.13\n")
    if "camera" in have:
        (d / "addons" / "ffmpeg").write_text("x")
        (d / "addons" / "ffmpeg").chmod(0o755)
    fake = tmp_path / "docker"
    fake.write_text("#!/bin/sh\n" + docker)
    fake.chmod(0o755)
    body = (f'DOCKER={fake}\nDIR={d}\nnote() {{ echo "NOTE $*"; }}\nimg_tag() {{ echo pf:1; }}\n'
            f'df() {{ printf "F 1 U A C M\\nx 1 1 {df_kb} 1% /\\n"; }}\n' + part + "\n  }\n" + script)
    return subprocess.run(["sh", "-c", body], capture_output=True, text=True, timeout=30).stdout


def test_only_add_ons_not_in_place_count_for_room(tmp_path):
    """Quality review 2026-12-20, N2: an add-on already loaded (or ffmpeg already in addons/) takes no new room. And
    under Docker Desktop, slicing also needs a few hundred MB on the folder's drive for OrcaSlicer's files."""
    df = 'case "$*" in *"--entrypoint df"*) printf "F 1 U A C M\\nx 1 1 3000000 1% /\\n" ;; ' \
         '"image inspect lscr.io/linuxserver/orcaslicer:latest") exit 0 ;; *) exit 1 ;; esac\n'
    run = 'DESKTOP=no WANT_ORCA=yes WANT_SLICING=yes WANT_CAM=yes\nroom_check\necho "W $WANT_ORCA $WANT_SLICING $WANT_CAM"\n'
    out = _room_funcs(tmp_path / "a", df, "90000000", run)
    assert "W yes yes yes" in out and "left out" not in out  # the OrcaSlicer image is there: 2.5 GB is enough
    none = 'case "$*" in *"--entrypoint df"*) printf "F 1 U A C M\\nx 1 1 3000000 1% /\\n" ;; *) exit 1 ;; esac\n'
    out = _room_funcs(tmp_path / "b", none, "90000000", run)
    assert "W no yes yes" in out and "The full OrcaSlicer is left out" in out
    # Docker Desktop with a nearly full folder drive: slicing is left out before Docker's own room is read
    out = _room_funcs(tmp_path / "c", df, "100000",
                      'DESKTOP=yes WANT_ORCA=no WANT_SLICING=yes WANT_CAM=yes\nroom_check\necho "W $WANT_SLICING"\n')
    assert "W no" in out and "Automatic slicing is left out: the drive of" in out and "--add slicing" in out
    # add_orca reads no room when the image is in place already
    sh = (ROOT / "packaging" / "docker" / "install-docker.sh").read_text()
    assert "OFREE=; have_addon orca || OFREE=$(docker_free_kb)" in sh


def test_the_install_log_leaves_out_the_users_and_the_administrators_names(tmp_path):
    """Quality review 2026-12-20, L1, and its second round: the filter install-log.txt is written through, run on lines
    like the installation's. The home folder becomes ~, also as Docker Desktop writes it; the administrator's name is
    replaced, so the log still shows that one was made. The Windows installer writes no log without PowerShell's three
    markers, and does the same."""
    sh = (ROOT / "packaging" / "docker" / "install-docker.sh").read_text()
    start = sh.index("    PF_ADMIN=$(cat")
    awk = sh[start:sh.index(' "$LOGDIR/log"', start)]
    logdir = tmp_path / "logdir"
    logdir.mkdir()
    (logdir / "admin").write_text("someadmin\n")
    src = tmp_path / "in.txt"
    src.write_text("==> Making the administrator \"someadmin\"\n"
                   "Administrator \"someadmin\" created.\n"
                   "    Administrator: someadmin (with the password you chose).\n"
                   "    Everything is in /Users/some\\one/printfarm. Your data is in /Users/some\\one/printfarm/data: keep it.\n"
                   "Error: mounts denied: /run/desktop/mnt/host/c/Users/some\\one/printfarm/data\n"
                   "Error: cannot open /home/some\\one/x and /Users/some\\oneother/y\n"
                   "Mounted /Users/some\\one. (C:/Users/some\\one)\tand /Users/some\\one,\r\n"
                   "    From other devices: http://192.0.2.1:8000\n")
    out = subprocess.run(["sh", "-c", awk + f' "{src}"'], capture_output=True, text=True, timeout=10,
                         env={**os.environ, "HOME": "/Users/some\\one", "LOGDIR": str(logdir)}).stdout
    assert "someadmin" not in out and "192.0.2.1" not in out
    assert "some\\one/" not in out and "/Users/some\\oneother/y" in out  # a segment, not part of another name
    assert "Everything is in ~/printfarm. Your data is in ~/printfarm/data: keep it." in out
    assert "/run/desktop/mnt/host/c/Users/~/printfarm/data" in out and "/home/~/x" in out
    assert "Mounted ~. (C:/Users/~)\tand ~," in out  # the end of a path, before . ) tab , or \\r
    assert '==> Making the administrator [name left out]' in out and "Administrator [name left out] created." in out
    assert "Administrator: [name left out] (with the password you chose)." in out
    assert sh.count("ask_admin_name; keep_admin") == 2  # after each time the name is asked
    ps = (ROOT / "packaging" / "docker" / "install-docker.ps1").read_text()
    log = ps[ps.index("$marks = @("):ps.index("if ($failed) { throw $failed }")]
    assert "if ($marks.Count -ge 3) {" in log and log.index("if ($marks.Count -ge 3) {") < log.index("Add-Content")
    for t in ("^(Username|RunAs User|Machine|Host Application):", "[regex]::Escape($HOME)", "-replace $homeRx, '~'",
              "'(?i)([\\\\/]Users[\\\\/])' + [regex]::Escape((Split-Path -Leaf $HOME))", "-replace $leafRx, '$1~'",
              ".Replace(\"`\"$adminName`\"\", '[name left out]')", "From other devices:"):
        assert t in log, t
    assert "[Aa]dministrator" not in log  # the lines are kept, the name replaced


def test_the_windows_log_gets_dockers_own_output(tmp_path):
    """Quality review 2026-12-20, N3: Windows PowerShell 5.1's transcript misses what native commands print, so the
    docker calls that take long or fail (load, pull) go through Out-Host."""
    ps = (ROOT / "packaging" / "docker" / "install-docker.ps1").read_text()
    assert "docker load -i $s.Tar | Out-Host" in ps and "docker load -i $star | Out-Host" in ps
    assert "docker load -i $archive | Out-Host" in ps
    assert "docker compose --profile slicer pull slicer | Out-Host" in ps and "docker compose pull printfarm | Out-Host" in ps
    assert "| Out-Null" not in "".join(l for l in ps.splitlines() if "docker load" in l or " pull " in l)


def test_a_stopped_installation_leaves_no_log_folder_behind(tmp_path):
    """Quality review 2026-12-20, second round L1: Ctrl-C under dash (and ksh) removes the folder with the unfiltered
    log and the administrator's name, as a normal run does."""
    sh = (ROOT / "packaging" / "docker" / "install-docker.sh").read_text()
    wrap = sh[sh.index("LOGDIR=$(mktemp -d"):]
    wrap = wrap[:wrap.rindex('main "$@"')]
    tmp = tmp_path / "t"
    tmp.mkdir()
    for shell in ("dash", "ksh"):
        if not Path(f"/bin/{shell}").exists():
            continue
        script = (f'DIR={tmp_path}/pf\nmain() {{ printf "x\\n" > "$LOGDIR/admin"; echo started; sleep 30; }}\n' + wrap)
        p = subprocess.Popen([f"/bin/{shell}", "-c", script], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                             env={**os.environ, "TMPDIR": str(tmp)}, start_new_session=True)
        assert p.stdout.readline().strip() == b"started"
        os.killpg(p.pid, 2)  # Ctrl-C reaches the whole group
        p.wait(timeout=10)
        assert p.returncode == 130, shell
        assert list(tmp.iterdir()) == [], shell
        # and a normal run ends with the folder gone and its own exit code
        p = subprocess.run([f"/bin/{shell}", "-c", f'DIR={tmp_path}/pf\nmain() {{ echo ok; }}\n' + wrap],
                           capture_output=True, env={**os.environ, "TMPDIR": str(tmp)}, timeout=10)
        assert p.returncode == 0 and list(tmp.iterdir()) == [], shell
