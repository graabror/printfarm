"""Print quality (docs/features/slicing.md, "Print quality"): the intent per printer type, Adjust, the profiles
that fit a type, and the slicing service putting the settings on top of the profile.

The profile names are the real ones from OrcaSlicer 2.5.2, as the slicing service lists them per printer
(tests/fixtures/orca-process-names.json). The slicer is faked; the printers are simulated.
"""
from __future__ import annotations

import asyncio
import io
import json
import os
import stat
import sys
import time
import zipfile
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.db import Database
from app.domain import quality as Q
from app.domain.archive import Archive
from app.domain.slicing import (SliceService, SlicerClient, SlicerConfig, defaults_for, pick_filament, pick_process,
                                save_defaults)
from tests.test_projects import _stl
from tests.test_slicer_service import _profiles

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "slicer"))
from printfarm_slicer.orca import AdjustError, apply_adjust, parse_adjust  # noqa: E402
from printfarm_slicer.profiles import ProfileIndex  # noqa: E402
from printfarm_slicer.server import create_app as slicer_app  # noqa: E402

anyio = pytest.mark.anyio
FIX = json.loads((Path(__file__).parent / "fixtures" / "orca-process-names.json").read_text(encoding="utf-8"))


def names(t: str):
    return [FIX["names"][i] for i in FIX["types"][t]]


def res(t: str, intent: str):
    model, nz = t.rsplit(" ", 1)
    r = Q.resolve(names(t), model, float(nz), intent)
    return r.profile, r.adjust, r.minimums


# --- the mapping --------------------------------------------------------------------------------------------
@pytest.mark.parametrize("t,standard,fine,strong,fast", [
    ("P1S 0.4", "0.20mm Standard @BBL X1C", "0.12mm Fine @BBL X1C", "0.20mm Strength @BBL X1C", "0.24mm Draft @BBL X1C"),
    ("P1S 0.6", "0.30mm Standard @BBL X1C 0.6 nozzle", "0.18mm Standard @BBL X1C 0.6 nozzle",
     "0.30mm Strength @BBL X1C 0.6 nozzle", "0.36mm Standard @BBL X1C 0.6 nozzle"),
    ("P2S 0.4", "0.20mm Standard @BBL P2S", "0.12mm High Quality @BBL P2S", "0.20mm Standard @BBL P2S",
     "0.24mm Standard @BBL P2S"),
    ("H2D 0.4", "0.20mm Standard @BBL H2D", "0.12mm Fine @BBL H2D", "0.20mm Balanced Strength @BBL H2D",
     "0.24mm Standard @BBL H2D"),
    ("CORE One 0.4", "0.20mm SPEED @CORE One 0.4", "0.10mm FAST DETAIL @CORE One 0.4",
     "0.20mm STRUCTURAL @CORE One 0.4", "0.20mm SPEED @CORE One 0.4"),
    ("CORE One 0.6", "0.32mm SPEED @CORE One 0.6", "0.15mm STRUCTURAL @CORE One 0.6",
     "0.32mm STRUCTURAL @CORE One 0.6", "0.32mm SPEED @CORE One 0.6"),
    ("CORE One 0.8", "0.40mm QUALITY @CORE One 0.8", "0.30mm DETAIL @CORE One 0.8", "0.40mm QUALITY @CORE One 0.8",
     "0.55mm DRAFT @CORE One 0.8"),
    ("CORE One L 0.4", "0.20mm SPEED @CORE One L 0.4", "0.10mm FAST DETAIL @CORE One L 0.4",
     "0.20mm STRUCTURAL @CORE One L 0.4", "0.20mm SPEED @CORE One L 0.4"),
    ("XL 2T 0.4", "0.20mm Speed @Prusa XL 5T 0.4", "0.10mm FastDetail @Prusa XL 5T 0.4",
     "0.20mm Structural @Prusa XL 5T 0.4", "0.20mm Speed @Prusa XL 5T 0.4"),
])
def test_each_intent_picks_the_types_own_profile(t, standard, fine, strong, fast):
    assert [res(t, i)[0] for i in Q.INTENTS] == [standard, fine, strong, fast]


