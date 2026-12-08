"""Automatic slicing in the app (docs/features/slicing.md, part 4b).

The app talks to printfarm-slicer over HTTP. A slicing job (the table slice_jobs) goes through the states
queued → sent → slicing → done | failed. The result is put in the archive as a variant of the source file
(files.source_id), with the slicer, profiles and checksums in files.slice_info. Status and errors survive a
restart.

Profile choice (operator 2026-11-25): the slicer's system profiles, chosen per model, nozzle and material.
Custom profiles and default choices per model come in part 4d.
"""
from __future__ import annotations

import asyncio
import json
import zipfile
import logging
import os
import re
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

import httpx

from app.auth import now_iso
from app.i18n import Msg

log = logging.getLogger("printfarm.slicing")

OPEN = ("queued", "sent", "slicing")
POLL_S = 2.0
MATERIALS = ("PLA", "PETG", "ABS", "ASA", "TPU", "PA", "PC")
# Preferred filament profiles per vendor, in order. The first match that fits the printer is used.
FILAMENT_PREFS = {"bambu": ("Bambu {m} Basic", "Bambu {m}", "Generic {m}"),
                  "prusa": ("Prusament {m}", "Prusa Generic {m}", "Generic {m}")}
BED_TYPE = {"bambu": "Textured PEI Plate"}
# Models the slicer has no profile of its own for, and the profile they are sliced with. OrcaSlicer 2.5.2 has
# the Prusa XL with one head and with five, not with two: the XL 2T is a tool changer, so it uses the XL 5T
# profile (its start G-code picks up and parks the head), and a job from the app uses head 1 (operator
# 2026-12-06, not tried on a printer).
SLICER_MODEL = {"XL 2T": "XL 5T"}


def slicer_model(model: str) -> str:
    return SLICER_MODEL.get(model, model)


def _model_tags(model: str) -> List[str]:
    """How the slicer's profile names point at a model: "@CORE One", and "@Prusa XL 5T" for the XL family."""
    m = slicer_model(model).lower()
    return [f"@{m}", f"@prusa {m}"]


DEFAULTS_KEY = "slicer_defaults"


def load_defaults(db: Any) -> Dict[str, Any]:
    """Standardvalg per modell (del 4d): {"P1S": {"process": navn, "filament": {"PETG": navn}}}."""
    row = db.one("SELECT value FROM settings WHERE key = ?", (DEFAULTS_KEY,))
    try:
        return json.loads(row["value"]) if row else {}
    except ValueError:
        return {}


def save_defaults(db: Any, data: Dict[str, Any], user: str) -> None:
    db.execute("INSERT INTO settings (key, value, updated_at, updated_by) VALUES (?,?,?,?) "
               "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at, "
               "updated_by=excluded.updated_by", (DEFAULTS_KEY, json.dumps(data), now_iso(), user))


class SlicingError(Exception):
    def __init__(self, msg: Msg) -> None:
        self.msg = msg
        super().__init__(msg.key)


# The full OrcaSlicer with a web interface, when the operator runs one on the network (optional, not part of
# printfarm). Only the address is stored: the app links to it and never talks to it.
GUI_URL_KEY = "slicer_gui_url"


def load_gui_url(db: Any) -> str:
    row = db.one("SELECT value FROM settings WHERE key = ?", (GUI_URL_KEY,))
    return str(row["value"]) if row and row["value"] else ""


def save_gui_url(db: Any, url: str, user: str) -> str:
    """Stores the address, or clears it when empty. http or https with a host, and no login data in it."""
    url = (url or "").strip()
    if url:
        from urllib.parse import urlsplit
        try:
            parts = urlsplit(url)
            ok = (parts.scheme in ("http", "https") and bool(parts.hostname) and not parts.username
                  and not parts.password and parts.port != 0)
        except ValueError:
            ok = False
        if not ok or len(url) > 300 or any(c.isspace() or c in "\"'<>" for c in url):
            raise SlicingError(Msg("slicer.gui.err.url"))
    db.execute("INSERT INTO settings (key, value, updated_at, updated_by) VALUES (?,?,?,?) "
               "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at, "
               "updated_by=excluded.updated_by", (GUI_URL_KEY, url, now_iso(), user))
    return url


