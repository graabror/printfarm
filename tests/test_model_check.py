"""The model a printer names itself, against the registered one (feedback 2026-12-11: a P2S had been registered
as a P1S, and nothing said so). Shown on the tile, in the panel, on the edit page and in Test connection; it blocks
nothing."""
from __future__ import annotations

import asyncio
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.adapters import probe as probe_mod
from app.adapters.bambu.codec import BambuStatusParser, reported_model
from app.adapters.registry import AdapterFactory
from app.domain.manager import StatusManager
from app.domain.status import Connection, StatusDelta
from app.i18n import Msg, Translator
from app.web.app import create_app
from app.web.tiles import tile as build_tile
from tests.conftest import Services, csrf_of, login, wait_until
from tests.fakes.bambu import fixture
from tests.test_cards_k7_k12 import _view

ROOT = Path(__file__).resolve().parents[1]

BAMBU = {"vendor": "bambu", "name": "P1S verksted", "model": "P1S", "host": "192.168.50.20",
         "serial": "TESTSERIAL00001", "access_code": "ABCD1234"}


def test_the_model_comes_from_a_real_get_version():
    msg = fixture("real/p2s_01.03.00.00_get_version.json")
    assert BambuStatusParser().parse(msg).values == {"firmware": "01.03.00.00", "reported_model": "P2S"}


@pytest.mark.parametrize("name,model", [("Bambu Lab P2S", "P2S"), ("Bambu Lab H2C", "H2C"), ("Bambu Lab X1 Carbon", "X1C"),
                                        ("Bambu Lab A1 Mini", "A1 mini"), ("WTM", None), ("", None), (None, None),
                                        ("Bambu Lab Z9", None)])
def test_only_a_name_we_know_becomes_a_model(name, model):
    assert reported_model(name) == model


def _with_model(model):
    base = _view({"state": "IDLE", "errors": []})
    return {**base, "fields": {**base["fields"], "reported_model": {"known": True, "value": model}}}


def test_the_tile_warns_when_the_printer_names_another_model():
    t = build_tile(_with_model("P2S"), Translator(), "en")
    (w,) = t["errors"]
    assert w == {"code": None, "severity": "warning", "hint": None,
                 "text": "Registered as P1S, but the printer reports P2S. Change the model under Edit."}
    assert t["cls"] == "idle"  # it blocks nothing
    # 2026-12-19 (operator): it counts under Attention too, with a reason of its own
    assert t["attention"] and t["attention_keys"] == ["attn.model_mismatch"]
    assert t["attention_text"] == ["Reports another model"]


def test_an_unknown_or_agreeing_model_is_no_attention():
    assert not build_tile(_with_model("P1S"), Translator(), "en")["attention"]
    assert not build_tile(_with_model(None), Translator(), "en")["attention"]
    off = _with_model("P2S")
    assert build_tile({**off, "connection": "DISCONNECTED"}, Translator(), "en")["attention_keys"] == ["attn.off"]


def test_attention_lists_the_printer_and_the_menu_counts_it(farm):
    _, manager, c, row = farm
    manager._snapshots[row["id"]].apply(StatusDelta(state="IDLE"), 0.0, datetime.now(timezone.utc))
    manager._snapshots[row["id"]].set_connection(Connection.CONNECTED)
    _reports(manager, row["id"], "P2S")
    with c:
        login(c)
        manager._publish(row["id"])  # as the status stream does, so the kept tiles follow
        page = c.get("/attention").text
    assert "Reports another model" in page
    badge = page[page.index('id="navAttn"'):page.index("</span>", page.index('id="navAttn"'))]
    assert "hidden" not in badge and badge.endswith(">1")  # the menu counts it
    assert "Registered as P1S, but the printer reports P2S. The app changes it when the printer is free." in page
    assert "<code>None</code>" not in page


def test_no_warning_when_the_model_agrees_or_is_unknown():
    assert build_tile(_with_model("P1S"), Translator(), "en")["errors"] == []
    assert build_tile(_view({"state": "IDLE", "errors": []}), Translator(), "en")["errors"] == []  # older views  # older views have no such field


