"""Automatic slicing in the app (docs/features/slicing.md, part 4b): source file → slice job → variant in the
archive.

The slicer service runs in the process (ASGI) with a fake slicer that delivers a valid .gcode.3mf.
"""
from __future__ import annotations

import re

import asyncio
import json
import os
import stat
import struct
import sys
from pathlib import Path

import httpx
import pytest

from app.db import Database
from app.domain.archive import Archive
from app.domain.slicing import SliceService, SlicerClient, SlicerConfig, pick_filament, pick_printer, pick_process
from tests.fakes import files
from tests.test_slicer_service import FAKE, _profiles

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "slicer"))
from printfarm_slicer.server import create_app as slicer_app  # noqa: E402

pytestmark = pytest.mark.anyio

FAKE_COPY = r'''#!/usr/bin/env python3
import json, os, shutil, sys
a = sys.argv
out = a[a.index("--outputdir") + 1]; name = a[a.index("--export-3mf") + 1]
shutil.copy(os.environ["FAKE_RESULT"], os.path.join(out, name))
json.dump({"return_code": 0}, open(os.path.join(out, "result.json"), "w"))
'''


def _stl(path: Path) -> Path:
    path.write_bytes(b"\0" * 80 + struct.pack("<I", 0))
    return path


def test_profile_picking():
    machines = ["Bambu Lab P1S 0.4 nozzle", "Bambu Lab P1S 0.6 nozzle", "Bambu Lab P1S 0.4 nozzle HF",
                "Prusa CORE One HF0.4 nozzle", "Prusa CORE One 0.4 nozzle", "Prusa CORE One L 0.4 nozzle"]
    assert pick_printer(machines, "bambu", "P1S", 0.6) == "Bambu Lab P1S 0.6 nozzle"
    assert pick_printer(machines, "bambu", "P1S", 0.4) == "Bambu Lab P1S 0.4 nozzle"  # not HF when an ordinary one exists
    assert pick_printer(machines, "prusa", "CORE One", 0.4) == "Prusa CORE One 0.4 nozzle"
    assert pick_printer(machines, "prusa", "CORE One L", 0.4) == "Prusa CORE One L 0.4 nozzle"
    assert pick_printer(machines, "bambu", "H2S", 0.4) is None
    assert pick_process(["0.16mm Optimal @BBL X1C", "0.20mm Standard @BBL X1C"]) == "0.20mm Standard @BBL X1C"
    assert pick_filament(["Bambu PETG-CF @BBL X1C", "Bambu PETG Basic @BBL X1C", "Generic PETG"], "bambu", "PETG") == \
        "Bambu PETG Basic @BBL X1C"
    assert pick_filament(["Generic PLA @Prusa", "Prusament PLA @COREONE"], "prusa", "PLA") == "Prusament PLA @COREONE"


async def test_source_is_sliced_into_a_variant_with_traceability(tmp_path):
    result = files.bambu_3mf(tmp_path / "ferdig.gcode.3mf", model_id="C12", nozzle="0.4", filaments=["PETG"])
    fake = tmp_path / "orca-slicer"
    fake.write_text(FAKE_COPY.replace("#!/usr/bin/env python3", "#!" + sys.executable))
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    os.environ["FAKE_RESULT"] = str(result)
    os.environ["PRINTFARM_SLICER_DATADIR"] = str(tmp_path / "dd")
    sapp = slicer_app(binary=fake, profile_roots=[_profiles(tmp_path)], key="k", vendors=["BBL"], user_profiles=tmp_path / "egne")
    db = Database(str(tmp_path / "db.sqlite3"))
    archive = Archive(db, tmp_path / "files", max_file_bytes=10 ** 9)
    async with sapp.router.lifespan_context(sapp):
        client = SlicerClient(SlicerConfig("http://slicer", "k"), transport=httpx.ASGITransport(app=sapp))
        svc = SliceService(db, archive, client, vendor_of=lambda m: "bambu" if m == "P1S" else None)
        src = archive.add(_stl(tmp_path / "kube.stl"), "kube.stl", "ola")
        assert archive.get(src)["profile"]["format"] == "source"
        jid = svc.create(src, model="P1S", nozzle=0.4, material="petg", user="ola")
        assert svc.create(src, model="P1S", nozzle=0.4, material="PETG", user="ola") == jid  # not twice
        for _ in range(50):
            await svc.tick()
            if svc.get(jid)["state"] in ("done", "failed"):
                break
            await asyncio.sleep(0.05)
        job = svc.get(jid)
        assert job["state"] == "done", job
        assert job["printer_profile"] == "Bambu Lab P1S 0.4 nozzle" and job["filament_profile"] == "Bambu PETG Basic @BBL X1C"
        variant = archive.get(job["result_id"])
        assert variant["source_id"] == src and variant["original_name"] == "kube – P1S 0.4 mm PETG.gcode.3mf"
        info = json.loads(variant["slice_info"])
        assert info["printer"] == "Bambu Lab P1S 0.4 nozzle" and set(info["checksums"]) >= {"printer", "filament"}
        assert svc.variant_for(src, "P1S", 0.4, "PETG")["id"] == variant["id"]


