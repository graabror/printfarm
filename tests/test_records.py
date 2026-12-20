"""Quality records (docs/features/quality-records.md): simulated prints end to end through the web app, the folder,
the HTML report and its export, inspection, qualification, roles, the feature switch and the migration.

The first version of these tests came with the contribution the feature grew from (pull request 1)."""
from __future__ import annotations

import asyncio
import dataclasses
import hashlib
import io
import json
import re
import sqlite3
import subprocess
import shutil
import time
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.adapters.base import PrinterConfig
from app.adapters.registry import AdapterFactory
from app.db import SCHEMA, Database
from app.domain import record_report
from app.domain.jobs import JobService, JobServiceConfig
from app.domain.manager import StatusManager
from app.domain.records import CSV_COLUMNS, RecordService, check_sums, mask_serial, safe_part, summarise
from app.domain.status import PrintState
from app.web.app import create_app
from tests.conftest import CORE, FAST, VIEWER_PW, Services, csrf_of, login
from tests.fakes import files

PRUSA = dataclasses.replace(CORE, feeder="single")
# A made-up serial number: never a real one in tests (CLAUDE.md).
BAMBU = PrinterConfig(id="p1s", name="P1S-test", vendor="bambu", model="P1S", transport="sim", stale_after_s=30,
                      serial="00M00A000000000", feeder="external", short_name="B07-2-3", rack_id=None)
OP = ("ola", "operatør-passord-1")
FAST_SETTINGS = {"interval_s": 0.15, "photo_delay_s": 0}


@pytest.fixture
def web(tmp_path, monkeypatch):
    monkeypatch.setenv("PRINTFARM_RECORDS_DIR", str(tmp_path / "records"))
    svc = Services(str(tmp_path / "db.sqlite3"))
    svc.auth.create_user(*OP, "operator")
    factory = AdapterFactory()
    manager = StatusManager([PRUSA, BAMBU], factory, backoff=FAST, watchdog_interval_s=0.05)
    factory.controls["core"].set_initial(state=PrintState.IDLE, nozzle_diameter=0.4, errors=[], job_name=None,
                                         firmware="6.4.0")
    factory.controls["p1s"].set_initial(state=PrintState.IDLE, nozzle_diameter=0.4, errors=[], job_name=None,
                                        firmware="01.08.00.00", ams_units=0, camera_lan=True,
                                        filament={"type": "PETG", "color": "#EC7620", "source": "external"},
                                        trays=({"source": "external", "type": "PETG", "color": "#EC7620"},))
    jobs = JobService(svc.db, manager, JobServiceConfig(files_dir=tmp_path / "files", reconcile_interval_s=0.05),
                      audit=svc.auth.audit)
    app = create_app(manager, svc.auth, svc.repo, jobs=jobs)
    rec: RecordService = app.state.records
    rec.tick_s = 0.05
    rec.photo_retry_s = 0.01
    orig = rec.setting
    rec.setting = lambda n: FAST_SETTINGS.get(n, orig(n))  # faster than the allowed range, for tests only
    client = TestClient(app)
    return svc, factory, jobs, client, tmp_path, rec


def _wait(pred, timeout=8.0, msg=""):
    end = time.time() + timeout
    while time.time() < end:
        v = pred()
        if v:
            return v
        time.sleep(0.03)
    raise AssertionError(f"timeout: {msg}")


def _feature_on(c, db=None):
    """Switch the feature on: through Settings › Features when ``db`` is None (the client is logged in as admin)."""
    if db is not None:
        from app.features import Features
        Features(db).set("records", True, "admin")
        return
    c.app.state.features.preview = frozenset({"records"})  # not finished: listed as for a tester (PRINTFARM_PREVIEW)
    page = c.get("/admin/features")
    assert "Quality records" in page.text
    form = {"csrf": csrf_of(page.text), "records": "1"}
    for name in re.findall(r'type="checkbox" name="([a-z_]+)" value="1" checked', page.text):
        form[name] = "1"
    r = c.post("/admin/features", data=form, follow_redirects=False)
    assert r.status_code in (200, 303), r.text