@pytest.fixture
def farm(tmp_path):
    svc = Services(str(tmp_path / "db.sqlite3"))
    manager = StatusManager([], AdapterFactory(svc.repo))
    client = TestClient(create_app(manager, svc.auth, svc.repo, start_manager=False))
    with client:
        login(client)
        client.post("/admin/printers", data={**BAMBU, "csrf": csrf_of(client.get("/").text)})
    (row,) = svc.repo.list()
    return svc, manager, client, row


def _reports(manager, pid, model):
    snap = manager._snapshots[pid]
    snap.apply(StatusDelta(reported_model=model), 0.0, datetime.now(timezone.utc))


def test_the_edit_page_offers_the_model_the_printer_names(farm):
    _, manager, c, row = farm
    with c:
        login(c)
        assert 'id="modelUse"' not in c.get(f"/admin/printers/{row['id']}/edit").text
        _reports(manager, row["id"], "P2S")
        page = c.get(f"/admin/printers/{row['id']}/edit").text
    assert "The printer reports P2S, but it is registered as P1S." in page
    assert 'id="modelUse" data-model="P2S"' in page and "Use P2S" in page
    # the label holds only the select: the warning and the button stand after it, and describe the select
    label = page[page.index('<select name="model"') - 200:page.index("</select>")]
    assert "modelUse" not in label and 'aria-describedby="modelWarn"' in label
    assert page.index("</select>") < page.index('id="modelWarn"') < page.index('id="modelUse"')
    assert page.index("</select>") + 20 > page.index("</label>", page.index("</select>"))


def test_test_connection_names_the_model_and_warns(farm, monkeypatch):
    _, _, c, row = farm

    class Fake:
        async def run(self, sink):
            sink.session_started()
            sink.update(StatusDelta(firmware="01.03.00.00", reported_model="P2S"))
            sink.update(StatusDelta(state="IDLE"))
            await asyncio.sleep(3600)

        async def close(self):
            pass

    monkeypatch.setattr(probe_mod, "build", lambda cfg, secret, fp: Fake())
    with c:
        login(c)
        r = c.post("/admin/printers/test", data={**BAMBU, "access_code": "", "id": row["id"],
                                                 "csrf": csrf_of(c.get("/").text)}).json()
        ok = c.post("/admin/printers/test", data={**BAMBU, "model": "P2S", "access_code": "", "id": row["id"],
                                                  "csrf": csrf_of(c.get("/").text)}).json()
    assert r == {"ok": True, "warn": True, "text": "The printer answers · P2S · Firmware 01.03.00.00. "
                                                   "The printer reports P2S, but it is registered as P1S."}
    assert ok == {"ok": True, "warn": False, "text": "The printer answers · P2S · Firmware 01.03.00.00"}


def _slow_version(delay):
    class Fake:
        async def run(self, sink):
            sink.session_started()
            sink.update(StatusDelta(state="IDLE"))
            if delay is not None:
                await asyncio.sleep(delay)
                sink.update(StatusDelta(firmware="01.03.00.00", reported_model="P2S"))
            await asyncio.sleep(3600)

        async def close(self):
            pass
    return Fake


def test_test_connection_waits_for_get_version_after_the_first_state(farm, monkeypatch):
    """2026-12-19: the first status could come before the answer to get_version, and the test then said nothing of
    the model. It now waits a little for it, and says so when it does not come."""
    _, _, c, row = farm
    monkeypatch.setattr(probe_mod, "build", lambda cfg, secret, fp: _slow_version(0.3)())
    with c:
        login(c)
        late = c.post("/admin/printers/test", data={**BAMBU, "access_code": "", "id": row["id"],
                                                    "csrf": csrf_of(c.get("/").text)}).json()
    assert late["warn"] and "The printer reports P2S, but it is registered as P1S." in late["text"]
    monkeypatch.setattr(probe_mod, "build", lambda cfg, secret, fp: _slow_version(None)())
    monkeypatch.setattr(probe_mod, "EXTRA_S", 0.2)
    monkeypatch.setattr(probe_mod.probe, "__kwdefaults__", {**probe_mod.probe.__kwdefaults__, "extra_s": 0.2})
    with c:
        login(c)
        none = c.post("/admin/printers/test", data={**BAMBU, "access_code": "", "id": row["id"],
                                                    "csrf": csrf_of(c.get("/").text)}).json()
    assert none == {"ok": True, "warn": False, "text": "The printer answers. The printer did not say which model it "
                                                       "is, so the model could not be checked"}


