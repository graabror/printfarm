"""Projects: orders with parts, counts and clearing the plate (docs/features/projects.md).

Design: docs/design/projects.md (decided with the operator 2026-12-08). Phase 1.

- A **project** is one order: parts with a target count, a priority, printers given to it (dedicated) or shared
  by all projects (the pool). It is made as a draft and works once activated.
- A **part** has one approved file per printer type (model key and nozzle), and a count of parts per plate.
- **Pull, not push.** The project is a backlog. A printer gets one ordinary send at a time, and only when the
  operator has cleared its plate (the ready flag). Everything after that is the queue as it is: the start rules,
  the material and slot checks, holds, the time limit on a waiting send.
- **Clearing the plate.** One tap on a finished printer says the plate is empty and gives the verdict:
  Accepted (counts) or Rejected. It releases the printer as Release does, and the next plate is pulled once the
  10-second undo has passed. A failed or cancelled print is Rejected by itself and needs only the clear.
- **Counting** is read from the plates, never kept as a counter: accepted plates count, plates on their way or
  waiting for a verdict count as in progress, so a part is never pulled past its target by more than one plate.
"""
from __future__ import annotations

import bisect
import json
import threading
import time
from collections import Counter

import logging
import re
import secrets
from pathlib import Path
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING, Any, Callable, Dict, Iterable, List, Optional, Set, Tuple
from urllib.parse import quote

from app.auth import now_iso
from app.domain.jobs import MARKER_RE, name_marker
from app.domain.status import PrintState, errors_list
from app.db import PerWrite
from app.features import Features
from app.domain import quality
from app.domain.archive import PROJECTS_FOLDER, PURGED
from app.i18n import Msg
from app.models import display_model, file_key

if TYPE_CHECKING:  # pragma: no cover
    from app.domain.jobs import JobService

log = logging.getLogger("printfarm.projects")

PRIORITIES = ("high", "medium", "low")
PRIO_RANK = {"high": 0, "medium": 1, "low": 2}
LIVE = ("draft", "active", "paused")  # a project that still holds its dedicated printers
UNDO_S = 10.0
UNDO_GRACE_S = 2.0  # a tap sent in the last second still counts; nothing is pulled before the grace has passed
ENDED_STATES = (PrintState.FINISHED.value, PrintState.FAILED.value, PrintState.STOPPED.value)
STARTED_STATES = (PrintState.PREPARING.value, PrintState.PRINTING.value)


def _job_key(name: Any) -> str:
    """A job name as the printer and the app both write it: the file name, without folders and extensions."""
    base = re.split(r"[\\/]", str(name or ""))[-1].lower()
    return re.sub(r"(\.gcode)?\.(3mf|gcode|bgcode)$", "", base)
ROOT_FOLDER = PROJECTS_FOLDER  # the archive's top folder for project files ("projects", shown translated)
BLOCK_AFTER = 3  # Rejected in a row on one printer for one part
MAX_NAME = 80
REUSED_CHECK = "migr.reused_file_ids_2026_12_16"  # drop_lost_files looked for file ids given out twice
MAX_NOTE = 1000
MAX_TARGET = 1_000_000
MAX_PER_PLATE = 10_000
# Jobs that never printed: the plate is void, and the copy goes back as the queue decides.
DEAD_JOB = ("CANCELLED", "REJECTED", "NOT_STARTED", "START_REJECTED", "UPLOAD_FAILED")
BUSY_STATES = (PrintState.PREPARING.value, PrintState.PRINTING.value, PrintState.PAUSED.value, PrintState.BUSY.value)
# The printer has stopped by itself or been stopped during a print (operator 2026-12-09): a plate may still be on the
# bed, so a ready flag from before goes, nothing is pulled, and clearing asks for a confirmation.
HALT_STATES = (PrintState.PAUSED.value, PrintState.ATTENTION.value, PrintState.ERROR.value)


def layer_msg(exc: "quality.LayerError") -> Msg:
    """Adjust's layer height does not fit the nozzles: say the range that does, or that none does."""
    if exc.limits is None:
        return Msg("quality.err.layer_none")
    return Msg("quality.err.layer", lo=f"{exc.limits[0]:g}", hi=f"{exc.limits[1]:g}")


def _uncertain(row: Any) -> bool:
    """A plate whose stopped print ended with a finish but no job name: maybe another print (review L6)."""
    sr = row["stop_reason"]
    return bool(sr and not (row["verdict_auto"] and row["verdict"] == "rejected") and '"project.stop.finish_unseen"' in sr)


class ProjectError(Exception):
    def __init__(self, msg: Msg) -> None:
        self.msg = msg
        super().__init__(str(msg))


class NeedsConfirm(ProjectError):
    """The printer stopped during a print (paused, attention, error), or the end of such a print was not seen:
    clearing it needs an explicit confirmation of that one question (operator 2026-12-09). ``msg`` is the question,
    ``kind`` ("stopped" or "end_unseen") what the confirmation must name."""

    def __init__(self, msg: Msg, kind: str) -> None:
        super().__init__(msg)
        self.kind = kind


class NeedsOrder(ProjectError):
    """Activating a project of a higher priority while lower ones have started: jump ahead, or let them finish."""

    def __init__(self, started: List[Dict[str, Any]]) -> None:
        super().__init__(Msg("project.err.needs_order"))
        self.started = started


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _iso(t: datetime) -> str:
    return t.isoformat(timespec="seconds")


def _parse(iso: Optional[str]) -> Optional[datetime]:
    try:
        t = datetime.fromisoformat(str(iso))
    except (TypeError, ValueError):
        return None
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _clean(value: Any, max_len: int) -> str:
    return " ".join(str(value or "").split())[:max_len]


def _int(value: Any, lo: int, hi: int, err: str) -> int:
    try:
        n = int(str(value).strip())
    except (TypeError, ValueError):
        raise ProjectError(Msg(err)) from None
    if not lo <= n <= hi:
        raise ProjectError(Msg(err))
    return n


def type_label(key: Optional[str], nozzle: Optional[float]) -> str:
    """"Bambu Lab P1S 0.4 mm": the printer type a file is for."""
    return f"{display_model(key)} {nozzle:g} mm" if nozzle else display_model(key)


@dataclass
class Plate:
    """A plate waiting to be cleared on one printer."""
    job_id: int
    part_id: int
    part: str
    project_id: int
    project: str
    parts_per_plate: int
    outcome: Optional[str]
    auto_rejected: bool
    ended_at: Optional[str]
    stop_reason: Optional[str] = None  # a Msg as JSON: the printer stopped the print (operator 2026-12-09)
    uncertain: bool = False  # finished with no job name after a stop: check the parts before Accepted (review L6)