@dataclass
class SlicerConfig:
    url: str = ""
    key: str = ""

    @property
    def enabled(self) -> bool:
        return bool(self.url)

    @staticmethod
    def from_env() -> "SlicerConfig":
        return SlicerConfig(os.environ.get("PRINTFARM_SLICER_URL", "").rstrip("/"),
                            os.environ.get("PRINTFARM_SLICER_KEY", ""))


def orca_missing(exc: Exception) -> bool:
    """The slicer from ghcr.io answers 503 "orca_missing" until OrcaSlicer has been fetched and unpacked."""
    if not isinstance(exc, httpx.HTTPStatusError) or exc.response.status_code != 503:
        return False
    try:
        return exc.response.json().get("detail") == "orca_missing"
    except ValueError:
        return False


class SlicerClient:
    # The profile lists are kept for 5 minutes, and an empty answer not at all: a slicer service that had not
    # mounted its profiles yet when first asked must not leave the app without profiles until a restart
    # (hand trial of Projects, 2026-12-08).
    PROFILES_TTL_S = 300.0

    def __init__(self, cfg: SlicerConfig, transport: Optional[httpx.AsyncBaseTransport] = None,
                 clock=time.monotonic) -> None:
        self.cfg = cfg
        self.transport = transport
        self.clock = clock
        self._profiles: Dict[Tuple[str, str], Tuple[float, List[str]]] = {}

    def _client(self, timeout: float = 30.0) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=self.cfg.url, headers={"x-slicer-key": self.cfg.key}, timeout=timeout,
                                 transport=self.transport)

    async def health(self) -> Dict[str, Any]:
        async with self._client(5.0) as c:
            r = await c.get("/health")
            r.raise_for_status()
            return r.json()

    async def profiles(self, kind: str, printer: str = "") -> List[str]:
        k = (kind, printer)
        hit = self._profiles.get(k)
        if hit is not None and self.clock() - hit[0] < self.PROFILES_TTL_S:
            return hit[1]
        async with self._client() as c:
            r = await c.get("/profiles", params={"kind": kind, **({"printer": printer} if printer else {})})
            r.raise_for_status()
            names = list(r.json().get("names") or [])
        if names:
            self._profiles[k] = (self.clock(), names)
        else:
            self._profiles.pop(k, None)
        return names

    async def upload_profile(self, filename: str, data: bytes) -> Dict[str, Any]:
        async with self._client() as c:
            r = await c.post("/profiles", files={"file": (filename, data, "application/json")})
        if r.status_code in (400, 409):
            raise SlicingError(Msg(f"slice.profile.{r.json().get('detail', 'bad_profile')}"))
        r.raise_for_status()
        self._profiles.clear()  # new names must be included in the next lookup
        return r.json()

    async def submit(self, path: Path, name: str, fields: Dict[str, str]) -> str:
        async with self._client(300.0) as c:
            with open(path, "rb") as f:
                r = await c.post("/slice", data=fields, files={"model": (name, f, "application/octet-stream")})
            r.raise_for_status()
            return str(r.json()["id"])

    async def status(self, rid: str) -> Dict[str, Any]:
        async with self._client() as c:
            r = await c.get(f"/slice/{rid}")
            if r.status_code == 404:
                return {"state": "failed", "error": "lost"}
            r.raise_for_status()
            return r.json()

    async def result(self, rid: str, dest: Path) -> None:
        async with self._client(300.0) as c:
            async with c.stream("GET", f"/slice/{rid}/result") as r:
                r.raise_for_status()
                with open(dest, "wb") as out:
                    async for chunk in r.aiter_bytes():
                        out.write(chunk)

    async def project(self, rid: str, dest: Path) -> bool:
        """The OrcaSlicer project for a failed job (False when the service has none, for example an older
        service).
        """
        async with self._client(120.0) as c:
            async with c.stream("GET", f"/slice/{rid}/project") as r:
                if r.status_code == 404:
                    return False
                r.raise_for_status()
                with open(dest, "wb") as out:
                    async for chunk in r.aiter_bytes():
                        out.write(chunk)
        return True


