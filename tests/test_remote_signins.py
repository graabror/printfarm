"""Remote sign-ins on Settings › Remote access (app/domain/remote_signins.py; feedback round 2026-12-09, item 22)."""
from __future__ import annotations

import time
from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.adapters.registry import AdapterFactory
from app.db import Database
from app.domain import remote_signins as rsi
from app.domain.manager import StatusManager
from app.web.access import AccessPolicy
from app.web.app import create_app
from tests.conftest import FAST, P1S, VIEWER_PW, Services, login

NOW = datetime.now(timezone.utc)


def _ago(days: float) -> str:
    return (NOW - timedelta(days=days)).isoformat(timespec="seconds")


def _add(db, actor, ok, ip, days=1.0, via=None, remote=1):
    db.execute("INSERT INTO audit_log (at, actor, action, detail, remote, net, via) VALUES (?,?,?,?,?,?,?)",
               (_ago(days), actor, "login" if ok else "login_failed", ip, remote, rsi.net_of(ip) if remote else None, via))


# --- the pieces -------------------------------------------------------------------------------
def test_net_of_is_a_slash_16_or_48():
    assert rsi.net_of("203.0.113.9") == "203.0.0.0/16"
    assert rsi.net_of("::ffff:203.0.113.9") == "203.0.0.0/16"
    assert rsi.net_of("2001:db8:1:2::5") == "2001:db8:1::/48"
    assert rsi.net_of("testclient") is None


def test_proxy_hint_names_a_header_only_when_it_names_another_client():
    assert rsi.proxy_hint({}, "203.0.113.9") is None
    assert rsi.proxy_hint({"cf-connecting-ip": "198.51.100.7"}, "203.0.113.9") == "cf-connecting-ip"
    assert rsi.proxy_hint({"cf-connecting-ip": "203.0.113.9"}, "203.0.113.9") is None  # the CDN is trusted
    # Behind a trusted chain the walk ends at the visitor, who is also first in X-Forwarded-For.
    assert rsi.proxy_hint({"x-forwarded-for": "203.0.113.9, 198.51.100.1"}, "203.0.113.9") is None
    assert rsi.proxy_hint({"x-forwarded-for": "203.0.113.9, 198.51.100.1"}, "198.51.100.1") == "x-forwarded-for"


def test_csv_cells_that_a_spreadsheet_would_run_get_an_apostrophe():
    assert [rsi.csv_cell(v) for v in ("=cmd|' /C calc'!A0", "+1", "-1", "@x", "\tx", "ok", None)] == \
        ["'=cmd|' /C calc'!A0", "'+1", "'-1", "'@x", "'\tx", "ok", ""]


# --- the sums and the lines -------------------------------------------------------------------
def test_summary_and_users_put_refusals_first_and_follow_the_period():
    db = Database(":memory:")
    s = rsi.RemoteSignins(db)
    _add(db, "anna", True, "203.0.113.9", days=1)
    _add(db, "anna", True, "203.0.113.9", days=2)
    _add(db, "bo", True, "198.51.100.4", days=0.5)
    _add(db, "admin", False, "192.0.2.66", days=3)
    _add(db, None, False, "192.0.2.66", days=3)  # an empty name
    _add(db, "old", True, "203.0.113.9", days=40)
    _add(db, "local", True, "192.168.1.5", days=1, remote=0)  # never on the page
    week = s.summary("7")
    assert (week.logged_in, week.refused, week.users, week.total) == (3, 2, 4, 5)
    assert s.summary("all").users == 5
    lines = s.users("7")
    assert [ln["user"] for ln in lines][:2] in (["admin", ""], ["", "admin"])  # refusals first
    assert [ln["user"] for ln in lines][2:] == ["bo", "anna"]  # then the latest first
    anna = lines[-1]
    assert (anna["ok"], anna["refused"], len(anna["rows"]), anna["more"]) == (2, 0, 2, False)
    assert [r["user"] for r in s.user_rows("all", "anna")] == ["anna", "anna"]
    assert s.user_rows("7", "old") == []


def test_each_user_line_holds_only_the_latest_sign_ins():
    db = Database(":memory:")
    for i in range(rsi.PER_USER + 5):
        _add(db, "anna", True, "203.0.113.9", days=1 + i / 100)
    (line,) = rsi.RemoteSignins(db).users("all")
    assert len(line["rows"]) == rsi.PER_USER and line["more"] and line["rows"][0]["at"] > line["rows"][-1]["at"]


