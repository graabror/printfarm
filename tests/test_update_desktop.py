"""Settings › Update on a Mac or a Windows PC with Docker Desktop (operator 2026-12-22): the helper on the computer
reads the USB stick and installs, as printfarm-update does on Linux (docs/operations/update.md)."""
from __future__ import annotations

import json
import os
import re
import subprocess
import tarfile
import threading
import time
from pathlib import Path

from fastapi.testclient import TestClient

from app import updates
from tests.conftest import login
from tests.test_updates import HERE, KEY, PUB, ROOT, _bundle

HELPER = ROOT / "packaging" / "docker" / "files" / "printfarm-update-desktop"
HELPER_PS1 = ROOT / "packaging" / "docker" / "files" / "printfarm-update-desktop.ps1"
NEW = "0.4.0~beta.2.3+gbbb"
NEW_TAG = "0.4.0-beta.2.3-gbbb"

FAKE_DOCKER = r"""#!/bin/sh
echo "$*" >> "$LOG"
case "$*" in
  "info --format {{.Architecture}}") echo x86_64; exit 0 ;;
  "compose exec -T printfarm printfarm update-verify --request") cat "$VERIFY"; exit "${VERIFY_RC:-0}" ;;
  "compose ps -q printfarm") echo cid1; exit 0 ;;
  "compose ps -q slicer") exit 0 ;;
  "inspect -f {{.Image}} cid1") if [ -f "$STATE/up" ]; then echo sha256:new; else echo sha256:old; fi; exit 0 ;;
  "inspect -f {{.State.Health.Status}} cid1") if [ -f "$STATE/up" ]; then echo "${HEALTH:-healthy}"; else echo "${OLD_HEALTH:-healthy}"; fi; exit 0 ;;
  "compose up -d --pull never printfarm") if [ -f "$STATE/latest-new" ] && ! grep -q "^PRINTFARM_TAG=" "$PRINTFARM_DIR/.env" 2>/dev/null; then touch "$STATE/up"; else rm -f "$STATE/up"; fi; exit 0 ;;
  "tag sha256:new ghcr.io/graabror/printfarm:latest") touch "$STATE/latest-new"; exit 0 ;;
  "tag sha256:old ghcr.io/graabror/printfarm:latest") rm -f "$STATE/latest-new"; exit 0 ;;
esac
case "$1 $2" in
  "image inspect") echo sha256:new; exit 0 ;;
  "run --rm") case "$*" in *update-verify*)
      echo "${CHECK_JSON:-{\"version\": \"0.4.0~beta.2.3+gbbb\", \"tag\": \"0.4.0-beta.2.3-gbbb\", \"kind\": \"docker\", \"arch\": \"amd64\", \"image\": \"printfarm-x-amd64.tar\"}}"
      exit "${CHECK_RC:-0}" ;; esac; exit 1 ;;
  "load ") cat > /dev/null; echo "Loaded image: printfarm:${LOAD_TAG:-0.4.0-beta.2.3-gbbb}"; exit 0 ;;
  "images --format") printf 'ghcr.io/graabror/printfarm:0.4.0-beta.2.3-gbbb\nghcr.io/graabror/printfarm:0.4.0-beta.1.90-gaaa\nghcr.io/graabror/printfarm:0.3.0\nghcr.io/graabror/printfarm:latest\nghcr.io/graabror/printfarm:previous\n' ;;
esac
exit 0
"""


def _pkg(folder: Path, **kw) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    return _bundle(folder, **kw)


def _farm(tmp_path: Path, env_lines=("PRINTFARM_TAG=0.4.0-beta.1.90-gaaa",)):
    d = tmp_path / "printfarm"
    for sub in ("approved", "staged"):
        (d / "data" / "updates" / sub).mkdir(parents=True)
    (d / "compose.yaml").write_text((ROOT / "packaging" / "docker" / "compose.ghcr.yaml").read_text())
    if env_lines is not None:
        (d / ".env").write_text("".join(f"{l}\n" for l in env_lines))
    (d / "printfarm-update-desktop").write_text(HELPER.read_text())
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    for name, body in (("docker", FAKE_DOCKER), ("sleep", "#!/bin/sh\nexit 0\n")):
        (bin_ / name).write_text(body)
        (bin_ / name).chmod(0o755)
    state = tmp_path / "state"
    state.mkdir()
    return d, bin_, state


def _run(tmp_path, d, bin_, state, **env):
    e = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "LOG": str(tmp_path / "log"), "STATE": str(state),
         "PRINTFARM_DIR": str(d), "VERIFY": str(tmp_path / "verify"), **env}
    p = subprocess.run(["sh", str(d / "printfarm-update-desktop")], env=e, capture_output=True, text=True, timeout=60)
    log = (tmp_path / "log").read_text() if (tmp_path / "log").exists() else ""
    return p, log


def _stick(vols: Path, name="STICK"):
    s = vols / name / "printfarm-update"
    s.mkdir(parents=True)
    return s


