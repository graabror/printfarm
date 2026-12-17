"""Backup and restore (roadmap: before the user beta, item 4).

Decisions (operator 2026-11-24):
- Everything is included by default, but parts can be left out: **settings** (always), **history** (jobs,
  events, log, feedback, audit log) and **file archive** (print files and thumbnails).
- The encryption key for the printer codes can be included, encrypted with a passphrase (scrypt + Fernet).
  Automatic copies do not have the key: they are on the same machine as the key.
- Restore replaces everything: the file is checked first (version, checksums, content and counts), a
  backup of the current data is taken automatically, and the swap is made at the next start-up before the
  database is opened.
- An automatic copy every night, the latest 14 are kept. Nightly copies have settings and history. The file
  archive is
  included in a weekly copy (Sunday), and the latest 2 of those are kept. Otherwise the archive would be on
  the disk 14 times
  (review 2026-11-25, finding 10).

The format is one ZIP: ``manifest.json``, ``printfarm.sqlite3`` (snapshot via the SQLite backup API),
``files/…``, ``feedback/…`` and possibly ``key.enc``. Sessions are never included.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import shutil
import sqlite3
import tempfile
import time
import zipfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

FORMAT = "printfarm-backup"
FORMAT_VERSION = 1
SECTIONS = ("settings", "history", "files")
HISTORY_TABLES = ("job_events", "jobs", "operations", "event_log", "feedback", "audit_log")
ALWAYS_EMPTY = ("sessions",)
KEEP_AUTO = 14
KEEP_WEEKLY = 2
KEEP_PREUPDATE = 5  # the copies taken before an update from the app: the newest is the one a rollback uses
FREE_MARGIN = 200 * 1024 * 1024  # free space that must always remain after a copy
SCRYPT = {"n": 2 ** 15, "r": 8, "p": 1}
PENDING = "restore-pending"
# Every kind of copy the code writes; the start of the file name. Each has a text "backup.kind.<first word>"
# (tests/test_backup.py checks that every create(kind=...) in the code is listed here).
KINDS = ("auto", "weekly", "manual", "before-restore", "preimport", "preupdate")
_STAMP = re.compile(r"-(\d{8}-\d{6})\.zip$")


class BackupError(Exception):
    """The message is a text key (``backup.err.*``) shown to the operator."""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _kdf(passphrase: str, salt: bytes) -> bytes:
    k = Scrypt(salt=salt, length=32, **SCRYPT).derive(passphrase.encode("utf-8"))
    return base64.urlsafe_b64encode(k)


def schema_version(db_path: Path) -> int:
    """The schema version, or 0 when the database does not exist yet (a new installation being restored)."""
    if not Path(db_path).exists():
        return 0
    with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as c:
        return int(c.execute("PRAGMA user_version").fetchone()[0])


def _counts(db_path: Path) -> Dict[str, int]:
    out: Dict[str, int] = {}
    with sqlite3.connect(f"file:{db_path}?mode=ro", uri=True) as c:
        for t in ("printers", "users", "racks", "print_queues", "files", "jobs", "event_log", "feedback"):
            try:
                out[t] = int(c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0])  # noqa: S608 (fast liste)
            except sqlite3.Error:
                out[t] = 0
        try:
            out["deleted_files"] = int(c.execute("SELECT COUNT(*) FROM files WHERE deleted_at IS NOT NULL").fetchone()[0])
        except sqlite3.Error:
            pass
    return out


class Backups:
    def __init__(self, data_dir: Path, db_path: Path, key_file: Path, app_version: str = "") -> None:
        self.data_dir = Path(data_dir)
        self.db_path = Path(db_path)
        self.key_file = Path(key_file)
        self.app_version = app_version
        self.folder = self.data_dir / "backups"

    # --- lage -------------------------------------------------------------------------------
    def create(self, sections: Iterable[str] = SECTIONS, *, passphrase: Optional[str] = None,
               kind: str = "manual", live_db: Any = None) -> Path:
        sections = [s for s in SECTIONS if s in set(sections) | {"settings"}]
        self.folder.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        target = self.folder / f"{kind}-{stamp}.zip"
        self._check_space(sections)
        partial = target.with_suffix(".part")
        try:
            self._write(target, partial, sections, passphrase, kind, live_db)
        except BaseException:
            partial.unlink(missing_ok=True)  # no half files left after an error (finding 10)
            raise
        if kind in ("auto", "weekly", "preupdate"):
            self.prune()
        return target

    def _need_bytes(self, sections: List[str]) -> int:
        total = self.db_path.stat().st_size if self.db_path.exists() else 0
        folders = (["files"] if "files" in sections else []) + (["feedback"] if "history" in sections else [])
        for f in folders:
            d = self.data_dir / f
            if d.is_dir():
                total += sum(p.stat().st_size for p in d.rglob("*") if p.is_file())
        return total

    def _check_space(self, sections: List[str]) -> None:
        """The copy and the snapshot must fit, with a margin, before we begin (finding 10)."""
        need = 2 * self._need_bytes(sections) + FREE_MARGIN
        if shutil.disk_usage(self.folder).free < need:
            raise BackupError("backup.err.no_space")

    def _write(self, target: Path, partial: Path, sections: List[str], passphrase: Optional[str], kind: str,
               live_db: Any) -> None:
        with tempfile.TemporaryDirectory(dir=self.folder) as tmp:
            snap = Path(tmp) / "printfarm.sqlite3"
            self._snapshot(snap, live_db)
            # The copy inherits WAL from the app's database. Without the DELETE journal and an explicit close,
            # the changes would stay in a -wal file next to it, and not be included in the ZIP file.
            c = sqlite3.connect(snap)
            try:
                c.execute("PRAGMA journal_mode = DELETE")
                for t in ALWAYS_EMPTY + (HISTORY_TABLES if "history" not in sections else ()):
                    try:
                        c.execute(f"DELETE FROM {t}")  # noqa: S608 (fast liste)
                    except sqlite3.Error:
                        pass
                c.commit()
                c.execute("VACUUM")
            finally:
                c.close()
            manifest: Dict[str, Any] = {
                "format": FORMAT, "format_version": FORMAT_VERSION, "app_version": self.app_version,
                "schema_version": schema_version(snap), "created_at": _now(), "kind": kind,
                "sections": sections, "counts": _counts(snap), "files": {}, "key": None,
            }
            with zipfile.ZipFile(partial, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as z:
                z.write(snap, "printfarm.sqlite3")
                manifest["files"]["printfarm.sqlite3"] = _sha256(snap)
                if "files" in sections:
                    self._add_dir(z, self.data_dir / "files", "files", manifest)
                if "history" in sections:
                    self._add_dir(z, self.data_dir / "feedback", "feedback", manifest)
                if passphrase:
                    salt = os.urandom(16)
                    token = Fernet(_kdf(passphrase, salt)).encrypt(self.key_file.read_bytes().strip())
                    z.writestr("key.enc", token)
                    manifest["key"] = {"kdf": "scrypt", "salt": base64.b64encode(salt).decode(), **SCRYPT}
                z.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=1))
            partial.replace(target)

    def _snapshot(self, out: Path, live: Any) -> None:
        """Snapshot of the database. A separate read connection sees a consistent picture in WAL mode, without
        holding the app's lock while the whole database is copied (finding 33). The app's connection is used
        only if that fails.
        """
        dst = sqlite3.connect(out)
        try:
            try:
                src = sqlite3.connect(f"file:{self.db_path}?mode=ro", uri=True, timeout=30)
                try:
                    src.backup(dst, pages=1024)
                finally:
                    src.close()
            except sqlite3.Error:
                if live is None:
                    raise
                with live._lock:
                    live._conn.backup(dst)
        finally:
            dst.close()

    @staticmethod
    def _add_dir(z: zipfile.ZipFile, folder: Path, prefix: str, manifest: Dict[str, Any]) -> None:
        if not folder.is_dir():
            return
        for p in sorted(folder.rglob("*")):
            if p.is_file() and not p.name.startswith("."):
                name = f"{prefix}/{p.relative_to(folder).as_posix()}"
                z.write(p, name)
                manifest["files"][name] = _sha256(p)

    # --- list and clean-up ----------------------------------------------------------------------
    @staticmethod
    def stamp(p: Path) -> datetime:
        """When the copy was made, in local time: from the name (kind-YYYYmmdd-HHMMSS.zip), else the file's time."""
        m = _STAMP.search(p.name)
        if m:
            try:
                return datetime.strptime(m.group(1), "%Y%m%d-%H%M%S")
            except ValueError:
                pass
        return datetime.fromtimestamp(p.stat().st_mtime)

    def list(self) -> List[Dict[str, Any]]:
        """The copies, newest first. The newest is marked ``newest`` (operator 2026-12-09: it is never deleted
        without saying so)."""
        out: List[Dict[str, Any]] = []
        if not self.folder.is_dir():
            return out
        for p in sorted(self.folder.glob("*.zip"), key=lambda q: (self.stamp(q), q.name), reverse=True):
            info: Dict[str, Any] = {"name": p.name, "size": p.stat().st_size, "kind": p.name.split("-", 1)[0],
                                    "made": self.stamp(p), "newest": not out}
            try:
                with zipfile.ZipFile(p) as z:
                    m = json.loads(z.read("manifest.json"))
                info.update(created_at=m.get("created_at"), sections=m.get("sections", []),
                            key=bool(m.get("key")), counts=m.get("counts", {}), app_version=m.get("app_version"))
            except (zipfile.BadZipFile, KeyError, ValueError, OSError):
                info["broken"] = True
            out.append(info)
        return out

    def path(self, name: str) -> Optional[Path]:
        p = self.folder / name
        if "/" in name or "\\" in name or not name.endswith(".zip") or not p.is_file():
            return None
        return p

    def delete(self, name: str) -> int:
        """Delete one copy; returns the bytes freed. An unknown name is ``backup.err.gone``."""
        p = self.path(name)
        if p is None:
            raise BackupError("backup.err.gone")
        size = p.stat().st_size
        p.unlink()
        return size

    def older_than(self, cutoff: datetime, *, with_key: bool = False) -> Dict[str, Any]:
        """Which copies made before ``cutoff`` (local time) would be deleted, and which are kept and why: the newest
        copy is always kept, and a copy with a key only with ``with_key`` (operator 2026-12-09)."""
        items = self.list()
        old = [i for i in items if i["made"] < cutoff]
        newest = next((i for i in old if i["newest"]), None)
        keyed = [i for i in old if i.get("key") and not i["newest"]]
        delete = [i for i in old if not i["newest"] and (with_key or not i.get("key"))]
        return {"delete": delete, "bytes": sum(i["size"] for i in delete), "newest": newest, "keyed": keyed,
                "keyed_bytes": sum(i["size"] for i in keyed), "cutoff": cutoff}

    def prune(self, keep: int = KEEP_AUTO, keep_weekly: int = KEEP_WEEKLY) -> None:
        for pattern, n in (("auto-*.zip", keep), ("weekly-*.zip", keep_weekly), ("preupdate-*.zip", KEEP_PREUPDATE)):
            for p in sorted(self.folder.glob(pattern), reverse=True)[n:]:
                p.unlink(missing_ok=True)
        for p in self.folder.glob("*.part"):  # leftovers from an interruption (power cut in the middle of a copy)
            p.unlink(missing_ok=True)
        cutoff = time.time() - 86400
        for p in self.folder.glob("incoming-*.upload"):  # kontrollert, men aldri gjenopprettet (funn 46)
            try:
                if p.stat().st_mtime < cutoff:
                    p.unlink()
            except OSError:
                pass

    # --- check and restore -------------------------------------------------------------
    def inspect(self, zip_path: Path, passphrase: Optional[str] = None) -> Dict[str, Any]:
        """Check without changing anything: format, version, checksums and key. Returns a summary."""
        try:
            z = zipfile.ZipFile(zip_path)
        except (zipfile.BadZipFile, OSError) as exc:
            raise BackupError("backup.err.not_zip") from exc
        with z:
            try:
                m = json.loads(z.read("manifest.json"))
            except (KeyError, ValueError) as exc:
                raise BackupError("backup.err.no_manifest") from exc
            if m.get("format") != FORMAT or int(m.get("format_version", 0)) > FORMAT_VERSION:
                raise BackupError("backup.err.format")
            # Newer than the database here, or (new installation without a database) newer than this version
            # of the app
            from app.db import SCHEMA
            current = schema_version(self.db_path) if Path(self.db_path).exists() else len(SCHEMA)
            if int(m.get("schema_version", 0)) > current:
                raise BackupError("backup.err.newer")
            names = set(z.namelist())
            for name, digest in (m.get("files") or {}).items():
                if name not in names or not self._safe(name):
                    raise BackupError("backup.err.missing")
                h = hashlib.sha256()
                with z.open(name) as f:
                    for chunk in iter(lambda: f.read(1 << 20), b""):
                        h.update(chunk)
                if h.hexdigest() != digest:
                    raise BackupError("backup.err.checksum")
            key = None
            if m.get("key"):
                if not passphrase:
                    raise BackupError("backup.err.passphrase_needed")
                try:
                    salt = base64.b64decode(m["key"]["salt"])
                    key = Fernet(_kdf(passphrase, salt)).decrypt(z.read("key.enc"))
                except (InvalidToken, KeyError, ValueError) as exc:
                    raise BackupError("backup.err.passphrase") from exc
            with tempfile.TemporaryDirectory() as tmp:
                db = Path(tmp) / "db.sqlite3"
                db.write_bytes(z.read("printfarm.sqlite3"))
                secrets_ok = self._secrets_readable(db, key or self.key_file.read_bytes().strip())
        return {**m, "secrets_ok": secrets_ok, "key_included": key is not None, "_key": key}

    @staticmethod
    def _safe(name: str) -> bool:
        p = Path(name)
        return not p.is_absolute() and ".." not in p.parts

    @staticmethod
    def _secrets_readable(db: Path, key: bytes) -> Optional[bool]:
        """Can the key read the printer codes in the copy? None when the copy has no codes."""
        with sqlite3.connect(db) as c:
            try:
                row = c.execute("SELECT blob FROM printer_secrets LIMIT 1").fetchone()
            except sqlite3.Error:
                return None
        if row is None:
            return None
        token = row[0] if isinstance(row[0], bytes) else str(row[0]).encode()
        try:
            Fernet(key).decrypt(token)
            return True
        except (InvalidToken, ValueError):
            return False

    def stage(self, zip_path: Path, passphrase: Optional[str] = None, *, live_db: Any = None) -> Optional[Path]:
        """Check, take a backup of the current data, and unpack to ``restore-pending``.

        The swap itself is made by ``apply_pending`` at the next start-up, before the database is opened. On a
        new installation (no database yet, for example the first start in Docker) there is nothing to copy,
        and None is returned.
        """
        info = self.inspect(zip_path, passphrase)
        fresh = live_db is None and not Path(self.db_path).exists()
        safety = None if fresh else self.create(SECTIONS, kind="before-restore", live_db=live_db)
        pending = self.data_dir / PENDING
        if pending.exists():
            # restore.json first: a stop in here must not leave a half-cleared folder that the next start would put
            # in place of the files in use (Kvalitet, N6)
            (pending / "restore.json").unlink(missing_ok=True)
            shutil.rmtree(pending)
        pending.mkdir(parents=True)
        checked = set((info.get("files") or {}).keys())
        with zipfile.ZipFile(zip_path) as z:
            for name in z.namelist():
                # Only files listed in the manifest and checked with a checksum are unpacked (finding 18).
                if name not in checked or not self._safe(name):
                    continue
                dest = pending / name
                dest.parent.mkdir(parents=True, exist_ok=True)
                with z.open(name) as src, open(dest, "wb") as out:
                    shutil.copyfileobj(src, out)
        if info["_key"]:
            fd = os.open(str(pending / "secret.key"), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(info["_key"])
        (pending / "restore.json").write_text(json.dumps(
            {"staged_at": _now(), "sections": info["sections"], "safety_copy": safety.name if safety else None,
             "source_created_at": info.get("created_at")}, ensure_ascii=False))
        return safety


LOGIN_MODE_KEY = "access.login_mode"  # app/web/access.py
_MODES = ("off", "remote", "all")  # from the least to the most strict


def _login_mode(db_path: Path) -> Optional[str]:
    try:
        con = sqlite3.connect(str(db_path))
        try:
            row = con.execute("SELECT value FROM settings WHERE key = ?", (LOGIN_MODE_KEY,)).fetchone()
        finally:
            con.close()
    except sqlite3.Error:
        return None
    return row[0] if row and row[0] in _MODES else None


def _write_settings(db_path: Path, rows: Dict[str, str]) -> None:
    """Writes settings in a database that is not in use. An error goes up: a restore that cannot keep the stricter
    access must not go on without it. Without a write-ahead log, so all of it is in the one file that is moved."""
    con = sqlite3.connect(str(db_path))
    try:
        if con.execute("PRAGMA journal_mode = DELETE").fetchone()[0] != "delete":
            raise sqlite3.OperationalError("the restored database is in use")
        for key, value in rows.items():
            con.execute("INSERT INTO settings (key, value, updated_at, updated_by) VALUES (?,?,?,?) "
                        "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at, "
                        "updated_by = excluded.updated_by", (key, value, _now(), "restore"))
        con.commit()
    finally:
        con.close()


def _keep_login_mode(db_path: Path, before: Optional[str], env_mode: Optional[str] = None,
                     write: bool = True) -> Optional[Dict[str, Any]]:
    """A restore never makes logging in less strict without anyone noticing (security review of the login mode,
    LOW): the stricter of the current choice and the backup's is kept. With no choice saved in the app, the
    current mode is the one from PRINTFARM_REQUIRE_LOGIN (``env_mode``). Returns what happened when the backup's
    value was not kept, for the log; ``write=False`` only works that out."""
    restored = _login_mode(db_path)
    if before is None:
        if env_mode not in _MODES or restored is None:
            return None  # nothing saved on either side: the environment's value still applies
        before = env_mode
    if restored is not None and _MODES.index(restored) >= _MODES.index(before):
        return None
    if write:
        _write_settings(db_path, {LOGIN_MODE_KEY: before})
    return {"kept": before, "backup": restored or "none"}


REMOTE_KEY = "remote_access"  # app/web/access.py; no row means on
VPN_NETS_KEY = "access.vpn_nets"


def _access_rows(db_path: Path) -> Dict[str, str]:
    """Access from outside and the VPN's ranges, as they stand in a database; empty when it cannot be read."""
    try:
        con = sqlite3.connect(str(db_path))
        try:
            return {k: str(v) for k, v in con.execute("SELECT key, value FROM settings WHERE key IN (?, ?)",
                                                      (REMOTE_KEY, VPN_NETS_KEY))}
        finally:
            con.close()
    except sqlite3.Error:
        return {}


def _keep_access(db_path: Path, before: Dict[str, str], write: bool = True) -> Dict[str, str]:
    """A restore never opens access from outside that was closed, and never forgets a VPN's range: its devices would
    go straight in (farm-46). Returns what was kept against the backup, for the log; ``write=False`` only works
    that out."""
    after = _access_rows(db_path)
    keep: Dict[str, str] = {}
    if before.get(REMOTE_KEY) == "off" and after.get(REMOTE_KEY) != "off":
        keep[REMOTE_KEY] = "off"
    mine, theirs = ([n for n in rows.get(VPN_NETS_KEY, "").split(",") if n] for rows in (before, after))
    if set(mine) - set(theirs):
        keep[VPN_NETS_KEY] = ",".join(dict.fromkeys(theirs + mine))
    if keep and write:
        _write_settings(db_path, keep)
    return keep


RESTORED_FOLDERS = (("files", "files"), ("history", "feedback"))  # section, folder in the data folder


def apply_pending(data_dir: Path, db_path: Path, key_file: Path,
                  env_mode: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Called at start-up before the database is opened. Replaces the data with a checked, unpacked copy.

    A start can stop anywhere in here (a full disk, a power cut), and the next one goes through it again. So every
    step can be done twice: something in the data folder is removed only while its unpacked replacement is there, and
    the replacement leaves the unpacked folder in one move, when it is in place (Kvalitet, M1 and M2)."""
    pending = Path(data_dir) / PENDING
    marker = pending / "restore.json"
    if not marker.is_file():
        return None
    info = json.loads(marker.read_text())
    incoming = pending / "printfarm.sqlite3"
    if not incoming.is_file() and not Path(db_path).is_file():
        raise FileNotFoundError(f"Neither {incoming} nor {db_path} is there. Restore the newest backup by hand.")
    if incoming.is_file():  # else an earlier start has swapped the database in: it is kept
        # A chosen section without files gives an empty folder. Only here, before anything is moved: later a folder
        # that is not there has been moved already.
        for section, folder in RESTORED_FOLDERS:
            if section in info.get("sections", []):
                (pending / folder).mkdir(exist_ok=True)
        # Who gets in is settled in the unpacked copy, before anything in use is deleted or moved: when that cannot be
        # written, the database in use is untouched. What is kept is noted first, so the log says it whichever start
        # finishes.
        mode, rows = _login_mode(db_path), _access_rows(db_path)
        kept = _keep_login_mode(incoming, mode, env_mode, write=False)
        kept_access = _keep_access(incoming, rows, write=False)
        if kept or kept_access:
            info.update({k: v for k, v in (("login_mode", kept), ("access", kept_access)) if v})
            noted = pending / "restore.json.new"
            noted.write_text(json.dumps(info, ensure_ascii=False))
            os.replace(noted, marker)
        _keep_login_mode(incoming, mode, env_mode)
        _keep_access(incoming, rows)
        for suffix in ("", "-wal", "-shm"):
            Path(str(db_path) + suffix).unlink(missing_ok=True)
        shutil.move(str(incoming), str(db_path))
    for section, folder in RESTORED_FOLDERS:
        if section in info.get("sections", []) and (pending / folder).is_dir():
            dest = Path(data_dir) / folder
            if dest.exists():
                shutil.rmtree(dest)
            shutil.move(str(pending / folder), str(dest))
    if (pending / "secret.key").is_file():  # copied, and taken away with the folder at the end
        Path(key_file).parent.mkdir(parents=True, exist_ok=True)
        tmp = Path(str(key_file) + ".new")
        tmp.unlink(missing_ok=True)
        with os.fdopen(os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
            f.write((pending / "secret.key").read_bytes())
            f.flush()
            os.fsync(f.fileno())  # on the disk before the unpacked one is removed
        os.replace(tmp, key_file)
    info["applied_at"] = _now()
    (Path(data_dir) / "backups").mkdir(exist_ok=True)
    (Path(data_dir) / "backups" / f"restored-{time.strftime('%Y%m%d-%H%M%S')}.json").write_text(json.dumps(info))
    for left in pending.iterdir():  # restore.json last: while it is there, the next start clears up the rest
        if left != marker:
            shutil.rmtree(left) if left.is_dir() else left.unlink()
    shutil.rmtree(pending)
    return info