def test_what_the_profiles_lack_is_added_on_top():
    # Strong: at least 4 walls and 25 % infill, also where a Strength profile exists (it has more: 6 walls).
    for t in ("P1S 0.4", "P2S 0.4", "CORE One 0.4"):
        assert res(t, "strong")[2] == {"wall_loops": 4, "sparse_infill_density": 25}
    # Fast on Prusa 0.4: nothing faster than 0.20mm SPEED, so 0.24 mm layers on top (operator 2026-12-08).
    assert res("CORE One 0.4", "fast")[1] == {"layer_height": 0.24}
    assert res("XL 2T 0.4", "fast")[1] == {"layer_height": 0.24}
    assert res("P1S 0.4", "fast")[1] == {}  # 0.24mm Draft is already there
    assert res("H2S 0.8", "fast") == ("0.40mm Standard @BBL H2S 0.8 nozzle", {"layer_height": 0.48}, {})
    assert res("CORE One 0.4", "standard")[1:] == ({}, {})


def test_never_a_profile_of_another_maker_or_soluble():
    for t in FIX["types"]:
        model, nz = t.rsplit(" ", 1)
        for i in Q.INTENTS:
            p = res(t, i)[0]
            assert "MK3S" not in p and "soluble" not in p.lower(), (t, i, p)
            assert ("@BBL" in p) == (model in ("P1S", "P2S", "H2S", "H2D")), (t, i, p)


def test_fallbacks_when_no_profile_fits_the_intent():
    # The MINI has one profile per nozzle: every intent gets it, Fast thicker layers and Fine detail thinner ones
    # on top, so Fine is never Standard without a word (quality review L1).
    assert {res("MINI 0.4", i)[0] for i in Q.INTENTS} == {"0.20mm Standard @MINI"}
    assert res("MINI 0.4", "fine")[1] == {"layer_height": 0.12}
    assert res("MINI 0.6", "fine")[1] == {"layer_height": 0.18}
    # Where a finer profile exists, it is used as it is: CORE One 0.8 DETAIL (0.30) is finer than QUALITY (0.40).
    assert res("CORE One 0.8", "fine")[1] == {} and res("P1S 0.4", "fine")[1] == {}
    assert res("MINI 0.6", "standard")[0] == "0.20mm Standard @MINI 0.6"  # not the 0.4 profile "@MINI"
    # No own profile at all: nothing, so the slice job says so instead of using another maker's profile.
    assert Q.resolve(["0.20mm Quality @MK3S", "0.20mm Standard @BBL A1"][:1], "P1S", 0.4, "standard").profile is None
    assert Q.resolve([], "CORE One", 0.4, "fast").profile is None
    # The full-width "＠" in some OrcaSlicer versions counts as "@".
    assert Q.resolve(["0.20mm SPEED ＠CORE One 0.4", "0.20mm STRUCTURAL ＠CORE One 0.4"], "CORE One", 0.4,
                     "strong").profile == "0.20mm STRUCTURAL ＠CORE One 0.4"
    assert Q.resolve(["0.20mm Standard @BBL X1C"], "P1S", 0.4, "nonsense").intent == "standard"


def test_the_list_of_a_type_holds_only_its_own_profiles():
    own = Q.own_processes(names("H2S 0.4"), "H2S", 0.4)
    assert len(names("H2S 0.4")) > 150 and len(own) == 7 and all("@BBL H2S" in n for n in own)
    own = Q.own_processes(names("CORE One 0.4"), "CORE One", 0.4)
    assert len(own) == 7 and all(n.endswith("@CORE One 0.4") for n in own)  # not CORE One L, MK4S or 0.6
    assert Q.own_processes(["0.20mm Standard @MINI", "0.20mm Standard @MINI 0.6"], "MINI", 0.6) == \
        ["0.20mm Standard @MINI 0.6"]
    assert "My PETG fast" in Q.own_processes(["My PETG fast", "0.20mm SPEED @MK4S 0.4"], "CORE One", 0.4)