async def test_unreachable_slicer_waits_and_explains(tmp_path):
    db = Database(str(tmp_path / "db.sqlite3"))
    archive = Archive(db, tmp_path / "files", max_file_bytes=10 ** 9)

    def down(request):
        raise httpx.ConnectError("nede")
    client = SlicerClient(SlicerConfig("http://slicer", "k"), transport=httpx.MockTransport(down))
    svc = SliceService(db, archive, client, vendor_of=lambda m: "bambu")
    src = archive.add(_stl(tmp_path / "kube.stl"), "kube.stl", "ola")
    jid = svc.create(src, model="P1S", nozzle=0.4, material="PLA", user="ola")
    await svc.tick()
    assert svc.get(jid)["state"] == "queued" and svc.last_error.key == "slice.err.unreachable"


async def test_printer_without_process_profile_fails_with_a_clear_reason(tmp_path):
    """No process profile for the printer: the job stops before anything is sent to the slicer."""
    db = Database(str(tmp_path / "db.sqlite3"))
    archive = Archive(db, tmp_path / "files", max_file_bytes=10 ** 9)
    names = {"machine": ["Bambu Lab P1S 0.4 nozzle"], "process": [], "filament": ["Bambu PLA Basic @BBL X1C"]}

    def handler(request):
        assert request.url.path == "/profiles", request.url.path  # nothing is submitted
        return httpx.Response(200, json={"names": names[request.url.params["kind"]], "user": []})
    client = SlicerClient(SlicerConfig("http://slicer", "k"), transport=httpx.MockTransport(handler))
    svc = SliceService(db, archive, client, vendor_of=lambda m: "bambu")
    src = archive.add(_stl(tmp_path / "kube.stl"), "kube.stl", "ola")
    jid = svc.create(src, model="P1S", nozzle=0.4, material="PLA", user="ola")
    await svc.tick()
    job = svc.get(jid)
    assert job["state"] == "failed" and job["error"] == "no_process_profile"
    assert job["detail"] == "Bambu Lab P1S 0.4 nozzle"


def test_sliced_files_cannot_be_sliced_and_source_does_not_fit(tmp_path):
    from app.domain.slicing import SlicingError
    from app.files.profile import FileProfile, check
    db = Database(str(tmp_path / "db.sqlite3"))
    archive = Archive(db, tmp_path / "files", max_file_bytes=10 ** 9)
    svc = SliceService(db, archive, SlicerClient(SlicerConfig("http://x", "")), vendor_of=lambda m: "bambu")
    fid = archive.add(files.bambu_3mf(tmp_path / "a.gcode.3mf"), "a.gcode.3mf", "ola")
    with pytest.raises(SlicingError):
        svc.create(fid, model="P1S", nozzle=0.4, material="PLA", user="ola")
    v = check(FileProfile(format="source"), vendor="bambu", model="P1S", printer_nozzle=0.4)
    assert v.reasons[0].key == "file.chk.needs_slicing"