# --- the helper on a Mac ----------------------------------------------------------------------------------------
def test_helper_copies_only_the_update_file_for_this_processor_and_keeps_the_slicer_out_of_the_apps_reach(tmp_path):
    d, bin_, state = _farm(tmp_path)
    vols = tmp_path / "Volumes"
    s = _stick(vols)
    good = _pkg(tmp_path / "a", version=NEW)
    (s / good.name).write_bytes(good.read_bytes())
    other = _pkg(tmp_path / "b", version=NEW, arch="arm64")
    (s / other.name).write_bytes(other.read_bytes())
    (s.parent / "slicer").mkdir()
    (s.parent / "slicer" / "printfarm-slicer-1.0.14-amd64.tar").write_bytes(b"slicer")
    (s.parent / "slicer" / "printfarm-slicer-1.0.14-arm64.tar").write_bytes(b"other slicer")
    (s.parent / "third-party").mkdir()
    (s.parent / "third-party" / "OrcaSlicer_Linux_AppImage_V2.5.2.AppImage").write_bytes(b"orca")
    (d / "slicer-data").mkdir()
    os.symlink("/", vols / "Macintosh HD")  # the Mac's own disk is a link under /Volumes
    (d / "data" / "updates" / "approved" / "usb.json").write_text(json.dumps({"id": "abc123", "by": "admin"}))
    p, log = _run(tmp_path, d, bin_, state, PRINTFARM_USB_ROOT=str(vols))
    assert p.returncode == 0, p.stdout + p.stderr
    usb = d / "data" / "updates" / "usb"
    assert sorted(x.name for x in usb.iterdir()) == ["done.json", good.name]
    assert (usb / good.name).read_bytes() == good.read_bytes()
    done = json.loads((usb / "done.json").read_text())
    assert done == {"id": "abc123", "sticks": 1, "files": 1, "other": other.name,
                    "slicer": "printfarm-slicer-1.0.14-amd64.tar", "detail": ""}
    assert (d / ".update-work" / "slicer" / "printfarm-slicer-1.0.14-amd64.tar").read_bytes() == b"slicer"
    assert not list((d / ".update-work" / "slicer").glob("*arm64*"))
    # The OrcaSlicer waits beside the slicer file, out of the app's reach, until the pinned slicer is switched to
    assert (d / ".update-work" / "slicer" / "OrcaSlicer_Linux_AppImage_V2.5.2.AppImage").read_bytes() == b"orca"
    assert not list((d / "slicer-data").iterdir())
    assert not (d / "data" / "updates" / "approved" / "usb.json").exists()
    assert json.loads((d / "data" / "updates" / "helper.json").read_text()) == {"slicer": 1, "desktop": 1}
    assert not (d / ".update-lock").exists()


def test_helper_never_follows_a_link_on_the_stick_or_in_the_apps_folder(tmp_path):
    d, bin_, state = _farm(tmp_path)
    vols = tmp_path / "Volumes"
    s = _stick(vols)
    secret = tmp_path / "secret.txt"
    secret.write_text("not for the app")
    os.symlink(secret, s / f"printfarm-update-{NEW}-docker-amd64.tar")
    usb = d / "data" / "updates" / "usb"
    usb.mkdir()
    os.symlink(tmp_path / "elsewhere", usb / f"printfarm-update-{NEW}-docker-amd64.tar")
    (d / "data" / "updates" / "approved" / "usb.json").write_text(json.dumps({"id": "77"}))
    p, _ = _run(tmp_path, d, bin_, state, PRINTFARM_USB_ROOT=str(vols))
    assert p.returncode == 0, p.stdout + p.stderr
    assert json.loads((usb / "done.json").read_text())["files"] == 0
    # The link the app put there is neither followed nor deleted: the app empties its own folder (take_usb)
    assert not (tmp_path / "elsewhere").exists()
    assert (usb / f"printfarm-update-{NEW}-docker-amd64.tar").is_symlink()
    # A link in place of the app's folder: nothing at all is done
    (d / "data" / "updates" / "approved" / "usb.json").write_text(json.dumps({"id": "78"}))
    for x in usb.iterdir():
        x.unlink()
    usb.rmdir()
    os.symlink(tmp_path, usb)
    p, _ = _run(tmp_path, d, bin_, state, PRINTFARM_USB_ROOT=str(vols))
    assert p.returncode == 1 and "is a link" in p.stderr


def _approved(tmp_path, d):
    b = _pkg(tmp_path / "pkg", version=NEW)
    (d / "data" / "updates" / "staged" / b.name).write_bytes(b.read_bytes())
    (d / "data" / "updates" / "approved" / "request.json").write_text("{}")
    (tmp_path / "verify").write_text(f"FILE=updates/staged/{b.name}\nBACKUP=backups/preupdate-1.zip\nTAG={NEW_TAG}\n"
                                     f"KIND=docker\nPAYLOAD=printfarm-x-amd64.tar\nVERSION={NEW}\n")
    (d / "data" / "backups").mkdir()
    (d / "data" / "backups" / "preupdate-1.zip").write_bytes(b"zip")


