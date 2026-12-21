"""Stock L1 (docs/features/stock.md): filament per location, whole spools, log, undo and access."""
from __future__ import annotations

import json
import re
from pathlib import Path
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from app.db import Database
from app.domain.stock import StockError, StockRepo, parse_filament
from app.web.app import create_app
from tests.conftest import VIEWER_PW, csrf_of, features_on, login, make_manager

OP_PW = "operator-passord-123"


def pla(**kw):
    form = {"maker": "Bambu Lab", "material": "PLA Basic", "color_name": "Svart", "color_hex": "#111111",
            "spool_g": "1000"}
    form.update(kw)
    return parse_filament(form)


@pytest.fixture
def repo():
    return StockRepo(Database(":memory:"))


def main_loc(repo):
    return repo.locations()[0]["id"]


def _first_loc(html):
    """The first location's id, from the add form's list of locations (the "Where" field, 1.0.16)."""
    return re.search(r'id="stockLocs">\{"[^"]+": "(\d+)"', html).group(1)


# --- domenet --------------------------------------------------------------------------------------
def test_starts_with_one_location(repo):
    assert [l["name"] for l in repo.locations()] == ["Hovedlager"]


def test_same_filament_on_same_location_is_merged(repo):
    loc = main_loc(repo)
    a, _, before = repo.add_filament("op", pla(), loc, 2)
    b, _, before2 = repo.add_filament("op", pla(maker="bambu lab", color_name=" svart "), loc, 4)
    assert a == b and before == 0 and before2 == 2
    rows = repo.rows()["rows"]
    assert len(rows) == 1 and rows[0]["qty"] == 6


def test_quantity_never_goes_negative_and_every_change_is_logged(repo):
    loc = main_loc(repo)
    item, _, _ = repo.add_filament("op", pla(), loc, 1)
    repo.step("op", item, loc, -1)
    with pytest.raises(StockError) as e:
        repo.step("op", item, loc, -1)
    assert e.value.msg.key == "stock.err.too_few"
    assert repo.qty(item, loc) == 0
    kinds = [m["kind"] for m in repo.history()]
    assert kinds == ["out", "in"]


def test_move_take_out_and_fix(repo):
    loc = main_loc(repo)
    shelf = repo.add_location("Reol 2")
    item, _, _ = repo.add_filament("op", pla(), loc, 5)
    repo.move("op", item, loc, shelf, 2)
    assert (repo.qty(item, loc), repo.qty(item, shelf)) == (3, 2)
    with pytest.raises(StockError):
        repo.move("op", item, loc, loc, 1)
    repo.take_out("op", item, shelf, 1, "wet")
    assert repo.qty(item, shelf) == 1
    repo.set_qty("op", item, loc, 7)  # telling
    assert repo.qty(item, loc) == 7
    fix = repo.history()[0]
    assert fix["kind"] == "fix" and fix["qty"] == 4 and fix["to_name"] == "Hovedlager"
    assert repo.set_qty("op", item, loc, 7) is None  # no change, no log


def test_undo_only_own_recent_and_once(repo):
    loc = main_loc(repo)
    item, move, _ = repo.add_filament("op", pla(), loc, 3)
    with pytest.raises(StockError):
        repo.undo("annen", move)
    repo.undo("op", move)
    assert repo.qty(item, loc) == 0
    with pytest.raises(StockError):
        repo.undo("op", move)
    _, old, _ = repo.add_filament("op", pla(), loc, 1)
    long_ago = (datetime.now(timezone.utc) - timedelta(minutes=11)).isoformat(timespec="seconds")
    repo.db.execute("UPDATE stock_moves SET at = ? WHERE id = ?", (long_ago, old))
    with pytest.raises(StockError) as e:
        repo.undo("op", old)
    assert e.value.msg.key == "stock.err.undo_late"


def test_location_rules(repo):
    loc = main_loc(repo)
    with pytest.raises(StockError):
        repo.add_location("hovedlager")  # the same name, regardless of upper and lower case
    with pytest.raises(StockError):
        repo.delete_location(loc)  # the last location
    shelf = repo.add_location("Reol 2")
    item, _, _ = repo.add_filament("op", pla(), shelf, 1)
    with pytest.raises(StockError) as e:
        repo.delete_location(shelf)
    assert e.value.msg.key == "stock.err.loc_not_empty"
    repo.step("op", item, shelf, -1)
    repo.delete_location(shelf)
    assert repo.rows()["rows"] == []  # the item was only there and is gone
    assert repo.history()[0]["from_name"] == "Reol 2"  # historikken beholder navnet


def test_unknown_colour_is_not_guessed(repo):
    f = pla(color_name="", color_unknown="1")
    assert f.color_hex is None
    repo.add_filament("op", f, main_loc(repo), 1)
    assert repo.rows()["rows"][0]["color_hex"] is None


