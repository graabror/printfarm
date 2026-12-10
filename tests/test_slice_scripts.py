"""A post-processing script in a 3MF project is taken out of the copy sent to the slicer (quality review
2026-12-10): OrcaSlicer 2.5.2's command line refuses such a project, and a later version might run the script.
The stored original is never changed. The slicer is faked; no printer is involved.
"""
from __future__ import annotations

import hashlib
import io
import json
import zipfile
from pathlib import Path

import httpx
import pytest

from app.db import Database
from app.domain.archive import Archive
from app.domain.slicing import SliceService, SlicerClient, SlicerConfig, without_scripts

anyio = pytest.mark.anyio
SCRIPT = "/usr/local/bin/clean-gcode.py"
MODEL_SETTINGS = ('<?xml version="1.0" encoding="UTF-8"?>\n<config>\n  <object id="2">\n'
                  '    <metadata key="name" value="lid"/>\n'
                  f'    <metadata key="post_process" value="{SCRIPT}"/>\n  </object>\n</config>\n')


def _project(path: Path, *, script: bool = True, config: str = None) -> Path:
    cfg = {"printer_model": "Bambu Lab P1S", "layer_height": "0.16", "post_process": [SCRIPT] if script else []}
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("3D/3dmodel.model", "<model><vertex x='0'/></model>")
        z.writestr("Metadata/project_settings.config", config if config is not None else json.dumps(cfg, indent=4))
        z.writestr("Metadata/model_settings.config", MODEL_SETTINGS if script else "<config/>")
        z.writestr("Metadata/plate_1.png", b"\x89PNG not really")
    return path


def _model_part(body: bytes, content_type: str) -> bytes:
    boundary = content_type.split("boundary=")[1].encode()
    for part in body.split(b"--" + boundary):
        head, _, data = part.partition(b"\r\n\r\n")
        if b'name="model"' in head:
            return data[:-2] if data.endswith(b"\r\n") else data
    raise AssertionError("no model in the request")


def _service(tmp_path: Path):
    db = Database(str(tmp_path / "db.sqlite3"))
    archive = Archive(db, tmp_path / "files", max_file_bytes=10 ** 9)
    names = {"machine": ["Bambu Lab P1S 0.4 nozzle"], "process": ["0.20mm Standard @BBL X1C"],
             "filament": ["Bambu PLA Basic @BBL X1C"]}
    sent = {}

    async def handler(request):
        if request.url.path == "/profiles":
            return httpx.Response(200, json={"names": names[request.url.params["kind"]], "user": []})
        if request.method == "POST":
            sent["zip"] = _model_part(await request.aread(), request.headers["content-type"])
            return httpx.Response(202, json={"id": "r1"})
        return httpx.Response(200, json={"state": "slicing"})
    client = SlicerClient(SlicerConfig("http://slicer", "k"), transport=httpx.MockTransport(handler))
    svc = SliceService(db, archive, client, vendor_of=lambda m: "bambu")
    events = []
    svc.log_event = events.append
    return svc, archive, sent, events


def _sha(path: Path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


@anyio
async def test_the_script_is_taken_out_of_what_the_slicer_gets_and_the_original_is_kept(tmp_path):
    svc, archive, sent, events = _service(tmp_path)
    src = archive.get(archive.add(_project(tmp_path / "lid.3mf"), "lid.3mf", "ola"))
    before = _sha(src["stored_path"])
    jid = svc.create(src["id"], model="P1S", nozzle=0.4, material="PLA", user="ola")
    await svc.tick()
    assert svc.get(jid)["state"] == "sent"
    with zipfile.ZipFile(io.BytesIO(sent["zip"])) as z:
        cfg = json.loads(z.read("Metadata/project_settings.config"))
        assert cfg["post_process"] == [] and cfg["layer_height"] == "0.16"
        assert SCRIPT not in z.read("Metadata/model_settings.config").decode()
        assert '<metadata key="post_process" value=""/>' in z.read("Metadata/model_settings.config").decode()
        # Everything else is as it was, byte for byte.
        with zipfile.ZipFile(src["stored_path"]) as orig:
            assert z.namelist() == orig.namelist()
            for name in ("3D/3dmodel.model", "Metadata/plate_1.png"):
                assert z.read(name) == orig.read(name)
    # The stored original is untouched, and no copy is left behind.
    assert _sha(src["stored_path"]) == before
    assert not list(Path(archive.files_dir).glob("pf-noscript-*"))
    assert [(m.key, m.params["job"]) for m in events] == [("log.ev.slice_script_removed", jid)]


@anyio
async def test_a_project_without_a_script_is_sent_as_it_is(tmp_path):
    svc, archive, sent, events = _service(tmp_path)
    src = archive.get(archive.add(_project(tmp_path / "lid.3mf", script=False), "lid.3mf", "ola"))
    svc.create(src["id"], model="P1S", nozzle=0.4, material="PLA", user="ola")
    await svc.tick()
    assert sent["zip"] == Path(src["stored_path"]).read_bytes()
    assert events == []


@anyio
async def test_a_malformed_settings_file_is_sliced_as_before(tmp_path):
    svc, archive, sent, events = _service(tmp_path)
    p = _project(tmp_path / "lid.3mf", script=False, config='{"post_process": ["x.py"], broken')
    src = archive.get(archive.add(p, "lid.3mf", "ola"))
    jid = svc.create(src["id"], model="P1S", nozzle=0.4, material="PLA", user="ola")
    await svc.tick()
    assert svc.get(jid)["state"] == "sent"
    assert sent["zip"] == Path(src["stored_path"]).read_bytes() and events == []


def test_files_that_are_not_projects_are_left_alone(tmp_path):
    not_zip = tmp_path / "x.3mf"
    not_zip.write_bytes(b"not a zip")
    assert without_scripts(not_zip, tmp_path) is None
    assert without_scripts(tmp_path / "gone.3mf", tmp_path) is None
    # A script only in the per-object settings is removed too.
    p = tmp_path / "obj.3mf"
    with zipfile.ZipFile(p, "w") as z:
        z.writestr("Metadata/model_settings.config", MODEL_SETTINGS)
    out = without_scripts(p, tmp_path)
    with zipfile.ZipFile(out) as z:
        assert SCRIPT not in z.read("Metadata/model_settings.config").decode()


def test_the_event_text_is_there():
    texts = json.loads((Path(__file__).resolve().parents[1] / "app/web/i18n/en.json").read_text())
    assert "{name}" in texts["log.ev.slice_script_removed"]
