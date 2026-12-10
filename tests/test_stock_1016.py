"""Stock, the 1.0.16 round (docs/features/stock.md): the add form with kinds and open choices, the narrowing list's
data, QR labels, CSV import with preview and undo, counting mode, Stock settings and the warnings."""
from __future__ import annotations

import json
import re
import sqlite3

import pytest
from fastapi.testclient import TestClient

from app import qr
from app.db import SCHEMA, Database
from app.domain.stock import StockError, StockRepo, parse_part, parse_price
from app.web.app import create_app
from tests.conftest import ADMIN_PW, VIEWER_PW, csrf_of, features_on, login, make_manager

OP_PW = "operator-passord-123"


@pytest.fixture
def repo():
    return StockRepo(Database(":memory:"))


def loc_of(repo):
    return repo.locations()[0]["id"]


# --- the migration --------------------------------------------------------------------------------
def test_migration_keeps_existing_items_and_gives_parts_a_category(tmp_path):
    path = tmp_path / "old.sqlite3"
    conn = sqlite3.connect(path)
    mine = next(i for i, sc in enumerate(SCHEMA) if "CREATE TABLE stock_options" in sc)
    for i, script in enumerate(SCHEMA[:mine], start=1):
        conn.executescript("BEGIN;" + script + f"PRAGMA user_version = {i}; COMMIT;")
    t = "2026-12-01T00:00:00+00:00"
    conn.execute("INSERT INTO stock_items (kind, name, part_no, fits, low_below, created_at, updated_at) "
                 "VALUES ('part', 'PEI', 'X1', '[]', 2, ?, ?)", (t, t))
    conn.execute("INSERT INTO stock_items (kind, maker, material, color_name, spool_g, created_at, updated_at) "
                 "VALUES ('filament', 'Bambu', 'PLA', 'Black', 1000, ?, ?)", (t, t))
    conn.execute("INSERT INTO stock_levels VALUES (1, 1, 3)")
    conn.execute("INSERT INTO stock_levels VALUES (2, 1, 1)")
    conn.commit()
    conn.close()
    db = Database(path)
    rows = {r["kind"]: dict(r) for r in db.all("SELECT * FROM stock_items")}
    assert rows["part"]["category"] == "part" and rows["filament"]["category"] is None
    assert rows["part"]["low_below"] == 2 and rows["part"]["part_no"] == "X1"
    assert db.one("SELECT qty FROM stock_levels WHERE item_id = 1")["qty"] == 3
    r = StockRepo(db)
    assert r.part_rows()["rows"][0]["category"] == "part"
    assert r.rows()["rows"][0]["maker"] == "Bambu"


# --- the add form's fields ------------------------------------------------------------------------
def test_price_and_order_up_to_are_checked():
    assert parse_price("12,50") == 12.5 and parse_price(" 3 ") == 3.0 and parse_price("") is None
    for bad in ("abc", "-1", "1e5", "12.5.1"):
        with pytest.raises(StockError):
            parse_price(bad)
    with pytest.raises(StockError) as e:
        parse_part({"name": "X", "low_below": "5", "order_up_to": "3"})
    assert e.value.msg.key == "stock.err.order_below_low"
    p = parse_part({"name": "X", "low_below": "2", "order_up_to": "10", "price": "4.2", "supplier": " Acme ",
                    "unit": "packs", "type": "Nozzle"}, "consumable")
    assert (p.category, p.supplier, p.unit, p.type, p.price, p.order_up_to) == ("consumable", "Acme", "packs",
                                                                                "Nozzle", 4.2, 10)


def test_only_part_and_kind_are_required():
    p = parse_part({"name": "Glue stick"}, "consumable")
    assert p.part_no == "" and p.supplier == "" and p.low_below is None
    with pytest.raises(StockError):
        parse_part({"name": ""}, "tool")


