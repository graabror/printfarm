"""How long history is kept (performance review 2026-12-09, L3; operator 2026-12-09: chosen in Settings).

Some tables grew without end: at 1000 printers about 50 000 job events a day. Each kind below is kept for a number
of days, set under Settings › History (the remote sign-ins under Settings › Remote access), and older rows are
deleted every night at 03:30, after the nightly backup at 03:00, in batches so the app is not held up. The jobs
themselves are always kept (history and statistics per file).

- ``job_events``: the events of jobs that have ended (an open job keeps all of its events).
- ``audit_log``: who did what, except sign-ins from outside the local network.
- ``remote_logins``: sign-ins (and refused ones) from outside the local network, shown on Settings › Remote access,
  with their sums (``RemoteSignins.prune_sums``).
- ``operations``: sends of one file to many printers, once no job refers to them any more.
- ``stock_moves``: the stock's movements; the stock levels themselves are kept.

``0`` days means kept for ever, for every kind but the remote sign-ins. The audit log and the remote sign-ins have a
fixed list of choices; a shorter period is written to the log.
"""
from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.domain.remote_signins import RemoteSignins

log = logging.getLogger(__name__)

BATCH = 5000  # rows per delete; the event loop gets a pause between batches
MAX_DAYS = 36500


@dataclass(frozen=True)
class Kind:
    key: str
    default: int
    choices: Optional[Tuple[int, ...]] = None  # a fixed list (audit log, remote sign-ins), else any number of days


KINDS: Dict[str, Kind] = {k.key: k for k in (
    Kind("job_events", 365),
    # Who did what has a fixed list with nothing under 90 days, so a stolen administrator session cannot set it to a
    # day and wipe the trail the next night (security review 2026-12-09).
    Kind("audit_log", 730, (90, 365, 730, 0)),
    Kind("operations", 365),
    Kind("stock_moves", 730),
    Kind("remote_logins", 90, (30, 90, 365, 730)),
)}
PAGE_KINDS = ("job_events", "audit_log", "operations", "stock_moves")  # on Settings › History
LOGIN_ACTIONS = ("login", "login_failed")


def setting_key(kind: str) -> str:
    return f"retention.{kind}"


