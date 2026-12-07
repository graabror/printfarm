"""Sliced by hand when automatic slicing fails (docs/design/manual-slicing.md, A2–A3). Simulated."""
from __future__ import annotations

import json
import struct
from pathlib import Path

import httpx
import pytest

from app.db import Database
from app.domain.archive import Archive, ArchiveError
from app.domain.slicing import SliceService, SlicerClient, SlicerConfig, SlicingError
from tests.fakes import files

pytestmark = pytest.mark.anyio


def _stl(path: Path) -> Path:
    path.write_bytes(b"\0" * 80 + struct.pack("<I", 0))
    return path


def _offline_client() -> SlicerClient:
    def down(request):
        raise httpx.ConnectError("down")
    return SlicerClient(SlicerConfig("http://slicer", "k"), transport=httpx.MockTransport(down))


def _service(tmp_path):
    db = Database(str(tmp_path / "db.sqlite3"))
    archive = Archive(db, tmp_path / "files", max_file_bytes=10 ** 9)
    svc = SliceService(db, archive, _offline_client(), vendor_of=lambda m: "bambu" if m == "P1S" else None,
                       audit=lambda *a: None)
    return db, archive, svc


def _failed_job(svc, archive, tmp_path, nozzle=0.4, material="PETG"):
    src = archive.add(_stl(tmp_path / "lid.stl"), "lid.stl", "ola")
    jid = svc.create(src, model="P1S", nozzle=nozzle, material=material, user="ola")
    svc._fail(jid, "too_large", "Nothing to be sliced")
    return src, jid


def test_upload_for_a_failed_job_becomes_the_variant(tmp_path):
    db, archive, svc = _service(tmp_path)
    src, jid = _failed_job(svc, archive, tmp_path)
    seen = []
    svc.on_done = seen.append
    up = files.bambu_3mf(tmp_path / "mine.gcode.3mf", model_id="C12", nozzle="0.4", filaments=["PETG"])
    fid = svc.attach_manual(jid, up, "lid_fixed.gcode.3mf", "kari")
    job = svc.get(jid)
    assert (job["state"], job["result_id"], job["manual_by"]) == ("done", fid, "kari") and job["manual_at"]
    f = archive.get(fid)
    info = json.loads(f["slice_info"])
    assert f["source_id"] == src and info["slicer"] == "manual" and info["uploaded_by"] == "kari"
    assert svc.variant_for(src, "P1S", 0.4, "PETG")["id"] == fid  # the queue finds it like any variant
    assert seen and seen[0]["id"] == jid


@pytest.mark.parametrize("kw,key", [
    ({"nozzle": "0.6", "filaments": ["PETG"]}, "file.chk.nozzle"),
    ({"nozzle": "0.4", "filaments": ["PLA"]}, "file.chk.material"),
    ({"nozzle": "0.4", "filaments": ["PETG"], "model_id": "N7"}, "file.chk.model"),
])
def test_a_file_that_does_not_fit_the_job_is_refused_with_the_reason(tmp_path, kw, key):
    db, archive, svc = _service(tmp_path)
    src, jid = _failed_job(svc, archive, tmp_path)
    kw.setdefault("model_id", "C12")
    up = files.bambu_3mf(tmp_path / "wrong.gcode.3mf", **kw)
    with pytest.raises(SlicingError) as exc:
        svc.attach_manual(jid, up, "wrong.gcode.3mf", "kari")
    assert exc.value.msg.key == "slice.manual.err.mismatch" and key in exc.value.msg.params["reason"]
    assert svc.get(jid)["state"] == "failed"
    assert db.one("SELECT COUNT(*) AS n FROM files")["n"] == 1  # only the source: the wrong file is not kept


def test_a_second_upload_gives_no_second_variant(tmp_path):
    db, archive, svc = _service(tmp_path)
    src, jid = _failed_job(svc, archive, tmp_path)
    up = files.bambu_3mf(tmp_path / "a.gcode.3mf", model_id="C12", nozzle="0.4", filaments=["PETG"])
    fid = svc.attach_manual(jid, up, "a.gcode.3mf", "kari")
    again = files.bambu_3mf(tmp_path / "b.gcode.3mf", model_id="C12", nozzle="0.4", filaments=["PETG"], gcode=b"; other\nG28\n")
    with pytest.raises(SlicingError) as exc:
        svc.attach_manual(jid, again, "b.gcode.3mf", "ola")
    assert exc.value.msg.key == "slice.manual.err.not_failed"
    assert svc.get(jid)["result_id"] == fid and [v["id"] for v in svc.variants(src)] == [fid]


