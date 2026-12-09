"""K1 (operator 2026-11-24): the image of the file for prints started outside the app, fetched from the printer.
Bambu: the plate image from the 3mf file over FTPS, only the parts needed. Prusa: ``file.refs.thumbnail``.
"""
from __future__ import annotations

import io
import os
import time
import zipfile

import pytest

from app.adapters.bambu import ftps as bftps
from app.adapters.bambu.codec import BambuStatusParser
from app.adapters.prusalink.adapter import PrusaLinkAdapter
from app.adapters.base import PrinterConfig
from app.adapters.sim.printers import sim_png
from app.domain.status import PrintState
from app.thumbs import JobThumbs
from tests.conftest import make_manager, wait_until
from tests.fakes.bambu import FakeBambuFtps, FakeBambuPrinter
from tests.fakes.prusalink import FakePrusaLink, fixture
from tests.test_bambu_adapter import MemFP, manager_for

pytestmark = pytest.mark.anyio


def _3mf(pngs: dict, gcode_bytes: int = 0) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("Metadata/slice_info.config", "<config/>")
        if gcode_bytes:  # large, incompressible G-code in front of the images, as in real files
            z.writestr(zipfile.ZipInfo("Metadata/plate_1.gcode"), os.urandom(gcode_bytes))
        for name, data in pngs.items():
            z.writestr(name, data)
    return buf.getvalue()


# --- Bambu --------------------------------------------------------------------------------------
def test_codec_reads_file_and_plate():
    p = BambuStatusParser()
    d = p.parse({"print": {"gcode_file": "Boks.gcode.3mf", "plate_idx": 2, "subtask_name": "Boks"}}).values
    assert d["job_file"] == "Boks.gcode.3mf" and d["plate"] == 2 and d["job_name"] == "Boks"
    assert BambuStatusParser().parse({"print": {"plate_idx": 0}}).values["plate"] is None  # 0 = ukjent


def test_candidates_try_cache_root_and_model():
    c = bftps.thumb_candidates("Boks.gcode.3mf", "Boks")
    assert c[:3] == ["/cache/Boks.gcode.3mf", "/Boks.gcode.3mf", "/model/Boks.gcode.3mf"]
    assert bftps.thumb_candidates("/sdcard/x.gcode.3mf", None)[0] == "/sdcard/x.gcode.3mf"
    assert bftps.thumb_candidates("/data/Metadata/plate_1.gcode", "Lokk")[0] == "/cache/Lokk.gcode.3mf"


@pytest.fixture
async def rig(tmp_path, clock):
    printer = FakeBambuPrinter(tmp_path)
    await printer.start()
    ftps = FakeBambuFtps(printer._ctx, printer.access_code)
    await ftps.start()
    fp = MemFP()
    m = manager_for(printer, clock, fp, keepalive=5)
    m.adapters["p1s"].ftps_port = ftps.port
    await m.start()
    await wait_until(lambda: m.view("p1s")["connection"] == "CONNECTED" and fp.value is not None)
    yield printer, ftps, m
    await m.stop()
    await ftps.stop()
    await printer.stop()


async def test_bambu_reads_only_the_parts_it_needs(rig):
    printer, ftps, m = rig
    p1, p2 = sim_png("plate1"), sim_png("plate2")
    data = _3mf({"Metadata/plate_1.png": p1, "Metadata/plate_2.png": p2}, gcode_bytes=3 * 1024 * 1024)
    ftps.files["/cache/Boks.gcode.3mf"] = data
    got = await m.adapters["p1s"].job_thumbnail("Boks.gcode.3mf", "Boks", 2)
    assert got == p2
    assert ftps.retr and all(name == "/cache/Boks.gcode.3mf" for name, _ in ftps.retr)
    assert ftps.retr_sent < len(data) / 2  # not the whole file
    assert set(ftps.files) == {"/cache/Boks.gcode.3mf"}  # nothing written or deleted
    # Without a plate number: the first plate. The file does not exist: None.
    assert await m.adapters["p1s"].job_thumbnail(None, "Boks", None) == p1
    assert await m.adapters["p1s"].job_thumbnail(None, "Finnes_ikke", None) is None


