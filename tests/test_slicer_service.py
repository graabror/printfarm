"""printfarm-slicer (docs/features/slicing.md, part 4a): profiles, queue and HTTP interface, with a fake slicer.
"""
from __future__ import annotations

import json
import os
import stat
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "slicer"))
from printfarm_slicer.profiles import ProfileError, ProfileIndex  # noqa: E402
from printfarm_slicer.server import create_app  # noqa: E402


def _profiles(root: Path) -> Path:
    base = root / "profiles" / "BBL"
    for kind, items in {
        "machine": [{"name": "fdm_common", "instantiation": "false", "bed": "x"},
                    {"name": "P1S tpl start", "instantiation": "false", "machine_start_gcode": "G28"},
                    {"name": "Bambu Lab P1S 0.4 nozzle", "inherits": "fdm_common", "include": "['P1S tpl start']",
                     "nozzle_diameter": ["0.4"], "instantiation": "true"}],
        "process": [{"name": "proc_base", "instantiation": "false", "layer_height": "0.2"},
                    {"name": "0.20mm Standard @BBL X1C", "inherits": "proc_base", "instantiation": "true",
                     "compatible_printers": ["Bambu Lab P1S 0.4 nozzle"]},
                    {"name": "0.20mm Standard @BBL A1", "inherits": "proc_base", "instantiation": "true",
                     "compatible_printers": ["Bambu Lab A1 0.4 nozzle"]}],
        "filament": [{"name": "Bambu PETG Basic @base", "instantiation": "false", "filament_type": ["PETG"]},
                     {"name": "Bambu PETG Basic @BBL X1C", "inherits": "Bambu PETG Basic @base",
                      "instantiation": "true", "compatible_printers": ["Bambu Lab P1S 0.4 nozzle"]}],
    }.items():
        (base / kind).mkdir(parents=True)
        for d in items:
            (base / kind / f"{d['name']}.json").write_text(json.dumps(d))
    return root / "profiles"


FAKE = r'''#!/usr/bin/env python3
import json, sys, zipfile, os
a = sys.argv
out = a[a.index("--outputdir") + 1]; name = a[a.index("--export-3mf") + 1]
model = a[-1]
if "toobig" in model and "--slice" in a:  # a project export (without --slice) still works
    json.dump({"error_string": "Object is outside the plate", "return_code": -50}, open(os.path.join(out, "result.json"), "w"))
    print("[error] Object is outside the plate"); sys.exit(255)
settings = a[a.index("--load-settings") + 1].split(";")
m = json.load(open(settings[0]))
with zipfile.ZipFile(os.path.join(out, name), "w") as z:
    z.writestr("Metadata/plate_1.gcode", "; fake\n")
    z.writestr("Metadata/used.json", json.dumps({"machine": m["name"], "start": m.get("machine_start_gcode"), "args": a[1:]}))
json.dump({"return_code": 0}, open(os.path.join(out, "result.json"), "w"))
'''


@pytest.fixture
def slicer(tmp_path):
    roots = [_profiles(tmp_path)]
    fake = tmp_path / "orca-slicer"
    fake.write_text(FAKE.replace("#!/usr/bin/env python3", "#!" + sys.executable))
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    os.environ["PRINTFARM_SLICER_DATADIR"] = str(tmp_path / "dd")
    app = create_app(binary=fake, profile_roots=roots, key="k", vendors=["BBL"], user_profiles=tmp_path / "egne")
    with TestClient(app) as c:
        yield c


H = {"x-slicer-key": "k"}


def _wait(c, jid):
    end = time.time() + 10
    while time.time() < end:
        s = c.get(f"/slice/{jid}", headers=H).json()
        if s["state"] in ("done", "failed"):
            return s
        time.sleep(0.05)
    raise AssertionError("slicing ble ikke ferdig")


def test_profiles_are_flattened_with_includes_and_filtered_per_printer(tmp_path):
    idx = ProfileIndex([_profiles(tmp_path)])
    m = idx.resolve("Bambu Lab P1S 0.4 nozzle", "machine")
    assert m["bed"] == "x" and m["machine_start_gcode"] == "G28" and "inherits" not in m and "include" not in m
    assert idx.names("machine") == ["Bambu Lab P1S 0.4 nozzle"]  # templates and bases cannot be chosen
    assert idx.names("process", printer="Bambu Lab P1S 0.4 nozzle") == ["0.20mm Standard @BBL X1C"]
    assert idx.names("filament", printer="Bambu Lab P1S 0.4 nozzle") == ["Bambu PETG Basic @BBL X1C"]
    with pytest.raises(ProfileError):
        idx.resolve("finnes ikke")


