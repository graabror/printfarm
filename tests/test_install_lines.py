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


def _fake(bin_dir: Path, name: str, body: str) -> None:
    p = bin_dir / name
    p.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    p.chmod(p.stat().st_mode | stat.S_IXUSR)


def _run_installer(tmp_path: Path, port: int, extra_env: dict, args=()) -> subprocess.CompletedProcess:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    log = tmp_path / "docker.log"
    # docker: logs each call, and whether the administrator's password reached it; "info" fails without sudo when
    # FAKE_NEED_SUDO is set; "has-admin" answers FAKE_HAS_ADMIN (no administrator by default).
    _fake(bin_dir, "docker", f'echo "$* ${{PRINTFARM_ADMIN_PASSWORD:+[pw]}}" >> "{log}"\n'
                             'case "$*" in "compose version --short") echo "${FAKE_COMPOSE:-v2.27.0}" ;;\n'
                             '  info) if [ -n "${FAKE_NEED_SUDO:-}" ] && [ -z "${FAKE_SUDO:-}" ]; then exit 1; fi ;;\n'
                             '  *has-admin*) exit "${FAKE_HAS_ADMIN:-1}" ;;\n'
                             '  "info --format"*) echo "${FAKE_ARCH:-aarch64}" ;;\n'
                             '  "image inspect"*) [ -f "${FAKE_IMAGE:-/nonexistent}" ] && cat "$FAKE_IMAGE" && exit 0; exit 1 ;;\n'
                             '  "image rm"*) rm -f "$FAKE_IMAGE" ;;\n'
                             '  "compose --profile slicer pull slicer") echo "$FAKE_PULL_ID" > "$FAKE_IMAGE" ;;\n'
                             '  "ps -a"*) [ -z "${FAKE_ELSEWHERE:-}" ] || echo "$FAKE_ELSEWHERE" ;; esac\n')
    # sudo: drops the environment as the real one does, except what --preserve-env names; runs docker, logs the rest
    _fake(bin_dir, "sudo", f'echo "sudo $*" >> "{log}"\n'
                           'keep=; case "$1" in --preserve-env=*) keep=${1#--preserve-env=}; shift ;; esac\n'
                           '[ "$keep" = PRINTFARM_ADMIN_PASSWORD ] || unset PRINTFARM_ADMIN_PASSWORD\n'
                           '[ "$1" = docker ] && FAKE_SUDO=1 exec "$@"\nexit 0\n')
    if extra_env.get("FAKE_LINUX"):
        _fake(bin_dir, "uname", '[ "$1" = -s ] && echo Linux || /usr/bin/uname "$@"\n')
        _fake(bin_dir, "stat", 'echo 10001\n')
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "HOME": str(tmp_path / "home"),
           "PRINTFARM_INSTALL_SOURCE": (ROOT / "packaging" / "docker").as_uri(),
           "PRINTFARM_HOST_PORT": str(port), **extra_env}
    (tmp_path / "home").mkdir(exist_ok=True)
    script = (ROOT / "packaging" / "docker" / "install-docker.sh").read_text(encoding="utf-8")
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
    default. Piped with no terminal it takes the default (only from outside) and says so; with the choices given in
    the environment it makes the administrator in the container. A second run asks nothing."""
    srv = http.server.HTTPServer(("127.0.0.1", 0), _Health)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        port = srv.server_address[1]
        r = _run_installer(tmp_path, port, {})
        assert r.returncode == 0, r.stdout + r.stderr
        env = (tmp_path / "home" / "printfarm" / "printfarm.env").read_text(encoding="utf-8")
        assert re.findall(r"^PRINTFARM_REQUIRE_LOGIN=.*$", env, re.M) == ["PRINTFARM_REQUIRE_LOGIN=remote"]
        assert "Cannot ask (no keyboard). Using: only from outside." in r.stdout
        assert "No administrator was made. To log in from outside, make one:" in r.stdout
        assert "compose exec printfarm printfarm create-admin" in r.stdout
        (tmp_path / "docker.log").unlink()
        r = _run_installer(tmp_path, port, {})  # an update: printfarm.env is there, nothing is asked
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
        assert "Administrator: kari" in r.stdout and "Chosen: everyone logs in." in r.stdout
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
        assert "Login: everyone logs in." in r.stdout and "Administrator: kari" in r.stdout
        assert "--preserve-env" not in r.stdout  # what a person is told to type is "sudo docker"

        (tmp_path / "docker.log").unlink()
        r = _run_installer(tmp_path, port, {**pw, "FAKE_HAS_ADMIN": "0"})  # there is one now: nothing is made
        assert r.returncode == 0 and "create-admin" not in (tmp_path / "docker.log").read_text()
        assert "Login: everyone logs in." in r.stdout and "no administrator" not in r.stdout.lower()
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
                 "Enter alone gives 2", "Cannot ask (no keyboard). Using: only from outside.",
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
        assert "The printfarm machine (the computer that will run" in (ROOT / "packaging" / "usb" / tool).read_text()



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
    assert r.returncode != 0 and "removed again" in r.stderr and "image rm" in (other / "docker.log").read_text()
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
