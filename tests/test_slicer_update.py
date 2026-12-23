"""The slicer after an update (app/slicer_update.py, the update helper; operator 2026-12-11): the app says which
slicer it belongs with, takes an uploaded slicer file only if it is that image, holds new slice jobs while the helper
switches, and the helper switches with a way back."""
from __future__ import annotations

import io
import json
import os
import re
import sqlite3
import subprocess
import tarfile
import time
from pathlib import Path

import httpx
import pytest

from app import slicer_update, updates

ROOT = Path(__file__).resolve().parents[1]
HEX_NEW = "a" * 64
HEX_OLD = "b" * 64
PIN = {"version": "1.0.13", "images": {"amd64": f"sha256:{HEX_NEW}", "arm64": "sha256:" + "c" * 64}}


def _tar(path: Path, *, config: str = f"blobs/sha256/{HEX_NEW}", tags=("ghcr.io/graabror/printfarm-slicer:1.0.13",),
         images: int = 1, index_name: str | None = "ghcr.io/graabror/printfarm-slicer:1.0.13") -> Path:
    def add(t, name, data: bytes):
        info = tarfile.TarInfo(name)
        info.size = len(data)
        t.addfile(info, io.BytesIO(data))
    with tarfile.open(path, "w") as t:
        add(t, "manifest.json", json.dumps([{"Config": config, "RepoTags": list(tags), "Layers": []}] * images).encode())
        add(t, config, b"{}")
        if index_name is not None:
            add(t, "index.json", json.dumps({"manifests": [{"digest": "sha256:" + "d" * 64, "annotations": {
                "io.containerd.image.name": index_name, "org.opencontainers.image.ref.name": "1.0.13"}}]}).encode())
    return path


# --- the pin and the file check ------------------------------------------------------------------------
def test_the_pin_is_the_release_slicer_and_the_image_carries_it():
    want = slicer_update.pin()
    shipped = json.loads((ROOT / "packaging/docker/slicer.version").read_text())
    assert want["version"] == shipped["version"] and want["images"] == shipped["images"]
    assert 'shutil.copy2(HERE / "slicer.version", opt / "slicer.version")' in \
        (ROOT / "packaging/docker/build.py").read_text()  # /opt/printfarm/slicer.version in the app's image
    assert slicer_update.compare("1.0.12", PIN) == "older"
    assert slicer_update.compare("1.0.13", PIN) == "same"
    assert slicer_update.compare("1.0.14", PIN) == "newer"
    assert slicer_update.compare(None, PIN) == "unknown"


def test_only_the_pinned_slicer_image_is_taken(tmp_path):
    ok = _tar(tmp_path / "ok.tar")
    slicer_update.check_tar(ok, "1.0.13", PIN["images"]["amd64"])
    slicer_update.check_tar(_tar(tmp_path / "old.tar", config=f"{HEX_NEW}.json", index_name=None),
                            "1.0.13", PIN["images"]["amd64"])  # the layout of older Docker
    slicer_update.check_tar(_tar(tmp_path / "notag.tar", tags=(), index_name=None), "1.0.13", PIN["images"]["amd64"])
    refused = {
        "another image": _tar(tmp_path / "a.tar", config=f"blobs/sha256/{HEX_OLD}"),
        # loading it would put the app's name (or any other) on other content
        "another name": _tar(tmp_path / "b.tar", tags=("ghcr.io/graabror/printfarm-slicer:1.0.13", "printfarm:1.0.20")),
        "another name in the index": _tar(tmp_path / "c.tar", index_name="docker.io/library/nginx:latest"),
        "two images": _tar(tmp_path / "d.tar", images=2),
    }
    for why, p in refused.items():
        with pytest.raises(slicer_update.SlicerTarError):
            slicer_update.check_tar(p, "1.0.13", PIN["images"]["amd64"])
            pytest.fail(why)
    (tmp_path / "junk.tar").write_bytes(b"not a tar")
    with pytest.raises(slicer_update.SlicerTarError) as e:
        slicer_update.check_tar(tmp_path / "junk.tar", "1.0.13", PIN["images"]["amd64"])
    assert e.value.msg.key == "slicer.up.err.format"


