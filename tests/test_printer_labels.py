"""Settings › Printers › Print labels (docs/features/printer-labels.md): the fields and their defaults, the sizes
and the check that they fit, what a small label drops, the sheets, the QR content, and that no access code or
password ever reaches the page."""
from __future__ import annotations

import json
import re

import pytest
from fastapi.testclient import TestClient

from app import qr
from app.adapters.registry import AdapterFactory
from app.domain import printer_labels as pl
from app.domain.manager import StatusManager
from app.racks import RackRepo
from app.web.app import create_app
from tests.conftest import Services, csrf_of, login

# Documentation addresses (192.0.2.0/24): nothing real is ever reached.
BAMBU = {"vendor": "bambu", "name": "Alfa", "model": "P1S", "host": "192.0.2.10",
         "serial": "TESTSERIAL00001", "access_code": "ABCD1234"}
PRUSA = {"vendor": "prusa", "name": "Bravo", "model": "CORE One", "host": "192.0.2.11",
         "username": "maker", "password": "test-prusa-pw"}


# --- the domain ---------------------------------------------------------------------------------------------
def test_defaults_are_the_chosen_fields_with_serial_off():
    c = pl.default_choices()
    on = {k for k, v in c.fields.items() if v}
    assert on == {"short", "name", "model", "place", "nozzle", "read_only", "qr", "help"}
    assert c.size == "a4-2x5" and c.cut and c.text == "normal"


def test_every_preset_fits_its_page():
    for key, layout in pl.PRESETS.items():
        assert pl.fits(layout), key
    assert pl.PRESETS["a4-3x8"].per_page == 24 and pl.PRESETS["62x29"].single


def test_custom_size_is_checked_and_must_fit():
    lay = pl.custom_layout({"page": "a4", "width": "63,5", "height": "38.1", "cols": "3", "rows": "7",
                            "top": "15", "left": "7", "gap_x": "2", "gap_y": "0"})
    assert (lay.width, lay.height, lay.per_page) == (63.5, 38.1, 21) and pl.fits(lay)
    for bad, key in (({"cols": "4", "width": "70"}, "plabels.err.fit"), ({"width": "abc"}, "plabels.err.number"),
                     ({"width": "1000"}, "plabels.err.number"), ({"cols": "2.5"}, "plabels.err.number"),
                     ({"page": "a3"}, "plabels.err.page"), ({"width": "nan"}, "plabels.err.number")):
        data = {"page": "a4", "width": "60", "height": "30", "cols": "3", "rows": "8", **bad}
        with pytest.raises(pl.LabelError) as e:
            pl.custom_layout(data)
        assert e.value.key == key
    # One label per page ignores counts and margins
    single = pl.custom_layout({"page": "label", "width": "40", "height": "20", "cols": "9", "top": "50"})
    assert single.width == 40
    assert single.per_page == 1 and single.top == 0 and single.page_size == (40, 20)


def test_choices_round_trip_and_a_damaged_value_falls_back():
    c = pl.choices_from_form({"size": "custom", "c_page": "letter", "c_width": "90", "c_height": "50", "c_cols": "2",
                              "c_rows": "5", "text": "large", "cut": "", "band": "model"}, ["name", "qr", "serial"])
    back = pl.load_choices(c.to_json())
    assert back.size == "custom" and back.layout.page == "letter" and back.text == "large" and not back.cut
    assert {k for k, v in back.fields.items() if v} == {"name", "qr", "serial"} and back.band == "model"
    assert pl.default_choices().band == "none"
    assert pl.choices_from_form({"band": "rainbow"}, []).band == "none"
    assert pl.load_choices("{not json").size == pl.DEFAULT_PRESET
    assert pl.load_choices(json.dumps({"size": "custom", "custom": {"width": "9999"}})).size == pl.DEFAULT_PRESET
    with pytest.raises(pl.LabelError):
        pl.choices_from_form({"size": "a5"}, [])


def test_a_small_label_drops_fields_in_order_and_keeps_name_and_qr():
    every = {k: True for k in pl.FIELD_KEYS}
    has = ["farm", "short", "name", "model", "place", "nozzle", "serial", "read_only"]
    big = pl.fitted(every, pl.PRESETS["a4-2x5"], has=has)
    assert {"name", "qr", "model", "place", "nozzle"} <= set(big)
    small = pl.fitted(every, pl.PRESETS["54x25"], has=has)
    assert "name" in small and "qr" in small
    assert len(small) < len(big)
    for dropped in ("date", "farm"):
        assert dropped not in small
    # Larger text leaves room for less
    assert len(pl.fitted(every, pl.PRESETS["a4-3x8"], "large", has=has)) <= len(pl.fitted(every, pl.PRESETS["a4-3x8"], "small", has=has))
    # A field the printer has no value for is left out; with name and short name both off, the name stays
    assert "place" not in pl.fitted(every, pl.PRESETS["a4-2x5"], has=["name"])
    assert "name" in pl.fitted({"qr": True}, pl.PRESETS["a4-2x5"], has=["name"])


