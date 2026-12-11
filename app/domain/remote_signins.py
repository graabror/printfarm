"""Remote sign-ins on Settings › Remote access (feedback round 2026-12-09, item 22).

A sign-in (or a refused one) is a row in ``audit_log`` with the action ``login`` or ``login_failed`` and the
address in ``detail``. At the time of the sign-in the web layer also writes:

- ``remote``: 1 when the address was outside the local network then, 0 when it was inside. The page reads only
  ``remote = 1``.
- ``net``: the address's network, ``/16`` for IPv4 and ``/48`` for IPv6, for the proxy warning below.
- ``via``: the name of a forwarding header whose client address differs from the address the app used (see
  ``proxy_hint``). Only the header's name is kept, never its value: the value is set by whoever sends it.

Fast with years of rows (quality review 2026-12-09, M1). Triggers on the audit log keep three sums:
``remote_signin_days`` (per UTC day and user, for 7 and 30 days), ``remote_signin_users`` (per user over everything
kept, for "All"; ``prune_sums`` subtracts what the nightly deletion removes) and ``remote_signin_nets`` (successful
sign-ins per day and network, for the warning). A user's own sign-ins are read through the partial index on
(actor, at). The web layer runs it all in a thread, away from the event loop. The periods are whole UTC days: the
last 7, the last 30, and "All", which is everything kept (Settings › Remote access, "Keep remote sign-ins for").

Sign-ins written before these columns existed are sorted once, at start-up, in batches (``backfill``).

The proxy warning. Behind a CDN or a second proxy the app may see the proxy's address and not the visitor's
(feedback item 22: a test installation saw Cloudflare's edge addresses). Nothing is fetched from the internet and no
CDN's address ranges are shipped; the app warns when, in the period chosen, every successful remote sign-in either

1. came with a forwarding header naming another client than the address the app used, or
2. came from one network (/16) while several different users signed in from it. Not for a private range, the
   carriers' shared range (100.64.0.0/10) or a network in ``PRINTFARM_REMOTE_NETS``: a VPN, an office or a mobile
   carrier puts many people behind one network without any proxy (quality review 2026-12-09, L2).

Only successful sign-ins count (security review 2026-12-09): anyone can send such headers with a wrong password,
and must not be able to raise the warning, or hide it, and so steer an administrator into trusting their addresses.
The warning says "may", and never calls the addresses the proxy's.

The warning points to docs/operations/configuration.md, "Behind a CDN or a second proxy".
"""
from __future__ import annotations

import ipaddress
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Tuple, Union

log = logging.getLogger(__name__)

ACTIONS = ("login", "login_failed")
PERIODS: Dict[str, Optional[int]] = {"7": 7, "30": 30, "all": None}  # the summary's choices, in days
DEFAULT_PERIOD = "7"
USER_LINES = 100  # users shown, those with refusals first
PER_USER = 10  # sign-ins under each user line; "Show all" opens one user with up to USER_ALL
USER_ALL = 500
BATCH = 5000  # rows per read for the CSV, and per transaction for the backfill
# Headers a CDN or proxy sets to the visitor's address. Read only to compare with the address the app used.
CLIENT_HEADERS = ("cf-connecting-ip", "true-client-ip", "fastly-client-ip", "x-forwarded-for")
WARN_MIN_SIGNINS = 3  # fewer successful sign-ins than this never warn
WARN_MIN_USERS = 3  # case 2: this many different users from one /16
# Case 2 never warns for these: many people share them without a proxy (L2).
QUIET_NETS = tuple(ipaddress.ip_network(n) for n in (
    "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "100.64.0.0/10", "127.0.0.0/8", "169.254.0.0/16",
    "fc00::/7", "fe80::/10", "::1/128"))
BACKFILL_KEY = "remote_signins.backfilled"

_RAW = f"FROM audit_log WHERE remote = 1 AND action IN {ACTIONS!r}"

Net = Union[ipaddress.IPv4Network, ipaddress.IPv6Network]