@pytest.mark.parametrize("bad, key", [({"maker": ""}, "stock.err.maker"), ({"color_hex": "red"}, "stock.err.color"),
                                      ({"spool_g": "0"}, "stock.err.spool"), ({"low_below": "-1"}, "stock.err.low")])
def test_validation(bad, key):
    with pytest.raises(StockError) as e:
        pla(**bad)
    assert e.value.msg.key == key


def test_filters_and_facet_counts(repo):
    loc = main_loc(repo)
    shelf = repo.add_location("Reol 2")
    repo.add_filament("op", pla(), loc, 4)
    repo.add_filament("op", pla(material="PETG", color_name="Oransje", color_hex="#f07c1b", low_below="3"), shelf, 2)
    d = repo.rows(materials=["petg"])
    assert [r["material"] for r in d["rows"]] == ["PETG"] and d["rows"][0]["state"] == "low"
    mats = {e["label"]: e["n"] for e in d["facets"]["material"]}
    assert mats == {"PETG": 2, "PLA Basic": 4}  # the numbers for the group itself are computed without the group's own filter
    assert repo.rows(low=True)["spools"] == 2
    assert repo.rows(q="oransje reol")["spools"] == 2
    assert repo.rows(locs=[str(loc)])["grams"] == 4000


# --- nettsiden ------------------------------------------------------------------------------------
@pytest.fixture
def client(clock, services):
    services.auth.create_user("op", OP_PW, "operator")
    features_on(services.db, "stock")  # off in a new installation since 1.0.16
    m, _ = make_manager(clock)
    app = create_app(m, services.auth, services.repo, start_manager=False)
    with TestClient(app) as c:
        yield c


def test_operator_adds_steps_and_undoes(client):
    login(client, "op", OP_PW)
    page = client.get("/stock")
    assert page.status_code == 200 and 'href="/stock"' in page.text
    csrf = csrf_of(page.text)
    loc = _first_loc(page.text)
    r = client.post("/stock/add", data={"csrf": csrf, "back": "/stock", "maker": "Prusament", "material": "PETG",
                                        "color_name": "Prusa Orange", "color_hex": "#f07c1b", "spool_g": "1000",
                                        "loc_id": loc, "qty": "2"}, follow_redirects=False)
    assert r.status_code == 303
    page = client.get("/stock")
    assert "Prusa Orange" in page.text and "/stock/undo" in page.text  # the message has "Undo"
    item = re.search(r'data-item="(\d+)"', page.text).group(1)
    client.post("/stock/step", data={"csrf": csrf, "back": "/stock", "item": item, "loc": loc, "d": "1"},
                follow_redirects=False)
    page = client.get("/stock")
    move = re.search(r'name="move" value="(\d+)"', page.text).group(1)
    client.post("/stock/undo", data={"csrf": csrf, "back": "/stock", "move": move})
    assert re.search(r"<b>2</b>", client.get("/stock").text)