def test_helper_installs_the_checked_copy_as_latest_and_holds_no_version(tmp_path):
    """As an install from a stick: the new image is :latest, and a PRINTFARM_TAG in .env is
    taken out, so docker compose pull brings the newest version afterwards."""
    d, bin_, state = _farm(tmp_path, env_lines=("PRINTFARM_HOST_PORT=8080", "PRINTFARM_TAG=0.4.0-beta.1.90-gaaa"))
    _approved(tmp_path, d)
    p, log = _run(tmp_path, d, bin_, state)
    st = json.loads((d / "data" / "updates" / "status.json").read_text())
    assert st["state"] == "ok" and st["version"] == NEW, p.stdout + p.stderr
    assert "PRINTFARM_TAG=0.4.0-beta.1.90-gaaa was taken out of .env" in st["detail"]
    assert (d / ".env").read_text() == "PRINTFARM_HOST_PORT=8080\n"
    assert (d / ".env.before-update").read_text() == "PRINTFARM_HOST_PORT=8080\nPRINTFARM_TAG=0.4.0-beta.1.90-gaaa\n"
    assert "tag sha256:old ghcr.io/graabror/printfarm:previous" in log
    assert "tag sha256:new ghcr.io/graabror/printfarm:latest" in log  # by the ID of the image the package carried
    # Checked by a new container from the image that runs, without a network, from the copy in .update-work
    check = next(ln for ln in log.splitlines() if "update-verify /staged/package.tar" in ln)
    assert "--network none" in check and "sha256:old" in check and str(d / ".update-work") in check
    assert f"tag sha256:new ghcr.io/graabror/printfarm:{NEW_TAG}" in log and "compose up -d --pull never printfarm" in log
    assert "rmi ghcr.io/graabror/printfarm:0.3.0" in log  # the one before the previous, never the previous or latest
    for keep in ("0.4.0-beta.1.90-gaaa", "latest", "previous", NEW_TAG):
        assert f"rmi ghcr.io/graabror/printfarm:{keep}" not in log, keep
    assert not (d / "data" / "updates" / "approved" / "request.json").exists()
    assert not list((d / ".update-work").glob("update.*"))  # the copy is gone afterwards


def test_helper_refuses_a_package_the_check_rejects_and_changes_nothing(tmp_path):
    d, bin_, state = _farm(tmp_path)
    _approved(tmp_path, d)
    p, log = _run(tmp_path, d, bin_, state, CHECK_RC="1")
    st = json.loads((d / "data" / "updates" / "status.json").read_text())
    assert st["state"] == "failed" and "did not pass the check" in st["detail"], p.stdout + p.stderr
    assert "load" not in log.split() and "compose up" not in log
    assert (d / ".env").read_text() == "PRINTFARM_TAG=0.4.0-beta.1.90-gaaa\n"
    assert "printfarm:latest" not in log


def test_helper_rolls_back_latest_to_the_previous_image_and_the_backup(tmp_path):
    d, bin_, state = _farm(tmp_path, env_lines=None)  # installed as "latest", without .env
    _approved(tmp_path, d)
    p, log = _run(tmp_path, d, bin_, state, HEALTH="starting")
    st = json.loads((d / "data" / "updates" / "status.json").read_text())
    assert st["state"] == "rolled_back" and "Back on the previous version" in st["detail"], p.stdout + p.stderr
    assert not (d / ".env").exists()
    lines = log.splitlines()
    back = lines.index("tag sha256:old ghcr.io/graabror/printfarm:latest")
    assert back > lines.index("tag sha256:new ghcr.io/graabror/printfarm:latest")
    assert "printfarm restore /data/backups/preupdate-1.zip --yes" in log


def test_the_helper_is_set_up_without_root_and_keeps_to_the_rules():
    sh = HELPER.read_text()
    code = "\n".join(ln for ln in sh.splitlines() if not ln.lstrip().startswith("#"))
    assert "eval " not in code and "sudo" not in code
    assert "update-verify /staged/package.tar" in code and "--network none" in code and "set -C" in code
    assert "launchctl bootstrap" in code and "WatchPaths" in code
    ps1 = HELPER_PS1.read_text()
    code = "\n".join(ln for ln in ps1.splitlines() if not ln.lstrip().startswith("#"))
    assert "Invoke-Expression" not in code and "iex " not in code and "RunAs" not in code
    assert "update-verify /staged/package.tar" in code and "--network none" in code and "Is-Link" in code
    assert "GetFolderPath('Startup')" in code and 'printfarm-update-*-docker-$($script:Arch).tar' in code
    # The two say the same to the app
    for key in ("done.json", "printfarm:latest", ":previous", "approved/usb.json"):
        assert key in sh and key.replace("/", "\\") in ps1, key
    assert '"desktop": 1' in sh and "desktop = 1" in ps1


def test_the_installers_set_up_the_helper_and_the_build_carries_it():
    sh = (ROOT / "packaging" / "docker" / "install-docker.sh").read_text()
    assert "setup_helper" in sh and "printfarm-update-desktop install" in sh
    ps1 = (ROOT / "packaging" / "docker" / "install-docker.ps1").read_text()
    assert "Setup-Helper $source $stick" in ps1 and "-Install" in ps1
    build = (ROOT / "packaging" / "docker" / "build.py").read_text()
    assert '"printfarm-update-desktop", "printfarm-update-desktop.ps1"' in build


# --- the app ----------------------------------------------------------------------------------------------------
def _app(tmp_path, monkeypatch, helper=True):
    from app.backup import Backups
    from app.web.app import create_app
    from tests.conftest import FakeClock, Services, make_manager
    monkeypatch.setenv("PRINTFARM_UPDATE_MODE", "pull")
    monkeypatch.setattr(updates, "public_key", lambda: PUB)
    monkeypatch.setattr(updates, "installed", lambda: dict(HERE))
    services = Services(str(tmp_path / "data" / "printfarm.sqlite3"))
    data = Path(services.auth.db.path).parent
    if helper:
        (data / "updates").mkdir(parents=True, exist_ok=True)
        (data / "updates" / "helper.json").write_text('{"slicer": 1, "desktop": 1}\n')
    m, _ = make_manager(FakeClock())
    app = create_app(m, services.auth, services.repo, start_manager=False,
                     backups=Backups(data, Path(services.auth.db.path), data / "secret.key", "t"))
    return app, data