def test_the_extra_wait_never_passes_the_time_limit():
    loop = asyncio.new_event_loop()
    try:
        t0 = loop.time()
        res = loop.run_until_complete(probe_mod.probe(_slow_version(None)(), timeout_s=0.5, wait_for=("firmware",),
                                                      extra_s=5.0))
        assert res == {"ok": True, "values": {"state": "IDLE"}} and loop.time() - t0 < 1.0
        res = loop.run_until_complete(probe_mod.probe(_slow_version(None)(), timeout_s=5, extra_s=5.0))
        assert res["ok"]  # nothing to wait for: answers at the first state
    finally:
        loop.close()


# --- The app corrects the model by itself (operator 2026-12-19, "Automatisk") ------------------------------------
def _ready(manager, pid, state="IDLE"):
    snap = manager._snapshots[pid]
    snap.apply(StatusDelta(state=state), 0.0, datetime.now(timezone.utc))
    snap.set_connection(Connection.CONNECTED)


def _fix(c):
    return c.app.state.model_fix


def test_the_app_corrects_the_model_when_the_printer_is_idle(farm):
    svc, manager, c, row = farm
    pid = row["id"]
    _ready(manager, pid)
    _reports(manager, pid, "P2S")
    assert asyncio.run(_fix(c).round()) == [pid]
    assert svc.repo.get(pid)["model"] == "P2S" and manager.configs[pid].model == "P2S"  # a new adapter, as Save does
    audit = svc.repo.db.one("SELECT actor, detail FROM audit_log WHERE action = 'printer_model_corrected'")
    assert dict(audit) == {"actor": "system", "detail": "P1S -> P2S"}
    line = svc.repo.db.one("SELECT detail FROM event_log WHERE printer_id = ? AND code = 'model_corrected'", (pid,))
    assert Translator().text(Msg.parse(line["detail"]), "en") == "Model changed from P1S to P2S, as the printer reports"
    assert _fix(c).recent(pid) == ("P1S", "P2S")
    t = build_tile(manager.view(pid), Translator(), "en", model_changed=_fix(c).recent(pid))
    assert t["model_note"] == "Model changed from P1S to P2S, as the printer reports"
    assert t["notes"] == []  # not among the notes from the printer (review N3)
    wall = (ROOT / "app/web/static/js/wall.js").read_text()
    assert "if (p.model_note) cause += '<p class=\"small muted pd-model-note\">' + esc(p.model_note)" in wall
    assert not t["errors"] and "attn.model_mismatch" not in t["attention_keys"]  # a new connection: nothing to warn
    assert asyncio.run(_fix(c).round()) == []  # once


def test_not_while_printing_or_paused_then_at_the_first_safe_moment(farm):
    svc, manager, c, row = farm
    pid = row["id"]
    for busy in ("PRINTING", "PAUSED", "PREPARING"):
        _ready(manager, pid, busy)
        _reports(manager, pid, "P2S")
        assert asyncio.run(_fix(c).round()) == [] and svc.repo.get(pid)["model"] == "P1S"
        assert build_tile(manager.view(pid), Translator(), "en")["attention_keys"][-1] == "attn.model_mismatch"
    _ready(manager, pid, "FINISHED")
    assert asyncio.run(_fix(c).round()) == [pid] and svc.repo.get(pid)["model"] == "P2S"


def test_an_unknown_read_only_or_maintenance_printer_is_never_corrected(farm):
    svc, manager, c, row = farm
    pid = row["id"]
    _ready(manager, pid)
    for name in ("WTM", "Z9", None):  # what the codec would never pass on, and a name not in PROFILES
        manager._snapshots[pid].apply(StatusDelta(reported_model=name), 0.0, datetime.now(timezone.utc))
        assert _fix(c).wanted(pid) is None
    _reports(manager, pid, "H2D")  # a read-only model
    assert _fix(c).wanted(pid) is None
    _reports(manager, pid, "P2S")
    c.app.state.maintenance.set(pid, True, "ola")
    assert asyncio.run(_fix(c).round()) == [] and svc.repo.get(pid)["model"] == "P1S"
    c.app.state.maintenance.set(pid, False, "ola")
    manager._snapshots[pid].set_connection(Connection.DISCONNECTED)
    assert asyncio.run(_fix(c).round()) == []