async def test_bambu_without_rest_downloads_the_whole_file(rig):
    printer, ftps, m = rig
    ftps.rest_supported = False  # like the P1S
    p1 = sim_png("plate1")
    data = _3mf({"Metadata/plate_1.png": p1}, gcode_bytes=512 * 1024)
    ftps.files["/Lokk.gcode.3mf"] = data  # P1S: the file is at the root
    assert await m.adapters["p1s"].job_thumbnail("Lokk.gcode.3mf", "Lokk", None) == p1
    assert ftps.retr_sent == len(data) and set(ftps.files) == {"/Lokk.gcode.3mf"}


# --- Prusa --------------------------------------------------------------------------------------
async def test_prusa_uses_thumbnail_ref_for_the_same_job():
    fake = FakePrusaLink()
    job = fixture("job_printing.json")
    job["file"]["refs"] = {"thumbnail": "/thumb/l/usb/PETGTE~1.BGC", "icon": "/thumb/s/usb/PETGTE~1.BGC"}
    fake.job = job
    png = sim_png("prusa")
    fake.thumbs["/thumb/l/usb/PETGTE~1.BGC"] = png
    cfg = PrinterConfig(id="core", name="CORE One", vendor="prusa", model="CORE One", transport="prusalink",
                        stale_after_s=10, host="anon-coreone.local")
    a = PrusaLinkAdapter(cfg, fake.username, fake.password, transport=fake.transport())
    assert await a.job_thumbnail(None, "petg_testbrikke_0.4n_COREONE.bgcode", None) == png
    assert await a.job_thumbnail(None, "en_annen_jobb.bgcode", None) is None  # the printer shows another job
    fake.job = None
    assert await a.job_thumbnail(None, "petg_testbrikke_0.4n_COREONE.bgcode", None) is None


# --- tjenesten -----------------------------------------------------------------------------------
async def test_service_fetches_once_caches_on_disk_and_republishes(clock, tmp_path):
    m, f = make_manager(clock)
    f.controls["p1s"].set_initial(state=PrintState.PRINTING, job_name="Boks", errors=[])
    await m.start()
    try:
        await wait_until(lambda: m.view("p1s")["fields"]["state"]["known"])
        ready = []
        svc = JobThumbs(m, tmp_path / "thumbs", clock=clock, on_ready=ready.append)
        assert svc.url_for(m.view("p1s")) is None  # hentes i bakgrunnen
        await wait_until(lambda: ready == ["p1s"], msg="hentet")
        url = svc.url_for(m.view("p1s"))
        assert url and url.startswith("/api/printers/p1s/job-thumb.png?k=")
        assert f.controls["p1s"].thumb_requests == [(None, "Boks", None)]  # one fetch per job
        f.controls["core"].job_thumb = b""  # the printer has no image
        f.controls["core"].push(state=PrintState.PRINTING, job_name="Brikke")
        await wait_until(lambda: m.view("core")["fields"]["job_name"]["value"] == "Brikke")
        assert svc.url_for(m.view("core")) is None
        await wait_until(lambda: len(f.controls["core"].thumb_requests) == 1)
        await wait_until(lambda: not svc._running)
        assert svc.url_for(m.view("core")) is None and len(f.controls["core"].thumb_requests) == 1  # not again at once
        clock.advance(601)
        svc.url_for(m.view("core"))
        await wait_until(lambda: len(f.controls["core"].thumb_requests) == 2, msg="nytt forsøk etter ventetid")
        f.controls["p1s"].push(state=PrintState.IDLE, job_name=None)
        await wait_until(lambda: m.view("p1s")["fields"]["state"]["value"] == "IDLE")
        assert svc.url_for(m.view("p1s")) is None  # no job, no fetch
    finally:
        await m.stop()


# --- from test_review_perf.py (review 2026-11-25): old thumbnails are pruned
def test_job_thumbs_pruned_after_a_week(tmp_path):
    from app.thumbs import JobThumbs
    t = JobThumbs(None, tmp_path / "job-thumbs")
    t.dir.mkdir(parents=True)
    old, new = t.dir / "a.png", t.dir / "b.png"
    old.write_bytes(b"x")
    new.write_bytes(b"x")
    week_ago = time.time() - 8 * 86400
    os.utime(old, (week_ago, week_ago))
    t._failed["gammel"] = t.clock() - 10_000
    assert t.prune() == 1 and not old.exists() and new.exists() and "gammel" not in t._failed