def test_the_default_process_is_the_types_own_for_every_nozzle():
    """Before 1.0.12 a Bambu with a 0.2, 0.6 or 0.8 nozzle got "0.20mm Quality @MK3S", a Prusa profile."""
    assert pick_process(names("P1S 0.6"), "P1S", 0.6) == "0.30mm Standard @BBL X1C 0.6 nozzle"
    assert pick_process(names("H2S 0.8"), "H2S", 0.8) == "0.40mm Standard @BBL H2S 0.8 nozzle"
    assert pick_process(names("CORE One 0.4"), "CORE One", 0.4) == "0.20mm SPEED @CORE One 0.4"


def test_filament_for_the_nozzle_and_borrowed_by_the_core_one_l():
    bambu = ["Bambu PETG Basic @BBL X1C", "Bambu PETG Basic @BBL X1C 0.8 nozzle", "Bambu PETG Basic @BBL X1C 0.2 nozzle"]
    assert pick_filament(bambu, "bambu", "PETG", "P1S", 0.6) == "Bambu PETG Basic @BBL X1C"
    assert pick_filament(bambu, "bambu", "PETG", "P1S", 0.8) == "Bambu PETG Basic @BBL X1C 0.8 nozzle"
    # OrcaSlicer 2.5.2 has only PLA for the CORE One L: it uses the CORE One's profiles.
    prusa = ["Generic PLA @Prusa CORE One", "Prusament PLA @CORE One", "Prusament PETG @CORE One",
             "Prusament PETG @CORE One 0.6", "Prusament PETG @MK4S"]
    assert pick_filament(prusa, "prusa", "PETG", "CORE One L", 0.4) == "Prusament PETG @CORE One"
    assert pick_filament(prusa, "prusa", "PETG", "CORE One L", 0.6) == "Prusament PETG @CORE One 0.6"


def test_defaults_per_type_and_the_ones_saved_per_model_before(tmp_path):
    db = Database(str(tmp_path / "db.sqlite3"))
    save_defaults(db, {"P1S": {"process": "0.20mm Standard @BBL X1C", "filament": {"PLA": "a", "PETG": "b"}},
                       "P1S 0.6": {"quality": "strong", "process": None, "filament": {"PETG": "c"}}}, "admin")
    from app.domain.slicing import load_defaults
    d = load_defaults(db)
    assert defaults_for(d, "P1S", 0.4) == {"process": "0.20mm Standard @BBL X1C", "filament": {"PLA": "a", "PETG": "b"}}
    assert defaults_for(d, "P1S", 0.6) == {"process": None, "quality": "strong", "filament": {"PLA": "a", "PETG": "c"}}


# --- Adjust -------------------------------------------------------------------------------------------------
def test_adjust_is_checked_and_the_users_numbers_win():
    assert Q.clean_adjust({"layer_height": "0,16", "wall_loops": "5", "brim": "", "enable_support": "0",
                           "other": "1"}) == {"layer_height": 0.16, "wall_loops": 5, "enable_support": 0}
    for bad in ({"wall_loops": "0"}, {"sparse_infill_density": "101"}, {"layer_height": "x"}, {"brim": "2"},
                {"wall_loops": "2.7"}, {"sparse_infill_density": "12,5"}):  # not cut to a whole number (review N1)
        with pytest.raises(Q.AdjustError):
            Q.clean_adjust(bad)
    strong = Q.Resolution("strong", "p", {}, dict(Q.STRONG_MIN))
    assert strong.as_payload({"wall_loops": 2}) == {"set": {"wall_loops": 2}, "min": {"sparse_infill_density": 25}}
    fast = Q.Resolution("fast", "p", {"layer_height": 0.24})
    assert fast.as_payload({"layer_height": 0.2}) == {"set": {"layer_height": 0.2}}
    assert Q.Resolution("standard", "p").as_payload({}) == {}