def _helper_answers(data: Path, files, other="", sticks=1, slicer=""):
    """Stands in for the helper on the computer: answers the first request that comes."""
    def run():
        req = data / "updates" / "approved" / "usb.json"
        for _ in range(400):
            if req.exists():
                rid = json.loads(req.read_text())["id"]
                req.unlink()
                usb = data / "updates" / "usb"
                usb.mkdir(exist_ok=True)
                for f in files:
                    (usb / f.name).write_bytes(f.read_bytes())
                (usb / "done.json").write_text(json.dumps({"id": rid, "sticks": sticks, "files": len(files),
                                                           "other": other, "slicer": slicer, "detail": ""}))
                return
            time.sleep(0.02)
    t = threading.Thread(target=run, daemon=True)
    t.start()
    return t


def test_with_the_helper_a_desktop_install_takes_a_signed_file_from_the_usb_stick(tmp_path, monkeypatch):
    app, data = _app(tmp_path, monkeypatch)
    good = _pkg(tmp_path / "a", version=NEW)
    with TestClient(app) as c:
        login(c)
        page = c.get("/admin/update").text
        assert 'action="/admin/update/usb"' in page and 'name="bundle"' in page
        assert "docker compose pull brings the newest version again" in page and "Update with docker compose" not in page
        tok = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
        t = _helper_answers(data, [good], other=f"printfarm-update-{NEW}-docker-arm64.tar",
                            slicer="printfarm-slicer-1.0.14-amd64.tar")
        r = c.post("/admin/update/usb", data={"csrf": tok})
        t.join()
        assert r.status_code == 200, r.text
        assert good.name in r.text and "Not for this computer: it needs the file for amd64." in r.text
        assert "printfarm-slicer-1.0.14-amd64.tar was found too" in r.text
        assert (data / "updates" / "staged" / good.name).is_file()
        assert [x.name for x in (data / "updates" / "usb").iterdir()] == []  # taken, and the folder emptied
        r = c.post("/admin/update/install", data={"csrf": tok, "file": good.name})
        assert r.status_code == 200 and json.loads((data / "updates" / "approved" / "request.json").read_text())["version"] == NEW


def test_an_unsigned_file_from_the_stick_is_refused(tmp_path, monkeypatch):
    app, data = _app(tmp_path, monkeypatch)
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    bad = _pkg(tmp_path / "a", version=NEW, key=Ed25519PrivateKey.generate())  # not the release key
    junk = tmp_path / "j" / "printfarm-update-0.4.0~beta.2.4-docker-amd64.tar"
    junk.parent.mkdir()
    with tarfile.open(junk, "w") as t:
        info = tarfile.TarInfo("release.json")
        info.size = 2
        import io
        t.addfile(info, io.BytesIO(b"{}"))
    with TestClient(app) as c:
        login(c)
        tok = re.search(r'name="csrf" value="([^"]+)"', c.get("/admin/update").text).group(1)
        th = _helper_answers(data, [bad, junk])
        r = c.post("/admin/update/usb", data={"csrf": tok})
        th.join()
        assert r.status_code == 200 and r.text.count('class="chip bad"') >= 2, r.text
        assert not list((data / "updates" / "staged").glob("*.tar"))


def test_without_an_answer_from_the_helper_the_page_says_what_to_do(tmp_path, monkeypatch):
    import app.web.app as web
    monkeypatch.setattr(web, "USB_WAIT_S", 0.3)
    app, data = _app(tmp_path, monkeypatch)
    with TestClient(app) as c:
        login(c)
        tok = re.search(r'name="csrf" value="([^"]+)"', c.get("/admin/update").text).group(1)
        r = c.post("/admin/update/usb", data={"csrf": tok})
        assert r.status_code == 504 and "The update helper on this computer did not answer" in r.text
        assert not (data / "updates" / "approved" / "usb.json").exists()


def test_no_stick_found_is_said_plainly(tmp_path, monkeypatch):
    app, data = _app(tmp_path, monkeypatch)
    with TestClient(app) as c:
        login(c)
        tok = re.search(r'name="csrf" value="([^"]+)"', c.get("/admin/update").text).group(1)
        th = _helper_answers(data, [], sticks=0)
        r = c.post("/admin/update/usb", data={"csrf": tok})
        th.join()
        assert r.status_code == 200 and "Found no USB stick on this computer" in r.text


def test_without_the_helper_a_ghcr_install_is_as_before(tmp_path, monkeypatch):
    app, data = _app(tmp_path, monkeypatch, helper=False)
    with TestClient(app) as c:
        login(c)
        page = c.get("/admin/update").text
        assert "docker compose pull" in page and 'name="bundle"' not in page and "/admin/update/usb" not in page
        tok = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
        assert c.post("/admin/update/usb", data={"csrf": tok}).status_code == 409
        assert not (data / "updates" / "approved" / "usb.json").exists()