def test_the_store_keeps_one_file_and_holds_only_while_fresh(tmp_path):
    store = slicer_update.SlicerStore(tmp_path / "updates")
    got = store.add(_tar(tmp_path / "up.tar"), "amd64", PIN)
    assert got == {"version": "1.0.13", "file": "printfarm-slicer-1.0.13-amd64.tar"}
    assert store.staged_file() == "printfarm-slicer-1.0.13-amd64.tar" and not (tmp_path / "up.tar").exists()
    with pytest.raises(slicer_update.SlicerTarError):
        store.add(_tar(tmp_path / "up.tar"), "arm64", PIN)  # an amd64 image for an arm64 farm
    assert store.request() is None
    store.ask("update", "admin")
    assert store.request()["action"] == "update"
    with pytest.raises(ValueError):
        store.ask("rm -rf", "admin")
    store.cancel()
    assert store.request() is None and not store.held()
    store.hold_file.write_text("")
    assert store.held()
    assert not store.held(now=time.time() + slicer_update.HOLD_MAX_S + 1)  # a helper that stopped half way


def test_new_slice_jobs_wait_while_the_helper_holds(tmp_path):
    import asyncio
    from tests.test_manual_slicing import _service, _stl
    db, archive, svc = _service(tmp_path)
    src = archive.add(_stl(tmp_path / "lid.stl"), "lid.stl", "ola")
    jid = svc.create(src, model="P1S", nozzle=0.4, material="PLA", user="ola")
    sent = []

    async def send(job):
        sent.append(job["id"])
    svc._send = send
    svc.held = lambda: True
    asyncio.run(svc.tick())
    assert sent == [] and svc.get(jid)["state"] == "queued"
    svc.held = lambda: False
    asyncio.run(svc.tick())
    assert sent == [jid]


def test_cli_for_the_helper(tmp_path, monkeypatch, capsys):
    from app import cli
    monkeypatch.setattr(slicer_update, "pin", lambda root=None: PIN)
    assert cli.main(["slicer-check", "--arch", "amd64"]) == 0
    out = capsys.readouterr().out
    assert f"SLICER_VERSION=1.0.13\nSLICER_IMAGE_ID=sha256:{HEX_NEW}\n" == out
    assert cli.main(["slicer-check", "--arch", "amd64", str(_tar(tmp_path / "ok.tar"))]) == 0
    capsys.readouterr()
    assert cli.main(["slicer-check", "--arch", "amd64", str(_tar(tmp_path / "x.tar", config=f"blobs/sha256/{HEX_OLD}"))]) == 1
    assert capsys.readouterr().out == ""  # nothing the helper could read as a pin

    db = tmp_path / "data" / "printfarm.sqlite3"
    db.parent.mkdir()
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE slice_jobs (id INTEGER PRIMARY KEY, state TEXT)")
    con.execute("INSERT INTO slice_jobs (state) VALUES ('queued'), ('done')")
    con.commit()
    monkeypatch.setattr(cli, "load_settings", lambda: type("S", (), {"db_path": db})())
    assert cli.main(["slicer-busy"]) == 0  # a job waiting in the queue is not with the slicer
    con.execute("INSERT INTO slice_jobs (state) VALUES ('slicing')")
    con.commit()
    assert cli.main(["slicer-busy"]) == 3
    con.close()