def _upload(c, tmp, pid):
    if pid == "core":
        p = files.bgcode(tmp / "in.bgcode")
        name = "bracket-v4 Кронштейн.bgcode"
    else:
        p = files.bambu_3mf(tmp / "in.gcode.3mf")
        name = "bracket-v4.gcode.3mf"
    page = c.get("/files")
    r = c.post("/files", data={"csrf": csrf_of(page.text)},
               files={"file": (name, p.read_bytes(), "application/octet-stream")}, follow_redirects=False)
    assert r.status_code == 303, r.text
    return int(r.headers["location"].split("?")[0].rsplit("/", 1)[1])


def _send(c, fid, pid, record=True):
    d = c.get(f"/api/print-options?files={fid}").json()
    body = {"file_ids": [fid], "printers": [pid]}
    if record:
        body["record"] = True
    r = c.post("/api/requests", json=body, headers={"X-CSRF-Token": d["csrf"]})
    if r.status_code == 409:  # a warning to confirm
        body["confirm"] = r.json()["confirm_key"]
        r = c.post("/api/requests", json=body, headers={"X-CSRF-Token": d["csrf"]})
    assert r.status_code == 200, r.text
    return d, r.json()["requests"][0]


def _job_of(jobs, rid):
    return _wait(lambda: jobs.db.one("SELECT * FROM jobs WHERE request_id = ?", (rid,)), msg="job")


def _start(c, jobs, rid):
    """The job is queued after the send; start it if it waits for a confirmation."""
    job = _job_of(jobs, rid)
    jid = job["id"]
    _wait(lambda: jobs.get(jid)["state"] in ("UPLOADED", "START_REQUESTED", "START_ACKED", "START_OBSERVED"), msg="uploaded")
    if jobs.get(jid)["state"] == "UPLOADED":
        page = c.get(f"/jobs/{jid}").text
        c.post(f"/jobs/{jid}/start", data={"csrf": csrf_of(page), "plate_confirmed": "ja"})
    _wait(lambda: jobs.get(jid)["state"] == "START_OBSERVED", msg="observed")
    return jid


def _print(ctl, steps=6, end=PrintState.FINISHED, nozzle2=False):
    for i in range(steps):
        ctl.push(state=PrintState.PRINTING, progress_pct=100.0 * i / steps, layer=i + 1, layer_total=steps,
                 nozzle_temp=248.0 + i % 3, nozzle_target=250.0, bed_temp=69.5, bed_target=70.0,
                 fans=({"key": "part", "pct": 60},), speed_pct=100)
        time.sleep(0.2)
    ctl.push(state=end, progress_pct=100.0 if end == PrintState.FINISHED else 40.0, nozzle_target=0.0, bed_target=0.0)


def _record(rec, jid):
    return _wait(lambda: rec.for_job(jid), msg="record")