def test_adjusts_layer_height_must_fit_every_nozzle_in_use():
    """Quality review L2: the app refuses a layer height the slicer would change, and says the range."""
    assert Q.layer_range([0.4]) == (0.08, 0.3) and Q.layer_range([0.4, 0.6]) == (0.12, 0.3)
    assert Q.layer_range([0.2, 0.8]) is None and Q.layer_range([]) is None
    Q.check_layer({"layer_height": 0.24}, [0.4, 0.6])
    Q.check_layer({"wall_loops": 3}, [0.2, 0.8])  # no layer height: nothing to check
    with pytest.raises(Q.LayerError) as e:
        Q.check_layer({"layer_height": 0.9}, [0.4])
    assert e.value.limits == (0.08, 0.3)
    with pytest.raises(Q.LayerError) as e:
        Q.check_layer({"layer_height": 0.2}, [0.2, 0.8])
    assert e.value.limits is None


def test_the_service_refuses_what_the_app_never_sends_and_keeps_layers_within_the_nozzle():
    for bad in ('{"set": {"print_speed": 500}}', '{"min": {"layer_height": 0.1}}', '{"set": {"wall_loops": 0}}',
                '{"set": {"wall_loops": true}}', '{"x": {}}', "[1]", "{"):
        with pytest.raises(AdjustError):
            parse_adjust(bad)
    adj = parse_adjust('{"set": {"layer_height": 0.5, "brim": 0, "enable_support": 1, "sparse_infill_density": 40},'
                       ' "min": {"wall_loops": 4, "sparse_infill_density": 25}}')
    proc = {"layer_height": "0.2", "wall_loops": "6", "sparse_infill_density": "15%", "enable_support": "0"}
    done = apply_adjust(adj, proc, {"min_layer_height": ["0.08"], "max_layer_height": ["0.3"]})
    assert proc["layer_height"] == "0.3" and done["layer_height"] == "0.3"  # 0.5 is more than the nozzle allows
    assert proc["brim_type"] == "no_brim" and proc["enable_support"] == "1"
    assert proc["sparse_infill_density"] == "40%"  # set wins; the minimum of 25 % is met
    assert proc["wall_loops"] == "6" and "wall_loops" not in done  # the profile already has more


def test_files_that_are_not_profiles_are_not_listed(tmp_path):
    root = _profiles(tmp_path)
    (root / "BBL" / "filament" / "filament_id_map.json").write_text(json.dumps({"type": "filament", "GM004": {}}))
    (root / "BBL" / "filament" / "filaments_color_codes.json").write_text(json.dumps({"data": []}))
    idx = ProfileIndex([root])
    assert "filament_id_map" not in idx.by_name and "filaments_color_codes" not in idx.by_name
    assert idx.names("filament", printer="Bambu Lab P1S 0.4 nozzle") == ["Bambu PETG Basic @BBL X1C"]


# --- slicing with a print quality ---------------------------------------------------------------------------
FAKE_PROC = r'''#!/usr/bin/env python3
import json, sys, zipfile, os
a = sys.argv
out = a[a.index("--outputdir") + 1]; name = a[a.index("--export-3mf") + 1]
settings = a[a.index("--load-settings") + 1].split(";")
p = json.load(open(settings[1]))
with zipfile.ZipFile(os.path.join(out, name), "w") as z:
    z.writestr("Metadata/plate_1.gcode", "; fake\n")
    z.writestr("Metadata/process.json", json.dumps(p))
json.dump({"return_code": 0}, open(os.path.join(out, "result.json"), "w"))
'''


