"""Milestone A: tile model, access, racks, plate cleared, Bambu error codes and translations."""
from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.db import Database
from app.domain.status import Connection, PrinterError, StatusDelta
from app.hms import HmsCatalog, HmsImportError, hms_code, parse_file
from app.i18n import LANGS, Msg, Translator
from app.racks import RackError, RackRepo
from app.web.access import AccessPolicy, normalize_mode
from app.web.app import create_app
from app.web.tiles import classify, tile
from tests.conftest import Services, csrf_of, features_on, login, make_manager

ROOT = Path(__file__).resolve().parent.parent
I18N = ROOT / "app" / "web" / "i18n"
TR = Translator(None)


def view(state=None, conn="CONNECTED", fresh="FRESH", errors=None, **fields):
    f = {k: {"known": False, "value": None} for k in (
        "state", "raw_state", "progress_pct", "remaining_s", "job_name", "errors", "firmware", "nozzle_diameter",
        "nozzle_temp", "nozzle_target", "bed_temp", "bed_target", "chamber_temp", "filament", "trays")}
    if state is not None:
        f["state"] = {"known": True, "value": state}
    if errors is not None:
        f["errors"] = {"known": True, "value": errors}
    for k, v in fields.items():
        f[k] = {"known": True, "value": v}
    return {"id": "x", "name": "P1S_1-01", "vendor": "bambu", "model": "P1S", "simulated": False,
            "connection": conn, "connection_detail": None, "freshness": fresh, "last_contact_age_s": 1.0,
            "session": 1, "fields": f, "rack_id": None, "position": None, "short_name": "1-01"}


# --- classification and "needs attention" --------------------------------------------------
@pytest.mark.parametrize("v,kw,cls,attn", [
    (view("PRINTING"), {}, "print", False),
    (view("PREPARING"), {}, "print", False),
    (view("PAUSED"), {}, "pause", False),
    (view("PAUSED", errors=[{"code": "HMS_X", "severity": "error"}]), {}, "error", True),
    (view("FINISHED"), {}, "idle", False),
    (view("FINISHED"), {}, "idle", False),  # finished is idle: the plate is assessed at the next send (docs/features/queue-and-start.md)
    (view("IDLE"), {"start_uncertain": True}, "idle", True),
    (view("ERROR"), {}, "error", True),
    (view("ATTENTION"), {}, "error", True),
    (view(None, conn="DISCONNECTED"), {}, "off", True),
    (view(None, conn="AUTH_FAILED"), {}, "access", True),  # B3: needs a person
    (view(None, conn="CERT_MISMATCH"), {}, "access", True),
    (view("PRINTING", fresh="STALE"), {}, "print", True),
    (view(None), {}, "unknown", False),
])
def test_classification_and_attention(v, kw, cls, attn):
    c = classify(v, **kw)
    assert (c["cls"], c["attention"]) == (cls, attn), c


def test_tile_texts_temperatures_filament_and_unknowns():
    v = view("PRINTING", progress_pct=50.0, remaining_s=3720, nozzle_temp=250.4, nozzle_target=250.0,
             bed_temp=70.0, bed_target=0.0, filament={"source": "ams:1", "type": "PETG", "color": "#1f6feb"})
    d = tile(v, TR, "uk", now=0)
    assert d["d"]["remaining"] == "1 год 2 хв" and d["d"]["progress"] == "50 %"
    # The temperatures are in "temps" (the copy in "d" went in 1.0.16, as nothing read it); target 0 = off
    assert [(x["label"], x["value"]) for x in d["temps"]] == [("Сопло", "250 °C"), ("Стіл", "70 °C")]
    assert "nozzle_temp" not in d["d"] and "bed_temp" not in d["d"] and "class_label" not in d["d"]
    assert d["d"]["filament"] == "PETG · AMS 1, слот 2" and d["color"] == "#1f6feb"
    assert d["d"]["firmware"] == "невідомо" and d["d"]["chamber"] == ""
    assert d["eta_ts"] == 3720  # rounded to the minute
    assert tile(v, TR, "en", now=0)["d"]["filament"] == "PETG · AMS 1, slot 2"


def test_error_text_from_imported_hms_and_override(tmp_path):
    db = Database(":memory:")
    hms = HmsCatalog(db)
    hms.import_files([("hms_en_093.json", json.dumps({"ver": 1, "data": {
        "device_hms": {"en": [{"ecode": "0700600000020001", "intro": "The AMS A Slot 1 is overloaded."}]},
        "device_error": {"en": [{"ecode": "07008010", "intro": "The AMS assist motor is overloaded."}]}}}).encode())],
        "test", "upload")
    tr = Translator(db)
    v = view("PAUSED", errors=[{"code": "HMS_0700_6000_0002_0001", "severity": "warning", "message": None},
                               {"code": "PRINT_ERROR_0700_8010", "severity": "error", "message": None}])
    items = tile(v, tr, "uk", hms=hms, device="093")["errors"]
    assert [i["text"] for i in items] == ["The AMS A Slot 1 is overloaded.", "The AMS assist motor is overloaded."]
    tr.set_override("uk", "hms.PRINT_ERROR_0700_8010", "The assist motor (the reader's own text).", "t", "now")
    assert tile(v, tr, "uk", hms=hms, device="093")["errors"][1]["text"] == "The assist motor (the reader's own text)."
    assert tile(v, tr, "en", hms=hms, device="093")["errors"][1]["text"] == "The AMS assist motor is overloaded."


