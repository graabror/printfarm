"""The status wall: page, tile model via the API, merged SSE stream, language, theme and security headers."""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.domain.manager import DETAIL_AUTH
from app.domain.status import Connection, PrinterError, StatusDelta
from app.web.access import AccessPolicy
from app.web.app import create_app
from tests.conftest import login, make_manager

STATIC = Path(__file__).resolve().parent.parent / "app" / "web"
EXTERNAL_URL = re.compile(r"""(?:https?:)?//(?!localhost|127\.0\.0\.1)[a-z0-9.-]+\.[a-z]{2,}""", re.I)


def build(clock, services, **kw):
    m, f = make_manager(clock)
    p = m.sink_for("p1s")
    p.session_started()
    p.update(StatusDelta(state="PRINTING", progress_pct=42.0, job_name="petg_<test>",
                         errors=[PrinterError("E1", "Door open", "warning")]))
    m.snapshot("core").set_connection(Connection.AUTH_FAILED, DETAIL_AUTH)
    app = create_app(m, services.auth, services.repo, start_manager=False, **kw)
    return m, f, app


def test_wall_page_is_a_shell_with_translations(clock, services):
    m, f, app = build(clock, services)
    with TestClient(app) as c:
        login(c)
        r = c.get("/")
        assert r.status_code == 200
        bundle = json.loads(re.search(r'<script type="application/json" id="i18n">(.*?)</script>', r.text, re.S).group(1))
        assert bundle["count.attention"] == "Needs attention"
        c.get("/lang/uk")
        bundle = json.loads(re.search(r'id="i18n">(.*?)</script>', c.get("/").text, re.S).group(1))
        assert bundle["count.attention"] == "Потребує уваги"
        assert "petg_" not in r.text  # the tiles are drawn in the browser, not in HTML


def test_api_wall_tiles_unknowns_and_errors(clock, services):
    m, f, app = build(clock, services)
    with TestClient(app) as c:
        login(c)
        c.get("/lang/uk")
        data = c.get("/api/wall").json()
    t = {x["id"]: x for x in data["tiles"]}
    assert t["p1s"]["cls"] == "print" and t["p1s"]["d"]["progress"] == "42 %"
    assert t["p1s"]["d"]["job"] == "petg_<test>"  # raw text; the browser escapes it (esc in wall.js)
    assert t["p1s"]["errors"] == [{"code": "E1", "text": "Door open", "severity": "warning", "hint": None, "own": False}]
    assert t["p1s"]["d"]["remaining"] == "невідомо" and t["p1s"]["temps"][0]["value"] == "невідомо"
    assert t["core"]["cls"] == "access" and t["core"]["attention"] is True  # B3: a rejected login needs a person
    assert t["core"]["d"]["connection"] == "Вхід відхилено"
    assert t["core"]["d"]["connection_detail"].startswith("Принтер відхилив вхід")
    assert {x["vendor"] for x in data["tiles"]} == {"bambu", "prusa"}


def test_csp_and_no_external_resources(clock, services):
    m, f, app = build(clock, services)
    with TestClient(app) as c:
        login(c)
        r = c.get("/")
        for path in ("/static/css/app.css", "/static/js/wall.js", "/static/js/common.js", "/static/js/theme.js"):
            assert c.get(path).status_code == 200
        pages = [r.text, c.get("/login").text, c.get("/admin/printers").text, c.get("/admin/racks").text,
                 c.get("/admin/printers/new?vendor=prusa").text, c.get("/admin/users").text,
                 c.get("/admin/translations").text, c.get("/admin/hms").text]
    assert "default-src 'self'" in r.headers["content-security-policy"]
    def own(p):
        text = p.read_text(encoding="utf-8")
        if "vendor" in p.parts:
            # Third-party code (static/vendor/README.md): the licence banner must stay, and XML namespaces are
            # never fetched.
            text = re.sub(r"\A/\*!.*?\*/", "", text, flags=re.S).replace("http://www.w3.org/", "")
        return text

    sources = pages + [own(p) for p in STATIC.rglob("*") if p.suffix in {".html", ".css", ".js"}]
    for text in sources:
        assert not EXTERNAL_URL.search(text), EXTERNAL_URL.search(text).group(0)
        assert 'style="' not in text  # CSP: no inline styles