def test_the_panel_line_survives_a_restart_for_a_day(farm):
    from app.domain.model_fix import ModelFix
    svc, manager, c, row = farm
    pid = row["id"]
    _ready(manager, pid)
    _reports(manager, pid, "P2S")
    asyncio.run(_fix(c).round())
    assert ModelFix(svc.repo.db, svc.repo, manager).recent(pid) == ("P1S", "P2S")
    import time as _t
    assert ModelFix(svc.repo.db, svc.repo, manager, clock=lambda: _t.time() + 25 * 3600).recent(pid) is None


class _Repo:
    """Only what ModelFix writes: the model, straight into the manager's config."""

    def __init__(self, manager):
        self.manager = manager

    def set_model(self, pid, model):
        import dataclasses
        self.manager.configs[pid] = dataclasses.replace(self.manager.configs[pid], model=model)


@pytest.mark.anyio
async def test_a_send_or_transfer_holds_it_back_a_queued_job_does_not_and_is_checked_again(clock, tmp_path):
    from app.domain import jobs as J
    from app.domain.model_fix import ModelFix
    from tests.fakes import files as ff
    from tests.test_jobs import Env

    async def keep(pid):  # the manager keeps the changed config; no new connection in this test
        return None

    async with Env(clock, tmp_path) as e:
        fix = ModelFix(e.db, _Repo(e.m), e.m, jobs=e.svc, apply=keep)
        e.m._snapshots["p1s"].apply(StatusDelta(reported_model="P2S"), clock(), clock.wall())
        assert fix.wanted("p1s") == "P2S" and fix.safe("p1s")
        # a send waiting for the printer
        fid = e.svc.archive.add(ff.bambu_3mf(e.tmp / "vedl.gcode.3mf"), "Lokk.gcode.3mf", "ola")
        rid = e.svc.requests.create(fid, user="ola", printer="p1s")
        assert not fix.safe("p1s") and await fix.round() == []
        e.svc.requests.cancel(rid, "ola")
        # a transfer under way
        jid = await e.uploaded_job("p1s")
        e.db.execute("UPDATE jobs SET state = 'UPLOADING' WHERE id = ?", (jid,))
        assert not fix.safe("p1s")
        e.db.execute("UPDATE jobs SET state = 'UPLOADED' WHERE id = ?", (jid,))
        # a job that only waits in the start queue, checked against P1S when it was made, does not (review N4)
        e.svc.queue(jid, "ola")
        assert e.svc.start_blockers(e.svc.get(jid)) == []
        assert fix.safe("p1s") and await fix.round() == ["p1s"]
        assert e.m.configs["p1s"].model == "P2S"
        # the same job is checked again at its start: the file is sliced for another model now
        assert "file.chk.model" in [m.key for m in e.svc.start_blockers(e.svc.get(jid))]
        assert e.state(jid) == J.UPLOADED
        # and it leaves the start queue at once, with the reason, instead of waiting out the send limit (operator
        # 2026-12-19, review N4)
        assert e.svc.scheduler.rules.send_expire_min  # a limit that has not passed
        await e.svc.schedule_tick()
        assert not e.svc.get(jid).get("queued_at")
        last = e.svc.events(jid)[-1]["detail"]
        assert '"job.ev.unqueued_model"' in last and 'file.chk.model' in last  # its own words (review N2)
        assert Translator().text(Msg.parse(last), "en") == ("Removed from the start queue: The file is sliced for "
                                                            "Bambu Lab P1S, the printer is P2S.")