# --- review round 2026-12-22 (Kvalitet) -------------------------------------------------------------------------
SWAP_DD = r"""#!/bin/sh
# Stands in for the app swapping data/updates/usb for a link while the helper copies from the stick (M1)
if [ -n "${SWAP_TO:-}" ] && [ ! -L "$PRINTFARM_DIR/data/updates/usb" ]; then
  mv "$PRINTFARM_DIR/data/updates/usb" "$PRINTFARM_DIR/data/updates/usb.real"
  ln -s "$SWAP_TO" "$PRINTFARM_DIR/data/updates/usb"
fi
exec /bin/dd "$@"
"""


def test_helper_writes_nowhere_else_when_the_usb_folder_is_swapped_for_a_link_after_the_check(tmp_path):
    d, bin_, state = _farm(tmp_path)
    (bin_ / "dd").write_text(SWAP_DD)
    (bin_ / "dd").chmod(0o755)
    vols = tmp_path / "Volumes"
    s = _stick(vols)
    good = _pkg(tmp_path / "a", version=NEW)
    (s / good.name).write_bytes(good.read_bytes())
    victim = tmp_path / "victim"
    victim.mkdir()
    (victim / "keep.txt").write_text("the user's own file")
    usb = d / "data" / "updates" / "usb"
    usb.mkdir()
    (usb / "left.txt").write_text("from before")
    (d / "data" / "updates" / "approved" / "usb.json").write_text(json.dumps({"id": "abc"}))
    p, _ = _run(tmp_path, d, bin_, state, PRINTFARM_USB_ROOT=str(vols), SWAP_TO=str(victim))
    assert p.returncode == 0, p.stdout + p.stderr
    assert usb.is_symlink()  # the swap happened, after the helper had checked the folder
    assert "is no longer the real folder" in p.stderr
    assert sorted(x.name for x in victim.iterdir()) == ["keep.txt"]
    assert (victim / "keep.txt").read_text() == "the user's own file"
    # Nothing in the real folder was deleted by the helper either: the app empties it (take_usb)
    assert (d / "data" / "updates" / "usb.real" / "left.txt").exists()


def test_helper_deletes_nothing_in_the_usb_folder(tmp_path):
    d, bin_, state = _farm(tmp_path)
    vols = tmp_path / "Volumes"
    _stick(vols)
    usb = d / "data" / "updates" / "usb"
    usb.mkdir()
    (usb / "left.txt").write_text("x")
    (d / "data" / "updates" / "approved" / "usb.json").write_text(json.dumps({"id": "abd"}))
    p, _ = _run(tmp_path, d, bin_, state, PRINTFARM_USB_ROOT=str(vols))
    assert p.returncode == 0, p.stdout + p.stderr
    assert sorted(x.name for x in usb.iterdir()) == ["done.json", "left.txt"]


def test_helper_says_plainly_when_docker_is_not_found(tmp_path):
    d, bin_, state = _farm(tmp_path)
    (bin_ / "docker").unlink()
    # This copy looks for Docker Desktop's docker nowhere real, so the test is the same with Docker Desktop installed
    (d / "printfarm-update-desktop").write_text(HELPER.read_text().replace(
        "/usr/local/bin:/opt/homebrew/bin:", "/nonexistent/a:/nonexistent/b:").replace(
        "/Applications/Docker.app/Contents/Resources/bin", "/nonexistent/c"))
    (d / "data" / "updates" / "approved" / "request.json").write_text("{}")
    # The system's tools without docker, and no system folder on PATH: a machine with docker in /usr/bin (the public
    # CI's Ubuntu runner) otherwise found it (1.0.27)
    sysbin = tmp_path / "sysbin"
    sysbin.mkdir()
    for folder in ("/usr/bin", "/bin", "/usr/sbin", "/sbin"):
        for tool in (Path(folder).iterdir() if Path(folder).is_dir() else ()):
            if tool.name != "docker" and not (sysbin / tool.name).exists() and os.access(tool, os.X_OK):
                (sysbin / tool.name).symlink_to(tool)
    e = {"PATH": f"{bin_}:{sysbin}", "HOME": str(tmp_path / "home"), "LOG": str(tmp_path / "log"),
         "STATE": str(state), "PRINTFARM_DIR": str(d)}
    p = subprocess.run([str(sysbin / "sh"), str(d / "printfarm-update-desktop")], env=e, capture_output=True,
                       text=True, timeout=60)
    assert p.returncode == 1
    st = json.loads((d / "data" / "updates" / "status.json").read_text())
    assert st["state"] == "failed" and "found no docker command" in st["detail"]
    assert not (d / "data" / "updates" / "approved" / "request.json").exists()
    assert '${HOME:-/nonexistent}/.docker/bin' in HELPER.read_text()