# --- the pages ----------------------------------------------------------------------------------------------
def _app(tmp_path, monkeypatch, slicer_version="1.0.12", helper=True):
    from app.adapters.registry import AdapterFactory
    from app.domain.jobs import JobService, JobServiceConfig
    from app.domain.manager import StatusManager
    from app.domain.slicing import SlicerClient, SlicerConfig
    from app.web.app import create_app
    from tests.conftest import FAST, P1S, Services
    monkeypatch.setattr(slicer_update, "pin", lambda root=None: PIN)
    monkeypatch.setattr(updates, "installed", lambda: {"version": "1.0.21", "kind": "docker", "arch": "amd64", "tag": "1.0.21"})

    def answer(request):
        if request.url.path.endswith("/health"):
            return httpx.Response(200, json={"ok": True, "version": slicer_version, "features": ["process_from", "adjust"],
                                             "binary": "orca", "profiles": 0, "queued": 0})
        return httpx.Response(200, json={"profiles": []})
    client = SlicerClient(SlicerConfig("http://slicer", "k"), transport=httpx.MockTransport(answer))
    svc = Services(str(tmp_path / "data" / "db.sqlite3"))
    if helper:  # the update helper from 1.0.21 has said it switches the slicer
        (tmp_path / "data" / "updates").mkdir(parents=True, exist_ok=True)
        (tmp_path / "data" / "updates" / "helper.json").write_text('{"slicer": 1}\n')
    manager = StatusManager([P1S], AdapterFactory(), backoff=FAST, watchdog_interval_s=0.05)
    jobs = JobService(svc.db, manager, JobServiceConfig(files_dir=tmp_path / "files", reconcile_interval_s=0.05),
                      audit=svc.auth.audit)
    return create_app(manager, svc.auth, svc.repo, jobs=jobs, slicer=client, start_manager=False)