def test_slice_roundtrip_and_key(slicer):
    c = slicer
    assert c.get("/health").status_code == 401
    assert c.get("/health", headers=H).json()["profiles"] == 8
    r = c.post("/slice", headers=H, files={"model": ("kube.stl", b"solid x", "application/octet-stream")},
               data={"printer": "Bambu Lab P1S 0.4 nozzle", "process": "0.20mm Standard @BBL X1C",
                     "filament": "Bambu PETG Basic @BBL X1C", "bed_type": "Textured PEI Plate"})
    assert r.status_code == 202
    s = _wait(c, r.json()["id"])
    assert s["state"] == "done" and s["result_name"] == "kube.gcode.3mf"
    assert set(s["info"]["checksums"]) == {"printer", "process", "filament"}
    data = c.get(f"/slice/{s['id']}/result", headers=H).content
    import io
    import zipfile
    used = json.loads(zipfile.ZipFile(io.BytesIO(data)).read("Metadata/used.json"))
    assert used["machine"] == "Bambu Lab P1S 0.4 nozzle" and used["start"] == "G28"
    assert "--arrange" in used["args"] and "--slice" in used["args"] and "--allow-rotations" in used["args"]


def test_slicer_error_is_explained(slicer):
    c = slicer
    r = c.post("/slice", headers=H, files={"model": ("toobig.stl", b"x", "application/octet-stream")},
               data={"printer": "Bambu Lab P1S 0.4 nozzle", "process": "0.20mm Standard @BBL X1C",
                     "filament": "Bambu PETG Basic @BBL X1C"})
    s = _wait(c, r.json()["id"])
    assert s["state"] == "failed" and s["error"] == "too_large" and "outside" in s["detail"]
    r = c.post("/slice", headers=H, files={"model": ("kube.stl", b"x", "application/octet-stream")},
               data={"printer": "Finnes ikke", "filament": "Bambu PETG Basic @BBL X1C"})
    assert _wait(c, r.json()["id"])["error"] == "profile_missing"
    assert c.post("/slice", headers=H, files={"model": ("virus.exe", b"x", "application/octet-stream")},
                  data={"printer": "a", "filament": "b"}).status_code == 400


def test_slicing_from_scratch_without_process_profile_is_explained(slicer):
    """A model sliced from scratch needs a process profile: a clear code, not an internal error."""
    c = slicer
    r = c.post("/slice", headers=H, files={"model": ("kube.stl", b"x", "application/octet-stream")},
               data={"printer": "Bambu Lab P1S 0.4 nozzle", "filament": "Bambu PETG Basic @BBL X1C"})
    s = _wait(c, r.json()["id"])
    assert s["state"] == "failed" and s["error"] == "no_process_profile"


def test_failed_slicing_keeps_a_project_without_slicing_or_arranging(slicer):
    """manual-slicing.md, A1: the same profiles, no --slice and no --arrange (tried with Orca 2.5.2)."""
    import io
    import zipfile
    c = slicer
    r = c.post("/slice", headers=H, files={"model": ("toobig.stl", b"x", "application/octet-stream")},
               data={"printer": "Bambu Lab P1S 0.4 nozzle", "process": "0.20mm Standard @BBL X1C",
                     "filament": "Bambu PETG Basic @BBL X1C"})
    s = _wait(c, r.json()["id"])
    assert s["state"] == "failed" and s["project"] is True
    data = c.get(f"/slice/{s['id']}/project", headers=H)
    assert data.status_code == 200 and "toobig.3mf" in data.headers["content-disposition"]
    args = json.loads(zipfile.ZipFile(io.BytesIO(data.content)).read("Metadata/used.json"))["args"]
    assert "--slice" not in args and "--arrange" not in args and "--load-filaments" in args
    assert any(";" in x for x in args)  # printer and process both loaded
    assert c.get(f"/slice/{s['id']}/project").status_code == 401
    r = c.post("/slice", headers=H, files={"model": ("kube.stl", b"x", "application/octet-stream")},
               data={"printer": "Finnes ikke", "filament": "Bambu PETG Basic @BBL X1C"})
    s = _wait(c, r.json()["id"])
    assert s["project"] is False and c.get(f"/slice/{s['id']}/project", headers=H).status_code == 404