@pytest.mark.anyio
async def test_a_start_pressed_during_the_change_waits_and_meets_the_new_model(clock, tmp_path):
    """Review L1 (2026-12-19): the change awaits the new connection, and a start in that time ran with the old model
    on the old adapter. Now the change holds the printer's job lock and the send lock, and no transfer begins."""
    from app.domain.jobs import JobError
    from app.domain.model_fix import ModelFix
    from tests.test_jobs import Env

    async with Env(clock, tmp_path) as e:
        jid = await e.uploaded_job("p1s")
        other = e.new_job("p1s")  # made for P1S before the change
        gate = asyncio.Event()
        seen = {}

        async def slow(pid):  # like upsert: the old connection takes its time to close
            seen["model_then"] = e.m.configs[pid].model
            with pytest.raises(JobError) as no:  # no transfer begins while the model changes, and it says why
                e.svc.begin_transfer(other, "ola")
            assert no.value.messages[0].key == "job.block.model_changing"
            await gate.wait()

        send = asyncio.Lock()
        fix = ModelFix(e.db, _Repo(e.m), e.m, jobs=e.svc, apply=slow, send_lock=lambda: send)
        e.m._snapshots["p1s"].apply(StatusDelta(reported_model="P2S"), clock(), clock.wall())
        change = asyncio.ensure_future(fix.round())
        await wait_until(lambda: "model_then" in seen)
        assert send.locked() and e.svc.printer_lock("p1s").locked()
        start = asyncio.ensure_future(e.svc.request_start(jid, "ola", plate_confirmed=True))
        await asyncio.sleep(0.05)
        assert not start.done()  # it waits for the change
        gate.set()
        assert await change == ["p1s"]
        with pytest.raises(JobError) as err:
            await start
        assert "file.chk.model" in [m.key for m in err.value.messages]  # checked against the new model
        assert seen["model_then"] == "P2S" and "p1s" not in e.svc.changing


def test_while_a_correction_waits_the_tile_and_the_edit_page_say_the_app_will_change_it(farm):
    """Review N1 and N2: the words follow what will happen. Where the app never corrects, they keep pointing to Edit."""
    svc, manager, c, row = farm
    pid = row["id"]
    _ready(manager, pid, "PRINTING")
    _reports(manager, pid, "P2S")
    fix = _fix(c)
    t = build_tile(manager.view(pid), Translator(), "en", model_auto=fix.wanted(pid) is not None)
    assert t["errors"][0]["text"] == ("Registered as P1S, but the printer reports P2S. "
                                      "The app changes it when the printer is free.")
    with c:
        login(c)
        page = c.get(f"/admin/printers/{pid}/edit").text
    assert "The app sets the model to P2S by itself when the printer is free." in page
    c.app.state.maintenance.set(pid, True, "ola")  # never corrected: the Edit wording
    assert fix.wanted(pid) is None
    t = build_tile(manager.view(pid), Translator(), "en", model_auto=fix.wanted(pid) is not None)
    assert t["errors"][0]["text"].endswith("Change the model under Edit.")
    with c:
        login(c)
        page = c.get(f"/admin/printers/{pid}/edit").text
    assert "by itself" not in page and "Use P2S" in page


def test_the_new_connection_is_no_offline_notification(farm):
    """Review L2: the new connection starts blank, which the notifications read as a printer going offline."""
    svc, manager, c, row = farm
    pid = row["id"]
    _ready(manager, pid)
    _reports(manager, pid, "P2S")
    c.app.state.notifier._prev[pid] = {"cls": "idle"}
    asyncio.run(_fix(c).round())
    assert pid not in c.app.state.notifier._prev


def test_safe_reads_the_snapshot_not_the_whole_view(farm, monkeypatch):
    """Review N5: safe() runs for every printer with a wrong model every round."""
    svc, manager, c, row = farm
    pid = row["id"]
    _ready(manager, pid)
    _reports(manager, pid, "P2S")
    monkeypatch.setattr(manager, "view", lambda *_: (_ for _ in ()).throw(AssertionError("built a view")))
    assert _fix(c).safe(pid)


def test_a_failing_change_puts_the_model_back_and_logs_nothing(farm):
    """Review N1 (05f75a35): the log said "changed" every 5 s while the old connection went on."""
    svc, manager, c, row = farm
    pid = row["id"]
    _ready(manager, pid)
    _reports(manager, pid, "P2S")
    fix = _fix(c)

    async def broken(_pid):
        raise RuntimeError("no new connection")

    fix.apply = broken
    for _ in range(2):
        assert asyncio.run(fix.round()) == []
    assert svc.repo.get(pid)["model"] == "P1S" and manager.configs[pid].model == "P1S"
    assert svc.repo.db.one("SELECT 1 FROM audit_log WHERE action = 'printer_model_corrected'") is None
    assert svc.repo.db.one("SELECT 1 FROM event_log WHERE code = 'model_corrected'") is None
    assert fix.recent(pid) is None