def test_the_review_fixes_hold_in_both_helpers_and_the_installer():
    sh = HELPER.read_text()
    code = "\n".join(ln for ln in sh.splitlines() if not ln.lstrip().startswith("#"))
    assert 'pwd -P)" = "$REALDIR/$_d"' in code and 'in_dir "$UPD/usb" put done.json' in code
    assert 'rm -f "$f"; done' not in code  # no delete loop in the app's folder
    assert 'cp "$a"' not in code and 'safe_copy "$a" "$WORK/slicer/$an.part"' in code
    ps1 = HELPER_PS1.read_text()
    code = "\n".join(ln for ln in ps1.splitlines() if not ln.lstrip().startswith("#"))
    assert "catch [Threading.AbandonedMutexException] { $got = $true }" in code
    assert "Win32_Process" in code and "*printfarm-update-desktop.ps1*" in code
    assert "[IO.FileMode]::CreateNew" in code and "WriteAllText($part" not in code and "WriteAllText($h" not in code
    assert 'WriteAllText("$mark' not in code  # helper.json too (second opinion G2)
    usb_scan = code[code.index("function Usb-Scan"):code.index("function Slicer-Step")]
    assert "Remove-Item -Force -ErrorAction SilentlyContinue\n" not in usb_scan.split("$roots")[0]
    assert "Put-File $part (Join-Path $into" in usb_scan and "Copy-Item" not in usb_scan
    # Every write and delete under data\ checks the folders first (G4); limits on a stick (G6)
    for f in ("function Write-Json", "function Hold", "function Remove-Req", "function Put-File"):
        body = code[code.index(f):code.index("\n}", code.index(f))]
        assert "Data-Real" in body, f
    assert "Remove-Item -LiteralPath $req" not in code and "Remove-Item -LiteralPath $sreq" not in code
    assert "$UsbMaxFiles = 4" in code and "Room-For" in usb_scan and "Stick-Files" in usb_scan
    inst = (ROOT / "packaging" / "docker" / "install-docker.sh").read_text()
    helper = inst[inst.index("setup_helper() {"):]
    helper = helper[:helper.index("\n}\n")]
    for step in ('cp "$BUNDLE/printfarm-update-desktop"', "chmod 0755 printfarm-update-desktop.part",
                 "mv printfarm-update-desktop.part printfarm-update-desktop"):
        line = next(ln for ln in helper.splitlines() if step in ln)
        assert "return 0" in line, line


def test_a_timed_out_usb_request_never_withdraws_a_newer_one(tmp_path):
    st = updates.UpdateStore(tmp_path / "updates")
    first = st.ask_usb("a")
    second = st.ask_usb("b")
    st.cancel_usb(first)
    assert json.loads((st.approved / "usb.json").read_text())["id"] == second
    st.cancel_usb(second)
    assert not (st.approved / "usb.json").exists()


def test_while_an_update_is_installed_the_stick_is_not_read(tmp_path, monkeypatch):
    app, data = _app(tmp_path, monkeypatch)
    now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    (data / "updates" / "status.json").write_text(json.dumps({"state": "running", "version": NEW, "at": now, "detail": ""}))
    with TestClient(app) as c:
        login(c)
        tok = re.search(r'name="csrf" value="([^"]+)"', c.get("/admin/update").text).group(1)
        r = c.post("/admin/update/usb", data={"csrf": tok})
        assert r.status_code == 409 and "An update is being installed" in r.text
        assert not (data / "updates" / "approved" / "usb.json").exists()
    # A "running" from a helper stopped long ago does not hold the stick back
    old = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() - 7200))
    (data / "updates" / "status.json").write_text(json.dumps({"state": "running", "version": NEW, "at": old}))
    assert not updates.UpdateStore(data / "updates").installing()


def test_the_slicer_line_shows_only_with_an_update_file_for_this_computer(tmp_path, monkeypatch):
    app, data = _app(tmp_path, monkeypatch)
    with TestClient(app) as c:
        login(c)
        tok = re.search(r'name="csrf" value="([^"]+)"', c.get("/admin/update").text).group(1)
        th = _helper_answers(data, [], other=f"printfarm-update-{NEW}-docker-arm64.tar",
                             slicer="printfarm-slicer-1.0.14-amd64.tar")
        r = c.post("/admin/update/usb", data={"csrf": tok})
        th.join()
        assert r.status_code == 200 and "Not for this computer" in r.text
        assert "was found too" not in r.text


# --- second opinion (2026-12-23): the app may be compromised, the stick may be malicious ---------------------------
def _verify_says(tmp_path, b_name, **over):
    v = {"FILE": f"updates/staged/{b_name}", "BACKUP": "backups/preupdate-1.zip", "TAG": NEW_TAG, "KIND": "docker",
         "PAYLOAD": "printfarm-x-amd64.tar", "VERSION": NEW, **over}
    (tmp_path / "verify").write_text("".join(f"{k}={x}\n" for k, x in v.items()))


def test_helper_refuses_when_the_app_names_another_image_than_the_checked_package(tmp_path):
    """A taken-over app could approve a newer signed package and answer the tag of an older printfarm image still
    on this computer (from the install from a stick): a silent downgrade. The answer must match the package."""
    for over in ({"TAG": "0.3.0"}, {"PAYLOAD": "-rf"}, {"PAYLOAD": "printfarm-y-amd64.tar"}):
        t = tmp_path / str(len(list(tmp_path.iterdir())))
        t.mkdir()
        d, bin_, state = _farm(t)
        _approved(t, d)
        name = next((d / "data" / "updates" / "staged").iterdir()).name
        _verify_says(t, name, **over)
        p, log = _run(t, d, bin_, state)
        st = json.loads((d / "data" / "updates" / "status.json").read_text())
        assert st["state"] == "failed" and "does not match the checked package" in st["detail"], (over, p.stderr)
        assert "load" not in log.split() and "printfarm:latest" not in log and "-rf" not in log


def test_helper_refuses_when_the_loaded_image_is_not_the_one_the_package_names(tmp_path):
    d, bin_, state = _farm(tmp_path)
    _approved(tmp_path, d)
    p, log = _run(tmp_path, d, bin_, state, LOAD_TAG="0.3.0")
    st = json.loads((d / "data" / "updates" / "status.json").read_text())
    assert st["state"] == "failed" and f"is not printfarm:{NEW_TAG}" in st["detail"], p.stdout + p.stderr
    assert "printfarm:latest" not in log and "compose up" not in log