async def test_request_with_source_slices_per_model_then_dispatches(clock, tmp_path):
    """Case 3: a request with a source file. The queue orders the variant for the printer's model and nozzle,
    shows
        "Slicing for P1S …", and sends the variant when it is ready.
    """
    from app.domain import jobs as J
    from app.domain.status import PrintState
    from tests.conftest import wait_until
    from tests.test_background_queue import Farm
    result = files.bambu_3mf(tmp_path / "ferdig.gcode.3mf", model_id="C12", nozzle="0.6", filaments=["PETG"])
    fake = tmp_path / "orca-slicer"
    fake.write_text(FAKE_COPY.replace("#!/usr/bin/env python3", "#!" + sys.executable))
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    os.environ["FAKE_RESULT"] = str(result)
    os.environ["PRINTFARM_SLICER_DATADIR"] = str(tmp_path / "dd")
    root = _profiles(tmp_path)
    m = root / "BBL" / "machine"
    (m / "Bambu Lab P1S 0.6 nozzle.json").write_text(json.dumps(
        {"name": "Bambu Lab P1S 0.6 nozzle", "inherits": "fdm_common", "instantiation": "true"}))
    (root / "BBL" / "filament" / "Bambu PETG Basic @BBL X1C 0.6 nozzle.json").write_text(json.dumps(
        {"name": "Bambu PETG Basic @BBL X1C 0.6 nozzle", "inherits": "Bambu PETG Basic @base", "instantiation": "true",
         "compatible_printers": ["Bambu Lab P1S 0.6 nozzle"]}))
    (root / "BBL" / "process" / "0.30mm Standard @BBL X1C 0.6 nozzle.json").write_text(json.dumps(
        {"name": "0.30mm Standard @BBL X1C 0.6 nozzle", "inherits": "proc_base", "instantiation": "true",
         "compatible_printers": ["Bambu Lab P1S 0.6 nozzle"]}))
    sapp = slicer_app(binary=fake, profile_roots=[root], key="k", vendors=["BBL"], user_profiles=tmp_path / "egne")
    async with sapp.router.lifespan_context(sapp), Farm(clock, tmp_path) as e:
        client = SlicerClient(SlicerConfig("http://slicer", "k"), transport=httpx.ASGITransport(app=sapp))
        e.svc.slicing = SliceService(e.db, e.svc.archive, client, vendor_of=lambda mdl: "bambu")
        for p in ("p2", "p3"):
            e.f.controls[p].push(state=PrintState.PRINTING, job_name="annet")
        await wait_until(lambda: e.m.view("p3")["fields"]["state"]["value"] == "PRINTING")
        src = e.svc.archive.add(_stl(tmp_path / "lokk.stl"), "lokk.stl", "ola")
        rid = e.svc.requests.create(src, user="ola", copies=1, printer="p1", material="PETG")
        e.svc.requests.tick()
        assert e.svc.requests.printer_status["p1"].message.key == "queue.st.slicing"
        for _ in range(60):
            await e.svc.slicing.tick()
            if e.svc.slicing.variant_for(src, "P1S", 0.6, "PETG"):
                break
            await asyncio.sleep(0.05)
        variant = e.svc.slicing.variant_for(src, "P1S", 0.6, "PETG")
        assert variant is not None, [dict(r) for r in e.db.all("SELECT state, error, detail, printer_profile FROM slice_jobs")]
        await wait_until(lambda: any(j["file_id"] == variant["id"] and j["printer_id"] == "p1" for j in e.jobs()),
                         msg="varianten sendt til p1")
        r = e.svc.requests.get(rid)
        assert r["live"] + r["done"] == 1


