"""Statistics, B5 (operator 2026-12-10): the page says that the figures and the graph are compared with the period
before, each figure says what it was then, and a graph sets each day (hour, week, month) beside the same place in
the period before."""
from __future__ import annotations

import re
import time
from datetime import date, datetime
from zoneinfo import ZoneInfo

from fastapi.testclient import TestClient

from app.domain import stats_period as sp
from app.domain.stats import chart_counts
from app.web.app import create_app
from tests.conftest import features_on, login
from tests.test_stats import _app, _iso

OSLO = ZoneInfo("Europe/Oslo")
NOW = datetime(2026, 12, 9, 15, 30, tzinfo=OSLO).timestamp()  # a Wednesday


def buckets(**q):
    return sp.chart_buckets(sp.parse(q, NOW, OSLO), OSLO)


def midnight(d: date) -> float:
    return datetime(d.year, d.month, d.day, tzinfo=OSLO).timestamp()


def test_this_week_has_a_bar_per_day_monday_beside_monday_and_the_days_ahead_too():
    unit, b = buckets(p="week")
    assert unit == "day" and len(b) == 7  # Monday to Sunday, also the days that have not come yet
    assert b[0][0] == "2026-12-07" and b[6][0] == "2026-12-13"
    assert b[0][1] == (midnight(date(2026, 12, 7)), midnight(date(2026, 12, 8)))
    assert b[0][2] == (midnight(date(2026, 11, 30)), midnight(date(2026, 12, 1)))  # the Monday before


def test_the_unit_follows_the_length():
    assert buckets(p="today")[0] == "hour" and len(buckets(p="today")[1]) == 24
    assert buckets(p="30d")[0] == "day" and len(buckets(p="30d")[1]) == 30
    unit, b = buckets(p="90d")
    assert unit == "week" and len(b) == 13 and b[-1][1][1] == midnight(date(2026, 12, 10))  # the last week is cut
    unit, b = buckets(p="year")
    assert unit == "month" and [x[0] for x in b][:2] == ["2026-01-01", "2026-02-01"] and len(b) == 12
    assert b[0][2] == (midnight(date(2025, 1, 1)), midnight(date(2025, 2, 1)))


def test_a_longer_month_has_no_bar_before_on_its_last_day():
    unit, b = buckets(p="lastmonth")  # November (30 days) beside October (31)
    assert unit == "day" and len(b) == 30 and all(x[2] for x in b)
    unit, b = buckets(**{"from": "2026-10-01", "to": "2026-10-31"})  # October beside September (30 days)
    assert len(b) == 31 and b[30][2] is None


def test_the_hours_of_a_day_when_the_clock_changes():
    unit, b = buckets(**{"from": "2026-10-25", "to": "2026-10-25"})  # summer time ends in Europe
    assert unit == "hour" and len(b) == 25 and b[0][0] == "2026-10-25T00:00"


def test_chart_counts_each_span_and_the_span_beside_it(services):
    db = services.auth.db
    unit, b = buckets(p="lastweek")  # Mon 30 Nov – Sun 6 Dec beside Mon 23 – Sun 29 Nov
    rows = [(b[0][1][0] + 60, "FINISHED"), (b[0][1][0] + 120, "FAILED"), (b[0][1][1] - 1, "CANCELLED"),
            (b[0][1][1] + 60, "FINISHED"),  # Tuesday
            (b[0][2][0] + 60, "FINISHED"), (b[6][2][0] + 60, "FAILED"),  # the week before: Monday and Sunday
            (b[0][1][0] - 1, "FINISHED")]  # the last second of the Sunday before: that week's Sunday
    for t, oc in rows:
        db.execute("INSERT INTO prints (printer_id, printer_name, model, job_name, started_at, ended_at, outcome, error_codes) "
                   "VALUES ('p1', '1-01', 'P1S', 'kube', ?, ?, ?, '[]')", (_iso(t - 600), _iso(t), oc))
    got = chart_counts(db, b)
    assert [g["at"] for g in got] == [x[0] for x in b]
    assert (got[0]["n"], got[0]["finished"], got[0]["failed"], got[0]["cancelled"], got[0]["before"]) == (3, 1, 1, 1, 1)
    assert (got[1]["n"], got[1]["before"]) == (1, 0)
    assert (got[6]["n"], got[6]["before"]) == (0, 2)
    assert chart_counts(db, []) == []


def test_page_says_what_is_compared_and_draws_the_graph(services):
    features_on(services.db, "stats")
    db = services.auth.db
    now = time.time()
    p = sp.parse({"p": "lastweek"}, now, OSLO)
    # This week: 3 prints, one failed. The week before: 2 finished and 1 cancelled.
    for t, oc in ((p.since + 3600, "FINISHED"), (p.since + 7200, "FINISHED"), (p.since + 90000, "FAILED"),
                  (p.prev_since + 3600, "FINISHED"), (p.prev_since + 7200, "FINISHED"), (p.prev_since + 9000, "CANCELLED")):
        db.execute("INSERT INTO prints (printer_id, printer_name, model, job_name, started_at, ended_at, outcome, error_codes) "
                   "VALUES ('p1', '1-01', 'P1S', 'kube', ?, ?, ?, '[]')", (_iso(t - 600), _iso(t), oc))
    with TestClient(create_app(*_app(services))) as c:
        login(c)
        c.cookies.set("pf_tz", "Europe%2FOslo")
        page = c.get("/stats?p=lastweek").text
        assert "the figures and the graph below are compared with the week before" in page
        assert "Week before: 3 (<span class=\"\">±0</span>)" in page  # prints: as many
        assert "Week before: 100 % (<span class=\"worse\">−33</span>)" in page  # success rate 67 % against 100 %
        assert "Week before: 1 (<span class=\"better\">−1</span>)" in page  # fewer cancelled is better
        assert "from 3" not in page  # the old "+N from M" is gone
        assert "Prints per day" in page and page.count('class="sc-col"') == 7
        assert 'class="sc-prev" data-h=' in page and 'class="sc-bad" data-h=' in page
        assert re.search(r'title="2 prints, 0 failed · Week before: 3"', page)
        assert '<div class="visually-hidden"><table aria-labelledby="statsChartH"' in page  # the numbers for a screen reader
        assert "Prints per hour" in c.get("/stats?p=today").text
        assert "Prints per month" in c.get("/stats?p=year").text


def test_the_last_24_hours_are_cut_at_whole_hours():
    """Kvalitet N1: at 15:30 the bars are 15:30–16:00 yesterday, 16:00 … 14:00, and 15:00–15:30 today, each
    labelled by the hour it lies in."""
    unit, b = buckets(p="24h")
    assert unit == "hour" and len(b) == 25
    assert b[0][0] == "2026-12-08T15:00" and b[0][1] == (NOW - 86400, datetime(2026, 12, 8, 16, tzinfo=OSLO).timestamp())
    assert b[1][0] == "2026-12-08T16:00" and b[1][1][1] - b[1][1][0] == 3600
    assert b[-1][0] == "2026-12-09T15:00" and b[-1][1] == (datetime(2026, 12, 9, 15, tzinfo=OSLO).timestamp(), NOW)
    assert all(x[2] == (x[1][0] - 86400, x[1][1] - 86400) for x in b)  # beside the same hour the day before
    assert all(x[0].endswith(":00") for x in b)