def test_a_model_or_the_source_itself_is_not_a_sliced_file(tmp_path):
    db, archive, svc = _service(tmp_path)
    src, jid = _failed_job(svc, archive, tmp_path)
    with pytest.raises(SlicingError) as exc:
        svc.attach_manual(jid, _stl(tmp_path / "other.stl"), "other.stl", "kari")
    assert exc.value.msg.key == "slice.manual.err.not_sliced"
    with pytest.raises((SlicingError, ArchiveError)):
        svc.attach_manual(jid + 99, _stl(tmp_path / "x.stl"), "x.stl", "kari")
    assert svc.get(jid)["state"] == "failed"


async def test_the_queue_goes_on_with_the_file_sliced_by_hand(clock, tmp_path):
    from tests.conftest import wait_until
    from tests.test_background_queue import Farm
    from app.domain.status import PrintState
    async with Farm(clock, tmp_path) as e:
        e.svc.slicing = SliceService(e.db, e.svc.archive, _offline_client(), vendor_of=lambda mdl: "bambu")
        for p in ("p2", "p3"):
            e.f.controls[p].push(state=PrintState.PRINTING, job_name="other")
        await wait_until(lambda: e.m.view("p3")["fields"]["state"]["value"] == "PRINTING")
        src = e.svc.archive.add(_stl(tmp_path / "lid.stl"), "lid.stl", "ola")
        rid = e.svc.requests.create(src, user="ola", copies=1, printer="p1", material="PETG")
        e.svc.requests.tick()
        assert e.svc.requests.printer_status["p1"].message.key == "queue.st.slicing"
        jid = e.svc.slicing.for_source(src)[0]["id"]
        e.svc.slicing._fail(jid, "too_large")
        e.svc.requests.tick()
        assert e.svc.requests.printer_status["p1"].message.key == "queue.st.slice_failed"
        up = files.bambu_3mf(tmp_path / "mine.gcode.3mf", model_id="C12", nozzle="0.6", filaments=["PETG"])
        fid = e.svc.slicing.attach_manual(jid, up, "lid.gcode.3mf", "kari")
        await wait_until(lambda: any(j["file_id"] == fid and j["printer_id"] == "p1" for j in e.jobs()),
                         msg="the file sliced by hand is sent to p1")
        assert e.svc.requests.get(rid)["live"] == 1  # the send goes on through the normal flow


def test_file_page_offers_the_upload_and_refuses_a_wrong_file(tmp_path):
    import time
    from fastapi.testclient import TestClient
    from app.adapters.registry import AdapterFactory
    from app.domain.jobs import JobService, JobServiceConfig
    from app.domain.manager import StatusManager
    from app.domain.status import PrintState
    from app.web.app import create_app
    from tests.conftest import FAST, P1S, Services, csrf_of, login
    svc = Services(str(tmp_path / "db.sqlite3"))
    factory = AdapterFactory()
    manager = StatusManager([P1S], factory, backoff=FAST, watchdog_interval_s=0.05)
    factory.controls["p1s"].set_initial(state=PrintState.IDLE, nozzle_diameter=0.4, errors=[], job_name=None)
    jobs = JobService(svc.db, manager, JobServiceConfig(files_dir=tmp_path / "files", reconcile_interval_s=0.05),
                      audit=svc.auth.audit)
    with TestClient(create_app(manager, svc.auth, svc.repo, jobs=jobs, slicer=_offline_client())) as c:
        login(c)
        end = time.time() + 3
        while time.time() < end and not manager.view("p1s")["fields"]["state"]["known"]:
            time.sleep(0.05)
        src, jid = _failed_job(jobs.slicing, jobs.archive, tmp_path)
        page = c.get(f"/files/{src}").text
        assert f'action="/slice-jobs/{jid}/manual"' in page and "Upload sliced file" in page
        wrong = files.bambu_3mf(tmp_path / "w.gcode.3mf", model_id="C12", nozzle="0.6", filaments=["PETG"])
        r = c.post(f"/slice-jobs/{jid}/manual", data={"csrf": csrf_of(page)},
                   files={"file": ("w.gcode.3mf", wrong.read_bytes())})
        assert r.status_code == 400 and "The file does not fit the slice job" in r.text
        good = files.bambu_3mf(tmp_path / "g.gcode.3mf", model_id="C12", nozzle="0.4", filaments=["PETG"])
        r = c.post(f"/slice-jobs/{jid}/manual", data={"csrf": csrf_of(page)},
                   files={"file": ("g.gcode.3mf", good.read_bytes())}, follow_redirects=False)
        assert r.status_code == 303
        fid = int(r.headers["location"].rsplit("/", 1)[1])
        assert jobs.slicing.get(jid)["result_id"] == fid
        page = c.get(f"/files/{src}").text
        assert "Done, sliced by hand (admin)" in page and f'action="/slice-jobs/{jid}/manual"' not in page
        r = c.post(f"/slice-jobs/{jid}/manual", data={"csrf": "wrong"},
                   files={"file": ("g.gcode.3mf", good.read_bytes())})
        assert r.status_code == 403


