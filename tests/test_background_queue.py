"""The background queue (docs/features/queue-and-start.md): distribution, retries, holds and that no job disappears."""
from __future__ import annotations

import dataclasses

import pytest

from app.db import Database
from app.domain import jobs as J
from app.domain import requests as R
from app.domain.jobs import JobService, JobServiceConfig
from app.domain.status import PrintState
from tests.conftest import P1S, make_manager, wait_until
from tests.fakes import files

pytestmark = pytest.mark.anyio

IDLE = {"state": PrintState.IDLE, "nozzle_diameter": 0.6, "errors": [], "job_name": None}


class Farm:
    """Three P1S in one rack, in places 3, 1 and 2 (the distributor must take place 1 first)."""

    def __init__(self, clock, tmp_path):
        cfgs = [dataclasses.replace(P1S, id=f"p{n}", name=f"P1S {n}", feeder="ams:0", position=n) for n in (3, 1, 2)]
        self.clock, self.tmp = clock, tmp_path
        self.m, self.f = make_manager(clock, cfgs)
        for c in cfgs:
            self.f.controls[c.id].set_initial(**IDLE)
        self.db = Database(str(tmp_path / "db.sqlite3"))
        self.svc = JobService(self.db, self.m, JobServiceConfig(files_dir=tmp_path / "files", reconcile_interval_s=0.01,
                                                                not_started_window_s=120.0, not_started_min_reads=3))
        self.svc.scheduler.rules.wait_after_min = 0
        self.svc.scheduler.rules.batch_on = False

    async def __aenter__(self):
        await self.m.start()
        await self.svc.start()
        await wait_until(lambda: all(self.m.view(p)["fields"]["state"]["known"] for p in ("p1", "p2", "p3")))
        return self

    async def __aexit__(self, *exc):
        await self.svc.stop()
        await self.m.stop()

    def file(self):
        src = files.bambu_3mf(self.tmp / f"in{len(self.svc.archive.files(None))}.gcode.3mf")
        return self.svc.archive.add(src, "Lokk.gcode.3mf", "ola")

    def jobs(self):
        return [j for j in self.svc.list() if j.get("request_id")]


async def test_send_picks_the_first_free_printer_and_ends_when_started(clock, tmp_path):
    """K2–K4 (docs/features/queue-and-start.md): "any idle" chooses now, in rack and place order. The send is finished
        when the job has started, and how the print goes afterwards gives no new send.
    """
    async with Farm(clock, tmp_path) as e:
        f = e.svc.archive.get(e.file())
        assert e.svc.requests.pick_free(f, model="P1S") == "p1"
        [rid] = e.svc.requests.send(f["id"], ["p1"], user="ola")
        await wait_until(lambda: e.jobs() and e.jobs()[0]["state"] == J.START_OBSERVED, msg="startet")
        assert e.svc.requests.pick_free(f, model="P1S") == "p2"
        r = e.svc.requests.get(rid)
        assert (r["done"], r["owed"]) == (1, 0) and rid not in [x["id"] for x in e.svc.requests.open()]
        e.f.controls["p1"].push(state=PrintState.FAILED, job_name=e.m.view("p1")["fields"]["job_name"]["value"])
        await wait_until(lambda: e.svc.get(e.jobs()[0]["id"])["outcome"] == "FAILED", msg="feilet")
        e.svc.requests.tick()
        assert len(e.jobs()) == 1  # no new job after a failed print
        with pytest.raises(R.RequestError):
            e.svc.requests.create(f["id"], user="ola", copies=2, printer="p2")  # K4: ett eksemplar
        with pytest.raises(R.RequestError):
            e.svc.requests.create(f["id"], user="ola", model="P1S")  # K4: no queues per model


async def test_failed_transfers_hold_and_a_new_send_releases(clock, tmp_path, monkeypatch):
    """A failed transfer is retried, then the printer is held. A new send releases it and replaces the old one
    (K5).
    """
    monkeypatch.setattr(R, "BACKOFF_MIN", (0.0, 0.0, 0.0))
    async with Farm(clock, tmp_path) as e:
        e.f.controls["p1"].upload_mode = "partial"
        fid = e.file()
        [rid] = e.svc.requests.send(fid, ["p1"], user="ola")
        await wait_until(lambda: e.svc.requests.printer_status.get("p1") is not None
                         and e.svc.requests.printer_status["p1"].message.key == "hold.transfer_failed", msg="hold")
        assert len([j for j in e.jobs() if j["printer_id"] == "p1"]) == 3
        assert e.svc.requests.get(rid)["owed"] == 1 and e.svc.requests.wall_hold("p1").key == "hold.transfer_failed"
        f = e.svc.archive.get(fid)
        assert [m.key for m in e.svc.requests.warnings("p1", f)] == ["send.warn.waiting"]
        e.f.controls["p1"].upload_mode = "ok"
        [rid2] = e.svc.requests.send(fid, ["p1"], user="kari")
        assert e.svc.requests.get(rid)["cancelled_at"] and e.svc.requests._own_hold("p1") is None
        await wait_until(lambda: any(j["request_id"] == rid2 and j["state"] == J.START_OBSERVED for j in e.jobs()),
                         msg="startet etter ny sending")