def test_proxy_warning_for_a_cdn_header_or_one_network_with_several_users():
    db = Database(":memory:")
    s = rsi.RemoteSignins(db)
    for who, ip in (("a", "172.64.1.1"), ("b", "104.22.3.4"), ("c", "162.158.9.9")):
        _add(db, who, True, ip, via="cf-connecting-ip")
    assert s.summary("all").warning == "header"
    _add(db, "d", True, "203.0.113.9")  # one sign-in without the header: not every one comes through it
    assert s.summary("all").warning is None

    db2 = Database(":memory:")
    s2 = rsi.RemoteSignins(db2)
    for who, ip in (("a", "198.51.1.1"), ("b", "198.51.200.3")):
        _add(db2, who, True, ip)
    assert s2.summary("all").warning is None  # too few
    _add(db2, "c", True, "198.51.7.7")
    sm = s2.summary("all")
    assert sm.warning == "network" and sm.net == "198.51.0.0/16"

    db3 = Database(":memory:")  # one person trying many names from one address is not a proxy
    for who in ("admin", "root", "test", "x"):
        _add(db3, who, False, "198.51.1.1")
    assert rsi.RemoteSignins(db3).summary("all").warning is None


def test_refused_sign_ins_never_raise_or_hide_the_proxy_warning():
    """Security review 2026-12-09: anyone can send a forwarding header with a wrong password."""
    db = Database(":memory:")
    s = rsi.RemoteSignins(db)
    for i, h in enumerate(("cf-connecting-ip", "true-client-ip", "fastly-client-ip", "x-forwarded-for") * 3):
        _add(db, f"guess{i}", False, f"203.0.113.{i}", via=h)
    assert s.summary("all").warning is None and s.summary("all").refused == 12
    for who in ("a", "b", "c"):  # three users really behind one network
        _add(db, who, True, f"198.51.{ord(who)}.1")
    assert s.summary("all").warning == "network"  # the refusals from elsewhere do not hide it
    assert s.summary("all").net == "198.51.0.0/16"


def test_the_panel_reads_sums_per_day_and_stays_fast_with_years_of_rows():
    """Quality review 2026-12-09, M1: every period under 200 ms, also "All" over two years of a brute-force history."""
    db = Database(":memory:")
    plan = " ".join(r[3] for r in db.all("EXPLAIN QUERY PLAN SELECT at FROM audit_log WHERE remote = 1 AND "
                                         "action IN ('login', 'login_failed') AND actor = ? AND at >= ? "
                                         "ORDER BY at DESC LIMIT 10", ("a", "2026")))
    assert "audit_log_remote_actor" in plan
    rows = []
    for i in range(200000):  # two years: a few real users, and refusals from a guesser trying many names
        ok = i % 4 == 0
        rows.append((_ago(i / 275), f"u{i % 40}" if ok else f"guess{i % 2000}", "login" if ok else "login_failed",
                     f"203.0.{i % 250}.{i % 200}", 1, f"203.{i % 50}.0.0/16", None))
    db.executemany("INSERT INTO audit_log (at, actor, action, detail, remote, net, via) VALUES (?,?,?,?,?,?,?)", rows)
    s = rsi.RemoteSignins(db, keep_days=lambda: 730)
    assert s.summary("all").total == 200000  # the trigger kept the sums
    for p in rsi.PERIODS:
        t0 = time.perf_counter()
        panel = s.panel(p, None)
        took = time.perf_counter() - t0
        assert took < 0.2, (p, took)
        assert len(panel["users"]) == rsi.USER_LINES and all(len(ln["rows"]) <= rsi.PER_USER for ln in panel["users"])
    assert sum(1 for _ in s.export("all")) == 200000  # in batches, newest first


def test_all_is_what_is_kept_and_the_sums_go_with_the_rows():
    import asyncio

    from app.domain.retention import Retention
    db = Database(":memory:")
    _add(db, "a", True, "203.0.113.9", days=200)
    _add(db, "b", True, "203.0.113.9", days=10)
    _add(db, "b", False, "203.0.113.9", days=200)
    s = rsi.RemoteSignins(db, keep_days=lambda: 90)
    assert (s.summary("all").logged_in, s.summary("all").refused) == (2, 1)  # until the nightly deletion
    assert [r["user"] for r in s.user_rows("all", "a")] == []  # the rows themselves: what is kept
    asyncio.run(Retention(db, lambda ip: True).prune())  # remote sign-ins: 90 days by default
    sm = s.summary("all")
    assert (sm.logged_in, sm.refused, sm.users) == (1, 0, 1)  # the sums went with the rows
    assert [(ln["user"], ln["ok"], ln["refused"]) for ln in s.users("all")] == [("b", 1, 0)]
    assert [r["user"] for r in db.all("SELECT user FROM remote_signin_days")] == ["b"]
    assert db.one("SELECT COUNT(*) FROM remote_signin_nets")[0] == 1


