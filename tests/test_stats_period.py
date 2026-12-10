"""The period on the Statistics page (design round 2026-12-09, item 14): the address, the arrows, the comparison
with the period before, the viewer's time zone and the old links."""
from __future__ import annotations

import re
from pathlib import Path
from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from app.domain import stats_period as sp
from app.domain.stats import compute_range, key_figures
from app.web.app import create_app
from tests.conftest import features_on, login
from tests.test_stats import _app, _iso

OSLO = ZoneInfo("Europe/Oslo")
NOW = datetime(2026, 12, 9, 15, 30, tzinfo=OSLO).timestamp()  # a Wednesday


def per(**q):
    return sp.parse(q, NOW, OSLO)


def test_this_week_is_monday_to_now_and_compared_with_the_same_stretch_the_week_before():
    p = per(p="week")
    assert (p.kind, p.preset, p.start, p.end, p.days) == ("week", "week", date(2026, 12, 7), date(2026, 12, 9), 3)
    assert p.since == datetime(2026, 12, 7, tzinfo=OSLO).timestamp() and p.until == NOW and p.ongoing
    assert p.prev_since == datetime(2026, 11, 30, tzinfo=OSLO).timestamp()
    assert p.prev_until == datetime(2026, 12, 2, 15, 30, tzinfo=OSLO).timestamp()  # up to the same time
    assert (p.prev_start, p.prev_end) == (date(2026, 11, 30), date(2026, 12, 2))
    assert p.prev_query == "from=2026-11-30&to=2026-12-06" and p.next_query is None


def test_presets_and_their_arrows():
    assert (per(p="today").start, per(p="today").kind) == (date(2026, 12, 9), "day")
    y = per(p="yesterday")
    assert (y.start, y.kind, y.prev_query, y.next_query) == (date(2026, 12, 8), "day", "from=2026-12-07&to=2026-12-07",
                                                             "from=2026-12-09&to=2026-12-09")
    lw = per(p="lastweek")
    assert (lw.start, lw.end, lw.days, lw.ongoing) == (date(2026, 11, 30), date(2026, 12, 6), 7, False)
    assert lw.next_query == "from=2026-12-07&to=2026-12-13"
    assert per(**dict(x.split("=") for x in lw.next_query.split("&"))).preset == "week"  # the arrow lands on This week
    m = per(p="month")
    assert (m.start, m.end, m.kind, m.next_query) == (date(2026, 12, 1), date(2026, 12, 9), "month", None)
    assert m.prev_until == datetime(2026, 11, 9, 15, 30, tzinfo=OSLO).timestamp()
    lm = per(p="lastmonth")
    assert (lm.start, lm.end, lm.days, lm.prev_query) == (date(2026, 11, 1), date(2026, 11, 30), 30,
                                                          "from=2026-10-01&to=2026-10-31")
    yr = per(p="year")
    assert (yr.start, yr.kind, yr.prev_query) == (date(2026, 1, 1), "year", "from=2025-01-01&to=2025-12-31")
    d30 = per(p="30d")
    assert (d30.start, d30.end, d30.days, d30.kind, d30.preset) == (date(2026, 11, 10), date(2026, 12, 9), 30, "days", "30d")
    assert d30.prev_query == "from=2026-10-11&to=2026-11-09"


def test_last_n_days_and_typed_dates():
    n = per(last="45")
    assert (n.start, n.days, n.preset) == (date(2026, 10, 26), 45, "45d")
    c = per(**{"from": "2026-12-02", "to": "2026-11-20"})  # the wrong way round is turned
    assert (c.start, c.end, c.days, c.kind, c.preset) == (date(2026, 11, 20), date(2026, 12, 2), 13, "days", None)
    assert (c.prev_query, c.next_query) == ("from=2026-11-07&to=2026-11-19", "from=2026-12-03&to=2026-12-15")
    # A run of days past today counts only the days that have begun; all of it in the future is today
    assert (per(**{"from": "2026-12-05", "to": "2026-12-20"}).end, per(**{"from": "2026-12-05", "to": "2026-12-20"}).days) == (date(2026, 12, 9), 5)
    f = per(**{"from": "2026-12-14", "to": "2026-12-20"})
    assert (f.start, f.end, f.kind) == (date(2026, 12, 9), date(2026, 12, 9), "day")
    assert per(**{"from": "2026-12-01", "to": "2026-12-31"}).kind == "month"  # a whole month steps by months
    assert per(**{"from": "nonsense"}).preset == "7d"  # the default
    assert per(**{"from": "1900-01-01", "to": "2026-12-09"}).days == sp.MAX_DAYS