# --- open in OrcaSlicer (A1) ------------------------------------------------------------
def test_project_download_and_the_fallback_on_the_file_page(tmp_path):
    """A slicing that fails in the slicer leaves a project to open in OrcaSlicer. A failure before the slicer
    ran gives the fallback: the model and the profiles to choose (or that they are unknown).
    """
    import asyncio
    import io
    import os
    import stat
    import sys
    import zipfile
    from fastapi.testclient import TestClient
    from app.adapters.registry import AdapterFactory
    from app.domain.jobs import JobService, JobServiceConfig
    from app.domain.manager import StatusManager
    from app.domain.status import PrintState
    from app.web.app import create_app
    from tests.conftest import FAST, P1S, Services, login
    from tests.test_slicer_service import FAKE, _profiles
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "slicer"))
    from printfarm_slicer.server import create_app as slicer_app

    fake = tmp_path / "orca-slicer"
    fake.write_text(FAKE.replace("#!/usr/bin/env python3", "#!" + sys.executable))
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    os.environ["PRINTFARM_SLICER_DATADIR"] = str(tmp_path / "dd")
    sapp = slicer_app(binary=fake, profile_roots=[_profiles(tmp_path)], key="k", vendors=["BBL"],
                      user_profiles=tmp_path / "own")
    client = SlicerClient(SlicerConfig("http://slicer", "k"), transport=httpx.ASGITransport(app=sapp))
    svc = Services(str(tmp_path / "db.sqlite3"))
    factory = AdapterFactory()
    manager = StatusManager([P1S], factory, backoff=FAST, watchdog_interval_s=0.05)
    factory.controls["p1s"].set_initial(state=PrintState.IDLE, nozzle_diameter=0.4, errors=[], job_name=None)
    jobs = JobService(svc.db, manager, JobServiceConfig(files_dir=tmp_path / "files", reconcile_interval_s=0.05),
                      audit=svc.auth.audit)
    with TestClient(create_app(manager, svc.auth, svc.repo, jobs=jobs, slicer=client)) as c:
        login(c)
        sl = jobs.slicing
        src = jobs.archive.add(_stl(tmp_path / "toobig.stl"), "toobig.stl", "admin")
        jid = sl.create(src, model="P1S", nozzle=0.4, material="PETG", user="admin")

        async def run():
            async with sapp.router.lifespan_context(sapp):
                for _ in range(100):
                    await sl.tick()
                    if sl.get(jid)["state"] in ("done", "failed"):
                        return
                    await asyncio.sleep(0.05)
        asyncio.run(run())
        assert sl.get(jid)["state"] == "failed" and sl.project_for(jid) is not None
        page = c.get(f"/files/{src}").text
        assert f'href="/slice-jobs/{jid}/project"' in page and "Open in OrcaSlicer" in page
        r = c.get(f"/slice-jobs/{jid}/project")
        assert r.status_code == 200 and "P1S%200.4%20mm%20PETG.3mf" in r.headers["content-disposition"]
        args = json.loads(zipfile.ZipFile(io.BytesIO(r.content)).read("Metadata/used.json"))["args"]
        assert "--slice" not in args

        # The fallback: failed before the slicer ran (no profiles), no project
        jid2 = sl.create(src, model="P1S", nozzle=0.6, material="PLA", user="admin")
        sl._fail(jid2, "no_printer_profile", "P1S 0.6")
        page = c.get(f"/files/{src}").text
        assert f'href="/slice-jobs/{jid2}/source"' in page and "The app found no profiles for this job" in page
        assert c.get(f"/slice-jobs/{jid2}/project").status_code == 404
        r = c.get(f"/slice-jobs/{jid2}/source")
        assert r.status_code == 200 and "toobig.stl" in r.headers["content-disposition"]