def test_admin_page_defaults_and_file_page_slice(tmp_path):
    """Parts 4d and 4b on the web: status, default choices per model (stored and used), and "Slice" on the file
    page.
    """
    import time
    from fastapi.testclient import TestClient
    from app.adapters.registry import AdapterFactory
    from app.domain.jobs import JobService, JobServiceConfig
    from app.domain.manager import StatusManager
    from app.domain.slicing import load_defaults
    from app.domain.status import PrintState
    from app.web.app import create_app
    from tests.conftest import FAST, P1S, Services, csrf_of, login
    fake = tmp_path / "orca-slicer"
    fake.write_text("#!/bin/sh\nexit 0\n")
    fake.chmod(0o755)
    sapp = slicer_app(binary=fake, profile_roots=[_profiles(tmp_path)], key="k", vendors=["BBL"],
                      user_profiles=tmp_path / "egne")
    client = SlicerClient(SlicerConfig("http://slicer", "k"), transport=httpx.ASGITransport(app=sapp))
    svc = Services(str(tmp_path / "db.sqlite3"))
    factory = AdapterFactory()
    manager = StatusManager([P1S], factory, backoff=FAST, watchdog_interval_s=0.05)
    factory.controls["p1s"].set_initial(state=PrintState.IDLE, nozzle_diameter=0.4, errors=[], job_name=None)
    jobs = JobService(svc.db, manager, JobServiceConfig(files_dir=tmp_path / "files", reconcile_interval_s=0.05),
                      audit=svc.auth.audit)
    with TestClient(create_app(manager, svc.auth, svc.repo, jobs=jobs, slicer=client)) as c:
        login(c)
        c.get("/lang/nb")
        end = time.time() + 3
        while time.time() < end and not manager.view("p1s")["fields"]["nozzle_diameter"]["known"]:
            time.sleep(0.05)
        page = c.get("/admin/slicer").text
        assert "Bambu Lab P1S 0.4 nozzle" in page and "0.20mm Standard @BBL X1C" in page and "Klar" in page
        r = c.post("/admin/slicer/defaults", data={"csrf": csrf_of(page), "quality:P1S 0.4": "fine",
                                                   "process:P1S 0.4": "0.20mm Standard @BBL X1C",
                                                   "filament:P1S 0.4:PETG": "Bambu PETG Basic @BBL X1C"},
                   follow_redirects=False)
        assert r.status_code == 303
        assert load_defaults(svc.db)["P1S 0.4"] == {"quality": "fine", "process": "0.20mm Standard @BBL X1C",
                                                     "filament": {"PETG": "Bambu PETG Basic @BBL X1C"}}
        # the filament per material is on the card, in its own fold that starts folded (operator 2026-12-09,
        # item 19); its summary says how many are chosen by hand
        card = c.get("/admin/slicer").text
        line = '<b>PETG</b> → <span data-fil-text>Bambu PETG Basic @BBL X1C</span>'
        assert line in card and card.index(line) < card.index('<select name="filament:P1S 0.4:PETG"')
        fold = card.index('<details class="fil-fold">')
        assert fold < card.index(line) and "1 valgt for hånd" in card or "chosen by hand" in card
        # Item 20: the button says what it saves; item 21: the sections fold and have ids for the sub-menu
        assert 'id="types" data-section' in card and 'id="own" data-section' in card
        assert "data-fil-auto hidden>" in card  # chosen, so not "(automatic)"
        assert "Materialet kommer fra utskriften eller fra filamentet i skriveren" in card  # the page is in nb
        src = jobs.archive.add(_stl(tmp_path / "kube.stl"), "kube.stl", "admin")
        fp = c.get(f"/files/{src}").text
        assert "Slice for utskrift" in fp and 'value="P1S|0.4"' in fp and "Send til skriver" not in fp
        assert 'data-select-all="targets"' not in fp  # one model: nothing to select all of
        # Adjust on the slice form: a layer height too thick for a 0.4 nozzle and walls with a decimal are refused
        # (quality review L2 and N1), and nothing is queued.
        for adj, text in (({"adj_layer_height": "0.9"}, "0.08–0.3 mm"), ({"adj_wall_loops": "2.5"}, "Vegger")):
            r = c.post(f"/files/{src}/slice", data={"csrf": csrf_of(fp), "targets": "P1S|0.4", "material": "PETG", **adj})
            assert r.status_code == 400 and text in r.text and not jobs.slicing.for_source(src), (adj, r.text[-3000:])
        r = c.post(f"/files/{src}/slice", data={"csrf": csrf_of(fp), "targets": "P1S|0.4", "material": "PETG"},
                   follow_redirects=False)
        assert r.status_code == 303
        job = jobs.slicing.for_source(src)[0]
        assert (job["model"], job["nozzle"], job["material"], job["state"]) == ("P1S", 0.4, "PETG", "queued")
        assert "I kø" in c.get(f"/files/{src}").text
        # A failed slicing: explanation, one next step, and the slicer's message collapsed
        # (manual-slicing.md, C).
        jobs.slicing._fail(job["id"], "too_large", "The selected printer's bed size is smaller than the bed size used in the print profile.")
        fp = c.get(f"/files/{src}").text
        assert "Modellen er for stor for plata." in fp and "større byggevolum" in fp
        assert "<summary>Vis slicerens melding</summary>" in fp and "bed size is smaller" in fp
        # A file sliced for the wrong nozzle, with the model in it: the page says the queue fixes it, and
        # offers to do it now.
        wrong = jobs.archive.add(files.bambu_3mf(tmp_path / "w.gcode.3mf", nozzle="0.6", with_model=True),
                                 "w.gcode.3mf", "admin")
        wp = c.get(f"/files/{wrong}").text
        assert "slicer den på nytt av seg selv" in wp and f'action="/files/{wrong}/slice"' in wp
        # The print dialog says on the card that the printer gets the file sliced again (operator 2026-12-03)
        notes = [p.get("slice") for p in c.get(f"/api/print-options?files={wrong}").json()["printers"]]
        assert any(n and n.startswith("Slices for P1S") and n.endswith("når den sendes") for n in notes), notes
        r = c.post(f"/files/{wrong}/slice", data={"csrf": csrf_of(wp), "targets": "P1S|0.4", "material": "PETG-CF"},
                   follow_redirects=False)
        assert r.status_code == 303
        job = jobs.slicing.for_source(wrong)[0]
        assert (job["material"], job["keep_project"]) == ("PETG", 1)
        assert "Slicet på nytt" in c.get(f"/files/{wrong}").text


def test_real_orca_names_are_picked_right():
    """Names from OrcaSlicer 2.5.2 (seen 2026-11-25). The Prusa profiles are chosen by name."""
    procs = ["0.20mm Quality @MK3S", "0.20mm SPEED @CORE One L 0.4", "0.20mm STRUCTURAL @CORE One 0.4",
             "0.20mm SPEED @CORE One 0.4", "0.10mm FAST DETAIL @CORE One 0.4"]
    assert pick_process(procs, "CORE One", 0.4) == "0.20mm SPEED @CORE One 0.4"
    assert pick_process(procs, "CORE One L", 0.4) == "0.20mm SPEED @CORE One L 0.4"
    fils = ["Prusament PLA @CORE One L", "Prusament PLA @CORE One", "Prusament PLA @MK4S", "Prusament PLA Blend @CORE One"]
    assert pick_filament(fils, "prusa", "PLA", "CORE One") == "Prusament PLA @CORE One"
    assert pick_filament(fils, "prusa", "PLA", "CORE One L") == "Prusament PLA @CORE One L"


