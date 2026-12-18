"""Quality records (docs/features/quality-records.md, design in docs/design/quality-records.md).

An operator ticks **Quality record (qualify this file)** in the print dialog. The job then gets a record: a
folder of its own with the telemetry of the whole print, an end-of-print camera still, a byte-exact copy of the
sliced file with its SHA-256, the printer's identity, and, after a person has inspected the part, an HTML report
(app/domain/record_report.py). An Approved record makes the file (its SHA-256) *Qualified* for its process
(model, nozzle, material, plate).

The idea and the first version came from a contribution by Grabbarne (pull request 1); the feature was then built
into printfarm as an optional feature.

The name is "record" in code, addresses and tables: ``quality.py`` holds the slicer's print-quality intents.

How it works:

- ``RecordService.run()`` is one asyncio loop, like ``TempHistory.run()``. It never hooks into the adapters or
  the job code: it reads the ``jobs`` table (``record = 1``, ``state``, ``outcome``) and ``manager.snapshot``.
  That keeps the change to the start path to one flag that travels like ``timelapse``.
- The feature is optional (Settings › Features). While it is off the loop rests: no new record is made, and only a
  recording that was already running is followed to its end.
- Every ``interval_s`` (default 10 s) it appends one row to ``raw/telemetry.csv`` and the full status to
  ``raw/status.jsonl`` for printers with a record in state ``armed`` or ``recording``. Rows are flushed at once
  and fsynced every 60 s and at the end, in a worker thread. An unknown value is an empty cell, never 0.
- States: ``armed`` (job made, not started) → ``recording`` (observed start) → ``awaiting_inspection``
  (outcome known, photo taken, record.json and SHA256SUMS written) → ``inspected``. A start that never happens
  gives ``abandoned``.
- The samples are never in SQLite (700 printers would give too many writes): the folder is the archive, the table
  is the index.

Nothing here may stop the app or touch a print: every error is logged, and a full disk stops the recording with
an Attention line.
"""
from __future__ import annotations

import asyncio
import csv
import errno
import hashlib
import json
import logging
import os
import re
import shutil
import time
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

log = logging.getLogger("printfarm.records")

FEATURE = "records"
STATES = ("armed", "recording", "awaiting_inspection", "inspected", "abandoned")
ACTIVE = ("armed", "recording")
VERDICTS = ("approved", "rejected", "failed")
OUTCOMES = ("FINISHED", "FAILED", "CANCELLED", "UNKNOWN")
# Defect categories (design 4.4), after the AMS7100 words used in the course material. Keys; texts in en.json.
DEFECTS = ("warping", "layer_shift", "stringing", "under_extrusion", "over_extrusion", "delamination",
           "surface", "supports", "dimension", "spaghetti", "contamination", "other")
# Job states where the start can no longer come for this job.
DEAD_JOB_STATES = ("CANCELLED", "REJECTED")
# Job states where a start was refused or not seen. The job can be retried, so the record is abandoned but comes
# back to life if the start is observed after all.
NOT_STARTED_STATES = ("NOT_STARTED",)
ARMED_MAX_S = 72 * 3600  # an armed record whose job never starts is closed after three days
GAP_WARN_S = 120.0
FSYNC_EVERY_S = 60.0
LOW_SPACE_BYTES = 2 * 1024 ** 3
PHOTO_RETRIES = 2
PHOTO_RETRY_S = 15.0

CSV_COLUMNS = (
    "time", "elapsed_s", "state", "stage", "progress_pct", "layer", "layer_total", "remaining_s",
    "nozzle_temp", "nozzle_target", "bed_temp", "bed_target", "chamber_temp",
    "nozzle2_temp", "nozzle2_target",
    "fan_part", "fan_aux", "fan_chamber", "fan_hotend",
    "speed_level", "speed_pct", "filament_source", "filament_type", "door_open", "wifi_dbm", "fresh",
)

# The parts of a report an export can leave out, in the order they stand in it (app/domain/record_report.py). The
# serial number is a part of its own inside the machine, and is off by default.
REPORT_PARTS = ("photo", "preview", "file", "machine", "serial", "temps", "graph", "events", "proof", "inspection")
DEFAULT_REPORT_PARTS = tuple(p for p in REPORT_PARTS if p != "serial")

# Settings › Quality records (design 7.4). Stored in the settings table; every one has a working default.
SETTINGS: Dict[str, Tuple[Any, Any, Any]] = {  # key -> (default, min, max)
    "interval_s": (10, 5, 60),
    "photo_delay_s": (20, 0, 120),
    "band_c": (5, 1, 20),
    "report_lang": ("", None, None),  # "" = the app's default language
    "site_name": ("", None, None),
    # The printer's serial number is stored masked unless an administrator turns this on (it identifies a machine).
    "serial_full": (False, None, None),
    # The parts ticked by default when a report is exported (record_report.PARTS), comma-separated.
    "export_parts": (",".join(DEFAULT_REPORT_PARTS), None, None),
}
SETTING_PREFIX = "records."

# --- small helpers -------------------------------------------------------------------------------------
def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def local_iso(ts: Optional[float] = None) -> str:
    """ISO time with the machine's offset, 24-hour clock (CSV and events)."""
    return datetime.fromtimestamp(ts if ts is not None else time.time()).astimezone().isoformat(timespec="seconds")


def parse_iso(s: Optional[str]) -> Optional[datetime]:
    if not s:
        return None
    try:
        d = datetime.fromisoformat(s)
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def ts_of(s: Optional[str]) -> Optional[float]:
    d = parse_iso(s)
    return d.timestamp() if d else None


_UNSAFE = re.compile(r'[^A-Za-z0-9._\-Ѐ-ӿ]+')


def safe_part(text: str, limit: int = 40) -> str:
    """A part of a folder name that works on Windows, USB sticks and Linux: no ``: \\ / * ? " < > |``, no
    control characters, no trailing dot or space, at most ``limit`` characters. Cyrillic letters are kept."""
    out = _UNSAFE.sub("-", text or "").strip(".- ")
    out = re.sub(r"-{2,}", "-", out)[:limit].rstrip(".- ")
    return out or "x"


def strip_ext(name: str) -> str:
    n = name
    for ext in (".gcode.3mf", ".bgcode", ".gcode", ".3mf"):
        if n.lower().endswith(ext):
            return n[: -len(ext)]
    return n


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def process_key(model: str, nozzle: Optional[float], material: str, plate: str) -> str:
    noz = f"{float(nozzle):g}" if nozzle else ""
    return "|".join([model or "", noz, (material or "").upper(), plate or ""])


def _num(v: Any) -> str:
    """A CSV cell: empty when unknown, never 0 for unknown; '.' as the decimal point."""
    if v is None:
        return ""
    if isinstance(v, bool):
        return "1" if v else "0"
    if isinstance(v, float):
        return f"{v:.2f}".rstrip("0").rstrip(".") if v == v else ""
    return str(v)


def _jsonable(v: Any) -> Any:
    if hasattr(v, "value") and v.__class__.__module__ == "app.domain.status":
        return v.value  # PrintState
    if hasattr(v, "to_dict"):
        return v.to_dict()
    if isinstance(v, (list, tuple)):
        return [_jsonable(x) for x in v]
    if isinstance(v, dict):
        return {str(k): _jsonable(x) for k, x in v.items()}
    return v


def mask_serial(serial: Optional[str]) -> str:
    """A serial number with only the first and last three characters left: enough to tell two printers apart."""
    if not serial:
        return ""
    return serial[:3] + "•" * max(0, len(serial) - 6) + serial[-3:] if len(serial) > 6 else "•" * len(serial)


def is_disk_full(exc: BaseException) -> bool:
    return isinstance(exc, OSError) and exc.errno in (errno.ENOSPC, errno.EDQUOT)


@dataclass
class _Open:
    """Files of a record that is being written to."""
    csv_f: Any
    status_f: Any
    writer: Any
    last_fsync: float
    last_sample: Optional[float] = None
    prev: Optional[Dict[str, Any]] = None


# --- the service -----------------------------------------------------------------------------------------
class RecordError(Exception):
    def __init__(self, key: str, **params: Any) -> None:
        super().__init__(key)
        self.key = key
        self.params = params


def _fsync_and_close(fds: List[int]) -> None:
    for fd in fds:
        try:
            os.fsync(fd)
        except OSError as exc:
            log.warning("Quality records: fsync failed (%s)", exc)
        finally:
            os.close(fd)