@pytest.mark.anyio
async def test_a_multi_start_during_the_change_transfers_afterwards_without_queueing(clock, tmp_path):
    """Review N3: the job waited as VALIDATED for ever. It is transferred when the change is done, and not queued,
    since queueing would confirm the plate before the operator does."""
    from app.domain import jobs as J
    from tests.fakes import files as ff
    from tests.test_jobs import Env

    async with Env(clock, tmp_path) as e:
        fid = e.svc.archive.add(ff.bambu_3mf(e.tmp / "multi.gcode.3mf"), "Lokk.gcode.3mf", "ola")
        e.svc.changing.add("p1s")
        _, (jid,), _ = e.svc.create_operation(fid, ["p1s"], "ola")
        assert e.state(jid) == J.VALIDATED
        assert any("job.block.model_changing" in (x["detail"] or "") for x in e.svc.events(jid))
        await e.svc.schedule_tick()
        assert e.state(jid) == J.VALIDATED  # still changing
        e.svc.changing.discard("p1s")
        await e.svc.schedule_tick()
        await wait_until(lambda: e.state(jid) == J.UPLOADED, msg="transferred")
        assert not e.svc.get(jid).get("queued_at")


def _p2s(e):
    import dataclasses
    e.m.configs["p1s"] = dataclasses.replace(e.m.configs["p1s"], model="P2S")


@pytest.mark.anyio
async def test_a_queued_file_for_another_model_is_dropped_before_it_is_copied(clock, tmp_path):
    """Review N1 (2026-12-19): the queue copied the file to the printer first and dropped the job after."""
    from app.domain import jobs as J
    from tests.test_jobs import Env

    async with Env(clock, tmp_path) as e:
        jid = e.new_job("p1s")  # VALIDATED for P1S, not transferred
        e.svc.queue(jid, "ola")
        _p2s(e)
        await e.svc.schedule_tick()
        assert e.state(jid) == J.VALIDATED and not e.svc.get(jid).get("queued_at")
        assert not any('"job.ev.uploading"' in (x["detail"] or "") for x in e.svc.events(jid))
        assert '"job.ev.unqueued_model"' in e.svc.events(jid)[-1]["detail"]


@pytest.mark.anyio
async def test_a_multi_start_transfer_after_the_change_skips_a_file_for_another_model(clock, tmp_path):
    from app.domain import jobs as J
    from tests.fakes import files as ff
    from tests.test_jobs import Env

    async with Env(clock, tmp_path) as e:
        fid = e.svc.archive.add(ff.bambu_3mf(e.tmp / "multi.gcode.3mf"), "Lokk.gcode.3mf", "ola")
        e.svc.changing.add("p1s")
        _, (jid,), _ = e.svc.create_operation(fid, ["p1s"], "ola")
        _p2s(e)
        e.svc.changing.discard("p1s")
        await e.svc.schedule_tick()
        assert e.state(jid) == J.VALIDATED and jid not in e.svc._transfer_later
        assert "file.chk.model" in e.svc.events(jid)[-1]["detail"]
        assert not any('"job.ev.uploading"' in (x["detail"] or "") for x in e.svc.events(jid))


@pytest.mark.anyio
async def test_a_transfer_that_met_a_change_is_remembered_after_a_restart(clock, tmp_path):
    """Review N3: the list was in memory only, so after a restart the job waited as VALIDATED for ever."""
    from app.domain.jobs import JobService, JobServiceConfig
    from tests.fakes import files as ff
    from tests.test_jobs import Env

    async with Env(clock, tmp_path) as e:
        fid = e.svc.archive.add(ff.bambu_3mf(e.tmp / "multi.gcode.3mf"), "Lokk.gcode.3mf", "ola")
        e.svc.changing.add("p1s")
        _, (jid,), _ = e.svc.create_operation(fid, ["p1s"], "ola")
        again = JobService(e.db, e.m, JobServiceConfig(files_dir=tmp_path / "files"))
        await again.start()
        try:
            assert again._transfer_later == {jid: "ola"}
        finally:
            await again.stop()