def test_gcode_model_comes_from_firmware_check(tmp_path):
    """OrcaSlicer writes "printer_model = Prusa CORE One". The firmware's check M862.3 P "COREONE" decides."""
    from app.files.profile import check, read_profile
    g = tmp_path / "kube.gcode"
    g.write_text('; generated by OrcaSlicer 2.5.2\nM862.1 P0.4 A0 F0\nM862.3 P "COREONE" ; printer model check\nG28\n'
                 "; nozzle_diameter = 0.4\n; filament_type = PLA\n; printer_model = Prusa CORE One\n")
    p = read_profile(g, "kube.gcode")
    assert p.printer_key == "COREONE"
    assert check(p, vendor="prusa", model="CORE One", printer_nozzle=0.4, material="PLA").status == "OK"


def test_empty_bambu_model_id_is_filled(tmp_path):
    import zipfile
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "slicer"))
    from printfarm_slicer.orca import _set_model_id
    f = files.bambu_3mf(tmp_path / "k.gcode.3mf", model_id="")
    gcode_before = zipfile.ZipFile(f).read("Metadata/plate_1.gcode")
    assert _set_model_id(f, "C12")
    z = zipfile.ZipFile(f)
    assert 'key="printer_model_id" value="C12"' in z.read("Metadata/slice_info.config").decode()
    assert z.read("Metadata/plate_1.gcode") == gcode_before  # the G-code is untouched
    assert not _set_model_id(f, "C12")  # allerede satt


@pytest.mark.skipif(not os.environ.get("PRINTFARM_ORCA_BIN"), reason="krever ekte OrcaSlicer (PRINTFARM_ORCA_BIN og "
                    "PRINTFARM_ORCA_PROFILES)")
def test_real_orcaslicer_slices_p1s_and_core_one(tmp_path):
    """Optional: run against a real OrcaSlicer. Both results must pass the app's own profile check."""
    import time
    from fastapi.testclient import TestClient
    from app.files.profile import check, read_profile
    os.environ["PRINTFARM_SLICER_DATADIR"] = str(tmp_path / "dd")
    sapp = slicer_app(binary=Path(os.environ["PRINTFARM_ORCA_BIN"]),
                      profile_roots=[Path(os.environ["PRINTFARM_ORCA_PROFILES"])], key="k", user_profiles=tmp_path / "e")
    cube = tmp_path / "kube.stl"
    v = [(0, 0, 0), (20, 0, 0), (20, 20, 0), (0, 20, 0), (0, 0, 20), (20, 0, 20), (20, 20, 20), (0, 20, 20)]
    tri = [(0, 2, 1), (0, 3, 2), (4, 5, 6), (4, 6, 7), (0, 1, 5), (0, 5, 4), (1, 2, 6), (1, 6, 5), (2, 3, 7), (2, 7, 6),
           (3, 0, 4), (3, 4, 7)]
    cube.write_bytes(b"\0" * 80 + struct.pack("<I", len(tri)) + b"".join(
        struct.pack("<12fH", 0, 0, 0, *v[a], *v[b], *v[c], 0) for a, b, c in tri))
    H = {"x-slicer-key": "k"}
    with TestClient(sapp) as c:
        machines = c.get("/profiles", headers=H, params={"kind": "machine"}).json()["names"]
        for vendor, model, mat in (("bambu", "P1S", "PETG"), ("prusa", "CORE One", "PLA")):
            pr = pick_printer(machines, vendor, model, 0.4)
            procs = c.get("/profiles", headers=H, params={"kind": "process", "printer": pr}).json()["names"]
            fils = c.get("/profiles", headers=H, params={"kind": "filament", "printer": pr}).json()["names"]
            r = c.post("/slice", headers=H, files={"model": ("kube.stl", cube.read_bytes())},
                       data={"printer": pr, "process": pick_process(procs, model, 0.4),
                             "filament": pick_filament(fils, vendor, mat, model),
                             "output": "3mf" if vendor == "bambu" else "gcode",
                             "bed_type": "Textured PEI Plate" if vendor == "bambu" else ""})
            jid = r.json()["id"]
            end = time.time() + 120
            while time.time() < end and (s := c.get(f"/slice/{jid}", headers=H).json())["state"] not in ("done", "failed"):
                time.sleep(0.2)
            assert s["state"] == "done", s
            out = tmp_path / s["result_name"]
            out.write_bytes(c.get(f"/slice/{jid}/result", headers=H).content)
            assert check(read_profile(out, out.name), vendor=vendor, model=model, printer_nozzle=0.4,
                         material=mat).status == "OK"
            if vendor == "bambu":
                p1s_file = out
        # A new slicing of the finished P1S file (the model is included): P1S 0.6 mm with the project kept,
        # and CORE One with the printer's own profiles (operator 2026-11-25).
        for vendor, model, nozzle, keep in (("bambu", "P1S", 0.6, "1"), ("prusa", "CORE One", 0.4, "0")):
            pr = pick_printer(machines, vendor, model, nozzle)
            procs = c.get("/profiles", headers=H, params={"kind": "process", "printer": pr}).json()["names"]
            fils = c.get("/profiles", headers=H, params={"kind": "filament", "printer": pr}).json()["names"]
            r = c.post("/slice", headers=H, files={"model": ("kube.gcode.3mf", p1s_file.read_bytes())},
                       data={"printer": pr, "process": "" if keep == "1" else pick_process(procs, model, nozzle),
                             "filament": pick_filament(fils, vendor, "PETG", model), "keep_project": keep,
                             "output": "3mf" if vendor == "bambu" else "gcode",
                             "bed_type": "Textured PEI Plate" if vendor == "bambu" else ""})
            jid = r.json()["id"]
            end = time.time() + 120
            while time.time() < end and (s := c.get(f"/slice/{jid}", headers=H).json())["state"] not in ("done", "failed"):
                time.sleep(0.2)
            assert s["state"] == "done", s
            out = tmp_path / f"ny_{s['result_name']}"
            out.write_bytes(c.get(f"/slice/{jid}/result", headers=H).content)
            assert check(read_profile(out, out.name), vendor=vendor, model=model, printer_nozzle=nozzle,
                         material="PETG").status == "OK"