def test_language_switch_only_allows_known_codes_and_local_redirects(clock, services):
    m, f, app = build(clock, services)
    with TestClient(app) as c:
        r = c.get("/lang/xx?next=//evil.example", follow_redirects=False)
        assert r.headers["location"] == "/" and "pf_lang" not in r.headers.get("set-cookie", "")
        r = c.get("/lang/uk?next=/jobs", follow_redirects=False)
        assert r.headers["location"] == "/jobs" and "pf_lang=uk" in r.headers["set-cookie"]


def test_norwegian_is_gone_and_an_old_nb_choice_gets_english(clock, services):
    """Norwegian was dropped (2026-12-18): a device that still has pf_lang=nb, or follows an old /lang/nb link,
    gets the English pages and never an error."""
    from app.i18n import LANGS, pick_lang
    assert "nb" not in LANGS and pick_lang("nb") == "en"
    m, f, app = build(clock, services)
    with TestClient(app) as c:
        login(c)
        r = c.get("/lang/nb?next=/jobs", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/jobs"
        assert "pf_lang" not in r.headers.get("set-cookie", "")
        c.cookies.set("pf_lang", "nb")
        for path in ("/", "/attention", "/settings"):
            page = c.get(path)
            assert page.status_code == 200 and '<html lang="en"' in page.text, path
        bundle = json.loads(re.search(r'id="i18n">(.*?)</script>', c.get("/").text, re.S).group(1))
        assert bundle["count.attention"] == "Needs attention"


# --- SSE: called directly via ASGI, so the stream can be read and disconnected ---------------
async def _sse(app, cookies: str, until, push=None, timeout=5.0):
    events, sent_disconnect = [], asyncio.Event()

    async def receive():
        await sent_disconnect.wait()
        return {"type": "http.disconnect"}

    buf = ""

    async def send(msg):
        nonlocal buf
        if msg["type"] == "http.response.body":
            buf += msg.get("body", b"").decode()
            while "\n\n" in buf:
                block, buf = buf.split("\n\n", 1)
                ev = dict(line.split(": ", 1) for line in block.split("\n") if ": " in line)
                if "event" in ev:
                    events.append((ev["event"], json.loads(ev["data"])))
                    if push and len(events) == 1:
                        push()
                    if until(events):
                        sent_disconnect.set()

    scope = {"type": "http", "method": "GET", "path": "/events", "raw_path": b"/events", "query_string": b"",
             "headers": [(b"cookie", cookies.encode()), (b"host", b"test")], "client": ("127.0.0.1", 5000),
             "server": ("test", 80), "scheme": "http", "http_version": "1.1", "root_path": ""}
    task = asyncio.ensure_future(app(scope, receive, send))
    try:
        await asyncio.wait_for(sent_disconnect.wait(), timeout)
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
    return events


@pytest.mark.anyio
async def test_sse_snapshot_then_coalesced_update(clock, services):
    m, f, app = build(clock, services, access=AccessPolicy(services.auth, mode="off"), coalesce_s=0.05)
    sink = m.sink_for("p1s")

    def burst():
        for pct in (43.0, 44.0, 45.0, 46.0):  # four updates in the window → one message
            sink.update(StatusDelta(progress_pct=pct))

    events = await _sse(app, "", lambda ev: len(ev) >= 2, push=burst)
    assert events[0][0] == "snapshot" and len(events[0][1]["tiles"]) == 2
    kind, upd = events[1]
    assert kind == "update" and [t["id"] for t in upd["patches"]] == ["p1s"]
    assert upd["patches"][0]["d"]["progress"] == "46 %"


@pytest.mark.anyio
async def test_sse_skips_unchanged_tiles(clock, services):
    m, f, app = build(clock, services, access=AccessPolicy(services.auth, mode="off"), coalesce_s=0.05)

    def same_then_change():
        m.sink_for("p1s").alive()  # a sign of life without a change in the tile
        m.refresh("core")  # published, but the tile is unchanged
        m.sink_for("p1s").update(StatusDelta(job_name="ny"))

    events = await _sse(app, "", lambda ev: len(ev) >= 2, push=same_then_change)
    assert [t["id"] for t in events[1][1]["patches"]] == ["p1s"]


def test_phone_menu_and_wall_zoom_texts(clock, services):
    m, f, app = build(clock, services)
    with TestClient(app) as c:
        login(c)
        c.get("/lang/uk")
        page = c.get("/").text
    assert 'id="menuBtn" aria-expanded="false" aria-controls="topmenu">Меню<' in page
    assert 'id="topmenu"' in page and 'aria-controls="tools">Параметри перегляду<' in page
    bundle = json.loads(re.search(r'id="i18n">(.*?)</script>', page, re.S).group(1))
    assert bundle["wall.live"] == "Наживо"


def test_navigation_has_four_main_items_and_settings(services):
    """UI assessment 2026-11-24, item 1: four main destinations in the top bar, administration under Settings.
    """
    from tests.conftest import login
    svc = services
    from fastapi.testclient import TestClient
    import re
    from app.web.app import create_app
    from tests.conftest import make_manager, FakeClock
    m, _ = make_manager(FakeClock())
    c = TestClient(create_app(m, svc.auth, svc.repo))
    with c:
        login(c)
        c.get("/lang/uk")
        home = c.get("/").text
        nav = re.search(r'<nav class="nav".*?</nav>', home, re.S).group(0)
        assert "/admin/" not in nav and 'href="/settings"' in home
        assert 'id="themes"' not in home  # the theme has moved to Settings
        page = c.get("/settings")
        assert page.status_code == 200 and 'id="themes"' in page.text and 'href="/admin/printers"' in page.text
        users = c.get("/admin/users").text
        assert 'class="settings-nav"' in users
        # Firmware and Power are off until an administrator switches them on under Settings › Features
        menu = re.search(r'<nav class="settings-nav".*?</nav>', users, re.S).group(0)
        assert 'href="/firmware"' not in menu and 'href="/admin/power"' not in menu
        assert 'href="/admin/remote"' in menu and 'href="/settings/notify"' in menu  # Notifications: a normal setting
        assert c.get("/firmware").status_code == 404 and c.get("/admin/power").status_code == 404


def test_attention_page_lists_what_needs_a_person(clock, services):
    m, f, app = build(clock, services)
    with TestClient(app) as c:
        login(c)
        c.get("/lang/uk")
        r = c.get("/attention")
        assert r.status_code == 200
        assert "Вхід відхилено" in r.text and 'href="/log?printer=core"' in r.text
        assert 'href="/?printer=core">Відкрити принтер</a>' in r.text  # the printer's own panel on Status
        assert 'data-attn-sig="core:Вхід відхилено"' in r.text
        assert 'id="navAttn"' in r.text and ">1</span>" in r.text  # marked in the top menu
        assert "actionbar" not in c.get("/").text  # the wall no longer has the action bar


def test_device_settings_section_and_wall_texts(clock, services):
    m, f, app = build(clock, services)
    with TestClient(app) as c:
        login(c)
        c.get("/lang/uk")
        page = c.get("/settings").text
        assert 'id="deviceForm"' in page and "Цей пристрій" in page and "/static/js/settings.js" in page
        assert 'name="start"' in page and 'name="ev_failed"' in page and 'data-dev="tv"' in page
        bundle = json.loads(re.search(r'id="i18n">(.*?)</script>', c.get("/").text, re.S).group(1))
        assert bundle["wall.notify_failed"].endswith("скасовано") and "flash.maintenance_on" in bundle
        assert c.get("/static/js/settings.js").status_code == 200


def test_b5_b6_words_and_one_way_to_a_new_job(clock, services):
    """B5–B6 (design review 2026-11-24): the reason is shown once in Attention, "Cancel" comes last,
        and Jobs has one way to a new job (see test_web_jobs).
    """
    m, f, app = build(clock, services)
    with TestClient(app) as c:
        login(c)
        c.get("/lang/uk")
        attn = c.get("/attention").text
        item = attn.split('data-printer-id="core"')[1].split("</li>\n    {% ")[0].split('class="actions"')[0]
        assert item.count("Вхід відхилено") == 1  # the state; the reason is in the group's heading




def test_every_page_carries_the_machines_clock_for_the_check_against_the_browsers(tmp_path):
    """A Raspberry Pi with no network may have the wrong time; the page compares it with the device's clock."""
    import re
    import time
    from fastapi.testclient import TestClient

    from app.adapters.registry import AdapterFactory
    from app.domain.manager import StatusManager
    from app.web.app import create_app
    from tests.conftest import Services, login

    svc = Services(str(tmp_path / "db.sqlite3"))
    c = TestClient(create_app(StatusManager([], AdapterFactory(svc.repo)), svc.auth, svc.repo, start_manager=False))
    with c:
        login(c)
        page = c.get("/").text
        now = int(re.search(r'id="clockWarn" hidden role="status" data-now="(\d+)"', page).group(1))
        assert abs(now - time.time()) < 30
        assert "{machine}" in page and "{device}" in page and "{diff}" in page
        assert "{cmd}" in page  # the admin sees the line that sets it; a viewer does not (Kvalitet N8)
        c.post("/logout", data={"csrf": re.search(r'name="csrf" value="([^"]+)"', page).group(1)})
        from tests.conftest import VIEWER_PW
        login(c, "leser", VIEWER_PW)
        page = c.get("/").text
        assert 'id="clockWarn"' in page and "{cmd}" not in page


def test_attention_groups_fold_with_their_count_and_a_large_no_contact_group_starts_folded(clock, services):
    """Operator review 2026-12-09: every group on Attention folds (details/summary, works without scripts) with its
    count in view. A group of more than five printers with no contact starts folded; the others start open. The
    browser remembers each group's fold, and never opens a folded one by itself (attention.js)."""
    from app.domain.status import Connection
    from app.printers import PrinterConfig
    many = [PrinterConfig(id=f"x{i}", name=f"X{i}", vendor="bambu", model="P1S", transport="sim", stale_after_s=30)
            for i in range(7)]
    from tests.conftest import P1S, CORE
    m, f = make_manager(clock, [P1S, CORE] + many)
    for p in many:
        m.snapshot(p.id).set_connection(Connection.DISCONNECTED, "")
    m.snapshot("core").set_connection(Connection.AUTH_FAILED, DETAIL_AUTH)
    app = create_app(m, services.auth, services.repo, start_manager=False)
    fold_re = (r'<h3 id="attn-g\d+" class="visually-hidden">([^<]*)<span class="muted tnum">(\d+)</span></h3>\s*'
               r'<details class="attn-fold" data-fold="([^"]*)"( open)?>\s*<summary><span class="attn-sum">')
    with TestClient(app) as c:
        login(c)
        page = c.get("/attention").text
        folds = re.findall(fold_re, page)
        by_count = {int(n): (key, bool(opened)) for _why, n, key, opened in folds}
        assert 8 in by_count and by_count[8][1] is False, folds  # eight with no contact (the seven and P1S): folded
        assert 1 in by_count and by_count[1][1] is True, folds  # the rejected login: open
        # Kvalitet M1: the fold is remembered by the reason's key, never by the words, the class or the order
        assert by_count[8][0] == "attn.off" and by_count[1][0] == "attn.conn_auth_failed"
        c.get("/lang/uk")
        uk = {key for _w, _n, key, _o in re.findall(fold_re, c.get("/attention").text)}
        assert uk == {"attn.off", "attn.conn_auth_failed"}
        m.snapshot("x0").set_connection(Connection.AUTH_FAILED, DETAIL_AUTH)  # a printer changes group
        again = {int(n): key for _w, n, key, _o in re.findall(fold_re, c.get("/attention").text)}
        assert again == {7: "attn.off", 2: "attn.conn_auth_failed"}
    # Kvalitet L2: the heading stays a heading outside the summary, so heading navigation lists it
    assert '<summary><h3' not in page
    js = (STATIC / "static" / "js" / "attention.js").read_text()
    assert 'var KEY = "pf-attn-fold"' in js and 'else folds[k] = d.open ? "open" : "closed";' in js


def test_attention_draws_each_groups_fold_from_its_cookie(clock, services):
    """Operator 2026-12-21: the folds attention.js saves come back in a cookie, and the server draws the groups with
    them, so nothing opens and closes after the page loads. A group with no saved fold keeps the page's default;
    keys that are not the page's own, and values other than o/c, are ignored."""
    from app.domain.status import Connection
    from app.printers import PrinterConfig
    many = [PrinterConfig(id=f"x{i}", name=f"X{i}", vendor="bambu", model="P1S", transport="sim", stale_after_s=30)
            for i in range(7)]
    from tests.conftest import P1S, CORE
    m, f = make_manager(clock, [P1S, CORE] + many)
    for p in many:
        m.snapshot(p.id).set_connection(Connection.DISCONNECTED, "")
    m.snapshot("core").set_connection(Connection.AUTH_FAILED, DETAIL_AUTH)
    app = create_app(m, services.auth, services.repo, start_manager=False)
    fold_re = r'<details class="attn-fold" data-fold="([^"]*)"( open)?>'

    def folds(c):
        return {k: bool(o) for k, o in re.findall(fold_re, c.get("/attention").text)}
    with TestClient(app) as c:
        login(c)
        assert folds(c) == {"attn.off": False, "attn.conn_auth_failed": True}  # no cookie: the defaults
        c.cookies.set("pf-attn-fold", "attn.off:o/attn.conn_auth_failed:c", path="/attention")
        assert folds(c) == {"attn.off": True, "attn.conn_auth_failed": False}
        c.cookies.set("pf-attn-fold", "attn.off:o", path="/attention")  # only one saved: the other keeps its default
        assert folds(c) == {"attn.off": True, "attn.conn_auth_failed": True}
        c.cookies.set("pf-attn-fold", "attn.off:x/Attn.conn_auth_failed:c/<b>:o/attn.off", path="/attention")
        assert folds(c) == {"attn.off": False, "attn.conn_auth_failed": True}
        page = c.get("/attention").text
    # The parts attention.js draws again in place, and the plates (their own script) outside them
    assert page.count('data-attn-swap="head"') == 1 and page.count('data-attn-swap="lists"') == 1
    assert page.index('data-attn-swap="head"') < page.index('data-attn-swap="lists"') < page.index('data-fold="attn.off"')


def test_attention_updates_in_place_after_a_wait_and_never_reloads_for_a_change():
    """Operator 2026-12-21: no reload when the list changes; the page waits about 2 s after the last change, then
    fetches itself and swaps its parts, keeping the scroll and the menu count; folds in the cookie (source check,
    as for the other scripts without node)."""
    js = (STATIC / "static" / "js" / "attention.js").read_text()
    assert "DELAY = 2000" in js and "timer = setTimeout(update, DELAY)" in js and "clearTimeout(timer)" in js
    # the timer restarts only when the list itself changed, so a steady stream of updates cannot hold it off
    assert "if (s !== last || !timer)" in js
    assert 'fetch("/attention"' in js and "[data-attn-swap]" in js and "el.replaceWith(" in js
    assert "var y = window.scrollY;" in js and "window.scrollTo(window.scrollX, y);" in js
    assert 'getElementById("navAttn")' in js and "wireFolds();" in js
    # not while someone is in the list, a confirmation is open or a form is being sent
    assert 'document.querySelector("form[data-busy], dialog[open]")' in js and "main.contains(a)" in js
    assert "if (!e.defaultPrevented)" in js  # a form waiting in its confirmation does not hold the page
    # a reload is the fallback for the unexpected only, never the answer to a change
    assert js.count("location.reload()") == 1 and '.catch(function () { location.reload(); });' in js
    assert 'document.cookie = KEY + "=" + v + "; path=/attention' in js and "localStorage.setItem" not in js


def test_attention_reasons_never_share_a_text():
    """Attention groups printers by the reason's text, so two attn.* keys may never read the same in any language
    (quality review of review-attention-files, N3)."""
    import json
    for lang in ("en", "uk"):
        texts = json.loads((Path(__file__).resolve().parent.parent / "app" / "web" / "i18n" / f"{lang}.json").read_text(encoding="utf-8"))
        seen = {}
        for k, v in texts.items():
            if k.startswith("attn.") and isinstance(v, str) and "{" not in v:
                assert v not in seen, f"{lang}: {k} and {seen.get(v)} both read {v!r}"
                seen[v] = k


def test_a_saved_norwegian_recipient_and_override_fall_back_to_english():
    """Kvalitet, Low (2026-12-18): a notification recipient saved with "nb" kept it, so a whole extra tile set was
    built in "nb" and old Norwegian overrides still came through. Both are ignored now, and left out of the export."""
    import json as _json
    from app import setup_io
    from app.domain.notify import SHARED, Notifier, Target
    from app.i18n import Translator
    from tests.conftest import Services
    svc = Services()
    n = Notifier(svc.db, Translator(svc.db))
    n.save(SHARED, Target(url="http://127.0.0.1:9/x", fmt="json", lang="en"), "boss")
    row = svc.db.one("SELECT key, value FROM settings WHERE key LIKE 'notify.%'")
    d = _json.loads(row["value"])
    d["lang"] = "nb"
    svc.db.execute("UPDATE settings SET value = ? WHERE key = ?", (_json.dumps(d), row["key"]))
    assert n.load(SHARED).lang == "en" and n.langs() == ["en"]
    svc.db.execute("INSERT INTO translation_overrides (lang, key, text, updated_at, updated_by) "
                   "VALUES ('nb', 'nav.status', 'Status (nb)', 'x', 'boss')")
    tr = Translator(svc.db)
    assert tr.t("nav.status", "nb") == tr.t("nav.status", "en") != "Status (nb)"
    exported = setup_io.export(svc.db, svc.box)
    assert not [t for t in exported["translations"] if t["lang"] == "nb"]