async def test_printer_that_starts_something_else_stops_the_send(clock, tmp_path):
    """K3: if the printer starts something else before the send has started, the send is stopped with a hold
    (Attention).
    """
    async with Farm(clock, tmp_path) as e:
        e.f.controls["p1"].upload_mode = "partial"
        fid = e.file()
        [rid] = e.svc.requests.send(fid, ["p1"], user="ola")
        e.f.controls["p1"].push(state=PrintState.PRINTING, job_name="fra_skjermen")
        await wait_until(lambda: e.m.view("p1")["fields"]["state"]["value"] == "PRINTING")
        e.svc.requests.tick()
        assert e.svc.requests._own_hold("p1").key == "hold.started_other"
        e.f.controls["p1"].push(**IDLE)
        await wait_until(lambda: e.m.view("p1")["fields"]["state"]["value"] == "IDLE")
        e.svc.requests.tick()
        assert e.svc.requests.wall_hold("p1").key == "hold.started_other"  # stays until someone sends again or cancels
        assert e.svc.requests.get(rid)["owed"] == 1


def test_waiting_sends_are_cancelled_once_at_upgrade(tmp_path):
    """K6: at the upgrade, sends that are not under way are cancelled, once. Old queues do not become new sends.
    """
    from tests.conftest import FakeClock
    db = Database(str(tmp_path / "db.sqlite3"))
    m, f = make_manager(FakeClock(), [dataclasses.replace(P1S, feeder="ams:0")])
    svc = JobService(db, m, JobServiceConfig(files_dir=tmp_path / "files"))
    fid = svc.archive.add(files.bambu_3mf(tmp_path / "x.gcode.3mf"), "Lokk.gcode.3mf", "ola")
    db.execute("DELETE FROM settings WHERE key = 'migr.ko_2026_11_28'")
    db.execute("INSERT INTO print_requests (file_id, kind, printers, racks, copies, sort, source, created_by, created_at) "
               "VALUES (?, 'any', '[]', '[]', 4, 1, 'archive', 'ola', 'x')", (fid,))
    db.execute("INSERT INTO print_queues (name, scope_type, scope_value, created_by, created_at, updated_at) "
               "VALUES ('Lokk', 'model', 'P1S', 'ola', 'x', 'x')")
    db.execute("INSERT INTO queue_items (queue_id, file_id, copies, sort, created_by, created_at) VALUES (1, ?, 4, 1, 'ola', 'x')",
               (fid,))
    rid = svc.requests.create(fid, user="ola", printer="p1s")  # transferred, but waiting for an old plate confirmation
    jid = svc.create_from_file("p1s", fid, "ola")
    db.execute("UPDATE jobs SET request_id = ?, state = 'UPLOADED' WHERE id = ?", (rid, jid))
    db.execute("DELETE FROM settings WHERE key = 'migr.ko_2026_11_28'")
    svc2 = JobService(db, m, JobServiceConfig(files_dir=tmp_path / "files"))
    assert svc2.requests.open() == [] and svc2.get(jid)["state"] == J.CANCELLED
    assert db.one("SELECT cancelled_by FROM print_requests WHERE id = 1")["cancelled_by"] == "system"
    assert db.one("SELECT removed_at FROM queue_items WHERE id = 1")["removed_at"]