class Retention:
    def __init__(self, db: Any, is_remote: Callable[[str], bool]) -> None:
        self.db = db
        self.is_remote = is_remote

    # --- the settings ------------------------------------------------------------------------
    def days(self, kind: str) -> int:
        k = KINDS[kind]
        r = self.db.one("SELECT value FROM settings WHERE key = ?", (setting_key(kind),))
        try:
            n = int(r["value"]) if r else k.default
        except (TypeError, ValueError):
            return k.default
        v = self._valid(k, n)
        return v if v is not None else k.default

    @staticmethod
    def _valid(k: Kind, n: int) -> Optional[int]:
        if k.choices is not None:
            return n if n in k.choices else None
        return n if 0 <= n <= MAX_DAYS else None

    def all(self) -> Dict[str, int]:
        return {k: self.days(k) for k in KINDS}

    @staticmethod
    def allowed(kind: str, days: int) -> bool:
        k = KINDS.get(kind)
        return k is not None and Retention._valid(k, days) is not None

    def set(self, kind: str, days: int, user: str) -> bool:
        """Save a period. False when the number is not allowed for that kind."""
        k = KINDS.get(kind)
        if k is None or self._valid(k, days) is None:
            return False
        old = self.days(kind)
        if self.shorter(days, old):
            log.warning("retention_shortened kind=%s from_days=%s to_days=%s by=%s", kind, old or "forever", days, user)
        self.db.execute("INSERT INTO settings (key, value, updated_by, updated_at) VALUES (?,?,?,?) "
                        "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_by = excluded.updated_by, "
                        "updated_at = excluded.updated_at",
                        (setting_key(kind), str(days), user, datetime.now(timezone.utc).isoformat(timespec="seconds")))
        return True

    @staticmethod
    def shorter(new: int, old: int) -> bool:
        """True when ``new`` keeps less than ``old`` (0 is for ever)."""
        return new != 0 and (old == 0 or new < old)

    # --- deleting ------------------------------------------------------------------------------
    @staticmethod
    def _cutoff(days: int, now: Optional[datetime] = None) -> str:
        return ((now or datetime.now(timezone.utc)) - timedelta(days=days)).isoformat(timespec="seconds")

    def _batches(self, kind: str, days: int, now: Optional[datetime]) -> List[Tuple[str, Tuple[Any, ...]]]:
        """The DELETE for one batch of each table this kind covers (run until it deletes nothing)."""
        c = self._cutoff(days, now)
        if kind == "operations":
            return [("DELETE FROM operations WHERE id IN (SELECT o.id FROM operations o WHERE o.created_at < ? AND NOT "
                     "EXISTS (SELECT 1 FROM jobs WHERE jobs.operation_id = o.id) LIMIT ?)", (c, BATCH))]
        if kind == "stock_moves":
            return [("DELETE FROM stock_moves WHERE id IN (SELECT id FROM stock_moves WHERE at < ? LIMIT ?)", (c, BATCH))]
        if kind == "audit_log":
            return [("DELETE FROM audit_log WHERE id IN (SELECT id FROM audit_log WHERE at < ? AND action NOT IN "
                     "('login', 'login_failed') LIMIT ?)", (c, BATCH))]
        return []

    async def _walk(self, table: str, select: str, cutoff: str, keep: Callable[[Any], bool]) -> int:
        """Delete, a batch at a time in id order, the rows ``select`` finds older than ``cutoff`` that ``keep`` does
        not keep. Each batch starts after the last row the one before looked at, so rows that are kept (the events
        of an open job, the other kind of sign-in) are read once, not again in every batch, and no more than one
        batch is in memory (code review 2026-12-09, N2). ``select`` takes (cutoff, after id, last id, limit).

        The walk stops at the newest row older than the cutoff, found first: without that bound the last batch would
        read through every newer row (305 ms at 10 million events). The reads run off the event loop (code review
        2026-12-09, L6)."""
        top = (await asyncio.to_thread(self.db.one, f"SELECT MAX(id) AS id FROM {table} WHERE at < ?", (cutoff,)))["id"]
        if top is None:
            return 0
        after, n = 0, 0
        while True:
            rows = await asyncio.to_thread(self.db.all, select, (cutoff, after, top, BATCH))
            if not rows:
                return n
            after = rows[-1]["id"]
            ids = [r["id"] for r in rows if not keep(r)]
            if ids:
                self.db.execute(f"DELETE FROM {table} WHERE id IN ({','.join('?' * len(ids))})", ids)
                n += len(ids)
            await asyncio.sleep(0)
            if len(rows) < BATCH:
                return n

    async def _job_events(self, days: int, now: Optional[datetime]) -> int:
        """The events of ended jobs; an open job keeps all of its events."""
        return await self._walk("job_events", "SELECT e.id, j.outcome FROM job_events e JOIN jobs j ON j.id = e.job_id "
                                "WHERE e.at < ? AND e.id > ? AND e.id <= ? ORDER BY e.id LIMIT ?",
                                self._cutoff(days, now), lambda r: r["outcome"] is None)

    async def _logins(self, remote: bool, days: int, now: Optional[datetime]) -> int:
        """Sign-ins older than the period, from outside (``remote``) or from the local network. Outside or not is what
        was stored at the sign-in (``audit_log.remote``, app/domain/remote_signins.py), as on Settings › Remote
        access; a row from before that column is judged by its address now."""
        def outside(r: Any) -> bool:
            if r["remote"] is not None:
                return bool(r["remote"])
            return bool(r["detail"] and self.is_remote(r["detail"]))
        return await self._walk("audit_log", "SELECT id, detail, remote FROM audit_log WHERE at < ? AND id > ? AND "
                                "id <= ? AND action IN ('login', 'login_failed') ORDER BY id LIMIT ?",
                                self._cutoff(days, now), lambda r: outside(r) != remote)

    async def prune(self, now: Optional[datetime] = None) -> Dict[str, int]:
        """Delete what is older than each kind's period. Returns the rows deleted per kind."""
        done: Dict[str, int] = {}
        for kind in KINDS:
            days = self.days(kind)
            if days == 0:
                continue  # kept for ever
            n = 0
            for sql, args in self._batches(kind, days, now):
                while True:
                    got = self.db.execute(sql, args).rowcount
                    n += max(got, 0)
                    await asyncio.sleep(0)
                    if got < BATCH:
                        break
            if kind == "job_events":
                n += await self._job_events(days, now)
            elif kind == "audit_log":
                n += await self._logins(False, days, now)
            elif kind == "remote_logins":
                n += await self._logins(True, days, now)
                signins = RemoteSignins(self.db)  # and their sums: "All" on the page is what is kept
                for day in signins.old_days(days, now):
                    signins.prune_day(day)
                    await asyncio.sleep(0)
            if n:
                done[kind] = n
        return done