def _addr(text: str) -> Optional[Union[ipaddress.IPv4Address, ipaddress.IPv6Address]]:
    """An address as a proxy may write it: ``1.2.3.4``, ``1.2.3.4:5678``, ``[2001:db8::1]:443``, ``::ffff:1.2.3.4``.
    None when it is not an address (``unknown``, a name)."""
    t = (text or "").strip().strip('"')
    if t.startswith("["):
        t = t[1:t.find("]")] if "]" in t else t[1:]
    elif t.count(":") == 1:
        t = t.split(":", 1)[0]  # IPv4 with a port
    try:
        a = ipaddress.ip_address(t)
    except ValueError:
        return None
    if isinstance(a, ipaddress.IPv6Address) and a.ipv4_mapped:
        return a.ipv4_mapped
    return a


def net_of(ip: str) -> Optional[str]:
    """The network an address belongs to: ``/16`` for IPv4 (also IPv4 in IPv6), ``/48`` for IPv6."""
    addr = _addr(ip)
    if addr is None:
        return None
    bits = 16 if addr.version == 4 else 48
    return str(ipaddress.ip_network(f"{addr}/{bits}", strict=False))


def proxy_hint(headers: Any, ip: str) -> Optional[str]:
    """The name of the first forwarding header whose client address is not ``ip``, the address the app used.

    Both are read as addresses first (quality review 2026-12-09, N1), so a port, brackets or another spelling of
    the same IPv6 address is the same client; a value that is not an address is passed over. Behind a trusted proxy
    that also trusts the CDN, the app walks back to the visitor, and the CDN's header names the same address: no
    hint. When the CDN is not trusted, the app stops at the CDN's edge, and the header names someone else. A visitor
    can send such a header themselves; only successful sign-ins count towards the warning.
    """
    used = _addr(ip)
    for name in CLIENT_HEADERS:
        first = _addr((headers.get(name) or "").split(",")[0])
        if first is not None and first != used:
            return name
    return None


def columns(ip: str, remote: bool, headers: Any) -> Dict[str, Any]:
    """What a sign-in row gets on top of the audit log's own columns (``AuthService.audit``)."""
    return {"remote": 1 if remote else 0, "net": net_of(ip) if remote else None,
            "via": proxy_hint(headers, ip) if remote else None}


def first_day(period: str, keep_days: int, now: Optional[datetime] = None) -> str:
    """The first UTC day of a period (``YYYY-MM-DD``). "All" is what is kept: ``keep_days`` days."""
    days = PERIODS.get(period, PERIODS[DEFAULT_PERIOD]) or keep_days
    return ((now or datetime.now(timezone.utc)) - timedelta(days=max(days, 1) - 1)).strftime("%Y-%m-%d")


def quiet_net(net: Optional[str], remote_nets: Sequence[Net] = ()) -> bool:
    """True for a network that many people share without a proxy (case 2 does not warn for it)."""
    try:
        n = ipaddress.ip_network(net or "", strict=False)
    except ValueError:
        return True
    return any(n.version == q.version and n.overlaps(q) for q in (*QUIET_NETS, *remote_nets))


@dataclass(frozen=True)
class Summary:
    logged_in: int
    refused: int
    users: int
    total: int
    warning: Optional[str]  # None, "header" (case 1) or "network" (case 2)
    net: Optional[str]  # the one network, for case 2


