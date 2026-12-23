"""Self-update (step 10): signed packages, checks, approval in Admin and the helper for Docker."""
from __future__ import annotations

import json
import os
import re
import subprocess
import tarfile
from pathlib import Path

import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient

from app import updates
from tests.conftest import login
from tests.test_web import build

ROOT = Path(__file__).resolve().parents[1]
KEY = Ed25519PrivateKey.generate()
PUB = KEY.public_key()
HERE = {"version": "0.4.0~beta.1.90+gaaa", "kind": "docker", "arch": "amd64", "tag": "0.4.0-beta.1.90-gaaa"}


def _bundle(tmp: Path, version="0.4.0~beta.2.3+gbbb", kind="docker", arch="amd64", key=KEY, payload=b"bilde") -> Path:
    img = tmp / f"printfarm-x-{arch}.tar"
    img.write_bytes(payload)
    tag = version.replace("~", "-").replace("+", "-")
    info = {"version": version, "tag": tag, "kind": kind, "arch": arch, "image": img.name, "changelog": "## Nytt"}
    return updates.sign_release(info, {img.name: img}, key, tmp / "out" / f"printfarm-update-{version}-{kind}-{arch}.tar")


def test_signed_bundle_is_accepted(tmp_path):
    info = updates.inspect(_bundle(tmp_path), PUB)
    assert info["version"] == "0.4.0~beta.2.3+gbbb" and info["image"] == "printfarm-x-amd64.tar"
    assert updates.fits(info, HERE) is None


def test_wrong_key_and_tampering_are_refused(tmp_path):
    with pytest.raises(updates.UpdateError) as exc:
        updates.inspect(_bundle(tmp_path, key=Ed25519PrivateKey.generate()), PUB)
    assert exc.value.msg.key == "update.err.signature"
    good = _bundle(tmp_path)
    bad = tmp_path / "bad.tar"
    with tarfile.open(good) as src, tarfile.open(bad, "w") as dst:  # samme release.json, nytt innhold
        for m in src.getmembers():
            data = src.extractfile(m).read()
            if m.name.endswith("amd64.tar"):
                data = b"ondsinnet"
                m.size = len(data)
            import io
            dst.addfile(m, io.BytesIO(data))
    with pytest.raises(updates.UpdateError) as exc:
        updates.inspect(bad, PUB)
    assert exc.value.msg.key == "update.err.checksum"
    junk = tmp_path / "junk.tar"
    junk.write_bytes(b"ikke tar")
    with pytest.raises(updates.UpdateError):
        updates.inspect(junk, PUB)


@pytest.mark.parametrize("change, key", [
    ({"kind": "deb"}, "update.why.kind"),
    ({"arch": "arm64"}, "update.why.arch"),
    ({"version": "0.4.0~beta.1.90+gzzz"}, "update.why.older"),
    ({"version": "0.4.0~beta.1.5"}, "update.why.older"),
])
def test_fits_refuses_wrong_setup_and_downgrade(change, key):
    info = {"version": "0.4.0~beta.2", "kind": "docker", "arch": "amd64", **change}
    assert updates.fits(info, HERE).key == key
    assert updates.fits(info, {**HERE, "kind": "dev"}).key == "update.why.dev"


def test_versions_sort_like_apt():
    c = updates.version_cmp
    assert c("0.4.0~beta.2", "0.4.0~beta.1.200") > 0
    assert c("0.4.0", "0.4.0~beta.9") > 0
    assert c("0.5.0~dev.1", "0.4.9") > 0
    assert c("1.0+gabc", "1.0+gdef") == 0


def test_store_usb_candidates_and_request(tmp_path, monkeypatch):
    monkeypatch.setattr(updates, "public_key", lambda: PUB)
    usb = tmp_path / "usb" / "PINNE" / "printfarm-update"
    usb.mkdir(parents=True)
    b = _bundle(tmp_path)
    (usb / b.name).write_bytes(b.read_bytes())
    store = updates.UpdateStore(tmp_path / "data", usb_dirs=[str(tmp_path / "usb")])
    found = store.scan_usb()
    assert [f["version"] for f in found] == ["0.4.0~beta.2.3+gbbb"]
    assert (usb / b.name).exists()  # the USB stick is not touched
    cands = store.candidates(here=HERE)
    assert cands[0]["why_not"] is None
    req = store.approve(cands[0]["file"], "admin", "backups/preupdate-x.zip", cands[0])
    assert req["file"] == f"staged/{cands[0]['file']}" and store.request()["version"] == "0.4.0~beta.2.3+gbbb"
    with pytest.raises(updates.UpdateError):
        store.approve(cands[0]["file"], "admin", None, cands[0])
    store.cancel()
    assert store.request() is None