def test_new_fields_are_saved_and_merged(repo):
    loc = loc_of(repo)
    a, _, _ = repo.add_part("op", parse_part({"name": "Glue", "supplier": "Acme", "price": "3", "unit": "pcs"},
                                             "consumable"), loc, 2)
    b, _, before = repo.add_part("op", parse_part({"name": "glue", "order_up_to": "8"}, "consumable"), loc, 3)
    assert a == b and before == 2
    item = repo.item(a)
    assert (item["category"], item["supplier"], item["price"], item["unit"], item["order_up_to"], item["total"]) == \
        ("consumable", "Acme", 3.0, "pcs", 8, 5)


# --- open choices ---------------------------------------------------------------------------------
def test_open_choices_are_kept_most_used_first_and_offered_again(repo):
    loc = loc_of(repo)
    for name, sup in (("A", "Acme"), ("B", "Acme"), ("C", "Zeta")):
        repo.add_part("op", parse_part({"name": name, "supplier": sup, "type": "Belt"}, "Spares box"), loc, 1)
    o = repo.options()
    assert o["supplier"][:2] == ["Acme", "Zeta"]
    assert o["kind"][0] == "Spares box" and {"filament", "part", "consumable", "tool"} <= set(o["kind"])
    assert "PLA" in o["material"]
    # an item that goes away leaves its values in the list
    item = repo.part_rows(q="C")["rows"][0]
    repo.take_out("op", item["item_id"], loc, 1, "used")
    repo.remove_row(item["item_id"], loc)
    assert "Zeta" in repo.options()["supplier"]


def test_options_rename_merge_and_remove(repo):
    loc = loc_of(repo)
    repo.add_part("op", parse_part({"name": "A", "supplier": "Acme AS"}, "part"), loc, 1)
    repo.add_part("op", parse_part({"name": "B", "supplier": "ACME"}, "part"), loc, 1)
    assert repo.rename_option("supplier", "ACME", "Acme AS") == 1  # merged
    assert [r["value"] for r in repo.option_rows("supplier")] == ["Acme AS"]
    assert repo.option_rows("supplier")[0]["n"] == 2
    with pytest.raises(StockError) as e:
        repo.remove_option("supplier", "Acme AS")
    assert e.value.msg.key == "stock.err.option_used"
    repo.remember("supplier", "Unused Ltd")
    repo.remove_option("supplier", "unused ltd")
    assert "Unused Ltd" not in repo.options()["supplier"]
    with pytest.raises(StockError):
        repo.rename_option("kind", "part", "Mine")  # the fixed kinds stay
    with pytest.raises(StockError):
        repo.rename_option("nonsense", "a", "b")


def test_merging_filament_makers_that_would_collide_is_refused(repo):
    from tests.test_stock import pla
    loc = loc_of(repo)
    repo.add_filament("op", pla(maker="Bambu"), loc, 1)
    repo.add_filament("op", pla(maker="Bambu Lab"), loc, 1)
    with pytest.raises(StockError) as e:
        repo.rename_option("maker", "Bambu", "Bambu Lab")
    assert e.value.msg.key == "stock.err.option_clash"


def test_area_groups_locations(repo):
    a = repo.add_location("Shelf 1", "Workshop")
    repo.add_location("Shelf 2", "workshop")
    assert repo.areas() == ["Workshop"]
    repo.add_part("op", parse_part({"name": "Belt"}, "part"), a, 2)
    rows = repo.count_rows(area="WORKSHOP")
    assert [r["text"] for r in rows] == ["Belt"]
    assert repo.location_by_name("shelf 1") == a and repo.location_by_name("New", create=True) is not None


# --- warnings -------------------------------------------------------------------------------------
def test_low_items_count_all_locations_and_crossing_is_reported_once(repo):
    loc = loc_of(repo)
    shelf = repo.add_location("Shelf")
    item, _, _ = repo.add_part("op", parse_part({"name": "Nozzle", "low_below": "3"}, "part"), loc, 2)
    repo.add_part("op", parse_part({"name": "Nozzle"}, "part"), shelf, 2)
    repo.take_low()
    assert repo.low_items() == []
    repo.take_out("op", item, loc, 1, "used")  # 3 left: not below
    assert repo.take_low() == []
    repo.take_out("op", item, loc, 1, "used")  # 2 left: below
    went = repo.take_low()
    assert [(x["text"], x["n"], x["low"]) for x in went] == [("Nozzle", 2, 3)]
    assert repo.take_low() == []
    repo.take_out("op", item, shelf, 1, "used")  # already below: no new warning
    assert repo.take_low() == [] and repo.low_items()[0]["n"] == 1