def test_a_label_too_small_for_a_readable_code_drops_it_and_keeps_the_name():
    tiny = pl.Layout("label", 25, 10)  # below the custom minimum, as an old stored value could be
    assert not pl.qr_fits(tiny) and pl.fitted({"name": True, "qr": True}, tiny, has=["name"]) == ["name"]
    smallest = pl.custom_layout({"page": "label", "width": "25", "height": "12"})
    assert pl.qr_fits(smallest) and "qr" in pl.fitted({"name": True, "qr": True}, smallest, has=["name"])
    for key, low in (("width", "24"), ("height", "11")):
        with pytest.raises(pl.LabelError):
            pl.custom_layout({"page": "label", "width": "40", "height": "20", key: low})
    for layout in pl.PRESETS.values():
        assert pl.qr_fits(layout)
    # Without the code the help line and the date stand in the text column, and the CSS reserves nothing under it
    assert pl.under_lines({"qr": True, "help": True, "name": True}, tiny) == 0


def test_sheets_copies_start_and_cap():
    lay = pl.PRESETS["a4-2x5"]  # 10 a page
    pages = pl.sheets(["a", "b", "c"], lay, copies=2, start=4)
    assert pages == [[None, None, None, "a", "a", "b", "b", "c", "c", None][:9]]
    assert len(pl.sheets(list(range(12)), lay)) == 2
    assert pl.sheets([], lay) == []
    total = sum(1 for p in pl.sheets(list(range(400)), lay, copies=10) for x in p if x is not None)
    assert total == pl.MAX_LABELS
    assert pl.sheets(["a"], lay, start=99)[0].index("a") == 9  # start is held to the page


def test_page_css_is_numbers_only():
    css = pl.page_css(pl.PRESETS["62x29"], "large", cut=False)
    assert "@page { size: 62mm 29mm; margin: 0; }" in css and "border-color: transparent" in css
    assert "border-color: transparent" in pl.page_css(pl.PRESETS["62x29"], cut=True)  # no cut lines on a roll
    css = pl.page_css(pl.PRESETS["a4-2x5"])
    assert "border-color: transparent" not in css
    assert "size: 210mm 297mm" in css and "repeat(2, 100mm)" in css and "padding: 11mm 0 0 5mm" in css


# --- the page -----------------------------------------------------------------------------------------------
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
    return rows["Alfa"], rows["Bravo"]


def _save(c, **form):
    data = {"csrf": csrf_of(c.get("/admin/printer-labels").text), "size": "a4-2x5", "text": "normal", "cut": "1",
            "f": ["name", "model", "place", "qr", "help"], **form}
    return c.post("/admin/printer-labels", data=data, follow_redirects=False)


def test_the_page_shows_a_label_per_printer_with_a_qr_to_the_printer(setup):
    svc, manager, racks, c = setup
    with c:
        a, b = _two(svc, c)
        page = c.get("/admin/printer-labels").text
    assert page.count('<svg class="qr"') == 2 and "Print 2 labels" in page
    assert "Alfa" in page and "Bravo" in page and "Bambu Lab P1S" in page
    # The QR code holds the address that opens the printer's panel
    assert qr.svg(f"http://testserver/?printer={a}", label="Alfa") in page
    assert 'href="/admin/printer-labels.css?v=' in page


def test_no_access_code_or_password_even_with_serial_and_address_on(setup):
    svc, manager, racks, c = setup
    with c:
        a, b = _two(svc, c)
        assert _save(c, f=list(pl.FIELD_KEYS)).status_code == 303
        page = c.get("/admin/printer-labels").text
        css = c.get("/admin/printer-labels.css").text
    assert "SN TESTSERIAL00001 · 192.0.2.10" in page and "192.0.2.11" in page
    for secret in ("ABCD1234", "test-prusa-pw", "maker"):
        assert secret not in page and secret not in css


def test_serial_and_address_are_off_by_default(setup):
    svc, _, _, c = setup
    with c:
        _two(svc, c)
        page = c.get("/admin/printer-labels").text
    assert "TESTSERIAL00001" not in page and "192.0.2.10" not in page


def test_choices_are_saved_and_the_selection_stays_in_the_address(setup):
    svc, manager, racks, c = setup
    with c:
        a, b = _two(svc, c)
        r = _save(c, size="62x29", pick="some", p=[a], n="3", f=["name", "qr"])
        assert r.status_code == 303 and r.headers["location"] == f"/admin/printer-labels?pick=some&p={a}&n=3"
        page = c.get(r.headers["location"]).text
        css = c.get("/admin/printer-labels.css").text
    assert page.count('<svg class="qr"') == 3 and "Bravo" not in page.split("<main")[1]
    assert "size: 62mm 29mm" in css
    saved = pl.load_choices(svc.db.one("SELECT value FROM settings WHERE key = ?", (pl.SETTING_KEY,))["value"])
    assert saved.size == "62x29" and not saved.fields["model"]