def test_the_service_puts_the_settings_on_top_of_the_profile(tmp_path):
    fake = tmp_path / "orca-slicer"
    fake.write_text(FAKE_PROC.replace("#!/usr/bin/env python3", "#!" + sys.executable))
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    os.environ["PRINTFARM_SLICER_DATADIR"] = str(tmp_path / "dd")
    app = slicer_app(binary=fake, profile_roots=[_profiles(tmp_path)], key="k", vendors=["BBL"],
                     user_profiles=tmp_path / "own")
    h = {"x-slicer-key": "k"}
    base = {"printer": "Bambu Lab P1S 0.4 nozzle", "process": "0.20mm Standard @BBL X1C",
            "filament": "Bambu PETG Basic @BBL X1C"}
    with TestClient(app) as c:
        bad = c.post("/slice", headers=h, files={"model": ("k.stl", b"solid x", "application/octet-stream")},
                     data={**base, "adjust": '{"set": {"print_speed": 900}}'})
        assert bad.status_code == 400 and bad.json()["detail"] == "bad_adjust"
        r = c.post("/slice", headers=h, files={"model": ("k.stl", b"solid x", "application/octet-stream")},
                   data={**base, "adjust": json.dumps({"set": {"brim": 1}, "min": {"wall_loops": 4}})})
        assert r.status_code == 202
        end = time.time() + 10
        while (s := c.get(f"/slice/{r.json()['id']}", headers=h).json())["state"] not in ("done", "failed"):
            assert time.time() < end
            time.sleep(0.05)
        assert s["state"] == "done" and s["info"]["adjusted"] == {"brim_type": "outer_only", "wall_loops": "4"}
        data = c.get(f"/slice/{s['id']}/result", headers=h).content
        proc = json.loads(zipfile.ZipFile(io.BytesIO(data)).read("Metadata/process.json"))
        assert proc["brim_type"] == "outer_only" and proc["wall_loops"] == "4" and proc["layer_height"] == "0.2"


@anyio
async def test_a_slice_job_sends_the_quality_and_an_old_service_fails_clearly(tmp_path):
    db = Database(str(tmp_path / "db.sqlite3"))
    archive = Archive(db, tmp_path / "files", max_file_bytes=10 ** 9)
    profiles = {"machine": ["Prusa CORE One 0.4 nozzle", "Prusa CORE One L 0.4 nozzle"],
                "process": names("CORE One 0.4"), "filament": ["Prusament PETG @CORE One"]}
    sent, info = [], {}

    async def handler(request):
        if request.url.path == "/profiles":
            kind = request.url.params["kind"]
            if kind == "filament" and request.url.params.get("printer") == "Prusa CORE One L 0.4 nozzle":
                return httpx.Response(200, json={"names": ["Prusament PLA @CORE One"], "user": []})
            return httpx.Response(200, json={"names": profiles[kind], "user": []})
        if request.method == "POST":
            sent.append((await request.aread()).decode("utf-8", "replace"))
            return httpx.Response(202, json={"id": f"r{len(sent)}"})
        return httpx.Response(200, json={"state": "done", "result_name": "x.bgcode", "info": info})
    client = SlicerClient(SlicerConfig("http://slicer", "k"), transport=httpx.MockTransport(handler))
    svc = SliceService(db, archive, client, vendor_of=lambda m: "prusa")
    src = archive.add(_stl(tmp_path / "cube.stl"), "cube.stl", "ola")
    jid = svc.create(src, model="CORE One L", nozzle=0.4, material="PETG", user="ola", intent="strong",
                     adjust={"brim": 1})
    other = svc.create(src, model="CORE One L", nozzle=0.4, material="PETG", user="ola", intent="fast")
    assert jid != other  # another quality is another slicing
    await svc.tick()
    job = svc.get(jid)
    # Its own STRUCTURAL profile with the minimums and the user's brim; PETG borrowed from the CORE One.
    assert job["process_profile"] == "0.20mm STRUCTURAL @CORE One L 0.4"
    assert job["filament_profile"] == "Prusament PETG @CORE One"
    assert json.loads(job["adjust_sent"]) == {"set": {"brim": 1}, "min": {"sparse_infill_density": 25, "wall_loops": 4}}
    assert '"min": {"sparse_infill_density": 25, "wall_loops": 4}' in sent[0]
    for _ in range(3):
        await svc.tick()
        if svc.get(jid)["state"] == "failed":
            break
    job = svc.get(jid)
    assert job["state"] == "failed" and job["error"] == "slicer_too_old"  # the service did not say "adjusted"