def test_admin_page_upload_and_install(tmp_path, monkeypatch):
    import dataclasses
    from app.backup import Backups
    from app.web.app import create_app
    from tests.conftest import FakeClock, Services, make_manager
    monkeypatch.setattr(updates, "public_key", lambda: PUB)
    monkeypatch.setattr(updates, "installed", lambda: dict(HERE))
    services = Services(str(tmp_path / "data" / "printfarm.sqlite3"))
    data = Path(services.auth.db.path).parent
    m, f = make_manager(FakeClock())
    m.sink_for("p1s").session_started()
    from app.domain.status import StatusDelta
    m.sink_for("p1s").update(StatusDelta(state="PRINTING", progress_pct=10.0))
    real = m.configs["p1s"]
    m.configs["p1s"] = dataclasses.replace(real, transport="bambu_lan")  # a real printer is printing
    app = create_app(m, services.auth, services.repo, start_manager=False,
                     backups=Backups(data, Path(services.auth.db.path), data / "secret.key", "t"))
    b = _bundle(tmp_path)
    with TestClient(app) as c:
        login(c)
        c.get("/lang/uk")
        page = c.get("/admin/update")
        assert page.status_code == 200 and "0.4.0~beta.1.90+gaaa" in page.text
        tok = re.search(r'name="csrf" value="([^"]+)"', page.text).group(1)
        r = c.post("/admin/update/upload", data={"csrf": tok}, files={"bundle": (b.name, b.read_bytes(), "application/x-tar")})
        assert r.status_code == 200 and "готова до встановлення" in r.text and "Підпис перевірено" in r.text
        bad = c.post("/admin/update/upload", data={"csrf": tok}, files={"bundle": ("x.tar", b"tull", "application/x-tar")})
        assert bad.status_code == 400 and "Це не файл оновлення printfarm" in bad.text
        name = app.state.updates.candidates()[0]["file"]
        # a real printer that is printing does not block (it continues while the app restarts), but the
        # confirmation mentions it
        assert "Друк триватиме, як раніше (принтерів: 1)" in c.get("/admin/update").text
        r = c.post("/admin/update/install", data={"csrf": tok, "file": name})
        m.configs["p1s"] = real
        assert r.status_code == 200 and "Схвалено." in r.text
        req = app.state.updates.request()
        assert req["backup"].startswith("backups/preupdate-") and (data / req["backup"]).is_file()
        assert "Очікує встановлення" in c.get("/admin/update").text


