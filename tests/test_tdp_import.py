"""TDP packages from TDP Builder (app/domain/tdp.py): import, checks, and the tdp block in a quality record.

The package here is built the way TDP Builder writes it (manifest.json canonical, PACKAGE.sha256, files in numbered
folders, authorisations/*.json outside the package hash). Simulator printers only (CLAUDE.md)."""
from __future__ import annotations

import hashlib
import io
import json
import zipfile

from app.domain.records import check_sums
from app.domain.tdp import TdpError, read_package
from app.domain.status import PrintState
from tests.conftest import csrf_of, login
from tests.fakes import files
from tests.test_records import OP, _feature_on, _print, _record, _send, _start, _wait, web  # noqa: F401

PKG_ID = "0e0e0e0e-1111-4222-8333-444444444444"


def tdp_zip(tmp, sliced: bytes, *, name="Test Rod", version=1, tamper=False, bad_hash=False, decision=True,
            folder=True) -> bytes:
    sha = hashlib.sha256(sliced).hexdigest()
    drawing = b"%PDF-1.4\n% drawing\n%%EOF\n"
    arts = [{"path": "04_Manufacturing/Test Rod_PETG.gcode.3mf", "sha256": sha, "size": len(sliced),
             "original_name": "Test Rod_PETG.gcode.3mf", "type": "sliced"},
            {"path": "02_Requirements/Drawing.pdf", "sha256": hashlib.sha256(drawing).hexdigest(),
             "size": len(drawing), "original_name": "Drawing.pdf", "type": "drawing"}]
    manifest = {"manifest_schema": "tdp-builder-manifest/1", "package_id": PKG_ID, "package_version": version,
                "project": {"name": name}, "state": "Released", "artifacts": arts, "data_files": [],
                "variants": [{"variant_id": "V001", "label": "Test Rod_PETG", "printer_model": "Bambu Lab P1S",
                              "nozzle": "0.4", "material": "PETG", "sliced_file": arts[0]["path"],
                              "sliced_sha256": sha,
                              "plates": [{"plate": 1, "items": [{"internal_id": "P-0001", "object": "Test Rod.STL",
                                                                 "count": 1}]}],
                              "authorisation_at_release": {"authorisation": "Not authorised", "decided_by": ""}}]}
    raw = (json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False) + "\n").encode()
    phash = hashlib.sha256(raw).hexdigest()
    pre = f"TDP_{name.replace(' ', '_')}_v{version}/" if folder else ""
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(pre + "manifest.json", raw)
        z.writestr(pre + "PACKAGE.sha256", ("0" * 64 if bad_hash else phash) + "  manifest.json\n")
        z.writestr(pre + arts[0]["path"], sliced + (b"; changed\n" if tamper else b""))
        z.writestr(pre + arts[1]["path"], drawing)
        if decision:
            z.writestr(pre + "authorisations/A0001_V001.json", json.dumps(
                {"type": "authorisation", "package_id": PKG_ID, "variant_id": "V001",
                 "decision": "Approved for qualification", "time": "2026-12-11T09:08:25Z",
                 "acknowledgement": {"name": "S.Eng 1"}}))
    return buf.getvalue()


def _import(c, data: bytes, name="TDP_Test_Rod_v1.zip"):
    page = c.get("/files/tdp")
    return c.post("/files/tdp/import", data={"csrf": csrf_of(page.text)},
                  files={"file": (name, data, "application/zip")})


def test_read_package_checks_every_file(tmp_path):
    sliced = files.bambu_3mf(tmp_path / "a.gcode.3mf").read_bytes()
    for kw, key in (({"tamper": True}, "tdp.err.changed"), ({"bad_hash": True}, "tdp.err.package_hash")):
        p = tmp_path / "x.zip"
        p.write_bytes(tdp_zip(tmp_path, sliced, **kw))
        try:
            read_package(p)
        except TdpError as exc:
            assert exc.key == key
        else:
            raise AssertionError(kw)
    p.write_bytes(tdp_zip(tmp_path, sliced, folder=False))
    pkg = read_package(p)
    assert pkg["prefix"] == "" and pkg["decisions"]["V001"]["decision"] == "Approved for qualification"
    p.write_bytes(b"not a zip")
    try:
        read_package(p)
    except TdpError as exc:
        assert exc.key == "tdp.err.not_zip"


