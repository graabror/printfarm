"""Proposals from the Bambuddy/PCL study (2026-11-24): R2 Wi-Fi and layer, R4 transfer limit, R5 retries, R6
print again.
"""
from __future__ import annotations

import asyncio
import dataclasses
import re
from types import SimpleNamespace

import pytest

from app.adapters.base import AuthenticationError, UploadFailed
from app.adapters.bambu import adapter as bambu_adapter
from app.adapters.bambu.adapter import BambuLanAdapter
from app.adapters.bambu.codec import BambuStatusParser
from app.domain.jobs import JobService
from app.i18n import Msg
from app.web.tiles import wifi_quality
from tests.conftest import P1S, csrf_of, login
from tests.test_web_jobs import upload, web  # noqa: F401  (fixture)


def test_codec_reads_wifi_and_layers():
    d = BambuStatusParser("P1S").parse({"print": {"command": "push_status", "wifi_signal": "-62dBm",
                                                  "layer_num": 181, "total_layer_num": 268}})
    assert d.values["wifi_dbm"] == -62 and d.values["layer"] == 181 and d.values["layer_total"] == 268
    assert BambuStatusParser("P1S").parse({"print": {"wifi_signal": ""}}).values["wifi_dbm"] is None
    assert (wifi_quality(-55), wifi_quality(-65), wifi_quality(-75)) == ("strong", "ok", "weak")


class _Store:
    def get(self):
        return None

    def set(self, fp):
        pass


def _bambu():
    cfg = dataclasses.replace(P1S, transport="bambu_lan", host="192.0.2.10", serial="01P00TEST")
    a = BambuLanAdapter(cfg, "12345678", _Store())
    a.upload_retry_delay_s = 0
    return a


@pytest.mark.anyio
async def test_upload_retries_broken_transfers_but_not_auth(monkeypatch):
    calls = []

    def flaky(*a, **k):
        calls.append(1)
        if len(calls) < 3:
            raise UploadFailed(Msg("upload.err.broken", error="TimeoutError"))
        return 1234, False

    monkeypatch.setattr(bambu_adapter.ftps, "upload", flaky)
    r = await _bambu().upload("/tmp/x.gcode.3mf", "x.gcode.3mf")
    assert r.size == 1234 and len(calls) == 3  # two retries

    calls.clear()

    def always(*a, **k):
        calls.append(1)
        raise UploadFailed(Msg("upload.err.broken", error="x"))

    monkeypatch.setattr(bambu_adapter.ftps, "upload", always)
    with pytest.raises(UploadFailed):
        await _bambu().upload("/tmp/x.gcode.3mf", "x.gcode.3mf")
    assert len(calls) == 3

    calls.clear()

    def denied(*a, **k):
        calls.append(1)
        raise UploadFailed(Msg("upload.err.auth"))

    monkeypatch.setattr(bambu_adapter.ftps, "upload", denied)
    with pytest.raises(UploadFailed):
        await _bambu().upload("/tmp/x.gcode.3mf", "x.gcode.3mf")
    assert len(calls) == 1  # login is not retried


@pytest.mark.anyio
async def test_upload_limit_follows_current_rule():
    js = JobService.__new__(JobService)
    js._uploads_active, js._upload_cond = 0, None
    js.scheduler = SimpleNamespace(rules=SimpleNamespace(max_uploads=1))
    peak, active = [0], [0]

    async def one():
        async with js._upload_slot():
            active[0] += 1
            peak[0] = max(peak[0], active[0])
            await asyncio.sleep(0.01)
            active[0] -= 1

    await asyncio.gather(*(one() for _ in range(4)))
    assert peak[0] == 1
    js.scheduler.rules.max_uploads = 3  # a changed limit works without a restart
    peak[0] = 0
    await asyncio.gather(*(one() for _ in range(6)))
    assert peak[0] == 3


def test_print_again_makes_new_job_from_same_file(web):
    svc, factory, jobs, c, tmp = web
    with c:
        login(c, "ola", "operatør-passord-1")
        c.get("/lang/uk")
        r = upload(c, tmp)
        job_id = int(r.headers["location"].rsplit("/", 1)[1])
        page = c.get(f"/jobs/{job_id}").text
        assert "Друкувати знову" not in page  # not finished yet
        r = c.post(f"/jobs/{job_id}/again", data={"csrf": csrf_of(page)}, follow_redirects=False)
        assert r.headers["location"] == f"/jobs/{job_id}"
        assert "Завдання ще не завершено." in c.get(f"/jobs/{job_id}").text
        svc.db.execute("UPDATE jobs SET outcome = 'FINISHED' WHERE id = ?", (job_id,))
        page = c.get(f"/jobs/{job_id}").text
        assert "Друкувати знову" in page
        r = c.post(f"/jobs/{job_id}/again", data={"csrf": csrf_of(page)}, follow_redirects=False)
        # The background queue: "Print again" becomes a request with the same file and printer
        # (docs/features/queue-and-start.md).
        assert r.headers["location"] == "/jobs?tab=waiting"
        old = jobs.get(job_id)
        req = jobs.requests.get(max(x["id"] for x in svc.db.all("SELECT id FROM print_requests")))
        assert req["file_id"] == old["file_id"] and req["printers"] == [old["printer_id"]] and req["copies"] == 1
