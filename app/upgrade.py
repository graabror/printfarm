"""Safe updates.

- **Copy before migration:** when a new version meets an older database, the database and the key file are
  copied to
  ``backups/pre-upgrade-<time>-s<from>-s<to>/`` before anything is changed. The folder is made for a rollback
  by hand:
  stop the service, copy the two files back and install the previous version. The last five are kept.
- **No destructive downgrade:** an older version that meets a newer database does not start. It says which
  version the database is from, and which copy fits the older version.
- **Version mark:** the database remembers which app version last started it (``settings``: ``app.version``).
"""
from __future__ import annotations

import json
import logging
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from app.db import SCHEMA

log = logging.getLogger("printfarm.upgrade")

KEEP = 5
PREFIX = "pre-upgrade-"
VERSION_KEY = "app.version"
FREE_MARGIN = 50 * 1024 * 1024


class SchemaTooNew(RuntimeError):
    """The database is from a newer version than this one. The message is worded for the operator (log and console)."""

    def __init__(self, db_schema: int, info: Dict[str, Any]) -> None:
        self.db_schema = db_schema
        self.info = info
        need = info.get("version") or f"schema {db_schema}"
        lines = [f"The database is from a newer version of printfarm ({need}, schema {db_schema}). "
                 f"This version only knows schema {len(SCHEMA)} and does not start, so nothing is damaged.",
                 "Install the newer version again, or roll back the database:"]
        copies = info.get("copies") or []
        if copies:
            c = copies[0]
            lines.append(f"  The backup from before the update fits this version: {c['path']}")
            lines.append("  Stop the service, copy printfarm.sqlite3 and secret.key from there to the data folder, and start again.")
        else:
            lines.append("  Found no backup from before the update that fits this version. See docs/operations/update.md.")
        super().__init__("\n".join(lines))


def schema_of(db_path: Path) -> int:
    if not Path(db_path).exists():
        return 0
    c = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    try:
        return int(c.execute("PRAGMA user_version").fetchone()[0])
    finally:
        c.close()


def recorded_version(db_path: Path) -> Optional[Dict[str, Any]]:
    """The app version that last started the database, or None (older databases do not have it)."""
    try:
        c = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        try:
            row = c.execute("SELECT value FROM settings WHERE key = ?", (VERSION_KEY,)).fetchone()
        finally:
            c.close()
        return json.loads(row[0]) if row else None
    except (sqlite3.Error, ValueError):
        return None


def copies(data_dir: Path) -> List[Dict[str, Any]]:
    """The copies from before updates, newest first."""
    folder = Path(data_dir) / "backups"
    out = []
    for p in sorted(folder.glob(PREFIX + "*"), reverse=True) if folder.is_dir() else []:
        if not p.is_dir():
            continue
        try:
            m = json.loads((p / "manifest.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        out.append({**m, "name": p.name, "path": str(p)})
    return out


def _prune(data_dir: Path, keep: int = KEEP) -> None:
    folder = Path(data_dir) / "backups"
    for p in sorted(folder.glob(PREFIX + "*"), reverse=True)[keep:]:
        if p.is_dir():
            shutil.rmtree(p, ignore_errors=True)


def snapshot(data_dir: Path, db_path: Path, key_file: Path, *, from_schema: int, app_version: str) -> Path:
    """Copy the database and key before migration. Raises OSError if that fails (then no migration is made).
    """
    folder = Path(data_dir) / "backups"
    folder.mkdir(parents=True, exist_ok=True)
    need = 2 * Path(db_path).stat().st_size + FREE_MARGIN
    if shutil.disk_usage(folder).free < need:
        raise OSError("too little free space for the backup before the update")
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    target = folder / f"{PREFIX}{stamp}-s{from_schema}-s{len(SCHEMA)}"
    partial = target.with_name(target.name + ".part")
    shutil.rmtree(partial, ignore_errors=True)
    partial.mkdir()
    try:
        src = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=30)
        dst = sqlite3.connect(partial / "printfarm.sqlite3")
        try:
            src.backup(dst)
            dst.execute("PRAGMA journal_mode = DELETE")
        finally:
            dst.close()
            src.close()
        if Path(key_file).exists():
            shutil.copy2(key_file, partial / "secret.key")
            (partial / "secret.key").chmod(0o600)
        old = recorded_version(db_path) or {}
        manifest = {"from_schema": from_schema, "to_schema": len(SCHEMA), "from_version": old.get("version"),
                    "to_version": app_version, "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        (partial / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
        partial.rename(target)
    except BaseException:
        shutil.rmtree(partial, ignore_errors=True)
        raise
    _prune(data_dir)
    return target


def prepare(data_dir: Path, db_path: Path, key_file: Path, app_version: str) -> Optional[Path]:
    """Run before the database is opened. Returns the copy that was taken, or None when no migration is waiting.
        Raises SchemaTooNew when the database is newer than this version.
    """
    current = schema_of(db_path)
    latest = len(SCHEMA)
    if current > latest:
        fitting = [c for c in copies(data_dir) if c.get("from_schema", 0) <= latest]
        raise SchemaTooNew(current, {"version": (recorded_version(db_path) or {}).get("version"), "copies": fitting})
    if current == 0 or current == latest:
        return None  # a new database, or nothing to migrate
    path = snapshot(data_dir, db_path, key_file, from_schema=current, app_version=app_version)
    log.warning("Updating the database from schema %s to %s. Backup before the update: %s", current, latest, path.name)
    return path


def record(db: Any, app_version: str) -> None:
    """Mark the database with the app version that started it (shown when an older version refuses to start).
    """
    value = json.dumps({"version": app_version, "schema": len(SCHEMA)})
    db.execute("INSERT INTO settings (key, value, updated_at, updated_by) VALUES (?,?,?,?) "
               "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
               (VERSION_KEY, value, datetime.now(timezone.utc).isoformat(timespec="seconds"), "system"))
