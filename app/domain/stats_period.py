"""The period on the Statistics page (docs/features/statistics.md, design round 2026-12-09, item 14).

A period is a run of whole days in the viewer's time zone, from ``start`` to ``end`` (both included). Its kind
says how the arrows step: a day, a week (Monday to Sunday), a month or a year steps to the one before or after;
any other run of N days steps N days. A period that has not ended yet (this week) counts up to now, and is
compared with the same stretch of the period before (Monday to now on Wednesday, against Monday to the same
time on the Wednesday before), so a week that has just begun is not compared with a whole week.

The address holds the period: ``?p=today|yesterday|week|lastweek|month|lastmonth|year|<N>d``, ``?last=<N>`` (the
"Last N days" field) or ``?from=YYYY-MM-DD&to=YYYY-MM-DD``. The links from before 1.0.16 keep working:
``?p=7d`` and ``?p=30d`` are the last 7 and 30 days, and ``?p=24h`` is the last 24 hours, counted in hours.
"""
from __future__ import annotations

import calendar
import re
from dataclasses import dataclass
from datetime import date, datetime, time as dtime, timedelta, timezone, tzinfo
from typing import Dict, Mapping, Optional, Tuple

DEFAULT = "7d"  # the operator, 2026-12-09: always a whole week of data, as in most analytics tools
MAX_DAYS = 3660  # ten years; the statistics are kept for at most a year, so a longer range only shows less
EARLIEST = date(2000, 1, 1)
BUTTONS = ("today", "7d", "30d", "month")  # the buttons above the numbers, then "Custom…"
PRESETS = ("today", "yesterday", "week", "lastweek", "month", "lastmonth", "year")  # left in "Custom…"
_NDAYS = re.compile(r"^([0-9]{1,4})d$")
_TZNAME = re.compile(r"^[A-Za-z][A-Za-z0-9_+\-]*(/[A-Za-z0-9_+\-]+){0,2}$")


def zone(name: Optional[str]) -> tzinfo:
    """The viewer's time zone, sent by the browser (cookie ``pf_tz``), or else the machine's own."""
    if name and len(name) <= 64 and _TZNAME.match(name):
        try:
            from zoneinfo import ZoneInfo
            return ZoneInfo(name)
        except Exception:  # noqa: BLE001 - unknown name or no time zone data on the machine
            pass
    return datetime.now().astimezone().tzinfo or timezone.utc


def _month_end(d: date) -> date:
    return d.replace(day=calendar.monthrange(d.year, d.month)[1])


