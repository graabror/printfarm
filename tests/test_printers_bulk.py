"""Settings › Printers: one selection for archive, restore, move to a rack, export and delete (feedback #33)."""
from __future__ import annotations

import re

import pytest
from fastapi.testclient import TestClient

from app.adapters.registry import AdapterFactory
from app.domain.manager import StatusManager
from app.racks import RackRepo
from app.web.app import create_app
from tests.conftest import Services, csrf_of, login

# Documentation addresses (192.0.2.0/24): nothing real is ever reached.
BAMBU = {"vendor": "bambu", "name": "Alfa", "model": "P1S", "host": "192.0.2.10",
         "serial": "TESTSERIAL00001", "access_code": "ABCD1234"}
PRUSA = {"vendor": "prusa", "name": "Bravo", "model": "CORE One", "host": "192.0.2.11",
         "username": "maker", "password": "test-prusa-pw"}


@pytest.fixture
def setup(tmp_path):
    svc = Services(str(tmp_path / "db.sqlite3"))
    manager = StatusManager([], AdapterFactory(svc.repo))
    racks = RackRepo(svc.db)
    client = TestClient(create_app(manager, svc.auth, svc.repo, racks=racks, start_manager=False))
    return svc, manager, racks, client


def _two(svc, c):
    login(c)
    for p in (BAMBU, PRUSA):
        c.post("/admin/printers", data={**p, "csrf": csrf_of(c.get("/").text)})
    rows = {r["name"]: r["id"] for r in svc.repo.list()}
    return rows["Alfa"], rows["Bravo"], csrf_of(c.get("/admin/printers").text)


def test_the_page_has_one_selection_and_compact_rows(setup):
    svc, _, _, c = setup
    with c:
        a, b, _ = _two(svc, c)
        page = c.get("/admin/printers").text
    assert 'id="bulkPrinters"' in page and 'id="selectAll"' in page
    for value in ("archive", "move", "delete"):
        assert f'name="action" value="{value}"' in page
    assert f'value="{a}" form="bulkPrinters"' in page and f'value="{b}" form="bulkPrinters"' in page
    # No row buttons for archive or delete (operator 2026-12-09): only through the ticks.
    assert f"/admin/printers/{a}/delete" not in page and f"/admin/printers/{a}/toggle" not in page
    # Restore only when there are archived printers.
    assert 'value="restore"' not in page
    # Connection data stays as before: the serial masked, never the access code or password.
    assert "TESTSERIAL00001" not in page and "ABCD1234" not in page and "test-prusa-pw" not in page


def test_nothing_ticked_is_refused(setup):
    svc, _, _, c = setup
    with c:
        _, _, csrf = _two(svc, c)
        for action in ("archive", "restore", "move", "delete"):
            r = c.post("/admin/printers/bulk", data={"csrf": csrf, "action": action})
            assert r.status_code == 400 and "Tick at least one printer." in r.text
        assert len(svc.repo.list()) == 2


def _key(page: str) -> str:
    return re.search(r'name="delete_key" value="([0-9a-f]+)"', page).group(1)


def test_bulk_needs_admin_and_csrf(setup):
    svc, _, _, c = setup
    with c:
        a, _, csrf = _two(svc, c)
        key = _key(c.post("/admin/printers/bulk", data={"csrf": csrf, "action": "delete", "pid": a}).text)
        assert c.post("/admin/printers/bulk", data={"csrf": "wrong", "action": "delete_confirmed",
                                                    "delete_key": key}).status_code == 403
        c.post("/logout", data={"csrf": csrf})
        r = c.post("/admin/printers/bulk", data={"csrf": csrf, "action": "delete_confirmed", "delete_key": key},
                   follow_redirects=False)
        assert r.status_code in (303, 401, 403)
    assert svc.repo.get(a) is not None


def test_archive_and_restore_several(setup):
    svc, manager, _, c = setup
    with c:
        a, b, csrf = _two(svc, c)
        r = c.post("/admin/printers/bulk", data={"csrf": csrf, "action": "archive", "pid": [a, b]},
                   follow_redirects=False)
        assert r.status_code == 303
        assert not svc.repo.get(a)["enabled"] and not svc.repo.get(b)["enabled"]
        assert a not in manager.configs and b not in manager.configs
        page = c.get("/admin/printers").text
        assert 'data-state="archived" aria-pressed="false">Archived <b>2</b>' in page and 'value="restore"' in page
        assert f'value="{a}" form="bulkPrinters" class="printer-pick" data-archived="1"' in page
        c.post("/admin/printers/bulk", data={"csrf": csrf, "action": "restore", "pid": [a]})
    assert svc.repo.get(a)["enabled"] and not svc.repo.get(b)["enabled"]
    events = [e["action"] for e in svc.db.all("SELECT action FROM audit_log ORDER BY id")]
    assert events.count("printer_archived") == 2 and events.count("printer_restored") == 1