async def test_sliced_file_for_wrong_nozzle_is_resliced_automatically(clock, tmp_path):
    """Case 2 automatically (operator 2026-11-25): a .gcode.3mf sliced for 0.4 mm is queued for a P1S with 0.6
    mm.
        The model is in the file, so the queue slices it again (the same brand: the project's settings are kept) and sends
        the variant. A Prusa G-code without a model cannot be fixed and stays with the reason from the profile check.
    """
    from app.domain.status import PrintState
    from tests.conftest import wait_until
    from tests.test_background_queue import Farm
    result = files.bambu_3mf(tmp_path / "ferdig.gcode.3mf", model_id="C12", nozzle="0.6", filaments=["PETG"])
    fake = tmp_path / "orca-slicer"
    fake.write_text(FAKE_COPY.replace("#!/usr/bin/env python3", "#!" + sys.executable))
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    os.environ["FAKE_RESULT"] = str(result)
    os.environ["PRINTFARM_SLICER_DATADIR"] = str(tmp_path / "dd")
    root = _profiles(tmp_path)
    (root / "BBL" / "machine" / "Bambu Lab P1S 0.6 nozzle.json").write_text(json.dumps(
        {"name": "Bambu Lab P1S 0.6 nozzle", "inherits": "fdm_common", "instantiation": "true"}))
    (root / "BBL" / "filament" / "Bambu PETG Basic @BBL X1C 0.6 nozzle.json").write_text(json.dumps(
        {"name": "Bambu PETG Basic @BBL X1C 0.6 nozzle", "inherits": "Bambu PETG Basic @base", "instantiation": "true",
         "compatible_printers": ["Bambu Lab P1S 0.6 nozzle"]}))
    sapp = slicer_app(binary=fake, profile_roots=[root], key="k", vendors=["BBL"], user_profiles=tmp_path / "egne")
    async with sapp.router.lifespan_context(sapp), Farm(clock, tmp_path) as e:
        client = SlicerClient(SlicerConfig("http://slicer", "k"), transport=httpx.ASGITransport(app=sapp))
        e.svc.slicing = SliceService(e.db, e.svc.archive, client, vendor_of=lambda mdl: "bambu")
        for p in ("p2", "p3"):
            e.f.controls[p].push(state=PrintState.PRINTING, job_name="annet")
        await wait_until(lambda: e.m.view("p3")["fields"]["state"]["value"] == "PRINTING")

        # Without a model (like Prusa G-code): cannot be fixed, no slicing is ordered.
        flat = e.svc.archive.add(files.bambu_3mf(tmp_path / "flat.gcode.3mf", nozzle="0.4"), "flat.gcode.3mf", "ola")
        assert e.svc.slicing.source_for(e.svc.archive.get(flat)) is None
        e.svc.requests.create(flat, user="ola", copies=1, printer="p1")
        e.svc.requests.tick()
        assert e.db.one("SELECT COUNT(*) AS n FROM slice_jobs")["n"] == 0

        sliced = e.svc.archive.add(files.bambu_3mf(tmp_path / "kube.gcode.3mf", nozzle="0.4", filaments=["PETG"],
                                                   with_model=True), "kube.gcode.3mf", "ola")
        rid = e.svc.requests.create(sliced, user="ola", copies=1, printer="p1")
        e.svc.requests.tick()
        assert e.svc.requests.printer_status["p1"].message.key in ("queue.st.slicing",)
        job = e.svc.slicing.for_source(sliced)[0]
        assert (job["model"], job["nozzle"], job["material"], job["keep_project"]) == ("P1S", 0.6, "PETG", 1)
        for _ in range(60):
            await e.svc.slicing.tick()
            if e.svc.slicing.variant_for(sliced, "P1S", 0.6, "PETG"):
                break
            await asyncio.sleep(0.05)
        variant = e.svc.slicing.variant_for(sliced, "P1S", 0.6, "PETG")
        assert variant is not None and variant["original_name"] == "kube – P1S 0.6 mm PETG.gcode.3mf"
        await wait_until(lambda: any(j["file_id"] == variant["id"] and j["printer_id"] == "p1" for j in e.jobs()),
                         msg="varianten sendt til p1")
        r = e.svc.requests.get(rid)
        assert r["live"] + r["done"] == 1