async def test_lost_contact_after_queueing_returns_the_copy_and_holds(clock, tmp_path):
    async with Farm(clock, tmp_path) as e:
        e.svc.scheduler.rules.batch_on = True
        e.svc.scheduler.rules.batch_n = 1
        e.svc.scheduler.rules.batch_gap_min = 60
        e.svc.scheduler.record("annen")  # the start rules are waiting: the job stays in the start queue
        for p in ("p2", "p3"):
            e.f.controls[p].push(state=PrintState.PRINTING, job_name="annet")
        await wait_until(lambda: e.m.view("p3")["fields"]["state"]["value"] == "PRINTING")
        rid = e.svc.requests.create(e.file(), user="ola", copies=1, printer="p1")
        await wait_until(lambda: e.jobs() and e.jobs()[0]["state"] == J.UPLOADED and e.jobs()[0]["queued_at"])
        session = e.m.snapshot("p1").session
        e.f.controls["p1"].drop(reachable=True)
        await wait_until(lambda: e.m.snapshot("p1").session > session, msg="ny økt")
        # K3 (docs/features/queue-and-start.md): a short loss of contact does not stop the send. It stays in the queue until the
        # printer starts something else.
        e.svc.requests.tick()
        await e.svc.schedule_tick()
        assert e.jobs()[0]["queued_at"] and e.svc.requests.get(rid)["owed"] == 0
        assert e.svc.requests._own_hold("p1") is None
        # The printer has got another job name while the contact was gone: it has started something else.
        session = e.m.snapshot("p1").session
        e.f.controls["p1"].set_initial(state=PrintState.FINISHED, job_name="noe_fra_skjermen", nozzle_diameter=0.6,
                                       errors=[])
        e.f.controls["p1"].drop(reachable=True)
        await wait_until(lambda: e.m.snapshot("p1").session > session, msg="ny økt igjen")
        await wait_until(lambda: e.jobs()[0]["state"] == J.CANCELLED, msg="gitt tilbake")
        assert e.jobs()[0]["return_reason"] == "lost_contact"
        assert e.svc.requests._own_hold("p1").key == "hold.lost_contact"
        assert e.f.controls["p1"].start_requests == []


async def test_multi_start_uses_the_chosen_printers_per_round_and_gap(clock, tmp_path):
    """Multi-start (operator 2026-11-25): the number per round and minutes between the rounds are chosen on the
    plate confirmation
        and replace the batch rule, also when it is turned off.
    """
    async with Farm(clock, tmp_path) as e:
        op, jids, _ = e.svc.create_operation(e.file(), ["p1", "p2", "p3"], "ola")
        await wait_until(lambda: all(e.svc.get(j)["state"] == J.UPLOADED for j in jids), msg="overført")
        assert e.svc.confirm_operation(op, "ola", batch=(2, 10)) == 3
        assert (e.svc.operation(op)["batch_n"], e.svc.operation(op)["batch_gap_min"]) == (2, 10.0)
        await wait_until(lambda: sum(e.svc.get(j)["state"] == J.START_OBSERVED for j in jids) == 2, msg="første runde")
        last = [j for j in jids if e.svc.get(j)["queued_at"]]
        assert len(last) == 1 and 500 < e.svc.queue_plan()[last[0]]["eta_s"] <= 600  # ten minutes after round one
        clock.advance(601)
        pid = e.svc.get(last[0])["printer_id"]
        e.f.controls[pid].push(**IDLE)  # fresh status after the clock moved
        await wait_until(lambda: e.svc.get(last[0])["state"] == J.START_OBSERVED, msg="andre runde")


async def test_restart_does_not_take_old_finished_as_new_start(clock, tmp_path):
    """Finding 4: after a restart the printer is FINISHED with the name of the previous copy of the same file. A
    start that
        was sent (START_ACKED) must not be counted as an observed start on that basis.
    """
    async with Farm(clock, tmp_path) as e:
        fid = e.file()
        jid = e.svc.create_from_file("p1", fid, "ola")
        job = e.svc.get(jid)
        e.svc.db.execute("UPDATE jobs SET state = ? WHERE id = ?", (J.START_ACKED, jid))
        e.f.controls["p1"].push(state=PrintState.FINISHED, job_name=job["remote_name"])
        await wait_until(lambda: e.m.view("p1")["fields"]["state"]["value"] == "FINISHED")
        await e.svc.stop()
        await e.svc.start()  # like a restart of the app
        e.f.controls["p1"].push(state=PrintState.FINISHED, job_name=job["remote_name"])
        e.svc.reconcile()
        e.svc.reconcile()
        assert e.svc.get(jid)["state"] == J.START_ACKED  # not observed on an old name


async def test_followed_job_ends_unknown_when_printer_is_idle_after_restart(clock, tmp_path):
    """Findings 5 and 7: a followed job does not stay "under way" when the printer is idle after a restart."""
    async with Farm(clock, tmp_path) as e:
        jid = e.svc.create_from_file("p1", e.file(), "ola")
        e.svc.db.execute("UPDATE jobs SET state = ?, updated_at = ? WHERE id = ?",
                         (J.START_OBSERVED, J.now_iso(), jid))
        await e.svc.stop()
        await e.svc.start()
        assert jid in e.svc._follow
        e.f.controls["p1"].push(state=PrintState.IDLE, job_name=None)
        await wait_until(lambda: e.svc.get(jid)["outcome"] == "UNKNOWN", msg="avsluttet som ukjent")
        assert e.svc.hold_reason("p1").key == "hold.outcome_unknown"  # the operator must look at the printer