def test_move_several_to_a_rack_and_out(setup):
    svc, _, racks, c = setup
    rid = racks.create("Workshop A")
    with c:
        a, b, csrf = _two(svc, c)
        c.post("/admin/printers/bulk", data={"csrf": csrf, "action": "move", "pid": [a, b], "rack_id": rid})
        assert svc.repo.get(a)["rack_id"] == rid and svc.repo.get(b)["rack_id"] == rid
        assert "Workshop A" in c.get("/admin/printers").text
        c.post("/admin/printers/bulk", data={"csrf": csrf, "action": "move", "pid": [a], "rack_id": ""})
        assert svc.repo.get(a)["rack_id"] is None and svc.repo.get(b)["rack_id"] == rid
        r = c.post("/admin/printers/bulk", data={"csrf": csrf, "action": "move", "pid": [a, b], "rack_id": "sim:x"})
        assert r.status_code == 400 and svc.repo.get(a)["rack_id"] is None and svc.repo.get(b)["rack_id"] == rid


def test_a_move_that_fails_half_way_keeps_status_in_step(setup, monkeypatch):
    """L2: should one placement fail after another succeeded, the placements are synced all the same."""
    from app.racks import RackError
    from app.i18n import Msg
    svc, manager, racks, c = setup
    rid = racks.create("Workshop A")
    real = racks.place
    calls = []

    def place(pid, *args, **kw):
        calls.append(pid)
        if len(calls) == 2:
            raise RackError(Msg("rack.err.short"))
        return real(pid, *args, **kw)

    with c:
        a, b, csrf = _two(svc, c)
        monkeypatch.setattr(racks, "place", place)
        r = c.post("/admin/printers/bulk", data={"csrf": csrf, "action": "move", "pid": [a, b], "rack_id": rid})
        assert r.status_code == 400 and "Moved 1 of 2, then stopped:" in r.text
    moved = calls[0]
    assert svc.repo.get(moved)["rack_id"] == rid
    assert manager.configs[moved].rack_id == rid  # Status sees the move that happened


def test_delete_asks_first_with_how_many_and_which(setup):
    svc, manager, _, c = setup
    with c:
        a, b, csrf = _two(svc, c)
        r = c.post("/admin/printers/bulk", data={"csrf": csrf, "action": "delete", "pid": [a]})
        # The first post deletes nothing: it shows the count and the names, and gives a one-time key.
        assert r.status_code == 200 and len(svc.repo.list()) == 2
        assert "Delete these printers (1)?" in r.text and "<li>Alfa" in r.text and "<li>Bravo" not in r.text
        assert "Delete for good (1)" in r.text and "past jobs stay in the job history." in r.text
        key = _key(r.text)
        # The key deletes the printers it was given for, not what is ticked when it is spent.
        r = c.post("/admin/printers/bulk", data={"csrf": csrf, "action": "delete_confirmed", "delete_key": key,
                                                 "pid": [a, b]}, follow_redirects=False)
        assert r.status_code == 303
        assert svc.repo.get(a) is None and svc.repo.get(b) is not None and a not in manager.configs
        assert "Printers deleted: 1." in c.get("/admin/printers").text
        # Spent: the same key again deletes nothing.
        r = c.post("/admin/printers/bulk", data={"csrf": csrf, "action": "delete_confirmed", "delete_key": key})
        assert r.status_code == 400 and "Nothing was deleted" in r.text
    assert svc.repo.get(b) is not None
    rows = svc.db.all("SELECT action, target FROM audit_log WHERE action = 'printer_deleted'")
    assert [(x["action"], x["target"]) for x in rows] == [("printer_deleted", a)]


def test_a_crafted_confirm_without_the_key_deletes_nothing(setup):
    svc, _, _, c = setup
    with c:
        a, b, csrf = _two(svc, c)
        for data in ({}, {"delete_key": "0" * 32}, {"confirm_pid": [a, b]}, {"pid": [a, b]}):
            r = c.post("/admin/printers/bulk", data={"csrf": csrf, "action": "delete_confirmed", **data})
            assert r.status_code == 400
    assert len(svc.repo.list()) == 2