# --- the full OrcaSlicer in the browser (optional link) ---------------------------------
def test_gui_address_is_validated_and_only_a_link():
    from app.db import Database
    from app.domain.slicing import load_gui_url, save_gui_url
    import tempfile
    db = Database(str(Path(tempfile.mkdtemp()) / "db.sqlite3"))
    db.migrate() if hasattr(db, "migrate") else None
    assert load_gui_url(db) == ""
    assert save_gui_url(db, " http://server:3001/ ", "admin") == "http://server:3001/" == load_gui_url(db)
    for bad in ("server:3001", "javascript:alert(1)", "ftp://server", "http://user:pw@server", "http://",
                "http://server/a b", 'http://server/"><script>', "http://server/" + "a" * 300):
        with pytest.raises(SlicingError) as e:
            save_gui_url(db, bad, "admin")
        assert e.value.msg.key == "slicer.gui.err.url"
    assert load_gui_url(db) == "http://server:3001/"
    assert save_gui_url(db, "", "admin") == "" == load_gui_url(db)


def test_failed_job_shows_the_hint_until_the_address_is_added_then_the_button(tmp_path):
    import time
    from fastapi.testclient import TestClient
    from app.adapters.registry import AdapterFactory
    from app.domain.jobs import JobService, JobServiceConfig
    from app.domain.manager import StatusManager
    from app.domain.status import PrintState
    from app.web.app import create_app
    from tests.conftest import FAST, P1S, Services, csrf_of, login
    svc = Services(str(tmp_path / "db.sqlite3"))
    factory = AdapterFactory()
    manager = StatusManager([P1S], factory, backoff=FAST, watchdog_interval_s=0.05)
    factory.controls["p1s"].set_initial(state=PrintState.IDLE, nozzle_diameter=0.4, errors=[], job_name=None)
    jobs = JobService(svc.db, manager, JobServiceConfig(files_dir=tmp_path / "files", reconcile_interval_s=0.05),
                      audit=svc.auth.audit)
    with TestClient(create_app(manager, svc.auth, svc.repo, jobs=jobs, slicer=_offline_client())) as c:
        login(c)
        end = time.time() + 3
        while time.time() < end and not manager.view("p1s")["fields"]["state"]["known"]:
            time.sleep(0.05)
        src, _jid = _failed_job(jobs.slicing, jobs.archive, tmp_path)
        page = c.get(f"/files/{src}").text
        assert "the full OrcaSlicer can run in the browser" in page and 'href="/admin/slicer#slicerGui"' in page
        assert "Open OrcaSlicer</a>" not in page
        # The Files page has the button only when the address is there: no dead button, and no hint.
        files = c.get("/files").text
        assert "Open OrcaSlicer" not in files and "the full OrcaSlicer can run in the browser" not in files
        admin = c.get("/admin/slicer").text
        assert "OrcaSlicer in the browser" in admin and 'action="/admin/slicer/gui"' in admin
        r = c.post("/admin/slicer/gui", data={"csrf": csrf_of(admin), "gui_url": "javascript:alert(1)"})
        assert r.status_code == 400 and "starts with http://" in r.text
        r = c.post("/admin/slicer/gui", data={"csrf": "wrong", "gui_url": "http://orca.lan:3001"})
        assert r.status_code == 403
        r = c.post("/admin/slicer/gui", data={"csrf": csrf_of(admin), "gui_url": "http://orca.lan:3001"},
                   follow_redirects=False)
        assert r.status_code == 303
        page = c.get(f"/files/{src}").text
        assert '<a class="btn" href="http://orca.lan:3001" target="_blank" rel="noopener noreferrer">Open OrcaSlicer</a>' in page
        assert "the full OrcaSlicer can run in the browser" not in page
        files = c.get("/files").text
        assert '<a class="btn" href="http://orca.lan:3001" target="_blank" rel="noopener noreferrer">Open OrcaSlicer</a>' in files
        template = (Path(__file__).resolve().parents[1] / "app/web/templates/files.html").read_text()
        assert "{% if user.has_role('operator') and slice_gui_url %}" in template  # operators only
        r = c.post("/admin/slicer/gui", data={"csrf": csrf_of(admin), "gui_url": ""}, follow_redirects=False)
        assert r.status_code == 303 and "Open OrcaSlicer</a>" not in c.get(f"/files/{src}").text
