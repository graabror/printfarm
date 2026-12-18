"""Settings › Printers as one line per printer (option A, 2026-12-18): natural order, filters, the address of the
page, Details moved to the Edit page, and a fixed number of queries however many printers there are."""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.adapters.registry import AdapterFactory
from app.domain.manager import StatusManager
from app.printers import PrinterInput
from app.racks import RackRepo
from app.web.app import create_app, natural_key
from tests.conftest import Services, login

JS = (Path(__file__).resolve().parents[1] / "app/web/static/js/printers.js").read_text()


@pytest.fixture
def setup(tmp_path):
    svc = Services(str(tmp_path / "db.sqlite3"))
    manager = StatusManager([], AdapterFactory(svc.repo))
    racks = RackRepo(svc.db)
    client = TestClient(create_app(manager, svc.auth, svc.repo, racks=racks, start_manager=False))
    return svc, racks, client


def _add(svc, name: str, i: int, model: str = "P1S") -> str:
    # Documentation addresses (192.0.2.0/24): nothing real is ever reached.
    return svc.repo.create(PrinterInput(name=name, vendor="bambu", model=model, host=f"192.0.2.{i % 250 + 1}",
                                        serial=f"SNTEST{i:09d}", access_code="ABCD1234"))


def _order(page: str):
    return re.findall(r'<tr class="prow"[^>]* data-sname="([^"]+)"', page)


def test_names_in_natural_order():
    names = ["3B-10", "3B-9", "2C-02", "3b-1", "Core-08", "Core-7", "A", ""]
    assert sorted(names, key=natural_key) == ["", "2C-02", "3b-1", "3B-9", "3B-10", "A", "Core-7", "Core-08"]


def test_the_page_lists_the_names_in_natural_order_without_scripts(setup):
    svc, _, c = setup
    for i, n in enumerate(["3B-10", "3B-9", "2C-02", "3B-100"]):
        _add(svc, n, i)
    with c:
        login(c)
        page = c.get("/admin/printers").text
    assert _order(page) == ["2C-02", "3B-9", "3B-10", "3B-100"]
    assert "numeric: true" in JS  # the browser's sort keeps the same order


def test_details_moved_to_the_edit_page(setup):
    svc, _, c = setup
    pid = _add(svc, "Alfa", 1)
    with c:
        login(c)
        page = c.get("/admin/printers").text
        edit = c.get(f"/admin/printers/{pid}/edit").text
    assert "prow-more" not in page and ">Details<" not in page and "Firmware" not in page
    assert 'class="kv small printer-facts"' in edit and "<dt>Firmware</dt>" in edit
    assert "<dt>Access code</dt><dd>stored (encrypted)</dd>" in edit
    # A printer's address and serial number are not on the list, and the search never covers them.
    assert "192.0.2.2" not in page and "SNTEST" not in page and "ABCD1234" not in page and "ABCD1234" not in edit


def test_the_list_reads_the_same_number_of_queries_for_3_and_60_printers(setup):
    """No query per printer: before 2026-12-18 the firmware and the stored code were read for each one, only for
    Details (1000 queries at 1000 printers)."""
    svc, racks, c = setup
    rid = racks.create("Workshop A")

    def queries() -> int:
        seen = []
        svc.db._conn.set_trace_callback(seen.append)
        try:
            assert c.get("/admin/printers").status_code == 200
        finally:
            svc.db._conn.set_trace_callback(None)
        return len(seen)

    with c:
        login(c)
        ids = [_add(svc, f"P-{i}", i) for i in range(3)]
        racks.place(ids[0], rid, 1, None)
        c.get("/admin/printers")
        few = queries()
        for i in range(3, 60):
            _add(svc, f"P-{i}", i)
        many = queries()
    assert many == few, (few, many)


def test_the_address_holds_only_the_view(setup):
    """The page address keeps the search, the state, the filters and the sort, and nothing else. Filters are
    keys of brands, models, rows and racks offered on the page, never a printer's address or serial."""
    svc, racks, c = setup
    rid = racks.create("Workshop A")
    _add(svc, "Alfa", 1)
    with c:
        login(c)
        page = c.get("/admin/printers").text
    assert set(re.findall(r'p\.(?:set|append)\("(\w+)"', JS)) == {"q", "state", "f", "sort"}
    assert "offered.indexOf(v) >= 0" in JS and 'SORTS.indexOf(s) >= 0 ? s : "name"' in JS
    values = re.findall(r'class="f-opt" value="([^"]+)"', page)
    assert values and all(re.fullmatch(r"v:\w+|m:\w+:[\w .-]+|r:[\w-]+|row:[\w-]+|-", v) for v in values), values
    assert f"r:{rid}" in values
    for name in re.findall(r'data-name="([^"]*)"', page):
        assert "192.0.2" not in name and "sntest" not in name


