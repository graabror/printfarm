"""A send that waits too long for its printer is cancelled, and removing a waiting send needs operator access
(docs/features/queue-and-start.md, operator 2026-12-07).
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from app.domain import jobs as J
from app.domain.scheduler import StartRules
from tests.conftest import VIEWER_PW, csrf_of, login, wait_until
from tests.test_background_queue import Farm
from tests.test_web_jobs import web  # noqa: F401  (fixture)

anyio = pytest.mark.anyio


def _aged(e, jid, minutes):
    """As if the job had been in the start queue for ``minutes``."""
    then = (datetime.now(timezone.utc) - timedelta(minutes=minutes)).isoformat()
    e.db.execute("UPDATE jobs SET queued_at = ? WHERE id = ?", (then, jid))


async def _waiting_send(e, *, lost_contact):
    """One send to p1 that stays in the start queue: held by the start rules, and with the contact gone or not."""
    e.svc.scheduler.rules = StartRules(batch_on=True, batch_n=1, batch_gap_min=240)
    e.svc.scheduler.record("another")
    rid = e.svc.requests.create(e.file(), user="ola", copies=1, printer="p1")
    await wait_until(lambda: e.jobs() and e.jobs()[0]["state"] == J.UPLOADED and e.jobs()[0]["queued_at"])
    if lost_contact:
        e.f.controls["p1"].drop(reachable=False)
        await wait_until(lambda: e.m.view("p1")["connection"] != "CONNECTED", msg="contact gone")
    return rid, e.jobs()[0]["id"]


@anyio
async def test_a_send_waiting_for_its_printer_ends_after_the_limit_and_is_not_sent_again(clock, tmp_path):
    async with Farm(clock, tmp_path) as e:
        rid, jid = await _waiting_send(e, lost_contact=True)
        _aged(e, jid, 59)
        await e.svc.schedule_tick()
        assert e.svc.get(jid)["queued_at"]  # under the limit: still waiting
        _aged(e, jid, 61)
        await e.svc.schedule_tick()
        e.svc.requests.tick()
        job = e.svc.get(jid)
        assert (job["state"], job["return_reason"], job["queued_at"]) == (J.CANCELLED, "expired", None)
        assert e.svc.requests.get(rid)["cancelled_at"] and e.svc.requests.open() == []
        assert '"job.ev.unqueued_expired"' in "".join(ev["detail"] or "" for ev in e.svc.events(jid))
        e.svc.requests.tick()
        assert len(e.jobs()) == 1 and e.f.controls["p1"].start_requests == []  # no new job, and nothing started
        assert e.svc.archive.get(job["file_id"])  # the file is still there to send again


@anyio
async def test_waiting_for_the_start_rules_has_no_limit_and_zero_means_never(clock, tmp_path):
    async with Farm(clock, tmp_path) as e:
        _, jid = await _waiting_send(e, lost_contact=False)
        _aged(e, jid, 600)
        await e.svc.schedule_tick()
        assert e.svc.get(jid)["queued_at"]  # the start rules hold it: planned, so it stays
        # The limit is set before the contact goes: the service's own round may run while we wait for the
        # printer to be seen as gone, and with the default limit it would end the job there.
        e.svc.scheduler.rules.send_expire_min = 0
        e.f.controls["p1"].drop(reachable=False)
        await wait_until(lambda: e.m.view("p1")["connection"] != "CONNECTED", msg="contact gone")
        await e.svc.schedule_tick()
        assert e.svc.get(jid)["queued_at"]  # 0: never


def test_the_limit_is_one_hour_by_default_and_survives_being_stored():
    assert StartRules().send_expire_min == 60
    assert StartRules.from_dict({}).send_expire_min == 60  # rules stored before the setting existed
    assert StartRules.from_dict(StartRules(send_expire_min=0).to_dict()).send_expire_min == 0


def test_removing_a_waiting_send_needs_operator_access(web):  # noqa: F811
    svc, factory, jobs, c, tmp = web
    from tests.fakes import files
    with c:
        fid = jobs.archive.add(files.bgcode(tmp / "in.bgcode"), "brikke.bgcode", "ola")
        rid = jobs.requests.create(fid, user="ola", printer="core")
        login(c, "leser", VIEWER_PW)
        page = c.get("/jobs?tab=waiting").text
        assert f"/requests/{rid}/cancel" not in page  # no button for a viewer
        token = csrf_of(c.get("/settings").text)
        assert c.post(f"/requests/{rid}/cancel", data={"csrf": token}, follow_redirects=False).status_code == 403
        assert c.post(f"/api/requests/{rid}/cancel", headers={"x-csrf-token": token}).status_code == 403
        assert not jobs.requests.get(rid)["cancelled_at"]
        c.cookies.clear()
        login(c, "ola", "operatør-passord-1")
        token = csrf_of(c.get("/jobs?tab=waiting").text)
        assert c.post(f"/api/requests/{rid}/cancel", headers={"x-csrf-token": token}).json()["ok"] is True
        assert jobs.requests.get(rid)["cancelled_at"]