def _hms_file(errors):
    return json.dumps({"ver": 2, "data": {"device_hms": {"en": []}, "device_error": {
        "en": [{"ecode": c, "intro": t} for c, t in errors.items()]}}}).encode()


def test_error_texts_are_per_model(tmp_path):
    """Beta report #17: the same code can mean something else on another model. The printer gets the text for its
    model; without
        a file for the model only a text all the models agree on is shown, otherwise none (only the code).
    """
    from app.hms import device_of
    db = Database(":memory:")
    hms = HmsCatalog(db)
    r = hms.import_files([
        ("hms_en_093.json", _hms_file({"0500C010": "USB flash drive exception.", "0300400C": "The task was canceled."})),
        ("hms_en_26A.json", _hms_file({"0500C010": "MicroSD Card exception.", "0300400C": "The task was canceled."})),
        ("hms_de_093.json", _hms_file({"0500C010": "USB-Fehler"})),
        ("hms_en_31B.json", _hms_file({"07008010": "Only on H2C."}))], "t", "upload")
    assert r["files"] == 3 and r["devices"] == ["093", "26A", "31B"] and hms.devices() == ["093", "26A", "31B"]
    assert hms.text("PRINT_ERROR_0500_C010", "en", device="093") == "USB flash drive exception."
    assert hms.text("PRINT_ERROR_0500_C010", "en", device="26A") == "MicroSD Card exception."
    assert hms.text("PRINT_ERROR_0500_C010", "en", device="01P") is None  # P1S: no file, the models disagree
    assert hms.text("PRINT_ERROR_0300_400C", "en", device="01P") == "The task was canceled."  # all agree
    assert hms.text("PRINT_ERROR_0700_8010", "en", device="01P") is None  # only one model has the code
    assert hms.text("PRINT_ERROR_0700_8010", "en", any_device=True) == "Only on H2C."  # for text search
    assert device_of("01P00C000000000") == "01P" and device_of(None) is None
    assert not hms.legacy()


def test_hms_code_format_and_bad_files():
    assert hms_code("0700600000020001") == "HMS_0700_6000_0002_0001"
    assert hms_code("07008010") == "PRINT_ERROR_0700_8010"
    assert hms_code("xyz") is None
    with pytest.raises(HmsImportError):
        parse_file("hms_action_093.json", json.dumps({"data": [{"ecode": "1"}]}).encode())
    with pytest.raises(HmsImportError):
        parse_file("other.json", b"{}")
    with pytest.raises(HmsImportError):
        HmsCatalog(Database(":memory:")).import_files([("hms_de_093.json", b"{}")], "t", "upload")


# --- tilgang -------------------------------------------------------------------------
def req(ip, cookies=None):
    return SimpleNamespace(client=SimpleNamespace(host=ip), cookies=cookies or {}, headers={}, state=SimpleNamespace())


def test_access_modes(services):
    off = AccessPolicy(services.auth, mode="off")
    i = off.identify(req("10.20.1.5"), "pf_session")
    assert i.session is not None and i.anonymous and i.session.user.has_role("admin")
    assert i.origin == "local:10.20.1.5" and i.actor.startswith("device:")
    remote = AccessPolicy(services.auth, mode="remote")
    assert remote.identify(req("10.20.1.5"), "pf_session").session is not None
    assert remote.identify(req("203.0.113.9"), "pf_session").session is None  # utenfra: innlogging kreves
    allm = AccessPolicy(services.auth, mode="all")
    assert allm.identify(req("10.20.1.5"), "pf_session").session is None
    assert normalize_mode("0") == "off" and normalize_mode("1") == "all"
    with pytest.raises(ValueError):
        normalize_mode("kanskje")


def test_anonymous_device_csrf_is_stable_per_device(services):
    p = AccessPolicy(services.auth, mode="off", csrf_secret=b"k" * 32)
    a = p.identify(req("10.0.0.1", {"pf_device": "abcdefgh1234"}), "pf_session")
    b = p.identify(req("10.0.0.1", {"pf_device": "abcdefgh1234"}), "pf_session")
    c = p.identify(req("10.0.0.1", {"pf_device": "zzzzzzzz9999"}), "pf_session")
    assert a.session.csrf == b.session.csrf != c.session.csrf