def test_the_buttons_are_today_7_days_30_days_and_this_month():
    """The operator chose B (2026-12-09): "7 days" as a button and the default, "This week" under Custom…."""
    assert sp.BUTTONS == ("today", "7d", "30d", "month") and "week" in sp.PRESETS
    d = per()
    assert (d.preset, d.start, d.end, d.days, d.kind) == ("7d", date(2026, 12, 3), date(2026, 12, 9), 7, "days")
    assert (d.prev_start, d.prev_end) == (date(2026, 11, 26), date(2026, 12, 2))


def test_the_old_links_keep_working():
    h = per(p="24h")
    assert (h.kind, h.until - h.since, h.prev_until, h.prev_query) == ("hours", 86400, NOW - 86400, None)
    s = per(p="7d")
    assert (s.start, s.days, s.preset) == (date(2026, 12, 3), 7, "7d")
    assert per(p="30d").days == 30


def test_days_follow_the_viewers_time_zone():
    # 23:30 on Wednesday in Oslo is already Thursday in Tokyo
    late = datetime(2026, 12, 9, 23, 30, tzinfo=OSLO).timestamp()
    assert sp.parse({"p": "today"}, late, OSLO).start == date(2026, 12, 9)
    tokyo = sp.parse({"p": "today"}, late, sp.zone("Asia/Tokyo"))
    assert tokyo.start == date(2026, 12, 10) and tokyo.since == datetime(2026, 12, 10, tzinfo=ZoneInfo("Asia/Tokyo")).timestamp()
    assert sp.zone("../../etc/passwd") is not None and sp.zone("No/Such_Zone") is not None  # falls back


def test_the_period_counts_only_its_own_prints(services):
    db = services.auth.db
    p = per(p="lastweek")
    for t, oc in ((p.since - 60, "FINISHED"), (p.since + 60, "FINISHED"), (p.until - 60, "FAILED"), (p.until + 60, "FINISHED"),
                  (p.prev_since + 60, "CANCELLED")):
        db.execute("INSERT INTO prints (printer_id, printer_name, model, job_name, started_at, ended_at, outcome, error_codes) "
                   "VALUES ('p1', '1-01', 'P1S', 'kube', ?, ?, ?, '[]')", (_iso(t - 600), _iso(t), oc))
    d = compute_range(db, p.since, p.until, text_for=lambda c, x: None)
    assert (d["prints"], d["finished"], d["failed"]) == (2, 1, 1)
    b = key_figures(db, p.prev_since, p.prev_until)
    assert (b["prints"], b["cancelled"], b["finished"]) == (2, 1, 1)  # the one a minute before Monday is the week before