# --- choice of profiles ---------------------------------------------------------------------------
def pick_printer(names: List[str], vendor: str, model: str, nozzle: float) -> Optional[str]:
    """The slicer's printer profile for the model and the nozzle. An ordinary nozzle before high flow (HF) when
    both exist.
    """
    nz = f"{nozzle:g}"
    want = ("Bambu Lab " if vendor == "bambu" else "Prusa ") + slicer_model(model)
    hits = [n for n in names if n.lower().startswith(want.lower() + " ") and re.search(rf"(^|\D){re.escape(nz)} nozzle", n)]
    hits.sort(key=lambda n: ("hf" in n.lower(), len(n)))
    return hits[0] if hits else None


def pick_process(names: List[str], model: str = "", nozzle: Optional[float] = None) -> Optional[str]:
    """The default process. The Prusa profiles do not say which printers they fit, so there the choice is made by
    name: "0.20mm SPEED @CORE One 0.4" before STRUCTURAL and other layer heights (OrcaSlicer 2.5.2). The XL
    family is written "0.20mm Speed @Prusa XL 5T 0.4".
    """
    if model and nozzle:
        tags = tuple(f"{t} {nozzle:g}" for t in _model_tags(model))
        own = [n for n in names if n.lower().endswith(tags)]
        for test in (lambda n: n.lower().startswith("0.20mm speed"), lambda n: n.lower().startswith("0.20mm structural"),
                     lambda n: n.startswith("0.20mm"), lambda n: True):
            hits = sorted(n for n in own if test(n))
            if hits:
                return hits[0]
    for test in (lambda n: n.startswith("0.20mm Standard"), lambda n: "0.20mm" in n and "standard" in n.lower(),
                 lambda n: "0.20mm" in n, lambda n: True):
        hits = sorted(n for n in names if test(n))
        if hits:
            return hits[0]
    return None


def pick_filament(names: List[str], vendor: str, material: str, model: str = "") -> Optional[str]:
    m = material.upper()
    if model and vendor == "prusa":
        # Prusa: "Prusament PLA @CORE One", not "… @CORE One L" or MK4S. The name must end with the model.
        # The XL family shares its filament profiles: "Prusament PLA @XL" and "Generic PLA @Prusa XL".
        tags = _model_tags(model) + (["@xl", "@prusa xl"] if slicer_model(model).startswith("XL") else [])
        for tag in tags:
            mine = [n for n in names if n.lower().endswith(tag) or re.search(re.escape(tag) + r" \d", n.lower())]
            picked = pick_filament(mine, vendor, material) if mine else None
            if picked:
                return picked
    for pref in FILAMENT_PREFS.get(vendor, ("Generic {m}",)):
        start = pref.format(m=m).lower()
        hits = sorted((n for n in names if n.lower().startswith(start) and not n.lower().startswith(start + "-")),
                      key=len)
        if hits:
            return hits[0]
    hits = sorted((n for n in names if re.search(rf"\b{re.escape(m)}\b", n.upper())), key=len)
    return hits[0] if hits else None