def test_a_key_from_another_session_deletes_nothing(setup):
    svc, _, _, c = setup
    with c:
        a, _, csrf = _two(svc, c)
        key = _key(c.post("/admin/printers/bulk", data={"csrf": csrf, "action": "delete", "pid": a}).text)
    other = TestClient(c.app)
    with other:
        login(other)
        csrf2 = csrf_of(other.get("/admin/printers").text)
        r = other.post("/admin/printers/bulk", data={"csrf": csrf2, "action": "delete_confirmed", "delete_key": key})
        assert r.status_code == 400
    assert svc.repo.get(a) is not None


def test_enter_can_never_confirm_a_delete_nor_archive(setup):
    """Enter in a field submits its form with the first submit button (M1): the passphrase exports, and the
    delete confirmation is a form of its own with no field to type in."""
    svc, _, _, c = setup
    with c:
        a, _, csrf = _two(svc, c)
        for page in (c.get("/admin/printers").text,
                     c.post("/admin/printers/bulk", data={"csrf": csrf, "action": "delete", "pid": a}).text):
            bulk = page[page.index('id="bulkPrinters"'):]
            bulk = bulk[:bulk.index("</form>")]
            first = re.search(r'<button type="submit"[^>]*value="([a-z_]+)"', bulk).group(1)
            assert first == "export"
            assert "delete_confirmed" not in bulk and 'name="passphrase"' in bulk
        confirm = page[page.index('id="deleteConfirm"'):]
        confirm = confirm[:confirm.index("</form>")]
        assert "delete_confirmed" in confirm
        assert not re.search(r'<input (?![^>]*type="hidden")', confirm)  # nothing to press Enter in
        assert 'form="deleteConfirm"' not in page


def test_delete_marks_printers_that_are_printing(setup, monkeypatch):
    svc, manager, _, c = setup
    with c:
        a, b, csrf = _two(svc, c)
        page = c.post("/admin/printers/bulk", data={"csrf": csrf, "action": "delete", "pid": [a, b]}).text
        assert "printing now" not in page and "printfarm stops following it" not in page
        real = manager.view

        def view(pid):
            v = real(pid)
            if pid == a:
                v = {**v, "fields": {**v["fields"], "state": {**v["fields"]["state"], "known": True, "value": "PRINTING"}}}
            return v

        monkeypatch.setattr(manager, "view", view)
        page = c.post("/admin/printers/bulk", data={"csrf": csrf, "action": "delete", "pid": [a, b]}).text
    assert '<li>Alfa <span class="chip busy">printing now</span></li>' in page and "<li>Bravo</li>" in page
    assert "goes on at the printer, but printfarm stops following it" in page


def test_export_from_the_shared_selection(setup):
    svc, _, _, c = setup
    with c:
        a, _, csrf = _two(svc, c)
        r = c.post("/admin/printers/bulk", data={"csrf": csrf, "action": "export", "pid": [a],
                                                 "passphrase": "long-phrase-123", "passphrase2": "long-phrase-123"})
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    assert [p["name"] for p in r.json()["printers"]] == ["Alfa"] and "ABCD1234" not in r.text


def test_unknown_action_is_refused(setup):
    svc, _, _, c = setup
    with c:
        a, _, csrf = _two(svc, c)
        r = c.post("/admin/printers/bulk", data={"csrf": csrf, "action": "melt", "pid": [a]})
        assert r.status_code == 400 and "Choose an action for the ticked printers." in r.text
    assert svc.repo.get(a) is not None