def test_cli_request_prints_safe_shell_values(tmp_path, monkeypatch, capsys):
    from app import cli
    monkeypatch.setenv("PRINTFARM_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(updates, "public_key", lambda: PUB)
    monkeypatch.setattr(updates, "installed", lambda: dict(HERE))
    store = updates.UpdateStore(tmp_path / "data")
    info = store.add(_bundle(tmp_path), PUB)
    store.approve(info["file"], "admin", "backups/preupdate-1.zip", info)
    assert cli.main(["update-verify", "--request"]) == 0
    out = dict(line.split("=", 1) for line in capsys.readouterr().out.splitlines())
    assert out["KIND"] == "docker" and out["PAYLOAD"] == "printfarm-x-amd64.tar"
    assert out["FILE"] == f"updates/staged/{info['file']}" and out["BACKUP"] == "backups/preupdate-1.zip"
    store.cancel()
    assert cli.main(["update-verify", "--request"]) == 1


GNU_DD = r"""#!PYTHON
# GNU dd's "iflag=nofollow" for the helper's safe_copy, on machines whose dd lacks it (macOS); Linux uses its own dd
import os, sys
a = dict(x.split("=", 1) for x in sys.argv[1:])
fd = os.open(a["if"], os.O_RDONLY | (os.O_NOFOLLOW if "nofollow" in a.get("iflag", "") else 0))
left = int(a.get("count", "0")) * (1 << 20)
with os.fdopen(fd, "rb") as src, open(a["of"], "wb") as dst:
    while left > 0 and (chunk := src.read(min(left, 1 << 20))):
        dst.write(chunk)
        left -= len(chunk)
"""


def add_dd(bin_: Path) -> None:
    """The helper copies with "dd iflag=nofollow" (GNU); give a stand-in where the system dd lacks it."""
    import shutil
    import sys
    p = subprocess.run(["dd", "if=/dev/null", "of=/dev/null", "iflag=nofollow", "status=none"], capture_output=True)
    if p.returncode != 0 or not shutil.which("timeout"):
        (bin_ / "dd").write_text(GNU_DD.replace("PYTHON", sys.executable))
        (bin_ / "dd").chmod(0o755)
        if not shutil.which("timeout"):
            (bin_ / "timeout").write_text('#!/bin/sh\nshift\nexec "$@"\n')
            (bin_ / "timeout").chmod(0o755)


FAKE_DOCKER = r"""#!/bin/sh
echo "$*" >> "$LOG"
case "$1 $2" in
  "compose exec") cat "$VERIFY"; exit "${VERIFY_RC:-0}" ;;
  "compose ps") echo cid1 ;;
  "inspect -f") new=no; grep -q 'printfarm:0.4.0-beta.2.3-gbbb' "$PRINTFARM_DIR/compose.yaml" && new=yes
    case "$*" in *Image*) [ $new = yes ] && echo sha256:new || echo sha256:old ;;
                 *) if [ $new = yes ]; then cat "$HEALTH"; else echo "${OLD_HEALTH:-healthy}"; fi ;; esac ;;
  "image inspect") [ -n "${NO_OLDID:-}" ] || case "$*" in *printfarm:0.4.0-beta.1*) echo sha256:old ;; esac ;;
  "run --rm") case "$*" in *update-verify*)
      echo '{"version": "0.4.0~beta.2.3+gbbb", "tag": "0.4.0-beta.2.3-gbbb", "kind": "docker", "arch": "amd64", "image": "printfarm-x-amd64.tar"}' ;; esac ;;
  "load ") cat > /dev/null; echo "Loaded image: printfarm:${LOAD_TAG:-0.4.0-beta.2.3-gbbb}" ;;
  "images --format") printf 'printfarm:0.4.0-beta.2.3-gbbb\nprintfarm:0.4.0-beta.1\nprintfarm:0.3.0\nprintfarm:0.2.0\nprintfarm:<none>\n' ;;
esac
[ "$1 $2" = "rmi printfarm:0.2.0" ] && exit 1  # still used by a container
case "$*" in *"printfarm restore"*) exit "${RESTORE_RC:-0}" ;; esac
exit 0
"""


@pytest.mark.parametrize("health, state, port", [("healthy", "ok", "8000:8000"), ("starting", "rolled_back", "8000:8000"),
                                                ("healthy", "ok", "8100:8000")])
def test_docker_helper_installs_or_rolls_back(tmp_path, health, state, port):
    d = tmp_path / "farm"
    (d / "data" / "updates" / "approved").mkdir(parents=True)
    (d / "data" / "updates" / "staged").mkdir(parents=True)
    (d / "data" / "backups").mkdir()
    (d / "data" / "backups" / "preupdate-1.zip").write_bytes(b"kopi")
    b = _bundle(tmp_path)
    (d / "data" / "updates" / "staged" / b.name).write_bytes(b.read_bytes())
    (d / "data" / "updates" / "approved" / "request.json").write_text("{}")
    (d / "compose.yaml").write_text("services:\n  printfarm:\n    image: printfarm:0.4.0-beta.1\n    ports:\n"
                                    f'      - "{port}"\n  slicer:\n    image: printfarm-slicer:0.4.0-beta.1\n')
    helper = d / "printfarm-update"
    helper.write_text((ROOT / "packaging" / "docker" / "files" / "printfarm-update").read_text())
    helper.chmod(0o755)
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    for name, body in (("docker", FAKE_DOCKER), ("sleep", "#!/bin/sh\nexit 0\n"), ("flock", "#!/bin/sh\nexit 0\n")):
        (bin_ / name).write_text(body)
        (bin_ / name).chmod(0o755)
    add_dd(bin_)
    (tmp_path / "verify").write_text(f"FILE=updates/staged/{b.name}\nBACKUP=backups/preupdate-1.zip\nVERSION=0.4.0~beta.2.3+gbbb\n"
                                     "TAG=0.4.0-beta.2.3-gbbb\nKIND=docker\nARCH=amd64\nPAYLOAD=printfarm-x-amd64.tar\n")
    (tmp_path / "health").write_text(health + "\n")
    env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "LOG": str(tmp_path / "log"),
           "VERIFY": str(tmp_path / "verify"), "HEALTH": str(tmp_path / "health"), "PRINTFARM_DIR": str(d)}
    p = subprocess.run(["sh", str(helper)], env=env, capture_output=True, text=True)
    st = json.loads((d / "data" / "updates" / "status.json").read_text())
    assert st["state"] == state, p.stdout + p.stderr
    assert not (d / "data" / "updates" / "approved" / "request.json").exists()
    compose = (d / "compose.yaml").read_text()
    log = (tmp_path / "log").read_text()
    assert "printfarm-slicer:0.4.0-beta.1" in compose
    # Only the app is started or fetched: never the slicer, so a farm without internet is never sent to ghcr.io.
    assert all(l.split()[-1] == "printfarm" for l in log.splitlines() if l.startswith(("compose up", "compose pull")))
    if state == "ok":
        assert "image: printfarm:0.4.0-beta.2.3-gbbb" in compose and "load" in log
        # older images go; the one that runs and the previous one stay, and nothing else is touched
        assert [l for l in log.splitlines() if l.startswith("rmi")] == ["rmi printfarm:0.3.0", "rmi printfarm:0.2.0"]
        assert "Older images removed: 1." in st["detail"]
        # The farm's own slicer image from before 1.0.12 is named, never changed (it comes from ghcr.io now).
        assert ("The slicer in compose.yaml is the old one: move it as Help says under "
                "Files that do not fit.") in st["detail"]
        # The port as it was shipped before 1.0.16 becomes IPv4 only (security review 2026-12-10, M3); a port
        # someone changed is left alone.
        if port == "8000:8000":
            assert '      - "0.0.0.0:8000:8000"\n' in compose
            assert st["detail"].endswith("The port is now published on IPv4 only (0.0.0.0:8000:8000), as since 1.0.16.")
        else:
            assert f'      - "{port}"\n' in compose and "IPv4 only" not in st["detail"]
    else:
        assert "image: printfarm:0.4.0-beta.1\n" in compose and "restore /data/backups/preupdate-1.zip --yes" in log
        assert f'      - "{port}"\n' in compose  # the rollback puts the previous compose.yaml back
        assert "rmi" not in log  # nothing is removed when the update did not take