def test_own_profiles_are_locked(slicer):
    """Part 4d: own profiles are uploaded, can be chosen, and cannot be changed under the same name."""
    c = slicer
    prof = {"type": "filament", "name": "Min PETG", "inherits": "Bambu PETG Basic @BBL X1C", "nozzle_temperature": ["245"]}
    r = c.post("/profiles", headers=H, files={"file": ("min.json", json.dumps(prof).encode(), "application/json")})
    assert r.status_code == 200 and r.json()["new"] and r.json()["kind"] == "filament"
    names = c.get("/profiles", headers=H, params={"kind": "filament", "printer": "Bambu Lab P1S 0.4 nozzle"}).json()
    assert "Min PETG" in names["names"] and names["user"] == ["Min PETG"]
    same = c.post("/profiles", headers=H, files={"file": ("min.json", json.dumps(prof).encode(), "application/json")})
    assert same.status_code == 200 and not same.json()["new"]
    changed = {**prof, "nozzle_temperature": ["250"]}
    assert c.post("/profiles", headers=H, files={"file": ("m.json", json.dumps(changed).encode())}).status_code == 409
    sysname = {"type": "filament", "name": "Bambu PETG Basic @BBL X1C"}
    assert c.post("/profiles", headers=H, files={"file": ("s.json", json.dumps(sysname).encode())}).status_code == 409


# Messages as OrcaSlicer 2.5.2 writes them in result.json (cli_errors in src/OrcaSlicer.cpp).
ORCA_MESSAGES = {
    "Slicing time of a certain plate exceeds the limit. Please simplify the model or use a larger slicing layer height.": "too_complex",
    "Triangle count of single plate exceeds the limit. Please simplify the model and try to upload again.": "too_complex",
    "Out of memory during slicing. Please upload a model with lower geometry resolution and try again.": "too_complex",
    "Some objects are located over the boundary of the heated bed.": "partly_outside",
    "The selected printer's bed size is smaller than the bed size used in the print profile.": "too_large",
    "The plate has nothing to slice: it is empty, or no object on it is both printable and fully inside the print volume.": "not_inside",
    "No object is fully inside the print volume. Arrange ran without rotations.": "not_inside",
    "An error occurred when auto-arranging object(s).": "arrange_failed",
    "An error occurred when auto-orienting object(s).": "orient_failed",
    "Object conflicts were detected. Please verify the slicing of all plates in Orca Slicer before uploading.": "collision",
    "Some slicing parameters cannot work with Spiral Vase mode. Please solve the issue in Orca Slicer before uploading.": "spiral_vase",
    "Unsupported 3MF version. Please make sure the 3MF file was created with the official version of Bambu Studio, not a beta version.": "file_version",
    "The input model file to the slicer can not be parsed.": "model_unreadable",
    "The selected printer is not compatible with the 3mf.": "printer_incompatible",
    "There are some incorrect slicing parameters in the 3mf. Please verify the slicing of all plates in Orca Slicer before uploading.": "invalid_settings",
    "Filaments are not compatible with the plate type. Please verify the slicing of all plates in Orca Slicer before uploading.": "plate_type",
    "Failed slicing the model. Please verify the slicing of all plates on Orca Slicer before uploading.": None,
}


@pytest.mark.parametrize("message,code", list(ORCA_MESSAGES.items()))
def test_orca_messages_get_a_code(message, code):
    from printfarm_slicer.orca import _hint
    assert _hint(message) == code


def test_detail_adds_reason_from_log_and_hides_paths(tmp_path):
    from printfarm_slicer.orca import _detail
    generic = "There are some incorrect slicing parameters in the 3mf. Please verify the slicing of all plates in Orca Slicer before uploading."
    log = f"loading {tmp_path}/kube.stl\nSome objects are too tall and cannot be printed without extruder collisions.\n"
    d = _detail(generic, log, tmp_path)
    assert d.startswith("There are some") and "too tall" in d and str(tmp_path) not in d
    assert _detail(f"Unable to open {tmp_path}/out/x.3mf", "", tmp_path) == "Unable to open out/x.3mf"


# --- OrcaSlicer is fetched at the first start (the image for ghcr.io) -------------------------------------
def _appimage_and_spec(tmp_path, content=b"AppImage-innhold"):
    import hashlib
    return content, {"version": "2.5.2", "name": "Orca.AppImage", "url": "https://example.invalid/Orca.AppImage",
                     "size": len(content), "sha256": hashlib.sha256(content).hexdigest()}