# --- QR -------------------------------------------------------------------------------------------
def test_qr_matrix_has_the_finder_patterns_and_the_right_size():
    for text, version in (("S1", 1), ("http://printfarm.local:8000/stock/i/12345", 3), ("x" * 300, 13)):
        m = qr.matrix(text)
        n = version * 4 + 17
        assert len(m) == n and all(len(r) == n for r in m)
        for cx, cy in ((0, 0), (n - 7, 0), (0, n - 7)):  # the three finder patterns
            assert all(m[cy][cx + i] and m[cy + 6][cx + i] for i in range(7))
            assert m[cy + 3][cx + 3] and not m[cy + 1][cx + 1]
        assert m[n - 8][8]  # the dark module
    with pytest.raises(qr.QRTooLong):
        qr.matrix("x" * 500)


def test_qr_known_answer():
    """Quality review 2026-12-09, L1: the whole module matrix against codes from another encoder (the macOS
    CoreImage generator), for versions 1, 9 and 13 (the last two with version information), in UTF-8 too."""
    from pathlib import Path
    ref = json.loads(Path("tests/fixtures/qr_reference.json").read_text(encoding="utf-8"))
    assert len(ref["codes"]) >= 2
    for code in ref["codes"]:
        m = qr.matrix(code["text"])
        assert len(m) == code["size"]
        mine = [format(int("".join("1" if c else "0" for c in row), 2), "0%dx" % ((code["size"] + 3) // 4))
                for row in m]
        assert mine == code["rows"], code["text"][:20]
    svg = qr.svg("HELLO", label='a "b" <c>')
    assert svg.startswith('<svg class="qr"') and 'aria-label="a &quot;b&quot; &lt;c&gt;"' in svg and "<c>" not in svg


# --- import ---------------------------------------------------------------------------------------
def test_import_plan_and_apply_and_undo(repo):
    loc = loc_of(repo)
    old, _, _ = repo.add_part("op", parse_part({"name": "PEI", "part_no": "X1", "low_below": "1"}, "part"), loc, 3)
    rows = [(2, {"name": "PEI", "part_no": "X1", "where": "Hovedlager", "qty": "5", "supplier": "Acme"}),
            (3, {"name": "Glue", "where": "New shelf", "qty": "4", "category": "consumable"}),
            (4, {"name": "", "where": "Hovedlager", "qty": "1"}),
            (5, {"name": "Glue", "where": "new shelf", "qty": "1"}),
            (6, {"name": "Belt", "where": "Hovedlager", "qty": "-2"})]
    plan = {r["line"]: r for r in repo.plan_import("parts", rows)}
    assert plan[2]["status"] == "changed" and plan[2]["before"] == 3 and "supplier" in plan[2]["changes"]
    assert plan[3]["status"] == "new" and plan[3]["new_where"]
    assert plan[4]["status"] == "error" and plan[4]["error"].key == "stock.err.part_name"
    assert plan[5]["status"] == "error" and plan[5]["error"].key == "stock.err.import_twice"
    assert plan[6]["status"] == "error"
    batch = repo.stage_import("op", "parts", rows)
    with pytest.raises(StockError):
        repo.apply_import("someone-else", batch)
    n = repo.apply_import("op", batch)
    assert (n["new"], n["changed"], n["error"]) == (1, 1, 3)
    assert repo.item(old)["total"] == 5 and repo.item(old)["supplier"] == "Acme"
    assert repo.item(old)["low_below"] == 1  # a column not in the file is left as it was
    glue = repo.part_rows(q="Glue")["rows"][0]
    assert glue["category"] == "consumable" and glue["loc_name"] == "New shelf"
    kinds = {(m["kind"], m["reason"]) for m in repo.history()}
    assert kinds == {("fix", "import"), ("in", None)}
    # the same rows again: nothing changes
    again = repo.plan_import("parts", rows[:2])
    assert [r["status"] for r in again] == ["same", "same"]
    b = repo.batches()[0]
    assert b["kind"] == "import" and b["summary"]["new"] == 1
    repo.undo_batch("op", b["id"])
    assert repo.item(old)["total"] == 3 and repo.item(old)["supplier"] is None
    assert repo.part_rows(q="Glue")["rows"] == []
    assert "New shelf" not in [l["name"] for l in repo.locations()]
    with pytest.raises(StockError):
        repo.undo_batch("op", b["id"])  # only once


def test_undo_of_an_import_refuses_when_the_stock_has_moved_on(repo):
    loc = loc_of(repo)
    batch = repo.stage_import("op", "parts", [(2, {"name": "Belt", "where": "Hovedlager", "qty": "4"})])
    repo.apply_import("op", batch)
    item = repo.part_rows()["rows"][0]["item_id"]
    repo.take_out("op", item, loc, 3, "used")
    with pytest.raises(StockError) as e:
        repo.undo_batch("op", repo.batches()[0]["id"])
    assert e.value.msg.key == "stock.err.batch_changed"
    assert repo.qty(item, loc) == 1  # nothing changed



def test_undo_refuses_when_retention_has_deleted_some_of_the_batch_moves(repo):
    """Quality review 2026-12-09, M1: a partial undo (fields back, counts not) must not happen."""
    loc = loc_of(repo)
    old, _, _ = repo.add_part("op", parse_part({"name": "PEI"}, "part"), loc, 3)
    batch = repo.stage_import("op", "parts", [(2, {"name": "PEI", "where": "Hovedlager", "qty": "9", "supplier": "Acme"}),
                                              (3, {"name": "Belt", "where": "Hovedlager", "qty": "2"})])
    repo.apply_import("op", batch)
    first = repo.db.one("SELECT MIN(id) AS id FROM stock_moves WHERE batch_id = ?", (batch,))["id"]
    repo.db.execute("DELETE FROM stock_moves WHERE id = ?", (first,))  # what retention does to old moves
    with pytest.raises(StockError) as e:
        repo.undo_batch("op", batch)
    assert e.value.msg.key == "stock.err.batch_changed"
    assert repo.qty(old, loc) == 9 and repo.item(old)["supplier"] == "Acme"  # nothing changed
    assert repo.batches()[0]["state"] == "done"
    # a count the same way
    count, _ = repo.save_count("op", [(old, loc, 4)], "Hovedlager")
    repo.db.execute("DELETE FROM stock_moves WHERE batch_id = ?", (count,))
    with pytest.raises(StockError):
        repo.undo_batch("op", count)
    assert repo.qty(old, loc) == 4

def test_import_filament_and_pending_expires_with_a_new_upload(repo):
    rows = [(2, {"maker": "Bambu", "material": "PLA", "color_name": "Black", "spool_g": "1000", "where": "Hovedlager",
                 "qty": "2", "price": "199,90"})]
    repo.stage_import("op", "filament", rows[:0] + [(9, {"maker": "x"})])
    second = repo.stage_import("op", "filament", rows)  # the earlier one is dropped
    assert repo.db.one("SELECT COUNT(*) AS n FROM stock_batches WHERE state = 'pending'")["n"] == 1
    with pytest.raises(StockError):
        repo.pending("someone-else", second)
    repo.apply_import("op", second)
    r = repo.rows()["rows"][0]
    assert (r["maker"], r["qty"], r["price"]) == ("Bambu", 2, 199.9)


# --- counting -------------------------------------------------------------------------------------
def test_count_is_a_batch_marked_as_count_and_can_be_undone(repo):
    loc = loc_of(repo)
    a, _, _ = repo.add_part("op", parse_part({"name": "A"}, "part"), loc, 3)
    b, _, _ = repo.add_part("op", parse_part({"name": "B"}, "part"), loc, 1)
    batch, changed = repo.save_count("op", [(a, loc, 2), (b, loc, 1)], "Hovedlager")
    assert changed == 1 and repo.qty(a, loc) == 2
    moves = [m for m in repo.history() if m["batch_id"] == batch]
    assert [(m["kind"], m["reason"], m["qty"]) for m in moves] == [("fix", "count", 1)]
    assert repo.batches()[0]["summary"] == {"scope": "Hovedlager", "rows": 2, "changed": 1}
    repo.undo_batch("op", batch)
    assert repo.qty(a, loc) == 3


# --- the pages ------------------------------------------------------------------------------------
@pytest.fixture
def client(clock, services):
    services.auth.create_user("op", OP_PW, "operator")
    features_on(services.db, "stock")  # off in a new installation since 1.0.16
    m, _ = make_manager(clock)
    app = create_app(m, services.auth, services.repo, start_manager=False)
    with TestClient(app) as c:
        yield c


def _csrf(client, url="/stock"):
    return csrf_of(client.get(url).text)


def test_add_form_has_kind_and_open_fields_and_a_new_location(client, services):
    login(client, "op", OP_PW)
    page = client.get("/stock?tab=parts").text
    assert 'data-combo="kind"' in page and 'value="Printer part"' in page
    assert 'data-combo="where"' in page and 'data-combo="supplier"' in page and '<datalist' not in page
    opts = json.loads(re.search(r'<script type="application/json" id="stockOptions">(.*?)</script>', page, re.S).group(1))
    assert "Consumable" in opts["kind"] and "Filament" in opts["kind"] and "Filament" not in opts["kind_part"]
    assert 'class="pop pop-right stock-more"' in page and 'href="/stock/settings"' in page and 'href="/stock/import"' in page
    csrf = csrf_of(page)
    r = client.post("/stock/add", data={"csrf": csrf, "back": "/stock?tab=parts", "kind": "Consumable",
                                        "name": "Glue stick", "where": "Drawer 3", "qty": "4", "supplier": "Acme",
                                        "price": "12,50", "low_below": "2", "order_up_to": "10", "unit": "pieces"},
                    follow_redirects=False)
    assert r.status_code == 303
    page = client.get("/stock?tab=parts").text
    assert "Glue stick" in page and "Drawer 3" in page and "Consumable" in page
    repo = StockRepo(services.db)
    row = repo.part_rows()["rows"][0]
    assert (row["category"], row["price"], row["order_up_to"], row["unit"]) == ("consumable", 12.5, 10, "pieces")
    # Kind in Norwegian is understood too, and an own kind becomes an option
    client.post("/stock/add", data={"csrf": csrf, "back": "/stock", "kind": "Reservedelskasse", "name": "Box",
                                    "where": "Drawer 3", "qty": "1"})
    assert "Reservedelskasse" in repo.options()["kind"]
    # Filament through the same form
    client.post("/stock/add", data={"csrf": csrf, "back": "/stock", "kind": "Filament", "maker": "Prusament",
                                    "material": "PETG", "spool_g": "1000", "color_unknown": "1", "where": "Drawer 3",
                                    "qty": "2"})
    assert repo.rows()["rows"][0]["maker"] == "Prusament"


def test_edit_keeps_the_kind_and_saves_new_fields(client, services):
    login(client, "op", OP_PW)
    repo = StockRepo(services.db)
    item, _, _ = repo.add_part("op", parse_part({"name": "Belt"}, "part"), loc_of(repo), 2)
    csrf = _csrf(client)
    client.post("/stock/edit", data={"csrf": csrf, "back": "/stock?tab=parts", "item": item, "loc": loc_of(repo),
                                     "kind": "Tool or equipment", "name": "Belt", "qty": "2", "type": "GT2",
                                     "price": "5"})
    i = repo.item(item)
    assert (i["category"], i["type"], i["price"]) == ("tool", "GT2", 5.0)


def test_item_page_labels_and_qr(client, services):
    login(client, "op", OP_PW)
    repo = StockRepo(services.db)
    item, _, _ = repo.add_part("op", parse_part({"name": "Nozzle <b>", "low_below": "3"}, "part"), loc_of(repo), 2)
    page = client.get(f"/stock/i/{item}")
    assert page.status_code == 200 and "Nozzle &lt;b&gt;" in page.text and f"S{item}" in page.text
    assert client.get("/stock/i/99999").status_code == 404
    labels = client.get(f"/stock/labels?tab=parts&item={item}")
    assert labels.status_code == 200 and labels.text.count('<svg class="qr"') == 1
    assert "Warn below 3" in labels.text and "Hovedlager" in labels.text
    assert "The QR codes open http://testserver" in labels.text  # the address the codes lead to
    assert "<b>" not in labels.text.split("<main")[1].replace("<b class=\"name\">", "")
    css = client.get("/stock/labels.css?format=62x29")
    assert css.headers["content-type"].startswith("text/css") and "62mm 29mm" in css.text
    assert "A4" in client.get("/stock/labels.css?format=;}body{x").text
    # an own address for the QR code: administrators only
    client.cookies.clear()
    login(client, "admin", ADMIN_PW)
    client.post("/stock/settings", data={"csrf": _csrf(client, "/stock/settings"), "section": "labels",
                                         "label_format": "62x29", "label_base": "http://farm.lan:8000/"})
    labels = client.get(f"/stock/labels?tab=parts&item={item}").text
    assert 'href="/stock/labels.css?format=62x29"' in labels
    assert 'aria-label="Nozzle &lt;b&gt;"' in labels
    r = client.post("/stock/settings", data={"csrf": _csrf(client, "/stock/settings"), "section": "labels",
                                             "label_format": "a4", "label_base": "javascript:alert(1)"})
    assert "Not saved" in r.text


def test_csv_round_trip_through_import(client, services):
    login(client, "op", OP_PW)
    repo = StockRepo(services.db)
    repo.add_part("op", parse_part({"name": "PEI", "supplier": "=cmd()", "price": "10", "low_below": "1"}, "consumable"),
                  loc_of(repo), 3)
    exported = client.get("/stock/export.csv?tab=parts").content
    assert b"'=cmd()" in exported
    changed = exported.replace(b";3;1;", b";7;1;")
    page = client.get("/stock/import")
    r = client.post("/stock/import", data={"csrf": csrf_of(page.text)},
                    files={"file": ("x.csv", changed, "text/csv")}, follow_redirects=False)
    assert r.status_code == 303 and re.match(r"/stock/import/\d+$", r.headers["location"])
    preview = client.get(r.headers["location"]).text
    assert "0 new, 1 changed, 0 the same, 0 with errors" in preview
    assert "Save the import (1)" in preview
    assert repo.part_rows()["rows"][0]["qty"] == 3  # nothing saved yet
    batch = r.headers["location"].rsplit("/", 1)[1]
    client.post(f"/stock/import/{batch}/save", data={"csrf": csrf_of(preview)})
    row = repo.part_rows()["rows"][0]
    assert row["qty"] == 7 and row["supplier"] == "=cmd()" and row["category"] == "consumable"
    hist = client.get("/stock/history").text
    assert "Imported" in hist and f"/stock/batches/" in hist
    bid = re.search(r"/stock/batches/(\d+)/undo", hist).group(1)
    client.post(f"/stock/batches/{bid}/undo", data={"csrf": csrf_of(hist), "back": "/stock/history"})
    assert repo.part_rows()["rows"][0]["qty"] == 3


def test_import_refuses_bad_files(client):
    login(client, "op", OP_PW)
    csrf = _csrf(client, "/stock/import")

    def up(content):
        return client.post("/stock/import", data={"csrf": csrf}, files={"file": ("x.csv", content, "text/csv")}).text

    assert "This is an Excel file" in up(b"PK\x03\x04rest")
    assert "lacks the columns" in up(b"a;b;c\r\n1;2;3\r\n")
    assert "The file is empty" in up(b"")
    assert "could not be read" in up(b"Part;Location\x00;Quantity\r\n")
    big = b"Part;Location;Quantity\r\n" + b"x;y;1\r\n" * 400000
    r = client.post("/stock/import", data={"csrf": csrf}, files={"file": ("x.csv", big, "text/csv")})
    assert r.status_code == 413 or "larger than" in r.text
    # Windows-1252 is read with a note
    r = client.post("/stock/import", data={"csrf": csrf},
                    files={"file": ("x.csv", "Part;Location;Quantity\r\nDyse \xe6\xf8\xe5;Hylle;2\r\n".encode("cp1252"),
                                    "text/csv")}, follow_redirects=False)
    preview = client.get(r.headers["location"]).text
    assert "Windows-1252" in preview and "Dyse æøå" in preview


def test_viewer_cannot_import_count_or_change_settings(client):
    login(client, "leser", VIEWER_PW)
    assert client.get("/stock/import").status_code == 403
    assert client.get("/stock/settings").status_code == 403
    assert client.get("/stock/count").status_code == 403
    page = client.get("/stock").text
    assert 'href="/stock/import"' not in page and "History" in page


def test_counting_mode_is_off_by_default_and_works_when_on(client, services):
    login(client, "op", OP_PW)
    repo = StockRepo(services.db)
    loc = loc_of(repo)
    item, _, _ = repo.add_part("op", parse_part({"name": "Belt"}, "part"), loc, 4)
    assert 'href="/stock/count"' not in client.get("/stock").text
    assert client.get("/stock/count", follow_redirects=False).status_code == 303
    csrf = _csrf(client, "/stock/settings")
    assert client.post("/stock/count/save", data={"csrf": csrf, f"c_{item}_{loc}": "1"}).status_code == 403
    client.post("/stock/settings", data={"csrf": csrf, "section": "count", "count_mode": "1"})
    assert 'href="/stock/count"' in client.get("/stock").text
    choose = client.get("/stock/count").text
    assert f"/stock/count?loc={loc}" in choose and "/stock/count?all=1" in choose
    page = client.get(f"/stock/count?loc={loc}").text
    assert f'name="c_{item}_{loc}"' in page and 'id="countScan"' in page
    preview = client.post("/stock/count/preview", data={"csrf": csrf, f"c_{item}_{loc}": "2", "scope": "Hovedlager",
                                                         "query": f"loc={loc}"})
    assert "1 of 1 counted rows differ" in preview.text and "−2" in preview.text
    assert '<div class="table-wrap"><table class="table">' in preview.text  # scrolls on its own on a phone
    assert repo.qty(item, loc) == 4  # the preview saves nothing
    client.post("/stock/count/save", data={"csrf": csrf, f"c_{item}_{loc}": "2", "scope": "Hovedlager"})
    assert repo.qty(item, loc) == 2
    hist = client.get("/stock/history").text
    assert "Counted" in hist and "1 counted, 1 changed" in hist
    # from the item's page (a label scanned with the phone)
    client.post(f"/stock/i/{item}/count", data={"csrf": csrf, f"c_{loc}": "5"})
    assert repo.qty(item, loc) == 5


def test_settings_page_and_menu(client, services):
    login(client, "op", OP_PW)
    page = client.get("/stock/settings")
    assert page.status_code == 200
    for anchor in ('id="locations"', 'id="options"', 'id="import"', 'id="warnings"', 'id="count"'):
        assert anchor in page.text
    assert 'href="/stock/settings"' in client.get("/settings").text  # in the Settings menu
    csrf = csrf_of(page.text)
    client.post("/stock/locations", data={"csrf": csrf, "back": "/stock/settings#locations", "name": "Shelf A",
                                          "area": "Workshop"})
    repo = StockRepo(services.db)
    assert repo.areas() == ["Workshop"]
    repo.add_part("op", parse_part({"name": "X", "supplier": "ACME"}, "part"), loc_of(repo), 1)
    client.post("/stock/options/supplier/rename", data={"csrf": csrf, "old": "ACME", "new": "Acme AS"})
    assert repo.options()["supplier"][0] == "Acme AS"
    r = client.post("/stock/options/supplier/remove", data={"csrf": csrf, "value": "Acme AS"})
    assert "Rename it or merge it" in r.text


def test_attention_shows_low_stock_when_on(client, services):
    login(client, "op", OP_PW)
    repo = StockRepo(services.db)
    repo.add_part("op", parse_part({"name": "Nozzle", "low_below": "5"}, "part"), loc_of(repo), 2)
    page = client.get("/attention").text
    assert "Parts and supplies below the warn level (1): Nozzle" in page and 'href="/stock?tab=parts&amp;low=1"' in page
    client.post("/stock/settings", data={"csrf": _csrf(client, "/stock/settings"), "section": "warnings"})
    assert "below the warn level" not in client.get("/attention").text


def test_going_low_sends_a_notification_to_receivers_that_chose_it(client, services):
    from app.domain.notify import EVENTS
    assert "stock_low" in EVENTS
    sent = []
    client.app.state.notifier.dispatch = lambda events: sent.extend(events)
    login(client, "op", OP_PW)
    repo = StockRepo(services.db)
    item, _, _ = repo.add_part("op", parse_part({"name": "Nozzle", "low_below": "2"}, "part"), loc_of(repo), 2)
    csrf = _csrf(client)
    client.post("/stock/step", data={"csrf": csrf, "back": "/stock", "item": item, "loc": loc_of(repo), "d": "-1"})
    assert [(e.kind, e.name, e.texts["en"]) for e in sent] == [("stock_low", "Nozzle",
                                                               "1 left; warn when fewer than 2.")]
    client.post("/stock/settings", data={"csrf": csrf, "section": "warnings", "attention": "1"})  # notify off
    client.post("/stock/step", data={"csrf": csrf, "back": "/stock", "item": item, "loc": loc_of(repo), "d": "-1"})
    assert len(sent) == 1


def test_buttons_that_open_a_dialog_end_in_an_ellipsis():
    """The 1.0.16 rule: "…" only where a dialog opens (or the form asks first), with no space before it."""
    import json
    from pathlib import Path
    en = json.loads(Path("app/web/i18n/en.json").read_text(encoding="utf-8"))
    for key in ("stock.add", "stock.edit", "stock.remove_row", "stock.batch_undo", "stock.loc_delete", "stock.labels_print"):
        assert en[key].endswith("…") and not en[key].endswith(" …"), key
    for key in ("stock.count", "stock.import", "stock.labels", "stock.edit_col"):  # open a page, or a column header
        assert not en[key].endswith("…"), key


def test_label_address_is_for_administrators_only(client, services):
    """Security review 2026-12-09: the address goes into every printed QR code, so an operator cannot set it."""
    login(client, "op", OP_PW)
    page = client.get("/stock/settings").text
    assert 'name="label_base"' not in page and 'id="labels"' not in page
    r = client.post("/stock/settings", data={"csrf": _csrf(client, "/stock/settings"), "section": "labels",
                                             "label_format": "a4", "label_base": "http://farm.lan"},
                    follow_redirects=False)
    assert r.status_code == 403
    assert services.db.execute("SELECT COUNT(*) FROM audit_log WHERE action='stock_label_base_changed'"
                               ).fetchone()[0] == 0


@pytest.mark.parametrize("base", ["https://evil.example.com", "https://printfarm.local@evil.example.com",
                                  "http://farm.lan/../x", "http://farm.lan/path", "http://farm.lan?x=1",
                                  "http://farm.lan:99999", "ftp://farm.lan", "javascript:alert(1)"])
def test_label_address_must_be_a_host_the_app_answers_to(client, services, base):
    login(client, "admin", ADMIN_PW)
    r = client.post("/stock/settings", data={"csrf": _csrf(client, "/stock/settings"), "section": "labels",
                                             "label_format": "a4", "label_base": base})
    assert "Not saved" in r.text
    assert "evil" not in client.get("/stock/labels?tab=parts").text


def test_label_address_change_is_logged_with_old_and_new(client, services):
    login(client, "admin", ADMIN_PW)
    for base in ("http://192.168.1.50:8000", "https://farm.lan", ""):
        client.post("/stock/settings", data={"csrf": _csrf(client, "/stock/settings"), "section": "labels",
                                             "label_format": "a4", "label_base": base})
    rows = services.db.execute("SELECT detail FROM audit_log WHERE action='stock_label_base_changed' "
                                    "ORDER BY id").fetchall()
    assert [r[0] for r in rows] == ["(this address) -> http://192.168.1.50:8000",
                                    "http://192.168.1.50:8000 -> https://farm.lan", "https://farm.lan -> (this address)"]