class ProjectService:
    def __init__(self, jobs: "JobService") -> None:
        self.jobs = jobs
        self.db = jobs.db
        # Settings › Features. Read once until the next write to the database: every tile asks (performance review
        # 2026-12-09, M3).
        self._enabled = PerWrite(self.db, lambda: Features(self.db).on("projects"))
        self._cards_cache: Optional[Tuple[int, float, List[Dict[str, Any]]]] = None
        self._cards_lock = threading.Lock()
        self._local = threading.local()  # the cards are built in a worker thread; one build at a time
        self.enabled: Callable[[], bool] = self._enabled.get
        self.status: Dict[str, Msg] = {}  # ready printer → why it did not pull a plate this round
        self.tiles: Dict[str, Dict[str, Any]] = {}  # printer → what its tile shows (rebuilt every round)
        self._undo: Dict[str, Dict[str, Any]] = {}  # printer → what the last clear changed (10 s)
        # Printers cleared with a confirmation while stopped: their ready flag survives that stop, but not the next
        # stop or print. Kept in memory on purpose: after a restart a stopped printer must be cleared again.
        self._stop_ok: Set[str] = set()
        self.on_change: Callable[[str], None] = lambda pid: None  # the wall redraws the printer
        self._settings_cache: Dict[int, Dict[str, Any]] = {}  # archive file → its slicing settings (read once)

    # --- projects --------------------------------------------------------------------------------------
    def create(self, name: str, *, reference: str = "", note: str = "", priority: str = "medium",
               user: str) -> int:
        name = _clean(name, MAX_NAME)
        if not name:
            raise ProjectError(Msg("project.err.name"))
        if priority not in PRIORITIES:
            raise ProjectError(Msg("project.err.priority"))
        cur = self.db.execute("INSERT INTO projects (name, reference, note, priority, created_by, created_at) "
                              "VALUES (?,?,?,?,?,?)", (name, _clean(reference, MAX_NAME),
                                                       str(note or "").strip()[:MAX_NOTE], priority, user, now_iso()))
        pid = int(cur.lastrowid)
        self.jobs._audit(user, "project_created", str(pid), name)
        return pid

    def update(self, project_id: int, *, name: str, reference: str, note: str, priority: str, user: str) -> None:
        p = self.require(project_id)
        if p["state"] in ("done", "cancelled"):
            raise ProjectError(Msg("project.err.closed"))
        name = _clean(name, MAX_NAME)
        if not name:
            raise ProjectError(Msg("project.err.name"))
        if priority not in PRIORITIES:
            raise ProjectError(Msg("project.err.priority"))
        self.db.execute("UPDATE projects SET name = ?, reference = ?, note = ?, priority = ? WHERE id = ?",
                        (name, _clean(reference, MAX_NAME), str(note or "").strip()[:MAX_NOTE], priority, project_id))
        self.jobs._audit(user, "project_changed", str(project_id), name)
        self._rename_folder(self.require(project_id), user)

    def _memo(self, key: tuple, fn):
        """While a page of cards is built (``cards``), each project, its parts and files are read once; outside
        that build, every call reads afresh. The values are shared there, so the cards only read them."""
        m = getattr(self._local, "memo", None)
        if m is None:
            return fn()
        if key not in m:
            m[key] = fn()
        return m[key]

    def get(self, project_id: int) -> Optional[Dict[str, Any]]:
        def read() -> Optional[Dict[str, Any]]:
            r = self.db.one("SELECT * FROM projects WHERE id = ?", (project_id,))
            return dict(r) if r else None
        return self._memo(("project", project_id), read)

    def require(self, project_id: int) -> Dict[str, Any]:
        p = self.get(project_id)
        if p is None:
            raise ProjectError(Msg("project.err.not_found"))
        return p

    def list(self) -> List[Dict[str, Any]]:
        """Every project, in the order the farm works on them: active first, by priority and age."""
        rows = [dict(r) for r in self.db.all("SELECT * FROM projects ORDER BY id DESC")]
        order = {p["id"]: i for i, p in enumerate(self.ordered_active())}
        state_rank = {"active": 0, "paused": 1, "draft": 2, "done": 3, "cancelled": 4}
        rows.sort(key=lambda p: (state_rank[p["state"]], order.get(p["id"], 0),
                                 PRIO_RANK[p["priority"]] if p["state"] != "done" else 0, -p["id"]))
        counts = self.counts([pt["id"] for p in rows for pt in self.parts(p["id"])])
        for p in rows:
            parts = self.parts(p["id"])
            p["target"] = sum(pt["target"] for pt in parts)
            p["good"] = sum(min(counts[pt["id"]]["good"], pt["target"]) for pt in parts)
            p["progress"] = sum(counts[pt["id"]]["progress"] for pt in parts)
            p["parts"] = len(parts)
        return rows

    def delete_draft(self, project_id: int, user: str) -> None:
        p = self.require(project_id)
        if p["state"] != "draft" or p["activated_at"]:
            raise ProjectError(Msg("project.err.not_draft"))
        folders = [pt["folder_id"] for pt in self.parts(project_id)] + [p["folder_id"]]
        self.db.execute("DELETE FROM projects WHERE id = ?", (project_id,))
        self.jobs._audit(user, "project_deleted", str(project_id), p["name"])
        for fid in folders:  # its folders go when they are empty; files someone put there stay
            if fid is not None and self.jobs.archive.folder(fid):
                try:
                    self.jobs.archive.delete_folder(fid, user)
                except Exception:  # noqa: BLE001  not empty
                    pass

    def ordered_active(self) -> List[Dict[str, Any]]:
        """Active projects in the order plates are pulled: priority, started before not started, the oldest
        first; a project that lets started ones finish first comes after them while they are active."""
        rows = [dict(r) for r in self.db.all("SELECT * FROM projects WHERE state = 'active'")]
        rows.sort(key=lambda p: (PRIO_RANK[p["priority"]], p["started_at"] is None, p["activated_at"] or "", p["id"]))
        ids = {p["id"] for p in rows}
        waits: Dict[int, Set[int]] = {}
        for w in self.db.all("SELECT project_id, waits_for FROM project_waits"):
            if w["project_id"] in ids and w["waits_for"] in ids:
                waits.setdefault(w["project_id"], set()).add(w["waits_for"])
        out: List[Dict[str, Any]] = []
        left = list(rows)
        while left:  # each round takes the first project whose waits are all placed; a loop cannot form
            for i, p in enumerate(left):
                if waits.get(p["id"], set()) <= {x["id"] for x in out}:
                    out.append(left.pop(i))
                    break
            else:
                out.extend(left)
                break
        return out

    # --- lifecycle --------------------------------------------------------------------------------------
    def activate(self, project_id: int, user: str, order: Optional[str] = None) -> None:
        """Draft → active. ``order``: "jump" or "wait" when lower-priority projects have started."""
        p = self.require(project_id)
        if p["state"] != "draft":
            raise ProjectError(Msg("project.err.not_draft"))
        parts = self.parts(project_id)
        if not any(self.approved_files(pt["id"]) for pt in parts):
            raise ProjectError(Msg("project.err.no_approved_file"))
        started = [x for x in self.db.all("SELECT * FROM projects WHERE state = 'active' AND started_at IS NOT NULL")
                   if PRIO_RANK[x["priority"]] > PRIO_RANK[p["priority"]]]
        if started and order not in ("jump", "wait"):
            raise NeedsOrder([dict(x) for x in started])
        if started and order == "wait":
            for x in started:
                self.db.execute("INSERT OR IGNORE INTO project_waits (project_id, waits_for) VALUES (?,?)",
                                (project_id, x["id"]))
        self.db.execute("UPDATE projects SET state = 'active', activated_at = ? WHERE id = ?", (now_iso(), project_id))
        self.jobs._audit(user, "project_activated", str(project_id), order or "")

    def pause(self, project_id: int, user: str) -> None:
        p = self.require(project_id)
        if p["state"] != "active":
            raise ProjectError(Msg("project.err.not_active"))
        self.db.execute("UPDATE projects SET state = 'paused' WHERE id = ?", (project_id,))
        self._cancel_waiting(project_id, user)
        self.jobs._audit(user, "project_paused", str(project_id), None)

    def resume(self, project_id: int, user: str) -> None:
        p = self.require(project_id)
        if p["state"] != "paused":
            raise ProjectError(Msg("project.err.not_paused"))
        self.db.execute("UPDATE projects SET state = 'active' WHERE id = ?", (project_id,))
        self.jobs._audit(user, "project_resumed", str(project_id), None)

    def cancel(self, project_id: int, user: str) -> None:
        p = self.require(project_id)
        if p["state"] in ("done", "cancelled"):
            raise ProjectError(Msg("project.err.closed"))
        self.db.execute("UPDATE projects SET state = 'cancelled', cancelled_by = ?, cancelled_at = ? WHERE id = ?",
                        (user, now_iso(), project_id))
        self._cancel_waiting(project_id, user)
        self.jobs._audit(user, "project_cancelled", str(project_id), None)

    def _cancel_waiting(self, project_id: int, user: str, part_id: Optional[int] = None) -> None:
        """Sends of the project that have not started are taken back. Running plates finish and count."""
        sql = ("SELECT r.id FROM print_requests r JOIN project_files f ON f.id = r.project_file_id "
               "JOIN project_parts pt ON pt.id = f.part_id WHERE pt.project_id = ? AND r.cancelled_at IS NULL "
               "AND r.closed_at IS NULL")
        args: Tuple[Any, ...] = (project_id,)
        if part_id is not None:
            sql += " AND pt.id = ?"
            args += (part_id,)
        for r in self.db.all(sql, args):
            try:
                self.jobs.requests.cancel(r["id"], user)
            except Exception:  # noqa: BLE001  a send that already ended needs nothing
                pass

    def copy(self, project_id: int, user: str, *, source: bool = False, material: bool = False,
             slicer: bool = False) -> int:
        """A new draft with the same parts, files and allocation, for a repeat order. No counts or history. The
        ticks on Copy (operator 2026-12-08) also take each part's source file, material and slicer settings
        (its print quality, Adjust, and its process profiles). Nothing is sliced until it is asked for."""
        p = self.require(project_id)
        # A copy is a new order: its own name (" (2)" when taken, as features/projects.md says) and no reference
        # until it is given one, so the list never shows two alike (design review H4).
        taken = {r["name"].lower() for r in self.db.all("SELECT name FROM projects")}
        base, name, n = p["name"][:MAX_NAME - 6], p["name"], 1
        while name.lower() in taken:
            n += 1
            name = f"{base} ({n})"
        new = self.create(name, reference="", note=p["note"], priority=p["priority"], user=user)
        self.db.execute("UPDATE projects SET copied_from = ? WHERE id = ?", (project_id, new))
        for pt in self.parts(project_id):
            cur = self.db.execute("INSERT INTO project_parts (project_id, name, target, sort, created_at) "
                                  "VALUES (?,?,?,?,?)", (new, pt["name"], pt["target"], pt["sort"], now_iso()))
            npt = int(cur.lastrowid)
            self.db.execute("UPDATE project_parts SET source_file_id = ?, material = ?, process_profile = ?, quality = ?, "
                            "adjust = ? WHERE id = ?",
                            (pt["source_file_id"] if source else None, pt["material"] if material else None,
                             pt["process_profile"] if slicer else None, pt.get("quality") if slicer else None,
                             pt.get("adjust") if slicer else None, npt))
            if slicer:
                self.db.execute("INSERT INTO project_part_processes (part_id, printer_key, nozzle, profile) "
                                "SELECT ?, printer_key, nozzle, profile FROM project_part_processes WHERE part_id = ?",
                                (npt, pt["id"]))
            for f in self.files(pt["id"]):
                if f["state"] == "retired":
                    continue
                self.db.execute(
                    "INSERT INTO project_files (part_id, file_id, printer_key, nozzle, state, parts_per_plate, "
                    "added_by, added_at, approved_by, approved_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (npt, f["file_id"], f["printer_key"], f["nozzle"], f["state"], f["parts_per_plate"], user,
                     now_iso(), user if f["state"] == "approved" else None,
                     now_iso() if f["state"] == "approved" else None))
        # Dedicated printers stay with the original while it holds them; the pool needs no copy.
        if p["state"] not in LIVE:
            for a in self.allocations(project_id):
                self.db.execute("INSERT OR IGNORE INTO project_printers (project_id, scope, ref, added_by, added_at) "
                                "VALUES (?,?,?,?,?)", (new, a["scope"], a["ref"], user, now_iso()))
        self.jobs._audit(user, "project_copied", str(new), str(project_id))
        return new

    # --- parts ------------------------------------------------------------------------------------------
    def parts(self, project_id: int) -> List[Dict[str, Any]]:
        return self._memo(("parts", project_id), lambda: [dict(r) for r in self.db.all(
            "SELECT * FROM project_parts WHERE project_id = ? ORDER BY sort, id", (project_id,))])

    def part(self, part_id: int) -> Dict[str, Any]:
        r = self.db.one("SELECT * FROM project_parts WHERE id = ?", (part_id,))
        if r is None:
            raise ProjectError(Msg("project.err.part_not_found"))
        return dict(r)

    def add_part(self, project_id: int, name: str, target: Any, user: str) -> int:
        p = self.require(project_id)
        if p["state"] in ("done", "cancelled"):
            raise ProjectError(Msg("project.err.closed"))
        name = _clean(name, MAX_NAME)
        if not name:
            raise ProjectError(Msg("project.err.part_name"))
        n = _int(target, 1, MAX_TARGET, "project.err.target")
        top = self.db.one("SELECT COALESCE(MAX(sort), 0) AS m FROM project_parts WHERE project_id = ?", (project_id,))["m"]
        cur = self.db.execute("INSERT INTO project_parts (project_id, name, target, sort, created_at) VALUES (?,?,?,?,?)",
                              (project_id, name, n, top + 1, now_iso()))
        self.jobs._audit(user, "project_part_added", str(project_id), f"{name} × {n}")
        return int(cur.lastrowid)

    def update_part(self, part_id: int, name: str, target: Any, user: str) -> None:
        pt = self.part(part_id)
        name = _clean(name, MAX_NAME)
        if not name:
            raise ProjectError(Msg("project.err.part_name"))
        n = _int(target, 1, MAX_TARGET, "project.err.target")
        self.db.execute("UPDATE project_parts SET name = ?, target = ? WHERE id = ?", (name, n, part_id))
        self.jobs._audit(user, "project_part_changed", str(pt["project_id"]), f"{name} × {n}")
        if pt["folder_id"] is not None and self.jobs.archive.folder(pt["folder_id"]):
            self._set_folder_name(pt["folder_id"], name, user)
        self._reopen_or_finish(pt["project_id"])

    def remove_part(self, part_id: int, user: str) -> None:
        pt = self.part(part_id)
        if self.db.one("SELECT 1 FROM project_plates WHERE part_id = ?", (part_id,)):
            raise ProjectError(Msg("project.err.part_has_plates"))
        self._cancel_waiting(pt["project_id"], user, part_id)
        self.db.execute("DELETE FROM project_parts WHERE id = ?", (part_id,))
        self.jobs._audit(user, "project_part_removed", str(pt["project_id"]), pt["name"])

    def pause_part(self, part_id: int, paused: bool, user: str) -> None:
        pt = self.part(part_id)
        self.db.execute("UPDATE project_parts SET paused = ? WHERE id = ?", (1 if paused else 0, part_id))
        if paused:
            self._cancel_waiting(pt["project_id"], user, part_id)
        self.jobs._audit(user, "project_part_paused" if paused else "project_part_resumed", str(pt["project_id"]),
                         pt["name"])

    # --- files ------------------------------------------------------------------------------------------
    def files(self, part_id: int) -> List[Dict[str, Any]]:
        out = []
        for r in self.db.all("SELECT * FROM project_files WHERE part_id = ? ORDER BY printer_key, nozzle, version",
                             (part_id,)):
            f = dict(r)
            a = self.jobs.archive.get(f["file_id"]) or {}
            prof = a.get("profile") or {}
            f["name"] = a.get("original_name", "?")
            f["sha256"] = a.get("sha256", "")
            f["type"] = type_label(f["printer_key"], f["nozzle"])
            f["estimated_s"] = prof.get("estimated_s")
            grams = [x.get("used_g") for x in prof.get("filaments") or [] if x.get("used_g")]
            f["grams"] = round(sum(grams)) if grams else None
            f["materials"] = list(prof.get("materials") or [])
            out.append(f)
        return out

    def approved_files(self, part_id: int) -> List[Dict[str, Any]]:
        return self._memo(("approved", part_id),
                          lambda: [f for f in self.files(part_id) if f["state"] == "approved"])

    def add_file(self, part_id: int, file_id: int, user: str, move: bool = True) -> int:
        """A sliced file for one printer type. A source file goes in as the part's source instead (set_source).
        With ``move`` (the default) the file moves in under the part's folder; without, it stays where it is."""
        pt = self.part(part_id)
        p = self.require(pt["project_id"])
        if p["state"] in ("done", "cancelled"):
            raise ProjectError(Msg("project.err.closed"))
        f = self.jobs.archive.get(file_id)
        if f is None or f.get("deleted_at"):
            raise ProjectError(Msg("file.err.not_found"))
        prof = f.get("profile") or {}
        if prof.get("format") == "source":
            raise ProjectError(Msg("project.err.source_file"))
        key, nozzle = prof.get("printer_key"), prof.get("nozzle")
        if not key or not nozzle:
            raise ProjectError(Msg("project.err.file_no_type"))
        same = [x for x in self.files(part_id) if x["state"] != "retired" and x["printer_key"] == key
                and abs(float(x["nozzle"] or 0) - float(nozzle)) < 0.01]
        if any(x["file_id"] == file_id for x in same):
            raise ProjectError(Msg("project.err.file_already"))
        for x in same:
            if x["state"] == "awaiting":
                # Not approved yet: the new file replaces it. An approved one works until the new one is approved.
                self.db.execute("UPDATE project_files SET state = 'retired', retired_at = ? WHERE id = ?",
                                (now_iso(), x["id"]))
        version = 1 + max([x["version"] for x in self.files(part_id) if x["printer_key"] == key
                           and abs(float(x["nozzle"] or 0) - float(nozzle)) < 0.01] or [0])
        cur = self.db.execute("INSERT INTO project_files (part_id, file_id, printer_key, nozzle, state, version, "
                              "added_by, added_at) VALUES (?,?,?,?,'awaiting',?,?,?)",
                              (part_id, file_id, key, float(nozzle), version, user, now_iso()))
        folder = self.part_folder(part_id, user)
        if move and f.get("folder_id") != folder:  # the archive keeps one copy of a file: it moves in under the project
            self.jobs.archive.move(file_id, folder, user)
        objects = self.file_settings(file_id).get("objects")
        if objects:  # the file's own object count: the suggested parts per plate, confirmed by approving
            # A new version with as many objects as the one before keeps the count the operator gave that one
            # (operator 2026-12-08): a re-slice with another profile does not change the plate.
            prev = max((x for x in same if x["parts_per_plate"] and x["suggested_per_plate"] == objects),
                       key=lambda x: x["version"], default=None)
            self.db.execute("UPDATE project_files SET suggested_per_plate = ?, parts_per_plate = ? WHERE id = ?",
                            (objects, prev["parts_per_plate"] if prev else objects, int(cur.lastrowid)))
        self.jobs._audit(user, "project_file_added", str(pt["project_id"]), f"{f['original_name']} v{version}")
        return int(cur.lastrowid)

    def upload(self, part_id: int, path: Any, original_name: str, user: str) -> int:
        """A file uploaded on the project page: into the archive, in the part's folder, and added to the part."""
        self.part(part_id)
        file_id = self.jobs.archive.add(path, original_name, user, folder_id=self.part_folder(part_id, user))
        return self.add_file(part_id, file_id, user)

    # --- folders in the file archive: projects/<reference or name>/<part> ---------------------------------
    def _root_folder(self, user: str) -> int:
        a = self.jobs.archive
        for f in a.folders(None):
            if f["name"].lower() == ROOT_FOLDER:
                return int(f["id"])
        return a.create_folder(ROOT_FOLDER, None, user)

    def _free_name(self, name: str, parent_id: Optional[int], exclude: Optional[int] = None) -> str:
        """The name, or "name (2)" and so on when the folder already has one by that name."""
        base = " ".join(name.replace("/", "-").split())[:70] or "-"
        taken = {f["name"].lower() for f in self.jobs.archive.folders(parent_id) if f["id"] != exclude}
        out, n = base, 1
        while out.lower() in taken:
            n += 1
            out = f"{base} ({n})"
        return out

    @staticmethod
    def folder_name(p: Dict[str, Any]) -> str:
        return p["reference"] or p["name"]

    def project_folder(self, project_id: int, user: str) -> int:
        p = self.require(project_id)
        a = self.jobs.archive
        if p["folder_id"] is not None and a.folder(p["folder_id"]):
            return int(p["folder_id"])
        root = self._root_folder(user)
        fid = a.create_folder(self._free_name(self.folder_name(p), root), root, user)
        self.db.execute("UPDATE projects SET folder_id = ? WHERE id = ?", (fid, project_id))
        return fid

    def part_folder(self, part_id: int, user: str) -> int:
        pt = self.part(part_id)
        a = self.jobs.archive
        if pt["folder_id"] is not None and a.folder(pt["folder_id"]):
            return int(pt["folder_id"])
        parent = self.project_folder(pt["project_id"], user)
        fid = a.create_folder(self._free_name(pt["name"], parent), parent, user)
        self.db.execute("UPDATE project_parts SET folder_id = ? WHERE id = ?", (fid, part_id))
        return fid

    def _set_folder_name(self, folder_id: int, name: str, user: str) -> None:
        a = self.jobs.archive
        f = a.folder(folder_id)
        if f is None:
            return
        new = self._free_name(name, f["parent_id"], exclude=folder_id)
        if new != f["name"]:
            a.rename_folder(folder_id, new, user)

    def _rename_folder(self, p: Dict[str, Any], user: str) -> None:
        if p["folder_id"] is not None:
            self._set_folder_name(p["folder_id"], self.folder_name(p), user)

    # --- phase 2: a source file, automatic slicing and the coverage (decided 2026-12-08) -------------------
    def _slicing(self) -> Any:
        return getattr(self.jobs, "slicing", None)

    def set_material(self, part_id: int, material: str, user: str) -> None:
        from app.domain.slicing import MATERIALS  # noqa: PLC0415
        pt = self.part(part_id)
        material = str(material or "").strip().upper()
        if material not in MATERIALS:
            raise ProjectError(Msg("project.err.material"))
        self.db.execute("UPDATE project_parts SET material = ? WHERE id = ?", (material, part_id))
        self.jobs._audit(user, "project_part_material", str(pt["project_id"]), f"{pt['name']}: {material}")

    def type_processes(self, part_id: int) -> Dict[Tuple[str, float], str]:
        """The part's own profile per printer type, where one is chosen: (key, nozzle) -> profile."""
        return {(r["printer_key"], round(float(r["nozzle"]), 2)): r["profile"] for r in self.db.all(
            "SELECT * FROM project_part_processes WHERE part_id = ?", (part_id,))}

    def process_for(self, pt: Dict[str, Any], key: str, nozzle: float) -> Optional[str]:
        """The process profile a type is sliced with: its own, else the part's (carried over), else None (the
        defaults from Settings > Slicing)."""
        own = self.type_processes(pt["id"]).get((key, round(float(nozzle), 2)))
        return own or pt.get("process_profile") or None

    def slice_args(self, pt: Dict[str, Any], key: str, nozzle: float) -> Dict[str, Any]:
        """How a part is sliced for one printer type: its exact profile ("Advanced"), its print quality and its
        own numbers ("Adjust")."""
        return {"process_from": self.process_for(pt, key, nozzle), "intent": pt.get("quality") or None,
                "adjust": quality.adjust_load(pt.get("adjust"))}

    def _sliced_as(self, pt: Dict[str, Any], key: str, nozzle: float) -> Tuple[Any, ...]:
        a = self.slice_args(pt, key, nozzle)
        return a["process_from"], a["intent"], quality.adjust_json(a["adjust"])

    @staticmethod
    def _profile_name(profile: Any) -> str:
        profile = str(profile or "").strip()
        if len(profile) > 200 or any(ord(c) < 32 for c in profile):
            raise ProjectError(Msg("project.err.process"))
        return profile

    def set_process(self, part_id: int, profile: str, user: str,
                    per_type: Optional[Dict[Tuple[str, float], str]] = None) -> int:
        """The part's own process profile only (see ``set_slicer``)."""
        return self.set_slicer(part_id, user, profile=profile, per_type=per_type)

    _KEEP: Any = object()

    def set_slicer(self, part_id: int, user: str, *, intent: Any = _KEEP, adjust: Any = _KEEP,
                   profile: Any = _KEEP, per_type: Optional[Dict[Tuple[str, float], str]] = None) -> int:
        """A part's slicer settings (docs/features/projects.md, "Slicer settings"): its print quality (``intent``,
        "" = the defaults from Settings > Slicing), its own numbers (``adjust``, {} = none), its own process
        profile for all types (``profile``, "" = none) and with ``per_type`` its own profile per printer type
        ({} = none; None = leave them as they are). What is not given stays. Every type whose result changes is
        sliced again from the part's source; the new files await approval, and an approved or locked file keeps
        working until its new version is approved. Types with an uploaded sliced file keep it. Returns how many
        slice jobs were made."""
        pt = self.part(part_id)
        p = self.require(pt["project_id"])
        if p["state"] in ("done", "cancelled"):
            raise ProjectError(Msg("project.err.closed"))
        new_profile = pt.get("process_profile") or "" if profile is self._KEEP else self._profile_name(profile)
        new_intent = pt.get("quality") if intent is self._KEEP else quality.clean_intent(intent)
        if intent is not self._KEEP and intent and not new_intent:
            raise ProjectError(Msg("project.err.quality"))
        try:
            new_adjust = quality.adjust_load(pt.get("adjust")) if adjust is self._KEEP else quality.clean_adjust(adjust)
        except quality.AdjustError as exc:
            raise ProjectError(Msg("quality.err.adjust", field=str(exc))) from None
        clean = None if per_type is None else {(str(k), round(float(n), 2)): self._profile_name(v)
                                               for (k, n), v in per_type.items()}
        types = self.project_types(pt["project_id"])
        if adjust is not self._KEEP:
            try:
                quality.check_layer(new_adjust, [n for _k, n, _m, _x in types])
            except quality.LayerError as exc:
                raise ProjectError(layer_msg(exc)) from None
        before = {(k, round(n, 2)): self._sliced_as(pt, k, n) for k, n, _m, _x in types}
        old = (pt.get("process_profile") or "", pt.get("quality"), pt.get("adjust"))
        self.db.execute("UPDATE project_parts SET process_profile = ?, quality = ?, adjust = ? WHERE id = ?",
                        (new_profile or None, new_intent, quality.adjust_json(new_adjust), part_id))
        if clean is not None:
            self.db.execute("DELETE FROM project_part_processes WHERE part_id = ?", (part_id,))
            for (k, n), v in clean.items():
                if v:
                    self.db.execute("INSERT INTO project_part_processes (part_id, printer_key, nozzle, profile) "
                                    "VALUES (?,?,?,?)", (part_id, k, n, v))
        pt = self.part(part_id)
        changed = [(k, n, m) for k, n, m, _x in types if self._sliced_as(pt, k, n) != before[(k, round(n, 2))]]
        if changed or (new_profile, new_intent, quality.adjust_json(new_adjust)) != old:
            own = ", ".join(f"{type_label(k, n)}={v}" for (k, n), v in sorted((clean or {}).items()) if v)
            adj = ", ".join(f"{k}={v}" for k, v in sorted(new_adjust.items()))
            self.jobs._audit(user, "project_part_process", str(pt["project_id"]),
                             f"{pt['name']}: {new_intent or '-'}" + (f"; {adj}" if adj else "")
                             + (f"; {new_profile}" if new_profile else "") + (f"; {own}" if own else ""))
        sl = self._slicing()
        if not pt["source_file_id"] or not pt["material"] or sl is None or not sl.enabled:
            return 0  # used at the next slicing
        made = 0
        for key, nozzle, model in changed:
            cov = self._coverage_one(pt, key, nozzle)
            if cov["uploaded"] or cov["state"] == "no_source":
                continue
            try:
                jid = sl.create(pt["source_file_id"], model=model, nozzle=nozzle, material=pt["material"],
                                user=user, reuse=False, **self.slice_args(pt, key, nozzle))
            except Exception as exc:  # noqa: BLE001  SlicingError: the coverage shows the type as not sliced
                log.info("Project part %s: no slice job for %s %s (%s)", part_id, key, nozzle, exc)
                continue
            self.db.execute("INSERT OR IGNORE INTO project_slices (slice_job_id, part_id, printer_key, nozzle, "
                            "created_by, created_at) VALUES (?,?,?,?,?,?)", (jid, part_id, key, nozzle, user, now_iso()))
            made += 1
        return made

    def is_source(self, f: Dict[str, Any]) -> bool:
        """A file the app can slice: STL, 3MF, OBJ, STEP, or a Bambu .gcode.3mf that includes the model."""
        if (f.get("profile") or {}).get("format") == "source":
            return True
        sl = self._slicing()
        return bool(sl is not None and sl.has_model(f))

    def upload_source(self, part_id: int, path: Any, original_name: str, material: str, user: str) -> int:
        """A source file on a part: into the part's folder, then sliced for the project's printer types."""
        pt = self.part(part_id)
        p = self.require(pt["project_id"])
        if p["state"] in ("done", "cancelled"):
            raise ProjectError(Msg("project.err.closed"))
        sl = self._slicing()
        if sl is None or not sl.enabled:
            raise ProjectError(Msg("project.err.slicing_off"))
        self.set_material(part_id, material, user)
        fid = self.jobs.archive.add(path, original_name, user, folder_id=self.part_folder(part_id, user))
        return self.set_source(part_id, fid, user)

    def add_from_archive(self, part_id: int, file_id: int, material: str, user: str) -> int:
        """A file chosen from the archive for a part (feedback #36), sorted as a dropped file is: a source file is
        sliced for the project's printer types with the material, finished G-code is added for its printer type.
        A file at the archive's top level moves in under the part's folder, as an upload does (the archive keeps one
        copy). A file in a folder stays there: another project's part, or a folder someone sorted by hand, keeps
        it, and the part uses it where it is (Kvalitet L3, 2026-12-10)."""
        f = self.jobs.archive.get(file_id)
        if f is None or f.get("deleted_at"):
            raise ProjectError(Msg("file.err.not_found"))
        move = f.get("folder_id") is None
        if (f.get("profile") or {}).get("format") == "source":
            pt = self.part(part_id)
            p = self.require(pt["project_id"])
            if p["state"] in ("done", "cancelled"):
                raise ProjectError(Msg("project.err.closed"))
            sl = self._slicing()
            if sl is None or not sl.enabled:
                raise ProjectError(Msg("project.err.slicing_off"))
            self.set_material(part_id, material, user)
            return self.set_source(part_id, file_id, user, move=move)
        return self.add_file(part_id, file_id, user, move=move)

    def set_source(self, part_id: int, file_id: int, user: str, move: bool = True) -> int:
        f = self.jobs.archive.get(file_id)
        if f is None or f.get("deleted_at"):
            raise ProjectError(Msg("file.err.not_found"))
        if not self.is_source(f):
            raise ProjectError(Msg("project.err.not_source"))
        pt = self.part(part_id)
        folder = self.part_folder(part_id, user)
        if move and f.get("folder_id") != folder:
            self.jobs.archive.move(file_id, folder, user)
        self.db.execute("UPDATE project_parts SET source_file_id = ? WHERE id = ?", (file_id, part_id))
        self.jobs._audit(user, "project_source_added", str(pt["project_id"]), f"{pt['name']}: {f['original_name']}")
        self.slice_types(part_id, user)
        return file_id

    def project_types(self, project_id: int) -> List[Tuple[str, float, str, List[str]]]:
        """The printer types among the project's printers (reserved, and the pool): (key, nozzle, model, printers)."""
        rr = self._rack_rows()
        pids = {x for a in self.allocations(project_id) for x in self.printers_of(a, rr)}
        pids |= {x for a in self.allocations(None) for x in self.printers_of(a, rr)}
        held = self._held()
        pids = {x for x in pids if x not in held or held[x]["id"] == project_id}
        out: Dict[Tuple[str, float], Tuple[str, List[str]]] = {}
        for pid in sorted(pids):
            key, nozzle = self.printer_type(pid)
            cfg = self.jobs.manager.configs.get(pid)
            if key and nozzle and cfg is not None:
                out.setdefault((key, round(nozzle, 2)), (cfg.model, []))[1].append(cfg.name)
        return [(k, n, mdl, names) for (k, n), (mdl, names) in sorted(out.items(), key=lambda x: (x[0][0], x[0][1]))]

    def _same_type(self, a_key: Any, a_noz: Any, b_key: Any, b_noz: Any) -> bool:
        return a_key == b_key and abs(float(a_noz or 0) - float(b_noz or 0)) < 0.01

    def slice_types(self, part_id: int, user: str) -> int:
        """Slice the part's source for each project type that has no file and no slicing under way. Returns how
        many slice jobs were made. A type with an uploaded sliced file keeps it (decided)."""
        pt = self.part(part_id)
        if not pt["source_file_id"]:
            raise ProjectError(Msg("project.err.no_source"))
        if not pt["material"]:
            raise ProjectError(Msg("project.err.material"))
        sl = self._slicing()
        if sl is None or not sl.enabled:
            raise ProjectError(Msg("project.err.slicing_off"))
        made = 0
        for key, nozzle, model, _names in self.project_types(pt["project_id"]):
            cov = self._coverage_one(pt, key, nozzle)
            if cov["state"] not in ("none", "failed", "stale"):
                continue
            try:
                jid = sl.create(pt["source_file_id"], model=model, nozzle=nozzle, material=pt["material"], user=user,
                                reuse=False, **self.slice_args(pt, key, nozzle))
            except Exception as exc:  # noqa: BLE001  SlicingError: the coverage shows the type as not sliced
                log.info("Project part %s: no slice job for %s %s (%s)", part_id, key, nozzle, exc)
                continue
            self.db.execute("INSERT OR IGNORE INTO project_slices (slice_job_id, part_id, printer_key, nozzle, created_by, "
                            "created_at) VALUES (?,?,?,?,?,?)", (jid, part_id, key, nozzle, user, now_iso()))
            made += 1
        if made:
            self.jobs._audit(user, "project_sliced", str(pt["project_id"]), f"{pt['name']}: {made}")
        return made

    def _sync_slices(self) -> None:
        """A slice job of a part that is done becomes a file of the part, awaiting approval."""
        sl = self._slicing()
        if sl is None:
            return
        for r in self.db.all("SELECT ps.*, sj.result_id, sj.state AS sj_state FROM project_slices ps "
                             "JOIN slice_jobs sj ON sj.id = ps.slice_job_id WHERE sj.state = 'done' "
                             "AND sj.result_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM project_files f "
                             "WHERE f.slice_job_id = ps.slice_job_id)"):
            newer = self.db.one("SELECT 1 FROM project_slices WHERE part_id = ? AND printer_key = ? "
                                "AND ABS(nozzle - ?) < 0.01 AND slice_job_id > ?",
                                (r["part_id"], r["printer_key"], r["nozzle"], r["slice_job_id"]))
            try:
                if newer:
                    # A newer slicing was asked for (the part's slicer settings changed): this one is not used.
                    raise ProjectError(Msg("project.err.superseded"))
                pf = self.add_file(r["part_id"], r["result_id"], "slicer")
            except ProjectError as exc:
                log.info("Project part %s: sliced file %s not added (%s)", r["part_id"], r["result_id"], exc.msg)
                # Mark it so it is not tried every round: a row retired at once.
                self.db.execute("INSERT INTO project_files (part_id, file_id, printer_key, nozzle, state, version, added_by, "
                                "added_at, retired_at, slice_job_id) VALUES (?,?,?,?,'retired',0,'slicer',?,?,?)",
                                (r["part_id"], r["result_id"], r["printer_key"], r["nozzle"], now_iso(), now_iso(),
                                 r["slice_job_id"]))
                continue
            self.db.execute("UPDATE project_files SET slice_job_id = ? WHERE id = ?", (r["slice_job_id"], pf))

    def _coverage_one(self, pt: Dict[str, Any], key: str, nozzle: float,
                      files: Optional[List[Dict[str, Any]]] = None) -> Dict[str, Any]:
        files = self.files(pt["id"]) if files is None else files
        mine = [f for f in files if f["state"] != "retired" and self._same_type(f["printer_key"], f["nozzle"], key, nozzle)]
        approved = next((f for f in mine if f["state"] == "approved"), None)
        awaiting = next((f for f in mine if f["state"] == "awaiting"), None)
        job = self.db.one("SELECT sj.* FROM project_slices ps JOIN slice_jobs sj ON sj.id = ps.slice_job_id "
                          "WHERE ps.part_id = ? AND ps.printer_key = ? AND ABS(ps.nozzle - ?) < 0.01 "
                          "ORDER BY ps.slice_job_id DESC LIMIT 1", (pt["id"], key, nozzle))
        job = dict(job) if job else None
        if job and job["state"] in ("queued", "sent", "slicing"):
            state = "slicing"
        elif awaiting is not None:
            state = "awaiting"
        elif approved is not None:
            state = "approved"
        elif job and job["state"] == "failed":
            state = "failed"
        elif job and job["state"] == "done":
            state = "slicing"  # done, the file is added in the next round
        elif pt["source_file_id"]:
            state = "none"
        else:
            state = "no_source"
        # A newer source than the one the approved file was sliced from: offered again as "stale" is not used
        # in phase 2; the state stays approved until a new slice is asked for.
        return {"key": key, "nozzle": nozzle, "type": type_label(key, nozzle), "state": state, "job": job,
                "approved": approved, "awaiting": awaiting,
                "uploaded": any(f["slice_job_id"] is None for f in mine)}

    def coverage(self, part_id: int) -> List[Dict[str, Any]]:
        """Per project printer type: Slicing, Awaiting approval, Approved, Failed (with the reason), Not sliced
        or No source file."""
        pt = self.part(part_id)
        files = self.files(part_id)
        out = []
        for key, nozzle, _model, names in self.project_types(pt["project_id"]):
            c = self._coverage_one(pt, key, nozzle, files)
            # Sorted the way a person counts (3-02 before 3-10), and shown as a count that folds out (design
            # review L3: a long comma list is unreadable with hundreds of printers).
            c["printers"] = sorted(names, key=lambda n: [int(x) if x.isdigit() else x.lower()
                                                         for x in re.split(r"(\d+)", str(n))])
            if c["job"] and c["state"] == "failed":
                code = str(c["job"].get("error") or "slicer_failed")
                c["error"] = Msg(f"slice.err.{code}" if code.replace("_", "").isalnum() else "slice.err.slicer_failed")
            out.append(c)
        return out

    def reslice(self, part_id: int, key: str, nozzle: float, user: str) -> int:
        """Slice one type again (a new version, approved before use; the approved one works until then)."""
        pt = self.part(part_id)
        sl = self._slicing()
        if sl is None or not sl.enabled:
            raise ProjectError(Msg("project.err.slicing_off"))
        if not pt["source_file_id"] or not pt["material"]:
            raise ProjectError(Msg("project.err.no_source"))
        model = next((m for k, n, m, _ in self.project_types(pt["project_id"]) if self._same_type(k, n, key, nozzle)), None)
        if model is None:
            raise ProjectError(Msg("project.err.type_not_in_project"))
        try:
            jid = sl.create(pt["source_file_id"], model=model, nozzle=nozzle, material=pt["material"], user=user,
                            reuse=False, **self.slice_args(pt, key, nozzle))
        except Exception as exc:  # noqa: BLE001
            raise ProjectError(getattr(exc, "messages", [Msg("slice.err.slicer_failed")])[0]) from None
        self.db.execute("INSERT OR IGNORE INTO project_slices (slice_job_id, part_id, printer_key, nozzle, created_by, "
                        "created_at) VALUES (?,?,?,?,?,?)", (jid, part_id, key, nozzle, user, now_iso()))
        self.jobs._audit(user, "project_resliced", str(pt["project_id"]), f"{pt['name']}: {type_label(key, nozzle)}")
        return jid

    # --- the approval table --------------------------------------------------------------------------------
    def file_settings(self, file_id: int) -> Dict[str, Any]:
        from app.files.settings import empty, read_settings  # noqa: PLC0415
        if file_id not in self._settings_cache:
            a = self.jobs.archive.get(file_id)
            if a is None:
                return empty()
            try:
                st = read_settings(Path(a["stored_path"]), (a.get("profile") or {}).get("format"))
            except Exception:  # noqa: BLE001 - MemoryError too; a file that cannot be read is not read again on every view
                st = empty()
            self._settings_cache[file_id] = st
        return self._settings_cache[file_id]

    DIFF_KEYS = ("layer_height", "walls", "infill", "supports", "parts_per_plate")

    def approval_rows(self, part_id: int) -> List[Dict[str, Any]]:
        """The part's files that are not retired, with their settings, and which values differ from the rest
        (layer height, walls and infill, supports, parts per plate; decided 2026-12-08)."""
        rows = []
        for f in self.files(part_id):
            if f["state"] == "retired":
                continue
            st = self.file_settings(f["file_id"])
            sj = self.db.one("SELECT process_from, process_profile, quality, adjust_sent FROM slice_jobs WHERE id = ?",
                             (f["slice_job_id"],)) if f["slice_job_id"] else None
            moved = sj["process_from"] if sj and sj["process_from"] and sj["process_from"] != sj["process_profile"] \
                else None
            try:
                added = json.loads(sj["adjust_sent"]) if sj and sj["adjust_sent"] else {}
            except ValueError:
                added = {}
            rows.append({**f, "settings": st, "origin": "sliced" if f["slice_job_id"] else "uploaded",
                         "process_from": moved, "quality": sj["quality"] if sj else None,
                         "added": quality.summary(quality.Resolution("", None, added.get("set") or {},
                                                                     added.get("min") or {}))})
        common: Dict[str, Any] = {}
        for r in rows:
            r["diff"], r["mark"] = set(), set()
        for k in self.DIFF_KEYS:
            vals = [(r["parts_per_plate"] if k == "parts_per_plate" else r["settings"][k]) for r in rows]
            known = [v for v in vals if v is not None]
            common[k] = max(set(known), key=known.count) if known else None
            for r, v in zip(rows, vals):
                if len(rows) > 1 and v is not None and common[k] is not None and v != common[k]:
                    r["diff"].add("walls" if k == "infill" else k)
        for r in rows:
            r["alike"] = not r["diff"]
            # What the table marks, with the others' value beside it: only on a file that still awaits approval.
            # An approved file is the operator's choice, so a difference there is intended (operator 2026-12-08).
            r["mark"] = set(r["diff"]) if r["state"] == "awaiting" else set()
            r["common"] = common
        return rows

    def approve_all_alike(self, part_id: int, user: str) -> int:
        """Approve every file of the part that awaits approval, has parts per plate, and differs in nothing."""
        n = 0
        for r in self.approval_rows(part_id):
            if r["state"] == "awaiting" and r["alike"] and r["parts_per_plate"]:
                self.approve(r["id"], user)
                n += 1
        return n

    def _file(self, project_file_id: int) -> Dict[str, Any]:
        r = self.db.one("SELECT * FROM project_files WHERE id = ?", (project_file_id,))
        if r is None:
            raise ProjectError(Msg("project.err.file_not_found"))
        return dict(r)

    def set_per_plate(self, project_file_id: int, value: Any, user: str) -> None:
        f = self._file(project_file_id)
        if f["locked_at"] or f["state"] == "retired":
            raise ProjectError(Msg("project.err.file_locked"))
        n = _int(value, 1, MAX_PER_PLATE, "project.err.per_plate")
        self.db.execute("UPDATE project_files SET parts_per_plate = ? WHERE id = ?", (n, project_file_id))
        self.jobs._audit(user, "project_file_per_plate", str(project_file_id), str(n))

    def approve(self, project_file_id: int, user: str) -> None:
        f = self._file(project_file_id)
        if f["state"] != "awaiting":
            raise ProjectError(Msg("project.err.not_awaiting"))
        if not f["parts_per_plate"]:
            raise ProjectError(Msg("project.err.per_plate_missing"))
        now = now_iso()
        # An older version for the same type is retired; what was made with it still counts.
        self.db.execute("UPDATE project_files SET state = 'retired', retired_at = ? WHERE part_id = ? AND id <> ? "
                        "AND state = 'approved' AND printer_key = ? AND ABS(nozzle - ?) < 0.01",
                        (now, f["part_id"], project_file_id, f["printer_key"], f["nozzle"]))
        self.db.execute("UPDATE project_files SET state = 'approved', approved_by = ?, approved_at = ? WHERE id = ?",
                        (user, now, project_file_id))
        self.jobs._audit(user, "project_file_approved", str(project_file_id), None)

    def remove_file(self, project_file_id: int, user: str) -> None:
        f = self._file(project_file_id)
        if f["locked_at"]:
            raise ProjectError(Msg("project.err.file_locked"))
        if self.db.one("SELECT 1 FROM project_plates WHERE project_file_id = ?", (project_file_id,)) or \
                self.db.one("SELECT 1 FROM print_requests WHERE project_file_id = ?", (project_file_id,)):
            self.db.execute("UPDATE project_files SET state = 'retired', retired_at = ? WHERE id = ?",
                            (now_iso(), project_file_id))
        else:
            self.db.execute("DELETE FROM project_files WHERE id = ?", (project_file_id,))
        self.jobs._audit(user, "project_file_removed", str(project_file_id), None)

    def drop_lost_files(self) -> int:
        """At start: a project file whose archive file was emptied from the trash is retired, and such a source file is
        taken off the part.

        1.0.20 and older deleted the row of an emptied file, and the next upload could get its id and with it the
        approval. So once per database, a project file older than its archive file is retired too, and so is the copy
        of it in a project copied since. The original's row may be gone (the file, the part or the draft was removed):
        the audit log then shows the id given out twice, and every copy with it is approved again by a person.
        Once, because a clock that was set back looks the same. Not seen: a file 1.0.20 brought back from an old job
        at its start, a source file whose id was given out again, a copy whose original is gone when the audit log's
        lines are too, and what is done by going back to 1.0.20 after this."""
        gone = "(a.id IS NULL OR a.sha256 LIKE ?)"
        like = PURGED + "%"
        lost = {r["id"]: "archive file gone" for r in self.db.all(
            f"SELECT f.id FROM project_files f LEFT JOIN files a ON a.id = f.file_id WHERE f.state <> 'retired' AND {gone}",  # noqa: S608
            (like,))}
        if not self.db.one("SELECT 1 FROM settings WHERE key = ?", (REUSED_CHECK,)):
            rows = self.db.all("SELECT f.id, f.file_id, f.state, pt.project_id, p.copied_from, a.created_at > f.added_at AS newer "
                               "FROM project_files f JOIN files a ON a.id = f.file_id JOIN project_parts pt ON pt.id = f.part_id "
                               "JOIN projects p ON p.id = pt.project_id ORDER BY pt.project_id")
            reused = {(r["project_id"], r["file_id"]) for r in rows if r["newer"]}
            # A copy has a higher id than its original, so a copy of a copy is reached too
            for p in self.db.all("SELECT id, copied_from FROM projects WHERE copied_from IS NOT NULL ORDER BY id"):
                reused |= {(p["id"], fid) for pid, fid in reused if pid == p["copied_from"]}
            # An upload is logged with the file's id only when it made a new row
            twice = {r["target"] for r in self.db.all("SELECT target FROM audit_log WHERE action = 'file_added' "
                                                      "GROUP BY target HAVING COUNT(*) > 1")}
            for r in rows:
                copied = r["copied_from"] is not None and (
                    (r["copied_from"], r["file_id"]) in reused or str(r["file_id"]) in twice)
                if (r["newer"] or copied) and r["state"] != "retired":
                    lost.setdefault(r["id"], "archive file newer than the approval")
        with self.db.transaction():
            for pf, why in lost.items():
                self.db.execute("UPDATE project_files SET state = 'retired', retired_at = ? WHERE id = ?", (now_iso(), pf))
                self.jobs._audit("system", "project_file_removed", str(pf), why)
            self.db.execute("UPDATE project_parts SET source_file_id = NULL WHERE source_file_id IS NOT NULL "
                            "AND source_file_id NOT IN (SELECT id FROM files WHERE sha256 NOT LIKE ?)", (like,))
            self.db.execute("INSERT OR IGNORE INTO settings (key, value, updated_at, updated_by) VALUES (?, '1', ?, 'system')",
                            (REUSED_CHECK, now_iso()))
        return len(lost)

    def projects_using(self, file_id: int) -> List[Dict[str, Any]]:
        """The projects that are not finished and use the file, as a file to print or as the source a part is sliced
        from: the archive may not put it in the trash. None while Projects is switched off: nothing is pulled then,
        and the projects cannot be opened to let the file go."""
        if not self.enabled():
            return []
        return [dict(r) for r in self.db.all(
            "SELECT DISTINCT p.id, p.name FROM projects p JOIN project_parts pt ON pt.project_id = p.id "
            "WHERE p.state IN ('draft', 'active', 'paused') AND (pt.source_file_id = ? OR EXISTS (SELECT 1 FROM "
            "project_files f WHERE f.part_id = pt.id AND f.file_id = ? AND f.state <> 'retired')) ORDER BY p.id",
            (file_id, file_id))]

    # --- printers ---------------------------------------------------------------------------------------
    def allocations(self, project_id: Optional[int]) -> List[Dict[str, Any]]:
        return self._memo(("alloc", project_id), lambda: self._allocations(project_id))

    def _allocations(self, project_id: Optional[int]) -> List[Dict[str, Any]]:
        if project_id is None:
            rows = self.db.all("SELECT * FROM project_printers WHERE project_id IS NULL ORDER BY scope, ref")
        else:
            rows = self.db.all("SELECT * FROM project_printers WHERE project_id = ? ORDER BY scope, ref", (project_id,))
        return [dict(r) for r in rows]

    def _rack_rows(self) -> Dict[str, str]:
        """rack → row (Settings › Racks › Rows)."""
        return self._memo(("rack_rows",), lambda: {r["rack_id"]: r["row_id"] for r in self.db.all(
            "SELECT rack_id, row_id FROM rack_row_members")})

    def printers_of(self, entry: Dict[str, Any], rack_rows: Optional[Dict[str, str]] = None) -> List[str]:
        cfgs = self.jobs.manager.configs
        if entry["scope"] == "printer":
            return [entry["ref"]] if entry["ref"] in cfgs else []
        if entry["scope"] == "rack":
            return [p for p, c in cfgs.items() if c.rack_id == entry["ref"]]
        rr = self._rack_rows() if rack_rows is None else rack_rows
        return [p for p, c in cfgs.items() if c.rack_id and rr.get(c.rack_id) == entry["ref"]]

    def _held(self) -> Dict[str, Dict[str, Any]]:
        """printer → the project it is dedicated to (draft, active or paused). The first one wins."""
        rr = self._rack_rows()
        out: Dict[str, Dict[str, Any]] = {}
        for r in self.db.all("SELECT a.*, p.name, p.state FROM project_printers a JOIN projects p ON p.id = a.project_id "
                             "WHERE p.state IN ('draft', 'active', 'paused') ORDER BY p.activated_at IS NULL, "
                             "p.activated_at, p.id"):
            for pid in self.printers_of(dict(r), rr):
                out.setdefault(pid, {"id": r["project_id"], "name": r["name"], "state": r["state"]})
        return out

    def pool(self) -> Set[str]:
        rr = self._rack_rows()
        return {p for a in self.allocations(None) for p in self.printers_of(a, rr)}

    def allocate(self, project_id: Optional[int], scope: str, ref: str, user: str) -> int:
        """Give a row, rack or printer to a project (dedicated), or to the pool (``project_id`` None)."""
        if scope not in ("row", "rack", "printer"):
            raise ProjectError(Msg("project.err.scope"))
        ref = str(ref or "").strip()
        if scope == "printer" and ref not in self.jobs.manager.configs:
            raise ProjectError(Msg("job.err.printer_missing"))
        if scope == "rack" and not (self.db.one("SELECT 1 FROM racks WHERE id = ?", (ref,))
                                    or any(c.rack_id == ref for c in self.jobs.manager.configs.values())):
            raise ProjectError(Msg("project.err.rack"))
        if scope == "row" and not self.db.one("SELECT 1 FROM rack_rows WHERE id = ?", (ref,)):
            raise ProjectError(Msg("project.err.row"))
        entry = {"scope": scope, "ref": ref}
        if project_id is not None:
            p = self.require(project_id)
            if p["state"] in ("done", "cancelled"):
                raise ProjectError(Msg("project.err.closed"))
            held = self._held()
            clash = next((held[x] for x in self.printers_of(entry) if x in held and held[x]["id"] != project_id), None)
            if clash is not None:
                raise ProjectError(Msg("project.err.dedicated_elsewhere", project=clash["name"]))
        try:
            cur = self.db.execute("INSERT INTO project_printers (project_id, scope, ref, added_by, added_at) "
                                  "VALUES (?,?,?,?,?)", (project_id, scope, ref, user, now_iso()))
        except Exception:  # noqa: BLE001  the unique index: already given
            raise ProjectError(Msg("project.err.already_allocated")) from None
        self.jobs._audit(user, "project_printers_added", str(project_id or "pool"), f"{scope}:{ref}")
        return int(cur.lastrowid)

    def picker_printers(self, project_id: Optional[int]) -> List[Dict[str, Any]]:
        """Every printer as the "Choose printers" dialog shows it (operator 2026-12-08): model, nozzle, contact, the
        project it is reserved for, whether it is in the pool or chosen here, and, for a project with approved files,
        whether one of them fits its type (``file``: True, False with ``file_why``, or None when it cannot be said)."""
        m = self.jobs.manager
        held = self._held()
        pool = self.pool()
        mine = ({x for a in self.allocations(project_id) for x in self.printers_of(a)} if project_id is not None
                else pool)
        have: Set[Tuple[str, float]] = set()
        if project_id is not None:
            for pt in self.parts(project_id):
                have |= {(f["printer_key"], round(float(f["nozzle"] or 0), 2)) for f in self.approved_files(pt["id"])}
        out = []
        for pid, cfg in m.configs.items():
            snap = m.snapshot(pid)
            key, nozzle = self.printer_type(pid)
            h = held.get(pid)
            fits: Optional[bool] = None
            if have and key and nozzle:
                fits = (key, round(nozzle, 2)) in have
            out.append({"id": pid, "name": cfg.name, "rack": cfg.rack_id or "", "model": display_model(key) if key else cfg.model,
                        "nozzle": nozzle, "contact": snap.connection.value == "CONNECTED",
                        "other": h["name"] if h is not None and h["id"] != project_id else "",
                        "pool": pid in pool, "chosen": pid in mine, "file": fits,
                        "file_why": type_label(key, nozzle) if fits is False else ""})
        return out

    def choose(self, project_id: Optional[int], printer_ids: Iterable[str], layout: List[Tuple[str, Optional[str]]],
               user: str, *, rows: Iterable[str] = (), drop: Iterable[int] = ()) -> Dict[str, int]:
        """Replace the printers reserved for a project (``project_id`` None: the pool) by a choice of printers, saved
        as rows, racks and printers (review of part B, 2026-12-08):

        - a whole rack is kept as the rack, so printers added to it later come along; the rest one by one;
        - a row only when the person ticked the row itself (``rows``) and every printer in it is chosen; whole racks
          that happen to fill a row stay racks;
        - an entry that covers no printer now (an empty rack or row, a printer that is archived) is kept, unless its
          id is in ``drop`` (removed in the dialog's Chosen list);
        - nothing changes when a chosen printer is reserved for another project.
        ``layout`` is the racks in order with their row (None when rows are off). Call it inside
        ``choose_all`` to save the reservation and the pool together."""
        cfgs = self.jobs.manager.configs
        chosen = {str(p) for p in printer_ids if str(p) in cfgs}
        ticked_rows = {str(r) for r in rows}
        dropped = {int(x) for x in drop if str(x).lstrip("-").isdigit()}
        if project_id is not None:
            p = self.require(project_id)
            if p["state"] in ("done", "cancelled"):
                raise ProjectError(Msg("project.err.closed"))
        by_rack: Dict[str, List[str]] = {}
        for pid, c in cfgs.items():
            if c.rack_id:
                by_rack.setdefault(c.rack_id, []).append(pid)
        row_racks: Dict[str, List[str]] = {}
        for rack, row in layout:
            if row:
                row_racks.setdefault(row, []).append(rack)
        want: List[Tuple[str, str]] = []
        covered: Set[str] = set()
        for row, racks in row_racks.items():
            members = [x for r in racks for x in by_rack.get(r, [])]
            if row in ticked_rows and members and all(x in chosen for x in members):
                want.append(("row", row))
                covered |= set(members)
        for rack, _row in layout:
            members = by_rack.get(rack, [])
            if members and not set(members) <= covered and all(x in chosen for x in members):
                want.append(("rack", rack))
                covered |= set(members)
        want += [("printer", x) for x in sorted(chosen - covered, key=lambda x: cfgs[x].name.lower())]
        if project_id is not None:
            held = self._held()
            clash = next((held[x] for x in chosen if x in held and held[x]["id"] != project_id), None)
            if clash is not None:
                raise ProjectError(Msg("project.err.dedicated_elsewhere", project=clash["name"]))
        rr = self._rack_rows()
        removed = added = 0
        current = self.allocations(project_id)
        have = {(a["scope"], a["ref"]) for a in current}
        for a in current:
            if (a["scope"], a["ref"]) in want:
                continue
            if not self.printers_of(a, rr) and a["id"] not in dropped:
                continue  # covers no printer now: kept until removed in the dialog
            self.unallocate(a["id"], user)
            removed += 1
        for scope, ref in want:
            if (scope, ref) not in have:
                self.allocate(project_id, scope, ref, user)
                added += 1
        return {"added": added, "removed": removed, "printers": len(chosen)}

    def choose_all(self, project_id: Optional[int], reserved: Optional[Dict[str, Any]],
                   pool: Optional[Dict[str, Any]], layout: List[Tuple[str, Optional[str]]], user: str) -> Dict[str, int]:
        """The dialog's one Save: the reservation of ``project_id`` and the pool, each when given, in one
        transaction, so either both are saved or neither (review of part B, L3)."""
        out = {"added": 0, "removed": 0, "printers": 0}
        with self.db.transaction():
            for target, part in ((project_id, reserved), (None, pool)):
                if part is None or (target is None and part is reserved):
                    continue
                r = self.choose(target, part.get("printers") or [], layout, user, rows=part.get("rows") or [],
                                drop=part.get("drop") or [])
                for k in out:
                    out[k] += r[k]
        return out

    def unallocate(self, alloc_id: int, user: str) -> None:
        """A printer that is printing a plate finishes it, and the plate counts; it pulls no more."""
        r = self.db.one("SELECT * FROM project_printers WHERE id = ?", (alloc_id,))
        if r is None:
            raise ProjectError(Msg("project.err.not_found"))
        self.db.execute("DELETE FROM project_printers WHERE id = ?", (alloc_id,))
        self.jobs._audit(user, "project_printers_removed", str(r["project_id"] or "pool"), f"{r['scope']}:{r['ref']}")

    def projects_for(self, pid: str, held: Optional[Dict[str, Dict[str, Any]]] = None,
                     pool: Optional[Set[str]] = None,
                     ordered: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
        """The active projects a printer works for, in order. Dedicated to an active project: only that one.
        Otherwise, in the pool: every active project."""
        held = self._held() if held is None else held
        ordered = self.ordered_active() if ordered is None else ordered
        h = held.get(pid)
        if h is not None and h["state"] == "active":
            return [p for p in ordered if p["id"] == h["id"]]
        if pid in (self.pool() if pool is None else pool):
            return ordered
        return []

    def dedicated_to(self, pid: str) -> Optional[Dict[str, Any]]:
        """The active project the printer is dedicated to (the print dialog warns before a normal send)."""
        h = self._held().get(pid) if self.enabled() else None
        return h if h is not None and h["state"] == "active" else None

    def dedicated_active(self) -> Set[str]:
        """Printers dedicated to an active project: ordinary sends to a rack or model pass them by."""
        if not self.enabled():
            return set()
        return {pid for pid, h in self._held().items() if h["state"] == "active"}

    def printer_type(self, pid: str) -> Tuple[Optional[str], Optional[float]]:
        cfg = self.jobs.manager.configs.get(pid)
        if cfg is None:
            return None, None
        nz = self.jobs.manager.snapshot(pid).get("nozzle_diameter")
        return file_key(cfg.model), (float(nz.value) if nz.known and nz.value else None)

    @staticmethod
    def _type_fits(f: Dict[str, Any], ptype: Tuple[Optional[str], Optional[float]]) -> bool:
        key, nozzle = ptype
        return bool(key and nozzle and f["printer_key"] == key and abs(float(f["nozzle"] or 0) - nozzle) < 0.01)

    # --- counting ---------------------------------------------------------------------------------------
    def counts(self, part_ids: Iterable[int]) -> Dict[int, Dict[str, int]]:
        ids = list(dict.fromkeys(part_ids))
        out = {i: {"good": 0, "progress": 0, "adjusted": 0} for i in ids}
        if not ids:
            return out
        marks = ",".join("?" * len(ids))
        dead = ",".join("?" * len(DEAD_JOB))
        for r in self.db.all(f"SELECT part_id, SUM(parts_per_plate) AS n FROM project_plates WHERE verdict = 'accepted' "
                             f"AND part_id IN ({marks}) GROUP BY part_id", ids):
            out[r["part_id"]]["good"] += r["n"] or 0
        for r in self.db.all(f"SELECT part_id, SUM(delta) AS n FROM project_adjustments WHERE part_id IN ({marks}) "
                             f"GROUP BY part_id", ids):
            out[r["part_id"]]["good"] += r["n"] or 0
            out[r["part_id"]]["adjusted"] = r["n"] or 0
        # On its way or waiting for a verdict: counted, so the part is not pulled past its target.
        for r in self.db.all(f"SELECT pp.part_id, SUM(pp.parts_per_plate) AS n FROM project_plates pp "
                             f"JOIN jobs j ON j.id = pp.job_id WHERE pp.verdict IS NULL AND pp.cleared_at IS NULL "
                             f"AND pp.part_id IN ({marks}) AND j.state NOT IN ({dead}) "
                             f"AND COALESCE(j.outcome, '') NOT IN ('FAILED', 'CANCELLED') GROUP BY pp.part_id",
                             (*ids, *DEAD_JOB)):
            out[r["part_id"]]["progress"] += r["n"] or 0
        # A send that has no live job yet (waiting for its printer, or its copy came back).
        for r in self.db.all(f"SELECT f.part_id, SUM(f.parts_per_plate) AS n FROM print_requests r "
                             f"JOIN project_files f ON f.id = r.project_file_id WHERE r.project_file_id IS NOT NULL "
                             f"AND r.cancelled_at IS NULL AND r.closed_at IS NULL AND f.part_id IN ({marks}) "
                             f"AND NOT EXISTS (SELECT 1 FROM jobs j WHERE j.request_id = r.id AND j.state NOT IN ({dead})) "
                             f"GROUP BY f.part_id", (*ids, *DEAD_JOB)):
            out[r["part_id"]]["progress"] += r["n"] or 0
        for i in ids:
            out[i]["good"] = max(0, out[i]["good"])
        return out

    def progress(self, project_id: int) -> List[Dict[str, Any]]:
        """Per part: target, done, in progress, left, and the share done (the bar)."""
        parts = self.parts(project_id)
        c = self.counts([pt["id"] for pt in parts])
        out = []
        for pt in parts:
            x = c[pt["id"]]
            left = max(0, pt["target"] - x["good"] - x["progress"])
            out.append({**pt, "good": x["good"], "progress": x["progress"], "left": left, "adjusted": x["adjusted"],
                        "pct_good": min(100, round(100 * x["good"] / pt["target"])),
                        "pct_progress": min(100 - min(100, round(100 * x["good"] / pt["target"])),
                                            round(100 * x["progress"] / pt["target"]))})
        return out

    def adjust(self, part_id: int, delta: Any, reason: str, user: str) -> None:
        pt = self.part(part_id)
        n = _int(delta, -MAX_TARGET, MAX_TARGET, "project.err.adjust")
        if n == 0:
            raise ProjectError(Msg("project.err.adjust"))
        reason = _clean(reason, 200)
        if not reason:
            raise ProjectError(Msg("project.err.adjust_reason"))
        self.db.execute("INSERT INTO project_adjustments (part_id, delta, reason, by, at) VALUES (?,?,?,?,?)",
                        (part_id, n, reason, user, now_iso()))
        self.jobs._audit(user, "project_count_adjusted", str(pt["project_id"]), f"{pt['name']} {n:+d}: {reason}")
        self._reopen_or_finish(pt["project_id"])

    def adjustments(self, project_id: int) -> List[Dict[str, Any]]:
        return [dict(r) for r in self.db.all(
            "SELECT a.*, pt.name AS part FROM project_adjustments a JOIN project_parts pt ON pt.id = a.part_id "
            "WHERE pt.project_id = ? ORDER BY a.id DESC", (project_id,))]

    def _reopen_or_finish(self, project_id: int) -> None:
        p = self.get(project_id)
        if p is None:
            return
        rows = self.progress(project_id)
        complete = bool(rows) and all(r["good"] >= r["target"] and r["progress"] == 0 for r in rows)
        if p["state"] == "active" and complete:
            self.db.execute("UPDATE projects SET state = 'done', finished_at = ? WHERE id = ? AND state = 'active'",
                            (now_iso(), project_id))
            self.jobs._audit("system", "project_done", str(project_id), p["name"])
            self.jobs.activity.add("activity.project_done", Msg("activity.project_done", name=p["name"]))
        elif p["state"] == "done" and not complete:
            # A correction left a part short: the project works again.
            self.db.execute("UPDATE projects SET state = 'active', finished_at = NULL WHERE id = ?", (project_id,))
            self.jobs._audit("system", "project_reopened", str(project_id), p["name"])

    # --- plates -----------------------------------------------------------------------------------------
    def on_dispatch(self, r: Dict[str, Any], pid: str, job_id: int) -> None:
        """The queue made a job from a project's send: that job is a plate."""
        f = self.db.one("SELECT f.*, pt.project_id FROM project_files f JOIN project_parts pt ON pt.id = f.part_id "
                        "WHERE f.id = ?", (r["project_file_id"],))
        if f is None:
            return
        a = self.jobs.archive.get(f["file_id"]) or {}
        cfg = self.jobs.manager.configs.get(pid)
        self.db.execute("INSERT OR IGNORE INTO project_plates (job_id, part_id, project_file_id, printer_id, "
                        "printer_name, file_name, sha256, parts_per_plate, sent_at) VALUES (?,?,?,?,?,?,?,?,?)",
                        (job_id, f["part_id"], f["id"], pid, cfg.name if cfg else pid,
                         str(a.get("original_name", "?"))[:200], str(a.get("sha256", "")), f["parts_per_plate"] or 1,
                         now_iso()))
        self.db.execute("UPDATE projects SET started_at = ? WHERE id = ? AND started_at IS NULL",
                        (now_iso(), f["project_id"]))

    def waiting_plate(self, pid: str) -> Optional[Plate]:
        """The plate on the printer that waits to be cleared: its print has ended and nobody has cleared it."""
        r = self.db.one("SELECT pp.*, j.outcome, j.ended_at AS job_ended, pt.name AS part, pt.project_id, "
                        "p.name AS project FROM project_plates pp JOIN jobs j ON j.id = pp.job_id "
                        "JOIN project_parts pt ON pt.id = pp.part_id JOIN projects p ON p.id = pt.project_id "
                        "WHERE pp.printer_id = ? AND pp.cleared_at IS NULL AND j.outcome IS NOT NULL "
                        "ORDER BY pp.job_id DESC LIMIT 1", (pid,))
        if r is None:
            return None
        return Plate(r["job_id"], r["part_id"], r["part"], r["project_id"], r["project"], r["parts_per_plate"],
                     r["outcome"], bool(r["verdict_auto"] and r["verdict"] == "rejected"), r["ended_at"] or r["job_ended"],
                     # Only a stop that ended the print is shown; one that was resumed and finished is judged as usual.
                     r["stop_reason"] if r["verdict_auto"] and r["verdict"] == "rejected" else None,
                     _uncertain(r))

    def halted(self, pid: str) -> Optional[Msg]:
        """Why the printer is stopped now (paused, attention or error), or None. The printer's own message first,
        then its code, then the state."""
        if pid not in self.jobs.manager.configs:
            return None
        snap = self.jobs.manager.snapshot(pid)
        st = snap.get("state")
        sv = getattr(st.value, "value", st.value) if st.known else None
        if sv not in HALT_STATES:
            return None
        errs = errors_list(snap.get("errors"))
        text = next((e.message for e in errs if e.message), "")
        if text:
            return Msg("project.stop.text", text=text)
        if errs:
            return Msg("project.stop.code", code=errs[0].code)
        return Msg(f"state.{sv}")

    def _held_plate(self, pid: str) -> Optional[Dict[str, Any]]:
        """A plate cleared with a confirmation during a stop whose job has not ended: the pull waits for that end."""
        r = self.db.one("SELECT pp.*, pt.name AS part, pt.project_id FROM project_plates pp JOIN jobs j ON j.id = pp.job_id "
                        "JOIN project_parts pt ON pt.id = pp.part_id WHERE pp.printer_id = ? AND pp.stopped_at IS NOT NULL "
                        "AND pp.cleared_at IS NOT NULL AND pp.cleared_by <> 'system' AND pp.verdict_auto = 1 "
                        "AND j.outcome IS NULL AND j.state = 'START_OBSERVED' ORDER BY pp.job_id DESC LIMIT 1", (pid,))
        return dict(r) if r else None

    def end_unseen(self, pid: str) -> Optional[Dict[str, Any]]:
        """The way out of that wait (review L4, 2026-12-09): the printer is back, neither printing nor stopped, but
        the held plate's job never ended (an idle printer that still shows the job's name). The person confirms the
        print is over and the plate empty; until then nothing is pulled."""
        plate = self._held_plate(pid)
        if plate is None or self.halted(pid) is not None:
            return None
        snap = self.jobs.manager.snapshot(pid)
        st = snap.get("state")
        if snap.connection.value != "CONNECTED" or not st.known:
            return None
        sv = getattr(st.value, "value", st.value)
        if sv in STARTED_STATES + (PrintState.BUSY.value,):
            return None
        if sv == PrintState.FINISHED.value and not self.db.one(
                "SELECT 1 FROM jobs WHERE printer_id = ? AND id > ? AND state = 'START_OBSERVED'", (pid, plate["job_id"])):
            return None  # a resume that finished; _sync makes it a plate to judge (review L5)
        return plate  # FINISHED after a newer job too: nothing ends the held job by itself (review N7)

    def stopped_plate(self, pid: str) -> Optional[Dict[str, Any]]:
        """The plate whose print is still running on the printer (started, not ended, not cleared)."""
        r = self.db.one("SELECT pp.*, pt.name AS part, pt.project_id FROM project_plates pp JOIN jobs j ON j.id = pp.job_id "
                        "JOIN project_parts pt ON pt.id = pp.part_id WHERE pp.printer_id = ? AND pp.cleared_at IS NULL "
                        "AND j.outcome IS NULL AND j.state = 'START_OBSERVED' ORDER BY pp.job_id DESC LIMIT 1", (pid,))
        return dict(r) if r else None

    def waiting_to_be_cleared(self) -> List[Dict[str, Any]]:
        """Every printer with a plate to clear, the oldest first (Attention › Waiting to be cleared)."""
        cfgs = self.jobs.manager.configs
        rows = self.db.all("SELECT pp.*, j.outcome, j.ended_at AS job_ended, pt.name AS part, p.name AS project, "
                           "pt.project_id "
                           "FROM project_plates pp JOIN jobs j ON j.id = pp.job_id JOIN project_parts pt ON pt.id = pp.part_id "
                           "JOIN projects p ON p.id = pt.project_id WHERE pp.cleared_at IS NULL AND j.outcome IS NOT NULL "
                           "ORDER BY COALESCE(pp.ended_at, j.ended_at), pp.job_id")
        seen: Set[str] = set()
        out = []
        for r in rows:
            if r["printer_id"] in seen or r["printer_id"] not in cfgs:
                continue
            seen.add(r["printer_id"])
            cfg = cfgs[r["printer_id"]]
            out.append({"printer_id": r["printer_id"], "printer": cfg.name, "rack": cfg.rack_id, "job_id": r["job_id"],
                        "part": r["part"], "project": r["project"], "project_id": r["project_id"], "parts_per_plate": r["parts_per_plate"],
                        "ended_at": r["ended_at"] or r["job_ended"],
                        "stop_reason": r["stop_reason"] if r["verdict_auto"] and r["verdict"] == "rejected" else None,
                        "uncertain": _uncertain(r),
                        "auto_rejected": bool(r["verdict_auto"] and r["verdict"] == "rejected")})
        return out

    def plate_of_job(self, job_id: int) -> Optional[Dict[str, Any]]:
        r = self.db.one("SELECT pp.*, pt.name AS part, pt.project_id, p.name AS project FROM project_plates pp "
                        "JOIN project_parts pt ON pt.id = pp.part_id JOIN projects p ON p.id = pt.project_id "
                        "WHERE pp.job_id = ?", (job_id,))
        return dict(r) if r else None

    PLATE_FILTERS = ("accepted", "rejected", "no_verdict", "open")

    def plates(self, project_id: int, limit: int = 50, *, part: Optional[int] = None, printer: Optional[str] = None,
               verdict: Optional[str] = None) -> List[Dict[str, Any]]:
        """The plate log, newest first, with optional filters (phase 3)."""
        sql = ("SELECT pp.*, pt.name AS part FROM project_plates pp JOIN project_parts pt ON pt.id = pp.part_id "
               "WHERE pt.project_id = ?")
        args: List[Any] = [project_id]
        if part:
            sql += " AND pp.part_id = ?"
            args.append(part)
        if printer:
            sql += " AND pp.printer_id = ?"
            args.append(printer)
        if verdict in ("accepted", "rejected"):
            sql += " AND pp.verdict = ?"
            args.append(verdict)
        elif verdict == "no_verdict":
            sql += " AND pp.verdict IS NULL AND pp.cleared_at IS NOT NULL"
        elif verdict == "open":
            sql += " AND pp.cleared_at IS NULL"
        sql += " ORDER BY pp.job_id DESC LIMIT ?"
        args.append(limit)
        return [dict(r) for r in self.db.all(sql, args)]

    def can_ready(self, pid: str) -> bool:
        """"Ready for projects": an idle printer that works for an active project, with no plate to judge."""
        if pid not in self.jobs.manager.configs or not self.projects_for(pid):
            return False
        if self.waiting_plate(pid) is not None or self.stopped_plate(pid) is not None:
            return False  # a plate on the printer: it is cleared (Accepted, Rejected, Cleared), not made ready
        if self.db.one("SELECT 1 FROM printer_ready WHERE printer_id = ?", (pid,)):
            return False
        st = self.jobs.manager.snapshot(pid).get("state")
        return bool(st.known and getattr(st.value, "value", st.value) not in BUSY_STATES)

    def _ended_job(self, pid: str) -> Optional[str]:
        """The ended job on the printer now: its name as ``_job_key`` writes it, "" when the printer shows no ended
        job, None when it does not say (no contact, or no job name)."""
        snap = self.jobs.manager.snapshot(pid)
        st, name = snap.get("state"), snap.get("job_name")
        if st is None or not st.known:
            return None
        if getattr(st.value, "value", st.value) not in ENDED_STATES:
            return ""
        if name is None or not name.known or not name.value:
            return None
        return _job_key(name.value)

    def clear(self, pid: str, verdict: Optional[str], user: str, *, confirm: Optional[str] = None) -> Dict[str, Any]:
        """Clear the plate on the printer: the verdict (Accepted / Rejected), the release, and the ready flag.

        ``verdict`` None: "Ready for projects" (a printer with no plate to judge). Returns what was done:
        {"printer", "verdict": accepted|rejected|None, "auto": bool, "parts": n}.

        A printer that is stopped (paused, attention, error; operator 2026-12-09) is cleared only with ``confirm``
        set to the question that was asked ("stopped" or "end_unseen"); otherwise NeedsConfirm is raised and nothing
        changes, so a confirmation given to one question never answers the other (review N5). A confirmed clear makes a plate still running on it
        Rejected by itself (it can be corrected on the job page), and its ready flag survives this stop only.
        """
        if not self.enabled():
            raise ProjectError(Msg("project.err.off"))
        if verdict not in ("accepted", "rejected", None):
            raise ProjectError(Msg("project.err.verdict"))
        if pid not in self.jobs.manager.configs:
            raise ProjectError(Msg("job.err.printer_missing"))
        halt = self.halted(pid)
        if halt is not None and confirm != "stopped":
            raise NeedsConfirm(Msg("project.confirm.stopped", printer=self.jobs.manager.configs[pid].name,
                                   reason=halt.to_json()), "stopped")
        unseen = self.end_unseen(pid) if halt is None else None
        if unseen is not None:
            if confirm != "end_unseen":
                raise NeedsConfirm(Msg("project.confirm.end_unseen", printer=self.jobs.manager.configs[pid].name),
                                   "end_unseen")
            # The person says the plate is empty: the job ends as unknown, the plate stays Rejected by the stop.
            # Undo opens the job again (review N4).
            self.jobs._end_unknown(unseen["job_id"])
            self.jobs._event(unseen["job_id"], Msg("job.ev.end_confirmed", user=user))
        plate = self.waiting_plate(pid)
        live = self.stopped_plate(pid) if halt is not None and plate is None else None
        undo: Dict[str, Any] = {"pid": pid, "job_id": None, "locked": None, "released": None}
        result: Dict[str, Any] = {"printer": pid, "verdict": None, "auto": False, "parts": 0}
        now = now_iso()
        if live is not None:
            # The print stopped and the person confirmed it is off the bed: Rejected by itself, whatever was tapped.
            undo.update(prev=(live["verdict"], live["verdict_auto"], live["verdict_by"], live["verdict_at"]))
            self.db.execute("UPDATE project_plates SET verdict = 'rejected', verdict_auto = 1, verdict_by = ?, "
                            "verdict_at = ?, cleared_by = ?, cleared_at = ?, stopped_at = COALESCE(stopped_at, ?), "
                            "stop_reason = COALESCE(stop_reason, ?) WHERE job_id = ?",
                            (user, now, user, now, now, halt.to_json(), live["job_id"]))
            undo["job_id"] = live["job_id"]
            result.update(verdict="rejected", auto=True, parts=0)
            self.jobs._event(live["job_id"], Msg("job.ev.plate_cleared", user=user,
                                                 verdict=Msg("project.verdict.rejected").to_json()))
        elif plate is not None:
            if plate.auto_rejected:
                final = "rejected"  # the print failed: it stays Rejected, whatever was tapped
                self.db.execute("UPDATE project_plates SET cleared_by = ?, cleared_at = ? WHERE job_id = ?",
                                (user, now, plate.job_id))
                result["auto"] = True
                undo.update(prev=("rejected", 1, None, None))
            else:
                if verdict is None:
                    raise ProjectError(Msg("project.err.needs_verdict"))
                final = verdict
                old = self.db.one("SELECT verdict, verdict_auto, verdict_by, verdict_at FROM project_plates WHERE job_id = ?",
                                  (plate.job_id,))
                undo.update(prev=(old["verdict"], old["verdict_auto"], old["verdict_by"], old["verdict_at"]))
                self.db.execute("UPDATE project_plates SET verdict = ?, verdict_auto = 0, verdict_by = ?, verdict_at = ?, "
                                "cleared_by = ?, cleared_at = ? WHERE job_id = ?",
                                (verdict, user, now, user, now, plate.job_id))
                if verdict == "accepted":
                    cur = self.db.execute("UPDATE project_files SET locked_at = ? WHERE id = (SELECT project_file_id "
                                          "FROM project_plates WHERE job_id = ?) AND locked_at IS NULL", (now, plate.job_id))
                    if cur.rowcount:
                        undo["locked"] = plate.job_id
            undo["job_id"] = plate.job_id
            result.update(verdict=final, parts=plate.parts_per_plate if final == "accepted" else 0)
            self.jobs._event(plate.job_id, Msg("job.ev.plate_cleared", user=user, verdict=Msg(f"project.verdict.{final}").to_json()))
        elif unseen is None and not self.can_ready(pid):  # a confirmed unseen end is itself what was cleared
            raise ProjectError(Msg("project.err.nothing_to_clear"))
        last = self.jobs.last_start_attempt(pid)
        if last is not None:  # Undo puts back what was there: nothing, or the door's release
            undo["released"] = (last["id"], last.get("released_by"))
        # What release() removes, so Undo can put it back (code review 2026-12-08).
        hold = self.db.one("SELECT * FROM printer_holds WHERE printer_id = ?", (pid,))
        undo["hold"] = dict(hold) if hold else None
        undo["upload_failed"] = [r["id"] for r in self.db.all(
            "SELECT id FROM jobs WHERE printer_id = ? AND state = 'UPLOAD_FAILED' AND request_id IS NOT NULL "
            "AND released_by IS NULL", (pid,))]
        self.jobs.requests.release(pid, user)
        until = _iso(_now() + timedelta(seconds=UNDO_S))
        top = self.db.one("SELECT COALESCE(MAX(id), 0) AS m FROM jobs")["m"]
        ended = self._ended_job(pid)
        if halt is not None:
            # The flag survives the end of this stopped job, not the next stop or print: the job on the printer now
            # counts as the one that ended, so its end is not taken for a print the app missed.
            name = self.jobs.manager.snapshot(pid).get("job_name")
            # No name now: "" as for any clear outside an ended state, so a print that ends later under a name is
            # still taken as one the app missed (review L1).
            ended = _job_key(name.value) if name.known and name.value else ""
            self._stop_ok.add(pid)
        else:
            self._stop_ok.discard(pid)
        self.db.execute("INSERT OR REPLACE INTO printer_ready (printer_id, since, by, undo_until, after_job, ended_job) "
                        "VALUES (?,?,?,?,?,?)", (pid, now, user, until, top, ended))
        if unseen is not None:
            undo["reopen"] = unseen["job_id"]
        self._undo[pid] = undo
        self.jobs._audit(user, "plate_cleared", pid, f"{result['verdict'] or 'ready'} job {undo['job_id'] or '-'}")
        if plate is not None or live is not None:
            self._reopen_or_finish(plate.project_id if plate is not None else live["project_id"])
        self._refresh_tile(pid)
        return result

    def undo(self, pid: str, user: str) -> bool:
        """Take back the last clear on the printer, within the undo window and before a plate was pulled."""
        u = self._undo.get(pid)
        r = self.db.one("SELECT undo_until FROM printer_ready WHERE printer_id = ?", (pid,))
        until = _parse(r["undo_until"]) if r else None
        if u is None or until is None or _now() > until + timedelta(seconds=UNDO_GRACE_S):
            raise ProjectError(Msg("project.err.undo_late"))
        after = self.db.one("SELECT after_job FROM printer_ready WHERE printer_id = ?", (pid,))
        if after is not None and self.db.one("SELECT 1 FROM jobs WHERE printer_id = ? AND id > ?",
                                             (pid, after["after_job"])):
            raise ProjectError(Msg("project.err.undo_late"))  # something was sent to it since: too late
        self.db.execute("DELETE FROM printer_ready WHERE printer_id = ?", (pid,))
        self._stop_ok.discard(pid)
        if u.get("job_id"):
            v, auto, by, at = u.get("prev") or (None, 0, None, None)
            self.db.execute("UPDATE project_plates SET verdict = ?, verdict_auto = ?, verdict_by = ?, verdict_at = ?, "
                            "cleared_by = NULL, cleared_at = NULL WHERE job_id = ?", (v, auto, by, at, u["job_id"]))
            self.jobs._event(u["job_id"], Msg("job.ev.plate_clear_undone", user=user))
        if u.get("locked"):
            self.db.execute("UPDATE project_files SET locked_at = NULL WHERE id = (SELECT project_file_id FROM "
                            "project_plates WHERE job_id = ?) AND NOT EXISTS (SELECT 1 FROM project_plates WHERE "
                            "project_file_id = project_files.id AND verdict = 'accepted')", (u["locked"],))
        if u.get("released"):
            jid, before = u["released"]
            self.db.execute("UPDATE jobs SET released_by = ? WHERE id = ?", (before, jid))
        if u.get("hold"):
            h = u["hold"]
            self.db.execute("INSERT OR REPLACE INTO printer_holds (%s) VALUES (%s)" % (
                ", ".join(h), ", ".join("?" * len(h))), tuple(h.values()))
        for jid in u.get("upload_failed") or []:
            self.db.execute("UPDATE jobs SET released_by = NULL WHERE id = ?", (jid,))
        if u.get("reopen"):  # the confirmed unseen end is taken back: the job is open again (review N4)
            self.jobs.reopen(u["reopen"])
            self.jobs._event(u["reopen"], Msg("job.ev.end_confirm_undone", user=user))
        self._undo.pop(pid, None)
        plate = self.plate_of_job(u["job_id"]) if u.get("job_id") else None
        if plate is not None:
            self._reopen_or_finish(plate["project_id"])
        self.jobs._audit(user, "plate_clear_undone", pid, str(u.get("job_id") or "-"))
        self._refresh_tile(pid)
        return True

    def correct(self, job_id: int, verdict: str, user: str) -> None:
        """Change the verdict of a plate later (the job page)."""
        if verdict not in ("accepted", "rejected"):
            raise ProjectError(Msg("project.err.verdict"))
        plate = self.plate_of_job(job_id)
        if plate is None:
            raise ProjectError(Msg("project.err.not_a_plate"))
        if plate["verdict"] == verdict:
            return
        now = now_iso()
        self.db.execute("UPDATE project_plates SET verdict = ?, verdict_auto = 0, corrected_by = ?, corrected_at = ?, "
                        "verdict_at = COALESCE(verdict_at, ?), verdict_by = COALESCE(verdict_by, ?) WHERE job_id = ?",
                        (verdict, user, now, now, user, job_id))
        if verdict == "accepted":
            self.db.execute("UPDATE project_files SET locked_at = ? WHERE id = ? AND locked_at IS NULL",
                            (now, plate["project_file_id"]))
        self.jobs._event(job_id, Msg("job.ev.plate_corrected", user=user, verdict=Msg(f"project.verdict.{verdict}").to_json()))
        self.jobs._audit(user, "plate_corrected", str(job_id), verdict)
        self._reopen_or_finish(plate["project_id"])

    def blocked(self, active_only: bool = True) -> Set[Tuple[int, str]]:
        """(part, printer) where the last three verdicts since the last Try again are all Rejected."""
        rows = self.db.all(
            "SELECT part_id, printer_id, SUM(verdict = 'rejected') AS rej, COUNT(*) AS n FROM ("
            " SELECT pp.part_id, pp.printer_id, pp.verdict, ROW_NUMBER() OVER (PARTITION BY pp.part_id, pp.printer_id "
            " ORDER BY pp.job_id DESC) AS rn FROM project_plates pp JOIN project_parts pt ON pt.id = pp.part_id "
            " JOIN projects p ON p.id = pt.project_id LEFT JOIN project_block_resets b ON b.part_id = pp.part_id "
            " AND b.printer_id = pp.printer_id WHERE pp.verdict IS NOT NULL "
            + (" AND p.state = 'active'" if active_only else "") +
            " AND (b.at IS NULL OR pp.verdict_at > b.at)) WHERE rn <= ? GROUP BY part_id, printer_id "
            "HAVING n = ? AND rej = ?", (BLOCK_AFTER, BLOCK_AFTER, BLOCK_AFTER))
        return {(r["part_id"], r["printer_id"]) for r in rows}

    def try_again(self, part_id: int, pid: str, user: str) -> None:
        pt = self.part(part_id)
        self.db.execute("INSERT OR REPLACE INTO project_block_resets (part_id, printer_id, at, by) VALUES (?,?,?,?)",
                        (part_id, pid, now_iso(), user))
        self.jobs._audit(user, "project_block_reset", pid, pt["name"])
        self._refresh_tile(pid)

    # --- the round (called from the queue's tick, before the open sends are read) -------------------------------
    def tick(self) -> None:
        if not self.enabled():
            self.status, self.tiles = {}, {}
            return
        self._sync()
        try:
            self._sync_slices()
        except Exception:  # noqa: BLE001  a slice result is picked up in the next round
            log.warning("Project slices could not be read", exc_info=True)
        self._pull()
        self._build_tiles()

    def _sync(self) -> None:
        """Plates follow their jobs: a void plate goes, a failed print is Rejected, the times are kept; a printer
        that starts printing is no longer ready, and a plate it was never cleared of is cleared by the system."""
        m = self.jobs.manager
        dead = ",".join("?" * len(DEAD_JOB))
        self.db.execute(f"DELETE FROM project_plates WHERE started_at IS NULL AND verdict IS NULL AND job_id IN "
                        f"(SELECT id FROM jobs WHERE state IN ({dead}))", DEAD_JOB)
        now = now_iso()
        self._adopt()
        self.db.execute("UPDATE project_plates SET started_at = ? WHERE started_at IS NULL AND cleared_at IS NULL "
                        "AND job_id IN (SELECT id FROM jobs WHERE state = 'START_OBSERVED')", (now,))
        # A plate whose printer stops during its print (paused, attention, error) is marked, with the printer's
        # reason; the reason follows the printer while the stop lasts (codes may come a moment after the state).
        for r in self.db.all("SELECT pp.job_id, pp.printer_id FROM project_plates pp JOIN jobs j ON j.id = pp.job_id "
                             "WHERE pp.cleared_at IS NULL AND j.outcome IS NULL AND j.state = 'START_OBSERVED'"):
            halt = self.halted(r["printer_id"])
            if halt is not None:
                self.db.execute("UPDATE project_plates SET stopped_at = COALESCE(stopped_at, ?), stop_reason = ? "
                                "WHERE job_id = ?", (now, halt.to_json(), r["job_id"]))
        # Cleared with a confirmation during a stop, and then the same print went on (resumed on the printer): the
        # plate is not off the bed after all. The clear is taken back, as Undo does, so the plate ends as one to
        # judge, or is Rejected by itself if it does not finish (review M1, 2026-12-09).
        for r in self.db.all("SELECT pp.job_id, pp.printer_id, pp.part_id, j.remote_name FROM project_plates pp "
                             "JOIN jobs j ON j.id = pp.job_id WHERE pp.stopped_at IS NOT NULL AND pp.cleared_at IS NOT NULL "
                             "AND pp.cleared_by <> 'system' AND pp.verdict_auto = 1 AND j.outcome IS NULL "
                             "AND j.state = 'START_OBSERVED'"):
            pid = r["printer_id"]
            if pid not in m.configs:
                continue
            snap = m.snapshot(pid)
            st, name = snap.get("state"), snap.get("job_name")
            if not (st.known and getattr(st.value, "value", st.value) in STARTED_STATES):
                continue
            later = self.db.one("SELECT 1 FROM jobs WHERE printer_id = ? AND id > ? AND state = 'START_OBSERVED'",
                                (pid, r["job_id"]))
            other = name.known and bool(name.value) and _job_key(name.value) != _job_key(r["remote_name"])
            if later or other:
                continue  # another print: the stopped one is over
            self.db.execute("UPDATE project_plates SET verdict = NULL, verdict_auto = 0, verdict_by = NULL, "
                            "verdict_at = NULL, cleared_by = NULL, cleared_at = NULL WHERE job_id = ?", (r["job_id"],))
            self.db.execute("DELETE FROM printer_ready WHERE printer_id = ?", (pid,))
            self._stop_ok.discard(pid)
            self._undo.pop(pid, None)
            self.jobs._event(r["job_id"], Msg("job.ev.plate_resumed"))
        # A held plate (cleared during a stop, job not ended) on a printer that now shows FINISHED with no job name,
        # or with the job's own name, and no newer print: it was resumed and finished. The job ends FINISHED, and
        # the loop below makes the plate one to judge (review L5), instead of "end not seen" and Rejected parts.
        for r in self.db.all("SELECT pp.job_id, pp.printer_id, j.remote_name FROM project_plates pp JOIN jobs j "
                             "ON j.id = pp.job_id WHERE pp.stopped_at IS NOT NULL AND pp.cleared_at IS NOT NULL "
                             "AND pp.cleared_by <> 'system' AND pp.verdict_auto = 1 AND j.outcome IS NULL "
                             "AND j.state = 'START_OBSERVED'"):
            pid = r["printer_id"]
            if pid not in m.configs:
                continue
            snap = m.snapshot(pid)
            st, name = snap.get("state"), snap.get("job_name")
            if snap.connection.value != "CONNECTED" or not st.known \
                    or getattr(st.value, "value", st.value) != PrintState.FINISHED.value:
                continue
            if name.known and name.value and _job_key(name.value) != _job_key(r["remote_name"]):
                continue  # another print finished: not ours
            if self.db.one("SELECT 1 FROM jobs WHERE printer_id = ? AND id > ? AND state = 'START_OBSERVED'",
                           (pid, r["job_id"])):
                continue
            if not (name.known and name.value):
                # No name: it may also be another print that finished unseen. Still a plate to judge (safe), but
                # marked, so Accepted is a choice made after looking at the parts (review L6).
                self.db.execute("UPDATE project_plates SET stop_reason = ? WHERE job_id = ?",
                                (Msg("project.stop.finish_unseen").to_json(), r["job_id"]))
            self.jobs.end_finished(r["job_id"])
        # The same when the app did not see the resume, only the end: a confirmed-stop plate whose job FINISHED was
        # resumed after all (no contact, the app down, or a restart). It waits to be judged, and the ready flag goes,
        # so nothing is pulled onto the finished print (review M1b). The knowledge is in the plate row
        # (stopped_at, cleared by a person, Rejected by itself), so it survives a restart.
        for r in self.db.all("SELECT pp.job_id, pp.printer_id FROM project_plates pp JOIN jobs j ON j.id = pp.job_id "
                             "WHERE pp.stopped_at IS NOT NULL AND pp.cleared_at IS NOT NULL AND pp.cleared_by <> 'system' "
                             "AND pp.verdict_auto = 1 AND pp.verdict = 'rejected' AND j.outcome = 'FINISHED'"):
            self.db.execute("UPDATE project_plates SET verdict = NULL, verdict_auto = 0, verdict_by = NULL, "
                            "verdict_at = NULL, cleared_by = NULL, cleared_at = NULL, ended_at = NULL WHERE job_id = ?",
                            (r["job_id"],))
            self.db.execute("DELETE FROM printer_ready WHERE printer_id = ?", (r["printer_id"],))
            self._stop_ok.discard(r["printer_id"])
            self._undo.pop(r["printer_id"], None)
            self.jobs._event(r["job_id"], Msg("job.ev.plate_resumed"))
        changed: Set[int] = set()
        for r in self.db.all("SELECT pp.job_id, pp.part_id, pp.stopped_at, j.outcome, j.ended_at FROM project_plates pp "
                             "JOIN jobs j ON j.id = pp.job_id WHERE pp.cleared_at IS NULL AND pp.ended_at IS NULL "
                             "AND j.outcome IS NOT NULL"):
            # Failed, cancelled, or stopped by the printer and ended without finishing: Rejected by itself
            # (operator 2026-12-09: "Forkastet av seg selv"). A stopped print that was resumed and finished is not.
            if r["outcome"] in ("FAILED", "CANCELLED") or (r["stopped_at"] and r["outcome"] != "FINISHED"):
                self.db.execute("UPDATE project_plates SET verdict = 'rejected', verdict_auto = 1, verdict_at = ?, "
                                "ended_at = ? WHERE job_id = ? AND verdict IS NULL", (now, r["ended_at"] or now, r["job_id"]))
            else:
                self.db.execute("UPDATE project_plates SET ended_at = ? WHERE job_id = ?", (r["ended_at"] or now, r["job_id"]))
            changed.add(r["part_id"])
        for r in self.db.all("SELECT printer_id, after_job, ended_job FROM printer_ready"):
            pid = r["printer_id"]
            if pid not in m.configs:
                continue
            st = m.snapshot(pid).get("state")
            # BUSY alone does not take the flag: a PrusaLink printer is BUSY while it unloads or moves the bed right
            # after the clear (final code review 2026-12-08). A new print is caught by `started` and `missed`.
            sv = getattr(st.value, "value", st.value) if st.known else None
            # A stop (paused, attention, error) takes it too (operator 2026-12-09), also one that began before the
            # clear, unless the clear was confirmed during that stop: then only the next stop or print does.
            halted = sv in HALT_STATES
            if pid in self._stop_ok and not halted:
                self._stop_ok.discard(pid)  # that stop is over; the next one takes the flag
                kept = True
            else:
                kept = pid in self._stop_ok
            busy = sv in STARTED_STATES or (halted and not kept)
            started = self.db.one("SELECT 1 FROM jobs WHERE printer_id = ? AND state = 'START_OBSERVED' AND id > ?",
                                  (pid, r["after_job"])) is not None
            # Printed while the app did not see it (down, or no contact): another ended job than at the clear.
            now_ended = self._ended_job(pid)
            missed = now_ended not in (None, "") and r["ended_job"] is not None and now_ended != r["ended_job"]
            if busy or started or missed:
                self.db.execute("DELETE FROM printer_ready WHERE printer_id = ?", (pid,))
                self._undo.pop(pid, None)
                self._stop_ok.discard(pid)
        # A printer started again from its own screen after a plate nobody cleared (operator 2026-12-08): the
        # plate is cleared by the system with the verdict its end gives. Finished: Accepted, marked as assumed
        # (verdict_auto); failed or cancelled: Rejected already; unknown: no verdict, listed under Attention.
        # Every one of them can be changed on the job page.
        for r in self.db.all("SELECT pp.job_id, pp.printer_id, pp.part_id, pp.verdict, pp.project_file_id, j.outcome, "
                             "j.remote_name FROM project_plates pp JOIN jobs j ON j.id = pp.job_id "
                             "WHERE pp.cleared_at IS NULL AND j.outcome IS NOT NULL"):
            later = self.db.one("SELECT 1 FROM jobs WHERE printer_id = ? AND id > ? AND state = 'START_OBSERVED'",
                                (r["printer_id"], r["job_id"]))
            # Printing another job. BUSY alone is not enough: a PrusaLink printer is BUSY while it unloads
            # filament or moves an axis after a finish (code review 2026-12-08).
            snap = m.snapshot(r["printer_id"]) if r["printer_id"] in m.configs else {}
            st, name = snap.get("state"), snap.get("job_name")
            other = st is not None and st.known and getattr(st.value, "value", st.value) in STARTED_STATES \
                and name is not None and name.known and bool(name.value) \
                and _job_key(name.value) != _job_key(r["remote_name"])
            if not (later or other):
                continue
            if r["verdict"] is None and r["outcome"] == "FINISHED":
                self.db.execute("UPDATE project_plates SET verdict = 'accepted', verdict_auto = 1, verdict_by = 'system', "
                                "verdict_at = ? WHERE job_id = ?", (now, r["job_id"]))
                self.db.execute("UPDATE project_files SET locked_at = ? WHERE id = ? AND locked_at IS NULL",
                                (now, r["project_file_id"]))
                self.jobs._event(r["job_id"], Msg("job.ev.plate_assumed"))
            self.db.execute("UPDATE project_plates SET cleared_by = 'system', cleared_at = ? WHERE job_id = ?",
                            (now, r["job_id"]))
            changed.add(r["part_id"])
        projects = {r["project_id"] for r in self.db.all(
            "SELECT DISTINCT project_id FROM project_parts WHERE id IN (%s)" % ",".join("?" * len(changed)), list(changed))} \
            if changed else set()
        for p in self.db.all("SELECT id FROM projects WHERE state IN ('active', 'done')"):
            if p["id"] in projects or not changed:
                self._reopen_or_finish(p["id"])

    def _adopt(self) -> None:
        """A project file started again from the printer's own screen (operator 2026-12-08) becomes a plate.

        The name on the printer carries the file's marker (pf + the first 8 hex of its checksum), so the file is
        known for sure. Only printers that report the name (Bambu Lab) can be followed this way; a printer that
        does not is left alone. The print gets a job of its own, followed like a start from the app, and counts
        as in progress at once, so the part is not pulled past its target.
        """
        m = self.jobs.manager
        held, pool, ordered = self._held(), self.pool(), self.ordered_active()
        for pid, cfg in m.configs.items():
            snap = m.snapshot(pid)
            st, name = snap.get("state"), snap.get("job_name")
            # Not BUSY: a PrusaLink printer is BUSY under the old job name while it unloads filament after a
            # finish, which is not a new print (code review 2026-12-08).
            if not (st.known and getattr(st.value, "value", st.value) in STARTED_STATES + (PrintState.PAUSED.value,)):
                continue
            if not (name.known and isinstance(name.value, str)):
                continue
            mk = MARKER_RE.search(name.value)
            if mk is None:
                continue
            marker = mk.group(0)
            # A job of the app's own with this name that is still followed (printing, or its end not yet seen):
            # nothing to adopt.
            if any(name_marker(j["remote_name"], j["marker"]) == marker for j in self.db.all(
                    "SELECT remote_name, marker FROM jobs WHERE printer_id = ? AND outcome IS NULL AND state IN "
                    "('START_REQUESTED', 'START_ACKED', 'START_UNCERTAIN', 'START_OBSERVED')", (pid,))):
                continue
            projects = self.projects_for(pid, held, pool, ordered)
            if not projects:
                continue
            ptype = self.printer_type(pid)
            pick = None
            for f in self.db.all("SELECT f.* FROM project_files f JOIN files a ON a.id = f.file_id "
                                 "JOIN project_parts pt ON pt.id = f.part_id WHERE f.state = 'approved' "
                                 "AND pt.paused = 0 AND a.sha256 LIKE ? AND pt.project_id IN (%s)"
                                 % ",".join("?" * len(projects)), (marker[2:] + "%", *[p["id"] for p in projects])):
                if self._type_fits(dict(f), ptype):
                    pick = dict(f)
                    break
            if pick is None:
                continue
            tpl = self.db.one("SELECT * FROM jobs WHERE file_id = ? ORDER BY id DESC LIMIT 1", (pick["file_id"],))
            if tpl is None:
                continue
            jid = self._adopt_job(pid, cfg, dict(tpl))
            self.on_dispatch({"project_file_id": pick["id"]}, pid, jid)
            self.db.execute("UPDATE project_plates SET started_at = ? WHERE job_id = ?", (now_iso(), jid))
            self.jobs._audit("system", "plate_adopted", pid, str(jid))

    def _adopt_job(self, pid: str, cfg: Any, tpl: Dict[str, Any]) -> int:
        """A job row for a print started on the printer: the file's own job copied, as started now."""
        now = now_iso()
        keep = ("original_name", "stored_path", "sha256", "size", "material", "profile", "verdict", "verdict_reasons",
                "remote_name", "remote", "feeder", "file_id", "slots", "timelapse")
        cols = {k: tpl.get(k) for k in keep}
        cols.update(printer_id=pid, printer_name=cfg.name, printer_model=cfg.model, marker="pf" + secrets.token_hex(4),
                    state="START_OBSERVED", detail=Msg("job.ev.adopted").to_json(), created_by="printer",
                    created_at=now, updated_at=now)
        cur = self.db.execute(f"INSERT INTO jobs ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                              tuple(cols.values()))
        jid = int(cur.lastrowid)
        self.jobs._remember_marker(jid, cols.get("remote_name") or "", cols["marker"])
        self.db.execute("INSERT INTO job_events (job_id, at, state, actor, detail) VALUES (?,?,?,?,?)",
                        (jid, now, "START_OBSERVED", "printer", Msg("job.ev.adopted").to_json()))
        self.jobs._observed(jid)  # followed to its end like a start from the app
        return jid

    def _pull(self) -> None:
        """Each ready printer gets one ordinary send for the part furthest behind, if one fits it now."""
        reqs = self.jobs.requests
        status: Dict[str, Msg] = {}
        ready = [r["printer_id"] for r in self.db.all("SELECT printer_id FROM printer_ready WHERE undo_until <= ?",
                                                        (_iso(_now() - timedelta(seconds=UNDO_GRACE_S)),))]
        if not ready:
            self.status = status
            return
        held, pool, ordered = self._held(), self.pool(), self.ordered_active()
        # A printer that has a plate on its way, or an ordinary send waiting for it, pulls nothing: the ordinary
        # send is served first (a pool printer is shared with the rest of the farm).
        waiting: Set[str] = set()
        for r in reqs.open():
            if r.get("project_file_id"):
                waiting.update(r["printers"])
            elif r["owed"] > 0:
                waiting.update(reqs.candidates(r))
        blocked = self.blocked()
        for pid in ready:
            if pid not in self.jobs.manager.configs or pid in waiting:
                continue
            projects = self.projects_for(pid, held, pool, ordered)
            if not projects:
                continue
            # Never onto a plate that waits to be cleared, nor to a stopped printer, whatever the flag says
            # (operator 2026-12-09).
            halt = self.halted(pid)
            if halt is not None:
                status[pid] = Msg("project.st.stopped", reason=halt.to_json())
                continue
            if self.waiting_plate(pid) is not None or self.stopped_plate(pid) is not None:
                status[pid] = Msg("project.st.plate_waiting")
                continue
            # A plate cleared during a stop whose job has not ended yet: wait for its end, which may be a finish the
            # app did not see the resume of (review M1b). At most a round's delay after an abort.
            if self._held_plate(pid) is not None:
                status[pid] = Msg("project.st.end_unseen")
                continue
            ps = reqs.printer_state(pid)
            if not ps.ok:
                status[pid] = Msg("project.st.not_ready", reason=ps.message.to_json())
                continue
            pick, why = self._choose(pid, projects, blocked)
            if pick is None:
                status[pid] = why
                continue
            pt, f = pick
            try:
                rid = reqs.create(f["file_id"], user=f"project:{pt['project_id']}", printer=pid, source="project")
            except Exception as exc:  # noqa: BLE001  RequestError: shown on the tile, tried again next round
                status[pid] = (getattr(exc, "messages", None) or [Msg("project.st.no_part")])[0]
                continue
            self.db.execute("UPDATE print_requests SET project_file_id = ? WHERE id = ?", (f["id"], rid))
            waiting.add(pid)
        self.status = status

    def _choose(self, pid: str, projects: List[Dict[str, Any]],
                blocked: Set[Tuple[int, str]]) -> Tuple[Optional[Tuple[Dict[str, Any], Dict[str, Any]]], Msg]:
        """The part and file for the printer: in project order, the part with the largest share of its target
        left; among its files for the printer's type that pass the material check, the most parts per hour."""
        ptype = self.printer_type(pid)
        any_type, any_left, filament_why = False, False, None
        for p in projects:
            parts = [pt for pt in self.parts(p["id"]) if not pt["paused"]]
            counts = self.counts([pt["id"] for pt in parts])
            cands = []
            for pt in parts:
                c = counts[pt["id"]]
                left = pt["target"] - c["good"] - c["progress"]
                if left <= 0:
                    continue
                any_left = True
                if (pt["id"], pid) in blocked:
                    continue
                files = [f for f in self.approved_files(pt["id"]) if self._type_fits(f, ptype)]
                if files:
                    any_type = True
                    cands.append((-(left / pt["target"]), pt["id"], pt, files))
            for _, _, pt, files in sorted(cands, key=lambda x: (x[0], x[1])):
                fitting = []
                for f in files:
                    ok, why = self._fits_now(pid, f)
                    if ok:
                        rate = (f["parts_per_plate"] or 1) / max(60, f["estimated_s"] or 3600)
                        fitting.append((-rate, f["id"], f))
                    elif why is not None and filament_why is None:
                        filament_why = why
                if fitting:
                    return (pt, min(fitting, key=lambda x: (x[0], x[1]))[2]), Msg("queue.st.ready")
        if filament_why is not None:
            return None, filament_why
        if not any_left:
            return None, Msg("project.st.all_done")
        if not any_type:
            return None, Msg("project.st.no_file")
        return None, Msg("project.st.no_part")

    def _fits_now(self, pid: str, f: Dict[str, Any]) -> Tuple[bool, Optional[Msg]]:
        """The same checks the queue makes before it sends: the file check and the filament loaded now."""
        a = self.jobs.archive.get(f["file_id"])
        if a is None or a.get("deleted_at"):
            return False, None
        why = self.jobs.requests.file_fits(pid, a)
        if why is None:
            return True, None
        return False, Msg("project.st.does_not_fit", file=a["original_name"], reason=why.to_json())

    def _refresh_tile(self, pid: str) -> None:
        try:
            self._build_tiles()
        except Exception:  # noqa: BLE001  the tile is rebuilt in the next round
            log.warning("Project tiles could not be rebuilt", exc_info=True)
        self.on_change(pid)

    def _build_tiles(self) -> None:
        """What each printer's tile shows: the project badge, the clear buttons, Ready for projects, Try again,
        and why a ready printer did not pull."""
        tiles: Dict[str, Dict[str, Any]] = {}
        cfgs = self.jobs.manager.configs
        held, pool, ordered = self._held(), self.pool(), self.ordered_active()
        progress: Dict[int, Tuple[int, int]] = {}

        def prog(project_id: int) -> Tuple[int, int]:
            if project_id not in progress:
                rows = self.progress(project_id)
                progress[project_id] = (sum(min(r["good"], r["target"]) for r in rows), sum(r["target"] for r in rows))
            return progress[project_id]

        names = {p["id"]: p["name"] for p in ordered}
        ready = {r["printer_id"] for r in self.db.all("SELECT printer_id FROM printer_ready")}
        parts_by_id: Dict[int, str] = {}
        blocked = self.blocked()
        for part_id, pid in blocked:
            if part_id not in parts_by_id:
                parts_by_id[part_id] = self.part(part_id)["name"]
        # The plate each printer is printing now (the badge names its project).
        current: Dict[str, int] = {}
        for r in self.db.all("SELECT pp.printer_id, pt.project_id FROM project_plates pp JOIN project_parts pt "
                             "ON pt.id = pp.part_id WHERE pp.cleared_at IS NULL ORDER BY pp.job_id"):
            current[r["printer_id"]] = r["project_id"]
        # Plates still running (started, not ended): a stopped printer shows "Stopped: <reason>" and Cleared.
        running: Dict[str, Dict[str, Any]] = {}
        for r in self.db.all("SELECT pp.job_id, pp.printer_id, pp.parts_per_plate, pt.name AS part, p.name AS project "
                             "FROM project_plates pp JOIN jobs j ON j.id = pp.job_id JOIN project_parts pt ON "
                             "pt.id = pp.part_id JOIN projects p ON p.id = pt.project_id WHERE pp.cleared_at IS NULL "
                             "AND j.outcome IS NULL AND j.state = 'START_OBSERVED' ORDER BY pp.job_id"):
            running[r["printer_id"]] = dict(r)
        held_ids = {r["printer_id"] for r in self.db.all(
            "SELECT pp.printer_id FROM project_plates pp JOIN jobs j ON j.id = pp.job_id WHERE pp.stopped_at IS NOT NULL "
            "AND pp.cleared_at IS NOT NULL AND pp.cleared_by <> 'system' AND pp.verdict_auto = 1 AND j.outcome IS NULL "
            "AND j.state = 'START_OBSERVED'")}
        for pid in cfgs:
            projects = self.projects_for(pid, held, pool, ordered)
            plate = self.waiting_plate(pid)
            halt = self.halted(pid) if pid in running else None
            t: Dict[str, Any] = {}
            pr = current.get(pid) or (projects[0]["id"] if len(projects) == 1 else None)
            if pr is not None:
                p = self.get(pr)
                if p is not None:
                    good, target = prog(pr)
                    t["badge"] = {"project": p["name"], "id": pr, "good": good, "target": target}
            elif projects:
                t["badge"] = {"project": None, "pool": True}
            if plate is not None:
                t["clear"] = {"part": plate.part, "parts": plate.parts_per_plate, "auto_rejected": plate.auto_rejected,
                              "project": plate.project}
                if plate.stop_reason:
                    t["clear"]["stopped"] = True
                    t["stop"] = Msg.parse(plate.stop_reason)
                elif plate.uncertain:
                    t["uncertain"] = True
            elif halt is not None:
                lp = running[pid]
                t["clear"] = {"part": lp["part"], "parts": lp["parts_per_plate"], "auto_rejected": True,
                              "project": lp["project"], "stopped": True, "running": True}
                t["stop"] = halt
            elif pid in held_ids and (un := self.end_unseen(pid)) is not None:
                t["clear"] = {"part": un["part"], "parts": un["parts_per_plate"], "auto_rejected": True,
                              "project": None, "stopped": True, "running": True}
                t["stop_unseen"] = True
            elif pid in ready:
                t["ready"] = True
            elif projects and self.can_ready(pid):
                t["can_ready"] = True
            b = sorted(part for part, p_ in blocked if p_ == pid)
            if b:
                t["blocked"] = {"part_id": b[0], "part": parts_by_id[b[0]]}
            why = self.status.get(pid)
            if why is not None and pid in ready:
                t["why"] = why
            if t:
                tiles[pid] = t
        del names
        self.tiles = tiles

    # --- the overview (sketch approved by the operator 2026-12-08) ---------------------------------------
    def project_printers(self, project_id: int, rc: Optional[Dict[str, Any]] = None) -> List[str]:
        """The printers that work for the project: those reserved for it, and the pool while it is active."""
        if rc is not None and project_id in rc.setdefault("pp", {}):
            return rc["pp"][project_id]
        p = self.require(project_id)
        mine = {x for a in self.allocations(project_id) for x in self.printers_of(a)}
        if p["state"] == "active":
            held = rc["held"] if rc is not None else self._held()
            mine |= {x for x in (rc["pool"] if rc is not None else self.pool())
                     if x not in held or held[x]["state"] != "active"}
        out = sorted(x for x in mine if x in self.jobs.manager.configs)
        if rc is not None:
            rc["pp"][project_id] = out
        return out

    def summary(self, project_id: int, rc: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """The status bar at the top of the Overview tab: Accepted, in progress and left of the target, the parts on
        Rejected plates (not counted, shown apart), and the earliest finish (operator 2026-12-08)."""
        p = self.require(project_id)
        rows = self.progress(project_id)
        target = sum(r["target"] for r in rows)
        good = sum(min(r["good"], r["target"]) for r in rows)
        # Capped per part: one part's last plate running over does not shorten what another part has left.
        progress = sum(min(r["progress"], max(0, r["target"] - r["good"])) for r in rows)
        left = sum(max(0, r["target"] - r["good"] - r["progress"]) for r in rows)
        rejected = self.db.one("SELECT COALESCE(SUM(pp.parts_per_plate), 0) AS n FROM project_plates pp "
                               "JOIN project_parts pt ON pt.id = pp.part_id WHERE pt.project_id = ? "
                               "AND pp.verdict = 'rejected'", (project_id,))["n"]

        def pct(n: int) -> float:
            return round(100 * n / target, 1) if target else 0.0
        return {"target": target, "good": good, "progress": progress, "left": left,
                "rejected": int(rejected or 0), "pct_good": pct(good), "pct_progress": pct(progress),
                "forecast": self.forecast(project_id, rc) if p["state"] in ("active", "paused") else None}

    # The order of the rows in "Printers in the project": what needs a person first, then printing, then the rest.
    ROW_ORDER = ("stopped", "unseen", "to_clear", "cannot", "blocked", "printing", "busy", "ready", "idle", "off")

    def _round(self) -> Dict[str, Any]:
        """What every project's printer rows read alike, read once for a whole page of cards (quality review
        2026-12-09, H1): racks, maintenance, ready, the plates waiting to be cleared, the blocks, and the printers
        with a held plate (so ``end_unseen`` is asked only for those, not for every printer)."""
        return {
            "racks": {r["id"]: r["name"] for r in self.db.all("SELECT id, name FROM racks")},
            "maint": {r["printer_id"] for r in self.db.all("SELECT printer_id FROM printer_maintenance")},
            "ready": {r["printer_id"] for r in self.db.all("SELECT printer_id FROM printer_ready")},
            "waiting": {w["printer_id"]: w for w in self.waiting_to_be_cleared()},
            "blocked": sorted(self.blocked(active_only=False)),
            "held_ids": {r["printer_id"] for r in self.db.all(
                "SELECT pp.printer_id FROM project_plates pp JOIN jobs j ON j.id = pp.job_id WHERE pp.stopped_at IS NOT "
                "NULL AND pp.cleared_at IS NOT NULL AND pp.cleared_by <> 'system' AND pp.verdict_auto = 1 AND "
                "j.outcome IS NULL AND j.state = 'START_OBSERVED'")},
            "held": self._held(), "pool": self.pool(), "types": {},
        }

    def _type_in(self, pid: str, rc: Optional[Dict[str, Any]]) -> Tuple[Optional[str], Optional[float]]:
        """``printer_type``, kept for the round when there is one (a card asks for every shared printer)."""
        if rc is None:
            return self.printer_type(pid)
        t = rc["types"].get(pid)
        if t is None:
            t = rc["types"][pid] = self.printer_type(pid)
        return t

    def _type_counts(self, ids: List[str], rc: Optional[Dict[str, Any]]) -> Counter:
        """How many of these printers there are of each type; kept for the round, since every active project
        has the same shared printers."""
        if rc is None:
            return Counter(self.printer_type(pid) for pid in ids)
        k = frozenset(ids)
        memo = rc.setdefault("type_counts", {})
        if k not in memo:
            memo[k] = Counter(self._type_in(pid, rc) for pid in ids)
        return memo[k]

    def _base(self, pid: str, racks: Dict[str, str]) -> tuple:
        """A printer's name, rack, contact, print state, % and seconds left, and the file it prints."""
        cfg = self.jobs.manager.configs[pid]
        snap = self.jobs.manager.snapshot(pid)
        st = snap.get("state")
        sv = getattr(st.value, "value", st.value) if st.known else None
        jn, pr, rem = snap.get("job_name"), snap.get("progress_pct"), snap.get("remaining_s")
        return (cfg.name, racks.get(cfg.rack_id or "", ""), snap.connection.value == "CONNECTED", sv,
                max(0, min(100, round(float(pr.value)))) if pr.known and pr.value is not None else None,
                max(0, int(rem.value)) if rem.known and rem.value is not None else None,
                jn.value if jn.known and jn.value else None)

    def printer_rows(self, project_id: int, rc: Optional[Dict[str, Any]] = None) -> List[Dict[str, Any]]:
        """One row per printer working for the project, for the Overview tab (operator 2026-12-08).

        ``state``: ``to_clear`` (a plate waits for a verdict), ``cannot`` (ready, but cannot start: ``why``),
        ``blocked`` (idle and stopped for a part after three Rejected), ``printing`` (a plate of this project),
        ``busy`` (printing something else), ``ready`` (the next plate comes), ``idle``, ``off`` (no contact or in
        maintenance). Sorted: needs a person first (the longest wait first), printing by least time left, the rest.
        """
        p = self.require(project_id)
        m = self.jobs.manager
        cfgs = m.configs
        rc = rc if rc is not None else self._round()
        mine = set(self.project_printers(project_id, rc))
        if p["state"] != "active":  # a paused or draft project: its reserved printers, nothing from the pool
            mine |= {x for a in self.allocations(project_id) for x in self.printers_of(a) if x in cfgs}
        reserved = {x for a in self.allocations(project_id) for x in self.printers_of(a)}
        racks, maint, ready, waiting = rc["racks"], rc["maint"], rc["ready"], rc["waiting"]
        part_names = {r["id"]: r["name"] for r in self.parts(project_id)}
        blocked: Dict[str, List[Dict[str, Any]]] = {}
        for part, pid in rc["blocked"]:
            if part in part_names:
                blocked.setdefault(pid, []).append({"part_id": part, "part": part_names[part]})
        # The plate each printer prints for this project now: sent or printing, not ended.
        live: Dict[str, Dict[str, Any]] = {}
        dead = ",".join("?" * len(DEAD_JOB))
        for r in self.db.all(f"SELECT pp.printer_id, pp.parts_per_plate, pp.file_name, pt.name AS part "
                             f"FROM project_plates pp JOIN jobs j ON j.id = pp.job_id "
                             f"JOIN project_parts pt ON pt.id = pp.part_id WHERE pt.project_id = ? "
                             f"AND pp.cleared_at IS NULL AND j.outcome IS NULL AND j.state NOT IN ({dead}) "
                             f"ORDER BY pp.job_id", (project_id, *DEAD_JOB)):
            live[r["printer_id"]] = dict(r)
        now = _now()
        out = []
        base = rc.setdefault("base", {})
        printing_states = STARTED_STATES + (PrintState.PAUSED.value,)
        busy = PrintState.BUSY.value
        # A shared printer with nothing of this project on it reads the same for every project: one row per round,
        # shared by every card (read-only there).
        generic = rc.setdefault("generic", {})
        shared: Set[str] = set()  # rows taken from the round, put in order below
        for pid in mine:
            plain = (pid not in reserved and pid not in waiting and pid not in live and pid not in blocked
                     and pid not in rc["held_ids"])
            if plain and pid in generic:
                shared.add(pid)
                continue
            b = base.get(pid)
            if b is None:  # what a printer reads alike for every project, once per round
                b = base[pid] = self._base(pid, racks)
            name, rack, conn_ok, sv, pr_pct, rem_s, jname = b
            row: Dict[str, Any] = {"id": pid, "name": name, "rack": rack,
                                   "reserved": pid in reserved, "part": None, "file": None, "parts_per_plate": None,
                                   "pct": None, "finish": None, "left_s": None, "why": None, "since": None,
                                   "auto_rejected": False, "other_project": None, "blocked": blocked.get(pid, []),
                                   "stop": None}
            w = waiting.get(pid)
            lp = live.get(pid)
            halt = self.halted(pid) if lp is not None else None
            if w is not None:
                row.update(state="to_clear", part=w["part"], parts_per_plate=w["parts_per_plate"], since=w["ended_at"],
                           auto_rejected=w["auto_rejected"], stop=Msg.parse(w["stop_reason"]) if w["stop_reason"] else None,
                           uncertain=w["uncertain"],
                           other_project=w["project"] if w["project_id"] != project_id else None)
            elif pid in rc["held_ids"] and (un := self.end_unseen(pid)) is not None and pid in mine:
                row.update(state="unseen", part=un["part"], file=un["file_name"], parts_per_plate=un["parts_per_plate"],
                           auto_rejected=True)
            elif halt is not None:
                # The printer stopped this plate's print (operator 2026-12-09): "Stopped: <reason>" and Cleared,
                # which asks for a confirmation.
                row.update(state="stopped", part=lp["part"], file=lp["file_name"], parts_per_plate=lp["parts_per_plate"],
                           stop=halt, auto_rejected=True)
            elif pid in maint or not conn_ok:
                row["state"] = "off"
                row["why"] = "maintenance" if pid in maint else None
            # Printing as in _sync: started or paused. BUSY alone (a Prusa right after a clear) is not "printing
            # something else"; with a plate of this project on its way it is that plate.
            elif sv in printing_states or (sv == busy and lp is not None):
                row["state"] = "printing" if lp is not None else "busy"
                if lp is not None:
                    row.update(part=lp["part"], file=lp["file_name"], parts_per_plate=lp["parts_per_plate"])
                else:
                    row["file"] = jname
                row["pct"] = pr_pct
                if rem_s is not None:
                    row["left_s"] = rem_s
                    row["finish"] = _iso(now + timedelta(seconds=rem_s))
            elif pid in ready and self.status.get(pid) is not None:
                row.update(state="cannot", why=self.status[pid])
            elif pid in ready:
                row["state"] = "ready"
            elif row["blocked"]:
                row["state"] = "blocked"
            else:
                row["state"] = "idle"
                row["can_ready"] = bool(self.tiles.get(pid, {}).get("can_ready"))
            item = (self._row_key(row), row)
            out.append(item)
            if plain:
                generic[pid] = item
                rc.pop("generic_order", None)
        # The round's shared rows are sorted once; this project's own rows go in among them. The keys end in the
        # printer id, so no two are alike.
        order = rc.get("generic_order")
        if order is None:
            order = rc["generic_order"] = sorted(generic.values(), key=lambda kr: kr[0])
        merged = [kr for kr in order if kr[1]["id"] in shared]
        keys = [k for k, _ in merged]
        for kr in out:
            i = bisect.bisect(keys, kr[0])
            keys.insert(i, kr[0])
            merged.insert(i, kr)
        return [r for _, r in merged]

    def _row_key(self, r: Dict[str, Any]) -> tuple:
        rank = self.ROW_ORDER.index("printing" if r["state"] == "busy" else r["state"])
        if r["state"] == "to_clear":
            return rank, r["since"] or "", r["name"].lower(), r["id"]
        if r["state"] in ("printing", "busy"):
            return rank, r["left_s"] if r["left_s"] is not None else 10 ** 9, r["name"].lower(), r["id"]
        return rank, 0, r["name"].lower(), r["id"]

    def forecast(self, project_id: int, rc: Optional[Dict[str, Any]] = None) -> Dict[str, Optional[str]]:
        """When the project is finished (phase 3), as ISO times, or None where it cannot be said.

        - ``earliest``: every printer working for the project prints the part's fastest approved file for its
          type, back to back, with no waiting; the parts follow one another.
        - ``pace``: what is left of the targets at the pace of Accepted parts in the last 24 hours.
        - ``why``/``why_part``: why ``earliest`` cannot be said ("no_printers", or "no_file" for a part), so the
          page can say so instead of a bare "cannot be said" (design review M4).
        """
        p = self.require(project_id)
        out: Dict[str, Optional[str]] = {"earliest": None, "pace": None, "why": None, "why_part": None}
        if p["state"] not in ("active", "paused"):
            return out
        rows = self.progress(project_id)
        left = {r["id"]: max(0, r["target"] - r["good"]) for r in rows if not r["paused"]}
        total_left = sum(left.values())
        now = _now()
        if total_left == 0:
            return out
        printers = self.project_printers(project_id, rc) if p["state"] == "active" else \
            sorted({x for a in self.allocations(project_id) for x in self.printers_of(a)})
        # Each type once, with how many printers have it: the same sum, without a loop over every printer per file.
        types = self._type_counts(printers, rc)
        seconds = 0.0
        possible = True
        if not types:
            out["why"] = "no_printers"
        names = {r["id"]: r["name"] for r in rows}
        for part_id, n in left.items():
            if not n:
                continue
            files = self.approved_files(part_id)
            rate = 0.0  # parts per second over all the printers
            for t, n_of in types.items():
                best = max(((f["parts_per_plate"] or 1) / f["estimated_s"] for f in files
                            if f["estimated_s"] and self._type_fits(f, t)), default=0.0)
                rate += best * n_of
            if rate <= 0:
                possible = False
                if types:
                    out["why"], out["why_part"] = "no_file", names.get(part_id)
                break
            seconds += n / rate
        if possible:
            out["earliest"] = _iso(now + timedelta(seconds=seconds))
        last24 = sum(r["parts_per_plate"] for r in self.db.all(
            "SELECT pp.parts_per_plate, pp.verdict_at FROM project_plates pp JOIN project_parts pt ON pt.id = pp.part_id "
            "WHERE pt.project_id = ? AND pp.verdict = 'accepted' AND pp.verdict_at >= ?",
            (project_id, _iso(now - timedelta(hours=24)))))
        if last24 > 0:
            out["pace"] = _iso(now + timedelta(seconds=total_left / (last24 / 86400)))
        return out

    # --- the Projects page: a live card per active project (operator 2026-12-09, item 8 option C) -------------
    CHIP_MAX = 24  # chips on a card; the rest are "+N more" (a farm of hundreds of printers)
    NEEDS_MAX = 6  # lines under "Needs a person" on a card; the rest link to the project

    def pace_per_hour(self, project_id: int) -> Optional[float]:
        """Accepted parts per hour over the last 24 hours, or None when none were accepted."""
        since = _iso(_now() - timedelta(hours=24))
        n = self.db.one("SELECT COALESCE(SUM(pp.parts_per_plate), 0) AS n FROM project_plates pp "
                        "JOIN project_parts pt ON pt.id = pp.part_id WHERE pt.project_id = ? "
                        "AND pp.verdict = 'accepted' AND pp.verdict_at >= ?", (project_id, since))["n"]
        return round(int(n or 0) / 24, 1) if n else None

    def card(self, project_id: int, rc: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """One project as its card on the Projects page and on the Wall display: the bar (Accepted, printing,
        Rejected), when it is done about, the pace, the printers working for it with one chip each, and what
        needs a person, each with what fixes it."""
        p = self.require(project_id)
        rc = rc if rc is not None else self._round()
        sm = self.summary(project_id, rc)
        fc = sm["forecast"] or {}
        whole = max(sm["target"], sm["good"] + sm["progress"] + sm["rejected"]) or 1

        def pct(n: int) -> float:
            return round(100 * n / whole, 1)
        rows = self.printer_rows(project_id, rc)
        chips = []
        for r in rows[:self.CHIP_MAX]:  # only the chips that are shown (review N2)
            kind = {"to_clear": "clear", "stopped": "clear", "unseen": "clear", "cannot": "attn", "blocked": "attn",
                    "printing": "print", "busy": "busy", "ready": "idle", "idle": "idle", "off": "off"}[r["state"]]
            chips.append({"id": r["id"], "name": r["name"], "kind": kind, "pct": r["pct"], "finish": r["finish"],
                          "state": r["state"]})
        needs: List[Dict[str, Any]] = []
        for r in rows:
            if r["state"] in ("to_clear", "stopped", "unseen"):
                needs.append({"kind": "clear", "printer_id": r["id"], "printer": r["name"], "part": r["part"],
                              "n": r["parts_per_plate"], "stop": r["stop"], "auto_rejected": r["auto_rejected"],
                              "uncertain": r.get("uncertain", False) or r["state"] == "unseen"})
            elif r["state"] == "cannot":
                needs.append({"kind": "cannot", "printer_id": r["id"], "printer": r["name"], "why": r["why"]})
            elif r["state"] == "blocked":
                needs.append({"kind": "blocked", "printer_id": r["id"], "printer": r["name"],
                              "part": r["blocked"][0]["part"], "part_id": r["blocked"][0]["part_id"]})
        if p["state"] == "active":
            types = {t for t in self._type_counts([r["id"] for r in rows], rc) if t[0] and t[1]}
            for pt in self.parts(project_id):
                if pt["paused"]:
                    continue
                have = {(f["printer_key"], round(float(f["nozzle"] or 0), 2)) for f in self.approved_files(pt["id"])}
                missing = sorted(type_label(k, n) for k, n in types if (k, round(n, 2)) not in have)
                if missing:
                    needs.append({"kind": "no_file", "part": pt["name"], "types": ", ".join(missing),
                                  "href": f"/projects/{project_id}?tab=parts#part-{pt['id']}"})
            if not rows:
                needs.append({"kind": "no_printers", "href": f"/projects/{project_id}?tab=printers"})
        nv = self.db.one("SELECT COUNT(*) AS n FROM project_plates pp JOIN project_parts pt ON pt.id = pp.part_id "
                         "WHERE pt.project_id = ? AND pp.verdict IS NULL AND pp.cleared_by = 'system'",
                         (project_id,))["n"]
        if nv:
            needs.append({"kind": "no_verdict", "n": int(nv),
                          "href": f"/projects/{project_id}?tab=plates&verdict=no_verdict"})
        done_about = fc.get("pace") or fc.get("earliest")
        return {"id": p["id"], "name": p["name"], "reference": p["reference"], "priority": p["priority"],
                "state": p["state"], "good": sm["good"], "progress": sm["progress"], "rejected": sm["rejected"],
                "left": sm["left"], "target": sm["target"], "pct_good": pct(sm["good"]),
                "pct_progress": pct(sm["progress"]), "pct_rejected": pct(sm["rejected"]),
                "done_about": done_about, "done_by": ("pace" if fc.get("pace") else "earliest") if done_about else None,
                "why": fc.get("why"), "why_part": fc.get("why_part"), "pace_h": self.pace_per_hour(project_id),
                "printing": sum(1 for r in rows if r["state"] == "printing"), "printers": len(rows),
                "chips": chips, "chips_more": max(0, len(rows) - self.CHIP_MAX),
                "needs": needs[:self.NEEDS_MAX], "needs_more": max(0, len(needs) - self.NEEDS_MAX),
                "needs_n": len(needs)}

    CARDS_FRESH_S = 2.0  # the cards follow the printers (%, finish time), which change without a write

    def cards(self) -> List[Dict[str, Any]]:
        """A card for each active project, the highest priority first (the order printers pull in).

        Built once for the Projects page, its live part and every TV on the Wall display (quality review
        2026-12-09, H1): what they all read is read once (``_round``), and the result is kept until the next write
        or for ``CARDS_FRESH_S`` seconds, whichever comes first."""
        key = self.db.changes()
        now = time.monotonic()
        with self._cards_lock:
            c = self._cards_cache
            if c is not None and c[0] == key and now - c[1] < self.CARDS_FRESH_S:
                return c[2]
            self._local.memo = {}
            try:
                rc = self._round()
                out = [self.card(p["id"], rc) for p in self.ordered_active()]
            finally:
                self._local.memo = None
            self._cards_cache = (key, now, out)
            return out

    def shared_rows(self) -> Dict[str, Any]:
        """The shared printers now (item 9): which project each prints for, with % and finish time. Printing for a
        project first (least time left first), then waiting to be cleared; the rest only counted."""
        m = self.jobs.manager
        cfgs = m.configs
        pool = sorted(x for x in self.pool() if x in cfgs)
        dead = ",".join("?" * len(DEAD_JOB))
        live: Dict[str, Dict[str, Any]] = {}
        for r in self.db.all(f"SELECT pp.printer_id, p.id AS project_id, p.name AS project, pt.name AS part "
                             f"FROM project_plates pp JOIN jobs j ON j.id = pp.job_id "
                             f"JOIN project_parts pt ON pt.id = pp.part_id JOIN projects p ON p.id = pt.project_id "
                             f"WHERE pp.cleared_at IS NULL AND j.outcome IS NULL AND j.state NOT IN ({dead}) "
                             f"ORDER BY pp.job_id", DEAD_JOB):
            live[r["printer_id"]] = dict(r)
        waiting = {w["printer_id"]: w for w in self.waiting_to_be_cleared()}
        racks = {r["id"]: r["name"] for r in self.db.all("SELECT id, name FROM racks")}
        now = _now()
        rows: List[Dict[str, Any]] = []
        counts = {"other": 0, "idle": 0, "off": 0}
        for pid in pool:
            cfg = cfgs[pid]
            snap = m.snapshot(pid)
            st = snap.get("state")
            sv = getattr(st.value, "value", st.value) if st.known else None
            base = {"id": pid, "name": cfg.name, "rack": racks.get(cfg.rack_id or "", "")}
            w = waiting.get(pid)
            lp = live.get(pid)
            if w is not None:
                rows.append({**base, "state": "clear", "project": w["project"], "project_id": w["project_id"],
                             "part": w["part"], "pct": None, "finish": None, "left_s": None})
            elif snap.connection.value != "CONNECTED":
                counts["off"] += 1
            elif lp is not None and (sv in STARTED_STATES + (PrintState.PAUSED.value, PrintState.BUSY.value)):
                pr, rem = snap.get("progress_pct"), snap.get("remaining_s")
                left = max(0, int(rem.value)) if rem.known and rem.value is not None else None
                rows.append({**base, "state": "print", "project": lp["project"], "project_id": lp["project_id"],
                             "part": lp["part"],
                             "pct": max(0, min(100, round(float(pr.value)))) if pr.known and pr.value is not None else None,
                             "finish": _iso(now + timedelta(seconds=left)) if left is not None else None, "left_s": left})
            elif sv in BUSY_STATES:
                counts["other"] += 1
            else:
                counts["idle"] += 1
        rows.sort(key=lambda r: (r["state"] != "print", r["left_s"] if r["left_s"] is not None else 10 ** 9,
                                 r["name"].lower()))
        return {"rows": rows, "total": len(pool), **counts}

    def overview(self, project_id: int, days: int = 7) -> Dict[str, Any]:
        """Everything the Overview tab shows, read from the plates and jobs already stored."""
        p = self.require(project_id)
        rows = self.progress(project_id)
        target = sum(r["target"] for r in rows)
        good = sum(min(r["good"], r["target"]) for r in rows)
        progress = sum(r["progress"] for r in rows)
        plates = [dict(r) for r in self.db.all(
            "SELECT pp.*, pt.name AS part, f.file_id FROM project_plates pp JOIN project_parts pt ON pt.id = pp.part_id "
            "LEFT JOIN project_files f ON f.id = pp.project_file_id WHERE pt.project_id = ?", (project_id,))]
        judged = [x for x in plates if x["verdict"]]
        rejected = [x for x in judged if x["verdict"] == "rejected"]
        now = _now()
        local_now = now.astimezone()

        def accepted_between(a: datetime, b: datetime) -> int:
            return sum(x["parts_per_plate"] for x in judged if x["verdict"] == "accepted"
                       and (t := _parse(x["verdict_at"])) is not None and a <= t < b)

        last24 = accepted_between(now - timedelta(hours=24), now + timedelta(minutes=1))
        prev24 = accepted_between(now - timedelta(hours=48), now - timedelta(hours=24))
        # Accepted and Rejected parts per local day, the last ``days`` days (today so far last).
        today = local_now.date()
        per_day = []
        for i in range(days - 1, -1, -1):
            d = today - timedelta(days=i)
            ok = bad = 0
            for x in judged:
                t = _parse(x["verdict_at"])
                if t is not None and t.astimezone().date() == d:
                    if x["verdict"] == "accepted":
                        ok += x["parts_per_plate"]
                    else:
                        bad += x["parts_per_plate"]
            per_day.append({"date": d.isoformat(), "accepted": ok, "rejected": bad, "today": i == 0})
        first = next((i for i, d in enumerate(per_day) if d["accepted"] or d["rejected"]), len(per_day) - 1)
        per_day = per_day[first:]
        # Per part: progress and the share Rejected.
        by_part: Dict[int, List[Dict[str, Any]]] = {}
        for x in judged:
            by_part.setdefault(x["part_id"], []).append(x)
        parts = []
        for r in rows:
            j = by_part.get(r["id"], [])
            rej = sum(1 for x in j if x["verdict"] == "rejected")
            parts.append({**r, "rejected_pct": round(100 * rej / len(j)) if j else None})
        worst = max((q["rejected_pct"] or 0 for q in parts), default=0)
        for q in parts:
            q["worst"] = bool(worst and q["rejected_pct"] == worst and len(parts) > 1)
        # Per printer: plates and Rejected, the printers with Rejected plates first; blocks.
        blocked = self.blocked(active_only=False)
        names = {pid: c.name for pid, c in self.jobs.manager.configs.items()}
        part_names = {r["id"]: r["name"] for r in rows}
        per_printer: Dict[str, Dict[str, Any]] = {}
        for x in judged:
            e = per_printer.setdefault(x["printer_id"], {"printer_id": x["printer_id"], "plates": 0, "rejected": 0,
                                                         "name": names.get(x["printer_id"], x["printer_name"])})
            e["plates"] += 1
            e["rejected"] += 1 if x["verdict"] == "rejected" else 0
        for e in per_printer.values():
            e["blocked"] = sorted(part_names[pt] for pt, pid in blocked if pid == e["printer_id"] and pt in part_names)
        worst_printers = sorted((e for e in per_printer.values() if e["rejected"]),
                                key=lambda e: (-e["rejected"], -e["plates"], e["name"].lower()))[:5]
        clean = sum(1 for e in per_printer.values() if not e["rejected"])
        # Printers now.
        m = self.jobs.manager
        mine = self.project_printers(project_id)
        maint = {r["printer_id"] for r in self.db.all("SELECT printer_id FROM printer_maintenance")}
        ready = {r["printer_id"] for r in self.db.all("SELECT printer_id FROM printer_ready")}
        waiting_ids = {w["printer_id"] for w in self.waiting_to_be_cleared()}
        now_counts = {"printing": 0, "to_clear": 0, "cannot_start": 0, "off": 0, "idle": 0}
        cannot: List[Dict[str, Any]] = []
        for pid in mine:
            snap = m.snapshot(pid)
            st = snap.get("state")
            sv = getattr(st.value, "value", st.value) if st.known else None
            if pid in maint or snap.connection.value != "CONNECTED":
                now_counts["off"] += 1
            elif sv in BUSY_STATES:
                now_counts["printing"] += 1
            elif pid in waiting_ids:
                now_counts["to_clear"] += 1
            elif pid in ready and self.status.get(pid) is not None:
                now_counts["cannot_start"] += 1
                cannot.append({"name": names[pid], "why": self.status[pid]})
            else:
                now_counts["idle"] += 1
        reserved = {x for a in self.allocations(project_id) for x in self.printers_of(a)}
        # Material and time, from the sliced files' estimates.
        prof_cache: Dict[int, Tuple[float, float]] = {}

        def est(file_id: Optional[int]) -> Tuple[float, float]:
            if file_id is None:
                return 0.0, 0.0
            if file_id not in prof_cache:
                prof = (self.jobs.archive.get(file_id) or {}).get("profile") or {}
                grams = sum(float(f.get("used_g") or 0) for f in prof.get("filaments") or [])
                prof_cache[file_id] = (grams, float(prof.get("estimated_s") or 0))
            return prof_cache[file_id]

        printed = [x for x in plates if x["started_at"]]
        grams = sum(est(x["file_id"])[0] for x in printed)
        grams_bad = sum(est(x["file_id"])[0] for x in printed if x["verdict"] == "rejected")
        seconds = sum(est(x["file_id"])[1] for x in printed)
        materials = sorted({mt for x in printed for mt in ((self.jobs.archive.get(x["file_id"]) or {}).get("profile") or {})
                            .get("materials", [])} if printed else set())
        # Needs a person.
        no_verdict = sum(1 for x in plates if x["verdict"] is None and x["cleared_by"] == "system")
        to_clear = sum(1 for w in self.waiting_to_be_cleared() if w["project_id"] == project_id)
        missing = []
        types = sorted({self.printer_type(pid) for pid in mine} - {(None, None)}, key=lambda k: (str(k[0]), k[1] or 0))
        for r in rows:
            if r["paused"]:
                continue
            have = {(f["printer_key"], round(float(f["nozzle"] or 0), 2)) for f in self.approved_files(r["id"])}
            miss = [type_label(k, n) for k, n in types if k and n and (k, round(n, 2)) not in have]
            if miss:
                missing.append({"part": r["name"], "part_id": r["id"], "types": ", ".join(miss)})
        return {
            "forecast": self.forecast(project_id),
            "target": target, "good": good, "progress": progress, "left": max(0, target - good - progress),
            "pct_good": round(100 * good / target) if target else 0,
            "pct_progress": min(100 - (round(100 * good / target) if target else 0),
                                round(100 * progress / target) if target else 0),
            "last24": last24, "prev24": prev24,
            "plates_judged": len(judged), "plates_rejected": len(rejected),
            "rejected_parts": sum(x["parts_per_plate"] for x in rejected),
            "plates_auto": sum(1 for x in rejected if x["verdict_auto"]),
            "rejected_pct": round(100 * len(rejected) / len(judged)) if judged else None,
            "per_day": per_day, "parts": parts, "worst_printers": worst_printers, "clean_printers": clean,
            "now": now_counts, "cannot": cannot, "reserved": len(reserved), "from_pool": len(set(mine) - reserved),
            "grams": round(grams), "grams_rejected": round(grams_bad), "hours": round(seconds / 3600, 1),
            "per_good_g": round(grams / good) if good and grams else None,
            "per_good_s": round(seconds / good) if good and seconds else None, "materials": materials,
            "has_estimates": bool(grams or seconds),
            "needs": {"to_clear": to_clear, "no_verdict": no_verdict, "missing": missing, "cannot": len(cannot)},
        }

    # --- warnings and checks elsewhere -----------------------------------------------------------------
    def attention(self) -> List[Msg]:
        """Projects lines under Attention: types with no approved file, and ready printers that cannot start."""
        return [m for m, _href in self.attention_items()]

    def attention_items(self) -> List[tuple]:
        """The same lines, each with where to fix it: the part, the plate log or the printer (design review L9)."""
        out: List[tuple] = []
        if not self.enabled():
            return out
        held, pool, ordered = self._held(), self.pool(), self.ordered_active()
        for p in ordered:
            types = set()
            for pid in self.jobs.manager.configs:
                if p in self.projects_for(pid, held, pool, ordered):
                    k = self.printer_type(pid)
                    if k[0] and k[1]:
                        types.add(k)
            for pt in self.parts(p["id"]):
                if pt["paused"]:
                    continue
                have = {(f["printer_key"], round(float(f["nozzle"] or 0), 2)) for f in self.approved_files(pt["id"])}
                missing = sorted(type_label(k, n) for k, n in types if (k, round(n, 2)) not in have)
                if missing:
                    out.append((Msg("project.attn.no_file", project=p["name"], part=pt["name"], types=", ".join(missing)),
                                f"/projects/{p['id']}?tab=parts#part-{pt['id']}"))
        for r in self.db.all("SELECT p.id, p.name, COUNT(*) AS n FROM project_plates pp JOIN project_parts pt ON pt.id = pp.part_id "
                             "JOIN projects p ON p.id = pt.project_id WHERE p.state = 'active' AND pp.verdict IS NULL "
                             "AND pp.cleared_by = 'system' GROUP BY p.id ORDER BY p.name"):
            out.append((Msg("project.attn.no_verdict", project=r["name"], n=r["n"]),
                        f"/projects/{r['id']}?tab=plates&verdict=no_verdict"))
        cfgs = self.jobs.manager.configs
        for r in self.db.all("SELECT DISTINCT pp.printer_id FROM project_plates pp JOIN jobs j ON j.id = pp.job_id "
                             "WHERE pp.stopped_at IS NOT NULL AND pp.cleared_at IS NOT NULL AND pp.cleared_by <> 'system' "
                             "AND pp.verdict_auto = 1 AND j.outcome IS NULL AND j.state = 'START_OBSERVED'"):
            pid = r["printer_id"]
            if pid in cfgs and self.end_unseen(pid) is not None:
                out.append((Msg("project.attn.end_unseen", printer=cfgs[pid].name), "/?printer=" + quote(pid, safe="")))
        for pid, why in self.status.items():
            if pid in cfgs and why.key in ("project.st.filament", "project.st.no_file", "project.st.no_part"):
                out.append((Msg("project.attn.cannot_start", printer=cfgs[pid].name, reason=why.to_json()),
                            "/?printer=" + quote(pid, safe="")))  # the printer's own panel on Status
        return out