def _fake_extract(appimage, into):
    root = into / "squashfs-root" / "bin"
    root.mkdir(parents=True)
    (root / "orca-slicer").write_bytes(appimage.read_bytes())
    return into / "squashfs-root"


def test_orca_is_downloaded_checked_and_unpacked(tmp_path):
    from printfarm_slicer.install import OrcaInstall
    content, spec = _appimage_and_spec(tmp_path)
    calls = []

    def download(url, dest, progress):
        calls.append(url)
        dest.write_bytes(content)
        progress(len(content))

    inst = OrcaInstall(spec, tmp_path / "data" / "orcaslicer-app" / "2.5.2", download=download, extract=_fake_extract)
    assert inst.state == "missing"
    inst.run()
    assert inst.state == "ready" and calls == [spec["url"]] and inst.view()["done"] == len(content)
    assert inst.binary.read_bytes() == content
    assert sorted(p.name for p in (tmp_path / "data" / "orcaslicer-app").iterdir()) == ["2.5.2"]  # no leftovers
    again = OrcaInstall(spec, inst.app_dir, download=download, extract=_fake_extract)
    assert again.state == "ready"
    again.run()
    assert calls == [spec["url"]]  # fetched only once


def test_orca_with_wrong_checksum_is_refused(tmp_path):
    from printfarm_slicer.install import OrcaInstall
    _content, spec = _appimage_and_spec(tmp_path)
    inst = OrcaInstall(spec, tmp_path / "data" / "orcaslicer-app" / "2.5.2",
                       download=lambda u, d, p: d.write_bytes(b"x" * spec["size"]), extract=_fake_extract)
    inst.run()
    assert inst.state == "failed" and "checksum" in inst.error and not inst.app_dir.exists()


def test_orca_placed_by_hand_is_used_without_network(tmp_path):
    from printfarm_slicer.install import OrcaInstall
    content, spec = _appimage_and_spec(tmp_path)
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / spec["name"]).write_bytes(content)  # ./slicer-data/<AppImage> on the host

    def no_network(*_a):
        raise AssertionError("skal ikke laste ned")

    inst = OrcaInstall(spec, tmp_path / "data" / "orcaslicer-app" / "2.5.2", download=no_network, extract=_fake_extract)
    inst.run()
    assert inst.state == "ready" and inst.binary.read_bytes() == content


def test_slicer_says_orca_is_missing_until_installed(tmp_path):
    from printfarm_slicer.install import OrcaInstall
    content, spec = _appimage_and_spec(tmp_path)
    fake = tmp_path / "orca-slicer"
    fake.write_text(FAKE.replace("#!/usr/bin/env python3", "#!" + sys.executable))
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    os.environ["PRINTFARM_SLICER_DATADIR"] = str(tmp_path / "dd")
    inst = OrcaInstall(spec, tmp_path / "data" / "orcaslicer-app" / "2.5.2",
                       download=lambda u, d, p: d.write_bytes(content), extract=_fake_extract)
    inst.start = lambda: None  # started by hand below
    app = create_app(binary=fake, profile_roots=[_profiles(tmp_path)], key="k", vendors=["BBL"],
                     user_profiles=tmp_path / "egne", installer=inst)
    with TestClient(app) as c:
        h = c.get("/health", headers=H).json()
        assert h["ok"] is False and h["orca"]["state"] == "missing" and h["slicer"] is None
        r = c.post("/slice", headers=H, files={"model": ("kube.stl", b"solid", "application/octet-stream")},
                   data={"printer": "Bambu Lab P1S 0.4 nozzle", "filament": "Bambu PETG Basic @BBL X1C"})
        assert r.status_code == 503 and r.json()["detail"] == "orca_missing"
        inst.run()
        h = c.get("/health", headers=H).json()
        assert h["ok"] is True and h["orca"]["state"] == "ready"


def test_app_explains_orca_missing():
    import httpx
    from app.domain.slicing import orca_missing
    req = httpx.Request("POST", "http://slicer/slice")
    err = httpx.HTTPStatusError("x", request=req, response=httpx.Response(503, json={"detail": "orca_missing"}, request=req))
    assert orca_missing(err)
    other = httpx.HTTPStatusError("x", request=req, response=httpx.Response(503, text="nede", request=req))
    assert not orca_missing(other) and not orca_missing(httpx.ConnectError("x"))