def _sync_off_loop(files: Tuple[Any, ...]) -> None:
    """Flush now, fsync in a worker thread: on a slow disk an fsync must not hold up the event loop (quality
    review 2026-12-11). The worker gets its own copies of the descriptors, so the files may be closed at once."""
    fds = []
    for f in files:
        try:
            f.flush()
            fds.append(os.dup(f.fileno()))
        except (OSError, ValueError):
            pass
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:  # no loop (a script, or shutdown): there is nothing to hold up
        _fsync_and_close(fds)
        return
    loop.run_in_executor(None, _fsync_and_close, fds)


class RecordService:
    def __init__(self, db: Any, manager: Any, *, records_dir: Path, camera: Any = None, hours: Any = None,
                 hms: Any = None, tr: Any = None, archive: Any = None, app_version: str = "",
                 feature_on: Callable[[], bool] = lambda: True, audit: Optional[Callable[..., None]] = None,
                 clock: Callable[[], float] = time.time, sleep: Callable[[float], Any] = asyncio.sleep,
                 tick_s: float = 1.0, photo_retry_s: float = PHOTO_RETRY_S) -> None:
        self.db = db
        self.manager = manager
        self.records_dir = Path(records_dir)
        self.camera = camera
        self.hours = hours
        self.hms = hms
        self.tr = tr
        self.archive = archive
        self.app_version = app_version
        self.feature_on = feature_on
        self._audit = audit or (lambda *a, **k: None)
        self.clock = clock
        self.sleep = sleep
        self.tick_s = tick_s
        self.photo_retry_s = photo_retry_s
        self._open: Dict[int, _Open] = {}
        self._finalising: Dict[int, "asyncio.Task[Any]"] = {}
        self._stopped: Dict[int, str] = {}  # record → why sampling stopped (disk full)
        self._resumed = False
        # Printers with a record that is armed or recording, kept by the loop: the tile mark reads it from memory.
        self.active: Dict[str, int] = {}
        # Set while the feature is off and nothing is left to follow: the loop then does nothing at all.
        self._resting = False
        # The feature switch as the loop last read it (the tiles read this instead of the database).
        self.on_now = False

    # --- settings ---------------------------------------------------------------------------------
    def setting(self, name: str) -> Any:
        default, lo, hi = SETTINGS[name]
        r = self.db.one("SELECT value FROM settings WHERE key = ?", (SETTING_PREFIX + name,))
        if r is None:
            return default
        raw = r["value"]
        if isinstance(default, bool):
            return raw == "1"
        if isinstance(default, int):
            try:
                v = int(float(raw))
            except ValueError:
                return default
            return max(lo, min(hi, v))
        return raw

    def settings(self) -> Dict[str, Any]:
        return {k: self.setting(k) for k in SETTINGS}

    def save_settings(self, values: Dict[str, Any], user: str) -> List[str]:
        """Save the settings that changed. Out-of-range numbers are refused (RecordError)."""
        changed = []
        for name, raw in values.items():
            if name not in SETTINGS:
                continue
            default, lo, hi = SETTINGS[name]
            if isinstance(default, bool):
                value = "1" if raw in (True, "1", "on", "true") else "0"
            elif isinstance(default, int):
                try:
                    n = int(str(raw).strip())
                except ValueError:
                    raise RecordError("record.err.setting_range", name=name, lo=lo, hi=hi)
                if not lo <= n <= hi:
                    raise RecordError("record.err.setting_range", name=name, lo=lo, hi=hi)
                value = str(n)
            else:
                value = str(raw or "").strip()[:80]
                if name == "report_lang" and value not in ("", "en", "uk"):
                    value = ""
                if name == "export_parts":
                    value = ",".join(p for p in REPORT_PARTS if p in value.split(","))
            old = self.db.one("SELECT value FROM settings WHERE key = ?", (SETTING_PREFIX + name,))
            if old is not None and old["value"] == value:
                continue
            if old is None and str(default if not isinstance(default, bool) else ("1" if default else "0")) == value:
                continue
            self.db.execute("INSERT INTO settings (key, value, updated_at, updated_by) VALUES (?,?,?,?) "
                            "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at, "
                            "updated_by = excluded.updated_by", (SETTING_PREFIX + name, value, utc_now(), user))
            changed.append(name)
        if changed:
            self._audit(user, "records_settings", None, ",".join(changed))
        return changed

    # --- reading ----------------------------------------------------------------------------------
    @staticmethod
    def _decode(r: Any) -> Dict[str, Any]:
        d = dict(r)
        d["defects"] = json.loads(d.get("defects") or "[]")
        d["warnings"] = json.loads(d.get("warnings") or "[]")
        return d

    def get(self, rid: int) -> Optional[Dict[str, Any]]:
        r = self.db.one("SELECT * FROM quality_records WHERE id = ?", (rid,))
        return self._decode(r) if r else None

    def require(self, rid: int) -> Dict[str, Any]:
        rec = self.get(rid)
        if rec is None:
            raise RecordError("record.err.not_found")
        return rec

    def for_job(self, job_id: int) -> Optional[Dict[str, Any]]:
        r = self.db.one("SELECT * FROM quality_records WHERE job_id = ?", (job_id,))
        return self._decode(r) if r else None

    def folder(self, rec: Dict[str, Any]) -> Path:
        p = (self.records_dir / rec["folder"]).resolve()
        if self.records_dir.resolve() not in p.parents:
            raise RecordError("record.err.not_found")  # never outside the records dir
        return p

    def list(self, *, printer: str = "", verdict: str = "", state: str = "", since: str = "", until: str = "",
             model: str = "", sha256: str = "", limit: int = 500) -> List[Dict[str, Any]]:
        where, params = ["1=1"], []
        if printer:
            where.append("printer_id = ?")
            params.append(printer)
        if model:
            where.append("model = ?")
            params.append(model)
        if verdict in VERDICTS:
            where.append("verdict = ?")
            params.append(verdict)
        elif verdict == "none":
            where.append("verdict IS NULL")
        if state in STATES:
            where.append("state = ?")
            params.append(state)
        if since:
            where.append("armed_at >= ?")
            params.append(since)
        if until:
            where.append("armed_at < ?")
            params.append(until)
        if sha256:
            where.append("file_sha256 = ?")
            params.append(sha256)
        rows = self.db.all(f"SELECT * FROM quality_records WHERE {' AND '.join(where)} ORDER BY id DESC LIMIT ?",
                           (*params, int(limit)))
        return [self._decode(r) for r in rows]

    def history(self, rid: int) -> List[Dict[str, Any]]:
        out = []
        for r in self.db.all("SELECT * FROM quality_record_verdicts WHERE record_id = ? ORDER BY id", (rid,)):
            d = dict(r)
            d["defects"] = json.loads(d["defects"] or "[]")
            out.append(d)
        return out

    def recording_printers(self) -> Dict[str, int]:
        """printer → record id, for printers with a record that is armed or recording (the tile mark). From memory:
        the loop keeps it, so a look at 1000 tiles costs nothing."""
        return self.active

    def export_defaults(self) -> List[str]:
        """The parts of the report ticked by default at an export (Settings › Quality records)."""
        return [p for p in REPORT_PARTS if p in str(self.setting("export_parts")).split(",")]

    def qualification_map(self) -> Dict[str, Dict[str, Any]]:
        """file SHA-256 → {state, id} (qualified / failed / revoked and the record it comes from), for the badges in
        Files: one read for the whole list, with the same order of precedence as ``qualification``."""
        rows = self.db.all("SELECT id, file_sha256, verdict, revoked_at FROM quality_records WHERE verdict IS NOT NULL "
                           "ORDER BY verdict_at DESC, id DESC")
        out: Dict[str, Dict[str, Any]] = {}
        for r in rows:
            sha, cur = r["file_sha256"], out.get(r["file_sha256"])
            if r["verdict"] == "approved" and not r["revoked_at"]:
                if cur is None or cur["state"] != "qualified":
                    out[sha] = {"state": "qualified", "id": int(r["id"])}
            elif cur is None:  # the newest verdict decides between failed and revoked
                out[sha] = {"state": "failed" if r["verdict"] in ("rejected", "failed") else "revoked",
                            "id": int(r["id"])}
        return out

    def to_inspect(self) -> List[Dict[str, Any]]:
        """Records waiting for an inspection, oldest first (Attention: Records to inspect)."""
        return [self._decode(r) for r in self.db.all(
            "SELECT * FROM quality_records WHERE state = 'awaiting_inspection' ORDER BY id")]

    def problems(self) -> List[Tuple[str, Dict[str, Any]]]:
        """(text key, params) for Attention: a recording that stopped, or little free space."""
        out: List[Tuple[str, Dict[str, Any]]] = []
        for rid, why in sorted(self._stopped.items()):
            rec = self.get(rid)
            if rec is not None:
                out.append(("record.attn.stopped", {"id": rid, "printer": rec["printer_name"], "why": why}))
        free = self.free_bytes()
        if free is not None and free < LOW_SPACE_BYTES and self.db.one(
                "SELECT 1 FROM quality_records LIMIT 1") is not None:
            out.append(("record.attn.low_space", {"gb": round(free / 1024 ** 3, 1)}))
        return out

    def free_bytes(self) -> Optional[int]:
        try:
            p = self.records_dir if self.records_dir.exists() else self.records_dir.parent
            return shutil.disk_usage(p).free
        except OSError:
            return None

    # --- creating a record ------------------------------------------------------------------------
    def _job(self, job_id: int) -> Optional[Dict[str, Any]]:
        r = self.db.one("SELECT * FROM jobs WHERE id = ?", (job_id,))
        if r is None:
            return None
        d = dict(r)
        try:
            d["profile"] = json.loads(d.get("profile") or "{}")
        except ValueError:
            d["profile"] = {}
        try:
            d["remote"] = json.loads(d["remote"]) if d.get("remote") else None
        except ValueError:
            d["remote"] = None
        return d

    def pending_jobs(self) -> List[int]:
        """Jobs sent with the record flag that have no record yet, and have not ended (a job that ended while the
        feature was off gets none when it is switched on again)."""
        return [int(r["id"]) for r in self.db.all(
            "SELECT j.id FROM jobs j LEFT JOIN quality_records q ON q.job_id = j.id "
            "WHERE j.record = 1 AND q.id IS NULL AND j.outcome IS NULL ORDER BY j.id")]

    def _folder_name(self, printer: str, job_name: str, when: float) -> str:
        lt = datetime.fromtimestamp(when)
        base = f"{lt:%Y}/{lt:%m}/{lt:%Y-%m-%d_%H-%M-%S}_{safe_part(printer)}_{safe_part(strip_ext(job_name))}"
        name, n = base, 1
        while (self.records_dir / name).exists() or self.db.one(
                "SELECT 1 FROM quality_records WHERE folder = ?", (name,)):
            n += 1
            name = f"{base}-{n}"
        return name

    def create_for_job(self, job_id: int) -> Optional[int]:
        """Make the record and its folder for a job sent with Quality record on. Returns the record id, or None when
        the job is gone. Copies the sliced file byte for byte and checks its SHA-256."""
        existing = self.for_job(job_id)
        if existing is not None:
            return existing["id"]
        job = self._job(job_id)
        if job is None:
            return None
        cfg = self.manager.configs.get(job["printer_id"])
        printer_name = (cfg.short_name or cfg.name) if cfg is not None else job["printer_name"]
        now = self.clock()
        folder = self._folder_name(printer_name, job["original_name"], now)
        root = self.records_dir / folder
        for sub in ("file", "raw", "photos", "report"):
            (root / sub).mkdir(parents=True, exist_ok=True)
        # The exact file: from the archive (the job keeps its path and hash).
        file_name = safe_part(job["original_name"], 120)
        copy_ok, copy_sha = False, None
        src = Path(job["stored_path"]) if job.get("stored_path") else None
        if src is not None and src.exists():
            dst = root / "file" / file_name
            shutil.copyfile(src, dst)
            copy_sha = sha256_file(dst)
            copy_ok = copy_sha == job["sha256"]
            (root / "file" / (file_name + ".sha256")).write_text(f"{copy_sha}  {file_name}\n", encoding="utf-8")
        nozzle = self._nozzle(job)
        material = self._material(job)
        snap_identity = self._identity(job["printer_id"])
        ts = utc_now()
        with self.db.transaction(immediate=True) as db:
            if db.one("SELECT 1 FROM quality_records WHERE job_id = ?", (job_id,)):
                return self.for_job(job_id)["id"]  # pragma: no cover  (one loop; kept for safety)
            cur = db.execute(
                "INSERT INTO quality_records (job_id, printer_id, printer_name, model, folder, state, armed_by, "
                "armed_at, file_id, file_sha256, file_name, nozzle, material, process_key, warnings) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (job_id, job["printer_id"], printer_name, job.get("printer_model") or (cfg.model if cfg else ""),
                 folder, "armed", job["created_by"], ts, job.get("file_id"), job["sha256"], job["original_name"],
                 nozzle, material, process_key(job.get("printer_model") or "", nozzle, material, ""),
                 json.dumps([] if copy_ok else ["file_copy"])))
            rid = int(cur.lastrowid)
        self._write_readme(root)
        self._write_thumbnail(job, root)
        self._event(root, "armed", by=job["created_by"], job=job_id, file=job["original_name"],
                    file_copy_ok=copy_ok)
        record_json: Dict[str, Any] = {"format": "printfarm-quality-record/1", "id": rid, "folder": folder,
                       "printfarm_version": self.app_version, "settings": self.settings(),
                       "file": {"name": job["original_name"], "copy": f"file/{file_name}" if copy_sha else None,
                                "sha256": job["sha256"], "copy_sha256": copy_sha, "size": job.get("size"),
                                "archive_id": job.get("file_id")},
                       "printer_at_start": snap_identity}
        self._write_json(root / "record.json", record_json)
        self._audit(job["created_by"], "record_armed", str(rid), f"job {job_id}")
        return rid

    def _nozzle(self, job: Dict[str, Any]) -> Optional[float]:
        try:
            r = self.manager.snapshot(job["printer_id"]).get("nozzle_diameter")
            if r.known and r.value:
                return float(r.value)
        except Exception:  # noqa: BLE001
            pass
        v = (job.get("profile") or {}).get("nozzle")
        return float(v) if v else None

    @staticmethod
    def _material(job: Dict[str, Any]) -> str:
        return (job.get("material_override") or job.get("material") or "").strip().upper()

    def _identity(self, pid: str) -> Dict[str, Any]:
        """Printer identity and set-up, now (design 6.4). The serial number is stored masked unless an administrator
        has turned on the full serial (Settings › Quality records)."""
        cfg = self.manager.configs.get(pid)
        out: Dict[str, Any] = {"id": pid}
        if cfg is not None:
            out.update({"name": cfg.name, "short_name": cfg.short_name, "rack_id": cfg.rack_id,
                        "position": cfg.position, "level": cfg.level, "vendor": cfg.vendor, "model": cfg.model,
                        "serial": (cfg.serial if self.setting("serial_full") else mask_serial(cfg.serial)) or None,
                        "serial_masked": not self.setting("serial_full"), "read_only": cfg.read_only})
        try:
            snap = self.manager.snapshot(pid)
            for k in ("firmware", "nozzle_diameter", "ams_units", "filament", "trays", "tray_k"):
                r = snap.get(k)
                out[k] = _jsonable(r.value) if r.known else None
        except Exception:  # noqa: BLE001
            pass
        if self.hours is not None:
            try:
                out["hours"] = self.hours.get(pid)
            except Exception:  # noqa: BLE001
                out["hours"] = None
        return out

    # --- files in the folder ----------------------------------------------------------------------
    @staticmethod
    def _write_json(path: Path, data: Dict[str, Any]) -> None:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        os.replace(tmp, path)

    def _read_json(self, root: Path) -> Dict[str, Any]:
        try:
            return json.loads((root / "record.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}

    # --- what the pages read (never the folder's path) ----------------------------------------------
    def data(self, rec: Dict[str, Any]) -> Dict[str, Any]:
        """record.json of a record ({} when it cannot be read)."""
        return self._read_json(self.folder(rec))

    def events(self, rec: Dict[str, Any], last: int = 0) -> List[Dict[str, Any]]:
        """raw/events.jsonl as a list, the last ``last`` only when given."""
        out: List[Dict[str, Any]] = []
        try:
            lines = (self.folder(rec) / "raw" / "events.jsonl").read_text(encoding="utf-8").splitlines()
        except OSError:
            return out
        for line in lines[-last:] if last else lines:
            try:
                e = json.loads(line)
            except ValueError:
                continue
            if isinstance(e, dict):
                out.append(e)
        return out

    def photos(self, rec: Dict[str, Any]) -> List[str]:
        d = self.folder(rec) / "photos"
        return sorted(p.name for p in d.glob("*") if p.is_file()) if d.exists() else []

    def reports(self, rec: Dict[str, Any]) -> List[int]:
        """The stored report versions, oldest first."""
        d = self.folder(rec) / "report"
        out = []
        for p in d.glob("QA-report-v*.html") if d.exists() else ():
            v = p.stem.rsplit("v", 1)[1]
            if v.isdigit():
                out.append(int(v))
        return sorted(out)

    def report_path(self, rec: Dict[str, Any], version: int) -> Optional[Path]:
        p = self.folder(rec) / "report" / f"QA-report-v{int(version)}.html"
        return p if p.is_file() else None

    def sums_ok(self, rec: Dict[str, Any]) -> Optional[bool]:
        """Whether the folder is as it was sealed (None before it is sealed)."""
        root = self.folder(rec)
        if not (root / "SHA256SUMS").exists():
            return None
        try:
            return not check_sums(root)
        except (OSError, ValueError):
            return False

    def _event(self, root: Path, kind: str, **data: Any) -> None:
        line = json.dumps({"time": local_iso(self.clock()), "event": kind, **data}, ensure_ascii=False, default=str)
        with open(root / "raw" / "events.jsonl", "a", encoding="utf-8") as f:
            f.write(line + "\n")

    @staticmethod
    def _write_readme(root: Path) -> None:
        # Windows line ends, so Notepad shows it well. open(newline=) and not write_text(newline=): Python 3.9.
        with open(root / "README.txt", "w", encoding="utf-8", newline="\r\n") as f:
            f.write(README)

    def _write_thumbnail(self, job: Dict[str, Any], root: Path) -> None:
        thumb = None
        if job.get("file_id") and self.archive is not None:
            f = self.archive.get(job["file_id"])
            if f and f.get("thumb_path") and Path(f["thumb_path"]).exists():
                thumb = Path(f["thumb_path"])
        if thumb is None and job.get("stored_path"):
            try:
                from app.files.profile import extract_thumbnail  # the slicer preview inside the file
                data = extract_thumbnail(Path(job["stored_path"]))
            except Exception:  # noqa: BLE001
                data = None
            if data:
                (root / "photos" / "thumbnail.png").write_bytes(data)
            return
        shutil.copyfile(thumb, root / "photos" / "thumbnail.png")

    def write_sums(self, root: Path) -> str:
        """SHA256SUMS: every file in the folder except itself, in the format ``sha256sum -c`` reads. Returns the
        hash of SHA256SUMS."""
        lines = []
        for p in sorted(root.rglob("*")):
            if p.is_file() and p.name != "SHA256SUMS" and not p.name.endswith(".tmp"):
                lines.append(f"{sha256_file(p)}  {p.relative_to(root).as_posix()}")
        data = ("\n".join(lines) + "\n").encode("utf-8")
        tmp = root / "SHA256SUMS.tmp"
        tmp.write_bytes(data)
        os.replace(tmp, root / "SHA256SUMS")
        return hashlib.sha256(data).hexdigest()

    # --- the loop ---------------------------------------------------------------------------------
    async def run(self) -> None:
        """Arm, follow, sample and finalise. Never raises into the app."""
        while True:
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001  quality records must never stop the app
                log.warning("Quality records: a round failed", exc_info=True)
            await self.sleep(self.tick_s)

    async def tick(self) -> None:
        on = self.on_now = bool(self.feature_on())
        if not on:
            # Off: nothing new is armed, and a recording already running is followed to its end. Once none is left
            # the loop rests and reads nothing until the feature is on again.
            if self._resting:
                return
            if not self._finalising and not self._open and self.db.one(
                    "SELECT 1 FROM quality_records WHERE state IN ('armed','recording') LIMIT 1") is None:
                self._resting = True
                self.active = {}
                return
        else:
            self._resting = False
        if not self._resumed:
            self._resume()
        for jid in self.pending_jobs() if on else ():
            try:
                await asyncio.to_thread(self.create_for_job, jid)
            except Exception as exc:  # noqa: BLE001
                log.warning("Quality record for job %s not made (%s)", jid, type(exc).__name__, exc_info=True)
                if is_disk_full(exc):
                    self._stopped[-jid] = "disk_full"
        self.follow()
        now = self.clock()
        interval = float(self.setting("interval_s"))
        active = self.db.all("SELECT * FROM quality_records WHERE state IN ('armed','recording') ORDER BY id")
        self.active = {r["printer_id"]: int(r["id"]) for r in active}
        for rec in active:
            rid = int(rec["id"])
            if rid in self._finalising or rid in self._stopped:
                continue
            op = self._open.get(rid)
            if op is None or op.last_sample is None or now - op.last_sample >= interval - 0.05:
                self.sample_one(dict(rec))

    def _resume(self) -> None:
        """After a restart: records that were recording go on, and the gap is marked."""
        self._resumed = True
        for rec in self.db.all("SELECT * FROM quality_records WHERE state = 'recording'"):
            try:
                self._event(self.records_dir / rec["folder"], "app_restart",
                            note="the app was restarted; no samples were taken while it was down")
            except OSError:
                log.warning("Quality record %s: folder missing at restart", rec["id"])

    def follow(self) -> None:
        """Move records with their job: observed start → recording; outcome → finalise; no start → abandoned."""
        recent = datetime.fromtimestamp(self.clock() - ARMED_MAX_S, timezone.utc).isoformat(timespec="seconds")
        for r in self.db.all("SELECT * FROM quality_records WHERE job_id IS NOT NULL AND (state IN ('armed','recording') "
                             "OR (state = 'abandoned' AND armed_at >= ?))", (recent,)):
            rec = self._decode(r)
            if rec["id"] in self._finalising:
                continue
            job = self._job(rec["job_id"])
            if job is None:
                if rec["state"] in ACTIVE:
                    self._set(rec["id"], state="abandoned", ended_at=utc_now())
                continue
            root = self.records_dir / rec["folder"]
            if rec["state"] == "abandoned":
                # A retried job can still start: the record comes back to life.
                if job["state"] == "START_OBSERVED" and job.get("outcome") is None and rec.get("outcome") is None:
                    self._set(rec["id"], state="recording", started_at=self._observed_at(job))
                    self._event(root, "start_observed_after_all")
                continue
            if job["state"] == "START_OBSERVED" and rec["state"] == "armed":
                started = self._observed_at(job)
                self._set(rec["id"], state="recording", started_at=started)
                self._event(root, "start_observed", marker=job.get("marker"), remote_name=job.get("remote_name"))
            if job.get("outcome"):
                if rec["state"] == "armed":  # started and ended between two rounds
                    self._set(rec["id"], state="recording", started_at=self._observed_at(job))
                self._start_finalise(rec["id"])
                continue
            if rec["state"] == "armed":
                age = self.clock() - (ts_of(rec["armed_at"]) or self.clock())
                if job["state"] in DEAD_JOB_STATES or job["state"] in NOT_STARTED_STATES or age > ARMED_MAX_S:
                    self._abandon(rec, job["state"])

    def _observed_at(self, job: Dict[str, Any]) -> str:
        r = self.db.one("SELECT at FROM job_events WHERE job_id = ? AND state = 'START_OBSERVED' ORDER BY id LIMIT 1",
                        (job["id"],))
        return r["at"] if r else utc_now()

    def _abandon(self, rec: Dict[str, Any], why: str) -> None:
        self._close(rec["id"])
        root = self.records_dir / rec["folder"]
        try:  # the folder first, then the state: whoever sees "abandoned" also sees a complete folder
            self._event(root, "abandoned", job_state=why, note="the start was never observed")
            data = self._read_json(root)
            data["abandoned"] = {"at": utc_now(), "job_state": why}
            self._write_json(root / "record.json", data)
            self.write_sums(root)
        except OSError:
            log.warning("Quality record %s: could not write the folder", rec["id"], exc_info=True)
        self._set(rec["id"], state="abandoned", ended_at=utc_now())

    def _set(self, rid: int, **values: Any) -> None:
        cols = ", ".join(f"{k} = ?" for k in values)
        self.db.execute(f"UPDATE quality_records SET {cols} WHERE id = ?", (*values.values(), rid))

    # --- sampling ---------------------------------------------------------------------------------
    def _opened(self, rec: Dict[str, Any]) -> _Open:
        op = self._open.get(rec["id"])
        if op is not None:
            return op
        raw = self.records_dir / rec["folder"] / "raw"
        raw.mkdir(parents=True, exist_ok=True)
        path = raw / "telemetry.csv"
        new = not path.exists() or path.stat().st_size == 0
        csv_f = open(path, "a", encoding="utf-8", newline="")
        writer = csv.writer(csv_f, lineterminator="\n")
        if new:
            writer.writerow(CSV_COLUMNS)
        status_f = open(raw / "status.jsonl", "a", encoding="utf-8")
        op = _Open(csv_f, status_f, writer, self.clock())
        self._open[rec["id"]] = op
        return op

    def _close(self, rid: int) -> None:
        op = self._open.pop(rid, None)
        if op is None:
            return
        _sync_off_loop((op.csv_f, op.status_f))
        for f in (op.csv_f, op.status_f):
            try:
                f.close()
            except (OSError, ValueError):
                pass

    def sample_one(self, rec: Dict[str, Any]) -> None:
        """One sample for one record: a CSV row, the full status, and events for what changed."""
        rid = rec["id"]
        try:
            op = self._opened(rec)
            now = self.clock()
            row, full, facts = self._read(rec, now)
            op.writer.writerow(row)
            op.csv_f.flush()
            op.status_f.write(json.dumps(full, ensure_ascii=False, default=str) + "\n")
            op.status_f.flush()
            self._changes(rec, op.prev, facts, now)
            op.prev = facts
            op.last_sample = now
            if now - op.last_fsync >= FSYNC_EVERY_S:
                _sync_off_loop((op.csv_f, op.status_f))
                op.last_fsync = now
        except OSError as exc:
            if is_disk_full(exc):
                self._stop_sampling(rid, "disk_full")
            else:
                log.warning("Quality record %s: sample not written (%s)", rid, exc)
        except Exception:  # noqa: BLE001
            log.warning("Quality record %s: sample failed", rid, exc_info=True)

    def _stop_sampling(self, rid: int, why: str) -> None:
        self._stopped[rid] = why
        self._close(rid)
        rec = self.get(rid)
        if rec is not None:
            warnings = rec["warnings"] + ([why] if why not in rec["warnings"] else [])
            self._set(rid, warnings=json.dumps(warnings))
        log.error("Quality record %s: recording stopped (%s). The print is not touched.", rid, why)

    def _read(self, rec: Dict[str, Any], now: float) -> Tuple[List[str], Dict[str, Any], Dict[str, Any]]:
        pid = rec["printer_id"]
        try:
            snap = self.manager.snapshot(pid)
            fresh = self.manager.freshness(pid).value == "FRESH"
            fields = {k: snap.get(k) for k in _status_fields()}
            conn = snap.connection.value
        except KeyError:
            snap, fresh, fields, conn = None, False, {}, "REMOVED"

        def val(k: str) -> Any:
            r = fields.get(k)
            if r is None or not r.known:
                return None
            v = r.value
            return v.value if hasattr(v, "value") and not isinstance(v, (int, float, str)) else v

        started = ts_of(rec.get("started_at")) or ts_of(rec["armed_at"]) or now
        fans = {f.get("key"): f for f in (val("fans") or ()) if isinstance(f, dict)}
        unit = None

        def fan(key: str) -> Any:
            nonlocal unit
            f = fans.get(key)
            if not f:
                return None
            if "pct" in f:
                unit = "pct"
                return f.get("pct")
            unit = "rpm"
            return f.get("rpm")

        noz = [n for n in (val("nozzles") or ()) if isinstance(n, dict)]
        n2 = noz[1] if len(noz) > 1 else {}
        fil = val("filament") if isinstance(val("filament"), dict) else None
        state = val("state")
        row = [
            local_iso(now), _num(round(now - started)), state or "", _num(val("stage")), _num(val("progress_pct")),
            _num(val("layer")), _num(val("layer_total")), _num(val("remaining_s")),
            _num(val("nozzle_temp")), _num(val("nozzle_target")), _num(val("bed_temp")), _num(val("bed_target")),
            _num(val("chamber_temp")), _num(n2.get("temp")), _num(n2.get("target")),
            _num(fan("part")), _num(fan("aux")), _num(fan("chamber")), _num(fan("hotend")),
            _num(val("speed_level")), _num(val("speed_pct")), (fil or {}).get("source") or "",
            (fil or {}).get("type") or "", _num(val("door_open")), _num(val("wifi_dbm")), "1" if fresh else "0",
        ]
        full = {"time": local_iso(now), "connection": conn, "fresh": fresh,
                "fields": {k: ({"known": True, "value": _jsonable(r.value)} if r.known else {"known": False})
                           for k, r in fields.items()}}
        if unit:
            full["fan_unit"] = unit
        errors = tuple(sorted((e.code if hasattr(e, "code") else str(e)) for e in (val("errors") or ())))
        facts = {"state": state, "errors": errors, "fresh": fresh,
                 "filament": ((fil or {}).get("source"), (fil or {}).get("type"), (fil or {}).get("color")),
                 "speed_level": val("speed_level"), "conn": conn, "fan_unit": unit,
                 "error_objs": [_jsonable(e) for e in (val("errors") or ())]}
        return row, full, facts

    def _changes(self, rec: Dict[str, Any], prev: Optional[Dict[str, Any]], cur: Dict[str, Any], now: float) -> None:
        root = self.records_dir / rec["folder"]
        if prev is None:
            self._event(root, "sampling", state=cur["state"], fresh=cur["fresh"],
                        interval_s=self.setting("interval_s"))
            if cur["fan_unit"]:
                self._meta(rec, fan_unit=cur["fan_unit"])
            if cur["errors"]:
                self._event(root, "errors", errors=self._error_texts(rec, cur))
            return
        if cur["state"] != prev["state"]:
            kind = "paused" if cur["state"] == "PAUSED" else "resumed" if prev["state"] == "PAUSED" else "state"
            self._event(root, kind, state=cur["state"], before=prev["state"])
        if cur["errors"] != prev["errors"]:
            if cur["errors"]:
                self._event(root, "errors", errors=self._error_texts(rec, cur))
            else:
                self._event(root, "errors_cleared")
        if cur["fresh"] != prev["fresh"]:
            self._event(root, "contact_back" if cur["fresh"] else "contact_lost", connection=cur["conn"])
        if cur["filament"] != prev["filament"] and prev["filament"] != (None, None, None):
            self._event(root, "filament_change", source=cur["filament"][0], type=cur["filament"][1],
                        color=cur["filament"][2])
        if cur["speed_level"] != prev["speed_level"] and prev["speed_level"] is not None:
            self._event(root, "speed_change", level=cur["speed_level"])

    def _error_texts(self, rec: Dict[str, Any], cur: Dict[str, Any]) -> List[Dict[str, Any]]:
        out = []
        lang = self._lang()
        for e in cur["error_objs"]:
            e = e if isinstance(e, dict) else {"code": str(e)}
            text = e.get("message")
            if not text and self.hms is not None:
                try:
                    text = self.hms.text(e.get("code", ""), lang, self.tr)
                except Exception:  # noqa: BLE001
                    text = None
            out.append({"code": e.get("code"), "text": text, "severity": e.get("severity")})
        return out

    def _meta(self, rec: Dict[str, Any], **values: Any) -> None:
        root = self.records_dir / rec["folder"]
        data = self._read_json(root)
        data.setdefault("telemetry", {}).update(values)
        self._write_json(root / "record.json", data)

    def _lang(self) -> str:
        lang = self.setting("report_lang")
        if lang in ("en", "uk"):  # "nb", saved before Norwegian was dropped (2026-12-18), gives the default
            return lang
        try:
            from app.i18n import DEFAULT_LANG
            return DEFAULT_LANG
        except Exception:  # noqa: BLE001  pragma: no cover
            return "en"

    # --- finalising -------------------------------------------------------------------------------
    def _start_finalise(self, rid: int) -> None:
        if rid in self._finalising:
            return
        task = asyncio.ensure_future(self.finalise(rid))
        self._finalising[rid] = task
        task.add_done_callback(lambda _t, rid=rid: self._finalising.pop(rid, None))

    async def finalise(self, rid: int) -> None:
        """The print has ended: last sample, photo, printer log, record.json, SHA256SUMS → awaiting inspection."""
        try:
            rec = self.require(rid)
            if rec["state"] not in ACTIVE:
                return
            job = self._job(rec["job_id"]) if rec["job_id"] else None
            root = self.records_dir / rec["folder"]
            if rid not in self._stopped:
                self.sample_one(rec)  # the state at the end
            self._event(root, "ended", outcome=(job or {}).get("outcome"))
            photo = await self._photo(rec, root)
            self._close(rid)
            await asyncio.to_thread(self._finish_files, rid, job, photo)
        except Exception:  # noqa: BLE001
            log.warning("Quality record %s: finalising failed", rid, exc_info=True)
            try:
                self._close(rid)
                self._set(rid, state="awaiting_inspection", ended_at=utc_now())
            except Exception:  # noqa: BLE001
                pass

    async def _photo(self, rec: Dict[str, Any], root: Path) -> str:
        """End-of-print still: wait the photo delay, try, retry twice. Returns 'ok' or the camera error key."""
        if self.camera is None:
            return "camera.err.unsupported"
        delay = float(self.setting("photo_delay_s"))
        if delay:
            await self.sleep(delay)
        err = "camera.err.unsupported"
        for attempt in range(1 + PHOTO_RETRIES):
            if attempt:
                await self.sleep(self.photo_retry_s)
            try:
                if hasattr(self.camera, "_cache"):
                    self.camera._cache.pop(rec["printer_id"], None)  # a fresh image, not one from the cache
                snap = await self.camera.snapshot(rec["printer_id"])
            except Exception as exc:  # noqa: BLE001
                log.info("Quality record %s: photo failed (%s)", rec["id"], type(exc).__name__)
                err = "camera.err.unreachable"
                continue
            if snap.data:
                ext = {"image/jpeg": "jpg", "image/png": "png", "image/svg+xml": "svg"}.get(snap.mime or "", "bin")
                (root / "photos" / f"end.{ext}").write_bytes(snap.data)
                self._event(root, "photo", name=f"photos/end.{ext}", attempt=attempt + 1, mime=snap.mime)
                return "ok"
            err = snap.error or "camera.err.unreachable"
            if err in ("camera.err.unsupported", "camera.err.liveview_off"):
                break  # trying again changes nothing
        self._event(root, "photo_missing", reason=err)
        return err

    def _finish_files(self, rid: int, job: Optional[Dict[str, Any]], photo: str) -> None:
        rec = self.require(rid)
        root = self.records_dir / rec["folder"]
        ended = (job or {}).get("ended_at") or utc_now()
        outcome = (job or {}).get("outcome") or "UNKNOWN"
        started = rec.get("started_at")
        self._copy_printer_log(rec, root, started, ended)
        data = self._read_json(root)
        summary = summarise(root / "raw" / "telemetry.csv", band=float(self.setting("band_c")),
                            interval_s=float(self.setting("interval_s")))
        warnings = [w for w in rec["warnings"] if w in ("file_copy", "disk_full")]
        warnings += summary.pop("warnings", [])
        if photo != "ok":
            warnings.append("photo_missing")
        if outcome == "UNKNOWN":
            warnings.append("end_not_seen")
        data.update({
            "state": "awaiting_inspection",
            "printer": {**(data.get("printer_at_start") or {}), "at_end": self._identity(rec["printer_id"])},
            "job": self._job_facts(job, rec),
            "project": self._project(job),
            "times": {"armed_at": rec["armed_at"], "observed_start": started, "ended_at": ended,
                      "duration_s": _span(started, ended), "planned_s": ((job or {}).get("profile") or {}).get("estimated_s")},
            "outcome": outcome,
            "photo_end": photo,
            "summary": summary,
            "warnings": sorted(set(warnings)),
            "proof": self._proof(rec, job, root),
        })
        self._write_json(root / "record.json", data)
        sums = self.write_sums(root)
        self._set(rid, state="awaiting_inspection", ended_at=ended, outcome=outcome, photo_end=photo,
                  warnings=json.dumps(sorted(set(warnings))), sums_sha256=sums)
        log.info("Quality record %s: ready for inspection (%s)", rid, outcome)

    def _copy_printer_log(self, rec: Dict[str, Any], root: Path, start: Optional[str], end: str) -> None:
        start = start or rec["armed_at"]
        rows = self.db.all("SELECT at, level, source, code, detail FROM event_log WHERE printer_id = ? AND at >= ? "
                           "AND at <= ? ORDER BY id", (rec["printer_id"], start, end))
        with open(root / "raw" / "printer-log.jsonl", "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(dict(r), ensure_ascii=False) + "\n")

    def _job_facts(self, job: Optional[Dict[str, Any]], rec: Dict[str, Any]) -> Dict[str, Any]:
        if job is None:
            return {"id": rec["job_id"], "file_name": rec["file_name"], "sha256": rec["file_sha256"]}
        prof = job.get("profile") or {}
        return {"id": job["id"], "file_name": job["original_name"], "sha256": job["sha256"], "size": job.get("size"),
                "archive_id": job.get("file_id"), "remote_name": job.get("remote_name"), "marker": job.get("marker"),
                "material": job.get("material"), "material_override": job.get("material_override"),
                "feeder": job.get("feeder"), "slots": job.get("slots"), "plate_param": prof.get("plate_param"),
                "planned_filaments": prof.get("filaments") or [], "nozzle_in_file": prof.get("nozzle"),
                "printer_key": prof.get("printer_key"), "format": prof.get("format"),
                "sent_by": job.get("created_by"), "sent_at": job.get("created_at"),
                "timelapse": bool(job.get("timelapse")), "outcome": job.get("outcome"), "ended_at": job.get("ended_at")}

    def _project(self, job: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
        if job is None:
            return None
        try:
            r = self.db.one("SELECT pp.*, p.name AS project_name, p.reference AS reference, pa.name AS part_name "
                            "FROM project_plates pp LEFT JOIN projects p ON p.id = pp.project_id "
                            "LEFT JOIN project_parts pa ON pa.id = pp.part_id WHERE pp.job_id = ?", (job["id"],))
        except Exception:  # noqa: BLE001  the projects tables differ between versions: leave it out
            return None
        return {k: r[k] for k in r.keys()} if r else None

    def _proof(self, rec: Dict[str, Any], job: Optional[Dict[str, Any]], root: Path) -> List[Dict[str, Any]]:
        """The checks in design 6.5. Each is ok True/False, or None when it does not apply. Never claimed when not
        done."""
        sha = rec["file_sha256"]
        out: List[Dict[str, Any]] = []
        copies = sorted(p for p in (root / "file").glob("*") if not p.name.endswith(".sha256"))
        copy_sha = sha256_file(copies[0]) if copies else None
        sidecar = None
        if copies:
            sc = copies[0].with_name(copies[0].name + ".sha256")
            if sc.exists():
                sidecar = sc.read_text(encoding="utf-8").split()[0]
        archive_sha = None
        if job and job.get("stored_path") and Path(job["stored_path"]).exists():
            archive_sha = sha256_file(Path(job["stored_path"]))
        ok1 = bool(copy_sha) and copy_sha == sha == sidecar and archive_sha in (None, sha)
        out.append({"key": "same_hash", "ok": ok1, "ref": f"file/{copies[0].name}.sha256" if copies else "",
                    "detail": {"archive": archive_sha, "copy": copy_sha, "sidecar": sidecar, "job": sha}})
        remote = (job or {}).get("remote_name") or ""
        out.append({"key": "name_hash", "ok": ("_pf" + sha[:8]) in remote if job else False,
                    "ref": "_pf" + sha[:8]})
        rem = (job or {}).get("remote") or {}
        size_ok = bool(rem) and rem.get("size") == (job or {}).get("size")
        out.append({"key": "size_confirmed", "ok": size_ok, "ref": f"{rem.get('size')} bytes" if rem else ""})
        observed = bool(job) and self.db.one(
            "SELECT 1 FROM job_events WHERE job_id = ? AND state = 'START_OBSERVED'", (job["id"],)) is not None
        out.append({"key": "marker_seen", "ok": observed, "ref": (job or {}).get("marker") or ""})
        cfg = self.manager.configs.get(rec["printer_id"])
        vendor = cfg.vendor if cfg else ""
        md5 = ((job or {}).get("profile") or {}).get("gcode_md5")
        out.append({"key": "md5_sent", "ok": (bool(md5) if vendor == "bambu" else None),
                    "ref": (md5[:8] if md5 else "") if vendor == "bambu" else "n/a"})
        out.append({"key": "sealed", "ok": True, "ref": "SHA256SUMS"})
        return out

    # --- inspection -------------------------------------------------------------------------------
    def verdict(self, rid: int, verdict: str, user: str, *, defects: Iterable[str] = (), note: str = "",
                lot: str = "", plate_type: str = "", source: str = "record") -> Dict[str, Any]:
        """Approved / Rejected / Failed (design 4.4). Rejected and Failed need a defect or a note. A print whose
        outcome is not FINISHED cannot be Approved. Each verdict and correction is kept, and writes a new report."""
        rec = self.require(rid)
        if rec["state"] not in ("awaiting_inspection", "inspected"):
            raise RecordError("record.err.not_ready")
        if verdict not in VERDICTS:
            raise RecordError("record.err.verdict")
        defects = [d for d in dict.fromkeys(defects) if d in DEFECTS]
        note = (note or "").strip()[:2000]
        if verdict == "approved" and rec.get("outcome") != "FINISHED":
            raise RecordError("record.err.not_finished")
        if verdict in ("rejected", "failed") and not defects and not note:
            raise RecordError("record.err.reason")
        plate_type = (plate_type or "").strip()[:60]
        lot = (lot or "").strip()[:80]
        ts = utc_now()
        key = process_key(rec["model"], rec["nozzle"], rec["material"], plate_type)
        with self.db.transaction(immediate=True) as db:
            db.execute(
                "UPDATE quality_records SET verdict = ?, defects = ?, note = ?, lot = ?, plate_type = ?, "
                "verdict_by = ?, verdict_at = ?, state = 'inspected', process_key = ? WHERE id = ?",
                (verdict, json.dumps(defects), note, lot, plate_type, user, ts, key, rid))
            db.execute(
                "INSERT INTO quality_record_verdicts (record_id, verdict, defects, note, by, at, source) "
                "VALUES (?,?,?,?,?,?,?)", (rid, verdict, json.dumps(defects), note, user, ts, source))
        self._audit(user, "record_verdict" if rec["verdict"] is None else "record_corrected", str(rid),
                    f"{rec['verdict'] or '-'} -> {verdict}")
        root = self.folder(rec)
        try:
            self._event(root, "inspection", verdict=verdict, by=user, defects=defects, note=note, lot=lot,
                        plate_type=plate_type, corrected_from=rec["verdict"])
        except OSError:
            pass
        self.write_report(rid)
        return self.require(rid)

    def default_verdict(self, rec: Dict[str, Any]) -> str:
        return "approved" if rec.get("outcome") == "FINISHED" else "failed"

    # --- report ----------------------------------------------------------------------------------------
    def write_report(self, rid: int) -> Path:
        """Write report/QA-report-v<n>.html (n goes up with each verdict; older ones are kept), update record.json
        and SHA256SUMS, and store the hash of SHA256SUMS. The report is complete and stands alone: the graph is
        SVG, the photos are inside the file, and the styles are in it."""
        from app.domain import record_report
        rec = self.require(rid)
        root = self.folder(rec)
        n = int(rec["report_version"]) + 1
        out = root / "report" / f"QA-report-v{n}.html"
        if out.exists():  # never overwritten
            raise RecordError("record.err.report_exists")
        data = self._read_json(root)
        data["inspection"] = {"verdict": rec["verdict"], "defects": rec["defects"], "note": rec["note"],
                              "lot": rec["lot"], "plate_type": rec["plate_type"], "by": rec["verdict_by"],
                              "at": rec["verdict_at"], "history": self.history(rid)}
        data["report_version"] = n
        data["process_key"] = rec["process_key"]
        self._write_json(root / "record.json", data)
        html = record_report.build(root, t=self._t(), lang=self._lang(), options=self._report_options(rec, n))
        out.parent.mkdir(exist_ok=True)
        with open(out, "w", encoding="utf-8", newline="\n") as f:
            f.write(html)
        sums = self.write_sums(root)
        self._set(rid, report_version=n, sums_sha256=sums)
        return out

    def preview_report(self, rid: int, parts: Optional[Iterable[str]] = None) -> str:
        """The report of the record as it is now, not stored (before the inspection)."""
        from app.domain import record_report
        rec = self.require(rid)
        return record_report.build(self.folder(rec), t=self._t(), lang=self._lang(),
                                   options=self._report_options(rec, 0, preview=True), parts=parts)

    def export_report(self, rid: int, version: int, parts: Iterable[str]) -> Optional[str]:
        """An extract of a stored report with the chosen parts only. It says that it is an extract and which stored
        version it comes from. None when that version is not there."""
        from app.domain import record_report
        rec = self.require(rid)
        p = self.report_path(rec, version)
        if p is None:
            return None
        stored = p.read_text(encoding="utf-8")
        return record_report.extract(stored, parts, t=self._t(), name=p.name, sha256=sha256_file(p))

    def _report_options(self, rec: Dict[str, Any], n: int, preview: bool = False) -> Dict[str, Any]:
        return {"record": rec, "version": n, "preview": preview, "site": self.setting("site_name"),
                "band_c": self.setting("band_c"), "app_version": self.app_version,
                "sums_sha256": rec.get("sums_sha256"), "history": self.history(rec["id"])}

    def _t(self) -> Callable[..., str]:
        lang = self._lang()
        if self.tr is not None:
            return lambda key, **p: self.tr.t(key, lang, **p)
        return lambda key, **p: key  # pragma: no cover  (the app always has a translator)

    def latest_report(self, rec: Dict[str, Any]) -> Optional[Path]:
        if not rec["report_version"]:
            return None
        return self.report_path(rec, rec["report_version"])

    def zip_folder(self, rec: Dict[str, Any], dest: Path, parts: Optional[Iterable[str]] = None) -> Path:
        """The folder as a zip. ``parts`` picks the sub-folders (ZIP_PARTS); record.json, README.txt and SHA256SUMS
        are always in it, so the files that are there can still be checked against SHA256SUMS."""
        root = self.folder(rec)
        name = Path(rec["folder"]).name
        keep = set(ZIP_PARTS if parts is None else [p for p in parts if p in ZIP_PARTS])
        with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as z:
            for p in sorted(root.rglob("*")):
                if not p.is_file() or p.name.endswith(".tmp"):
                    continue
                rel = p.relative_to(root)
                if len(rel.parts) > 1 and rel.parts[0] not in keep:
                    continue
                z.write(p, f"{name}/{rel.as_posix()}")
        return dest

    # --- qualification (design 4.6) ---------------------------------------------------------------
    def qualification(self, sha256: str, model: Optional[str] = None) -> Dict[str, Any]:
        """The file's state: qualified / failed / revoked / none, with the record it comes from. Computed from the
        records, so there is no second source of truth. A new SHA-256 has no records and is never qualified."""
        where, params = "file_sha256 = ? AND verdict IS NOT NULL", [sha256]
        if model:
            where += " AND model = ?"
            params.append(model)
        rows = [self._decode(r) for r in self.db.all(
            f"SELECT * FROM quality_records WHERE {where} ORDER BY verdict_at DESC, id DESC", params)]
        good = [r for r in rows if r["verdict"] == "approved" and not r["revoked_at"]]
        if good:
            return {"state": "qualified", "record": good[0], "at": good[0]["verdict_at"]}
        if rows and rows[0]["verdict"] in ("rejected", "failed"):
            return {"state": "failed", "record": rows[0], "at": rows[0]["verdict_at"]}
        revoked = [r for r in rows if r["verdict"] == "approved" and r["revoked_at"]]
        if revoked:
            return {"state": "revoked", "record": revoked[0], "at": revoked[0]["revoked_at"]}
        return {"state": "none", "record": None, "at": None}

    def qualified_files(self, *, model: str = "", material: str = "", folder: Optional[int] = None,
                        q: str = "") -> List[Dict[str, Any]]:
        where, params = ["verdict = 'approved'", "revoked_at IS NULL"], []
        if model:
            where.append("model = ?")
            params.append(model)
        if material:
            where.append("UPPER(material) = ?")
            params.append(material.upper())
        if q:
            where.append("file_name LIKE ?")
            params.append(f"%{q}%")
        out = []
        for r in self.db.all(f"SELECT * FROM quality_records WHERE {' AND '.join(where)} ORDER BY verdict_at DESC",
                             params):
            d = self._decode(r)
            f = self.archive.get(d["file_id"]) if (self.archive is not None and d["file_id"]) else None
            if folder is not None and (f is None or f.get("folder_id") != folder):
                continue
            d["file"] = f
            out.append(d)
        return out

    def revoke(self, rid: int, user: str, reason: str) -> None:
        reason = (reason or "").strip()[:500]
        if not reason:
            raise RecordError("record.err.revoke_reason")
        rec = self.require(rid)
        if rec["verdict"] != "approved" or rec["revoked_at"]:
            raise RecordError("record.err.not_qualified")
        self._set(rid, revoked_by=user, revoked_at=utc_now(), revoke_reason=reason)
        self._audit(user, "record_revoked", str(rid), reason)
        try:
            self._event(self.folder(rec), "revoked", by=user, reason=reason)
            self.write_sums(self.folder(rec))
        except OSError:
            pass

    def delete(self, rid: int, user: str) -> None:
        """Admin: the record leaves the list. Its folder is moved to <records dir>/deleted/, never erased."""
        rec = self.require(rid)
        if rec["state"] in ACTIVE:
            raise RecordError("record.err.active")
        src = self.folder(rec)
        if src.exists():
            dst = self.records_dir / "deleted" / rec["folder"]
            dst.parent.mkdir(parents=True, exist_ok=True)
            n = 1
            while dst.exists():
                n += 1
                dst = dst.with_name(f"{Path(rec['folder']).name}-{n}")
            shutil.move(str(src), str(dst))
        self.db.execute("DELETE FROM quality_records WHERE id = ?", (rid,))
        self._audit(user, "record_deleted", str(rid), rec["folder"])

    # --- the live graph ---------------------------------------------------------------------------
    def series(self, rec: Dict[str, Any], max_points: int = 2000) -> Dict[str, Any]:
        rows = read_telemetry(self.records_dir / rec["folder"] / "raw" / "telemetry.csv")
        step = max(1, len(rows) // max_points)
        pts = []
        for r in rows[::step]:
            # 7 and 8: the second nozzle (H2C, H2D), after the state so older readers keep their indexes
            pts.append([r["t"], r["nozzle_temp"], r["bed_temp"], r["chamber_temp"], r["nozzle_target"],
                        r["bed_target"], r["state"], r.get("nozzle2_temp"), r.get("nozzle2_target")])
        return {"points": pts, "n": len(rows)}

    def close(self) -> None:
        for rid in list(self._open):
            self._close(rid)


# The sub-folders a zip of the folder can leave out (the export's choice).
ZIP_PARTS = ("file", "raw", "photos", "report")


def _status_fields() -> Tuple[str, ...]:
    from app.domain.status import STATUS_FIELDS
    return STATUS_FIELDS


def _span(a: Optional[str], b: Optional[str]) -> Optional[int]:
    ta, tb = ts_of(a), ts_of(b)
    return int(tb - ta) if ta is not None and tb is not None else None


# --- telemetry maths (design 6.3) --------------------------------------------------------------------------
def read_telemetry(path: Path) -> List[Dict[str, Any]]:
    """The CSV as rows with numbers (None for an empty cell) and ``t`` as a UNIX time."""
    out: List[Dict[str, Any]] = []
    try:
        with open(path, encoding="utf-8", newline="") as f:
            for row in csv.DictReader(f):
                d: Dict[str, Any] = {}
                for k, v in row.items():
                    if k in ("time", "state", "filament_source", "filament_type") or k is None:
                        d[k] = v
                        continue
                    try:
                        d[k] = float(v) if v not in ("", None) else None
                    except ValueError:
                        d[k] = None
                d["t"] = ts_of(row.get("time"))
                if d["t"] is not None:
                    out.append(d)
    except OSError:
        pass
    return out


CHANNELS = (("nozzle", "nozzle_temp", "nozzle_target"), ("bed", "bed_temp", "bed_target"),
            ("chamber", "chamber_temp", None), ("nozzle2", "nozzle2_temp", "nozzle2_target"))


def summarise(path: Path, *, band: float = 5.0, interval_s: float = 10.0) -> Dict[str, Any]:
    rows = read_telemetry(path)
    out: Dict[str, Any] = {"samples": len(rows), "band_c": band, "channels": {}, "warnings": []}
    if not rows:
        out["warnings"].append("no_samples")
        return out
    printing = [r for r in rows if r["state"] == "PRINTING" and r.get("fresh") == 1.0]
    p_rows = [r for r in rows if r["state"] == "PRINTING"]
    out["printing_from"] = local_iso(p_rows[0]["t"]) if p_rows else None
    out["printing_to"] = local_iso(p_rows[-1]["t"]) if p_rows else None
    out["first"] = local_iso(rows[0]["t"])
    out["last"] = local_iso(rows[-1]["t"])
    for name, col, tcol in CHANNELS:
        vals = [r[col] for r in printing if r.get(col) is not None]
        if not vals:
            continue
        ch: Dict[str, Any] = {"min": round(min(vals), 1), "max": round(max(vals), 1),
                              "mean": round(sum(vals) / len(vals), 1), "n": len(vals)}
        if tcol:
            targets = [r[tcol] for r in printing if r.get(tcol)]
            if targets:
                tgt = max(set(targets), key=targets.count)
                ch["target"] = tgt
                reached = False
                inside = total = 0
                worst, worst_at = 0.0, None
                for r in printing:
                    v, t = r.get(col), r.get(tcol)
                    if v is None or not t:
                        continue
                    if not reached and abs(v - t) <= band:
                        reached = True
                    if not reached:
                        continue
                    total += 1
                    inside += abs(v - t) <= band
                    if t - v > worst:
                        worst, worst_at = t - v, r["t"]
                ch["within_pct"] = round(100.0 * inside / total, 1) if total else None
                ch["largest_drop"] = round(worst, 1)
                ch["largest_drop_at"] = local_iso(worst_at) if worst_at else None
                if worst_at is not None:
                    ch["largest_drop_s"] = _run_length(printing, col, tcol, worst_at, interval_s)
                if total and inside < total and (ch["within_pct"] or 0) < 95.0:
                    out["warnings"].append(f"target_not_held_{name}")
        out["channels"][name] = ch
    gaps = []
    prev = None
    for r in rows:
        if prev is not None and r["t"] - prev["t"] > GAP_WARN_S:
            gaps.append({"from": local_iso(prev["t"]), "to": local_iso(r["t"]), "s": int(r["t"] - prev["t"])})
        prev = r
    # Stale stretches (fresh = 0) longer than the limit count as gaps too.
    run = []
    for r in rows + [{"fresh": 1.0, "t": None}]:
        if r.get("fresh") == 0.0:
            run.append(r)
            continue
        if run and run[-1]["t"] - run[0]["t"] + interval_s > GAP_WARN_S:
            gaps.append({"from": local_iso(run[0]["t"]), "to": local_iso(run[-1]["t"]),
                         "s": int(run[-1]["t"] - run[0]["t"] + interval_s), "stale": True})
        run = []
    out["gaps"] = gaps
    if gaps:
        out["warnings"].append("gap")
    pauses = sum(1 for a, b in zip(rows, rows[1:]) if a["state"] != "PAUSED" and b["state"] == "PAUSED")
    paused_s = sum(b["t"] - a["t"] for a, b in zip(rows, rows[1:]) if a["state"] == "PAUSED")
    out["pauses"] = {"count": pauses, "total_s": int(paused_s)}
    if any(r["state"] in ("ERROR", "FAILED", "ATTENTION") for r in rows):
        out["warnings"].append("printer_error")
    return out


def _run_length(rows: List[Dict[str, Any]], col: str, tcol: str, at: float, interval_s: float) -> int:
    """How long the value stayed more than 1 °C under the target around the largest drop."""
    idx = next(i for i, r in enumerate(rows) if r["t"] == at)

    def low(r: Dict[str, Any]) -> bool:
        return r.get(col) is not None and bool(r.get(tcol)) and r[tcol] - r[col] > 1.0

    a = b = idx
    while a > 0 and low(rows[a - 1]):
        a -= 1
    while b < len(rows) - 1 and low(rows[b + 1]):
        b += 1
    return int(rows[b]["t"] - rows[a]["t"] + interval_s)


def check_sums(root: Path) -> List[str]:
    """Files whose hash does not match SHA256SUMS (empty = the folder is unchanged)."""
    bad = []
    for line in (root / "SHA256SUMS").read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        h, name = line.split("  ", 1)
        p = root / name
        if not p.exists() or sha256_file(p) != h:
            bad.append(name)
    return bad


README = """Quality record folder (printfarm)
=================================

This folder documents one print that was sent with "Quality record" turned on.
Nothing in it is ever overwritten. Corrections add a new report (QA-report-v2.html ...).

  record.json             everything except the samples: printer, job, file, times, outcome,
                          temperature summary, warnings, proof checks, inspection and its history
  file/                   a byte-exact copy of the sliced file that was sent, and its SHA-256
                          in a separate .sha256 file
  raw/telemetry.csv       one row per sample (empty cell = unknown, never 0; fresh=0 = old data)
  raw/status.jsonl        the printer's full status at every sample
  raw/events.jsonl        state changes, errors, pauses, filament changes, camera results
  raw/printer-log.jsonl   the app's own event log for this printer during the print (cross-check)
  photos/                 end photo (if a camera was reachable) and the slicer preview
  report/                 the reports (HTML: open in a browser, print or save as PDF there)
  SHA256SUMS              the SHA-256 of every file above

Check that nothing was changed
------------------------------
Linux / Raspberry Pi (in this folder):
    sha256sum -c SHA256SUMS
    cd file && sha256sum -c *.sha256

Windows (PowerShell, in this folder):
    Get-FileHash -Algorithm SHA256 file\\*
  or in a Command Prompt:
    certutil -hashfile "file\\<name>" SHA256
  and compare with the hash in file\\<name>.sha256 and in SHA256SUMS.

The hash of SHA256SUMS itself is stored in printfarm's database and printed on the report.
A zip exported without some of the sub-folders lists all files in SHA256SUMS; the ones left out
are reported as missing by sha256sum -c, and the others must still match.
"""