def test_helper_takes_only_one_staged_file_and_a_plain_backup_name(tmp_path):
    for over in ({"FILE": "updates/staged/sub/x.tar"}, {"BACKUP": "backups/../printfarm.sqlite3"},
                 {"BACKUP": "printfarm.sqlite3"}, {"BACKUP": "backups/a/b.zip"}):
        t = tmp_path / str(len(list(tmp_path.iterdir())))
        t.mkdir()
        d, bin_, state = _farm(t)
        _approved(t, d)
        name = next((d / "data" / "updates" / "staged").iterdir()).name
        _verify_says(t, name, **over)
        p, log = _run(t, d, bin_, state)
        st = json.loads((d / "data" / "updates" / "status.json").read_text())
        assert st["state"] == "failed" and "not valid" in st["detail"], (over, p.stderr)
        assert "load" not in log.split()


def test_helper_reports_failed_when_going_back_does_not_finish(tmp_path):
    d, bin_, state = _farm(tmp_path, env_lines=None)
    _approved(tmp_path, d)
    p, log = _run(tmp_path, d, bin_, state, HEALTH="starting", OLD_HEALTH="starting")
    st = json.loads((d / "data" / "updates" / "status.json").read_text())
    assert st["state"] == "failed" and "going back did not finish" in st["detail"], p.stdout + p.stderr
    assert "compose run --rm --no-deps -T --pull never" in log


SWAP_ON_REQUEST = r"""
  "compose exec -T printfarm printfarm update-verify --request")
    mv "$PRINTFARM_DIR/data/updates" "$PRINTFARM_DIR/data/updates.real"
    ln -s "$SWAP_TO" "$PRINTFARM_DIR/data/updates"
    cat "$VERIFY"; exit 0 ;;
"""


def test_helper_writes_and_deletes_nothing_elsewhere_when_data_updates_is_swapped_for_a_link(tmp_path):
    d, bin_, state = _farm(tmp_path)
    _approved(tmp_path, d)
    fake = (bin_ / "docker").read_text().replace('case "$*" in\n', 'case "$*" in' + SWAP_ON_REQUEST, 1)
    (bin_ / "docker").write_text(fake)
    victim = tmp_path / "victim"
    (victim / "approved").mkdir(parents=True)
    for f in ("status.json", "helper.json", "slicer-hold", "approved/request.json"):
        (victim / f).write_text("the user's own")
    p, log = _run(tmp_path, d, bin_, state, SWAP_TO=str(victim))
    assert (d / "data" / "updates").is_symlink(), p.stdout + p.stderr  # the swap happened
    for f in ("status.json", "helper.json", "slicer-hold", "approved/request.json"):
        assert (victim / f).read_text() == "the user's own", f
    assert sorted(x.name for x in victim.iterdir()) == ["approved", "helper.json", "slicer-hold", "status.json"]


def test_a_stick_with_many_update_files_gives_only_a_few(tmp_path):
    d, bin_, state = _farm(tmp_path)
    vols = tmp_path / "Volumes"
    s = _stick(vols)
    good = _pkg(tmp_path / "a", version=NEW)
    for i in range(7):
        (s / f"printfarm-update-0.4.{i}-docker-amd64.tar").write_bytes(good.read_bytes())
    for i in range(30):
        (s / f"printfarm-update-0.4.{i}-docker-arm64.tar").write_bytes(b"x")
    os.symlink(tmp_path, vols / "STICK" / "slicer")  # a folder on the stick that is a link is not read
    (d / "data" / "updates" / "approved" / "usb.json").write_text(json.dumps({"id": "ab"}))
    p, _ = _run(tmp_path, d, bin_, state, PRINTFARM_USB_ROOT=str(vols))
    done = json.loads((d / "data" / "updates" / "usb" / "done.json").read_text())
    assert done["files"] == 4 and "Only the first 4" in done["detail"], p.stderr
    assert len(done["other"].split()) <= 20 and done["slicer"] == ""  # also cut at 400 characters


def test_the_windows_helper_takes_what_it_loads_from_the_checked_package():
    code = "\n".join(ln for ln in HELPER_PS1.read_text().splitlines() if not ln.lstrip().startswith("#"))
    inst = code[code.index("function Install-Update"):code.index("function Pass")]
    assert "$tag = \"$($info.tag)\"; $payload = \"$($info.image)\"" in inst
    assert "$appTag -cne $tag -or $appPayload -cne $payload" in inst and "Value 'VERSION'" not in inst
    assert "-C $stage -- $payload" in inst
    assert '"Loaded image: printfarm:$tag"' in inst and 'Dk-Quiet tag $newId "${Img}:latest"' in inst
    assert inst.count("--pull never") == 3 and "Wait-Healthy $oldImg" in inst and "$restored" in inst
    assert "'^updates/staged/printfarm-update-[A-Za-z0-9._+~-]+\\.tar$'" in inst
    assert "Select-Object -First 200" in code  # docker's output is bounded