def test_queue_holds_while_update_waits(clock, services, tmp_path, monkeypatch):
    """When an update has been approved, the queue does not start anything new before the new version runs."""
    import asyncio
    from app.domain.jobs import JobService
    calls = []
    fake = type("J", (), {})()
    fake.hold_for_update = lambda: True
    fake.requests = type("R", (), {"tick": lambda self: calls.append("tick")})()
    async def sched():
        calls.append("sched")
    fake.schedule_tick = sched
    fake.cfg = type("C", (), {"reconcile_interval_s": 0.01})()
    async def run():
        t = asyncio.ensure_future(JobService._schedule_loop(fake))
        await asyncio.sleep(0.05)
        t.cancel()
    asyncio.run(run())
    assert calls == []
    fake.hold_for_update = lambda: False
    asyncio.run(run())
    assert "tick" in calls and "sched" in calls


def test_candidates_remember_the_check_until_the_file_changes(tmp_path, monkeypatch):
    """Measured 2026-12-01: the update page checked each package (checksum of the whole file) on every view, and the
    app
        was stuck for 1.5–2.2 s for everyone. Now the result is remembered until the file changes.
    """
    monkeypatch.setattr(updates, "public_key", lambda: PUB)
    store = updates.UpdateStore(tmp_path / "data")
    store._mk()
    b = _bundle(tmp_path)
    dest = store.staged / b.name
    dest.write_bytes(b.read_bytes())
    calls = []
    real = updates.inspect
    monkeypatch.setattr(updates, "inspect", lambda p, key=None: calls.append(p) or real(p, key))
    first = store.candidates(here=HERE)
    assert store.candidates(here=HERE) == first and len(calls) == 1
    first[0]["version"] = "endret"  # the caller cannot change what is remembered
    assert store.candidates(here=HERE)[0]["version"] == "0.4.0~beta.2.3+gbbb"
    dest.write_bytes(b"ikke tar lenger")  # a new size: checked again
    assert store.candidates(here=HERE)[0]["error"].key == "update.err.format" and len(calls) == 2
    store.remove(dest.name)  # removed: nothing is remembered about it
    assert store.candidates(here=HERE) == [] and store._inspected == {}


def test_pull_mode_shows_docker_compose_and_refuses_bundles(tmp_path, monkeypatch):
    """Set up from ghcr.io (compose.ghcr.yaml): the update page shows docker compose pull, and packages are
    rejected.
    """
    from app.backup import Backups
    from app.web.app import create_app
    from tests.conftest import FakeClock, Services, make_manager
    monkeypatch.setenv("PRINTFARM_UPDATE_MODE", "pull")
    monkeypatch.setattr(updates, "public_key", lambda: PUB)
    monkeypatch.setattr(updates, "installed", lambda: dict(HERE))
    services = Services(str(tmp_path / "data" / "printfarm.sqlite3"))
    data = Path(services.auth.db.path).parent
    m, _ = make_manager(FakeClock())
    app = create_app(m, services.auth, services.repo, start_manager=False,
                     backups=Backups(data, Path(services.auth.db.path), data / "secret.key", "t"))
    b = _bundle(tmp_path)
    with TestClient(app) as c:
        login(c)
        c.get("/lang/uk")
        page = c.get("/admin/update")
        assert page.status_code == 200 and "docker compose pull" in page.text and 'name="bundle"' not in page.text
        tok = re.search(r'name="csrf" value="([^"]+)"', page.text).group(1)
        r = c.post("/admin/update/upload", data={"csrf": tok}, files={"bundle": (b.name, b.read_bytes(), "application/x-tar")})
        assert r.status_code == 409 and "оновлюється через docker compose pull" in r.text
        staged = data / "updates" / "staged"
        assert not staged.exists() or not list(staged.glob("*.tar"))  # the package was not added
        assert c.post("/admin/update/install", data={"csrf": tok, "file": b.name}).status_code == 409