def test_no_login_mode_works_end_to_end_and_logs_device(clock, services):
    m, f = make_manager(clock)
    app = create_app(m, services.auth, services.repo, start_manager=False,
                     access=AccessPolicy(services.auth, mode="off"))
    # A device on the local network: with nobody logging in, access from outside is kept off.
    with TestClient(app, client=("10.0.0.42", 50000)) as c:
        page = c.get("/admin/racks")
        assert page.status_code == 200 and "pf_device=" in page.headers.get("set-cookie", "")
        r = c.post("/admin/racks", data={"name": "RACK_1A", "csrf": csrf_of(page.text)}, follow_redirects=False)
        assert r.status_code == 303
        assert c.post("/admin/racks", data={"name": "RACK_X", "csrf": "feil"}).status_code == 403
    row = services.db.one("SELECT actor, device, origin FROM audit_log WHERE action = 'rack_created'")
    assert row["actor"].startswith("device:") and row["device"] and row["origin"] == "local:10.0.0.42"


# --- racks and placement ------------------------------------------------------------
def test_racks_create_place_swap_and_delete(services):
    from app.printers import PrinterInput
    racks = RackRepo(services.db)
    rid = racks.create("RACK_1A", None, True)
    with pytest.raises(RackError):
        racks.create("rack_1a", None, False)  # the same name regardless of upper/lower case
    ids = [services.repo.create(PrinterInput(name=f"P{i}", vendor="prusa", model="CORE One", host=f"10.0.0.{i}",
                                             username="m", password="p")) for i in (1, 2)]
    racks.place(ids[0], rid, None, "1-01")
    racks.place(ids[1], rid, None, "4-02")
    pos = {r["id"]: r["position"] for r in services.repo.list()}
    assert (pos[ids[0]], pos[ids[1]]) == (1, 2)
    racks.place(ids[1], rid, 1, "4-02")  # dropped on place 1: goes in there, and the other moves along
    pos = {r["id"]: r["position"] for r in services.repo.list()}
    assert (pos[ids[0]], pos[ids[1]]) == (2, 1)
    with pytest.raises(RackError):
        racks.place(ids[0], rid, None, "ugyldig navn!")
    racks.delete(rid)
    assert all(r["rack_id"] is None for r in services.repo.list())


def test_rack_levels_keep_each_level_close_and_in_order(services):
    """Operator 2026-12-07: a printer stands on a level of the rack (1 = the bottom shelf) and in an order on
    that level. A level has no gaps: putting a printer in moves the others along, taking one out closes up."""
    from app.printers import PrinterInput
    racks = RackRepo(services.db)
    rid = racks.create("RACK_2A", None, True)
    a, b, c, d = [services.repo.create(PrinterInput(name=f"L{i}", vendor="prusa", model="CORE One", host=f"10.0.1.{i}",
                                                    username="m", password="p")) for i in (1, 2, 3, 4)]

    def rows():
        out = {}
        for r in sorted(services.repo.list(), key=lambda r: (r["level"] or 0, r["position"] or 0)):
            if r["rack_id"] == rid:
                out.setdefault(r["level"], []).append(r["id"])
        return out

    for pid in (a, b, c):
        racks.place(pid, rid, None, None, level=1)
    assert rows() == {1: [a, b, c]}
    racks.place(d, rid, 2, None, level=1)                      # in between: the others move along
    assert rows() == {1: [a, d, b, c]}
    racks.place(a, rid, None, None, level=2)                   # up one level: the level it left closes up
    assert rows() == {1: [d, b, c], 2: [a]}
    assert sorted(r["position"] for r in services.repo.list() if r["id"] in (d, b, c)) == [1, 2, 3]
    racks.place(c, rid, 1, None, level=1)                      # a new order on the same level
    assert rows() == {1: [c, d, b], 2: [a]}
    racks.place(b, rid, 99, None, level=2)                     # past the end is the end
    assert rows() == {1: [c, d], 2: [a, b]}
    for bad in (0, 21):
        with pytest.raises(RackError):
            racks.place(a, rid, None, None, level=bad)
    racks.place(a, None, None, None, level=3)                  # out of the rack: no level either
    row = next(r for r in services.repo.list() if r["id"] == a)
    assert (row["rack_id"], row["level"], row["position"]) == (None, None, None)
    assert rows() == {1: [c, d], 2: [b]}
    racks.delete(rid)
    assert all(r["rack_id"] is None and r["level"] is None for r in services.repo.list())


