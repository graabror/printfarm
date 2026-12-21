"""Objects for a Bambu print started outside the app (operator 2026-12-21): read from slice_info.config in the
same read-only pass as the plate image, never with a read of its own, and used by Statistics for a print
without the app's marker."""
from __future__ import annotations

import io
import os
import zipfile

import pytest

from app.adapters.bambu import ftps as bftps
from app.adapters.sim.printers import sim_png
from app.domain.status import PrintState
from app.domain.stats import PrintStats
from app.thumbs import JobThumbs
from tests.conftest import make_manager, wait_until
from tests.test_job_thumbs import rig  # noqa: F401  the fake Bambu printer with its FTPS
from tests.test_stats import FakeManager, Tick, _view

pytestmark = pytest.mark.anyio

INFO = ('<?xml version="1.0"?><config>'
        '<plate><metadata key="index" value="1"/><object identify_id="1" name="a" skipped="false"/></plate>'
        '<plate><metadata key="index" value="2"/>'
        + "".join(f'<object identify_id="{10 + i}" name="box" skipped="false"/>' for i in range(4))
        + '<object identify_id="20" name="spare" skipped="true"/></plate></config>')


def _3mf(info: str = "last", gcode_bytes: int = 3 * 1024 * 1024) -> bytes:
    """``last``: ordered as Bambu Studio writes it (the images, the large G-code, slice_info.config last).
    ``middle``: slice_info.config between two large parts, where no piece read for the image covers it.
    ``none``: no slice_info.config."""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("Metadata/plate_2.png", sim_png("plate2"))
        z.writestr(zipfile.ZipInfo("Metadata/plate_2.gcode"), os.urandom(gcode_bytes))
        if info == "middle":
            z.writestr("Metadata/slice_info.config", INFO)
            z.writestr(zipfile.ZipInfo("Metadata/plate_1.gcode"), os.urandom(gcode_bytes))
        if info == "last":
            z.writestr("Metadata/slice_info.config", INFO)
    return buf.getvalue()


def test_the_plate_is_picked_by_its_index_and_skipped_objects_are_left_out():
    assert bftps.plate_objects(INFO, 2) == 4
    assert bftps.plate_objects(INFO, 1) == 1
    assert bftps.plate_objects(INFO, 3) is None
    assert bftps.plate_objects(INFO, None) is None  # two plates and no number: not a guess
    one = '<config><plate><metadata key="index" value="1"/><object identify_id="1"/><object identify_id="2"/></plate></config>'
    assert bftps.plate_objects(one, None) == 2
    assert bftps.plate_objects("<config/>", 1) is None
    assert bftps.plate_objects('<config><plate><metadata key="index" value="1"/></plate></config>', 1) is None


async def test_the_count_comes_with_the_image_and_no_extra_read(rig):  # noqa: F811
    printer, ftps, m = rig
    data = _3mf()
    ftps.files["/cache/Box.gcode.3mf"] = data
    ftps.files["/cache/Bare.gcode.3mf"] = _3mf("none")
    a = m.adapters["p1s"]
    assert await a.job_thumbnail("Box.gcode.3mf", "Box", 2) == sim_png("plate2")
    assert a.job_objects("Box.gcode.3mf", "Box", 2) == 4
    with_count = len(ftps.retr)
    assert await a.job_thumbnail("Bare.gcode.3mf", "Bare", 2) == sim_png("plate2")
    assert a.job_objects("Bare.gcode.3mf", "Bare", 2) is None
    assert len(ftps.retr) - with_count == with_count  # as many reads as for a file with no count to give
    assert set(ftps.files) == {"/cache/Box.gcode.3mf", "/cache/Bare.gcode.3mf"} and ftps.files["/cache/Box.gcode.3mf"] == data  # nothing written


async def test_slice_info_elsewhere_in_the_file_is_not_read_for_the_count(rig):  # noqa: F811
    printer, ftps, m = rig
    data = _3mf("middle")
    ftps.files["/cache/Mid.gcode.3mf"] = data
    at = zipfile.ZipFile(io.BytesIO(data)).getinfo("Metadata/slice_info.config").header_offset
    a = m.adapters["p1s"]
    assert await a.job_thumbnail("Mid.gcode.3mf", "Mid", 2) == sim_png("plate2")
    assert a.job_objects("Mid.gcode.3mf", "Mid", 2) is None
    block = at // bftps.THUMB_CHUNK * bftps.THUMB_CHUNK
    assert all(start != block for _name, start in ftps.retr)  # its piece was never fetched


async def test_without_rest_the_whole_file_is_read_once_for_both(rig):  # noqa: F811
    printer, ftps, m = rig
    ftps.rest_supported = False  # like the P1S
    data = _3mf("middle", gcode_bytes=512 * 1024)
    ftps.files["/Lid.gcode.3mf"] = data
    a = m.adapters["p1s"]
    assert await a.job_thumbnail("Lid.gcode.3mf", "Lid", 2) == sim_png("plate2")
    assert a.job_objects("Lid.gcode.3mf", "Lid", 2) == 4
    assert ftps.retr_sent == len(data)  # the download the image already needed, no more