@pytest.mark.parametrize("pid", ["core", "p1s"])
def test_full_simulated_print_gives_the_folder_and_awaits_inspection(web, pid):
    svc, factory, jobs, c, tmp, rec = web
    with c:
        login(c, *OP)
        assert c.get("/records").status_code == 404  # the feature is off by default
        d = c.get(f"/api/print-options?files={_upload(c, tmp, pid)}").json()
        assert d["record"] is None  # no check box while the feature is off
        c.cookies.clear()
        login(c)
        _feature_on(c)  # through the page
        c.cookies.clear()
        login(c, *OP)
        fid = _upload(c, tmp, pid)
        d, rid = _send(c, fid, pid)
        assert d["record"]["label"] == "Quality record (qualify this file)"
        assert "Not qualified yet" in d["record"]["lines"][0]["text"]
        assert svc.db.one("SELECT record FROM print_requests WHERE id = ?", (rid,))["record"] == 1
        jid = _start(c, jobs, rid)
        assert jobs.db.one("SELECT record FROM jobs WHERE id = ?", (jid,))["record"] == 1
        r = _record(rec, jid)
        _wait(lambda: rec.get(r["id"])["state"] == "recording", msg="recording")
        _wait(lambda: next(t for t in c.get("/api/printers").json() if t["id"] == pid)["badges"][0]["kind"] == "rec",
              timeout=4, msg="the record mark on the tile")
        _print(factory.controls[pid])
        _wait(lambda: rec.get(r["id"])["state"] == "awaiting_inspection", msg="awaiting")
        r = rec.get(r["id"])
        root = rec.folder(r)
        # folder layout (design 6.1), Windows-safe name
        assert re.fullmatch(r"\d{4}/\d{2}/\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}_[^:\\*?\"<>|]+", r["folder"])
        for name in ("README.txt", "record.json", "SHA256SUMS", "raw/telemetry.csv", "raw/status.jsonl",
                     "raw/events.jsonl", "raw/printer-log.jsonl"):
            assert (root / name).is_file(), name
        # the exact file, its separate hash file, and sha256sum -c
        archived = Path(jobs.get(jid)["stored_path"]).read_bytes()
        copies = [p for p in (root / "file").iterdir() if not p.name.endswith(".sha256")]
        assert len(copies) == 1 and copies[0].read_bytes() == archived
        if shutil.which("sha256sum"):
            assert subprocess.run(["sha256sum", "-c", copies[0].name + ".sha256"], cwd=root / "file",
                                  capture_output=True).returncode == 0
            assert subprocess.run(["sha256sum", "-c", "SHA256SUMS"], cwd=root, capture_output=True).returncode == 0
        assert check_sums(root) == []
        assert r["sums_sha256"] == hashlib.sha256((root / "SHA256SUMS").read_bytes()).hexdigest()
        # telemetry: the columns, unknown as empty, never 0
        lines = (root / "raw" / "telemetry.csv").read_text(encoding="utf-8").splitlines()
        assert lines[0].split(",") == list(CSV_COLUMNS) and len(lines) > 4
        rows = [dict(zip(CSV_COLUMNS, l.split(","))) for l in lines[1:]]
        assert any(x["state"] == "PRINTING" and x["nozzle_temp"] for x in rows)
        assert all(x["chamber_temp"] == "" for x in rows)  # never reported by these printers: empty, not 0
        data = json.loads((root / "record.json").read_text(encoding="utf-8"))
        assert data["outcome"] == "FINISHED" and data["summary"]["channels"]["nozzle"]["max"] >= 248
        proofs = {p["key"]: p["ok"] for p in data["proof"]}
        assert proofs["same_hash"] and proofs["name_hash"] and proofs["size_confirmed"] and proofs["marker_seen"]
        assert proofs["md5_sent"] is (None if pid == "core" else True)
        if pid == "p1s":
            assert r["photo_end"] == "ok" and (root / "photos" / "end.svg").exists()  # the simulator's camera
            # stored masked unless an administrator turns the full serial on
            assert data["printer_at_start"]["serial"] == mask_serial(BAMBU.serial) != BAMBU.serial
        else:
            assert r["photo_end"] == "camera.err.unsupported" and "photo_missing" in r["warnings"]
        # Attention: Records to inspect
        assert "awaits inspection" in c.get("/attention").text
        page = c.get(f"/records/{r['id']}")
        assert page.status_code == 200 and "Awaiting inspection" in page.text
        if pid == "p1s":
            assert BAMBU.serial not in page.text  # masked on the page
        assert c.get(f"/api/records/{r['id']}/series").json()["n"] > 3
        rep = c.get(f"/records/{r['id']}/report")  # a preview before the inspection, not stored
        assert rep.status_code == 200 and "Preview: not inspected" in rep.text
        assert "default-src 'none'" in rep.headers["content-security-policy"]
        assert not list((root / "report").glob("*.html"))
        # no server path on the pages
        assert str(rec.records_dir) not in page.text and str(rec.records_dir) not in c.get("/records").text


def _finished_record(web, pid="core", end=PrintState.FINISHED):
    svc, factory, jobs, c, tmp, rec = web
    _feature_on(c, svc.db)
    login(c, *OP)
    fid = _upload(c, tmp, pid)
    _, rid = _send(c, fid, pid)
    jid = _start(c, jobs, rid)
    r = _record(rec, jid)
    _print(factory.controls[pid], steps=3, end=end)
    _wait(lambda: rec.get(r["id"])["state"] == "awaiting_inspection", msg="awaiting")
    return rec.get(r["id"]), fid, jid


def _verdict(c, rid, **body):
    csrf = csrf_of(c.get("/files").text)
    return c.post(f"/api/records/{rid}/verdict", json=body, headers={"X-CSRF-Token": csrf})


def test_record_off_gives_no_folder_and_no_row(web):
    svc, factory, jobs, c, tmp, rec = web
    with c:
        _feature_on(c, svc.db)
        login(c, *OP)
        fid = _upload(c, tmp, "core")
        _, rid = _send(c, fid, "core", record=False)
        jid = _start(c, jobs, rid)
        time.sleep(0.4)
        assert rec.for_job(jid) is None
        assert svc.db.one("SELECT COUNT(*) AS n FROM quality_records")["n"] == 0
        assert not (tmp / "records").exists() or not any((tmp / "records").rglob("record.json"))


