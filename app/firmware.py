"""Firmware: overview, approved version and locally uploaded files (roadmap P6, operator 2026-11-24).

- The app never downloads firmware itself. An operator or administrator uploads the file they have fetched
  from
  the vendor. It is stored in ``data/firmware`` with SHA-256 and can be downloaded again to a USB stick or SD
  card
  for an update on the printer. The folder is not in the backup, because the files can be several GB.
- The administrator chooses the approved version per model (tested on a test printer). Each printer is shown
  as
  approved, older, newer (not tested) or unknown.
- ``LATEST`` is the latest known version from the vendor's download pages, with source and date. It is updated
  with the app, because the server has no internet.

Bambu Lab's terms for storing and sharing firmware files have not been cleared. The files must not be shared
further until that is done (docs/requirements.md).
"""
from __future__ import annotations

import hashlib
import re
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from app.auth import now_iso


@dataclass(frozen=True)
class Known:
    version: str
    released: str  # date from the vendor's page or the file name
    source: str
    note: str = ""  # text key (firmware.note.*), translated in the interface


BAMBU_SRC = "bambulab.com/en/support/firmware-download (lest 2026-11-24)"
PRUSA_SRC = "help.prusa3d.com/downloads/core-one-family (lest 2026-11-24)"

# The latest known version per model (as the app names them in app/models.py).
LATEST: Dict[str, Known] = {
    "P1S": Known("01.10.00.00", "2026-04-13", BAMBU_SRC, "firmware.note.p1_series"),
    "P1P": Known("01.10.00.00", "2026-04-13", BAMBU_SRC, "firmware.note.p1_series"),
    "P2S": Known("01.03.00.00", "2026-09-21", BAMBU_SRC),
    "H2S": Known("01.03.00.00", "2026-10-28", BAMBU_SRC),
    "H2C": Known("01.03.00.00", "2026-11-04", BAMBU_SRC, "firmware.note.h2c_two"),
    "H2D": Known("01.04.20.00", "2026-11-02", BAMBU_SRC),
    "X1C": Known("01.12.01.00", "2026-10-21", BAMBU_SRC),
    "CORE One": Known("8.0.2", "", PRUSA_SRC),
    "CORE One L": Known("8.0.2", "", PRUSA_SRC),
}

ALLOWED_EXT = (".zip", ".bbf", ".bin")
MAX_BYTES = 3 * 1024 ** 3  # Bambu packages are up to about 1.5 GB


def vkey(v: Optional[str]) -> Tuple[int, ...]:
    """"01.03.00.00" and "8.0.2+16182" → comparable numbers. An empty tuple when the version cannot be read.
    """
    if not v:
        return ()
    m = re.match(r"\s*v?(\d+(?:\.\d+)*)", str(v))
    return tuple(int(x) for x in m.group(1).split(".")) if m else ()


def compare(a: Optional[str], b: Optional[str]) -> Optional[int]:
    ka, kb = vkey(a), vkey(b)
    if not ka or not kb:
        return None
    n = max(len(ka), len(kb))
    ka, kb = ka + (0,) * (n - len(ka)), kb + (0,) * (n - len(kb))
    return (ka > kb) - (ka < kb)


def guess(filename: str) -> Dict[str, Optional[str]]:
    """Version and model from the vendor's file name, when possible. The operator can always correct it."""
    name = Path(filename).name
    out: Dict[str, Optional[str]] = {"version": None, "model": None}
    m = re.search(r"offline-ota-([a-z0-9-]+)_v(\d+\.\d+\.\d+\.\d+)", name, re.I)
    if m:
        out["version"] = m.group(2)
        out["model"] = {"p003": "P1S", "p2s": "P2S", "h2s": "H2S", "h2c": "H2C", "h2d": "H2D", "p001": "X1C"}.get(m.group(1).lower())
        return out
    m = re.search(r"^([A-Z0-9]+)_.*firmware_(\d+\.\d+\.\d+)\.bbf$", name, re.I)
    if m:
        out["version"] = m.group(2)
        out["model"] = {"COREONE": "CORE One", "COREONEL": "CORE One L"}.get(m.group(1).upper())
    return out


class FirmwareStore:
    def __init__(self, db: Any, folder: Path, audit: Any = None) -> None:
        self.db = db
        self.folder = Path(folder)
        self.audit = audit or (lambda *a, **k: None)

    # --- godkjent versjon --------------------------------------------------------------------
    def approved(self) -> Dict[str, Dict[str, str]]:
        return {r["model"]: dict(r) for r in self.db.all("SELECT * FROM firmware_approved")}

    def approve(self, model: str, version: str, user: str) -> None:
        version = version.strip()[:40]
        if not version:
            self.db.execute("DELETE FROM firmware_approved WHERE model = ?", (model,))
        else:
            self.db.execute("INSERT INTO firmware_approved (model, version, by_user, at) VALUES (?,?,?,?) "
                            "ON CONFLICT(model) DO UPDATE SET version=excluded.version, by_user=excluded.by_user, "
                            "at=excluded.at", (model, version, user, now_iso()))
        self.audit(user, "firmware_approved", model, version or "-")

    # --- filer ---------------------------------------------------------------------------------
    def files(self) -> List[Dict[str, Any]]:
        return [dict(r) for r in self.db.all("SELECT * FROM firmware_files ORDER BY model, id DESC")]

    def get(self, fid: int) -> Optional[Dict[str, Any]]:
        r = self.db.one("SELECT * FROM firmware_files WHERE id = ?", (fid,))
        return dict(r) if r else None

    def path(self, f: Dict[str, Any]) -> Path:
        return self.folder / f["stored"]

    def add(self, src: Path, filename: str, model: str, version: str, user: str) -> int:
        """Move an uploaded file into the store. The same content (SHA-256) is stored only once."""
        name = Path(filename).name[:200]
        if not name.lower().endswith(ALLOWED_EXT):
            raise ValueError("firmware.err.type")
        size = src.stat().st_size
        if size == 0 or size > MAX_BYTES:
            raise ValueError("firmware.err.size")
        h = hashlib.sha256()
        with open(src, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        digest = h.hexdigest()
        dup = self.db.one("SELECT id FROM firmware_files WHERE sha256 = ?", (digest,))
        if dup:
            src.unlink(missing_ok=True)
            return int(dup["id"])
        stored = f"{digest[:16]}{Path(name).suffix.lower()}"
        self.folder.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(self.folder / stored))
        cur = self.db.execute(
            "INSERT INTO firmware_files (model, version, name, stored, sha256, size, uploaded_by, at) VALUES (?,?,?,?,?,?,?,?)",
            (model, version.strip()[:40], name, stored, digest, size, user, now_iso()))
        self.audit(user, "firmware_uploaded", model, f"{version} {digest[:12]}")
        return int(cur.lastrowid)

    def delete(self, fid: int, user: str) -> bool:
        f = self.get(fid)
        if f is None:
            return False
        self.db.execute("DELETE FROM firmware_files WHERE id = ?", (fid,))
        if not self.db.one("SELECT 1 FROM firmware_files WHERE stored = ?", (f["stored"],)):
            self.path(f).unlink(missing_ok=True)
        self.audit(user, "firmware_deleted", f["model"], f"{f['version']} {f['sha256'][:12]}")
        return True


def status(current: Optional[str], approved: Optional[str]) -> str:
    """"approved", "older", "newer", "no_approved" or "unknown" for one printer."""
    if not current:
        return "unknown"
    if not approved:
        return "no_approved"
    c = compare(current, approved)
    if c is None:
        return "unknown"
    return "approved" if c == 0 else ("older" if c < 0 else "newer")