def test_proxy_hint_reads_addresses_not_text():
    """Quality review 2026-12-09, N1: a port, brackets or another spelling is the same client."""
    assert rsi.proxy_hint({"x-forwarded-for": "203.0.113.9:5678"}, "203.0.113.9") is None
    assert rsi.proxy_hint({"cf-connecting-ip": "[2001:db8::1]:443"}, "2001:0db8:0:0::1") is None
    assert rsi.proxy_hint({"true-client-ip": "::ffff:203.0.113.9"}, "203.0.113.9") is None
    assert rsi.proxy_hint({"x-forwarded-for": "unknown, 203.0.113.9"}, "198.51.100.1") is None  # not an address
    assert rsi.proxy_hint({"x-forwarded-for": "198.51.100.7:80"}, "203.0.113.9") == "x-forwarded-for"


def test_one_shared_network_without_a_proxy_does_not_warn():
    """Quality review 2026-12-09, L2: a VPN in PRINTFARM_REMOTE_NETS, an office's private range, a carrier's CGNAT."""
    import ipaddress
    for net, remote_nets in (("10.99.{}.1", ["10.99.0.0/24"]), ("100.64.{}.1", []), ("172.16.{}.1", []),
                             ("198.51.{}.1", ["198.51.0.0/16"])):
        db = Database(":memory:")
        for i, who in enumerate(("a", "b", "c")):
            _add(db, who, True, net.format(i))
        nets = [ipaddress.ip_network(n) for n in remote_nets]
        assert rsi.RemoteSignins(db, remote_nets=lambda: nets).summary("all").warning is None, net
    assert rsi.RemoteSignins(db).summary("all").warning == "network"  # 198.51/16 is not quiet by itself


def test_backfill_sorts_old_sign_ins_once():
    db = Database(":memory:")
    for ip in ("203.0.113.9", "192.168.1.5", None):
        db.execute("INSERT INTO audit_log (at, actor, action, detail) VALUES (?,?,?,?)", (_ago(1), "a", "login", ip))
    db.execute("INSERT INTO audit_log (at, actor, action, detail) VALUES (?,?,?,?)", (_ago(1), "a", "printer_add", "x"))
    s = rsi.RemoteSignins(db)
    assert s.backfill(lambda ip: not ip.startswith("192.168.")) == 3
    got = [tuple(r) for r in db.all("SELECT detail, remote, net FROM audit_log WHERE action = 'login' ORDER BY id")]
    assert got == [("203.0.113.9", 1, "203.0.0.0/16"), ("192.168.1.5", 0, None), (None, 0, None)]
    db.execute("INSERT INTO audit_log (at, actor, action, detail) VALUES (?,?,?,?)", (_ago(1), "a", "login", "8.8.8.8"))
    assert s.backfill(lambda ip: True) == 0  # once
    assert [r["user"] for r in db.all("SELECT user FROM remote_signin_days")] == ["a"]  # the sorted one is summed


def test_backfill_goes_in_batches_and_logs(caplog, monkeypatch):
    import logging
    monkeypatch.setattr(rsi, "BATCH", 7)
    db = Database(":memory:")
    db.executemany("INSERT INTO audit_log (at, actor, action, detail) VALUES (?,?,?,?)",
                   [(_ago(1), f"u{i}", "login_failed", f"203.0.113.{i}") for i in range(20)])
    calls = []
    real = db.transaction
    monkeypatch.setattr(db, "transaction", lambda *a, **k: calls.append(1) or real(*a, **k))
    with caplog.at_level(logging.INFO, logger="app.domain.remote_signins"):
        assert rsi.RemoteSignins(db).backfill(lambda ip: True) == 20
    assert len(calls) == 3  # 7 + 7 + 6
    assert [m for m in caplog.messages if "sign-ins" in m][:1] == ["Sorting old sign-ins for Settings › Remote access (once)"]
    assert any(m.startswith("Sorted 20 old sign-ins") for m in caplog.messages)
    assert rsi.RemoteSignins(db).summary("7").refused == 20


# --- the page, the sign-in and the CSV --------------------------------------------------------
def _app(tmp_path):
    svc = Services(str(tmp_path / "db.sqlite3"))
    manager = StatusManager([P1S], AdapterFactory(), backoff=FAST, watchdog_interval_s=0.05)
    access = AccessPolicy(svc.auth, mode="remote")  # "testclient" is not an IP and counts as outside
    return svc, TestClient(create_app(manager, svc.auth, svc.repo, access=access))


def _try(c, user, pw, headers):
    import re
    c.cookies.clear()
    token = re.search(r'name="csrf" value="([^"]+)"', c.get("/login").text).group(1)
    return c.post("/login", data={"username": user, "password": pw, "csrf": token}, headers=headers,
                  follow_redirects=False)


