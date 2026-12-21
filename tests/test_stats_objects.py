"""Objects in Statistics (operator 2026-12-21, docs/features/statistics.md): a print sent from the app carries the
number of objects on its plate, read from the file; a print whose file does not say is not counted, and the page
says nothing about it."""
from __future__ import annotations

import json
import time
import zipfile
from datetime import datetime, timezone

from fastapi.testclient import TestClient

from app.domain.stats import OBJECTS_KEY, PrintStats, compute
from app.web.app import create_app
from tests.conftest import FakeClock, login, make_manager

T0 = datetime(2026, 12, 21, 8, 0, tzinfo=timezone.utc).timestamp()


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="seconds")


def _bambu(path):
    """A Bambu plate as Bambu Studio writes it: two objects, one of them in three copies, and one the slicer
    skipped (each copy is its own <object>)."""
    objs = ('<object identify_id="11" name="lid" skipped="false"/>'
            + "".join(f'<object identify_id="{20 + i}" name="box" skipped="false"/>' for i in range(3))
            + '<object identify_id="30" name="spare" skipped="true"/>')
    with zipfile.ZipFile(path, "w") as z:
        z.writestr("Metadata/slice_info.config", '<?xml version="1.0"?><config><plate><metadata key="index" '
                   f'value="1"/>{objs}</plate></config>')
        z.writestr("Metadata/plate_1.gcode", "G28\n")
    return path


def _prusaslicer(path):
    """PrusaSlicer: objects_info lists each instance (two copies of one object)."""
    info = {"objects": [{"name": "clip.stl id:0 copy 0", "polygon": []}, {"name": "clip.stl id:0 copy 1", "polygon": []}]}
    path.write_text("G28\nG1 X10\n; objects_info = " + json.dumps(info) + "\n; layer_height = 0.2\n", encoding="utf-8")
    return path


def _orca_m486(path):
    """OrcaSlicer for Prusa printers: the M486 table at the start, one A line per object and copy."""
    path.write_text("M486 S0\nM486 Abracket_id_0_copy_0\nM486 S1\nM486 Abracket_id_0_copy_1\nM486 S2\n"
                    "M486 Ahook_id_1_copy_0\nM486 S-1\nG28\n", encoding="utf-8")
    return path


def _job(db, marker, path, fmt):
    db.execute("INSERT INTO jobs (printer_id, printer_name, printer_model, original_name, stored_path, sha256, size, "
               "material, profile, verdict, verdict_reasons, marker, remote_name, state, created_by, created_at, "
               "updated_at, name_marker) VALUES ('p1s','1-01','P1S','x',?,'0',1,'PLA',?,'OK','[]',?,?,'START_OBSERVED',"
               "'admin',?,?,?)", (str(path), json.dumps({"format": fmt}), "k" + marker, f"x_{marker}", _iso(T0),
                                   _iso(T0), marker))


def _print(db, job, outcome, at, objects=None, model="P1S", pid="p1s"):
    db.execute("INSERT INTO prints (printer_id, printer_name, model, job_name, started_at, ended_at, outcome, "
               "objects) VALUES (?,?,?,?,?,?,?,?)", (pid, pid, model, job, _iso(at - 1800), _iso(at), outcome, objects))


def test_the_count_comes_from_the_file_copies_count_and_skipped_do_not(services, tmp_path):
    db = services.auth.db
    _job(db, "pf00000001", _bambu(tmp_path / "a.gcode.3mf"), "bambu_3mf")
    _job(db, "pf00000002", _prusaslicer(tmp_path / "b.gcode"), "gcode")
    _job(db, "pf00000003", _orca_m486(tmp_path / "c.gcode"), "gcode")
    _job(db, "pf00000004", tmp_path / "gone.gcode", "gcode")  # the file is no longer there
    st = PrintStats(db, None)
    assert st.objects_of("box_pf00000001.gcode.3mf") == 4
    assert st.objects_of("clip_pf00000002") == 2
    assert st.objects_of("bracket_pf00000003.gcode") == 3
    assert st.objects_of("old_pf00000004.gcode") is None
    assert st.objects_of("started on the printer.gcode.3mf") is None  # no marker: not sent from the app
    assert st.objects_of("x_pf0000000f") is None  # a marker no job has
    assert st.objects_of(None) is None