def test_start_order_takes_the_top_level_first():
    from types import SimpleNamespace as NS
    from app.domain.requests import PrintRequests
    cfgs = {"low": NS(rack_id="r", level=1, position=1, name="low"),
            "top2": NS(rack_id="r", level=3, position=2, name="top2"),
            "top1": NS(rack_id="r", level=3, position=1, name="top1"),
            "flat": NS(rack_id="q", level=None, position=1, name="flat")}
    me = NS(rack_order=lambda: ["r", "q"], jobs=NS(manager=NS(configs=cfgs)))
    assert PrintRequests._printer_order(me, ["flat", "low", "top2", "top1"]) == ["top1", "top2", "low", "flat"]


def test_placement_change_does_not_reconnect(clock):
    m, f = make_manager(clock)
    m.update_placement("p1s", "rack-1", 3, "1-03")
    v = m.view("p1s")
    assert (v["rack_id"], v["position"], v["short_name"]) == ("rack-1", 3, "1-03")


# --- plate cleared ------------------------------------------------------------------------
# --- translations -------------------------------------------------------------------------
def code_keys():
    keys = set()
    for p in (ROOT / "app").rglob("*.py"):
        keys |= set(re.findall(r'Msg\("([a-z_.0-9]+)"', p.read_text(encoding="utf-8")))
    for p in (ROOT / "app" / "web" / "templates").glob("*.html"):
        keys |= set(re.findall(r"""\bt\(\s*'([a-z_.0-9]+)'""", p.read_text(encoding="utf-8")))
    for p in (ROOT / "app" / "web" / "static" / "js").glob("*.js"):
        keys |= set(re.findall(r'\bt\("([a-z_.0-9]+)"', p.read_text(encoding="utf-8")))
    return keys


def test_every_key_used_in_code_exists_in_english():
    # Ukrainian is filled in by the translation round before a release; the release check refuses
    # a release with a text missing there (scripts/release_check.py, "Texts in every language").
    data = json.loads((I18N / "en.json").read_text(encoding="utf-8"))
    missing = sorted(k for k in code_keys() if k not in data and not k.endswith("."))  # prefikser: se neste test
    assert not missing, missing


def test_dynamic_key_families_complete():
    from app.domain import jobs as J
    from app.domain.status import Connection as C, Freshness, PrintState
    en = json.loads((I18N / "en.json").read_text(encoding="utf-8"))
    for lang in LANGS:
        data = json.loads((I18N / f"{lang}.json").read_text(encoding="utf-8"))
        if lang != "en":
            data = {**en, **data}  # a missing translation falls back to English until the translation round
        need = [f"state.{s.value}" for s in PrintState] + [f"conn.{c.value}" for c in C] + \
               [f"fresh.{f.value}" for f in Freshness] + [f"cls.{c}" for c in ("print", "pause", "error", "idle", "off", "access", "unknown")] + \
               [f"job.state.{s}" for s in (J.VALIDATED, J.REJECTED, J.UPLOADING, J.UPLOADED, J.UPLOAD_FAILED, J.START_REQUESTED,
                                           J.START_ACKED, J.START_REJECTED, J.START_UNCERTAIN, J.START_OBSERVED, J.NOT_STARTED, J.CANCELLED)] + \
               [f"role.{r}" for r in ("viewer", "operator", "admin")] + [f"users.login_mode.{m}" for m in ("off", "remote", "all")] + \
               ["attn.off", "attn.conn_auth_failed", "attn.conn_cert_mismatch", "attn.error", "attn.paused_error", "attn.stale", "attn.uncertain"]
        assert not [k for k in need if k not in data], (lang, [k for k in need if k not in data])
        # The same parameters in all languages as in English
        for k, v in data.items():
            if k in en:
                assert set(re.findall(r"\{(\w+)\}", v)) == set(re.findall(r"\{(\w+)\}", en[k])), (lang, k)


def test_messages_render_per_language_and_overrides_win():
    db = Database(":memory:")
    tr = Translator(db)
    m = Msg("job.block.not_idle", state="PRINTING")
    assert tr.text(m, "en") == "The printer is not idle (state PRINTING)."
    assert tr.text(m.to_json(), "uk") == "Принтер не вільний (стан PRINTING)."
    tr.set_override("uk", "job.block.not_idle", "Busy: {state}", "admin", "now")
    assert tr.text(m, "uk") == "Busy: PRINTING" and tr.text(m, "en").startswith("The printer")
    tr.set_override("uk", "job.block.not_idle", "", "admin", "now")
    assert tr.text(m, "uk").startswith("Принтер не вільний")
    assert tr.text("gammel norsk tekst", "en") == "gammel norsk tekst"  # history from before A
    nested = Msg("job.ev.start_uncertain", reason=Msg("start.err.no_ack").to_json())
    assert tr.text(nested, "uk").startswith("Принтер не підтвердив запит на запуск.")