def test_bad_input_and_foreign_back_url(client):
    login(client, "op", OP_PW)
    csrf = csrf_of(client.get("/stock").text)
    r = client.post("/stock/add", data={"csrf": csrf, "back": "https://evil.example/", "maker": "", "material": "PLA",
                                        "spool_g": "1000", "loc_id": "1", "qty": "1"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == "/stock"
    assert "Not saved: Enter the manufacturer." in client.get("/stock").text


def test_viewer_sees_but_cannot_change(client):
    login(client, "leser", VIEWER_PW)
    page = client.get("/stock")
    assert page.status_code == 200 and "addDlg" not in page.text
    r = client.post("/stock/locations", data={"csrf": csrf_of(page.text), "name": "X"}, follow_redirects=False)
    assert r.status_code == 403


def test_only_admin_deletes_locations(client):
    """Locations are managed in Stock settings since 1.0.16."""
    login(client, "op", OP_PW)
    csrf = csrf_of(client.get("/stock/settings").text)
    client.post("/stock/locations", data={"csrf": csrf, "back": "/stock/settings", "name": "Reol 9"})
    page = client.get("/stock/settings")
    lid = re.search(r'action="/stock/locations/(\d+)" class="loc-row">\s*<input[^>]*><input[^>]*>\s*'
                    r'<label>[^<]*<input class="field" name="name" value="Reol 9"', page.text).group(1)
    assert f"/stock/locations/{lid}/delete" not in page.text
    r = client.post(f"/stock/locations/{lid}/delete", data={"csrf": csrf, "back": "/stock"}, follow_redirects=False)
    assert r.status_code == 403
    client.cookies.clear()
    login(client)
    page = client.get("/stock/settings")
    assert f"/stock/locations/{lid}/delete" in page.text
    client.post(f"/stock/locations/{lid}/delete", data={"csrf": csrf_of(page.text), "back": "/stock/settings"})
    assert "Reol 9" not in client.get("/stock/settings").text


def test_history_page(client):
    login(client, "op", OP_PW)
    r = client.get("/stock/history?start=2026-01-01&end=bad")
    assert r.status_code == 200 and 'type="date"' in r.text


# --- L2: reservedeler -----------------------------------------------------------------------------
from starlette.datastructures import FormData  # noqa: E402

from app.domain.stock import parse_part  # noqa: E402


def part(**kw):
    base = {"name": "Dyse 0,4 mm herdet", "part_no": "FAP017", "low_below": ""}
    base.update({k: v for k, v in kw.items() if not isinstance(v, list)})
    items = list(base.items()) + [(k, m) for k, v in kw.items() if isinstance(v, list) for m in v]
    return parse_part(FormData(items))


def test_parts_merge_and_fit_filter(repo):
    loc = main_loc(repo)
    a, _, _ = repo.add_part("op", part(fits=["P1S", "P2S"]), loc, 3)
    b, _, before = repo.add_part("op", part(name="dyse 0,4 mm  herdet", part_no="fap017"), loc, 2)
    assert a == b and before == 3
    repo.add_part("op", part(name="PEI-plate", part_no=""), loc, 4)  # fits all
    repo.add_part("op", part(name="Nextruder-dyse", part_no="", fits=["CORE One"]), loc, 1)
    d = repo.part_rows(fits=["P1S"])
    assert sorted(r["name"] for r in d["rows"]) == ["Dyse 0,4 mm herdet", "PEI-plate"]
    counts = {e["label"]: e["n"] for e in d["facets"]["fits"]}
    assert counts == {"CORE One": 5, "P1S": 9, "P2S": 9}
    assert repo.part_rows(q="fap017")["count"] == 5
    assert repo.rows()["rows"] == []  # parts are not shown among filament


def test_part_update_and_kind_guard(repo):
    loc = main_loc(repo)
    item, _, _ = repo.add_part("op", part(), loc, 1)
    repo.update_part("op", item, part(name="Dyse 0,6 mm", fits=["H2S"], note="Ikke for TPU"))
    r = repo.part_rows()["rows"][0]
    assert (r["name"], r["fits"], r["note"]) == ("Dyse 0,6 mm", ["H2S"], "Ikke for TPU")
    with pytest.raises(StockError):
        repo.update_filament("op", item, pla())
    assert repo.history()[0]["item_text"] == "Dyse 0,4 mm herdet (FAP017)"
    with pytest.raises(StockError) as e:
        part(name=" ")
    assert e.value.msg.key == "stock.err.part_name"


def test_parts_tab_add_and_step(client):
    login(client, "op", OP_PW)
    page = client.get("/stock?tab=parts")
    assert page.status_code == 200 and 'name="kind" data-combo="kind"' in page.text and 'value="Printer part"' in page.text
    csrf = csrf_of(page.text)
    loc = _first_loc(page.text)
    client.post("/stock/add", data={"csrf": csrf, "back": "/stock?tab=parts", "kind": "part", "name": "PEI-plate",
                                    "part_no": "", "loc_id": loc, "qty": "2", "fits": ["P1S"]})
    page = client.get("/stock?tab=parts")
    assert "PEI-plate" in page.text and 'data-fits="P1S"' in page.text
    item = re.search(r'data-item="(\d+)"', page.text).group(1)
    client.post("/stock/step", data={"csrf": csrf, "back": "/stock?tab=parts", "item": item, "loc": loc, "d": "-1"},
                follow_redirects=False)
    assert "One out: PEI-plate, now 1 pcs." in client.get("/stock?tab=parts").text
    assert "PEI-plate" not in client.get("/stock").text


def test_existing_json_cannot_close_the_script(client):
    login(client, "op", OP_PW)
    page = client.get("/stock")
    csrf = csrf_of(page.text)
    loc = _first_loc(page.text)
    client.post("/stock/add", data={"csrf": csrf, "back": "/stock", "maker": "</script><b>x", "material": "PLA",
                                    "spool_g": "1000", "loc_id": loc, "qty": "1"})
    page = client.get("/stock").text
    blob = re.search(r'id="stockExisting">(.*?)</script>', page, re.S).group(1)
    assert "<" not in blob


# --- L3: CSV --------------------------------------------------------------------------------------
import csv as _csv  # noqa: E402
import io as _io  # noqa: E402


def _read_csv(r):
    assert r.headers["content-type"].startswith("text/csv") and "attachment" in r.headers["content-disposition"]
    assert r.text.startswith("\ufeff")
    return list(_csv.reader(_io.StringIO(r.text[1:]), delimiter=";"))


def test_csv_follows_tab_and_filter_and_blocks_formulas(client):
    login(client, "op", OP_PW)
    page = client.get("/stock")
    csrf = csrf_of(page.text)
    loc = _first_loc(page.text)
    for maker, mat, n in (("=HYPERLINK(\"x\")", "PLA", 2), ("Prusament", "PETG", 3)):
        client.post("/stock/add", data={"csrf": csrf, "back": "/stock", "maker": maker, "material": mat,
                                        "spool_g": "1000", "loc_id": loc, "qty": str(n), "color_unknown": "1"})
    client.post("/stock/add", data={"csrf": csrf, "back": "/stock", "kind": "part", "name": "PEI-plate",
                                    "loc_id": loc, "qty": "4"})
    assert 'href="/stock/export.csv?material=PETG"' in client.get("/stock?material=PETG").text
    rows = _read_csv(client.get("/stock/export.csv"))
    assert rows[0][:3] == ["Manufacturer", "Material", "Colour"] and len(rows) == 3
    assert ["'=HYPERLINK(\"x\")", "PLA", "unknown", "", "1000", "Hovedlager", "2", "2000", "", "", "", "", "", "",
            ""] in rows
    assert len(_read_csv(client.get("/stock/export.csv?material=PETG"))) == 2
    parts = _read_csv(client.get("/stock/export.csv?tab=parts"))
    assert parts[0][:4] == ["Kind", "Part", "Type", "Fits"]
    assert parts[1][:10] == ["Printer part", "PEI-plate", "", "All", "", "", "", "", "Hovedlager", "4"]
    hist = _read_csv(client.get("/stock/history.csv"))
    assert hist[0][0] == "Time" and len(hist) == 4 and re.fullmatch(r"\d{4}-\d\d-\d\d \d\d:\d\d", hist[1][0])
    assert hist[1][2] == "In" and hist[-1][4] == "PEI-plate"  # oldest first


def test_viewer_can_download_csv(client):
    login(client, "leser", VIEWER_PW)
    assert client.get("/stock/export.csv").status_code == 200
    assert client.get("/stock/history.csv?start=bad").status_code == 200


def test_a_long_list_is_drawn_two_hundred_lines_at_a_time(client, services):
    """Measured 2026-12-07: 1 500 items in four places made a page of 9.5 MB, every line with its own buttons."""
    repo = StockRepo(services.db)
    loc = main_loc(repo)
    for i in range(250):
        repo.add_filament("op", pla(color_name=f"Farge {i:03d}", maker="Maker" if i % 2 else "Other"), loc, 1 + i % 3)
    login(client, "op", OP_PW)
    first = client.get("/stock").text
    assert first.count("<tr data-item=") == 200
    assert "Showing 200 of 250 lines" in first and 'href="/stock?show=400#stockMore"' in first and "Show 50 more" in first
    assert "499" in re.search(r'class="muted tnum">(.*?)</span>', first, re.S).group(1)  # the sum is for all 250
    everything = client.get("/stock?show=400").text
    assert everything.count("<tr data-item=") == 250 and 'id="stockMore"' not in everything
    narrowed = client.get("/stock?maker=Maker").text  # a filter keeps its place in the link, and counts what matches
    assert narrowed.count("<tr data-item=") == 125 and 'id="stockMore"' not in narrowed
    assert client.get("/stock?show=abc").text.count("<tr data-item=") == 200  # nonsense is the standard
    assert client.get("/stock?show=1").text.count("<tr data-item=") == 200  # and never fewer
    csv = client.get("/stock/export.csv?show=400").text
    assert csv.count("\n") >= 250  # the file has every line, whatever the page shows


# --- remove selected rows (feedback farm-50) --------------------------------------------------------
def test_selected_rows_are_removed_together_and_undone_together(repo):
    loc = main_loc(repo)
    other = repo.add_location("Reol 2")
    a, _, _ = repo.add_filament("op", pla(), loc, 3)
    repo.add_filament("op", pla(), other, 2)
    b, _, _ = repo.add_filament("op", pla(color_name="Hvit", color_hex="#ffffff"), loc, 0)
    bid, n, stocked = repo.remove_rows("op", [(a, loc), (b, loc), (str(b), str(loc))])
    assert (n, stocked) == (2, 1)
    left = repo.rows()["rows"]
    assert [(r["item_id"], r["loc_id"], r["qty"]) for r in left] == [(a, other, 2)]
    assert repo.db.one("SELECT 1 FROM stock_items WHERE id = ?", (b,)) is None  # nowhere now: gone
    out = repo.db.one("SELECT * FROM stock_moves WHERE batch_id = ?", (bid,))
    assert (out["kind"], out["reason"], out["qty"]) == ("out", "removed", 3)
    batch = repo.batches()[0]
    assert (batch["kind"], batch["summary"]) == ("remove", {"rows": 2, "stocked": 1})
    with pytest.raises(StockError) as e:  # its take-out goes back only with the batch
        repo.undo("op", out["id"])
    assert e.value.msg.key == "stock.err.undo"
    assert repo.undo_batch("op", bid)["kind"] == "remove"
    rows = {(r["item_id"], r["loc_id"]): r["qty"] for r in repo.rows()["rows"]}
    assert rows == {(a, loc): 3, (a, other): 2, (b, loc): 0}
    assert repo.item(b)["color_name"] == "Hvit"
    assert repo.batches()[0]["state"] == "undone"


def test_removing_rows_is_all_or_nothing(repo):
    loc = main_loc(repo)
    a, _, _ = repo.add_filament("op", pla(), loc, 1)
    for rows, key in (([], "stock.err.remove_none"), ([(a, loc), (a, 999)], "stock.err.location"),
                      ([("x", loc)], "stock.err.remove_none"),
                      ([(i, loc) for i in range(repo.REMOVE_MAX + 1)], "stock.err.remove_many")):
        with pytest.raises(StockError) as e:
            repo.remove_rows("op", rows)
        assert e.value.msg.key == key
    assert repo.qty(a, loc) == 1 and repo.batches() == []


def test_a_removal_is_not_undone_when_its_item_id_is_taken_again(repo):
    loc = main_loc(repo)
    a, _, _ = repo.add_filament("op", pla(), loc, 1)
    bid, _, _ = repo.remove_rows("op", [(a, loc)])
    repo.db.execute("INSERT INTO stock_items (id, kind, created_at, updated_at) VALUES (?, 'part', 'x', 'x')", (a,))
    with pytest.raises(StockError) as e:
        repo.undo_batch("op", bid)
    assert e.value.msg.key == "stock.err.batch_changed"
    assert repo.batches()[0]["state"] == "done"


def test_operator_removes_ticked_rows_from_the_list(client):
    login(client, "op", OP_PW)
    page = client.get("/stock")
    csrf, loc = csrf_of(page.text), _first_loc(page.text)
    for name in ("Rød", "Blå"):
        client.post("/stock/add", data={"csrf": csrf, "back": "/stock", "maker": "Prusament", "material": "PETG",
                                        "color_name": name, "spool_g": "1000", "loc_id": loc, "qty": "2"})
    page = client.get("/stock")
    assert 'id="removeSelForm"' in page.text and 'form="removeSelForm"' in page.text
    rows = re.findall(r'name="row" value="(\d+:\d+)"', page.text)
    assert len(rows) == 2
    r = client.post("/stock/remove-selected", data={"csrf": csrf, "back": "/stock", "row": rows},
                    follow_redirects=False)
    assert r.status_code == 303
    page = client.get("/stock")
    assert "Rows removed: 2. Rows with stock left, taken out: 2." in page.text and "Rød" not in page.text
    hist = client.get("/stock/history").text
    assert "Rows removed" in hist and "Rows: 2 · with stock taken out: 2" in hist and "Row removed" in hist
    bid = re.search(r'action="/stock/batches/(\d+)/undo"', hist).group(1)
    client.post(f"/stock/batches/{bid}/undo", data={"csrf": csrf, "back": "/stock/history"})
    page = client.get("/stock")
    assert "Rød" in page.text and "Blå" in page.text


def test_viewer_cannot_remove_rows(client):
    login(client, "leser", VIEWER_PW)
    page = client.get("/stock")
    assert "removeSelForm" not in page.text
    r = client.post("/stock/remove-selected", data={"csrf": csrf_of(page.text), "row": "1:1"},
                    follow_redirects=False)
    assert r.status_code == 403


def test_the_remove_bar_selects_all_at_every_width_and_never_sums_units(client):
    """Quality review 2026-12-20: "Select all rows shown" is in the bar, which a phone shows too (the heading is
    hidden there, L1); the confirmation counts the rows that still have stock instead of summing units that differ
    on Parts (L2), says when they are all empty (N1), and the script gets the limit of 500 (N2)."""
    login(client, "op", OP_PW)
    page = client.get("/stock")
    csrf, loc = csrf_of(page.text), _first_loc(page.text)
    client.post("/stock/add", data={"csrf": csrf, "back": "/stock", "maker": "Prusament", "material": "PETG",
                                    "color_name": "Rød", "spool_g": "1000", "loc_id": loc, "qty": "2"})
    page = client.get("/stock").text
    bar = page[page.index('id="removeSelForm"'):page.index("</form>", page.index('id="removeSelForm"'))]
    assert 'class="stock-pick-all"' in bar and "Select all rows shown" in bar
    thead = page[page.index("<thead>"):page.index("</thead>")]
    assert "stock-pick-all" not in thead
    assert 'data-max="500"' in bar and 'data-too-many="Select at most 500 rows at a time."' in bar
    assert "Rows with spools left: {stocked}." in bar and 'data-empty="Remove the selected rows ({n})? They are empty.' in bar
    client.post("/stock/add", data={"csrf": csrf, "back": "/stock?tab=parts", "kind": "Consumable",
                                    "name": "PTFE tube", "unit": "m", "loc_id": loc, "qty": "5"})
    parts = client.get("/stock?tab=parts").text
    assert "PTFE tube" in parts
    assert "Rows with stock left: {stocked}." in parts and "pcs" not in parts[parts.index('id="removeSelForm"'):][:800]
    js = (Path(__file__).resolve().parent.parent / "app" / "web" / "static" / "js" / "stock.js").read_text()
    assert "n > max ? sel.dataset.tooMany" in js and "btn2.disabled = !n || n > max;" in js
    assert "stocked ? sel.dataset.text : sel.dataset.empty" in js and "units +=" not in js
    css = (Path(__file__).resolve().parent.parent / "app" / "web" / "static" / "css" / "app.css").read_text()
    phone = css[css.index("@media (max-width: 760px)"):]
    assert ".stock-selbar" not in phone[:phone.index("}\n}")]  # never hidden on a phone


def test_empty_rows_removed_say_so_and_parts_are_not_summed_across_units(client):
    """Kvalitet 2, second pass: removing only empty rows says they were empty (message and History), with the number
    standing alone (no "1 of them have"); and the sum above Parts adds up only rows in one unit."""
    login(client, "op", OP_PW)
    page = client.get("/stock")
    csrf, loc = csrf_of(page.text), _first_loc(page.text)
    for name, qty in (("Rød", "0"), ("Blå", "0")):
        client.post("/stock/add", data={"csrf": csrf, "back": "/stock", "maker": "Prusament", "material": "PETG",
                                        "color_name": name, "spool_g": "1000", "loc_id": loc, "qty": qty})
    rows = re.findall(r'name="row" value="(\d+:\d+)"', client.get("/stock").text)
    r = client.post("/stock/remove-selected", data={"csrf": csrf, "back": "/stock", "row": rows}, follow_redirects=False)
    assert r.status_code == 303 and len(rows) == 2
    assert "Rows removed: 2. They were empty." in client.get("/stock").text
    hist = client.get("/stock/history").text
    assert "Rows: 2 · empty" in hist and "with stock taken out" not in hist
    def add_part(name, unit, qty):
        client.post("/stock/add", data={"csrf": csrf, "back": "/stock?tab=parts", "kind": "Consumable", "name": name,
                                        "unit": unit, "loc_id": loc, "qty": qty})
    add_part("PTFE tube", "m", "5")
    assert ">5 m<" in client.get("/stock?tab=parts").text
    add_part("Nozzle", "", "2")
    parts = client.get("/stock?tab=parts").text
    assert "Lines: 2 (in different units)" in parts and "7 pcs" not in parts


def test_no_unit_and_pieces_are_summed_as_one_unit(client):
    """Kvalitet 2, third pass: a part without a unit and one counted in "pieces" (stock.unit.pcs) are the same unit
    in the sum above Parts."""
    login(client, "op", OP_PW)
    page = client.get("/stock")
    csrf, loc = csrf_of(page.text), _first_loc(page.text)
    for name, unit, qty in (("Nozzle", "", "2"), ("Wiper pad", "pieces", "3"), ("Belt", "pcs", "1")):
        client.post("/stock/add", data={"csrf": csrf, "back": "/stock?tab=parts", "kind": "Consumable", "name": name,
                                        "unit": unit, "loc_id": loc, "qty": qty})
    parts = client.get("/stock?tab=parts").text
    assert ">6 pcs<" in parts and "different units" not in parts


def test_qty_text_gives_the_count_with_its_unit():
    """The operator, 2026-12-21: a part row shows its unit beside the count; no unit or a word for pieces is pcs."""
    from app.domain.stock import qty_text
    from app.i18n import default_translator
    tr = default_translator()
    assert str(qty_text(5, "m")) == "5 m"
    assert str(qty_text(5, "  metres ")) == "5 metres"
    assert str(qty_text(2, None)) == "2 pcs" and str(qty_text(2, "")) == "2 pcs" and str(qty_text(3, "pieces")) == "3 pcs"
    assert tr.text(qty_text(2, ""), "uk") == "2 шт." and tr.text(qty_text(4, "Pack of 10"), "uk") == "4 Pack of 10"
    from app.domain.stock import unit_text
    assert unit_text(" metres ") == "metres" and str(unit_text(None)) == "pcs" and str(unit_text("Pieces")) == "pcs"


def test_part_rows_show_their_unit_beside_the_count(client, services):
    """The row, the item page, the message after − and +, and the message when Add tops up an existing row all
    show the unit; a row without a unit says pcs; filament rows stay a bare count."""
    login(client, "op", OP_PW)
    page = client.get("/stock")
    csrf, loc = csrf_of(page.text), _first_loc(page.text)
    client.post("/stock/add", data={"csrf": csrf, "back": "/stock", "maker": "Prusament", "material": "PETG",
                                    "color_name": "Rød", "spool_g": "1000", "loc_id": loc, "qty": "2"})
    for name, unit, qty in (("PTFE tube", "metres", "5"), ("Nozzle", "", "2")):
        client.post("/stock/add", data={"csrf": csrf, "back": "/stock?tab=parts", "kind": "Consumable", "name": name,
                                        "unit": unit, "loc_id": loc, "qty": qty})
    parts = client.get("/stock?tab=parts").text
    assert '<small class="qty-unit muted">metres</small>' in parts and '<small class="qty-unit muted">pcs</small>' in parts
    assert parts.count('class="qty-stack"') == 2
    fil = client.get("/stock").text
    assert "<b>2</b>" in fil and "2 pcs" not in fil
    # The Add dialog's "Already here" note gets the unit of the part that is there
    existing = json.loads(parts.split('id="stockExisting">', 1)[1].split("</script>", 1)[0])
    assert existing["part_units"] == {"ptfe tube|": "metres", "nozzle|": ""}
    assert 'data-unit="{n} {u}"' in parts and 'data-pcs="{n} pcs"' in parts
    # − on the tube: "One out: PTFE tube, now 4 metres."
    item_id = re.search(r'data-item="(\d+)"[^>]*data-name="PTFE tube"', parts).group(1)
    r = client.post("/stock/step", data={"csrf": csrf, "back": "/stock?tab=parts", "item": item_id, "loc": loc, "d": "-1"})
    assert "now 4 metres." in r.text
    # Add tops up the nozzle row: "Nozzle: 2 pcs → 5 pcs."
    r = client.post("/stock/add", data={"csrf": csrf, "back": "/stock?tab=parts", "kind": "Consumable", "name": "Nozzle",
                                        "unit": "", "loc_id": loc, "qty": "3"})
    assert "2 pcs → 5 pcs." in r.text
    item = client.get(f"/stock/i/{item_id}").text
    assert '<b class="tnum">4 metres</b>' in item


def test_ukrainian_pieces_at_the_end_of_a_message_has_one_point(client):
    """uk "шт." ends a sentence with its own point: "тепер 1 шт.", never "1 шт..". """
    login(client, "op", OP_PW)
    client.get("/lang/uk")
    page = client.get("/stock?tab=parts")
    csrf, loc = csrf_of(page.text), _first_loc(page.text)
    client.post("/stock/add", data={"csrf": csrf, "back": "/stock?tab=parts", "kind": "Consumable", "name": "Nozzle",
                                    "unit": "", "loc_id": loc, "qty": "2"})
    item = re.search(r'data-item="(\d+)"[^>]*data-name="Nozzle"', client.get("/stock?tab=parts").text).group(1)
    r = client.post("/stock/step", data={"csrf": csrf, "back": "/stock?tab=parts", "item": item, "loc": loc, "d": "-1"})
    assert "тепер 1 шт." in r.text and "шт.." not in r.text
    js = (Path(__file__).resolve().parent.parent / "app" / "web" / "static" / "js" / "stock.js").read_text()
    assert 'replace(/\\.\\.$/, ".")' in js


def test_add_note_keeps_dollar_codes_in_a_unit_as_text(client):
    """Kvalitet 2, N1: "$&" in a unit is text in "Already here", never a replacement code ("3 US{b}'x")."""
    login(client, "op", OP_PW)
    page = client.get("/stock?tab=parts")
    csrf, loc = csrf_of(page.text), _first_loc(page.text)
    client.post("/stock/add", data={"csrf": csrf, "back": "/stock?tab=parts", "kind": "Consumable", "name": "Odd",
                                    "unit": "US$&'x", "loc_id": loc, "qty": "3"})
    parts = client.get("/stock?tab=parts").text
    existing = json.loads(parts.split('id="stockExisting">', 1)[1].split("</script>", 1)[0])
    assert existing["part_units"]["odd|"] == "US$&'x"
    js = (Path(__file__).resolve().parent.parent / "app" / "web" / "static" / "js" / "stock.js").read_text()
    note = js[js.index("var withUnit"):js.index("return;", js.index("var withUnit"))]
    # every placeholder in the note gets a function, so String.replace reads no $ codes
    assert re.findall(r'\.replace\("\{[nuab]\}", (\w+)\(', note) == ["put"] * 5
    assert not re.search(r'\.replace\("\{[nuab]\}", (?!put\()', note)


def test_ukrainian_units_take_the_form_the_count_needs():
    """The operator, 2026-12-21: "1 метр", "2 метри", "5 метрів", and "2.5 метра" for a fraction (CLDR one / few /
    many / other), not "5 метри". English keeps "1 metre", "2 metres"."""
    from app.domain.stock import qty_text, unit_text
    from app.i18n import default_translator, plural_category
    tr = default_translator()
    want = {0: "many", 1: "one", 2: "few", 4: "few", 5: "many", 11: "many", 12: "many", 14: "many", 21: "one",
            22: "few", 25: "many", 101: "one", 111: "many", 2.5: "other"}
    assert {n: plural_category("uk", n) for n in want} == want
    # Kvalitet 2, N1: no count breaks it; a huge whole count keeps its exact last digits
    for odd in (float("inf"), float("-inf"), float("nan"), "x", None):
        assert plural_category("uk", odd) == "other" and plural_category("en", odd) == "other"
    assert plural_category("uk", 10 ** 400) == "many" and plural_category("uk", 10 ** 400 + 1) == "one"
    assert plural_category("uk", 10 ** 400 + 3) == "few" and plural_category("en", 10 ** 400) == "other"
    assert plural_category("uk", "1e400") == "other" and plural_category("uk", "21") == "one"
    metre = {"one": "метр", "few": "метри", "many": "метрів", "other": "метра"}
    for n, cat in want.items():
        # a row added in either language, in any form, reads the same
        for typed in ("метри", "metres", "Метр", " метрів "):
            assert tr.text(qty_text(n, typed), "uk") == "%s %s" % (n, metre[cat])
    assert tr.text(qty_text(1, "рулони"), "uk") == "1 рулон" and tr.text(qty_text(3, "rolls"), "uk") == "3 рулони"
    assert tr.text(qty_text(7, "упаковки"), "uk") == "7 упаковок" and tr.text(qty_text(12, "літри"), "uk") == "12 літрів"
    assert tr.text(unit_text("метри", 5), "uk") == "метрів" and tr.text(unit_text("метри", 1), "uk") == "метр"
    # English
    assert {n: plural_category("en", n) for n in (0, 1, 2, 2.5, 21)} == {0: "other", 1: "one", 2: "other", 2.5: "other", 21: "other"}
    assert str(qty_text(1, "metres")) == "1 metre" and str(qty_text(2, "метри")) == "2 metres"
    assert str(qty_text(1, "packs")) == "1 pack" and str(qty_text(0, "litres")) == "0 litres"
    assert tr.text(unit_text("metres", 1), "en") == "metre" and unit_text("metres") == "metres"
    # A unit typed freely is kept as typed, in both languages; kg and pieces as before
    for lang in ("en", "uk"):
        assert tr.text(qty_text(5, "Pack of 10"), lang) == "5 Pack of 10"
        assert tr.text(qty_text(1, "boxes"), lang) == "1 boxes" and tr.text(unit_text("boxes", 1), lang) == "boxes"
    assert tr.text(qty_text(5, "кг"), "uk") == "5 кг" and tr.text(qty_text(5, "штуки"), "uk") == "5 шт."


def test_ukrainian_part_rows_and_messages_use_the_right_form(client):
    """The row under − and +, the total, the item page, the message after − and the Add note's forms."""
    login(client, "op", OP_PW)
    client.get("/lang/uk")
    page = client.get("/stock?tab=parts")
    csrf, loc = csrf_of(page.text), _first_loc(page.text)
    client.post("/stock/add", data={"csrf": csrf, "back": "/stock?tab=parts", "kind": "Consumable", "name": "PTFE tube",
                                    "unit": "метри", "loc_id": loc, "qty": "5"})
    parts = client.get("/stock?tab=parts").text
    assert '<small class="qty-unit muted">метрів</small>' in parts and ">5 метрів<" in parts
    existing = json.loads(parts.split('id="stockExisting">', 1)[1].split("</script>", 1)[0])
    assert existing["part_units"]["ptfe tube|"] == "метри"
    assert existing["unit_forms"]["метри"] == {"one": "метр", "few": "метри", "many": "метрів", "other": "метра"}
    assert existing["unit_forms"]["metres"] == existing["unit_forms"]["метри"]
    item_id = re.search(r'data-item="(\d+)"[^>]*data-name="PTFE tube"', parts).group(1)
    r = client.post("/stock/step", data={"csrf": csrf, "back": "/stock?tab=parts", "item": item_id, "loc": loc, "d": "-1"})
    assert "тепер 4 метри." in r.text
    assert '<small class="qty-unit muted">метри</small>' in client.get("/stock?tab=parts").text
    assert '<b class="tnum">4 метри</b>' in client.get(f"/stock/i/{item_id}").text
    client.get("/lang/en")
    parts = client.get("/stock?tab=parts").text
    assert '<small class="qty-unit muted">metres</small>' in parts and ">4 metres<" in parts


def test_add_note_picks_the_unit_form_by_the_count():
    """No node here: the Add note's plural rule is checked in the source, against the server's rule."""
    js = (Path(__file__).resolve().parent.parent / "app" / "web" / "static" / "js" / "stock.js").read_text()
    fn = js[js.index("function pluralCat"):js.index("function merge")]
    assert 'i % 10 === 1 && i % 100 !== 11) return "one"' in fn
    assert 'i % 10 >= 2 && i % 10 <= 4 && !(i % 100 >= 12 && i % 100 <= 14)) return "few"' in fn
    assert 'if (!isFinite(n)) return "other"' in fn and 'if (!whole) return "other"' in fn and 'return "many"' in fn and 'whole && i === 1 ? "one" : "other"' in fn
    assert 'replace("{u}", put(word(n)))' in js and "existingAll.unit_forms" in js