def test_a_package_with_too_many_members_or_big_metadata_is_refused_before_its_signature(tmp_path):
    import io
    many = tmp_path / "many.tar"
    with tarfile.open(many, "w") as t:
        for i in range(updates.MAX_MEMBERS + 1):
            info = tarfile.TarInfo(f"f{i}.txt")
            info.size = 1
            t.addfile(info, io.BytesIO(b"x"))
    big = tmp_path / "big.tar"
    with tarfile.open(big, "w") as t:
        for name, size in (("release.json", updates.MAX_META + 1), ("release.sig", 4)):
            info = tarfile.TarInfo(name)
            info.size = size
            t.addfile(info, io.BytesIO(b"x" * size))
    for f in (many, big):
        try:
            updates.inspect(f, PUB)
        except updates.UpdateError as exc:
            assert exc.msg.key == "update.err.format", f
        else:
            raise AssertionError(f"{f.name} was accepted")


def test_an_entry_in_the_usb_folder_that_links_to_a_folder_is_replaced_never_written_into(tmp_path):
    d, bin_, state = _farm(tmp_path)
    vols = tmp_path / "Volumes"
    s = _stick(vols)
    good = _pkg(tmp_path / "a", version=NEW)
    (s / good.name).write_bytes(good.read_bytes())
    victim = tmp_path / "victim"
    victim.mkdir()
    usb = d / "data" / "updates" / "usb"
    usb.mkdir()
    os.symlink(victim, usb / good.name)
    os.symlink(victim, usb / "done.json")
    (d / "data" / "updates" / "approved" / "usb.json").write_text(json.dumps({"id": "ac"}))
    p, _ = _run(tmp_path, d, bin_, state, PRINTFARM_USB_ROOT=str(vols))
    assert p.returncode == 0, p.stdout + p.stderr
    assert list(victim.iterdir()) == []
    assert (usb / good.name).is_file() and not (usb / good.name).is_symlink()
    assert (usb / good.name).read_bytes() == good.read_bytes()
    assert json.loads((usb / "done.json").read_text())["files"] == 1


# --- review round 4 (2026-12-23): the new behaviour of the Mac helper on its own ----------------------------------
def _fn(text: str, name: str) -> str:
    start = text.index(f"\n{name}() {{") + 1
    return text[start:text.index("\n}\n", start) + 3]


def test_read_req_gives_up_on_something_that_never_ends_within_about_2_seconds(tmp_path):
    """A FIFO put in place after the plain-file check: the watchdog stops the read, and the answer is empty."""
    fn = _fn(HELPER.read_text(), "read_req").replace('  [ -f "$1" ] && [ ! -L "$1" ] || return 0\n', "")
    fifo = tmp_path / "usb.json"
    os.mkfifo(fifo)
    work = tmp_path / "work"
    work.mkdir()
    t = time.monotonic()
    p = subprocess.run(["sh", "-c", f'set -eu\nWORK="{work}"\n{fn}\nread_req "{fifo}"; echo "rc=$?"'],
                       capture_output=True, text=True, timeout=20)
    took = time.monotonic() - t
    assert p.stdout == "rc=0\n" and took < 6, (p.stdout, p.stderr, took)
    assert list(work.iterdir()) == []  # nothing left behind
    # A plain request is read as before
    req = tmp_path / "req.json"
    req.write_text('{"id": "ab"}')
    full = _fn(HELPER.read_text(), "read_req")
    p = subprocess.run(["sh", "-c", f'set -eu\nWORK="{work}"\n{full}\nread_req "{req}"'], capture_output=True, text=True,
                       timeout=20)
    assert p.stdout == '{"id": "ab"}'


def test_put_writes_through_update_work_and_never_into_a_linked_folder(tmp_path):
    text = HELPER.read_text()
    fn = _fn(text, "put")
    mvt = "-h" if os.uname().sysname == "Darwin" else "-T"
    here = tmp_path / "updates"
    here.mkdir()
    work = tmp_path / "work"
    work.mkdir()
    victim = tmp_path / "victim"
    victim.mkdir()
    os.symlink(victim, here / "status.json")  # a link to a folder at the name
    os.symlink(victim, here / "status.json.part")  # and where an older helper wrote its .part
    p = subprocess.run(["sh", "-c", f'set -eu\nWORK="{work}" MVT={mvt}\n{fn}\ncd "{here}"\nput status.json \'{{"state": "ok"}}\''],
                       capture_output=True, text=True, timeout=20)
    assert p.returncode == 0, p.stderr
    assert list(victim.iterdir()) == []
    assert (here / "status.json").is_file() and not (here / "status.json").is_symlink()
    assert json.loads((here / "status.json").read_text()) == {"state": "ok"}
    assert list(work.iterdir()) == []  # the file was made in .update-work and moved out
    assert 'mktemp "$WORK/put.XXXXXX"' in fn and '.part' not in fn


def test_the_windows_helper_writes_helper_json_only_when_it_is_missing_or_wrong():
    code = "\n".join(ln for ln in HELPER_PS1.read_text().splitlines() if not ln.lstrip().startswith("#"))
    pas = code[code.index("function Pass"):]
    read = pas.index("$mark = Read-Json (Join-Path $Upd 'helper.json')")
    cond = pas.index("if (-not $mark -or \"$($mark.slicer)\" -ne '1' -or \"$($mark.desktop)\" -ne '1') {")
    write = pas.index("Write-Json (Join-Path $Upd 'helper.json')")
    assert read < cond < write and pas.count("Write-Json (Join-Path $Upd 'helper.json')") == 1
    # The write sits inside that if: the closing brace comes after it
    assert pas.index("}", write) < pas.index("$usb = Join-Path")