def test_a_print_is_stored_with_its_objects_when_it_ends(services, tmp_path):
    from tests.test_stats import FakeManager, Tick, _view  # noqa: PLC0415
    db = services.auth.db
    _job(db, "pf00000001", _bambu(tmp_path / "a.gcode.3mf"), "bambu_3mf")
    man = FakeManager()
    st = PrintStats(db, man, clock=Tick(T0))
    man.v = [_view("CONNECTED", "PRINTING", "box_pf00000001.gcode.3mf")]
    st.observe()
    man.v = [_view("CONNECTED", "FINISHED", "box_pf00000001.gcode.3mf")]
    st.observe()
    man.v = [_view("CONNECTED", "PRINTING", "from Bambu Studio")]
    st.observe()
    man.v = [_view("CONNECTED", "FINISHED", "from Bambu Studio")]
    st.observe()
    assert [r["objects"] for r in db.all("SELECT objects FROM prints ORDER BY id")] == [4, None]


def test_prints_from_before_get_their_objects_once(services, tmp_path):
    db = services.auth.db
    _job(db, "pf00000002", _prusaslicer(tmp_path / "b.gcode"), "gcode")
    _print(db, "clip_pf00000002", "FINISHED", T0)
    _print(db, "clip_pf00000002", "FAILED", T0 + 60)
    _print(db, "hand-made", "FINISHED", T0 + 120)
    st = PrintStats(db, None, clock=lambda: T0)
    assert st.fill_objects() == 2
    assert [r["objects"] for r in db.all("SELECT objects FROM prints ORDER BY id")] == [2, 2, None]
    assert db.one("SELECT 1 FROM settings WHERE key = ?", (OBJECTS_KEY,))
    db.execute("UPDATE prints SET objects = NULL")
    assert st.fill_objects() == 0  # once only


def test_figures_made_lost_per_model_and_per_file(services):
    db = services.auth.db
    now = T0 + 3600
    _print(db, "box_pf00000001.gcode.3mf", "FINISHED", T0, 4)
    _print(db, "box_pf00000001.gcode.3mf", "FINISHED", T0 + 60, 4)
    _print(db, "box_pf00000001.gcode.3mf", "FAILED", T0 + 120, 4)
    _print(db, "clip_pf00000002.gcode", "CANCELLED", T0 + 180, 2, model="CORE One", pid="core")
    _print(db, "from the screen", "FINISHED", T0 + 240, None, model="CORE One", pid="core")
    d = compute(db, "24h", now, text_for=lambda c, p: None)
    assert (d["prints"], d["objects"], d["objects_lost"], d["objects_known"]) == (5, 8, 6, 4)
    by_model = {m["model"]: m["objects"] for m in d["models"]}
    assert by_model == {"P1S": 8, "CORE One": 0}
    by_file = {f["name"]: f["objects"] for f in d["files"]}
    assert by_file["box"] == 8 and by_file["clip"] == 0 and by_file["from the screen"] is None


def test_the_page_shows_objects_only_where_a_file_said(services):
    from app.features import Features  # noqa: PLC0415
    Features(services.db).set("stats", True, "admin")
    db = services.auth.db
    m, _ = make_manager(FakeClock())
    with TestClient(create_app(m, services.auth, services.repo)) as c:
        login(c)
        c.get("/lang/en")
        page = c.get("/stats").text
        assert "Objects printed" not in page and "lost" not in page  # nothing known: not a word about objects
        now = time.time()
        _print(db, "from the screen", "FINISHED", now - 600)
        assert "Objects printed" not in c.get("/stats").text
        _print(db, "box_pf00000001.gcode.3mf", "FINISHED", now - 300, 4)
        _print(db, "box_pf00000001.gcode.3mf", "FAILED", now - 200, 4)
        page = c.get("/stats").text
        assert "Objects printed" in page and "<b>4</b>" in page and "4 lost" in page
        assert page.count('<th class="num">Objects</th>') == 2  # By model and By file