def test_reslice_rules(tmp_path):
    """Only model, nozzle and brand are fixed. The wrong filament in the printer is not fixed by a new slicing.
    The source is preferred
        over the file itself, and the project settings are kept only within the same brand.
    """
    from app.domain.requests import RESLICE_CANNOT_FIX, RESLICE_FIXES, _material_of
    assert {"file.chk.model", "file.chk.nozzle", "file.chk.format"} == RESLICE_FIXES
    assert "file.chk.material" in RESLICE_CANNOT_FIX
    assert _material_of({"profile": {"materials": ["PETG-CF"]}}, {}) == "PETG"
    assert _material_of({"profile": {"materials": []}}, {"material": "asa"}) == "ASA"
    assert _material_of({"profile": {}}, {}) == "PLA"
    db = Database(str(tmp_path / "db.sqlite3"))
    archive = Archive(db, tmp_path / "files", max_file_bytes=10 ** 9)
    svc = SliceService(db, archive, SlicerClient(SlicerConfig("http://slicer", "k")),
                       vendor_of=lambda m: "prusa" if m.startswith("CORE") else "bambu")
    src = archive.add(_stl(tmp_path / "kube.stl"), "kube.stl", "ola")
    sliced = archive.add(files.bambu_3mf(tmp_path / "k.gcode.3mf", nozzle="0.4", with_model=True), "k.gcode.3mf", "ola")
    f = archive.get(sliced)
    assert svc.source_for(f)["id"] == sliced
    db.execute("UPDATE files SET source_id = ? WHERE id = ?", (src, sliced))
    assert svc.source_for(archive.get(sliced))["id"] == src
    assert svc._keep_project(f, "P1S") is True and svc._keep_project(f, "CORE One") is False


def test_file_for_a_model_the_farm_lacks_gets_one_clear_line(tmp_path):
    """2026-11-30: a temperature tower sliced for P1P fitted none of 62 printers. The file page says so once.
    """
    import time
    from fastapi.testclient import TestClient
    from app.adapters.registry import AdapterFactory
    from app.domain.jobs import JobService, JobServiceConfig
    from app.domain.manager import StatusManager
    from app.domain.status import PrintState
    from app.web.app import create_app
    from tests.conftest import CORE, FAST, P1S, Services, login
    svc = Services(str(tmp_path / "db.sqlite3"))
    factory = AdapterFactory()
    manager = StatusManager([P1S, CORE], factory, backoff=FAST, watchdog_interval_s=0.05)  # Prusa: "file type"
    factory.controls["p1s"].set_initial(state=PrintState.IDLE, nozzle_diameter=0.6, errors=[], job_name=None)
    jobs = JobService(svc.db, manager, JobServiceConfig(files_dir=tmp_path / "files", reconcile_interval_s=0.05),
                      audit=svc.auth.audit)
    p1p = files.bambu_3mf(tmp_path / "tarn.gcode.3mf", model_id="C11", nozzle="0.6", filaments=["PETG"])
    p1s = files.bambu_3mf(tmp_path / "tarn2.gcode.3mf", model_id="C12", nozzle="0.6", filaments=["PETG"])
    with TestClient(create_app(manager, svc.auth, svc.repo, jobs=jobs)) as c:
        login(c)
        c.get("/lang/nb")
        end = time.time() + 3
        while time.time() < end and not manager.view("p1s")["fields"]["nozzle_diameter"]["known"]:
            time.sleep(0.05)
        bad = jobs.archive.add(p1p, "tarn.gcode.3mf", "admin")
        good = jobs.archive.add(p1s, "tarn2.gcode.3mf", "admin")
        page = c.get(f"/files/{bad}").text
        assert "Fila er slicet for Bambu Lab P1P, og farmen har ingen slik skriver (skriverne her er CORE One, P1S)" in page
        assert "farmen har ingen slik skriver" not in c.get(f"/files/{good}").text