def test_page_shows_the_period_the_comparison_and_the_picker(services):
    features_on(services.db, "stats")  # off in a new installation since 1.0.16
    with TestClient(create_app(*_app(services))) as c:
        login(c)
        c.cookies.set("pf_tz", "Europe%2FOslo")
        page = c.get("/stats?p=lastweek").text
        assert 'data-tz="Europe/Oslo"' in page
        # Last week's first and last day, as dates the script writes in the page's language
        assert re.search(r'<time datetime="\d{4}-\d{2}-\d{2}" data-day>[^<]+</time> – <time datetime="\d{4}-\d{2}-\d{2}" data-day>', page)
        assert "compared with the week before" in page and "(7 days)" in page
        assert 'aria-label="Previous period"' in page and 'aria-label="Next period"' in page
        assert 'title="The last 7 days, today included"' in page and 'name="last" min="1"' in page
        assert re.search(r'name="last"[^>]*value="7"', page)  # "Last N days" starts at 7 (main thread 2026-12-09)
        assert re.search(r'name="last"[^>]*value="45"', c.get("/stats?last=45").text)
        assert '<a href="/stats?p=' in page and "Custom…" in page and 'name="last"' in page
        assert 'type="date" name="from"' in page and 'id="statsCal"' in page and "js/stats.js" in page
        assert 'class="stats-delta"' in page and "Week before: no prints" in page and "from 0" not in page
        assert "Last 24 hours" in c.get("/stats?p=24h").text  # an old link
        assert c.get("/stats?p=7d").status_code == 200 and c.get("/stats?from=2026-01-01&to=2026-12-31").status_code == 200
        today = c.get("/stats?p=today").text
        assert "(1 day)" in today and "compared with the day before" in today
        assert 'aria-disabled="true"' in today  # no next period yet
        c.get("/lang/nb")
        assert c.get("/stats?last=10").status_code == 200


def test_the_script_has_monday_weeks_the_keys_and_the_language():
    js = open("app/web/static/js/stats.js", encoding="utf-8").read()
    assert "new Date(2024, 0, 1, 12);  // a Monday" in js and "(first.getDay() + 6) % 7" in js
    for key in ("ArrowLeft", "ArrowRight", "ArrowUp", "ArrowDown", "PageUp", "PageDown", "Home", "End", "Escape"):
        assert f'"{key}"' in js
    assert "documentElement.lang" in js and 'role", "grid"' in js and "aria-current\", \"date\"" in js
    assert "hour12" not in js and "pf_tz" in js


def test_a_file_database_reads_the_parts_at_the_same_time_with_the_same_numbers(tmp_path):
    """On a database file each part of the page has a read-only connection of its own (measured 2026-12-09:
    a year with 1000 printers from 5.7 s to 1.4 s); the numbers are the same as read one after the other."""
    from app.db import Database
    from app.domain import stats as st
    db = Database(tmp_path / "s.db")
    p = per(p="lastweek")
    for i in range(40):
        t = p.prev_since + i * 6 * 3600
        db.execute("INSERT INTO prints (printer_id, printer_name, model, job_name, started_at, ended_at, outcome, error_codes) "
                   "VALUES (?, ?, 'P1S', ?, ?, ?, ?, ?)", (f"p{i % 3}", f"1-0{i % 3}", f"job{i % 4}", _iso(t), _iso(t + 3600),
                                                           ("FINISHED", "FAILED", "CANCELLED")[i % 3],
                                                           '["0700_8010"]' if i % 3 == 1 else "[]"))
        db.execute("INSERT INTO event_log (at, level, source, printer_id, code, detail) VALUES (?, 'info', 'printer', ?, "
                   "'PRINTING', '{\"k\":\"log.ev.state\"}')", (_iso(t), f"p{i % 3}"))
    args = dict(text_for=lambda c, x: None, compare=(p.prev_since, p.prev_until))
    together = st.compute_range(db, p.since, p.until, **args)
    seen = []
    real = st._in_parallel
    st._in_parallel = lambda d, parts: (seen.append(len(parts)), {k: f(st._Reader(d)) for k, f in parts.items()})[1]
    try:
        one_by_one = st.compute_range(db, p.since, p.until, **args)
    finally:
        st._in_parallel = real
    assert seen == [8] and together == one_by_one
    assert together["prints"] > 0 and together["before"]["prints"] > 0 and together["files"]
    assert together["problems"][0]["failed"] > 0