async def test_the_count_is_kept_beside_the_image_and_survives_a_restart(clock, tmp_path):
    m, f = make_manager(clock)
    f.controls["p1s"].set_initial(state=PrintState.PRINTING, job_name="Box", errors=[])
    f.controls["p1s"].job_objects = 5
    await m.start()
    try:
        await wait_until(lambda: m.view("p1s")["fields"]["state"]["known"])
        ready = []
        svc = JobThumbs(m, tmp_path / "thumbs", clock=clock, on_ready=ready.append)
        svc.url_for(m.view("p1s"))
        await wait_until(lambda: ready == ["p1s"], msg="fetched")
        assert svc.objects_for("p1s", "Box") == 5 and svc.objects_for("p1s", "Other") is None
        again = JobThumbs(m, tmp_path / "thumbs", clock=clock)  # after a restart
        assert again.objects_for("p1s", "Box") is None
        assert again.url_for(m.view("p1s"))  # the image is on disk: no new fetch
        assert again.objects_for("p1s", "Box") == 5
        assert len(f.controls["p1s"].thumb_requests) == 1
    finally:
        await m.stop()


def test_statistics_use_it_only_for_a_print_without_the_marker(services):
    db = services.auth.db
    asked = []

    def outside(pid, name):
        asked.append((pid, name))
        return 6

    man = FakeManager()
    st = PrintStats(db, man, clock=Tick())
    st.outside_objects = outside
    for name in ("plate from Bambu Studio", "box_pf00000009.gcode.3mf"):
        man.v = [_view("CONNECTED", "PRINTING", name)]
        st.observe()
        man.v = [_view("CONNECTED", "FINISHED", name)]
        st.observe()
    assert [r["objects"] for r in db.all("SELECT objects FROM prints ORDER BY id")] == [6, None]
    assert asked == [("p1s", "plate from Bambu Studio")]  # the app's own file is never looked for on the printer


# --- Kvalitet 2 review of 66d349b8 (2026-12-21) ----------------------------------------------------
def test_m1_a_run_of_object_tags_from_the_printer_is_read_quickly():
    import time  # noqa: PLC0415
    text = '<config><plate><metadata key="index" value="1"/>' + "<object " * (2 * 1024 * 1024 // 8)
    t = time.monotonic()
    assert bftps.plate_objects(text, 1) is None
    assert time.monotonic() - t < 1.0


def _broken_info(data: bytes) -> bytes:
    """slice_info.config marked with compression method 99, which zipfile cannot read."""
    b = bytearray(data)
    name = b"Metadata/slice_info.config"
    for sig, at in ((b"PK\x03\x04", 8), (b"PK\x01\x02", 10)):
        i = b.find(sig)
        while i >= 0:
            off = 30 if sig == b"PK\x03\x04" else 46
            if b[i + off:i + off + len(name)] == name:
                b[i + at:i + at + 2] = (99).to_bytes(2, "little")
            i = b.find(sig, i + 4)
    return bytes(b)


async def test_l1_a_broken_slice_info_keeps_the_picture(rig):  # noqa: F811
    printer, ftps, m = rig
    ftps.files["/cache/Broken.gcode.3mf"] = _broken_info(_3mf())
    a = m.adapters["p1s"]
    assert await a.job_thumbnail("Broken.gcode.3mf", "Broken", 2) == sim_png("plate2")
    assert a.job_objects("Broken.gcode.3mf", "Broken", 2) is None


async def test_l2_another_plate_with_the_same_name_never_gets_the_old_count(clock, tmp_path):
    m, f = make_manager(clock)
    c = f.controls["p1s"]
    c.set_initial(state=PrintState.PRINTING, job_name="Project", plate=1, errors=[])
    c.job_objects = 3
    await m.start()
    try:
        await wait_until(lambda: m.view("p1s")["fields"]["state"]["known"])
        ready = []
        svc = JobThumbs(m, tmp_path / "thumbs", clock=clock, on_ready=ready.append)
        svc.url_for(m.view("p1s"))
        await wait_until(lambda: len(ready) == 1, msg="plate 1 fetched")
        assert svc.objects_for("p1s", "Project") == 3
        c.job_objects = 5
        c.push(plate=2)  # the next plate of the same project
        await wait_until(lambda: m.view("p1s")["fields"]["plate"]["value"] == 2)
        svc.url_for(m.view("p1s"))
        assert svc.objects_for("p1s", "Project") is None  # not plate 1's count while plate 2 is fetched
        await wait_until(lambda: len(ready) == 2, msg="plate 2 fetched")
        assert svc.objects_for("p1s", "Project") == 5
    finally:
        await m.stop()


def test_n1_prune_forgets_which_counts_were_looked_for(tmp_path):
    svc = JobThumbs(None, tmp_path / "thumbs")
    svc._objects_read.add("k")
    svc.prune()
    assert not svc._objects_read