def test_a_custom_size_that_does_not_fit_is_refused_and_nothing_saved(setup):
    svc, _, _, c = setup
    with c:
        _two(svc, c)
        r = _save(c, size="custom", c_page="a4", c_width="150", c_height="40", c_cols="2", c_rows="5")
        assert r.status_code == 303
        page = c.get(r.headers["location"]).text
    assert "do not fit on the page" in page
    assert svc.db.one("SELECT value FROM settings WHERE key = ?", (pl.SETTING_KEY,)) is None


def test_rack_place_and_colour_band(setup):
    svc, manager, racks, c = setup
    with c:
        a, b = _two(svc, c)
        rid = racks.create("Rack A")
        csrf = csrf_of(c.get("/admin/printers").text)
        c.post(f"/admin/printers/{a}/place", data={"csrf": csrf, "rack_id": rid, "position": "3", "short_name": "A3"})
        page = c.get(f"/admin/printer-labels?pick=rack:{rid}").text
        assert "has-band" not in page  # none by default
        _save(c, f=["short", "name", "place", "qr"], pick=f"rack:{rid}", band="rack")
        page = c.get(f"/admin/printer-labels?pick=rack:{rid}").text
        _save(c, f=["name", "qr"], band="model")
        by_model = c.get("/admin/printer-labels").text.split("<main")[1]
    main = page.split("<main")[1]
    assert "Alfa" in main and "Bravo" not in main
    pos = svc.repo.get(a)["position"]
    assert f"Rack A · Pos {pos}" in main and '<b class="short">A3</b>' in main and "has-band grp-1" in main
    # Per model: the two models (CORE One, P1S) in name order get colours 1 and 2
    assert by_model.count("has-band grp-1") == 1 and by_model.count("has-band grp-2") == 1


def test_the_qr_address_is_shared_with_stock_and_checked(setup):
    svc, _, _, c = setup
    with c:
        a, _ = _two(svc, c)
        r = _save(c, base="https://evil.example")
        page = c.get(r.headers["location"]).text
        assert "Use an address this app answers to" in page
        _save(c, base="http://192.0.2.5:8000")
        page = c.get("/admin/printer-labels").text
    assert f"http://192.0.2.5:8000/?printer={a}" not in page  # the address is in the code, not as text
    assert qr.svg(f"http://192.0.2.5:8000/?printer={a}", label="Alfa") in page
    assert svc.db.one("SELECT value FROM settings WHERE key = 'stock.label_base'")["value"] == "http://192.0.2.5:8000"


def test_admins_only_and_the_post_needs_the_csrf_token(setup):
    svc, _, _, c = setup
    with c:
        _two(svc, c)
        svc.auth.create_user("op", "op-password-123", "operator")
        assert c.post("/admin/printer-labels", data={"size": "62x29"}, follow_redirects=False).status_code in (400, 403)
        c.post("/logout", data={"csrf": csrf_of(c.get("/").text)})
        login(c, "op", "op-password-123")
        assert c.get("/admin/printer-labels", follow_redirects=False).status_code in (302, 303, 403)
        assert c.get("/admin/printer-labels.css", follow_redirects=False).status_code in (302, 303, 403)


def test_links_from_the_printer_list_and_the_edit_page(setup):
    svc, _, _, c = setup
    with c:
        a, b = _two(svc, c)
        page = c.get("/admin/printers").text
        assert 'href="/admin/printer-labels"' in page and 'name="action" value="labels"' in page
        assert f"/admin/printer-labels?pick=some&amp;p={a}" in c.get(f"/admin/printers/{a}/edit").text
        r = c.post("/admin/printers/bulk", data={"csrf": csrf_of(page), "action": "labels", "pid": [a, b]},
                   follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"] == f"/admin/printer-labels?pick=some&p={a}&p={b}"


def test_every_new_text_is_in_english():
    en = json.load(open("app/web/i18n/en.json", encoding="utf-8"))
    src = open("app/web/templates/printer_labels.html", encoding="utf-8").read() + \
        open("app/web/printer_labels_web.py", encoding="utf-8").read() + open("app/domain/printer_labels.py").read()
    keys = set(re.findall(r"""['"](plabels\.[a-z_.]+)['"]""", src))
    for k in pl.FIELD_KEYS:
        keys.add("plabels.f." + k)
    for k in ("serial", "farm", "read_only", "nozzle"):
        keys.add(f"plabels.f.{k}_help")
    keys |= {f"plabels.band.{x}" for x in pl.BANDS}
    keys |= {f"plabels.page.{x}" for x in ("a4", "letter", "label")} | {f"plabels.text.{x}" for x in pl.TEXT_SIZES}
    keys |= {f"plabels.c.{x}" for x in ("page", *pl.LIMITS)} | {"plabels.side.left", "plabels.side.right"}
    missing = sorted(k for k in keys if k not in en and not k.endswith((".", "_")))
    assert missing == []