# --- Kvalitet 2 review of 4f3803b2 (2026-12-21) ----------------------------------------------------
def test_m1_a_run_of_object_tags_without_an_end_is_read_quickly(tmp_path):
    from app.files.settings import read_objects, read_settings  # noqa: PLC0415
    path = tmp_path / "hostile.gcode.3mf"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("Metadata/slice_info.config", "<config><plate>" + "<object " * ((4 * 1024 * 1024 - 64) // 8))  # just under the 4 MB read
    t = time.monotonic()
    assert read_objects(path, "bambu_3mf") is None
    assert read_settings(path, "bambu_3mf")["objects"] is None  # the parts-per-plate path too
    assert time.monotonic() - t < 1.0


def test_m2_the_printers_are_followed_while_the_fill_still_runs(services):
    import asyncio  # noqa: PLC0415
    import threading  # noqa: PLC0415
    st = PrintStats(services.auth.db, None)
    release, observed = threading.Event(), []
    st.fill_step = lambda budget_s=0.5: (release.wait(5), None)[1]  # a fill that takes long
    st.observe = lambda: observed.append(1)

    async def main():
        task = asyncio.ensure_future(st.run())
        for _ in range(100):
            if observed:
                break
            await asyncio.sleep(0.01)
        assert observed and not release.is_set()  # observing before the fill is done
        release.set()
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    asyncio.run(main())


def test_m2_n1_the_fill_goes_in_steps_and_on_from_where_it_stopped(services, tmp_path):
    db = services.auth.db
    _job(db, "pf00000002", _prusaslicer(tmp_path / "b.gcode"), "gcode")
    for i in range(5):
        _print(db, f"clip{i}_pf00000002", "FINISHED", T0 + i)
    st = PrintStats(db, None, clock=lambda: T0)
    assert st.fill_step(budget_s=0) == 1  # the time is up after one print
    asked = []
    again = PrintStats(db, None, clock=lambda: T0)  # after a restart
    real = again.objects_of
    again.objects_of = lambda name: (asked.append(name), real(name))[1]
    assert again.fill_objects() == 4
    assert asked == [f"clip{i}_pf00000002" for i in range(1, 5)]  # not again from the first print
    assert [r["objects"] for r in db.all("SELECT objects FROM prints ORDER BY id")] == [2] * 5
    assert again.fill_step() is None


def test_l1_the_file_is_read_off_the_event_loop(services, tmp_path, monkeypatch):
    import asyncio  # noqa: PLC0415
    import threading  # noqa: PLC0415
    import app.files.settings as settings_mod  # noqa: PLC0415
    from tests.test_stats import FakeManager, Tick, _view  # noqa: PLC0415
    db = services.auth.db
    _job(db, "pf00000001", _bambu(tmp_path / "a.gcode.3mf"), "bambu_3mf")
    threads = []
    real = settings_mod.read_objects
    monkeypatch.setattr(settings_mod, "read_objects", lambda p, f: (threads.append(threading.get_ident()), real(p, f))[1])
    man = FakeManager()
    st = PrintStats(db, man, clock=Tick(T0))

    async def main():
        man.v = [_view("CONNECTED", "PRINTING", "box_pf00000001.gcode.3mf")]
        st.observe()
        man.v = [_view("CONNECTED", "FINISHED", "box_pf00000001.gcode.3mf")]
        st.observe()
        assert db.one("SELECT objects FROM prints")["objects"] is None  # stored first, counted after
        await asyncio.gather(*st._tasks)
        return threading.get_ident()

    loop_thread = asyncio.run(main())
    assert db.one("SELECT objects FROM prints")["objects"] == 4
    assert threads and loop_thread not in threads


def test_l1_934c6557_the_count_cache_holds_with_two_threads(services, monkeypatch):
    import threading  # noqa: PLC0415
    import app.domain.stats as stats_mod  # noqa: PLC0415
    monkeypatch.setattr(stats_mod, "OBJECTS_CACHE", 8)
    st = PrintStats(services.auth.db, None)
    st._read_objects = lambda mk: int(mk[-2:], 16) or None  # no database, no files: only the cache is tried
    errors, start = [], threading.Barrier(2)

    def work(offset):
        start.wait()
        try:
            for i in range(20000):
                name = f"x_pf{(i * 7 + offset) % 200:08x}"
                st.objects_of(name)
                st._objects_now("p1s", name)
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    import sys  # noqa: PLC0415
    was = sys.getswitchinterval()
    sys.setswitchinterval(1e-6)  # switch threads often, so a gap between look-up and use is hit
    try:
        threads = [threading.Thread(target=work, args=(o,)) for o in (0, 3)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    finally:
        sys.setswitchinterval(was)
    assert errors == [] and len(st._objects) <= 8
    assert st.objects_of("x_pf000000c7") == 0xc7