def test_import_then_record_carries_the_tdp_block(web):
    svc, factory, jobs, c, tmp, rec = web
    sliced = files.bambu_3mf(tmp / "in.gcode.3mf").read_bytes()
    sha = hashlib.sha256(sliced).hexdigest()
    with c:
        login(c, *OP)
        assert c.get("/files/tdp").status_code == 404  # part of the Quality records feature, off by default
        _feature_on(c, svc.db)
        # a changed package: nothing imported
        r = _import(c, tdp_zip(tmp, sliced, tamper=True))
        assert r.status_code == 400 and "differs from the manifest" in r.text
        assert svc.db.one("SELECT COUNT(*) AS n FROM tdp_links")["n"] == 0
        assert svc.db.one("SELECT COUNT(*) AS n FROM files")["n"] == 0
        # the real package
        r = _import(c, tdp_zip(tmp, sliced))
        assert r.status_code == 200 and "Test Rod v1: 1 sliced file(s) imported" in r.text, r.text
        f = svc.db.one("SELECT * FROM files WHERE sha256 = ?", (sha,))
        folder = svc.db.one("SELECT f.name, p.name AS parent FROM folders f JOIN folders p ON p.id = f.parent_id "
                            "WHERE f.id = ?", (f["folder_id"],))
        assert (folder["parent"], folder["name"]) == ("TDP", "Test Rod v1")
        assert f["original_name"] == "Test Rod_PETG.gcode.3mf"
        link = svc.db.one("SELECT * FROM tdp_links")
        assert (link["variant_id"], link["decision"], link["decision_by"]) == ("V001", "Approved for qualification", "S.Eng 1")
        assert json.loads(link["parts"]) == ["P-0001"]
        assert "Test Rod v1" in c.get(f"/files/{f['id']}").text
        # importing again changes nothing
        assert _import(c, tdp_zip(tmp, sliced)).status_code == 200
        assert svc.db.one("SELECT COUNT(*) AS n FROM tdp_links")["n"] == 1
        # print it with a quality record (simulator)
        d, rid = _send(c, f["id"], "p1s")
        jid = _start(c, jobs, rid)
        r = _record(rec, jid)
        root = rec.folder(r)
        data = json.loads((root / "record.json").read_text(encoding="utf-8"))
        assert data["format"] == "printfarm-quality-record/2"
        assert data["tdp"][0]["variant_id"] == "V001" and data["tdp"][0]["sliced_sha256"] == sha
        _print(factory.controls["p1s"])
        _wait(lambda: rec.get(r["id"])["state"] == "awaiting_inspection", msg="awaiting")
        page = c.get(f"/records/{r['id']}")
        assert "TDP package" in page.text and "Test Rod v1" in page.text
        rec.verdict(r["id"], "approved", "ola")
        data = json.loads((root / "record.json").read_text(encoding="utf-8"))
        assert data["inspection"]["verdict"] == "approved" and data["tdp"][0]["package_hash"] == link["package_hash"]
        assert check_sums(root) == []
        z = c.get(f"/records/{r['id']}/folder.zip")
        with zipfile.ZipFile(io.BytesIO(z.content)) as zz:
            names = zz.namelist()
            assert any(n.endswith("/record.json") for n in names) and any(n.endswith("/SHA256SUMS") for n in names)
        lst = c.get("/files/tdp").text
        assert "Qualified" in lst and "zip for TDP Builder" in lst


def test_viewer_cannot_import(web):
    svc, factory, jobs, c, tmp, rec = web
    sliced = files.bambu_3mf(tmp / "in.gcode.3mf").read_bytes()
    with c:
        _feature_on(c, svc.db)
        svc.auth.create_user("vera", "viewer-passord-1", "viewer")
        login(c, "vera", "viewer-passord-1")
        page = c.get("/files/tdp")
        assert page.status_code == 200 and "Check and import" not in page.text
        r = c.post("/files/tdp/import", data={"csrf": csrf_of(page.text) or "x"},
                   files={"file": ("p.zip", tdp_zip(tmp, sliced), "application/zip")})
        assert r.status_code == 403