def test_odd_addresses_give_a_period_not_an_error_page(services):
    """Security check 2026-12-09: a date at the end of the calendar and a Unicode digit gave a 500."""
    features_on(services.db, "stats")  # off in a new installation since 1.0.16
    far = per(**{"from": "2026-01-01", "to": "9999-12-31"})
    assert (far.start, far.end, far.next_query) == (date(2026, 1, 1), date(2026, 12, 9), None)
    assert per(**{"from": "9999-12-31", "to": "9999-12-31"}).start == date(2026, 12, 9)
    assert per(**{"from": "0001-01-01", "to": "0001-01-02"}).start == sp.EARLIEST
    assert per(**{"from": "0001-01-01", "to": "9999-12-31"}).days == sp.MAX_DAYS
    assert per(last="²").preset == "7d" and per(last="١٢").preset == "7d"
    assert per(last="0").days == 1 and per(last="9999").days == sp.MAX_DAYS and per(last="99999").days == sp.MAX_DAYS
    assert per(last=" 12 ").days == 12
    assert per(p="99999d").preset == "7d" and per(p="0d").preset == "7d"
    with TestClient(create_app(*_app(services))) as c:
        login(c)
        for q in ("from=2026-01-01&to=9999-12-31", "from=9999-12-31", "last=%C2%B2", "to=0001-01-01", "p=9999d"):
            assert c.get(f"/stats?{q}").status_code == 200, q


def test_an_ongoing_period_is_compared_by_the_local_calendar_across_summer_time():
    """Review L1 (2026-12-09): Oslo went to summer time on Sunday 29 March 2026, so that day had 23 hours. On
    Wednesday 1 April at 15:30 the 7 days run from Thursday 26 March, across the change; the 7 days before are
    compared up to Wednesday 25 March 15:30 on the clock, not 14:30 as counting seconds gave."""
    now = datetime(2026, 4, 1, 15, 30, tzinfo=OSLO).timestamp()
    p = sp.parse({"p": "7d"}, now, OSLO)
    assert (p.start, p.prev_since) == (date(2026, 3, 26), datetime(2026, 3, 19, tzinfo=OSLO).timestamp())
    assert p.prev_until == datetime(2026, 3, 25, 15, 30, tzinfo=OSLO).timestamp()
    assert p.prev_until - p.prev_since == p.until - p.since + 3600  # an hour apart in seconds, the same on the clock
    # and the other way, into winter time (25 October 2026)
    now = datetime(2026, 10, 27, 9, 0, tzinfo=OSLO).timestamp()
    m = sp.parse({"p": "7d"}, now, OSLO)
    assert m.prev_until == datetime(2026, 10, 20, 9, 0, tzinfo=OSLO).timestamp()


def test_the_days_kept_are_in_the_custom_menu_and_a_cut_period_is_warned(services):
    """B4 (operator 2026-12-10): "kept for 90 days" stood alone under the last table. It is now beside the Custom
    dates, which (and the calendar) start at the first day kept, and a warning shows only when the period or what
    it is compared with begins before that day."""
    features_on(services.db, "stats")
    with TestClient(create_app(*_app(services))) as c:
        login(c)
        page = c.get("/stats?p=7d").text
        menu = page[page.index('id="statsCustom"'):page.index("</details>")]
        assert "Statistics are kept for 90 days" in menu and 'href="/settings/statistics"' in menu
        assert page.count("Statistics are kept for") == 1
        assert re.search(r'name="from"[^>]*min="\d{4}-\d{2}-\d{2}"', page) and 'data-min="' in page
        assert "stats-cut" not in page  # 7 days and the 7 before: inside what is kept
        assert "stats-cut" in c.get("/stats?last=80").text  # compared with the 80 days before: cut
        long = c.get("/stats?last=120").text
        assert "stats-cut" in long and "The period begins before" in long
        assert "&lt;time" not in long and re.search(r"begins before <time datetime=\"\d{4}-\d{2}-\d{2}\" data-day>", long)
    js = (Path(__file__).resolve().parents[1] / "app/web/static/js/stats.js").read_text()
    assert 'getAttribute("data-min")' in js and "prevMonth.disabled" in js and "d < earliest" in js