class RemoteSignins:
    def __init__(self, db: Any, keep_days: Callable[[], int] = lambda: 90,
                 remote_nets: Callable[[], Sequence[Net]] = lambda: ()) -> None:
        self.db = db
        self.keep_days = keep_days
        self.remote_nets = remote_nets

    def day(self, period: str, now: Optional[datetime] = None) -> str:
        return first_day(period, self.keep_days(), now)

    # --- from the sums per day ---------------------------------------------------------------
    @staticmethod
    def _per_user(period: str) -> Tuple[str, Tuple[Any, ...], bool]:
        """The sums per user for a period: "All" reads the running sums, the others the sums per day."""
        if period == "all":
            return "remote_signin_users", (), False
        return ("(SELECT user, SUM(ok) AS ok, SUM(refused) AS refused, SUM(ok_via) AS ok_via, MAX(last) AS last "
                "FROM remote_signin_days WHERE day >= ? GROUP BY user)"), (), True

    def summary(self, period: str, now: Optional[datetime] = None) -> Summary:
        day = self.day(period, now)
        table, _, by_day = self._per_user(period)
        r = self.db.read_one(
            "SELECT COALESCE(SUM(ok), 0) AS ok, COALESCE(SUM(refused), 0) AS refused, COUNT(*) AS users, "
            "COALESCE(SUM(ok > 0), 0) AS ok_users, COALESCE(SUM(ok_via), 0) AS ok_via "
            f"FROM {table} WHERE ok > 0 OR refused > 0", (day,) if by_day else ())
        # The warning reads only successful sign-ins: refused ones are anyone's to send (see the module's text).
        nets = self.db.read_all("SELECT net FROM remote_signin_nets WHERE day >= ? GROUP BY net LIMIT 2", (day,))
        ok = r["ok"]
        warning = None
        if ok >= WARN_MIN_SIGNINS:
            if r["ok_via"] == ok:
                warning = "header"
            elif (len(nets) == 1 and r["ok_users"] >= WARN_MIN_USERS
                  and not quiet_net(nets[0]["net"], self.remote_nets())):
                warning = "network"
        return Summary(ok, r["refused"], r["users"], ok + r["refused"], warning,
                       nets[0]["net"] if warning == "network" else None)

    def users(self, period: str, limit: int = USER_LINES, now: Optional[datetime] = None) -> List[Dict[str, Any]]:
        """One line per user (the name typed, for a refusal), those with refusals first, then the latest first. Each
        line has its last ``PER_USER`` sign-ins under ``rows``."""
        table, _, by_day = self._per_user(period)
        args = (self.day(period, now),) if by_day else ()
        lines = [dict(r) for r in self.db.read_all(
            f"SELECT user, ok, refused, last FROM {table} WHERE ok > 0 OR refused > 0 "
            "ORDER BY refused > 0 DESC, last DESC LIMIT ?", (*args, limit))]
        for ln in lines:
            ln["rows"] = self.user_rows(period, ln["user"], PER_USER, now)
            ln["more"] = ln["ok"] + ln["refused"] > len(ln["rows"])
        return lines

    # --- from the rows themselves ----------------------------------------------------------------
    def user_rows(self, period: str, user: str, limit: int = USER_ALL,
                  now: Optional[datetime] = None) -> List[Dict[str, Any]]:
        """One user's latest sign-ins, through the partial index on (actor, at)."""
        who, args = ("(actor IS NULL OR actor = '')", ()) if user == "" else ("actor = ?", (user,))
        return [dict(r) for r in self.db.read_all(
            f"SELECT COALESCE(actor, '') AS user, at, action, detail, via {_RAW} AND {who} AND at >= ? "
            "ORDER BY at DESC, id DESC LIMIT ?", (*args, self.day(period, now), limit))]

    def panel(self, period: str, user: Optional[str]) -> Dict[str, Any]:
        """Everything the panel shows, in one call (the web layer runs it in a thread)."""
        return {
            "summary": self.summary(period),
            "week": self.summary("7") if period != "7" else None,
            "users": [] if user is not None else self.users(period),
            "user_rows": self.user_rows(period, user) if user is not None else [],
        }

    def export(self, period: str) -> Iterator[Dict[str, Any]]:
        """Every sign-in in the period, newest first, read in batches (for the CSV)."""
        day = self.day(period)
        last: Optional[int] = None
        while True:
            more = " AND id < ?" if last is not None else ""
            batch = self.db.read_all(f"SELECT id, at, actor, action, detail, via {_RAW} AND at >= ?{more} "
                                     "ORDER BY id DESC LIMIT ?", (day, *(() if last is None else (last,)), BATCH))
            for r in batch:
                yield dict(r)
            if len(batch) < BATCH:
                return
            last = batch[-1]["id"]

    def old_days(self, keep_days: int, now: Optional[datetime] = None) -> List[str]:
        """The days whose sums are no longer kept, oldest first."""
        cut = first_day("all", keep_days, now)
        return [r["day"] for r in self.db.all(
            "SELECT day FROM remote_signin_days WHERE day < ? UNION SELECT day FROM remote_signin_nets WHERE day < ? "
            "ORDER BY day", (cut, cut))]

    def prune_day(self, day: str) -> None:
        """Take one day out of the running sums per user, then drop its sums per day and network. The nightly
        deletion (app/domain/retention.py) does this a day at a time, with a pause for the event loop in between:
        the first night after 1.0.16 may have two years of days to take out."""
        with self.db.transaction():
            one = "(SELECT {} FROM remote_signin_days d WHERE d.day = ? AND d.user = remote_signin_users.user)"
            self.db.execute(  # no UPDATE ... FROM: older SQLite (before 3.33) has none
                f"UPDATE remote_signin_users SET ok = ok - {one.format('ok')}, refused = refused - {one.format('refused')}, "
                f"ok_via = ok_via - {one.format('ok_via')} WHERE user IN (SELECT user FROM remote_signin_days WHERE day = ?)",
                (day, day, day, day))
            self.db.execute("DELETE FROM remote_signin_users WHERE ok <= 0 AND refused <= 0 AND user IN "
                            "(SELECT user FROM remote_signin_days WHERE day = ?)", (day,))
            self.db.execute("DELETE FROM remote_signin_days WHERE day = ?", (day,))
            self.db.execute("DELETE FROM remote_signin_nets WHERE day = ?", (day,))

    def prune_sums(self, keep_days: int, now: Optional[datetime] = None) -> int:
        """Every day no longer kept, at once (see ``prune_day``). Returns the number of days."""
        days = self.old_days(keep_days, now)
        for day in days:
            self.prune_day(day)
        return len(days)

    def backfill(self, is_remote: Callable[[str], bool]) -> int:
        """Sort sign-ins written before ``remote`` existed, once, ``BATCH`` rows to a transaction (quality review
        2026-12-09, L1). The trigger adds the remote ones to the sums per day. Returns how many rows were sorted."""
        if self.db.one("SELECT 1 FROM settings WHERE key = ?", (BACKFILL_KEY,)):
            return 0
        log.info("Sorting old sign-ins for Settings › Remote access (once)")
        t0, after, n = time.monotonic(), 0, 0
        while True:
            rows = self.db.all(f"SELECT id, detail FROM audit_log WHERE remote IS NULL AND action IN {ACTIONS!r} "
                               "AND id > ? ORDER BY id LIMIT ?", (after, BATCH))
            if not rows:
                break
            updates = []
            for r in rows:
                remote = bool(r["detail"]) and is_remote(r["detail"])
                updates.append((1 if remote else 0, net_of(r["detail"]) if remote else None, r["id"]))
            with self.db.transaction():
                self.db.executemany("UPDATE audit_log SET remote = ?, net = ? WHERE id = ?", updates)
            n += len(rows)
            after = rows[-1]["id"]
            if len(rows) < BATCH:
                break
        self.db.execute("INSERT INTO settings (key, value, updated_by, updated_at) VALUES (?,?,?,?) "
                        "ON CONFLICT(key) DO NOTHING",
                        (BACKFILL_KEY, "1", "app", datetime.now(timezone.utc).isoformat(timespec="seconds")))
        log.info("Sorted %d old sign-ins in %.1f s", n, time.monotonic() - t0)
        return n


def csv_cell(value: Any) -> str:
    """Text that a spreadsheet would run as a formula gets an apostrophe in front (CSV injection): a user name typed
    on the login page is chosen by whoever typed it."""
    if value is None:
        return ""
    v = str(value)
    return "'" + v if v[:1] in ("=", "+", "-", "@", "\t", "\r") else v


def periods() -> Sequence[str]:
    return tuple(PERIODS)