def test_translation_admin_page_overrides_live_text(clock, services):
    features_on(services.db, "texts")
    m, f = make_manager(clock)
    app = create_app(m, services.auth, services.repo, start_manager=False)
    with TestClient(app) as c:
        login(c)
        page = c.get("/admin/translations?tl=uk&q=count.attention")
        assert "count.attention" in page.text
        c.post("/admin/translations", data={"tl": "uk", "key": "count.attention", "text": "Look here!",
                                            "csrf": csrf_of(page.text), "back": "/admin/translations"})
        c.get("/lang/uk")
        assert '"count.attention": "Look here!"' in c.get("/").text
        bad = c.post("/admin/translations", data={"tl": "uk", "key": "finnes.ikke", "text": "x", "csrf": csrf_of(page.text)})
        assert bad.status_code == 400


def test_hms_admin_upload_and_lookup(clock, services):
    m, f = make_manager(clock)
    app = create_app(m, services.auth, services.repo, start_manager=False)
    doc = json.dumps({"ver": 7, "data": {"device_hms": {"en": [{"ecode": "0300010000010007", "intro": "Heatbed abnormal."}]},
                                         "device_error": {"en": []}}}).encode()
    with TestClient(app) as c:
        login(c)
        page = c.get("/admin/hms")
        r = c.post("/admin/hms", data={"csrf": csrf_of(page.text), "folder": ""},
                   files=[("files", ("hms_en_093.json", doc, "application/json"))])
        assert r.status_code == 200 and "Imported 1 codes" in r.text
        found = c.get("/admin/hms?code=HMS_0300_0100_0001_0007").text
        assert "Heatbed abnormal." in found




def test_empty_job_name_is_flagged_so_the_card_shows_nothing():
    """2026-11-28: a CORE One on Finished reports an empty job name. The card must not say "no job"."""
    from app.web.tiles import tile as build_tile
    from app.i18n import Translator
    v = view("FINISHED")
    v["fields"]["job_name"] = {"known": True, "value": "", "age_s": 0}
    t = build_tile(v, Translator(None), "en")
    assert t["no_job"] is True and t["d"]["job"] == "no job"  # the panel's details can still say it



def test_unknown_job_name_is_flagged_so_the_card_shows_no_line():
    """2026-12-08: a paused printer that reports no job name at all. The card and panel must not say "unknown"."""
    from app.web.tiles import tile as build_tile
    from app.i18n import Translator
    v = view("PAUSED")
    v["fields"]["job_name"] = {"known": False, "value": None, "age_s": None}
    for lang in ("en", "uk"):
        t = build_tile(v, Translator(None), lang)
        assert t["no_job"] is True
    v["fields"]["job_name"] = {"known": True, "value": "benchy.gcode", "age_s": 0}
    assert build_tile(v, Translator(None), "en")["no_job"] is False

def test_job_name_on_card_without_marker_and_shortened_in_the_middle():
    """The cards 2026-11-29: the app's marker and the file extension are not shown. Long names are shortened in
    the middle (in the browser).
    """
    from app.domain.activity import clean_name, short_name
    assert clean_name("100829_O1-1__pet_g_Spectrum_p1s_150_opti_pf4f2333c6") == "100829_O1-1__pet_g_Spectrum_p1s_150_opti"
    assert clean_name("lokk_pf8c004592.gcode.3mf") == "lokk"
    assert clean_name("benchy_pfwhatever.3mf") == "benchy_pfwhatever"  # only the app's marker (8 hex digits)
    assert short_name("a" * 60, 40) == "a" * 28 + "…" + "a" * 11
    d = tile(view("FINISHED", job_name="100832_O1-1__pet_g_ONE__3000_optimized_0.4n_0.2mm_PETG_COREONE_2h30m.bgcode"),
             TR, "uk")["d"]
    # Shortened in the middle by the browser according to how wide the card is (wall.js, fitMiddle)
    assert d["job"] == d["job_full"] == "100832_O1-1__pet_g_ONE__3000_optimized_0.4n_0.2mm_PETG_COREONE_2h30m"


def test_floor_plan_api(tmp_path):
    """Floor plan (operator 2026-12-01): everyone reads the map, only the administrator stores it; unknown racks
    and
        values outside the frame are washed out.
    """
    svc = Services(str(tmp_path / "db.sqlite3"))
    features_on(svc.db, "floor_map")
    from tests.conftest import FakeClock
    m, _ = make_manager(FakeClock())
    rid = RackRepo(svc.auth.db).create("Reol 1")
    with TestClient(create_app(m, svc.auth, svc.repo)) as c:
        login(c)
        page = c.get("/").text
        assert 'data-view="map"' in page  # Map is a view beside Tiles (1.0.16)
        d = c.get("/api/floor").json()
        assert d == {"racks": {}, "labels": [], "walls": [], "areas": [], "doors": [], "can_edit": True}
        body = {"racks": {"finnes-ikke": {"x": 1, "y": 1, "rot": 0}, rid: {"x": 3, "y": 4, "rot": 90}},
                "labels": [{"text": "Inngang", "x": 9999, "y": -5}, {"text": "  "}]}
        assert c.post("/api/floor", json=body).status_code == 403  # without CSRF
        r = c.post("/api/floor", json=body, headers={"X-CSRF-Token": csrf_of(page)})
        assert r.status_code == 200
        saved = c.get("/api/floor").json()
        assert saved["labels"] == [{"text": "Inngang", "x": 400, "y": 0}]
        assert saved["racks"] == {rid: {"x": 3, "y": 4, "rot": 90}}