def test_publish_plan_for_ghcr(tmp_path):
    """scripts/publish_ghcr.py: one architecture gives one tag, two give a shared tag, and "latest" is not moved
    for a
        build with changes that are not committed.
    """
    import importlib.util
    spec = importlib.util.spec_from_file_location("publish_ghcr", Path(__file__).parent.parent / "scripts" / "publish_ghcr.py")
    pub = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pub)
    one = tmp_path / "printfarm-docker-0.4.0-beta.9.1-gabc"
    one.mkdir()
    (one / "printfarm-0.4.0-beta.9.1-gabc-amd64.tar").write_bytes(b"x")
    assert pub.plan(one, "eier", latest=True) == [
        ["push", str(one / "printfarm-0.4.0-beta.9.1-gabc-amd64.tar"), "ghcr.io/eier/printfarm:0.4.0-beta.9.1-gabc"],
        ["tag", "ghcr.io/eier/printfarm:0.4.0-beta.9.1-gabc", "latest"]]
    (one / "printfarm-slicer-0.4.0-beta.9.1-gabc-amd64.tar").write_bytes(b"x")  # the full one: never uploaded
    assert len(pub.plan(one, "eier", latest=False)) == 1
    # The slicer image carries its own version (packaging/docker/slicer.version), not the app's tag.
    sv = pub.slicer_version()
    (one / f"printfarm-slicer-ghcr-{sv}-amd64.tar").write_bytes(b"x")
    (one / f"printfarm-slicer-ghcr-{sv}-arm64.tar").write_bytes(b"x")
    # The built images are the pinned ones (scripts/slicer_version.py pin); another one is refused (L4).
    pub.local_config_digest = lambda path: "sha256:" + ("a" if path.name.endswith("amd64.tar") else "b") * 64
    pub._slicer_pins = lambda: {"amd64": "sha256:" + "a" * 64, "arm64": "sha256:" + "c" * 64}
    with pytest.raises(SystemExit, match=r"arm64\) is not the pinned image"):
        pub.plan(one, "eier", latest=True)
    pub._slicer_pins = lambda: {}
    with pytest.raises(SystemExit, match="has no pinned image ID"):
        pub.plan(one, "eier", latest=True)
    pub._slicer_pins = lambda: {"amd64": "sha256:" + "a" * 64, "arm64": "sha256:" + "b" * 64}
    cmds = pub.plan(one, "eier", latest=True)
    assert ["push", str(one / f"printfarm-slicer-ghcr-{sv}-amd64.tar"),
            f"ghcr.io/eier/printfarm-slicer:{sv}-amd64"] in cmds
    assert ["index", "append", "-t", f"ghcr.io/eier/printfarm-slicer:{sv}",
            "-m", f"ghcr.io/eier/printfarm-slicer:{sv}-amd64",
            "-m", f"ghcr.io/eier/printfarm-slicer:{sv}-arm64"] in cmds
    assert ["tag", f"ghcr.io/eier/printfarm-slicer:{sv}", "latest"] in cmds
    assert not any(c[0] == "tag" for c in pub.plan(one, "eier", latest=False))
    # A slicer image of another version, or built from changed slicer code, is refused.
    (one / f"printfarm-slicer-ghcr-{sv}-unversioned-amd64.tar").write_bytes(b"x")
    with pytest.raises(SystemExit, match="is not slicer version"):
        pub.plan(one, "eier", latest=False)
    dirty = tmp_path / "printfarm-docker-0.4.0-beta.9.2-gabc-dirty"
    dirty.mkdir()
    (dirty / "printfarm-0.4.0-beta.9.2-gabc-dirty-amd64.tar").write_bytes(b"x")
    with pytest.raises(SystemExit):
        pub.plan(dirty, "eier", latest=True)
    assert pub.plan(dirty, "eier", latest=False)[0][0] == "push"


def _helper_farm(tmp_path, verify: str, docker: str = FAKE_DOCKER):
    """A Docker installation folder with an approved request, a fake docker, and what the app answers."""
    d = tmp_path / "farm"
    (d / "data" / "updates" / "approved").mkdir(parents=True)
    (d / "data" / "updates" / "staged").mkdir(parents=True)
    b = _bundle(tmp_path)
    (d / "data" / "updates" / "staged" / b.name).write_bytes(b.read_bytes())
    (d / "data" / "updates" / "approved" / "request.json").write_text("{}")
    (d / "compose.yaml").write_text("services:\n  printfarm:\n    image: printfarm:0.4.0-beta.1\n")
    helper = d / "printfarm-update"
    helper.write_text((ROOT / "packaging" / "docker" / "files" / "printfarm-update").read_text())
    helper.chmod(0o755)
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    for name, body in (("docker", docker), ("sleep", "#!/bin/sh\nexit 0\n"), ("flock", "#!/bin/sh\nexit 0\n")):
        (bin_ / name).write_text(body)
        (bin_ / name).chmod(0o755)
    add_dd(bin_)
    (tmp_path / "verify").write_text(verify.replace("@FILE@", f"updates/staged/{b.name}"))
    (tmp_path / "health").write_text("healthy\n")
    env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "LOG": str(tmp_path / "log"),
           "VERIFY": str(tmp_path / "verify"), "HEALTH": str(tmp_path / "health"), "PRINTFARM_DIR": str(d)}
    return d, helper, env


GOOD_ANSWER = ("FILE=@FILE@\nBACKUP=backups/preupdate-1.zip\nVERSION=0.4.0~beta.2.3+gbbb\n"
               "TAG=0.4.0-beta.2.3-gbbb\nKIND=docker\nARCH=amd64\nPAYLOAD=printfarm-x-amd64.tar\n")