def test_xl_family_uses_the_slicers_own_names():
    """OrcaSlicer 2.5.2 (seen on the VM 2026-12-06): "Prusa XL" and "Prusa XL 5T", no XL 2T. The XL 2T is sliced with
    the XL 5T profile, and the process names are written "@Prusa XL 5T 0.4".
    """
    machines = ["Prusa XL", "Prusa XL 0.4 nozzle", "Prusa XL 0.6 nozzle", "Prusa XL 5T", "Prusa XL 5T 0.4 nozzle",
                "Prusa CORE One 0.4 nozzle"]
    assert pick_printer(machines, "prusa", "XL", 0.4) == "Prusa XL 0.4 nozzle"
    assert pick_printer(machines, "prusa", "XL 5T", 0.4) == "Prusa XL 5T 0.4 nozzle"
    assert pick_printer(machines, "prusa", "XL 2T", 0.4) == "Prusa XL 5T 0.4 nozzle"
    assert pick_printer(machines, "prusa", "XL 2T", 0.6) is None
    procs = ["0.05mm DETAIL @CORE One 0.25", "0.20mm SPEED @CORE One 0.4", "0.20mm Standard @MK3S",
             "0.20mm Structural @Prusa XL 0.4", "0.20mm Speed @Prusa XL 0.4", "0.15mm Speed @Prusa XL 5T 0.4",
             "0.20mm Structural @Prusa XL 5T 0.4", "0.20mm Speed @Prusa XL 5T 0.4"]
    assert pick_process(procs, "XL", 0.4) == "0.20mm Speed @Prusa XL 0.4"
    assert pick_process(procs, "XL 5T", 0.4) == "0.20mm Speed @Prusa XL 5T 0.4"
    assert pick_process(procs, "XL 2T", 0.4) == "0.20mm Speed @Prusa XL 5T 0.4"
    assert pick_process(procs, "CORE One", 0.4) == "0.20mm SPEED @CORE One 0.4"
    fils = ["Generic PETG @Prusa XL", "Prusament PETG @XL", "Prusament PETG @CORE One", "Prusament PETG @MK4S",
            "Generic PLA @Prusa XL"]
    for model in ("XL", "XL 2T", "XL 5T"):
        assert pick_filament(fils, "prusa", "PETG", model) == "Prusament PETG @XL"
        assert pick_filament(fils, "prusa", "PLA", model) == "Generic PLA @Prusa XL"
    assert pick_filament(fils, "prusa", "PETG", "CORE One") == "Prusament PETG @CORE One"


def test_slice_form_offers_all_models_at_once_and_makes_one_job_each(tmp_path):
    """Slicing for several models (operator 2026-12-06): one tick selects every model, and each gets its own job.
    """
    from fastapi.testclient import TestClient
    from app.adapters.registry import AdapterFactory
    from app.domain.jobs import JobService, JobServiceConfig
    from app.domain.manager import StatusManager
    from app.web.app import create_app
    from tests.conftest import CORE, FAST, P1S, Services, csrf_of, login
    fake = tmp_path / "orca-slicer"
    fake.write_text("#!/bin/sh\nexit 0\n")
    fake.chmod(0o755)
    sapp = slicer_app(binary=fake, profile_roots=[_profiles(tmp_path)], key="k", vendors=["BBL"],
                      user_profiles=tmp_path / "egne")
    client = SlicerClient(SlicerConfig("http://slicer", "k"), transport=httpx.ASGITransport(app=sapp))
    svc = Services(str(tmp_path / "db.sqlite3"))
    manager = StatusManager([P1S, CORE], AdapterFactory(), backoff=FAST, watchdog_interval_s=0.05)
    jobs = JobService(svc.db, manager, JobServiceConfig(files_dir=tmp_path / "files", reconcile_interval_s=0.05),
                      audit=svc.auth.audit)
    with TestClient(create_app(manager, svc.auth, svc.repo, jobs=jobs, slicer=client)) as c:
        login(c)
        src = jobs.archive.add(_stl(tmp_path / "kube.stl"), "kube.stl", "admin")
        fp = c.get(f"/files/{src}").text
        assert 'data-select-all="targets"' in fp and 'value="P1S|0.4"' in fp and 'value="CORE One|0.4"' in fp
        assert 'data-select-all="targets"' in c.get(f"/files/{src}/panel").text
        r = c.post(f"/files/{src}/slice", data={"csrf": csrf_of(fp), "targets": ["P1S|0.4", "CORE One|0.4"],
                                                "material": "PETG"}, follow_redirects=False)
        assert r.status_code == 303
        assert sorted(j["model"] for j in jobs.slicing.for_source(src)) == ["CORE One", "P1S"]
    script = (Path(__file__).parent.parent / "app/web/static/js/files.js").read_text()
    assert 'document.addEventListener("change"' in script and 'hasAttribute("data-select-all")' in script