def test_failed_print_is_preset_to_failed_and_approved_is_refused(web):
    svc, factory, jobs, c, tmp, rec = web
    with c:
        r, fid, jid = _finished_record(web, end=PrintState.STOPPED)
        assert r["outcome"] == "CANCELLED"
        assert rec.default_verdict(r) == "failed"
        page = c.get(f"/records/{r['id']}").text
        assert 'value="approved"' not in page and "cannot be Approved" in page
        resp = _verdict(c, r["id"], verdict="approved")
        assert resp.status_code == 409 and resp.json()["key"] == "record.err.not_finished"
        resp = _verdict(c, r["id"], verdict="failed")  # no reason
        assert resp.status_code == 409 and resp.json()["key"] == "record.err.reason"
        resp = _verdict(c, r["id"], verdict="failed", note="Cancelled by the operator: nozzle clog")
        assert resp.status_code == 200 and resp.json()["report_version"] == 1
        assert rec.qualification(r["file_sha256"])["state"] == "failed"


def _flagged_job(svc, jobs, tmp, pid="core"):
    """A job sent with the record flag, made without the dispatcher and without the app's loops: nothing starts it,
    so the test does not race the simulator (review of pull request 1, finding 9)."""
    fid = jobs.archive.add(files.bgcode(tmp / "in.bgcode"), "part.bgcode", "admin")
    jid = jobs.create_from_file(pid, fid, "admin")
    # waiting to be sent (the printers are not connected here, so the fit check may have said no)
    svc.db.execute("UPDATE jobs SET record = 1, state = 'VALIDATED' WHERE id = ?", (jid,))
    return jid


def test_start_never_observed_gives_abandoned(web):
    svc, factory, jobs, c, tmp, rec = web
    _feature_on(c, svc.db)
    jid = _flagged_job(svc, jobs, tmp)
    asyncio.run(rec.tick())  # the app's loop is not running (no "with c"): one round by hand
    r = rec.for_job(jid)
    assert r is not None and r["state"] == "armed"
    jobs.db.execute("UPDATE jobs SET state = 'CANCELLED' WHERE id = ?", (jid,))  # discarded before the start
    asyncio.run(rec.tick())
    r = rec.get(r["id"])
    assert r["state"] == "abandoned"
    root = rec.folder(r)
    assert '"abandoned"' in (root / "raw" / "events.jsonl").read_text(encoding="utf-8")
    assert check_sums(root) == []


def test_feature_off_makes_nothing_and_the_loop_rests(web):
    svc, factory, jobs, c, tmp, rec = web
    with c:
        login(c, *OP)
        fid = _upload(c, tmp, "core")
        d = c.get(f"/api/print-options?files={fid}").json()
        assert d["record"] is None  # no check box
        _, rid = _send(c, fid, "core")  # a flag sent anyway is dropped while the feature is off
        assert svc.db.one("SELECT record FROM print_requests WHERE id = ?", (rid,))["record"] == 0
        jid = _start(c, jobs, rid)
        assert jobs.db.one("SELECT record FROM jobs WHERE id = ?", (jid,))["record"] == 0
        time.sleep(0.3)
    assert svc.db.one("SELECT COUNT(*) AS n FROM quality_records")["n"] == 0
    assert not rec.records_dir.exists()
    # Even a flagged job gets no record while the feature is off, and once nothing is left the loop reads nothing
    jid = _flagged_job(svc, jobs, tmp)
    asyncio.run(rec.tick())
    assert rec._resting and rec.for_job(jid) is None
    rec.pending_jobs = lambda: (_ for _ in ()).throw(AssertionError("read while off"))
    rec.db = None  # any read would fail
    asyncio.run(rec.tick())
    assert rec.active == {} and rec.recording_printers() == {}


