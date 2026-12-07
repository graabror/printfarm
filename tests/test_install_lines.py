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
    for page, wanted in (("install-linux.md", "wget -O printfarm-installer.sh"),
                         ("install-docker.md", "install-docker.sh | sh"),
                         ("install-docker.md", "install-docker.ps1 | iex"),
                         ("install-usb.md", "sudo sh /media/*/*/printfarm-installer.sh")):
        in_readme = [c for c in readme if wanted in c]
        assert len(in_readme) == 1, (wanted, in_readme)
        assert in_readme[0] in commands(OPS / page), f"{page} does not show the README's line: {in_readme[0]}"


def test_every_address_in_an_install_line_points_at_a_file_we_ship():
    release_files = {"printfarm-installer.sh", "Printfarm-guide.pdf"}  # packaging/usb/build.py, fixed names
    for doc in (ROOT / "README.md", OPS / "install-linux.md", OPS / "install-docker.md", OPS / "install-usb.md"):
        text = doc.read_text(encoding="utf-8")
        for path in re.findall(re.escape(RAW) + r"([\w./-]+)", text):
            assert (ROOT / path).is_file(), f"{doc.name}: {path} is not in the repository"
        for name in re.findall(re.escape(LATEST) + r"([\w.-]+)", text):
            assert name in release_files, f"{doc.name}: {name} is not a fixed file name in a release"


def test_the_usb_line_is_the_one_in_the_printed_guide():
    guide = (ROOT / "packaging" / "usb" / "guide.html").read_text(encoding="utf-8")
    assert "sudo sh /media/*/*/printfarm-installer.sh" in guide


def _fake(bin_dir: Path, name: str, body: str) -> None:
    p = bin_dir / name
    p.write_text("#!/bin/sh\n" + body, encoding="utf-8")
    p.chmod(p.stat().st_mode | stat.S_IXUSR)


def _run_installer(tmp_path: Path, port: int, extra_env: dict) -> subprocess.CompletedProcess:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    log = tmp_path / "docker.log"
    _fake(bin_dir, "docker", f'echo "$*" >> "{log}"\n'
                             'case "$*" in "compose version --short") echo "${FAKE_COMPOSE:-v2.27.0}" ;;\n'
                             '  "ps -a"*) [ -z "${FAKE_ELSEWHERE:-}" ] || echo "$FAKE_ELSEWHERE" ;; esac\n')
    _fake(bin_dir, "sudo", f'echo "sudo $*" >> "{log}"\n')
    env = {**os.environ, "PATH": f"{bin_dir}:{os.environ['PATH']}", "HOME": str(tmp_path / "home"),
           "PRINTFARM_INSTALL_SOURCE": (ROOT / "packaging" / "docker").as_uri(),
           "PRINTFARM_HOST_PORT": str(port), **extra_env}
    (tmp_path / "home").mkdir(exist_ok=True)
    script = (ROOT / "packaging" / "docker" / "install-docker.sh").read_text(encoding="utf-8")
    return subprocess.run(["sh"], input=script, env=env, capture_output=True, text=True, timeout=180)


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
    finally:
        srv.shutdown()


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

    (folder / "compose.yaml").unlink()
    (tmp_path / "docker.log").unlink()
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
                 "installed from files", "from another folder"):
        assert text in sh and text in ps, text
    ghcr = (ROOT / "packaging" / "docker" / "compose.ghcr.yaml").read_text(encoding="utf-8")
    assert '"${PRINTFARM_HOST_PORT:-8000}:8000"' in ghcr
