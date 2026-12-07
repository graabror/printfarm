"""Statistics (docs/features/statistics.md, operator 2026-11-30).

- One row per print in ``prints``, also prints started from the screen, Bambu Studio or Bambuddy: the app sees
  them
  in the status changes. With the job name from now on (``source = live``). The prints before that are built
  once from
  the event log, without job names (``source = log``).
- Outcome: FINISHED (finished), FAILED (the printer reported an error during the print) or CANCELLED (stopped
  without an error,
  as when the operator cancels). Success rate = finished / (finished + failed); cancelled stands apart (the
  operator chose that).
- Utilisation is calculated from the event log: the share of the time the printer is printing, is idle, has an
  error or pause, or
  is without contact. Time before the first known state does not count.
- The statistics are kept for ``stats.keep_days`` days (default 90, 7–365). The administrator can delete
  everything.
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

log = logging.getLogger(__name__)

RUNNING = {"PRINTING", "PREPARING", "PAUSED"}
ENDED = {"FINISHED", "FAILED", "STOPPED", "IDLE"}
LEFTOVER_CANCEL = "0300_400C"  # Bambu reports this after a cancel; it is not an error in itself
KEEP_KEY = "stats.keep_days"
BACKFILL_KEY = "stats.backfilled"
DEFAULT_KEEP = 90
KEEP_RANGE = (7, 365)
PERIODS = {"24h": 86400, "7d": 7 * 86400, "30d": 30 * 86400}
POLL_S = 2.0


def _iso(t: float) -> str:
    return datetime.fromtimestamp(t, timezone.utc).isoformat(timespec="seconds")


def _ts(s: Optional[str]) -> Optional[float]:
    if not s:
        return None
    try:
        d = datetime.fromisoformat(s)
    except ValueError:
        return None
    return (d if d.tzinfo else d.replace(tzinfo=timezone.utc)).timestamp()


def _real(code: str, severity: Optional[str]) -> bool:
    return (severity or "error") == "error" and not str(code).endswith(LEFTOVER_CANCEL)


def outcome_of(state: str, real_error: bool) -> str:
    if state == "FINISHED":
        return "FINISHED"
    return "FAILED" if real_error else "CANCELLED"


class PrintStats:
    def __init__(self, db: Any, manager: Any, clock: Callable[[], float] = time.time) -> None:
        self.db = db
        self.manager = manager
        self.clock = clock
        self._open: Dict[str, Dict[str, Any]] = {}
        self._seen: Set[str] = set()

    # --- innstillinger --------------------------------------------------------------------------
    def keep_days(self) -> int:
        r = self.db.one("SELECT value FROM settings WHERE key = ?", (KEEP_KEY,))
        try:
            n = int(r["value"]) if r else DEFAULT_KEEP
        except (TypeError, ValueError):
            n = DEFAULT_KEEP
        return max(KEEP_RANGE[0], min(KEEP_RANGE[1], n))

    def set_keep_days(self, days: int, user: str) -> int:
        n = max(KEEP_RANGE[0], min(KEEP_RANGE[1], int(days)))
        self._set(KEEP_KEY, str(n), user)
        self.prune()
        return n

    def _set(self, key: str, value: str, user: str) -> None:
        self.db.execute("INSERT INTO settings (key, value, updated_at, updated_by) VALUES (?,?,?,?) "
                        "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at, "
                        "updated_by = excluded.updated_by", (key, value, _iso(self.clock()), user))

    # --- registrering -----------------------------------------------------------------------------
    def observe(self) -> None:
        now = self.clock()
        for v in self.manager.views():
            pid = v["id"]
            f = v["fields"]
            if v["connection"] != "CONNECTED" or not f["state"]["known"]:
                continue  # without contact: an open print waits for the printer to come back
            state = f["state"]["value"]
            errs = (f["errors"]["value"] or []) if f["errors"]["known"] else []
            job = f["job_name"]["value"] if f.get("job_name", {}).get("known") else None
            first = pid not in self._seen
            self._seen.add(pid)
            cur = self._open.get(pid)
            if state in RUNNING:
                if cur is None:
                    started = self._last_start(pid) if first else now
                    cur = self._open[pid] = {"started": started, "job": job, "codes": set(), "real": False}
                if job and not cur["job"]:
                    cur["job"] = job
                for e in errs:
                    if _real(e["code"], e.get("severity")):  # only errors, not warnings or the leftover code
                        cur["codes"].add(e["code"])
                        cur["real"] = True
            elif state in ENDED and cur is not None:
                real = cur["real"] or any(_real(e["code"], e.get("severity")) for e in errs)
                codes = cur["codes"] | {e["code"] for e in errs if state != "IDLE" and _real(e["code"], e.get("severity"))}
                self._insert(pid, v, cur["job"] or job, cur["started"], now, outcome_of(state, real), codes, "live")
                del self._open[pid]

    def _last_start(self, pid: str) -> Optional[float]:
        """After start-up in the middle of a print: the start is where the continuous run of print states in the
        log begins (PRINTING, PREPARING, PAUSED). If the last logged state is not a print, the app has not
        seen the start, and it is unknown (not an old start from days before, 2026-12-01).
        """
        start = None
        for r in self.db.all("SELECT at, code FROM event_log WHERE printer_id = ? AND source = 'printer' AND detail LIKE ? "
                             "ORDER BY id DESC LIMIT 50", (pid, '%"log.ev.state"%')):
            if r["code"] not in RUNNING:
                break
            start = _ts(r["at"])
        return start

    def _insert(self, pid: str, view: Optional[Dict[str, Any]], job: Optional[str], started: Optional[float],
                ended: float, outcome: str, codes: Iterable[str], source: str,
                name: Optional[str] = None, model: Optional[str] = None) -> None:
        self.db.execute(
            "INSERT INTO prints (printer_id, printer_name, model, job_name, started_at, ended_at, outcome, error_codes, "
            "source) VALUES (?,?,?,?,?,?,?,?,?)",
            (pid, name or (view or {}).get("name") or pid, model or (view or {}).get("model") or "?", job,
             _iso(started) if started else None, _iso(ended), outcome, json.dumps(sorted(codes)), source))

    # --- the prints before the recording started (once) -----------------------------------------
    def backfill(self) -> int:
        if self.db.one("SELECT 1 FROM settings WHERE key = ?", (BACKFILL_KEY,)):
            return 0
        printers = {r["id"]: (r["name"], r["model"]) for r in self.db.all("SELECT id, name, model FROM printers")}
        open_: Dict[str, Dict[str, Any]] = {}
        n = 0
        rows = self.db.all("SELECT at, printer_id, code, detail, level FROM event_log WHERE source = 'printer' "
                           "AND printer_id IS NOT NULL ORDER BY id")
        for r in rows:
            pid, code, detail = r["printer_id"], r["code"] or "", r["detail"] or ""
            at = _ts(r["at"])
            if at is None:
                continue
            cur = open_.get(pid)
            if '"log.ev.state"' in detail:
                if code in RUNNING:
                    if cur is None:
                        open_[pid] = {"started": at, "codes": set(), "real": False}
                elif code in ENDED and cur is not None:
                    name, model = printers.get(pid, (pid, "?"))
                    self._insert(pid, None, None, cur["started"], at, outcome_of(code, cur["real"]), cur["codes"],
                                 "log", name=name, model=model)
                    del open_[pid]
                    n += 1
            elif '"log.ev.error_code"' in detail and cur is not None and r["level"] == "error" and _real(code, "error"):
                cur["codes"].add(code)
                cur["real"] = True
        self._set(BACKFILL_KEY, _iso(self.clock()), "system")
        return n

    # --- sletting ---------------------------------------------------------------------------------
    def prune(self) -> int:
        cutoff = _iso(self.clock() - self.keep_days() * 86400)
        return self.db.execute("DELETE FROM prints WHERE ended_at < ?", (cutoff,)).rowcount

    def purge_all(self, user: str) -> int:
        n = self.db.execute("DELETE FROM prints").rowcount
        self._set(BACKFILL_KEY, _iso(self.clock()), user)  # do not rebuild from the log after a deletion
        self._set("stats.purged_at", _iso(self.clock()), user)
        return n

    def purged_at(self) -> Optional[float]:
        r = self.db.one("SELECT value FROM settings WHERE key = 'stats.purged_at'")
        return _ts(r["value"]) if r else None

    async def run(self) -> None:
        try:
            n = await asyncio.to_thread(self.backfill)
            if n:
                log.info("Statistics: %d earlier prints added from the log", n)
            self.prune()
        except Exception:  # noqa: BLE001
            log.warning("The statistics could not be built from the log", exc_info=True)
        last_prune = time.monotonic()
        while True:
            try:
                self.observe()
                if time.monotonic() - last_prune > 86400:
                    self.prune()
                    last_prune = time.monotonic()
            except Exception:  # noqa: BLE001
                log.warning("The statistics could not be updated", exc_info=True)
            await asyncio.sleep(POLL_S)


# --- beregninger --------------------------------------------------------------------------------------
def _rate(f: int, bad: int) -> Optional[float]:
    return round(100.0 * f / (f + bad)) if f + bad else None


def utilization(db: Any, since: float, now: float, purged: Optional[float] = None) -> Dict[str, Dict[str, float]]:
    """Seconds per category and printer: print, idle, error (pause or failed) and off (without contact)."""
    start = max(since, purged or 0)
    out: Dict[str, Dict[str, float]] = defaultdict(lambda: {"print": 0.0, "idle": 0.0, "error": 0.0, "off": 0.0})
    state: Dict[str, Tuple[Optional[str], Optional[str], float]] = {}  # pid -> (conn, state, from)

    def cat(conn: Optional[str], st: Optional[str]) -> Optional[str]:
        if conn is not None and conn != "CONNECTED":
            return "off"
        if st is None:
            return None
        if st in ("PRINTING", "PREPARING"):
            return "print"
        if st in ("PAUSED", "FAILED"):
            return "error"
        return "idle"

    def close(pid: str, until: float) -> None:
        conn, st, frm = state[pid]
        c = cat(conn, st)
        if c and until > frm:
            out[pid][c] += until - frm

    # Only the period is read. What each printer was doing when the period began is its last state and its
    # last connection change before it, one indexed look-up each; before, the whole log was read on every
    # visit (measured 2026-12-07 with 800 000 events).
    read, read_one = getattr(db, "read_all", db.all), getattr(db, "read_one", db.one)
    first = _iso(start)
    seed = ("SELECT id, at, code FROM event_log WHERE printer_id = ? AND source = 'printer' AND at >= ? AND at < ? "
            "AND id > ? AND detail LIKE ? ORDER BY at DESC, id DESC LIMIT 1")
    for p in read("SELECT DISTINCT printer_id FROM event_log WHERE printer_id IS NOT NULL"):
        pid = p["printer_id"]
        st_row = read_one(seed, (pid, "", first, 0, '%"log.ev.state"%'))
        # A connection change counts only when it came after the last status, so the search stops there
        conn_row = read_one(seed, (pid, st_row["at"] if st_row else "", first, st_row["id"] if st_row else 0,
                                   '%"log.ev.connection"%'))
        if conn_row:
            state[pid] = (conn_row["code"], st_row["code"] if st_row else None, start)
        elif st_row:
            state[pid] = ("CONNECTED", st_row["code"], start)
    # The database gives the time as a number and says which kind of line it is, so the app neither parses a
    # date nor reads the text for each of what can be hundreds of thousands of lines.
    rows = read("SELECT CAST(strftime('%s', at) AS INTEGER) AS ts, printer_id, code, "
                "detail LIKE '%\"log.ev.connection\"%' AS is_conn FROM event_log WHERE source = 'printer' "
                "AND printer_id IS NOT NULL AND (detail LIKE '%\"log.ev.state\"%' OR detail LIKE '%\"log.ev.connection\"%') "
                "AND at >= ? AND at < ? ORDER BY id", (first, _iso(now)))
    for ts, pid, code, is_conn in rows:
        if ts is None:
            continue
        at = ts if ts > start else start
        cur = state.get(pid)
        if cur is not None:
            conn, st, frm = cur
            c = cat(conn, st)
            if c and at > frm:
                out[pid][c] += at - frm
        else:
            conn, st = None, None
        if is_conn:
            conn = code
        else:
            st, conn = code, "CONNECTED"
        state[pid] = (conn, st, at)
    for pid in state:
        close(pid, now)
    return dict(out)


def compute(db: Any, period: str, now: float, *, text_for: Callable[[str, Optional[str]], Optional[str]],
            purged: Optional[float] = None, printer_names: Optional[Dict[str, Tuple[str, str]]] = None) -> Dict[str, Any]:
    secs = PERIODS.get(period, PERIODS["7d"])
    since = now - secs
    # The database counts; the app does not go through the prints one by one (132 000 of them took seconds,
    # measured 2026-12-07). The order of the groups is the order of the first print in each, as before.
    read, read_one = getattr(db, "read_all", db.all), getattr(db, "read_one", db.one)
    frm = (_iso(since),)
    groups = [dict(r) for r in read(
        "SELECT printer_id, model, outcome, COUNT(*) AS n, MIN(ended_at) AS first, printer_name FROM prints "
        "WHERE ended_at >= ? GROUP BY printer_id, model, outcome ORDER BY first", frm)]
    names = dict(printer_names or {})
    for g in groups:
        names.setdefault(g["printer_id"], (g["printer_name"], g["model"]))
    by: Counter = Counter()
    for g in groups:
        by[g["outcome"]] += g["n"]
    f, bad, canc = by["FINISHED"], by["FAILED"], by["CANCELLED"]
    days = max(secs / 86400.0, 1.0)

    util = utilization(db, since, now, purged)
    printing = sum(u["print"] for u in util.values())
    known = sum(sum(u.values()) for u in util.values())

    # per modell
    models: Dict[str, Dict[str, Any]] = {}
    for pid, (name, model) in names.items():
        m = models.setdefault(model, {"model": model, "printers": set(), "F": 0, "B": 0, "C": 0, "print": 0.0, "known": 0.0})
        m["printers"].add(pid)
        u = util.get(pid)
        if u:
            m["print"] += u["print"]
            m["known"] += sum(u.values())
    for g in groups:
        m = models.setdefault(g["model"], {"model": g["model"], "printers": set(), "F": 0, "B": 0, "C": 0, "print": 0.0, "known": 0.0})
        m["printers"].add(g["printer_id"])
        m[{"FINISHED": "F", "FAILED": "B", "CANCELLED": "C"}[g["outcome"]]] += g["n"]
    model_rows = []
    for m in sorted(models.values(), key=lambda x: (-(x["F"] + x["B"] + x["C"]), x["model"])):
        hours = m["print"] / 3600.0
        model_rows.append({"model": m["model"], "printers": len(m["printers"]), "prints": m["F"] + m["B"] + m["C"],
                           "success": _rate(m["F"], m["B"]),
                           "util": round(100.0 * m["print"] / m["known"]) if m["known"] else None,
                           "fail_per_100h": round(100.0 * m["B"] / hours, 1) if hours >= 1 else None})

    # problemskrivere
    per: Dict[str, Dict[str, Any]] = {}
    for g in groups:
        p = per.setdefault(g["printer_id"], {"F": 0, "B": 0, "codes": Counter()})
        if g["outcome"] == "FINISHED":
            p["F"] += g["n"]
        elif g["outcome"] == "FAILED":
            p["B"] += g["n"]
    for r in read("SELECT printer_id, error_codes FROM prints WHERE ended_at >= ? AND outcome = 'FAILED' "
                  "AND error_codes IS NOT NULL AND error_codes != '[]' ORDER BY ended_at", frm):
        for c in json.loads(r["error_codes"] or "[]"):
            if not str(c).endswith(LEFTOVER_CANCEL):
                per[r["printer_id"]]["codes"][c] += 1
    problems = []
    for pid, p in sorted(per.items(), key=lambda kv: (-kv[1]["B"], _rate(kv[1]["F"], kv[1]["B"]) or 0)):
        if not p["B"]:
            continue
        code = p["codes"].most_common(1)[0][0] if p["codes"] else None
        problems.append({"id": pid, "name": names.get(pid, (pid, ""))[0], "failed": p["B"],
                         "success": _rate(p["F"], p["B"]), "error": (text_for(code, pid) or code) if code else None})
        if len(problems) == 8:
            break

    # error types (all error codes the printers reported in the period, not only those that stopped a print)
    errs: Dict[str, Dict[str, Any]] = {}
    for r in read("SELECT printer_id, code FROM event_log WHERE source = 'printer' AND level = 'error' AND at >= ? "
                    "AND detail LIKE '%\"log.ev.error_code\"%'", (_iso(max(since, purged or 0)),)):
        if str(r["code"]).endswith(LEFTOVER_CANCEL):
            continue
        e = errs.setdefault(r["code"], {"code": r["code"], "n": 0, "printers": set()})
        e["n"] += 1
        e["printers"].add(r["printer_id"])
    error_rows = []
    for e in sorted(errs.values(), key=lambda x: (-x["n"], x["code"]))[:10]:
        pid = next(iter(sorted(e["printers"])))
        error_rows.append({"code": e["code"], "text": text_for(e["code"], pid), "n": e["n"], "printers": len(e["printers"])})

    # utilisation per printer, lowest first is least useful; sorted by name as on the wall
    util_rows = []
    for pid, u in util.items():
        tot = sum(u.values())
        if tot <= 0:
            continue
        pct = {k: round(100.0 * v / tot, 1) for k, v in u.items()}
        util_rows.append({"id": pid, "name": names.get(pid, (pid, ""))[0], "pct": pct, "print": round(pct["print"])})
    util_rows.sort(key=lambda x: x["name"].lower())

    # per file (only prints recorded with a job name)
    from app.domain.activity import clean_name
    files: Dict[str, Dict[str, Any]] = {}
    dur = "CAST(strftime('%s', ended_at) AS INTEGER) - CAST(strftime('%s', started_at) AS INTEGER)"
    for r in read(
            "SELECT job_name, outcome, COUNT(*) AS n, MIN(ended_at) AS first, "
            f"SUM(CASE WHEN outcome = 'FINISHED' AND started_at IS NOT NULL AND {dur} > 0 THEN {dur} END) AS dur_s, "
            f"COUNT(CASE WHEN outcome = 'FINISHED' AND started_at IS NOT NULL AND {dur} > 0 THEN 1 END) AS dur_n "
            "FROM prints WHERE ended_at >= ? AND job_name IS NOT NULL AND job_name != '' "
            "GROUP BY job_name, outcome ORDER BY first", frm):
        k = clean_name(r["job_name"])
        x = files.setdefault(k, {"name": k, "F": 0, "B": 0, "C": 0, "dur_s": 0.0, "dur_n": 0})
        x[{"FINISHED": "F", "FAILED": "B", "CANCELLED": "C"}[r["outcome"]]] += r["n"]
        x["dur_s"] += r["dur_s"] or 0
        x["dur_n"] += r["dur_n"]
    file_rows = [{"name": x["name"], "prints": x["F"] + x["B"] + x["C"], "success": _rate(x["F"], x["B"]),
                  "avg_s": x["dur_s"] / x["dur_n"] if x["dur_n"] else None}
                 for x in sorted(files.values(), key=lambda x: -(x["F"] + x["B"] + x["C"]))[:15]]
    first_live = read_one("SELECT MIN(ended_at) AS t FROM prints WHERE source = 'live'")

    return {"period": period if period in PERIODS else "7d", "prints": f + bad + canc,
            "per_day": round((f + bad + canc) / days, 1), "finished": f, "failed": bad, "cancelled": canc,
            "success": _rate(f, bad), "util": round(100.0 * printing / known) if known else None,
            "models": model_rows, "problems": problems, "errors": error_rows, "utilization": util_rows,
            "files": file_rows, "files_since": first_live["t"] if first_live and first_live["t"] else None}