async def test_followed_job_older_than_three_days_ends_unknown(clock, tmp_path):
    """Funn 17."""
    async with Farm(clock, tmp_path) as e:
        jid = e.svc.create_from_file("p1", e.file(), "ola")
        e.svc.db.execute("UPDATE jobs SET state = ?, updated_at = ? WHERE id = ?",
                         (J.START_OBSERVED, "2020-01-01T00:00:00+00:00", jid))
        await e.svc.stop()
        await e.svc.start()
        assert jid not in e.svc._follow and e.svc.get(jid)["outcome"] == "UNKNOWN"


async def test_activity_tells_what_happens_and_groups_a_batch(clock, tmp_path, monkeypatch):
    """Messages about the background (operator 2026-11-28): start sent and started per printer, one batch for a
    send
        to several printers, and "needs you" when a send stops.
    """
    async with Farm(clock, tmp_path) as e:
        fid = e.file()
        ids = e.svc.requests.send(fid, ["p1", "p2"], user="ola")
        await wait_until(lambda: sum(j["state"] == J.START_OBSERVED for j in e.jobs()) == 2, msg="startet")
        act = e.svc.activity
        [b] = act.batches()
        assert b["requests"] == ids and b["file"] == "Lokk.gcode.3mf" and b["last"].key == "activity.started"
        evs = act.since(0)
        assert [x["kind"] for x in evs].count("activity.started") == 2
        assert all(x["batch"] == b["id"] for x in evs if x["kind"].startswith("activity.start"))
        seq = act.seq
        e.f.controls["p3"].upload_mode = "partial"
        e.svc.requests.send(fid, ["p3"], user="ola")
        e.f.controls["p3"].push(state=PrintState.PRINTING, job_name="fra_skjermen")
        await wait_until(lambda: any(x["kind"] == "activity.stopped" for x in act.since(seq)), msg="stoppet")
        stop = next(x for x in act.since(seq) if x["kind"] == "activity.stopped")
        assert stop["level"] == "need" and stop["batch"] is None and stop["printer"] == "p3"
        assert len(act.batches()) == 1  # one printer is not a batch


async def test_alternatives_give_each_printer_the_file_that_fits_and_material_override(clock, tmp_path):
    """The print dialog (docs/features/queue-and-start.md): of several files the printer gets the one that fits the model and
    nozzle. A chosen
        material is stored on the job and used when the slots are matched. Versions are grouped and ungrouped.
    """
    async with Farm(clock, tmp_path) as e:
        wrong = e.svc.archive.add(files.bambu_3mf(tmp_path / "w.gcode.3mf", nozzle="0.4"), "Lokk 0.4.gcode.3mf", "ola")
        right = e.file()
        fw, fr = e.svc.archive.get(wrong), e.svc.archive.get(right)
        assert e.svc.requests.best_file("p1", [fw, fr])["id"] == right
        assert e.svc.requests.best_file("p1", [fw])["id"] == wrong  # only the nozzle differs: "Send anyway"
        [rid] = e.svc.requests.send(wrong, ["p1"], user="ola", per_printer={"p1": right}, material="petg")
        await wait_until(lambda: e.jobs() and e.jobs()[0]["state"] == J.START_OBSERVED, msg="startet")
        job = e.jobs()[0]
        assert job["file_id"] == right and job["material_override"] == "PETG"
        assert e.svc.requests.get(rid)["material"] == "PETG"
        assert e.svc.archive.group([wrong, right], "ola") == 2
        assert [v["id"] for v in e.svc.archive.versions(right)] == [wrong, right]
        assert e.svc.archive.get(right)["group_id"] == wrong
        e.svc.archive.ungroup([right], "ola")
        assert e.svc.archive.get(wrong)["group_id"] is None  # one left: the group is dissolved


def test_one_send_that_raises_does_not_stop_the_other_printers(monkeypatch):
    """Review 2026-12-07: an error while handling one printer's send (a bad profile, for example) used to leave
    the whole round, so no printer got its send and queued starts stopped.
    """
    from app.domain.requests import PrintRequests
    calls = []

    class Fake(PrintRequests):
        def __init__(self):  # only what tick() itself touches
            self._tick_errors = {}
            self.printer_status = {}
            self.request_status = {}

        def _returns(self): pass
        def _expire_unsent(self): pass
        def open(self): return [{"id": 1, "owed": 1, "live": 0, "kind": "printer"}]
        def candidates(self, r): return ["bad", "good"]
        def _printer_order(self, pids): return sorted(pids)

        def _tick_printer(self, pid, reqs, cands, owed, statuses):
            calls.append(pid)
            if pid == "bad":
                raise ValueError("broken profile")
            return 1

        def _finish_tick(self, *a): calls.append("finish")

    assert Fake().tick() == 1
    assert calls == ["bad", "good", "finish"]