def test_docker_helper_never_runs_what_the_app_answers(tmp_path):
    """The helper is root and the app is not. An app that has been taken over can answer anything: the answer
    is read as values, so shell code in it does nothing, and an answer that is not valid stops the update."""
    mark = tmp_path / "ran"
    evil = GOOD_ANSWER + f"touch {mark}\nTAG=$(touch {mark})\nFILE=/etc/passwd; touch {mark}\n"
    d, helper, env = _helper_farm(tmp_path, evil)
    subprocess.run(["sh", str(helper)], env=env, capture_output=True, text=True)
    assert not mark.exists()
    # a file outside the staged folder, or a payload with a path, is refused before anything is loaded
    for bad in (GOOD_ANSWER.replace("FILE=@FILE@", "FILE=backups/x.tar"),
                GOOD_ANSWER.replace("PAYLOAD=printfarm-x-amd64.tar", "PAYLOAD=../x.tar"),
                GOOD_ANSWER.replace("TAG=0.4.0-beta.2.3-gbbb\n", "")):
        t = tmp_path / f"case{abs(hash(bad))}"
        t.mkdir()
        d, helper, env = _helper_farm(t, bad)
        subprocess.run(["sh", str(helper)], env=env, capture_output=True, text=True)
        st = json.loads((d / "data" / "updates" / "status.json").read_text())
        assert st["state"] == "failed" and "not valid" in st["detail"], st
        assert "load" not in (t / "log").read_text() and "printfarm:0.4.0-beta.1\n" in (d / "compose.yaml").read_text()


def test_docker_helper_installs_only_the_copy_that_a_new_container_checked(tmp_path):
    """The package is copied to a folder the app cannot write to and checked there by a new container from
    the installed image. If that check fails, nothing is loaded and compose.yaml is as it was."""
    failing = FAKE_DOCKER.replace('case "$1 $2" in', 'case "$1 $2" in\n  "run --rm") echo "wrong signature"; exit 2 ;;')
    d, helper, env = _helper_farm(tmp_path, GOOD_ANSWER, failing)
    subprocess.run(["sh", str(helper)], env=env, capture_output=True, text=True)
    st = json.loads((d / "data" / "updates" / "status.json").read_text())
    log = (tmp_path / "log").read_text()
    assert st["state"] == "failed" and "did not pass the check" in st["detail"] and "wrong signature" in st["detail"]
    assert "update-verify /staged/package.tar" in log and ":/staged:ro" in log
    # from the installed image by itself and without a network: a service with a fixed address cannot start twice
    check = next(l for l in log.splitlines() if "update-verify /staged" in l)
    assert check.startswith("run --rm --network none") and " printfarm:0.4.0-beta.1 update-verify" in check
    assert "compose run" not in log
    assert "\nload" not in "\n" + log and "printfarm:0.4.0-beta.1\n" in (d / "compose.yaml").read_text()
    # the same check comes before the load when it passes
    t = tmp_path / "ok"
    t.mkdir()
    d, helper, env = _helper_farm(t, GOOD_ANSWER)
    subprocess.run(["sh", str(helper)], env=env, capture_output=True, text=True)
    log = (t / "log").read_text()
    assert log.index("update-verify /staged/package.tar") < log.index("\nload")
    assert json.loads((d / "data" / "updates" / "status.json").read_text())["state"] == "ok"


def test_docker_helper_refuses_links_in_the_data_folder(tmp_path):
    """The app can put a link where the helper writes or reads. The helper stops instead of following it."""
    d, helper, env = _helper_farm(tmp_path, GOOD_ANSWER)
    target = tmp_path / "elsewhere"
    target.mkdir()
    real = d / "data" / "updates"
    real.rename(tmp_path / "moved")
    real.symlink_to(tmp_path / "moved")
    p = subprocess.run(["sh", str(helper)], env=env, capture_output=True, text=True)
    assert p.returncode == 1 and "is a link" in p.stderr
    assert not (tmp_path / "log").exists()  # docker was never called
    # a link planted where the status is written is replaced, not followed
    t = tmp_path / "two"
    t.mkdir()
    d, helper, env = _helper_farm(t, GOOD_ANSWER)
    victim = t / "victim"
    victim.write_text("untouched")
    (d / "data" / "updates" / "status.json.part").symlink_to(victim)
    subprocess.run(["sh", str(helper)], env=env, capture_output=True, text=True)
    assert victim.read_text() == "untouched"
    assert json.loads((d / "data" / "updates" / "status.json").read_text())["state"] == "ok"


def test_both_helpers_keep_to_the_rules_for_a_root_script():
    for p in (ROOT / "packaging" / "docker" / "files" / "printfarm-update",
              ROOT / "packaging" / "deb" / "files" / "printfarm-updater"):
        code = "\n".join(ln for ln in p.read_text().splitlines() if not ln.lstrip().startswith("#"))
        assert "eval " not in code, p.name
        assert ".helper.lock" not in code and 'exec 9<"$0"' in code, p.name
        assert "update-verify" in code and "package.tar" in code and "set -C" in code, p.name
    deb = (ROOT / "packaging" / "deb" / "files" / "printfarm-updater").read_text()
    assert "previous-opt" not in deb and "PREV=/opt/printfarm.previous" in deb  # not where the app can write