def test_connected_but_silent_printer_is_attention_and_says_what_to_check(clock):
    """Operator 2026-12-07: a printer that accepts the login and then sends nothing (a Bambu printer registered
    with a wrong serial number) stood as "Connected · Updated now" with every field unknown, and nobody was
    told. After half a minute it is an attention case, and the panel says what to check."""
    m, f = make_manager(clock)
    sink = m.sink_for("p1s")
    sink.session_started()
    v = m.view("p1s")
    assert (v["connection"], v["freshness"], v["no_status"]) == ("CONNECTED", "NO_DATA", False)
    assert classify(v)["attention"] is False                 # the first half minute: nothing is wrong yet
    clock.advance(31)
    sink.alive()                                             # the keep-alive is answered: still no status
    v = m.view("p1s")
    assert v["no_status"] is True and v["freshness"] == "NO_DATA"
    assert v["connection_detail"] == "conn.detail.no_status_serial"
    cl = classify(v)
    assert (cl["cls"], cl["attention"], cl["reasons"]) == ("off", True, ["attn.no_status"])
    tr = Translator()
    t = tile(v, tr, "en")
    assert t["attention_text"] == ["Sends no status"]
    assert t["d"]["connection_detail"] == "Connected, but the printer sends no status. Check the serial number."
    assert t["d"]["freshness"] == "No status yet"
    assert m.view("core")["connection_detail"] != "conn.detail.no_status_serial"
    sink.update(StatusDelta(state="IDLE"))                   # the first status message: an ordinary printer
    v = m.view("p1s")
    assert (v["freshness"], v["no_status"], v["connection_detail"]) == ("FRESH", False, None)
    assert classify(v)["attention"] is False
    # Another make has no serial number in the address: the text does not send the reader there.
    other = m.sink_for("core")
    other.session_started()
    clock.advance(31)
    assert m.view("core")["connection_detail"] == "conn.detail.no_status"


def test_a_code_without_text_gets_a_hint_from_its_neighbours_on_the_same_model():
    """B2 (operator 2026-12-10): 0500-0600-0002-0070 on the P2S (22E) has no text from Bambu; the codes next to it
    are about USB storage and the camera. The tile says "warning: probably …" from them, never another model's
    text, and nothing when the neighbours do not agree."""
    db = Database(":memory:")
    hms = HmsCatalog(db)

    def f(dev, rows):
        return (f"hms_en_{dev}.json", json.dumps({"ver": 1, "data": {"device_hms": {"en": [
            {"ecode": c, "intro": t} for c, t in rows]}, "device_error": {"en": []}}}).encode())
    hms.import_files([
        f("22E", [("0500060000020070", ""), ("0500060000020074", ""), ("0500060000020071", "The camera recording on the USB storage stopped."),
                  ("0500060000020072", "Writing to the USB storage failed."),
                  ("0500060000020073", "The camera and USB storage are busy."),
                  ("0300010000010001", "Heatbed abnormal."), ("0300010000010002", "The nozzle fan is stuck."),
                  ("0300010000010003", "The chamber door is open.")]),
        f("093", [("0500060000020001", "The camera is not working."), ("0500060000020002", "The camera is offline.")]),
    ], "test", "upload")
    assert hms.text("HMS_0500_0600_0002_0070", "en", device="22E") is None
    assert hms.families("HMS_0500_0600_0002_0070", "22E") == ("storage", "camera")
    assert hms.families("HMS_0300_0100_0001_0009", "22E") == ()  # heatbed, fan, door: they do not agree
    tr = Translator(db)
    # 0070 itself is now a note with the app's own text (tests/test_hms_notes.py); 0074 stands in for a code
    # without text
    assert hms.families("HMS_0500_0600_0002_0074", "22E") == ("storage", "camera")
    v = view("PRINTING", errors=[{"code": "HMS_0500_0600_0002_0074", "severity": "warning", "message": None}])
    item = tile(v, tr, "en", hms=hms, device="22E")["errors"][0]
    assert item["text"] is None and item["hint"] == "USB storage or the camera" and item["severity"] == "warning"
    tr.set_override("en", "hms.HMS_0500_0600_0002_0074", "The USB stick cannot be read.", "t", "now")
    item = tile(v, tr, "en", hms=hms, device="22E")["errors"][0]
    assert item["text"] == "The USB stick cannot be read." and item["hint"] is None and item["own"] is True