def test_a_recording_that_runs_when_the_feature_is_switched_off_finishes(web):
    svc, factory, jobs, c, tmp, rec = web
    with c:
        _feature_on(c, svc.db)
        login(c, *OP)
        fid = _upload(c, tmp, "core")
        _, rid = _send(c, fid, "core")
        jid = _start(c, jobs, rid)
        r = _record(rec, jid)
        _wait(lambda: rec.get(r["id"])["state"] == "recording", msg="recording")
        from app.features import Features
        Features(svc.db).set("records", False, "admin")
        _print(factory.controls["core"], steps=3)
        _wait(lambda: rec.get(r["id"])["state"] == "awaiting_inspection", msg="finished while off")
        _wait(lambda: rec._resting, msg="then the loop rests")
        assert c.get(f"/records/{r['id']}").status_code == 404  # hidden, not deleted


def test_restart_in_the_middle_continues_and_marks_the_gap(web, tmp_path):
    svc, factory, jobs, c, tmp, rec = web
    with c:
        _feature_on(c, svc.db)
        login(c, *OP)
        fid = _upload(c, tmp, "core")
        _, rid = _send(c, fid, "core")
        jid = _start(c, jobs, rid)
        r = _record(rec, jid)
        _wait(lambda: rec.get(r["id"])["state"] == "recording")
        factory.controls["core"].push(state=PrintState.PRINTING, nozzle_temp=249.0, nozzle_target=250.0)
        time.sleep(0.4)
    # "restart": a new service on the same database and folder, after a pause with no samples
    time.sleep(0.5)
    again = RecordService(svc.db, jobs.manager, records_dir=rec.records_dir, camera=None)
    again.setting = rec.setting
    import asyncio
    asyncio.run(again.tick())
    assert again.get(r["id"])["state"] == "recording"
    events = (again.folder(r) / "raw" / "events.jsonl").read_text(encoding="utf-8")
    assert '"app_restart"' in events
    again.close()


def test_roles_viewer_cannot_inspect_operator_cannot_delete(web):
    svc, factory, jobs, c, tmp, rec = web
    with c:
        r, fid, jid = _finished_record(web)
        c.cookies.clear()
        login(c, "leser", VIEWER_PW)
        assert c.get(f"/records/{r['id']}").status_code == 200  # viewers see
        assert c.get(f"/records/{r['id']}/report").status_code == 200  # and export the report
        assert c.get(f"/records/{r['id']}/folder.zip").status_code == 403  # the folder is for operators
        assert _verdict(c, r["id"], verdict="approved").status_code == 403
        c.cookies.clear()
        login(c, *OP)
        assert _verdict(c, r["id"], verdict="approved").status_code == 200
        assert c.get(f"/records/{r['id']}/folder.zip").status_code == 200
        page = c.get(f"/records/{r['id']}").text
        assert c.post(f"/records/{r['id']}/delete", data={"csrf": csrf_of(page)}).status_code == 403
        assert c.post(f"/records/{r['id']}/revoke", data={"csrf": csrf_of(page), "reason": "x"}).status_code == 403
        assert c.get("/settings/records").status_code == 403
        c.cookies.clear()
        login(c)
        page = c.get(f"/records/{r['id']}").text
        r2 = c.post(f"/records/{r['id']}/delete", data={"csrf": csrf_of(page)}, follow_redirects=False)
        assert r2.status_code == 303 and rec.get(r["id"]) is None
        assert (rec.records_dir / "deleted" / r["folder"]).is_dir()  # moved, not erased
        assert svc.db.one("SELECT 1 FROM audit_log WHERE action = 'record_deleted'")


def test_correction_writes_v2_keeps_v1_and_history(web):
    svc, factory, jobs, c, tmp, rec = web
    with c:
        r, fid, jid = _finished_record(web)
        assert _verdict(c, r["id"], verdict="approved", note="OK", plate_type="Satin sheet", lot="L-1").status_code == 200
        assert rec.qualification(r["file_sha256"], "CORE One")["state"] == "qualified"
        resp = _verdict(c, r["id"], verdict="rejected", defects=["stringing", "surface"])
        assert resp.status_code == 200 and resp.json()["report_version"] == 2
        root = rec.folder(r)
        assert (root / "report" / "QA-report-v1.html").exists() and (root / "report" / "QA-report-v2.html").exists()
        assert "Approved" in (root / "report" / "QA-report-v1.html").read_text(encoding="utf-8")  # v1 is kept as it was
        assert [h["verdict"] for h in rec.history(r["id"])] == ["approved", "rejected"]
        assert rec.qualification(r["file_sha256"])["state"] == "failed"
        assert check_sums(root) == []
        assert svc.db.one("SELECT 1 FROM audit_log WHERE action = 'record_corrected'")