def test_old_update_files_are_removed_together_and_at_startup(tmp_path, monkeypatch):
    """Operator 2026-12-07: one button removes every file that is not newer than what runs, and the app does
    the same by itself when it starts, so the store does not grow by one file per update."""
    from app.web.app import create_app
    from tests.conftest import FakeClock, Services, make_manager
    monkeypatch.setattr(updates, "public_key", lambda: PUB)
    monkeypatch.setattr(updates, "installed", lambda: dict(HERE))
    services = Services(str(tmp_path / "data" / "printfarm.sqlite3"))
    store = updates.UpdateStore(Path(services.auth.db.path).parent)
    for i, v in enumerate(("0.3.0", "0.4.0~beta.1.90+gaaa", "0.4.0~beta.2.3+gbbb", "0.4.0~beta.3.1+gccc")):
        (tmp_path / str(i)).mkdir()
        store.add(_bundle(tmp_path / str(i), version=v), key=PUB)
    assert len(store.old(HERE)) == 2  # the older one and the one that runs; the two newer stay
    store.approve(store.candidates(key=PUB, here=HERE)[0]["file"], "admin", None, {"version": "0.4.0~beta.3.1+gccc", "tag": "t", "kind": "docker", "arch": "amd64"})
    m, _ = make_manager(FakeClock())
    with TestClient(create_app(m, services.auth, services.repo, start_manager=False)) as c:
        login(c)
        left = sorted(x["version"] for x in store.candidates())
        assert left == ["0.4.0~beta.2.3+gbbb", "0.4.0~beta.3.1+gccc"]  # tidied at start-up
        page = c.get("/admin/update")
        assert "Remove old versions" not in page.text
        # the version that now runs is newer: one more file is old, but never the one that waits to be installed
        monkeypatch.setattr(updates, "installed", lambda: {**HERE, "version": "0.4.0~beta.2.9"})
        page = c.get("/admin/update")
        assert "Remove old versions (1)" in page.text
        tok = re.search(r'name="csrf" value="([^"]+)"', page.text).group(1)
        r = c.post("/admin/update/remove-old", data={"csrf": tok})
        assert r.status_code == 200 and "Removed 1 old update files." in r.text
        assert [x["version"] for x in store.candidates()] == ["0.4.0~beta.3.1+gccc"]


# --- an old request (feedback 2026-12-08): installed by hand meanwhile, so it must not end as "Failed" ----------
def _waiting(tmp_path, version):
    store = updates.UpdateStore(tmp_path / "data")
    store._mk()
    (store.approved / "request.json").write_text(json.dumps({"file": "staged/x.tar", "version": version}))
    return store


def _helper_said(store, state, version):
    (store.root / "status.json").write_text(json.dumps({"state": state, "version": version}))


def test_a_request_for_a_version_that_already_runs_is_dropped(tmp_path):
    store = _waiting(tmp_path, HERE["version"])
    assert store.drop_stale(dict(HERE)) == HERE["version"] and store.request() is None
    store = _waiting(tmp_path, "0.3.0")  # older than what runs
    assert store.drop_stale(dict(HERE)) == "0.3.0"
    store = _waiting(tmp_path, "0.4.0~beta.2.3+gbbb")  # newer: it waits
    assert store.drop_stale(dict(HERE)) is None and store.request()
    store.cancel()
    store = _waiting(tmp_path, HERE["version"])
    _helper_said(store, "running", HERE["version"])  # the helper is installing it right now
    assert store.drop_stale(dict(HERE)) is None
    assert store.drop_stale({**HERE, "kind": "dev"}) is None  # never in development
    assert store.request()


def test_only_a_finished_helper_message_can_be_closed(tmp_path):
    store = _waiting(tmp_path, "0.4.0~beta.2.3+gbbb")
    _helper_said(store, "running", "x")
    assert not store.dismiss_status() and store.status()
    for state in ("failed", "rolled_back", "skipped"):
        _helper_said(store, state, "x")
        assert store.dismiss_status() and store.status() is None


def test_cli_request_says_not_newer_with_its_own_code(tmp_path, monkeypatch):
    from app import cli
    monkeypatch.setenv("PRINTFARM_DATA_DIR", str(tmp_path / "data"))
    monkeypatch.setattr(updates, "public_key", lambda: PUB)
    monkeypatch.setattr(updates, "installed", lambda: {**HERE, "version": "0.5.0"})
    store = updates.UpdateStore(tmp_path / "data")
    info = store.add(_bundle(tmp_path), PUB)
    store.approve(info["file"], "admin", None, info)
    assert cli.main(["update-verify", "--request"]) == updates.NOT_NEWER
    monkeypatch.setattr(updates, "installed", lambda: {**HERE, "arch": "arm64"})
    assert cli.main(["update-verify", "--request"]) == 3  # another reason: still a failure


@pytest.mark.parametrize("helper", ["packaging/docker/files/printfarm-update", "packaging/deb/files/printfarm-updater"])
def test_helpers_skip_a_package_that_is_not_newer_calmly(helper):
    text = (ROOT / helper).read_text()
    assert "&& RC=0 || RC=$?" in text or '&& echo 0 > "$RCF" || echo $? > "$RCF"' in text  # set -e must not stop the helper before it reads the code
    assert 'if [ "$RC" -eq 4 ]; then\n  # Not newer' in text and "status skipped" in text