def _add_months(d: date, n: int) -> date:
    m = d.month - 1 + n
    return date(d.year + m // 12, m % 12 + 1, 1)


def _parse_date(s: Optional[str]) -> Optional[date]:
    if not s or len(s) != 10:
        return None
    try:
        return date.fromisoformat(s)
    except ValueError:
        return None


def kind_of(start: date, end: date) -> str:
    if start == end:
        return "day"
    if start.weekday() == 0 and end == start + timedelta(days=6):
        return "week"
    if start.day == 1 and end == _month_end(start):
        return "month"
    if (start.month, start.day, end.month, end.day) == (1, 1, 12, 31) and start.year == end.year:
        return "year"
    return "days"


def preset_range(key: str, today: date) -> Optional[Tuple[date, date]]:
    """The whole range of a named period (this week runs to Sunday; the page counts it up to now)."""
    monday = today - timedelta(days=today.weekday())
    if key == "today":
        return today, today
    if key == "yesterday":
        y = today - timedelta(days=1)
        return y, y
    if key == "week":
        return monday, monday + timedelta(days=6)
    if key == "lastweek":
        return monday - timedelta(days=7), monday - timedelta(days=1)
    if key == "month":
        return today.replace(day=1), _month_end(today)
    if key == "lastmonth":
        first = _add_months(today.replace(day=1), -1)
        return first, _month_end(first)
    if key == "year":
        return date(today.year, 1, 1), date(today.year, 12, 31)
    m = _NDAYS.match(key)
    if m and 1 <= int(m.group(1)) <= MAX_DAYS:
        return today - timedelta(days=int(m.group(1)) - 1), today
    return None


def _shift(start: date, end: date, kind: str, step: int) -> Tuple[date, date]:
    """The period before (step -1) or after (step 1), of the same kind or length."""
    if kind == "week":
        s = start + timedelta(days=7 * step)
        return s, s + timedelta(days=6)
    if kind == "month":
        s = _add_months(start, step)
        return s, _month_end(s)
    if kind == "year":
        return date(start.year + step, 1, 1), date(start.year + step, 12, 31)
    n = (end - start).days + 1
    return start + timedelta(days=n * step), end + timedelta(days=n * step)


@dataclass
class Period:
    kind: str                      # day, week, month, year, days, or hours (the old "24 hours" link)
    start: Optional[date]          # first day, in the viewer's time zone (None for hours)
    end: Optional[date]            # last day as shown: today at most
    since: float                   # the period counted: since <= t < until
    until: float
    prev_since: float              # the period it is compared with
    prev_until: float
    prev_start: Optional[date]
    prev_end: Optional[date]
    days: int                      # length in days, for the sentence and "per day"
    ongoing: bool                  # it includes now
    preset: Optional[str]          # the button or preset it is, if any
    query: str                     # its address, from=..&to=.. or p=..
    prev_query: Optional[str]
    next_query: Optional[str]      # None when the next period has not begun
    today: Optional[date] = None

    @property
    def length_days(self) -> float:
        return max((self.until - self.since) / 86400.0, 1.0)


def _midnight(d: date, tz: tzinfo) -> float:
    return datetime.combine(d, dtime(0), tzinfo=tz).timestamp()


def _q(start: date, end: date) -> str:
    return f"from={start.isoformat()}&to={end.isoformat()}"


def parse(params: Mapping[str, str], now: float, tz: tzinfo) -> Period:
    """The period of the address; anything it cannot read gives the default period, never an error page."""
    try:
        return _parse(params, now, tz)
    except (ValueError, OverflowError):
        return _parse({}, now, tz)


def _parse(params: Mapping[str, str], now: float, tz: tzinfo) -> Period:
    today = datetime.fromtimestamp(now, tz).date()
    p = (params.get("p") or "").strip()
    if p == "24h" and not params.get("from"):
        return Period("hours", None, None, now - 86400, now, now - 2 * 86400, now - 86400, None, None, 1, True,
                      "24h", "p=24h", None, None, today)
    rng: Optional[Tuple[date, date]] = None
    a, b = _parse_date(params.get("from")), _parse_date(params.get("to"))
    if a or b:
        a, b = a or b, b or a
        assert a is not None and b is not None
        rng = (min(a, b), max(a, b))
    elif re.fullmatch(r"[0-9]{1,9}", (params.get("last") or "").strip()):  # ASCII digits only, not "²"
        # Out of range is brought inside it, so 0 reads as 1 day and 9999 as the longest, not as the default (N1)
        rng = preset_range(f"{max(1, min(MAX_DAYS, int(params['last'].strip())))}d", today)
    elif p:
        rng = preset_range(p, today)
    if rng is None:
        rng = preset_range(DEFAULT, today)
        assert rng is not None
    start, nominal_end = rng
    if start > today:  # all of it in the future: today
        start = nominal_end = today
    start = max(EARLIEST, start)
    # No period reaches further ahead than this year's end, so the arrows never step past the last date (9999-12-31)
    nominal_end = max(start, min(nominal_end, today + timedelta(days=366)))
    if kind_of(start, nominal_end) == "days":  # a run of days only counts the days that have begun
        nominal_end = min(nominal_end, today)
    if (nominal_end - start).days >= MAX_DAYS:  # after the end is cut, so the start stays in the past
        start = nominal_end - timedelta(days=MAX_DAYS - 1)
    kind = kind_of(start, nominal_end)
    end = min(nominal_end, today)
    since = _midnight(start, tz)
    until = min(_midnight(end + timedelta(days=1), tz), now)
    ongoing = until >= now
    ps, pe = _shift(start, nominal_end, kind, -1)
    prev_since = _midnight(ps, tz)
    prev_full_until = _midnight(pe + timedelta(days=1), tz)
    if ongoing:
        # The same stretch by the local calendar: as many days in, at the same time of day, so a change to or from
        # summer time between the two periods does not move the end by an hour (review L1, 2026-12-09)
        clock = datetime.fromtimestamp(now, tz)
        same = datetime.combine(ps + (clock.date() - start), clock.time().replace(tzinfo=None), tzinfo=tz)
        prev_until = min(same.timestamp(), prev_full_until)
    else:
        prev_until = prev_full_until
    shown_prev_end = datetime.fromtimestamp(max(prev_since, prev_until - 1), tz).date()
    ns, ne = _shift(start, nominal_end, kind, 1)
    preset = None
    for key in BUTTONS + PRESETS:
        if preset_range(key, today) == (start, nominal_end):
            preset = key
            break
    if preset is None and kind == "days" and nominal_end == today:
        preset = f"{(nominal_end - start).days + 1}d"
    return Period(kind, start, end, since, until, prev_since, prev_until, ps, shown_prev_end,
                  (end - start).days + 1, ongoing, preset, _q(start, nominal_end), _q(ps, pe),
                  _q(ns, ne) if ns <= today else None, today)


def to_dict(per: Period) -> Dict[str, object]:
    """For the template and the script: the dates as ISO text."""
    return {"kind": per.kind, "start": per.start.isoformat() if per.start else None,
            "end": per.end.isoformat() if per.end else None, "days": per.days, "ongoing": per.ongoing,
            "preset": per.preset, "query": per.query, "prev_query": per.prev_query, "next_query": per.next_query,
            "prev_start": per.prev_start.isoformat() if per.prev_start else None,
            "prev_end": per.prev_end.isoformat() if per.prev_end else None,
            "today": per.today.isoformat() if per.today else None}