def _run(js: str):
    out = subprocess.run(["osascript", "-l", "JavaScript", "-e", js], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


def _filter_js() -> str:
    return re.search(r"  function kindOf\(v\).*?\n  function cmp\(a, b\) \{.*?\n  }\n", JS, re.S).group(0)


ROWS = [  # name, vendor, model, rack, row, state
    ("3B-10", "bambu", "P1S", "r1", "w1", "ok"),
    ("3B-9", "bambu", "P1S", "r1", "w1", "off"),
    ("C-1", "prusa", "CORE One", "r2", "w1", "ok"),
    ("C-2", "prusa", "CORE One", "-", "", "look"),
    ("Old", "bambu", "X1C", "r2", "w1", "archived"),
]


def _filtered(view: dict) -> list:
    rows = [{"dataset": {"sname": n, "name": n.lower() + " " + m.lower(), "vendor": v, "model": m, "rack": r,
                         "row": w, "state": s, "rackSort": n, "seen": "0"}} for n, v, m, r, w, s in ROWS]
    js = ("var collator = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' });"
          "var CONN_ORDER = { look: 0, off: 1, ok: 2, archived: 3 };"
          f"var view = {json.dumps(view)};" + _filter_js() +
          f"var rows = {json.dumps(rows)}; var text = view.q.trim().toLowerCase(), byKind = {{}};"
          "view.f.forEach(function (v) { (byKind[kindOf(v)] = byKind[kindOf(v)] || []).push(v); });"
          "JSON.stringify(rows.filter(function (r) { return matches(r, text, byKind); }).sort(cmp)"
          ".map(function (r) { return r.dataset.sname; }))")
    return _run(js)


def _view(**kw):
    return {"q": "", "state": "", "f": [], "sort": "name", "desc": False, **kw}


@pytest.mark.skipif(shutil.which("osascript") is None, reason="no JavaScript engine here")
def test_filters_any_within_a_kind_all_across_kinds_and_natural_sort():
    assert _filtered(_view()) == ["3B-9", "3B-10", "C-1", "C-2"]  # archived ones only under Archived
    assert _filtered(_view(desc=True)) == ["C-2", "C-1", "3B-10", "3B-9"]
    assert _filtered(_view(state="archived")) == ["Old"]
    assert _filtered(_view(state="off")) == ["3B-9"]
    # Within one kind: any of them (rack r1 or not in a rack).
    assert _filtered(_view(f=["r:r1", "-"])) == ["3B-9", "3B-10", "C-2"]
    # Across kinds: all of them (in rack r2 and a Prusa).
    assert _filtered(_view(f=["r:r2", "v:prusa"])) == ["C-1"]
    assert _filtered(_view(f=["row:w1", "m:bambu:P1S"])) == ["3B-9", "3B-10"]
    assert _filtered(_view(f=["r:r2", "v:bambu"])) == []
    assert _filtered(_view(q="core", f=["v:prusa"])) == ["C-1", "C-2"]
    assert _filtered(_view(sort="conn")) == ["C-2", "3B-9", "3B-10", "C-1"]  # needs a look, not connected, connected


@pytest.mark.skipif(shutil.which("osascript") is None, reason="no JavaScript engine here")
def test_a_name_with_dollar_patterns_stays_as_written():
    """A rack or model named "A$&B" must read "Remove the filter A$&B", not have "$&" taken as a replacement pattern."""
    fn = re.search(r"  function fill\(tpl, mark, value\) \{.*?\}\n", JS).group(0)
    assert "fill(chipsBox.dataset.remove, \"§\", o.dataset.label)" in JS
    assert not re.search(r'\.replace\("[§¤]", (?!function)', JS)  # every value goes in through fill()
    names = ["A$&B", "A$'B", "A$`B", "A$$B", "A$1B"]
    js = fn + ("JSON.stringify(%s.map(function (n) { return fill('Remove the filter §', '§', n); }))" % json.dumps(names))
    assert _run(js) == ["Remove the filter " + n for n in names]


# The empty list (operator 2026-12-18, after a fresh install): a real farm with no printers gets a plain text and
# the way to the guide; the sentence on simulated printers only when the app runs some.
SIM_SENTENCE = "The simulated printers are shown on the status page only."
SETUP_LINK = 'Printer not on the network yet? <a href="/admin/printers/setup">'


def test_an_empty_real_farm_gets_a_plain_text_and_the_setup_guide(setup):
    _, _, c = setup
    with c:
        login(c)
        page = c.get("/admin/printers").text
    assert "No printers yet. Add one with + Add printer" in page
    assert SIM_SENTENCE not in page and "No real printers registered" not in page
    assert SETUP_LINK in page


def test_an_empty_list_with_simulated_printers_says_where_they_are(tmp_path):
    from tests.conftest import P1S
    svc = Services(str(tmp_path / "db.sqlite3"))
    manager = StatusManager([P1S], AdapterFactory(svc.repo))
    c = TestClient(create_app(manager, svc.auth, svc.repo, racks=RackRepo(svc.db), start_manager=False))
    with c:
        login(c)
        page = c.get("/admin/printers").text
    assert "No printers yet." in page and SIM_SENTENCE in page and SETUP_LINK in page


def test_a_list_with_printers_has_no_setup_line(setup):
    svc, _, c = setup
    _add(svc, "3B-1", 1)
    with c:
        login(c)
        page = c.get("/admin/printers").text
    assert "/admin/printers/setup" not in page and "No printers yet." not in page