def test_docker_helper_writes_not_needed_for_an_old_request(tmp_path):
    d = tmp_path / "farm"
    (d / "data" / "updates" / "approved").mkdir(parents=True)
    (d / "data" / "updates" / "approved" / "request.json").write_text("{}")
    (d / "compose.yaml").write_text("services:\n  printfarm:\n    image: printfarm:0.4.0-beta.1\n")
    helper = d / "printfarm-update"
    helper.write_text((ROOT / "packaging" / "docker" / "files" / "printfarm-update").read_text())
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    for name, body in (("docker", FAKE_DOCKER), ("flock", "#!/bin/sh\nexit 0\n")):
        (bin_ / name).write_text(body)
        (bin_ / name).chmod(0o755)
    add_dd(bin_)
    (tmp_path / "verify").write_text("Error: 0.4.0~beta.1 is not newer than the running version\n")
    env = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "LOG": str(tmp_path / "log"),
           "VERIFY": str(tmp_path / "verify"), "VERIFY_RC": "4", "PRINTFARM_DIR": str(d)}
    p = subprocess.run(["sh", str(helper)], env=env, capture_output=True, text=True)
    assert p.returncode == 0, p.stdout + p.stderr
    st = json.loads((d / "data" / "updates" / "status.json").read_text())
    assert st["state"] == "skipped" and "already runs" in st["detail"]
    assert not (d / "data" / "updates" / "approved" / "request.json").exists()
    assert "load" not in (tmp_path / "log").read_text()  # nothing installed


def test_update_page_drops_the_old_request_and_closes_the_message(tmp_path, monkeypatch):
    from app.web.app import create_app
    from tests.conftest import FakeClock, Services, make_manager
    monkeypatch.setattr(updates, "installed", lambda: dict(HERE))
    services = Services(str(tmp_path / "data" / "printfarm.sqlite3"))
    m, _ = make_manager(FakeClock())
    with TestClient(create_app(m, services.auth, services.repo, start_manager=False)) as c:
        store = c.app.state.updates
        store._mk()
        (store.approved / "request.json").write_text(json.dumps({"file": "staged/x.tar", "version": HERE["version"]}))
        _helper_said(store, "failed", HERE["version"])
        login(c)
        page = c.get("/admin/update").text
        assert "already runs, so the waiting installation was removed" in page and store.request() is None
        assert 'action="/admin/update/dismiss"' in page
        tok = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
        c.post("/admin/update/dismiss", data={"csrf": tok})
        assert store.status() is None and 'action="/admin/update/dismiss"' not in c.get("/admin/update").text


def test_docker_helper_starts_only_the_image_the_checked_package_carries(tmp_path):
    """Second opinion G1: a taken-over app could approve a newer signed package and answer the tag of an older
    printfarm image still on this machine. The tag and payload have to be the checked package's, and the
    loaded image has to be that tag."""
    for i, (answer, extra) in enumerate((
            (GOOD_ANSWER.replace("TAG=0.4.0-beta.2.3-gbbb", "TAG=0.3.0"), {}),
            (GOOD_ANSWER.replace("PAYLOAD=printfarm-x-amd64.tar", "PAYLOAD=-x.tar"), {}),
            (GOOD_ANSWER, {"LOAD_TAG": "0.3.0"}))):
        t = tmp_path / str(i)
        t.mkdir()
        d, helper, env = _helper_farm(t, answer)
        subprocess.run(["sh", str(helper)], env={**env, **extra}, capture_output=True, text=True)
        st = json.loads((d / "data" / "updates" / "status.json").read_text())
        assert st["state"] == "failed", (i, st)
        assert "printfarm:0.4.0-beta.1\n" in (d / "compose.yaml").read_text() and "compose up" not in (t / "log").read_text()


def test_docker_helper_says_rolled_back_only_when_the_previous_version_is_back(tmp_path):
    """The old image healthy again and the restore done: rolled_back. Otherwise the page must not say so."""
    for i, (extra, state) in enumerate((({}, "rolled_back"), ({"OLD_HEALTH": "starting"}, "failed"),
                                        ({"RESTORE_RC": "1"}, "failed"),
                                        ({"NO_OLDID": "1"}, "failed"))):  # which image runs cannot be told
        t = tmp_path / str(i)
        t.mkdir()
        d, helper, env = _helper_farm(t, GOOD_ANSWER)
        (d / "data" / "backups").mkdir()
        (d / "data" / "backups" / "preupdate-1.zip").write_bytes(b"zip")
        (t / "health").write_text("starting\n")
        subprocess.run(["sh", str(helper)], env={**env, **extra}, capture_output=True, text=True)
        st = json.loads((d / "data" / "updates" / "status.json").read_text())
        assert st["state"] == state, (extra, st)
        assert "printfarm:0.4.0-beta.1\n" in (d / "compose.yaml").read_text()
        if state == "failed":
            assert "going back to 0.4.0-beta.1 did not finish" in st["detail"]