def test_the_report_stands_alone_and_an_export_is_a_marked_extract(web):
    svc, factory, jobs, c, tmp, rec = web
    with c:
        r, fid, jid = _finished_record(web, pid="p1s")
        _verdict(c, r["id"], verdict="approved", note="Кронштейн перевірено <b>ok</b>")
        root = rec.folder(r)
        stored = root / "report" / "QA-report-v1.html"
        html = stored.read_text(encoding="utf-8")
        # complete and alone: no script, nothing loaded from elsewhere, the photo and the graph inside
        assert "<script" not in html.lower() and "http://" not in html and "https://" not in html
        assert "data:image/svg+xml;base64," in html and "<svg class=\"report-graph\"" in html and "@media print" in html
        assert "bracket-v4" in html and "Кронштейн перевірено &lt;b&gt;ok&lt;/b&gt;" in html and "Approved" in html
        assert "QA-report-v1.html" in (root / "SHA256SUMS").read_text(encoding="utf-8")
        assert BAMBU.serial not in html  # stored masked
        # the stored report, served as a page that cannot run anything
        page = c.get(f"/records/{r['id']}/report?v=1")
        assert page.status_code == 200 and page.text == html
        assert "default-src 'none'" in page.headers["content-security-policy"]
        # the export page ticks the defaults; the serial number is off by default
        exp = c.get(f"/records/{r['id']}/export").text
        assert 'value="graph" checked' in exp and 'value="serial" checked' not in exp
        out = c.get(f"/records/{r['id']}/export/report", params=[("v", "1"), ("part", "graph"), ("part", "inspection")])
        assert out.status_code == 200
        sha = hashlib.sha256(stored.read_bytes()).hexdigest()
        assert "Extract of the stored report QA-report-v1.html" in out.text and sha in out.text
        assert "report-graph" in out.text and "Кронштейн" in out.text
        assert "data:image/svg+xml" not in out.text and "SHA256SUMS when" not in out.text  # photo and proof left out
        assert mask_serial(BAMBU.serial) not in out.text
        with_serial = c.get(f"/records/{r['id']}/export/report", params=[("part", "machine"), ("part", "serial")])
        assert mask_serial(BAMBU.serial) in with_serial.text
        assert c.get(f"/records/{r['id']}/export/report?v=9").status_code == 404
        # the zip with a choice: without the raw data
        z = c.get(f"/records/{r['id']}/folder.zip", params=[("pick", "1"), ("part", "file"), ("part", "report")])
        names = zipfile.ZipFile(io.BytesIO(z.content)).namelist()
        assert any(n.endswith("/record.json") for n in names) and any("/report/QA-report-v1.html" in n for n in names)
        assert not any("/raw/" in n for n in names) and not any("/photos/" in n for n in names)


def test_report_in_ukrainian_has_a_decimal_comma_in_numbers_only(web):
    svc, factory, jobs, c, tmp, rec = web
    with c:
        r, fid, jid = _finished_record(web)
    html = record_report.build(rec.folder(r), t=lambda k, **p: rec.tr.t(k, "uk", **p), lang="uk",
                               options={"record": rec.get(r["id"]), "app_version": "1.0.20"})
    assert "0,4 mm" in html and "0.4 mm" not in html and "1.0.20" in html  # a version number keeps its points
    html = record_report.build(rec.folder(r), t=lambda k, **p: rec.tr.t(k, "en", **p), lang="en",
                               options={"record": rec.get(r["id"]), "app_version": "1.0.20"})
    assert "0.4 mm" in html and "0,4 mm" not in html


def test_folder_names_are_unique_and_windows_safe():
    bad = 'a:b\\c/d*e?f"g<h>i|j'
    s = safe_part(bad)
    assert not set(':\\/*?"<>|') & set(s)
    assert safe_part("Кронштейн v2") == "Кронштейн-v2"
    assert safe_part("...") == "x" and len(safe_part("x" * 100)) == 40