def test_the_tile_says_warning_or_error_as_the_printer_does():
    """B2: "feil HMS-…" was shown for a warning. The wording follows the severity; the tooltip says Bambu has no
    text and where an own text is written."""
    js = (ROOT / "app/web/static/js/wall.js").read_text()
    a = js.index("function errShort(e)")
    body = js[a:js.index("function errBlock(p)", a)]
    assert '"tile.warn_code"' in body and '"tile.err_code"' in body and 'e.severity === "error"' in body
    assert '"tile.no_text_own"' in body
    assert 't("tile.err_code", { code: errCode(e.code) })' not in js.replace(body, "")
    en = json.loads((ROOT / "app/web/i18n/en.json").read_text())
    assert en["tile.warn_code"] == "warning {code}" and "Settings › Error codes" in en["tile.no_text_own"]


def test_the_texts_page_can_override_english(clock, services):
    """Feedback farm-51: English was in the list on Settings › Texts but the page turned it into Ukrainian, so
    choosing it only reloaded the page. It can be chosen, and the page opens in the administrator's language."""
    features_on(services.db, "texts")
    m, f = make_manager(clock)
    app = create_app(m, services.auth, services.repo, start_manager=False)
    with TestClient(app) as c:
        login(c)
        page = c.get("/admin/translations?tl=en&q=count.attention")
        assert '<option value="en" selected>' in page.text and "count.attention" in page.text
        assert '<input type="hidden" name="tl" value="en">' in page.text
        c.post("/admin/translations", data={"tl": "en", "key": "count.attention", "text": "Look at this",
                                            "csrf": csrf_of(page.text), "back": "/admin/translations?tl=en"})
        c.get("/lang/en")
        assert '"count.attention": "Look at this"' in c.get("/").text
        assert '<option value="en" selected>' in c.get("/admin/translations").text  # opens in the language in use
        c.get("/lang/uk")
        assert '<option value="uk" selected>' in c.get("/admin/translations").text
        assert '<option value="uk" selected>' in c.get("/admin/translations?tl=xx").text


def test_error_codes_page_shows_and_keeps_an_english_override(clock, services):
    """Kvalitet 2 (2026-12-22): in English, Settings › Error codes showed an empty field even when an English text was
    saved, so saving it again deleted the text. The field shows the text saved for the language in use, and only it.
    It is saved at /admin/hms/text, which also works with Settings › Texts switched off.
    """
    m, f = make_manager(clock)
    app = create_app(m, services.auth, services.repo, start_manager=False)
    code = "HMS_0500_0600_0002_0074"
    with TestClient(app) as c:
        login(c)
        c.get("/lang/en")
        page = c.get(f"/admin/hms?code={code}")
        assert page.status_code == 200 and '<input type="hidden" name="tl" value="en">' in page.text
        # Settings › Texts is off here: the error code's own text is saved at its own address (Kvalitet 2)
        r = c.post("/admin/hms/text", data={"tl": "en", "code": code, "text": "The USB stick cannot be read.",
                                            "csrf": csrf_of(page.text)}, follow_redirects=False)
        assert r.status_code == 303, r.text
        assert ">The USB stick cannot be read.</textarea>" in c.get(f"/admin/hms?code={code}").text
        c.get("/lang/uk")
        assert '<textarea name="text" rows="2" class="field"></textarea>' in c.get(f"/admin/hms?code={code}").text
        bad = c.get(f"/admin/hms?code={code}")
        assert c.post("/admin/hms/text", data={"tl": "uk", "code": "../x", "text": "y", "csrf": csrf_of(bad.text)},
                      follow_redirects=False).status_code == 400


def test_an_english_own_text_does_not_hide_bambus_ukrainian():
    """Kvalitet 2 (2026-12-22): the order is the reader's own text in the language, Bambu's text in the language, the
    own English text, then Bambu's English. Bambu's Ukrainian is only possible if a later import takes uk files."""
    db = Database(":memory:")
    hms = HmsCatalog(db)
    hms.import_files([("hms_en_093.json", json.dumps({"ver": 1, "data": {"device_hms": {"en": []},
                       "device_error": {"en": [{"ecode": "07008010", "intro": "The AMS assist motor is overloaded."}]}}}
                                                 ).encode())], "test", "upload")
    # Bambu ships no Ukrainian files today (LANG_MAP takes only en), so the catalogue's Ukrainian text is put in by hand
    hms._dev[("PRINT_ERROR_0700_8010", "uk", "093")] = "Допоміжний двигун AMS перевантажено."
    tr = Translator(db)
    code = "PRINT_ERROR_0700_8010"
    tr.set_override("en", f"hms.{code}", "Our English text.", "t", "now")
    assert hms.text(code, "uk", tr, device="093") == "Допоміжний двигун AMS перевантажено."
    assert hms.text(code, "en", tr, device="093") == "Our English text."
    tr.set_override("uk", f"hms.{code}", "Наш текст.", "t", "now")
    assert hms.text(code, "uk", tr, device="093") == "Наш текст."
    other = "PRINT_ERROR_0700_8011"  # no Bambu text at all: the own English text stands in for Ukrainian readers
    tr.set_override("en", f"hms.{other}", "Only in English.", "t", "now")
    assert hms.text(other, "uk", tr, device="093") == "Only in English."