def test_filter_and_sort_data_on_each_row(setup):
    """Option A (2026-12-18): "+ Filter" offers brand and model, rack and "Not in a rack" with how many each would
    show; the state chips count; the rows carry what printers.js filters and sorts on."""
    svc, _, racks, c = setup
    rid = racks.create("Workshop A")
    with c:
        a, b, csrf = _two(svc, c)
        c.post("/admin/printers/bulk", data={"csrf": csrf, "action": "move", "pid": [a], "rack_id": rid})
        c.post("/admin/printers/bulk", data={"csrf": csrf, "action": "archive", "pid": [b]})
        page = c.get("/admin/printers").text
    assert 'id="filterPop"' in page and 'id="pSort"' in page and 'id="filterLabel" data-l="+ Filter"' in page
    assert 'value="v:bambu" data-label="Bambu Lab"> <span>Bambu Lab</span> <span class="n">1</span>' in page
    assert 'value="m:bambu:P1S" data-label="P1S"' in page
    assert f'value="r:{rid}" data-label="Workshop A"> <span>Workshop A</span> <span class="n">1</span>' in page
    assert 'value="-" data-label="Not in a rack"> <span>Not in a rack</span> <span class="n">0</span>' in page
    assert 'data-state="" aria-pressed="true">All <b>1</b>' in page
    assert 'data-state="archived" aria-pressed="false">Archived <b>1</b>' in page
    assert 'data-vendor="bambu" data-model="P1S"' in page and f'data-rack="{rid}"' in page
    assert 'data-state="archived"' in page and 'data-rack-sort="0000.000.' in page
    assert 'data-rack-name="Workshop A"' in page and 'data-template="Showing § of ¤ printers"' in page
    # Sorting by the column headings, the name first.
    assert '<th scope="col" class="pc-name" data-sort="name" aria-sort="ascending">' in page
    for key in ("model", "place", "conn", "seen"):
        assert f'data-sort="{key}"><button type="button" class="sort-btn">' in page


def test_rows_of_racks_are_offered_when_rows_are_on(setup):
    svc, _, racks, c = setup
    svc.db.execute("INSERT INTO settings (key, value, updated_at) VALUES ('feature.rows', '1', '2026-12-09')")
    row = racks.create_row("North")
    rid = racks.create("Workshop A")
    svc.db.execute("INSERT INTO rack_row_members (rack_id, row_id, sort) VALUES (?, ?, 0)", (rid, row))
    with c:
        a, _, csrf = _two(svc, c)
        c.post("/admin/printers/bulk", data={"csrf": csrf, "action": "move", "pid": [a], "rack_id": rid})
        page = c.get("/admin/printers").text
    assert f'value="row:{row}" data-label="North"> <span>North</span> <span class="n">1</span>' in page
    assert f'data-row="{row}"' in page and 'data-row-name="North"' in page
    assert "north" in re.search(r'<tr class="prow" data-name="alfa[^"]*"', page).group(0)  # the search finds the row


def _printing(monkeypatch, manager, pid):
    real = manager.view

    def view(p):
        v = real(p)
        if p == pid:
            v = {**v, "fields": {**v["fields"], "state": {**v["fields"]["state"], "known": True, "value": "PRINTING"}}}
        return v

    monkeypatch.setattr(manager, "view", view)


def test_a_printer_that_starts_printing_after_the_confirmation_is_not_deleted(setup, monkeypatch):
    svc, manager, _, c = setup
    with c:
        a, b, csrf = _two(svc, c)
        key = _key(c.post("/admin/printers/bulk", data={"csrf": csrf, "action": "delete", "pid": [a, b]}).text)
        _printing(monkeypatch, manager, a)
        r = c.post("/admin/printers/bulk", data={"csrf": csrf, "action": "delete_confirmed", "delete_key": key})
        # Nothing deleted: the confirmation again, with the mark and a new key.
        assert r.status_code == 409 and len(svc.repo.list()) == 2
        assert "started printing after you looked" in r.text
        assert '<li>Alfa <span class="chip busy">printing now</span></li>' in r.text
        new = _key(r.text)
        assert new != key
        assert c.post("/admin/printers/bulk", data={"csrf": csrf, "action": "delete_confirmed",
                                                    "delete_key": key}).status_code == 400  # the old key is spent
        # Confirmed with the mark in sight: now it is deleted.
        c.post("/admin/printers/bulk", data={"csrf": csrf, "action": "delete_confirmed", "delete_key": new})
    assert svc.repo.get(a) is None and svc.repo.get(b) is None


def test_an_expired_key_deletes_nothing(setup, monkeypatch):
    import app.web.app as web
    svc, _, _, c = setup
    with c:
        a, _, csrf = _two(svc, c)
        key = _key(c.post("/admin/printers/bulk", data={"csrf": csrf, "action": "delete", "pid": a}).text)
        later = web.time.monotonic() + 11 * 60
        monkeypatch.setattr(web.time, "monotonic", lambda: later)
        r = c.post("/admin/printers/bulk", data={"csrf": csrf, "action": "delete_confirmed", "delete_key": key})
        assert r.status_code == 400 and "Nothing was deleted" in r.text
    assert svc.repo.get(a) is not None