def test_qualification_new_hash_is_not_qualified_and_revoke_needs_admin_and_reason(web):
    svc, factory, jobs, c, tmp, rec = web
    with c:
        r, fid, jid = _finished_record(web)
        _verdict(c, r["id"], verdict="approved")
        f = jobs.archive.get(fid)
        assert rec.qualification(f["sha256"])["state"] == "qualified"
        assert rec.qualification("0" * 64)["state"] == "none"  # a re-sliced file has another hash
        # badge in Files and the Qualified files page
        assert "qbadge" in c.get("/files").text
        q = c.get("/files/qualified")
        assert q.status_code == 200 and r["file_name"] in q.text
        assert r["file_name"] in c.get("/files/qualified?format=csv").text
        assert c.get(f"/files/{fid}").text.count(f"/records/{r['id']}") >= 1
        c.cookies.clear()
        login(c)
        page = c.get(f"/records/{r['id']}").text
        resp = c.post(f"/records/{r['id']}/revoke", data={"csrf": csrf_of(page), "reason": ""}, follow_redirects=False)
        assert "error=" in resp.headers["location"]
        assert rec.qualification(f["sha256"])["state"] == "qualified"
        c.post(f"/records/{r['id']}/revoke", data={"csrf": csrf_of(page), "reason": "New material batch"})
        assert rec.qualification(f["sha256"])["state"] == "revoked"
        assert "Revoked" in c.get("/files").text
        assert r["file_name"] not in c.get("/files/qualified").text


def test_feature_off_answers_404(web):
    svc, factory, jobs, c, tmp, rec = web
    with c:
        login(c)
        for path in ("/records", "/records/1", "/files/qualified", "/settings/records", "/api/records/1/series"):
            assert c.get(path).status_code == 404, path


def test_settings_page_saves_and_refuses_out_of_range(web):
    svc, factory, jobs, c, tmp, rec = web
    with c:
        _feature_on(c, svc.db)
        login(c)
        page = c.get("/settings/records")
        assert page.status_code == 200
        form = {"csrf": csrf_of(page.text), "interval_s": "3", "photo_delay_s": "20", "band_c": "5",
                "report_lang": "uk", "site_name": "Training farm", "serial_full": "1", "part": ["graph", "serial"]}
        r = c.post("/settings/records", data=form, follow_redirects=False)
        assert "error=" in r.headers["location"]
        form["interval_s"] = "15"
        c.post("/settings/records", data=form)
        assert svc.db.one("SELECT value FROM settings WHERE key = 'records.interval_s'")["value"] == "15"
        assert svc.db.one("SELECT value FROM settings WHERE key = 'records.report_lang'")["value"] == "uk"
        assert rec.export_defaults() == ["serial", "graph"] and rec.setting("serial_full") is True
        assert str(rec.records_dir) not in page.text  # no server path


RECORDS_SCHEMA = 53  # the migration that brought quality records


def _db_at(path, version):
    """A database made by the migrations up to ``version``, as an older printfarm left it."""
    conn = sqlite3.connect(path)
    for i, script in enumerate(SCHEMA[:version], start=1):
        conn.executescript("BEGIN;" + (script(conn) if callable(script) else script) + f"PRAGMA user_version = {i}; COMMIT;")
    return conn


def test_migration_from_the_schema_before_records(tmp_path):
    _db_at(tmp_path / "a.sqlite3", RECORDS_SCHEMA - 1).close()
    db = Database(tmp_path / "a.sqlite3")
    assert db.one("PRAGMA user_version")[0] == len(SCHEMA)
    assert {r[1] for r in db.all("PRAGMA table_info(jobs)")} >= {"record", "timelapse"}
    assert db.one("SELECT name FROM sqlite_master WHERE name = 'quality_records'") is not None
    db.close()