def test_settings_slicing_says_which_slicer_and_asks_the_helper(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from tests.conftest import login
    app = _app(tmp_path, monkeypatch)
    with TestClient(app) as c:
        login(c)
        page = c.get("/admin/slicer").text
        assert "<code>1.0.12</code>" in page and "<code>1.0.13</code>" in page
        assert "A newer slicer belongs with this printfarm" in page and 'value="update"' in page
        tok = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
        assert c.post("/admin/slicer/version", data={"csrf": "wrong", "action": "update"}).status_code == 403
        assert c.post("/admin/slicer/version", data={"csrf": tok, "action": "other"}).status_code == 403
        r = c.post("/admin/slicer/version", data={"csrf": tok, "action": "update"}, follow_redirects=False)
        assert r.status_code == 303
        store = app.state.slicer_store
        assert store.request()["action"] == "update" and store.request()["by"] == "admin"
        page = c.get("/admin/slicer").text
        assert "Waiting for the update helper" in page and 'value="update"' not in page
        assert "has not picked this up" not in page
        req = json.loads(store.req.read_text())
        req["at"] = "2026-01-01T00:00:00Z"  # an old helper never takes it
        store.req.write_text(json.dumps(req))
        assert "has not picked this up" in c.get("/admin/slicer").text
        c.post("/admin/slicer/version/cancel", data={"csrf": tok})
        assert store.request() is None
        # After a switch: the helper's word, and the way back
        store.status_file.write_text(json.dumps({"state": "ok", "from": "1.0.12", "to": "1.0.13",
                                                 "at": "2026-12-11T18:00:00Z", "detail": "Switched the slicer"}))
        page = c.get("/admin/slicer").text
        assert "Go back to 1.0.12" in page and 'value="back"' in page


def test_an_older_helper_is_named_and_nothing_is_promised(tmp_path, monkeypatch):
    """Review 2026-12-11, L3: a helper from before 1.0.21 does nothing with the slicer, so the app says so, shows no
    buttons and takes no slicer file that would lie there unused."""
    from fastapi.testclient import TestClient
    from tests.conftest import login
    app = _app(tmp_path, monkeypatch, helper=False)
    with TestClient(app) as c:
        login(c)
        page = c.get("/admin/slicer").text
        assert "cannot be switched from here until the update helper" in page and 'value="update"' not in page
        tok = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
        c.post("/admin/slicer/version", data={"csrf": tok, "action": "update"})
        assert app.state.slicer_store.request() is None
        r = c.post("/admin/update/upload", data={"csrf": tok},
                   files={"bundle": ("printfarm-slicer-1.0.13-amd64.tar", _tar(tmp_path / "g.tar").read_bytes(),
                                     "application/x-tar")})
        assert r.status_code == 400 and "until the update helper" in r.text
        assert app.state.slicer_store.staged_file() is None


def test_pull_mode_and_deb_do_not_ask_the_helper(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from tests.conftest import login
    monkeypatch.setenv("PRINTFARM_UPDATE_MODE", "pull")
    app = _app(tmp_path, monkeypatch)
    with TestClient(app) as c:
        login(c)
        page = c.get("/admin/slicer").text
        assert 'value="update"' not in page and "change the slicer line in compose.yaml" in page
        tok = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
        c.post("/admin/slicer/version", data={"csrf": tok, "action": "update"})
        assert app.state.slicer_store.request() is None


def test_a_slicer_file_is_uploaded_with_the_update(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from tests.conftest import login
    app = _app(tmp_path, monkeypatch, slicer_version="1.0.13")
    with TestClient(app) as c:
        login(c)
        page = c.get("/admin/update").text
        tok = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
        bad = _tar(tmp_path / "bad.tar", config=f"blobs/sha256/{HEX_OLD}")
        r = c.post("/admin/update/upload", data={"csrf": tok},
                   files={"bundle": ("printfarm-slicer-1.0.13-amd64.tar", bad.read_bytes(), "application/x-tar")})
        assert r.status_code == 400 and "not the slicer 1.0.13" in r.text
        assert app.state.slicer_store.staged_file() is None
        good = _tar(tmp_path / "good.tar")
        r = c.post("/admin/update/upload", data={"csrf": tok},
                   files={"bundle": ("printfarm-slicer-1.0.13-amd64.tar", good.read_bytes(), "application/x-tar")})
        assert r.status_code == 200 and "Slicer file 1.0.13 is ready" in r.text
        assert app.state.slicer_store.staged_file() == "printfarm-slicer-1.0.13-amd64.tar"
        assert "printfarm-slicer-1.0.13-amd64.tar is ready" in c.get("/admin/update").text
        assert "is the one this printfarm belongs with" in c.get("/admin/slicer").text


# --- the helper on the host ---------------------------------------------------------------------------------
FAKE_DOCKER = r"""#!/bin/sh
echo "$*" >> "$LOG"
st=$STATE
case "$*" in
  "compose ps -q slicer") [ -n "${NOSLICER:-}" ] || echo scid; exit 0 ;;
  "compose ps -q printfarm") echo cid1; exit 0 ;;
  "compose exec -T printfarm printfarm slicer-busy") [ -z "${RETAG:-}" ] || echo "sha256:$RETAG" > "$st/img-1.0.13"
    exit "${BUSY_RC:-0}" ;;
  "compose exec -T printfarm printfarm update-verify --request") cat "$VERIFY"; exit 0 ;;
  "inspect -f {{.State.Health.Status}} scid") echo "${SHEALTH:-healthy}"; exit 0 ;;
  "inspect -f {{.Image}} scid")
    v=$(sed -n 's|^    image: ghcr.io/graabror/printfarm-slicer:||p' "$PRINTFARM_DIR/compose.yaml")
    cat "$st/img-$v" 2>/dev/null; exit 0 ;;
  "inspect -f {{.State.Health.Status}} cid1") echo healthy; exit 0 ;;
esac
case "$1 $2" in
  "image inspect") v=${5:-$3}; v=${v##*:}; cat "$st/img-$v" 2>/dev/null || exit 1; exit 0 ;;
  "save --platform") v=${4##*:}; cat "$st/save-$v" 2>/dev/null || exit 1; exit 0 ;;
  "load ") cat > /dev/null; echo "Loaded image: printfarm:1.0.21"; exit 0 ;;
  "run --rm")
    case "$*" in *"update-verify /staged/package.tar"*)
      echo '{"version": "1.0.21", "tag": "1.0.21", "kind": "docker", "arch": "amd64", "image": "printfarm-x-amd64.tar"}'; exit 0 ;;
    esac
    case "$*" in *slicer-check*)
      case "$*" in *"/staged/slicer.tar"*) [ -z "${BADTAR:-}" ] || exit 1 ;; esac
      printf 'SLICER_VERSION=%s\nSLICER_IMAGE_ID=sha256:%s\n' "${SNEWV:-1.0.13}" "$PINHEX"; exit 0 ;;
    esac ;;
  "load -i") echo "sha256:${LOADHEX:-$PINHEX}" > "$st/img-1.0.13"; [ -z "${SAVED:-}" ] || cp "$SAVED" "$st/save-1.0.13"; exit 0 ;;
  "pull --platform") [ -n "${PULLHEX:-}" ] || exit 1; echo "sha256:$PULLHEX" > "$st/img-1.0.13"; exit 0 ;;
  "rmi ghcr.io/graabror/printfarm-slicer:1.0.13") rm -f "$st/img-1.0.13"; exit 0 ;;
  "images --format") exit 0 ;;
esac
exit 0
"""


def _farm(tmp_path, *, request=None, staged=True):
    d = tmp_path / "farm"
    for sub in ("approved", "staged", "done"):
        (d / "data" / "updates" / sub).mkdir(parents=True)
    (d / "compose.yaml").write_text("services:\n  printfarm:\n    image: printfarm:1.0.21\n  slicer:\n"
                                    "    image: ghcr.io/graabror/printfarm-slicer:1.0.12\n    pull_policy: missing\n")
    if staged:
        _tar(d / "data" / "updates" / "staged" / "printfarm-slicer-1.0.13-amd64.tar")
    if request:
        (d / "data" / "updates" / "approved" / "slicer.json").write_text(json.dumps({"action": request, "by": "admin"}))
    helper = d / "printfarm-update"
    helper.write_text((ROOT / "packaging" / "docker" / "files" / "printfarm-update").read_text())
    helper.chmod(0o755)
    state = tmp_path / "state"
    state.mkdir()
    (state / "img-1.0.12").write_text(f"sha256:{HEX_OLD}\n")
    bin_ = tmp_path / "bin"
    bin_.mkdir()
    for name, body in (("docker", FAKE_DOCKER), ("sleep", "#!/bin/sh\nexit 0\n"), ("flock", "#!/bin/sh\nexit 0\n"),
                       ("uname", "#!/bin/sh\necho x86_64\n")):
        (bin_ / name).write_text(body)
        (bin_ / name).chmod(0o755)
    from tests.test_updates import add_dd
    add_dd(bin_)
    return d, state, bin_


def _run(tmp_path, d, state, bin_, **env):
    e = {**os.environ, "PATH": f"{bin_}:{os.environ['PATH']}", "LOG": str(tmp_path / "log"), "STATE": str(state),
         "PINHEX": HEX_NEW, "PRINTFARM_DIR": str(d), **env}
    p = subprocess.run(["sh", str(d / "printfarm-update")], env=e, capture_output=True, text=True, timeout=60)
    st = json.loads((d / "data" / "updates" / "slicer-status.json").read_text())
    log = (tmp_path / "log").read_text() if (tmp_path / "log").exists() else ""  # no docker call at all
    return st, log, p.stdout + p.stderr


def test_helper_switches_the_slicer_from_the_uploaded_file(tmp_path):
    d, state, bin_ = _farm(tmp_path, request="update")
    st, log, out = _run(tmp_path, d, state, bin_)
    assert st["state"] == "ok" and st["from"] == "1.0.12" and st["to"] == "1.0.13", out
    compose = (d / "compose.yaml").read_text()
    assert "image: ghcr.io/graabror/printfarm-slicer:1.0.13\n" in compose and "image: printfarm:1.0.21\n" in compose
    assert "slicer:1.0.12" in (d / "compose.yaml.before-slicer").read_text()
    assert (d / "slicer.before").read_text() == f"1.0.12 sha256:{HEX_OLD}\n"  # the way back
    assert "pull" not in log  # there was a file: nothing fetched
    assert "compose exec -T printfarm printfarm slicer-busy" in log and "compose up -d slicer" in log
    assert not (d / "data" / "updates" / "slicer-hold").exists()  # the queue is free again
    assert not (d / "data" / "updates" / "approved" / "slicer.json").exists()
    assert not (d / "data" / "updates" / "staged" / "printfarm-slicer-1.0.13-amd64.tar").exists()
    assert not any(l.startswith("rmi") for l in log.splitlines())  # the old slicer stays on the machine

    # ... and back again, to the slicer that is still there
    (d / "data" / "updates" / "approved" / "slicer.json").write_text('{"action": "back"}')
    (tmp_path / "log").write_text("")
    st, log, out = _run(tmp_path, d, state, bin_)
    assert st["state"] == "ok" and st["to"] == "1.0.12", out
    assert "image: ghcr.io/graabror/printfarm-slicer:1.0.12\n" in (d / "compose.yaml").read_text()
    assert "run --rm" not in log and "load" not in log and "pull" not in log


def test_helper_never_follows_a_link_the_app_put_in_place_of_the_file(tmp_path):
    """Review 2026-12-11, M1: the app can swap the uploaded file for a link (to /etc/shadow, or /dev/zero) after the
    helper looked; the copy opens it without following a link, so nothing is read through it."""
    d, state, bin_ = _farm(tmp_path, request="update", staged=False)
    secret = tmp_path / "shadow"
    secret.write_text("root:secret\n")
    tar = d / "data" / "updates" / "staged" / "printfarm-slicer-1.0.13-amd64.tar"
    tar.symlink_to(secret)
    # the helper's own look sees a regular file; the swap comes after it
    text = (d / "printfarm-update").read_text()
    assert '[ -f "$TAR" ] && [ ! -L "$TAR" ]' in text
    (d / "printfarm-update").write_text(text.replace('[ -f "$TAR" ] && [ ! -L "$TAR" ]', '[ -e "$TAR" ]'))
    before = (d / "compose.yaml").read_text()
    st, log, out = _run(tmp_path, d, state, bin_)
    assert st["state"] == "failed" and "not slicer 1.0.13" in st["detail"], out
    assert "/staged/slicer.tar" not in log and "load" not in log  # the copy failed before any check or load
    assert (d / "compose.yaml").read_text() == before


def test_helper_copies_into_a_private_folder_and_removes_requests():
    """Review 2026-12-11: the copies are for root and the app's user only, and a request is removed, never moved
    into a folder the app could have turned into a link."""
    text = (ROOT / "packaging/docker/files/printfarm-update").read_text()
    assert "iflag=nofollow" in text and 'cp "$TAR"' not in text and 'cp "data/' not in text
    assert "chmod 0700" in text and "chmod 0755" not in text and "chmod 0644" not in text
    assert 'mv "$REQ"' not in text and 'mv "$SLREQ"' not in text and "/done" not in text


def test_helper_says_what_it_can_and_skips_an_old_request(tmp_path):
    """Review 2026-12-11, L3 and L4: each run leaves helper.json; a request more than an hour old (asked while an
    older helper ran) is not carried out late, so nothing is fetched when nobody expects it."""
    d, state, bin_ = _farm(tmp_path, request="update", staged=False)
    req = d / "data" / "updates" / "approved" / "slicer.json"
    old = time.time() - 2 * 3600
    os.utime(req, (old, old))
    before = (d / "compose.yaml").read_text()
    st, log, out = _run(tmp_path, d, state, bin_, PULLHEX=HEX_NEW)
    assert st["state"] == "skipped" and "more than an hour old" in st["detail"], out
    assert "pull" not in log and "run --rm" not in log and (d / "compose.yaml").read_text() == before
    assert not req.exists()
    assert json.loads((d / "data" / "updates" / "helper.json").read_text()) == {"slicer": 1}


def test_helper_rolls_back_when_the_new_slicer_does_not_start(tmp_path):
    d, state, bin_ = _farm(tmp_path, request="update")
    st, log, out = _run(tmp_path, d, state, bin_, SHEALTH="starting")
    assert st["state"] == "rolled_back" and "1.0.12 runs again" in st["detail"], out
    assert "image: ghcr.io/graabror/printfarm-slicer:1.0.12\n" in (d / "compose.yaml").read_text()
    assert [l for l in log.splitlines() if l.startswith("compose up")] == ["compose up -d slicer"] * 2
    assert not (d / "slicer.before").exists()
    assert not (d / "data" / "updates" / "slicer-hold").exists()
    assert not any(l.startswith("rmi") for l in log.splitlines())


def test_helper_never_switches_while_slicing_runs(tmp_path):
    d, state, bin_ = _farm(tmp_path, request="update")
    before = (d / "compose.yaml").read_text()
    st, log, out = _run(tmp_path, d, state, bin_, BUSY_RC="3")
    assert st["state"] == "failed" and "still ran after 15 minutes" in st["detail"], out
    assert (d / "compose.yaml").read_text() == before and "compose up" not in log
    assert log.count("printfarm slicer-busy") == 180
    assert not (d / "data" / "updates" / "slicer-hold").exists()


def test_helper_refuses_a_file_or_a_pull_that_is_not_the_pinned_image(tmp_path):
    d, state, bin_ = _farm(tmp_path, request="update")
    before = (d / "compose.yaml").read_text()
    st, log, out = _run(tmp_path, d, state, bin_, BADTAR="1")
    assert st["state"] == "failed" and "not slicer 1.0.13" in st["detail"], out
    assert "load" not in log and (d / "compose.yaml").read_text() == before

    d2, state2, bin2 = _farm(tmp_path / "2", request="update", staged=False)
    st, log, out = _run(tmp_path / "2", d2, state2, bin2, PULLHEX=HEX_OLD)  # ghcr.io answered with another image
    assert st["state"] == "failed" and "pinned image ID" in st["detail"], out
    assert "rmi ghcr.io/graabror/printfarm-slicer:1.0.13" in log and (d2 / "compose.yaml").read_text() == before

    d3, state3, bin3 = _farm(tmp_path / "3", request="update", staged=False)
    st, log, out = _run(tmp_path / "3", d3, state3, bin3, PULLHEX=HEX_NEW)  # asked under Settings › Slicing: pulled
    assert st["state"] == "ok" and "pull --platform linux/amd64 ghcr.io/graabror/printfarm-slicer:1.0.13" in log, out


def test_an_app_update_brings_the_slicer_only_from_a_file_never_from_the_network(tmp_path):
    from tests.test_updates import _bundle
    for staged in (True, False):
        base = tmp_path / ("file" if staged else "none")
        base.mkdir()
        d, state, bin_ = _farm(base, staged=staged)
        (d / "compose.yaml").write_text((d / "compose.yaml").read_text().replace("printfarm:1.0.21", "printfarm:1.0.20"))
        b = _bundle(base)
        (d / "data" / "updates" / "staged" / b.name).write_bytes(b.read_bytes())
        (d / "data" / "updates" / "approved" / "request.json").write_text("{}")
        (base / "verify").write_text(f"FILE=updates/staged/{b.name}\nBACKUP=\nVERSION=1.0.21\nTAG=1.0.21\nKIND=docker\n"
                                     "ARCH=amd64\nPAYLOAD=printfarm-x-amd64.tar\n")
        st, log, out = _run(base, d, state, bin_, VERIFY=str(base / "verify"))
        app = json.loads((d / "data" / "updates" / "status.json").read_text())
        assert app["state"] == "ok" and "image: printfarm:1.0.21\n" in (d / "compose.yaml").read_text(), out
        assert "pull" not in log
        if staged:
            assert st["state"] == "ok" and "slicer:1.0.13" in (d / "compose.yaml").read_text()
            assert "Switched the slicer from 1.0.12 to 1.0.13" in app["detail"]
        else:
            assert st["state"] == "skipped" and "slicer:1.0.12" in (d / "compose.yaml").read_text()
            assert "Upload printfarm-slicer-1.0.13-amd64.tar" in app["detail"]


def test_helper_takes_the_pinned_slicer_in_the_containerd_image_store(tmp_path):
    """Install test 2026-12-20: in Docker's containerd image store the loaded slicer is called by its index or
    manifest, not by the config the pin names. The helper reads the config from docker save, and still refuses
    another image."""
    from tests.test_install_lines import docker_save_tar
    d, state, bin_ = _farm(tmp_path, request="update")
    saved = docker_save_tar(tmp_path / "saved.tar", f"blobs/sha256/{HEX_NEW}")
    st, log, out = _run(tmp_path, d, state, bin_, LOADHEX="6" * 64, SAVED=str(saved))
    assert st["state"] == "ok" and st["to"] == "1.0.13", out
    assert "save --platform linux/amd64 ghcr.io/graabror/printfarm-slicer:1.0.13" in log
    assert "image: ghcr.io/graabror/printfarm-slicer:1.0.13\n" in (d / "compose.yaml").read_text()

    t2 = tmp_path / "other"
    t2.mkdir()
    d, state, bin_ = _farm(t2, request="update")
    st, log, out = _run(t2, d, state, bin_, LOADHEX="6" * 64, SAVED=str(docker_save_tar(t2 / "s.tar", "blobs/sha256/" + "9" * 64)))
    assert st["state"] == "failed" and "pinned image ID" in st["detail"], out
    assert "slicer:1.0.12" in (d / "compose.yaml").read_text()


def test_helper_checks_the_slicer_again_after_waiting_for_slicing_to_stop(tmp_path):
    """Review 2026-12-20, N1: another image put under the new slicer's name during the wait is not switched to."""
    d, state, bin_ = _farm(tmp_path, request="update")
    before = (d / "compose.yaml").read_text()
    st, log, out = _run(tmp_path, d, state, bin_, RETAG="9" * 64)
    assert st["state"] == "failed" and "no longer the pinned image" in st["detail"], out
    assert (d / "compose.yaml").read_text() == before and "compose up" not in log


def test_helper_never_untags_the_running_slicer(tmp_path):
    """Review 2026-12-20, N2: when the pinned slicer is the version that runs but its image is not the pinned one,
    the failed check leaves the running slicer's name alone."""
    d, state, bin_ = _farm(tmp_path, request="update", staged=False)
    st, log, out = _run(tmp_path, d, state, bin_, SNEWV="1.0.12")
    assert st["state"] == "failed" and "pinned image ID" in st["detail"], out
    assert "rmi" not in log and (state / "img-1.0.12").exists()


def test_an_app_update_replaces_a_stale_slicer_message_when_the_pinned_slicer_is_in_place(tmp_path):
    """Seen 2026-12-20: an older helper had wrongly written that the slicer stays behind; the next app update found the
    pinned slicer in place, wrote nothing, and the wrong line stayed on the update page. Now it says what is true."""
    from tests.test_updates import _bundle
    d, state, bin_ = _farm(tmp_path, staged=False)
    (d / "compose.yaml").write_text((d / "compose.yaml").read_text().replace("printfarm:1.0.21", "printfarm:1.0.20")
                                    .replace("printfarm-slicer:1.0.12", "printfarm-slicer:1.0.13"))
    (state / "img-1.0.13").write_text(f"sha256:{HEX_NEW}\n")
    stale = {"state": "skipped", "from": "1.0.13", "to": "1.0.13", "at": "2026-12-20T08:25:00Z",
             "detail": "The slicer stays on 1.0.13: this version belongs with 1.0.13. Upload printfarm-slicer-1.0.13-amd64.tar"}
    (d / "data" / "updates" / "slicer-status.json").write_text(json.dumps(stale))
    b = _bundle(tmp_path)
    (d / "data" / "updates" / "staged" / b.name).write_bytes(b.read_bytes())
    (d / "data" / "updates" / "approved" / "request.json").write_text("{}")
    (tmp_path / "verify").write_text(f"FILE=updates/staged/{b.name}\nBACKUP=\nVERSION=1.0.21\nTAG=1.0.21\nKIND=docker\n"
                                     "ARCH=amd64\nPAYLOAD=printfarm-x-amd64.tar\n")
    st, log, out = _run(tmp_path, d, state, bin_, VERIFY=str(tmp_path / "verify"))
    app = json.loads((d / "data" / "updates" / "status.json").read_text())
    assert app["state"] == "ok" and "image: printfarm:1.0.21\n" in (d / "compose.yaml").read_text(), out
    assert st["at"] != stale["at"] and "stays on" not in st["detail"], st
    assert st["state"] == "skipped" and st["detail"] == "The slicer is already 1.0.13."
    assert "slicer:1.0.13" in (d / "compose.yaml").read_text() and "compose up -d slicer" not in log
