"""scripts/fetch_feedback.py keeps reports from several installations apart: each installation numbers its reports
from 1, so a report is kept under its source and id (``farm-38``, ``demo-1``), and the reports fetched before
sources existed are read as the source farm."""
from __future__ import annotations

import io
import json
import sys
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import fetch_feedback as ff  # noqa: E402


@pytest.fixture
def box(tmp_path, monkeypatch):
    monkeypatch.setattr(ff, "BETA", tmp_path)
    monkeypatch.setattr(ff, "INBOX", tmp_path / "incoming")
    monkeypatch.setattr(ff, "SEEN", tmp_path / "incoming" / "fetched.json")
    monkeypatch.setattr(ff, "SOURCES", tmp_path / "sources.json")
    (tmp_path / "incoming").mkdir()
    return tmp_path


def _zip(exported: str, *reports: dict) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr("feedback.json", json.dumps({"exported_at": exported, "app_version": "1.0.18",
                                                "reports": list(reports)}))
    return buf.getvalue()


def _report(rid: int, at: str, text: str) -> dict:
    return {"id": rid, "at": at, "kind": "bug", "text": text, "created_by": "someone", "app_version": "1.0.18",
            "page": "/"}


def test_two_installations_with_the_same_numbers_live_in_one_list(box):
    ff.import_zip(_zip("2026-12-10T10:00:00", _report(1, "2026-12-10T09:00:00", "farm one"),
                       _report(2, "2026-12-10T09:30:00", "farm two")), "farm")
    ff.import_zip(_zip("2026-12-10T11:00:00", _report(1, "2026-12-10T10:30:00", "demo one")), "demo")
    seen = json.loads(ff.SEEN.read_text(encoding="utf-8"))["reports"]
    assert set(seen) == {"farm-1", "farm-2", "demo-1"}
    assert seen["demo-1"]["text"] == "demo one" and seen["demo-1"]["source"] == "demo"
    assert (box / "incoming" / "2026-12-10-1100-demo" / "report.md").read_text(encoding="utf-8").count("### demo-1 ·") == 1
    status = (box / "status.md").read_text(encoding="utf-8")
    lines = [x for x in status.splitlines() if x.startswith("- ")]
    assert [x.split()[1] for x in lines] == ["demo-1", "farm-2", "farm-1"]  # newest first, by time
    ff.import_zip(_zip("2026-12-10T12:00:00", _report(1, "2026-12-10T10:30:00", "demo one")), "demo")
    assert len(json.loads(ff.SEEN.read_text(encoding="utf-8"))["reports"]) == 3  # each one only once


def test_reports_fetched_before_sources_are_the_farms(box):
    ff.SEEN.write_text(json.dumps({"reports": {"38": {"id": 38, "at": "2026-12-10T08:00:00", "kind": "idea",
                                                      "text": "walls", "folder": "2026-12-10-1500"}}}))
    ff.import_zip(_zip("2026-12-10T13:00:00", _report(38, "2026-12-10T08:00:00", "walls")), "farm")
    ff.import_zip(_zip("2026-12-10T13:05:00", _report(38, "2026-12-10T12:00:00", "demo 38")), "demo")
    seen = json.loads(ff.SEEN.read_text(encoding="utf-8"))["reports"]
    assert set(seen) == {"farm-38", "demo-38"}  # farm 38 was not fetched again
    assert seen["farm-38"]["folder"] == "2026-12-10-1500"  # the old report keeps its folder
    assert "- farm-38 Wish: walls ([report](incoming/2026-12-10-1500/report.md))" in (box / "status.md").read_text()


@pytest.mark.parametrize("name", ["", "Demo", "demo-1", "../x", "a" * 21])
def test_a_source_is_a_short_plain_name(name, box):
    with pytest.raises(SystemExit):
        ff.check_source(name)


def test_another_source_never_takes_the_farms_server(box, monkeypatch):
    monkeypatch.setenv("PRINTFARM_VM", "user@farm")
    called = []
    monkeypatch.setattr(ff, "fetch_ssh", lambda *a: called.append(a) or b"")
    monkeypatch.setattr(sys, "argv", ["fetch_feedback.py", "--source", "demo"])
    with pytest.raises(SystemExit):
        ff.main()
    assert not called
    ff.SOURCES.write_text(json.dumps({"demo": {"ssh": "user@demo", "dir": "pf"}}))
    monkeypatch.setattr(ff, "import_zip", lambda data, source: called.append(source))
    assert ff.main() == 0
    assert called == [("user@demo", "pf", False, ""), "demo"]


def test_the_ssh_target_is_never_read_as_an_option(box, monkeypatch):
    runs = []

    class Done:
        returncode, stdout, stderr = 0, b"zip", b""

    monkeypatch.setattr(ff.subprocess, "run", lambda cmd, **kw: runs.append(cmd) or Done())
    assert ff.fetch_ssh("user@farm", "printfarm", False, "keyfile") == b"zip"
    cmd = runs[0]
    assert cmd[cmd.index("--") + 1] == "user@farm" and cmd.index("--") > cmd.index("keyfile")
    ff.SOURCES.write_text(json.dumps({"demo": {"ssh": "-oProxyCommand=touch x"}}))
    monkeypatch.setattr(sys, "argv", ["fetch_feedback.py", "--source", "demo"])
    with pytest.raises(SystemExit):
        ff.main()
    assert len(runs) == 1  # refused before ssh was run