def test_the_tile_marks_a_text_as_own_only_when_it_is_the_administrators():
    """Kvalitet L2 (2026-12-22): with an own English text and Bambu's Ukrainian, a Ukrainian reader sees Bambu's text,
    and it is not labelled as own; where Bambu has none, the own English text is shown and labelled as own."""
    db = Database(":memory:")
    hms = HmsCatalog(db)
    hms.import_files([("hms_en_093.json", json.dumps({"ver": 1, "data": {"device_hms": {"en": []},
                       "device_error": {"en": [{"ecode": "07008010", "intro": "The AMS assist motor is overloaded."}]}}}
                                                 ).encode())], "test", "upload")
    hms._dev[("PRINT_ERROR_0700_8010", "uk", "093")] = "Допоміжний двигун AMS перевантажено."
    tr = Translator(db)
    code, other = "PRINT_ERROR_0700_8010", "PRINT_ERROR_0700_8011"
    tr.set_override("en", f"hms.{code}", "Our English text.", "t", "now")
    tr.set_override("en", f"hms.{other}", "Only in English.", "t", "now")
    v = view("PRINTING", errors=[{"code": code, "severity": "error", "message": None},
                                 {"code": other, "severity": "error", "message": None}])
    uk = tile(v, tr, "uk", hms=hms, device="093")["errors"]
    assert (uk[0]["text"], uk[0]["own"]) == ("Допоміжний двигун AMS перевантажено.", False)
    assert (uk[1]["text"], uk[1]["own"]) == ("Only in English.", True)
    en = tile(v, tr, "en", hms=hms, device="093")["errors"]
    assert (en[0]["text"], en[0]["own"]) == ("Our English text.", True)
    v2 = view("PRINTING", errors=[{"code": code, "severity": "error", "message": "The printer's own words."}])
    assert tile(v2, tr, "en", hms=hms, device="093")["errors"][0]["own"] is False  # the printer's text, not ours


def test_error_codes_text_form_takes_the_code_as_the_tile_shows_it_and_is_admin_only(clock, services):
    """Kvalitet 2: a code with dashes (as on the tile) is saved under its catalogue form; anything else is refused on
    the page with a translated text. The save needs an administrator and the form's CSRF token."""
    from app.hms import normal_code
    assert normal_code("0500-0600-0002-0074") == normal_code("0500060000020074") == "HMS_0500_0600_0002_0074"
    assert normal_code("0700 8010") == normal_code("0700-8010") == "PRINT_ERROR_0700_8010" and normal_code("../x") is None
    assert normal_code("0700-8010".replace("-", "")) == "PRINT_ERROR_0700_8010"
    services.auth.create_user("ola", "operator-password", "operator")
    m, f = make_manager(clock)
    app = create_app(m, services.auth, services.repo, start_manager=False)
    form = {"tl": "en", "code": "0500-0600-0002-0074", "text": "Camera storage."}
    with TestClient(app) as c:
        anon = c.post("/admin/hms/text", data=form, follow_redirects=False)
        assert anon.status_code == 303 and anon.headers["location"].startswith("/login")
        login(c, "ola", "operator-password")
        page = c.get("/")
        assert c.post("/admin/hms/text", data={**form, "csrf": csrf_of(page.text)}, follow_redirects=False).status_code == 403
        c.post("/logout", data={"csrf": csrf_of(c.get("/").text)})
        login(c)
        c.get("/lang/en")
        page = c.get("/admin/hms?code=0500-0600-0002-0074")
        assert 'name="code" value="HMS_0500_0600_0002_0074"' in page.text
        assert c.post("/admin/hms/text", data=form, follow_redirects=False).status_code == 403  # no CSRF
        assert c.post("/admin/hms/text", data={**form, "csrf": "wrong"}, follow_redirects=False).status_code == 403
        r = c.post("/admin/hms/text", data={**form, "csrf": csrf_of(page.text)}, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/admin/hms?code=HMS_0500_0600_0002_0074"
        bad = c.post("/admin/hms/text", data={**form, "code": "../x", "csrf": csrf_of(page.text)}, follow_redirects=False)
        assert bad.status_code == 400 and "That is not an error code." in bad.text
        shown = c.get("/admin/hms?code=nonsense!")
        assert "That is not an error code." in shown.text and 'action="/admin/hms/text"' not in shown.text