# --- tjenesten i appen ----------------------------------------------------------------------------
class SliceService:
    def __init__(self, db: Any, archive: Any, client: SlicerClient, *, vendor_of: Callable[[str], Optional[str]],
                 audit: Optional[Callable[..., None]] = None,
                 feature_on: Callable[[], bool] = lambda: True) -> None:
        self.db = db
        self.archive = archive
        self.client = client
        self.feature_on = feature_on  # Settings › Features: slicing can be switched off
        self.vendor_of = vendor_of  # modell → "bambu" | "prusa"
        self.audit = audit or (lambda *a, **k: None)
        self.on_done: Callable[[Dict[str, Any]], None] = lambda job: None  # the background queue (part 4c)
        self._has_model: Dict[str, bool] = {}  # sha256 → whether a sliced 3MF includes the model
        self._vendor: Dict[str, Optional[str]] = {}  # sha256 → the vendor a source 3MF project was made for
        self.last_error: Optional[Msg] = None
        self.exchange: Any = None  # app/domain/orca_exchange.Exchange, when the folder is set up
        self.mirror: Any = None  # app/domain/orca_mirror.Mirror: the archive shown in the full OrcaSlicer

    @property
    def enabled(self) -> bool:
        return self.client.cfg.enabled and self.feature_on()

    # --- kilder ------------------------------------------------------------------------------
    def has_model(self, f: Dict[str, Any]) -> bool:
        """A sliced Bambu 3MF (.gcode.3mf) usually includes the model (3D/Objects). Then it can be sliced again
        for another nozzle or model (tried with OrcaSlicer 2.5.2, 2026-11-25). Prusa's .gcode and .bgcode do
        not have it.
        """
        if (f.get("profile") or {}).get("format") != "bambu_3mf":
            return False
        key = f.get("sha256") or str(f.get("id"))
        if key not in self._has_model:
            self._has_model[key] = _zip_has_mesh(Path(f["stored_path"]))
        return self._has_model[key]

    def source_for(self, f: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        """The file a new slicing of ``f`` is to be made from: the source file it was sliced from, otherwise the
        file itself if the model is included. None when the file cannot be sliced again.
        """
        if (f.get("profile") or {}).get("format") == "source":
            return f
        if f.get("source_id"):
            src = self.archive.get(f["source_id"])
            if src is not None and not src.get("deleted_at") and Path(src["stored_path"]).exists():
                return src
        return f if self.has_model(f) else None

    def _keep_project(self, src: Dict[str, Any], model: str) -> bool:
        """A sliced 3MF as the source: keep the project's settings (supports, placement) when the vendor is the
        same. When the vendor changes the printer's own profiles are used, because Bambu's process settings do
        not fit a Prusa.
        """
        p = src.get("profile") or {}
        if p.get("format") == "source":
            # A 3MF project from OrcaSlicer or Bambu Studio carries its own process settings (layer height,
            # walls, infill, supports): they are kept when the project was made for the same vendor (operator
            # 2026-12-08: "the slicer settings follow the source file if possible").
            return self.project_vendor(src) == self.vendor_of(model)
        if p.get("format") != "bambu_3mf":
            return False
        from app.models import model_for_key
        mp = model_for_key(p.get("printer_key"))
        return mp is not None and mp.vendor == self.vendor_of(model)

    def project_vendor(self, src: Dict[str, Any]) -> Optional[str]:
        """The vendor a source 3MF project was made for ("bambu" | "prusa"), from its process settings, or None
        when the file has no such settings (an STL, or a 3MF without a slicer project)."""
        if not str(src.get("original_name", "")).lower().endswith(".3mf"):
            return None
        key = str(src.get("sha256") or src.get("id"))
        if key not in self._vendor:
            vendor = None
            try:
                with zipfile.ZipFile(src["stored_path"]) as z:
                    name = "Metadata/project_settings.config"
                    if name in z.namelist() and z.getinfo(name).file_size <= 8 * 1024 * 1024:
                        cfg = json.loads(z.read(name).decode("utf-8", "replace"))
                        text = " ".join(str(cfg.get(k) or "") for k in ("printer_model", "printer_settings_id",
                                                                        "inherits_group", "printer_vendor"))
                        if cfg.get("layer_height") is not None:
                            low = text.lower()
                            vendor = "bambu" if "bambu" in low else "prusa" if "prusa" in low else None
            except (zipfile.BadZipFile, OSError, ValueError, KeyError):
                vendor = None
            self._vendor[key] = vendor
        return self._vendor[key]

    # --- opprette ----------------------------------------------------------------------------
    def create(self, source_id: int, *, model: str, nozzle: float, material: str, user: str,
               keep_project: Optional[bool] = None, request_id: Optional[int] = None,
               process_from: Optional[str] = None, reuse: bool = True) -> int:
        """A slice job. ``process_from``: a process profile chosen for a project part. It is used as it is for a
        printer it fits; for another printer type its settings that can move are carried over to that type's own
        process profile (layer height, walls, shells, infill, supports; see ``TRANSFER`` in the slicing
        service). It wins over the settings in a source 3MF."""
        if not self.enabled:
            raise SlicingError(Msg("slice.err.not_configured"))
        src = self.archive.get(source_id)
        if src is None:
            raise SlicingError(Msg("file.err.not_found"))
        if (src.get("profile") or {}).get("format") != "source" and not self.has_model(src):
            raise SlicingError(Msg("slice.err.not_source"))
        process_from = (process_from or "").strip() or None
        if process_from:
            keep_project = False  # a chosen profile wins over the project's own settings (operator 2026-12-08)
        elif keep_project is None:
            keep_project = self._keep_project(src, model)
        if material.upper() not in MATERIALS:
            raise SlicingError(Msg("slice.err.material"))
        if self.vendor_of(model) is None:
            raise SlicingError(Msg("slice.err.model"))
        same = None if not reuse else self.db.one("SELECT id FROM slice_jobs WHERE source_id = ? AND model = ? AND nozzle = ? AND material = ? "
                           "AND IFNULL(process_from, '') = ? AND state IN ('queued','sent','slicing')",
                           (source_id, model, nozzle, material.upper(), process_from or ""))
        if same:
            # Already running: do not slice the same thing twice. A project part asks with reuse=False, since
            # each part follows its own slice jobs (code review 2026-12-08).
            return int(same["id"])
        ts = now_iso()
        cur = self.db.execute(
            "INSERT INTO slice_jobs (source_id, model, nozzle, material, printer_profile, process_profile, "
            "filament_profile, keep_project, state, request_id, created_by, created_at, updated_at, process_from) "
            "VALUES (?,?,?,?,'',NULL,'',?,'queued',?,?,?,?,?)",
            (source_id, model, float(nozzle), material.upper(), 1 if keep_project else 0, request_id, user, ts, ts,
             process_from))
        jid = int(cur.lastrowid)
        self.audit(user, "slice_requested", str(jid), f"{model} {nozzle:g} {material}")
        return jid

    def get(self, jid: int) -> Optional[Dict[str, Any]]:
        r = self.db.one("SELECT * FROM slice_jobs WHERE id = ?", (jid,))
        return dict(r) if r else None

    def for_source(self, source_id: int) -> List[Dict[str, Any]]:
        return [dict(r) for r in self.db.all("SELECT * FROM slice_jobs WHERE source_id = ? ORDER BY id DESC LIMIT 50",
                                             (source_id,))]

    def variants(self, source_id: int) -> List[Dict[str, Any]]:
        return [self.archive.get(r["id"]) for r in
                self.db.all("SELECT id FROM files WHERE source_id = ? AND deleted_at IS NULL ORDER BY id DESC", (source_id,))]

    def variant_for(self, source_id: int, model: str, nozzle: float, material: str) -> Optional[Dict[str, Any]]:
        r = self.db.one("SELECT result_id FROM slice_jobs WHERE source_id = ? AND model = ? AND nozzle = ? AND material = ? "
                        "AND state = 'done' AND result_id IS NOT NULL ORDER BY id DESC LIMIT 1",
                        (source_id, model, float(nozzle), material.upper()))
        return self.archive.get(r["result_id"]) if r else None

    def _set(self, jid: int, **cols: Any) -> None:
        cols["updated_at"] = now_iso()
        keys = ", ".join(f"{k} = ?" for k in cols)
        self.db.execute(f"UPDATE slice_jobs SET {keys} WHERE id = ?", (*cols.values(), jid))  # noqa: S608

    # --- the project for OrcaSlicer (docs/design/manual-slicing.md, A1) ----------------------
    def project_path(self, jid: int) -> Path:
        return Path(self.archive.files_dir) / "slice-projects" / f"{int(jid)}.3mf"

    def project_for(self, jid: int) -> Optional[Path]:
        p = self.project_path(jid)
        return p if p.is_file() and p.stat().st_size > 0 else None

    async def _fetch_project(self, job: Dict[str, Any]) -> None:
        """Keep the slicer's project for a failed job. Without it the file page offers the fallback."""
        dest = self.project_path(job["id"])
        dest.parent.mkdir(parents=True, exist_ok=True)
        tmp = dest.with_suffix(".part")
        try:
            if await self.client.project(job["remote_id"], tmp):
                tmp.replace(dest)
        except (httpx.HTTPError, OSError):
            log.info("Slicing: no project for slice job %s", job["id"], exc_info=True)
        finally:
            tmp.unlink(missing_ok=True)

    # --- sliced by hand (docs/design/manual-slicing.md, A2–A3) ------------------------------
    def attach_manual(self, jid: int, upload_path: Path, original_name: str, user: str) -> int:
        """A file the operator sliced in their own slicer, for a failed slice job. The file must fit the job's
        model, nozzle and material (a proven mismatch is refused with the reason; unknown is let through, since
        the file is checked against the printer again before it is sent). It goes into the archive as a
        variant of the source, and the slice job becomes done with it, so the queue finds it and goes on.
        Nothing is sent or started here. Returns the file's id.
        """
        job = self.get(jid)
        if job is None:
            raise SlicingError(Msg("file.err.not_found"))
        if job["state"] != "failed":
            raise SlicingError(Msg("slice.manual.err.not_failed"))
        problem = self.manual_problem(job, upload_path, original_name)
        if problem is not None:
            raise SlicingError(problem)
        src = self.archive.get(job["source_id"]) or {}
        fid = self.archive.add(upload_path, original_name, user, src.get("folder_id"))  # ArchiveError goes up
        f = self.archive.get(fid) or {}
        if fid == job["source_id"] or (f.get("source_id") and f["source_id"] != job["source_id"]):
            raise SlicingError(Msg("slice.manual.err.other_file"))
        ts = now_iso()
        info = {"slicer": "manual", "uploaded_by": user, "uploaded_at": ts, "slice_job": jid,
                "model": job["model"], "nozzle": job["nozzle"], "material": job["material"]}
        # Only one upload wins: the state changes from failed to done exactly once.
        if not self.db.execute("UPDATE slice_jobs SET state = 'done', result_id = ?, manual_by = ?, manual_at = ?, "
                               "updated_at = ? WHERE id = ? AND state = 'failed'", (fid, user, ts, ts, jid)).rowcount:
            raise SlicingError(Msg("slice.manual.err.not_failed"))
        self.db.execute("UPDATE files SET source_id = ?, slice_info = ? WHERE id = ?",
                        (job["source_id"], json.dumps(info), fid))
        self.audit(user, "slice_manual", str(jid), str(fid))
        self.sync_exchange()
        done = self.get(jid)
        if done:
            self.on_done(done)
        return fid

    def manual_problem(self, job: Dict[str, Any], path: Path, original_name: str) -> Optional[Msg]:
        """Why this file cannot stand in for the slice job, or None. A proven mismatch is a problem; unknown is
        not, since the file is checked against the printer again before it is sent.
        """
        from app.files.profile import MISMATCH, check, read_profile  # noqa: PLC0415  (avoids an import cycle)
        vendor = self.vendor_of(job["model"])
        if vendor is None:
            return Msg("slice.err.model")
        try:
            profile = read_profile(path, original_name)
        except Exception:  # noqa: BLE001  unreadable: the archive gives the reason when it is added
            return None
        if profile.format == "source":
            return Msg("slice.manual.err.not_sliced")
        verdict = check(profile, vendor=vendor, model=job["model"], printer_nozzle=job["nozzle"],
                        material=job["material"])
        if verdict.status == MISMATCH:
            return Msg("slice.manual.err.mismatch", reason=verdict.reasons[0].to_json())
        return None

    # --- the exchange folder with the full OrcaSlicer (docs/design/orca-gui.md, B2) ----------------
    def failed_recent(self, limit: int = 100) -> List[Dict[str, Any]]:
        """Failed slice jobs that nothing newer has replaced, newest first."""
        rows = self.db.all(
            "SELECT * FROM slice_jobs j WHERE state = 'failed' AND NOT EXISTS (SELECT 1 FROM slice_jobs n WHERE "
            "n.source_id = j.source_id AND n.model = j.model AND n.nozzle = j.nozzle AND n.material = j.material "
            "AND n.id > j.id) ORDER BY id DESC LIMIT ?", (int(limit),))
        return [dict(r) for r in rows]

    def sync_exchange(self) -> None:
        """Puts the projects of the failed slice jobs in the exchange folder and removes those no longer needed."""
        ex = self.exchange
        if ex is None or not ex.configured:
            return
        try:
            from app.domain.orca_exchange import wanted_projects  # noqa: PLC0415
            ex.sync_projects(wanted_projects(self, self.failed_recent()))
        except Exception:  # noqa: BLE001  the folder belongs to another container: never stop slicing for it
            log.info("Slicing: the exchange folder could not be updated", exc_info=True)

    def _fail(self, jid: int, code: str, detail: Optional[str] = None) -> None:
        self._set(jid, state="failed", error=code, detail=(detail or "")[:500] or None)
        self.sync_exchange()
        job = self.get(jid)
        if job:
            self.on_done(job)

    # --- bakgrunnen ----------------------------------------------------------------------------
    async def run(self) -> None:
        while True:
            try:
                await self.tick()
            except Exception:  # noqa: BLE001  slicing must never stop the app
                log.warning("Slicing: the round failed", exc_info=True)
            await asyncio.sleep(POLL_S)

    async def tick(self) -> None:
        if not self.enabled:
            return
        for row in self.db.all("SELECT * FROM slice_jobs WHERE state IN ('queued','sent','slicing') ORDER BY id"):
            job = dict(row)
            try:
                if job["state"] == "queued":
                    await self._send(job)
                else:
                    await self._follow(job)
                self.last_error = None
            except httpx.HTTPError as exc:
                # The service does not answer: the job waits and is retried. The app shows the reason.
                self.last_error = Msg("slice.err.orca_missing") if orca_missing(exc) else \
                    Msg("slice.err.unreachable", error=type(exc).__name__)
                return

    async def _send(self, job: Dict[str, Any]) -> None:
        vendor = self.vendor_of(job["model"]) or ""
        printer = pick_printer(await self.client.profiles("machine"), vendor, job["model"], job["nozzle"])
        if not printer:
            return self._fail(job["id"], "no_printer_profile", f"{job['model']} {job['nozzle']:g}")
        defaults = load_defaults(self.db).get(job["model"]) or {}
        processes = await self.client.profiles("process", printer)
        filaments = await self.client.profiles("filament", printer)
        process = None
        chosen_process = job.get("process_from") or None
        if chosen_process and chosen_process in processes:
            process, chosen_process = chosen_process, None  # it fits this printer: used as it is
        elif not job["keep_project"]:
            process = defaults.get("process") if defaults.get("process") in processes else \
                pick_process(processes, job["model"], job["nozzle"])
            if not process:
                return self._fail(job["id"], "no_process_profile", printer)
        chosen = (defaults.get("filament") or {}).get(job["material"])
        filament = chosen if chosen in filaments else pick_filament(filaments, vendor, job["material"], job["model"])
        if not filament:
            return self._fail(job["id"], "no_filament_profile", job["material"])
        src = self.archive.get(job["source_id"])
        if src is None or not Path(src["stored_path"]).exists():
            return self._fail(job["id"], "source_missing")
        fields = {"printer": printer, "filament": filament, "process": process or "",
                  "keep_project": "1" if job["keep_project"] else "0", "bed_type": BED_TYPE.get(vendor, ""),
                  "output": "3mf" if vendor == "bambu" else "gcode"}
        if chosen_process:
            fields["process_from"] = chosen_process  # its settings are carried over to ``process``
        rid = await self.client.submit(Path(src["stored_path"]), src["original_name"], fields)
        self._set(job["id"], state="sent", remote_id=rid, printer_profile=printer, process_profile=process,
                  filament_profile=filament)

    async def _follow(self, job: Dict[str, Any]) -> None:
        st = await self.client.status(job["remote_id"])
        state = st.get("state")
        if state in ("queued", "slicing"):
            if state == "slicing" and job["state"] != "slicing":
                self._set(job["id"], state="slicing")
            return
        if state == "failed":
            if st.get("project"):
                await self._fetch_project(job)
            return self._fail(job["id"], st.get("error") or "slicer_failed", st.get("detail"))
        if state != "done":
            return
        info_in = st.get("info") or {}
        if job.get("process_from") and job["process_from"] != job["process_profile"] \
                and info_in.get("process_from") != job["process_from"]:
            # A slicing service from before 1.0.11 ignores process_from: the file would have the defaults
            # without saying so.
            return self._fail(job["id"], "slicer_too_old", job["process_from"])
        name = st.get("result_name") or "resultat.gcode.3mf"
        src = self.archive.get(job["source_id"]) or {}
        out_name = variant_name(src.get("original_name") or "modell", job["model"], job["nozzle"], job["material"], name)
        tmpdir = Path(tempfile.mkdtemp(prefix="pf-slice-", dir=str(self.archive.files_dir)))
        try:
            tmp = tmpdir / "resultat"
            await self.client.result(job["remote_id"], tmp)
            fid = await asyncio.to_thread(self.archive.add, tmp, out_name, job["created_by"], src.get("folder_id"))
        except Exception as exc:  # noqa: BLE001  ArchiveError: the result does not pass the profile check
            msgs = getattr(exc, "messages", None)
            return self._fail(job["id"], "archive_refused", str(msgs[0]) if msgs else type(exc).__name__)
        finally:
            import shutil
            shutil.rmtree(tmpdir, ignore_errors=True)
        info = {"slicer": (st.get("info") or {}).get("slicer") or "OrcaSlicer", "printer": job["printer_profile"], "process": job["process_profile"],
                "filament": job["filament_profile"], "keep_project": bool(job["keep_project"]),
                "seconds": st.get("seconds"), "checksums": info_in.get("checksums", {}),
                "slice_job": job["id"]}
        if info_in.get("process_from"):
            info["process_from"] = info_in["process_from"]
            info["transferred"] = info_in.get("transferred") or {}
        self.db.execute("UPDATE files SET source_id = ?, slice_info = ? WHERE id = ?",
                        (job["source_id"], json.dumps(info), fid))
        self._set(job["id"], state="done", result_id=fid)
        self.audit(job["created_by"], "slice_done", str(job["id"]), str(fid))
        done = self.get(job["id"])
        if done:
            self.on_done(done)


def variant_name(source_name: str, model: str, nozzle: float, material: str, result_name: str) -> str:
    stem = re.sub(r"(\.gcode)?\.(stl|3mf|obj|step|stp)$", "", Path(source_name).name, flags=re.I)
    stem = re.sub(r" – .+ \d+(\.\d+)? mm [A-Z]+$", "", stem)  # the source is itself a variant: not two labels
    ext = ".gcode.3mf" if result_name.lower().endswith(".gcode.3mf") else Path(result_name).suffix or ".gcode"
    return f"{stem} – {model} {nozzle:g} mm {material.upper()}{ext}"


def _zip_has_mesh(path: Path) -> bool:
    """Does the 3MF file have an object with geometry (vertices) in the 3D/ folder?"""
    import zipfile
    try:
        with zipfile.ZipFile(path) as z:
            for info in z.infolist():
                if info.filename.startswith("3D/") and info.filename.endswith(".model"):
                    with z.open(info) as fh:
                        while True:
                            chunk = fh.read(1 << 16)
                            if not chunk:
                                break
                            if b"<vertex" in chunk:
                                return True
    except (OSError, zipfile.BadZipFile, KeyError):
        return False
    return False