def test_migration_on_a_database_from_the_contributors_build(tmp_path):
    """The contributor's build made the tables and columns at run time and left the schema number as it was."""
    conn = _db_at(tmp_path / "b.sqlite3", RECORDS_SCHEMA - 1)
    conn.executescript("ALTER TABLE print_requests ADD COLUMN record INTEGER NOT NULL DEFAULT 0;"
                       "ALTER TABLE jobs ADD COLUMN record INTEGER NOT NULL DEFAULT 0;"
                       "CREATE TABLE quality_records (id INTEGER PRIMARY KEY, job_id INTEGER, printer_id TEXT NOT NULL,"
                       " printer_name TEXT NOT NULL, model TEXT NOT NULL, folder TEXT NOT NULL UNIQUE, state TEXT NOT NULL,"
                       " armed_by TEXT NOT NULL, armed_at TEXT NOT NULL, started_at TEXT, ended_at TEXT, outcome TEXT,"
                       " verdict TEXT, defects TEXT NOT NULL DEFAULT '[]', note TEXT NOT NULL DEFAULT '',"
                       " lot TEXT NOT NULL DEFAULT '', plate_type TEXT NOT NULL DEFAULT '', verdict_by TEXT, verdict_at TEXT,"
                       " report_version INTEGER NOT NULL DEFAULT 0, photo_end TEXT, warnings TEXT NOT NULL DEFAULT '[]',"
                       " file_id INTEGER, file_sha256 TEXT NOT NULL, file_name TEXT NOT NULL, nozzle REAL,"
                       " material TEXT NOT NULL DEFAULT '', process_key TEXT NOT NULL, sums_sha256 TEXT,"
                       " revoked_by TEXT, revoked_at TEXT, revoke_reason TEXT);"
                       "INSERT INTO quality_records (printer_id, printer_name, model, folder, state, armed_by, armed_at,"
                       " file_sha256, file_name, process_key) VALUES ('p', 'P', 'P1S', '2026/12/x', 'inspected', 'a',"
                       " '2026-12-10T10:00:00+00:00', 'ab', 'x.3mf', 'P1S');")
    conn.close()
    db = Database(tmp_path / "b.sqlite3")
    assert db.one("PRAGMA user_version")[0] == len(SCHEMA)
    assert db.one("SELECT folder FROM quality_records")["folder"] == "2026/12/x"  # kept
    assert db.one("SELECT name FROM sqlite_master WHERE name = 'quality_record_verdicts'") is not None
    db.close()


def test_summary_maths(tmp_path):
    p = tmp_path / "t.csv"
    rows = [",".join(CSV_COLUMNS)]
    base = 1_800_000_000
    for i in range(30):
        st = "PREPARING" if i < 3 else "PRINTING"
        noz = 200 + i * 10 if i < 3 else (240.0 if i == 15 else 250.0)
        vals = {c: "" for c in CSV_COLUMNS}
        vals.update(time=time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime(base + i * 10)), state=st,
                    nozzle_temp=str(noz), nozzle_target="250", bed_temp="70", bed_target="70", fresh="1")
        rows.append(",".join(vals[c] for c in CSV_COLUMNS))
    p.write_text("\n".join(rows) + "\n")
    s = summarise(p, band=5, interval_s=10)
    n = s["channels"]["nozzle"]
    assert n["min"] == 240 and n["max"] == 250 and n["largest_drop"] == 10 and n["largest_drop_s"] == 10
    assert 95 < n["within_pct"] < 100
    assert "chamber" not in s["channels"]


def test_print_dialog_draws_the_record_box_inside_render():
    """Regression (found on a real Pi, 2026-12-10): the box was added in count(), where ``html`` does not exist; the
    dialog then threw and showed "Nothing was sent. Try again." as soon as the feature was on."""
    js = (Path(__file__).resolve().parents[1] / "app" / "web" / "static" / "js" / "print.js").read_text(encoding="utf-8")
    render = js[js.index("function render()"):js.index("function anyRacks()")]
    count = js[js.index("function count()"):js.index("function open(")]
    assert "data-record" in render and render.index("data-record") < render.index("body.innerHTML = html")
    assert "html" not in count


def test_fsync_runs_off_the_event_loop(web, monkeypatch):
    """Quality review 2026-12-11: an fsync on a slow disk must not hold up the loop."""
    import threading
    import app.domain.records as records_mod
    svc, factory, jobs, c, tmp, rec = web
    _feature_on(c, svc.db)
    jid = _flagged_job(svc, jobs, tmp)
    asyncio.run(rec.tick())
    r = rec.for_job(jid)
    threads = []
    real = records_mod.os.fsync
    monkeypatch.setattr(records_mod.os, "fsync", lambda fd: (threads.append(threading.current_thread()), real(fd)))

    async def round_():
        rec.sample_one(dict(r))
        rec._open[r["id"]].last_fsync = -1e9  # due now
        rec.sample_one(dict(r))
        rec._close(r["id"])
    asyncio.run(round_())  # asyncio.run waits for the worker threads before it returns
    assert len(threads) == 4  # two files, once when due and once at the close
    assert threading.main_thread() not in threads
    assert (rec.folder(r) / "raw" / "telemetry.csv").read_text(encoding="utf-8").count("\n") >= 3
