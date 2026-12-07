"""Rows of racks: an optional feature (Settings › Features). Off by default, and then nothing shows it."""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app import setup_io
from app.racks import ROWS_KEY, RackError, RackRepo
from tests.conftest import Services, csrf_of, login
from tests.test_web import build


def _on(db) -> None:
    db.execute("INSERT INTO settings (key, value, updated_at) VALUES (?, '1', 't') "
               "ON CONFLICT(key) DO UPDATE SET value = '1'", (ROWS_KEY,))


def _hall(svc: Services):
    racks = RackRepo(svc.db)
    ids = {n: racks.create(n) for n in ("R1", "R2", "R3", "R4")}
    a, b = racks.create_row("A"), racks.create_row("B")
    racks.set_row(ids["R3"], a)
    racks.set_row(ids["R1"], a)
    racks.set_row(ids["R4"], b)
    return racks, ids, a, b


def test_rows_decide_the_order_only_when_the_feature_is_on(services):
    racks, ids, a, b = _hall(services)
    assert [r.name for r in racks.list()] == ["R1", "R2", "R3", "R4"]
    assert all(r.row_id is None for r in racks.list())
    _on(services.db)
    assert [(r.name, r.row_id) for r in racks.list()] == [("R3", a), ("R1", a), ("R4", b), ("R2", None)]
    racks.move_row(b, -1)
    racks.move_in_row(ids["R1"], -1)
    assert [r.name for r in racks.list()] == ["R4", "R1", "R3", "R2"]


def test_a_rack_stands_in_one_row_and_leaves_it_cleanly(services):
    racks, ids, a, b = _hall(services)
    _on(services.db)
    racks.set_row(ids["R1"], b)  # moved: last in the other row
    assert [(r.name, r.row_id) for r in racks.list()] == [("R3", a), ("R4", b), ("R1", b), ("R2", None)]
    racks.set_row(ids["R1"], None)
    racks.delete_row(a)  # the racks of the row stay
    assert [(r.name, r.row_id) for r in racks.list()] == [("R4", b), ("R1", None), ("R2", None), ("R3", None)]
    racks.delete(ids["R4"])
    assert services.db.all("SELECT * FROM rack_row_members") == []


def test_row_names_are_checked(services):
    racks, ids, a, b = _hall(services)
    for bad in ("", "   ", "a"):  # "a" is taken, whatever the case
        with pytest.raises(RackError):
            racks.create_row(bad)
    with pytest.raises(RackError):
        racks.rename_row(b, "A")
    racks.rename_row(a, "a")  # its own name in another case is fine
    with pytest.raises(RackError):
        racks.set_row(ids["R1"], "row-missing")
    with pytest.raises(RackError):
        racks.set_row("no-such-rack", a)


def test_off_by_default_and_switched_on_under_features(clock, services):
    m, f, app = build(clock, services)
    _hall(services)
    with TestClient(app) as c:
        login(c)
        assert c.get("/api/wall").json()["rows"] == []
        assert 'id="rows"' not in c.get("/admin/racks").text
        page = c.get("/admin/features")
        assert page.status_code == 200 and 'name="rows" value="1" >' in page.text  # not ticked
        r = c.post("/admin/features", data={"csrf": csrf_of(page.text), "rows": "1"}, follow_redirects=False)
        assert r.status_code == 303
        snap = c.get("/api/wall").json()
        assert [x["name"] for x in snap["rows"]] == ["A", "B"]
        by_name = {x["name"]: x.get("row") for x in snap["racks"]}
        assert by_name["R1"] == snap["rows"][0]["id"] and by_name["R2"] is None
        racks_page = c.get("/admin/racks").text
        assert 'id="rows"' in racks_page
        r = c.post("/admin/rows", data={"csrf": csrf_of(racks_page), "do": "create", "name": "C"},
                   follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/admin/racks#rows"
        assert [x["name"] for x in c.get("/api/wall").json()["rows"]] == ["A", "B", "C"]
        r = c.post("/admin/rows", data={"csrf": csrf_of(racks_page), "do": "create", "name": "c"},
                   follow_redirects=False)
        assert r.status_code == 400
        assert c.post("/admin/rows", data={"csrf": csrf_of(racks_page), "do": "nonsense"}).status_code == 400
        c.post("/admin/features", data={"csrf": csrf_of(page.text)}, follow_redirects=False)  # off again
        assert c.get("/api/wall").json()["rows"] == []


def test_only_an_administrator_changes_rows_and_features(clock, services):
    m, f, app = build(clock, services)
    with TestClient(app) as c:
        login(c, "leser", "viewer-passord-123")
        assert c.get("/admin/features", follow_redirects=False).status_code in (303, 403)
        assert c.post("/admin/rows", data={"do": "create", "name": "X"}, follow_redirects=False).status_code in (303, 403)
        assert c.post("/admin/features", data={"rows": "1"}, follow_redirects=False).status_code in (303, 403)
    assert RackRepo(services.db).rows() == [] and not RackRepo(services.db).rows_on()


def test_rows_follow_the_setup_file(services):
    racks, ids, a, b = _hall(services)
    _on(services.db)
    data = setup_io.parse(json.dumps(setup_io.export(services.db, services.box)).encode())
    assert data["rack_rows"] == [{"name": "A", "sort": 1, "racks": [ids["R3"], ids["R1"]]},
                                 {"name": "B", "sort": 2, "racks": [ids["R4"]]}]
    new = Services()
    there = RackRepo(new.db)
    own = there.create("R1")  # the same rack under another id
    assert setup_io.preview(new.db, data)["sections"]["rack_rows"]["new"] == ["A", "B"]
    setup_io.apply(new.db, new.box, data, user="admin")
    assert there.rows_on()
    got = [(r.name, r.row_id) for r in there.list()]
    names = {r.id: r.name for r in there.rows()}
    assert [(n, names.get(row)) for n, row in got] == [("R3", "A"), ("R1", "A"), ("R4", "B"), ("R2", None)]
    assert own in {r.id for r in there.list()}
    assert setup_io.preview(new.db, data)["sections"]["rack_rows"]["same"] == ["A", "B"]