@anyio
async def test_the_types_default_quality_is_used_when_none_is_chosen(tmp_path):
    db = Database(str(tmp_path / "db.sqlite3"))
    archive = Archive(db, tmp_path / "files", max_file_bytes=10 ** 9)
    save_defaults(db, {"P1S 0.4": {"quality": "fine", "filament": {}}}, "admin")
    profiles = {"machine": ["Bambu Lab P1S 0.4 nozzle"], "process": names("P1S 0.4"),
                "filament": ["Bambu PLA Basic @BBL X1C"]}

    async def handler(request):
        if request.url.path == "/profiles":
            return httpx.Response(200, json={"names": profiles[request.url.params["kind"]], "user": []})
        return httpx.Response(202, json={"id": "r1"})
    client = SlicerClient(SlicerConfig("http://slicer", "k"), transport=httpx.MockTransport(handler))
    svc = SliceService(db, archive, client, vendor_of=lambda m: "bambu")
    src = archive.add(_stl(tmp_path / "cube.stl"), "cube.stl", "ola")
    jid = svc.create(src, model="P1S", nozzle=0.4, material="PLA", user="ola")
    await svc.tick()
    job = svc.get(jid)
    assert job["process_profile"] == "0.12mm Fine @BBL X1C" and job["adjust_sent"] is None
    assert job["quality"] is None  # it follows the default; a later change of the default is used next time


def test_slicing_resolve_shows_what_each_quality_gives(tmp_path):
    """GET /slicing/resolve on the slice form: only the farm's own types."""
    from app.adapters.registry import AdapterFactory
    from app.domain.jobs import JobService, JobServiceConfig
    from app.domain.manager import StatusManager
    from app.domain.status import PrintState
    from app.features import Features
    from app.web.app import create_app
    from tests.conftest import FAST, P1S, Services, login

    svc = Services(str(tmp_path / "db.sqlite3"))
    factory = AdapterFactory()
    manager = StatusManager([P1S], factory, backoff=FAST, watchdog_interval_s=0.05)
    factory.controls["p1s"].set_initial(state=PrintState.IDLE, nozzle_diameter=0.4, errors=[], job_name=None)
    jobs = JobService(svc.db, manager, JobServiceConfig(files_dir=tmp_path / "files", reconcile_interval_s=0.05),
                      audit=svc.auth.audit)
    profiles = {"machine": ["Bambu Lab P1S 0.4 nozzle"], "process": names("P1S 0.4")}

    def handler(request):
        return httpx.Response(200, json={"names": profiles.get(request.url.params["kind"], []), "user": []})
    client = SlicerClient(SlicerConfig("http://slicer", "k"), transport=httpx.MockTransport(handler))
    with TestClient(create_app(manager, svc.auth, svc.repo, jobs=jobs, slicer=client)) as c:
        Features(svc.db).set("slicing", True, "admin")
        login(c)
        end = time.time() + 3
        while time.time() < end and not manager.view("p1s")["fields"]["nozzle_diameter"]["known"]:
            time.sleep(0.05)
        data = c.get("/slicing/resolve?t=P1S|0.4&t=X1E|0.4").json()
        [t] = data["types"]  # X1E is not in the farm
        assert t["label"] == "P1S 0.4" and t["res"]["strong"] == \
            "0.20mm Strength @BBL X1C + at least 25 % infill · at least 4 walls"
        assert t["res"]["standard"] == t["default_text"] == "0.20mm Standard @BBL X1C"