def test_a_sign_in_through_an_untrusted_cdn_is_marked_and_warned_about(tmp_path):
    from tests.conftest import ADMIN_PW
    svc, c = _app(tmp_path)
    with c:
        for h in ("CF-Connecting-IP", "True-Client-IP", "X-Forwarded-For"):  # an outsider without a password
            _try(c, "admin", "wrong", {h: "198.51.100.7"})
        cdn = {"CF-Connecting-IP": "198.51.100.7"}
        assert _try(c, "admin", ADMIN_PW, cdn).status_code == 303
        rows = svc.db.all("SELECT action, remote, net, via FROM audit_log WHERE action IN ('login', 'login_failed') "
                          "ORDER BY id")
        assert [r["via"] for r in rows] == ["cf-connecting-ip", "true-client-ip", "x-forwarded-for", "cf-connecting-ip"]
        assert all(r["remote"] == 1 and r["net"] is None for r in rows)  # "testclient" has no network
        page = c.get("/admin/remote").text
        assert 'id="signins"' in page and "<details" in page and " open" not in page.split('id="signins"')[1][:5]
        assert "3 refused, 1 logged in" in page
        assert "PRINTFARM_TRUSTED_PROXIES" not in page  # refusals never raise the warning, and 1 sign-in is too few
        for _ in range(2):
            assert _try(c, "admin", ADMIN_PW, cdn).status_code == 303
        page = c.get("/admin/remote?period=30").text
        assert "PRINTFARM_TRUSTED_PROXIES" in page and 'aria-current="true">30 days' in page
        assert "may not be the visitors" in page and "proxy&#39;s, not the visitors" not in page
        one = c.get("/admin/remote?user=admin").text
        assert "Sign-ins for admin" in one and "Back to all users" in one


def test_the_csv_is_guarded_against_formulas_and_only_for_administrators(tmp_path):
    svc, c = _app(tmp_path)
    with c:
        login(c, "=HYPERLINK(\"http://x\")", "nope")
        login(c, "leser", VIEWER_PW)
        assert c.get("/admin/remote/signins.csv").status_code in (403, 303)
        c.cookies.clear()
        login(c)
        r = c.get("/admin/remote/signins.csv?period=all")
        assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
        assert "attachment" in r.headers["content-disposition"]
        body = r.content.decode("utf-8")
        assert body.startswith("﻿Time (UTC);User;")
        assert "'=HYPERLINK" in body and "\n=HYPERLINK" not in body and ";=HYPERLINK" not in body
        assert c.get("/admin/remote/signins.csv?period=nonsense").status_code == 200  # falls back to 7 days


# --- how long they are kept (app/domain/retention.py) ------------------------------------------
def test_pruning_follows_what_was_stored_at_the_sign_in():
    import asyncio

    from app.domain.retention import Retention
    db = Database(":memory:")
    _add(db, "a", True, "10.99.0.5", days=200, remote=1)  # a VPN address that counted as outside then
    _add(db, "b", True, "203.0.113.9", days=200, remote=0)  # counted as local then
    _add(db, "c", True, "203.0.113.9", days=10, remote=1)
    gone = asyncio.run(Retention(db, lambda ip: not ip.startswith("10.")).prune())
    left = [r["actor"] for r in db.all("SELECT actor FROM audit_log ORDER BY id")]
    assert gone.get("remote_logins") == 1 and left == ["b", "c"]  # b goes with the audit log (two years)


def test_kept_for_sits_in_the_panel_and_saving_opens_it_again(tmp_path):
    svc, c = _app(tmp_path)
    with c:
        login(c)
        page = c.get("/admin/remote").text
        assert 'action="/admin/remote/keep"' in page.split('id="signins"')[1]
        import re
        token = re.search(r'name="csrf" value="([^"]+)"', page).group(1)
        r = c.post("/admin/remote/keep", data={"csrf": token, "days": "365"}, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/admin/remote?period=7#signins"
        assert 'value="365" selected' in c.get(r.headers["location"]).text


def test_the_panel_is_read_away_from_the_event_loop(tmp_path, monkeypatch):
    """Quality review 2026-12-09, M1: the reads run in a thread, not on the loop that serves every other request."""
    import asyncio
    seen = []
    real = rsi.RemoteSignins.panel

    def panel(self, period, user):
        try:
            asyncio.get_running_loop()
            seen.append("loop")
        except RuntimeError:
            seen.append("thread")
        return real(self, period, user)

    monkeypatch.setattr(rsi.RemoteSignins, "panel", panel)
    svc, c = _app(tmp_path)
    with c:
        login(c)
        assert c.get("/admin/remote?period=all").status_code == 200
    assert seen == ["thread"]
