"""File archive (milestone C, part 1): a file is uploaded once and reused by many jobs.

- The same content (SHA-256) is stored only once. A new upload of the same content gives the existing file.
- The file profile (model, nozzle, materials) is read once at upload. The check against a printer is made per
  job.
- Folders are in the database. The files are flat in ``files_dir`` with the SHA-256 in the name.
- A file used by a job that is not finished cannot be deleted.
- Deleted files go to the trash and can be restored. Only when the trash is emptied is the file removed from
  disk.
- The row of a file emptied from the trash stays, marked in ``sha256`` (``PURGED``), and is a file that does not
  exist for everything else in the app. The history (jobs, sends, slicing) may still point at it, and SQLite gives
  the id of a deleted row out again: a project that approved the old file would then print the new one.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import unicodedata
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple
from urllib.parse import unquote

from app.auth import now_iso
from app.db import Database
from app.files.profile import FileFormatError, FileProfile, detect_format, extract_thumbnail, read_profile
from app.i18n import Msg

# Jobs in these states are finished and do not hold the file. Others can be transferred or started again.
FINAL_JOB_STATES = ("CANCELLED", "REJECTED", "START_OBSERVED")
FOLDER_NAME_MAX = 80
# In front of "<id>:<sha256>" on the row of an emptied file. The content's own checksum is free again, so the
# same file can be uploaded as a new one.
PURGED = "purged:"
# The top folder the app keeps project files in (app/domain/projects.py). It stays "projects" on disk and in the
# database; the app shows it translated, and it cannot be renamed (operator 2026-12-09, item 7).
PROJECTS_FOLDER = "projects"


def is_projects_folder(f: Optional[Dict[str, Any]]) -> bool:
    return bool(f) and f.get("parent_id") is None and str(f.get("name", "")).lower() == PROJECTS_FOLDER
SORTS = ("name", "date", "size", "time", "prints")
# Print time in the archive filter (beta report #11): seconds [from, to)
TIME_SPANS = {"short": (0, 2 * 3600), "mid": (2 * 3600, 8 * 3600), "long": (8 * 3600, float("inf"))}


class ArchiveError(Exception):
    """The action is not allowed. The messages (translatable) are shown to the operator."""

    def __init__(self, *messages: Msg) -> None:
        self.messages: List[Msg] = list(messages)
        super().__init__(" ".join(str(m) for m in self.messages))


def file_extension(name: str) -> str:
    n = name.lower()
    for ext in (".gcode.3mf", ".bgcode", ".gcode", ".stl", ".3mf", ".obj", ".step", ".stp"):
        if n.endswith(ext):
            return ext
    return ""


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


@dataclass
class ProfileResult:
    profile: FileProfile
    error: Optional[Msg]  # the file could not be read as a sliced file


# Linear: every "%" must start a %XX escape. (A pattern with the escape in the middle backtracked for minutes on a
# long name of escapes and held the app; security review 2026-12-08.) A longer name is never decoded.
_ENCODED = re.compile(r"(?:[^%]|%[0-9A-Fa-f]{2})*")
_MAX_NAME = 1024


def plain_name(name: str) -> str:
    """A file name as a person wrote it. A name that is valid percent-encoding throughout ("Part%20A.stl") is
    decoded when it is stored. A "+" is never turned into a space: it may be meant ("M3+M4+bolt.3mf"), and the
    operator chose to leave such names as they are (2026-12-08). A "%" that is not a valid escape, bytes that
    are not UTF-8 ("100%ABS.3mf"), and a result with control or format characters (such as U+202E, which turns
    the text around), U+FFFD or a path sign leave the name as it is. A name already stored is never changed.
    """
    if "%" not in name or len(name) > _MAX_NAME or not _ENCODED.fullmatch(name):
        return name
    try:
        out = unquote(name, errors="strict").strip()
    except UnicodeDecodeError:
        return name
    if not out or "/" in out or "\\" in out or "\ufffd" in out or \
            any(unicodedata.category(c) in ("Cc", "Cf") for c in out):
        return name
    return out


class Archive:
    def __init__(self, db: Database, files_dir: Path, *, max_file_bytes: int,
                 audit: Optional[Callable[..., None]] = None) -> None:
        self.db = db
        self.files_dir = Path(files_dir)
        self.files_dir.mkdir(parents=True, exist_ok=True)
        self.max_file_bytes = max_file_bytes
        self._audit = audit or (lambda *a, **k: None)
        self.projects_using: Callable[[int], List[Dict[str, Any]]] = lambda file_id: []  # set by JobService
        self.rebase_paths()

    def rebase_paths(self) -> int:
        """The files are always flat in ``files_dir``. Paths in the database that point elsewhere (a restored
        copy from another machine, a moved data folder, a new package with /var/lib/printfarm) are set to the
        same file name in ``files_dir``. A path outside the folder can then never be used, not even from a
        copy someone has changed (review 2026-11-25, findings 11 and 18). Returns the number of changed paths.
        """
        root = self.files_dir.resolve()
        changed = 0
        for table, col in (("files", "stored_path"), ("files", "thumb_path"), ("jobs", "stored_path")):
            try:
                rows = self.db.all(f"SELECT id, {col} AS p FROM {table} WHERE {col} IS NOT NULL")  # noqa: S608
            except Exception:  # noqa: BLE001  the table does not exist yet
                continue
            for r in rows:
                cur = Path(r["p"])
                name = cur.name
                want = self.files_dir / (name if name and not name.startswith(".") else "_ugyldig")
                try:
                    if cur.parent.resolve() == root and cur.name == want.name:
                        continue
                except OSError:
                    pass
                self.db.execute(f"UPDATE {table} SET {col} = ? WHERE id = ?", (str(want), r["id"]))  # noqa: S608
                changed += 1
        return changed

    # --- filer ---------------------------------------------------------------------
    def add(self, upload_path: Path, original_name: str, user: str, folder_id: Optional[int] = None) -> int:
        """Put a received file in the archive and return the file's id. The file is moved (or deleted if it
        existed).
        """
        original_name = plain_name(Path(original_name).name)
        ext = file_extension(original_name)
        if not detect_format(original_name):
            raise ArchiveError(Msg("file.err.unknown_type"))
        size = upload_path.stat().st_size
        if size == 0:
            raise ArchiveError(Msg("job.err.empty"))
        if size > self.max_file_bytes:
            raise ArchiveError(Msg("job.err.too_large"))
        if folder_id is not None:
            self._require_folder(folder_id)
        sha = sha256_of(upload_path)
        existing = self.db.one("SELECT id, deleted_at FROM files WHERE sha256 = ?", (sha,))
        if existing is not None:
            upload_path.unlink(missing_ok=True)
            if existing["deleted_at"]:  # was in the trash: bring it back to where it is uploaded
                self.db.execute("UPDATE files SET deleted_at = NULL, folder_id = ? WHERE id = ?",
                                (folder_id, existing["id"]))
            return int(existing["id"])
        result = self._read_profile(upload_path, original_name)
        stored = self.files_dir / f"{sha[:16]}{ext}"
        thumb = extract_thumbnail(upload_path, original_name)
        shutil.move(str(upload_path), stored)
        thumb_path = None
        if thumb:
            try:
                (self.files_dir / f"{sha[:16]}.png").write_bytes(thumb)
                thumb_path = str(self.files_dir / f"{sha[:16]}.png")
            except OSError:
                pass
        profile = result.profile.to_dict()
        if result.error is not None:
            profile["_error"] = result.error.to_json()
        cur = self.db.execute(
            "INSERT INTO files (sha256, size, original_name, stored_path, profile, thumb_path, folder_id, created_by, "
            "created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (sha, size, Path(original_name).name[:200], str(stored), json.dumps(profile), thumb_path, folder_id, user,
             now_iso()),
        )
        file_id = int(cur.lastrowid)
        self._audit(user, "file_added", str(file_id), Path(original_name).name[:200])
        return file_id

    @staticmethod
    def _read_profile(path: Path, original_name: str) -> ProfileResult:
        try:
            return ProfileResult(read_profile(path, original_name), None)
        except FileFormatError as exc:
            return ProfileResult(FileProfile(format=detect_format(original_name) or "unknown"), exc.msg)

    def get(self, file_id: int) -> Optional[Dict[str, Any]]:
        r = self.db.one("SELECT * FROM files WHERE id = ?", (file_id,))
        return self._decode(r) if r and not r["sha256"].startswith(PURGED) else None

    def require(self, file_id: int) -> Dict[str, Any]:
        f = self.get(file_id)
        if f is None:
            raise ArchiveError(Msg("file.err.not_found"))
        return f

    def files(self, folder_id: Optional[int]) -> List[Dict[str, Any]]:
        if folder_id is None:
            rows = self.db.all("SELECT * FROM files WHERE folder_id IS NULL AND deleted_at IS NULL ORDER BY id DESC")
        else:
            rows = self.db.all("SELECT * FROM files WHERE folder_id = ? AND deleted_at IS NULL ORDER BY id DESC",
                               (folder_id,))
        return [self._decode(r) for r in rows]

    def printed_counts(self) -> Dict[int, int]:
        """Number of prints that ended finished, per archive file (failed and cancelled do not count)."""
        return {r["file_id"]: r["n"] for r in self.db.all(
            "SELECT file_id, COUNT(*) AS n FROM jobs WHERE file_id IS NOT NULL AND outcome = 'FINISHED' "
            "GROUP BY file_id")}

    def search(self, folder_id: Optional[int], *, q: str = "", model_key: str = "", material: str = "",
               sort: str = "date", desc: bool = True, nozzle: str = "", time: str = "") -> List[Dict[str, Any]]:
        """The files in the folder. With a search or filter: all folders. Each file gets ``prints`` and
        ``estimated_s``. ``nozzle`` = nozzle diameter ("0.4"), ``time`` = print time: short (< 2 h), mid (2–8
        h), long (> 8 h) (#11).
        """
        q, model_key, material = q.strip().lower(), model_key.strip(), material.strip().upper()
        try:
            want_nozzle = float(nozzle) if nozzle else None
        except ValueError:
            want_nozzle = None
        span = TIME_SPANS.get(time)
        if q or model_key or material or want_nozzle is not None or span:
            rows = [self._decode(r) for r in self.db.all("SELECT * FROM files WHERE deleted_at IS NULL")]
        else:
            rows = self.files(folder_id)
        counts = self.printed_counts()
        out = []
        for f in rows:
            p = f["profile"]
            if q and q not in f["original_name"].lower():
                continue
            if model_key and p.get("printer_key") != model_key:
                continue
            if material and material not in [m.upper() for m in (p.get("materials") or [])]:
                continue
            if want_nozzle is not None and (p.get("nozzle") is None or abs(float(p["nozzle"]) - want_nozzle) > 1e-6):
                continue
            if span and not (p.get("estimated_s") is not None and span[0] <= p["estimated_s"] < span[1]):
                continue
            out.append({**f, "prints": counts.get(f["id"], 0), "estimated_s": p.get("estimated_s")})
        key = {
            "name": lambda f: f["original_name"].lower(),
            "date": lambda f: f["created_at"],
            "size": lambda f: f["size"],
            "time": lambda f: f["estimated_s"] or 0,
            "prints": lambda f: f["prints"],
        }.get(sort if sort in SORTS else "date")
        return sorted(out, key=key, reverse=desc)

    def facets(self) -> Dict[str, List[str]]:
        """Model keys and materials that exist in the archive, for the filter choices."""
        keys, mats, nozzles = set(), set(), set()
        for r in self.db.all("SELECT profile FROM files WHERE deleted_at IS NULL"):
            p = json.loads(r["profile"])
            if p.get("printer_key"):
                keys.add(p["printer_key"])
            mats.update(m.upper() for m in (p.get("materials") or []))
            if p.get("nozzle"):
                nozzles.add(float(p["nozzle"]))
        return {"models": sorted(keys), "materials": sorted(mats), "nozzles": [f"{n:g}" for n in sorted(nozzles)]}

    def stats(self) -> Dict[str, Any]:
        r = self.db.one("SELECT COUNT(*) AS n, COALESCE(SUM(size), 0) AS size FROM files WHERE deleted_at IS NULL")
        t = self.db.one("SELECT COUNT(*) AS n FROM files WHERE deleted_at IS NOT NULL AND sha256 NOT LIKE ?", (PURGED + "%",))
        try:
            free = shutil.disk_usage(self.files_dir).free
        except OSError:
            free = None
        return {"files": r["n"], "size": r["size"], "folders": self.db.one("SELECT COUNT(*) AS n FROM folders")["n"],
                "trash": t["n"], "free": free}

    @staticmethod
    def _decode(r: Any) -> Dict[str, Any]:
        d = dict(r)
        prof = json.loads(d["profile"])
        err = prof.pop("_error", None)
        d["profile"] = prof
        d["profile_error"] = Msg.parse(err) if err else None
        return d

    def profile_of(self, f: Dict[str, Any]) -> FileProfile:
        return FileProfile.from_dict(f["profile"])

    def in_use(self, file_id: int) -> bool:
        marks = ",".join("?" * len(FINAL_JOB_STATES))
        return self.db.one(f"SELECT 1 FROM jobs WHERE file_id = ? AND state NOT IN ({marks})",
                           (file_id, *FINAL_JOB_STATES)) is not None

    def holders(self, file_id: int) -> List[Dict[str, Any]]:
        """What keeps the file out of the trash: the jobs that have not finished and the projects that are not
        finished, each with its number and name, so the page can link to them (feedback #45)."""
        marks = ",".join("?" * len(FINAL_JOB_STATES))
        rows = self.db.all(f"SELECT id FROM jobs WHERE file_id = ? AND state NOT IN ({marks}) ORDER BY id",  # noqa: S608
                           (file_id, *FINAL_JOB_STATES))
        return [{"kind": "job", "id": r["id"], "name": ""} for r in rows] + \
               [{"kind": "project", "id": p["id"], "name": p["name"]} for p in self.projects_using(file_id)]

    def move(self, file_id: int, folder_id: Optional[int], user: str) -> None:
        self.require(file_id)
        if folder_id is not None:
            self._require_folder(folder_id)
        self.db.execute("UPDATE files SET folder_id = ? WHERE id = ?", (folder_id, file_id))
        self._audit(user, "file_moved", str(file_id), str(folder_id))

    def rename(self, file_id: int, name: str, user: str) -> None:
        f = self.require(file_id)
        name = Path(name.strip()).name[:200]
        if file_extension(name) != file_extension(f["original_name"]):
            raise ArchiveError(Msg("file.err.keep_extension"))
        self.db.execute("UPDATE files SET original_name = ? WHERE id = ?", (name, file_id))
        self._audit(user, "file_renamed", str(file_id), name)

    def delete(self, file_id: int, user: str) -> None:
        """Put the file in the trash. Not allowed while a job or a project that is not finished uses it."""
        f = self.require(file_id)
        if self.in_use(file_id):
            raise ArchiveError(Msg("file.err.in_use"))
        if self.projects_using(file_id):
            raise ArchiveError(Msg("file.err.in_project"))
        if not f.get("deleted_at"):
            self.db.execute("UPDATE files SET deleted_at = ? WHERE id = ?", (now_iso(), file_id))
            self._audit(user, "file_trashed", str(file_id), f["original_name"])

    # --- versjoner (docs/features/queue-and-start.md) -------------------------------------------
    def group(self, ids: Iterable[int], user: str) -> int:
        """Collect the files as versions of one part (for example sliced for different models). Existing groups
        are merged. The group gets the id of the oldest file. Returns the number of files in the group.
        """
        files = [f for f in (self.get(i) for i in dict.fromkeys(ids)) if f is not None and not f.get("deleted_at")]
        if len(files) < 2:
            raise ArchiveError(Msg("files.err.group_two"))
        olds = {f["group_id"] for f in files if f.get("group_id")}
        members = {f["id"] for f in files}
        for g in olds:
            members |= {r["id"] for r in self.db.all("SELECT id FROM files WHERE group_id = ? AND deleted_at IS NULL",
                                                       (g,))}
        head = min(members)
        marks = ",".join("?" * len(members))
        self.db.execute(f"UPDATE files SET group_id = ? WHERE id IN ({marks})", (head, *members))
        self._audit(user, "files_grouped", str(head), ",".join(str(i) for i in sorted(members)))
        return len(members)

    def ungroup(self, ids: Iterable[int], user: str) -> int:
        """Take the files out of their group. A group with one file left is dissolved."""
        n = 0
        for fid in dict.fromkeys(ids):
            f = self.get(fid)
            if f is None or not f.get("group_id"):
                continue
            g = f["group_id"]
            self.db.execute("UPDATE files SET group_id = NULL WHERE id = ?", (fid,))
            n += 1
            rest = [r["id"] for r in self.db.all("SELECT id FROM files WHERE group_id = ? AND deleted_at IS NULL", (g,))]
            if len(rest) == 1:
                self.db.execute("UPDATE files SET group_id = NULL WHERE id = ?", (rest[0],))
            elif rest and g not in rest:
                self.db.execute("UPDATE files SET group_id = ? WHERE group_id = ?", (min(rest), g))
        if n:
            self._audit(user, "files_ungrouped", None, ",".join(str(i) for i in ids))
        return n

    def versions(self, file_id: int) -> List[Dict[str, Any]]:
        """All the files in the file's group (only the file itself when it is not in a group)."""
        f = self.get(file_id)
        if f is None:
            return []
        if not f.get("group_id"):
            return [f]
        return [self._decode(r) for r in self.db.all(
            "SELECT * FROM files WHERE group_id = ? AND deleted_at IS NULL ORDER BY id", (f["group_id"],))]

    def bulk(self, ids: Iterable[int], action: str, user: str, folder_id: Optional[int] = None) -> Tuple[int, int]:
        """Move or delete many files. Returns (done, skipped because in use or gone)."""
        if action == "move" and folder_id is not None:
            self._require_folder(folder_id)
        done = skipped = 0
        for fid in dict.fromkeys(ids):
            f = self.get(fid)
            if action == "restore":
                if f is not None and f.get("deleted_at"):
                    self.restore(fid, user)
                    done += 1
                else:
                    skipped += 1
                continue
            if f is None or f.get("deleted_at"):
                skipped += 1
                continue
            try:
                if action == "move":
                    self.move(fid, folder_id, user)
                elif action == "delete":
                    self.delete(fid, user)
                else:
                    raise ArchiveError(Msg("file.err.unknown_action"))
                done += 1
            except ArchiveError as exc:
                if action not in ("move", "delete"):
                    raise exc
                skipped += 1
        return done, skipped

    def trash(self) -> List[Dict[str, Any]]:
        return [self._decode(r) for r in self.db.all(
            "SELECT * FROM files WHERE deleted_at IS NOT NULL AND sha256 NOT LIKE ? ORDER BY deleted_at DESC", (PURGED + "%",))]

    def _awaited(self, file_id: int) -> bool:
        """A send that is not finished, or a slicing in progress, still needs the file."""
        return self.db.one("SELECT 1 FROM print_requests WHERE file_id = ? AND cancelled_at IS NULL AND closed_at IS NULL "
                           "UNION ALL SELECT 1 FROM slice_jobs WHERE source_id = ? AND state IN ('queued', 'sent', 'slicing')",
                           (file_id, file_id)) is not None

    def restore(self, file_id: int, user: str) -> None:
        f = self.require(file_id)
        folder = f["folder_id"] if f["folder_id"] is not None and self.folder(f["folder_id"]) else None
        self.db.execute("UPDATE files SET deleted_at = NULL, folder_id = ? WHERE id = ?", (folder, file_id))
        self._audit(user, "file_restored", str(file_id), f["original_name"])

    def purge(self, user: str, older_than_days: Optional[int] = None) -> int:
        """Empty the trash (everything, or files deleted more than N days ago). Removes the files from disk. A file
        something still waits for stays in the trash.
        """
        n = 0
        limit = None
        if older_than_days is not None:
            limit = (datetime.now(timezone.utc) - timedelta(days=older_than_days)).isoformat(timespec="seconds")
        for f in self.trash():
            if limit is not None and f["deleted_at"] > limit:
                continue
            if self.in_use(f["id"]) or self._awaited(f["id"]):
                continue
            with self.db.transaction():  # one file at a time, all or nothing
                self.db.execute("UPDATE jobs SET file_id = NULL WHERE file_id = ?", (f["id"],))
                # Never DELETE: see the top of this file
                self.db.execute("UPDATE files SET sha256 = ? WHERE id = ?", (f"{PURGED}{f['id']}:{f['sha256']}", f["id"]))
            # Finished jobs can point to the same file on disk (history). Delete only when none does.
            if self.db.one("SELECT 1 FROM jobs WHERE stored_path = ?", (f["stored_path"],)) is None:
                Path(f["stored_path"]).unlink(missing_ok=True)
                if f.get("thumb_path"):
                    Path(f["thumb_path"]).unlink(missing_ok=True)
            n += 1
        if n:
            self._audit(user, "trash_purged", None, str(n))
        return n

    # --- mapper --------------------------------------------------------------------
    def folders(self, parent_id: Optional[int]) -> List[Dict[str, Any]]:
        if parent_id is None:
            rows = self.db.all("SELECT * FROM folders WHERE parent_id IS NULL ORDER BY name COLLATE NOCASE")
        else:
            rows = self.db.all("SELECT * FROM folders WHERE parent_id = ? ORDER BY name COLLATE NOCASE", (parent_id,))
        return [dict(r) for r in rows]

    def tree(self) -> List[Dict[str, Any]]:
        """All folders as a tree (depth first) with depth and number of files, for the side panel."""
        rows = [dict(r) for r in self.db.all("SELECT * FROM folders ORDER BY name COLLATE NOCASE")]
        counts = {r["folder_id"]: r["n"] for r in self.db.all(
            "SELECT folder_id, COUNT(*) AS n FROM files WHERE deleted_at IS NULL GROUP BY folder_id")}
        children: Dict[Optional[int], List[Dict[str, Any]]] = {}
        for r in rows:
            children.setdefault(r["parent_id"], []).append(r)
        out: List[Dict[str, Any]] = []

        def walk(parent: Optional[int], depth: int) -> None:
            for r in children.get(parent, []):
                out.append({**r, "depth": depth, "count": counts.get(r["id"], 0),
                            "has_children": bool(children.get(r["id"]))})
                walk(r["id"], depth + 1)
        walk(None, 0)
        return out

    def all_folders(self) -> List[Dict[str, Any]]:
        """All folders with the full path, for the move choice."""
        rows = {r["id"]: dict(r) for r in self.db.all("SELECT * FROM folders")}
        out = []
        for fid in rows:
            out.append({"id": fid, "path": " / ".join(x["name"] for x in self.path(fid))})
        return sorted(out, key=lambda x: x["path"].lower())

    def folder(self, folder_id: int) -> Optional[Dict[str, Any]]:
        r = self.db.one("SELECT * FROM folders WHERE id = ?", (folder_id,))
        return dict(r) if r else None

    def _require_folder(self, folder_id: int) -> Dict[str, Any]:
        f = self.folder(folder_id)
        if f is None:
            raise ArchiveError(Msg("folder.err.not_found"))
        return f

    def path(self, folder_id: Optional[int]) -> List[Dict[str, Any]]:
        """The folders from the root down to ``folder_id``."""
        out: List[Dict[str, Any]] = []
        seen = set()
        while folder_id is not None and folder_id not in seen:
            seen.add(folder_id)
            f = self.folder(folder_id)
            if f is None:
                break
            out.append(f)
            folder_id = f["parent_id"]
        return list(reversed(out))

    def _clean_name(self, name: str, parent_id: Optional[int], exclude: Optional[int] = None) -> str:
        name = " ".join(name.split())[:FOLDER_NAME_MAX]
        if not name or "/" in name:
            raise ArchiveError(Msg("folder.err.name"))
        for f in self.folders(parent_id):
            if f["name"].lower() == name.lower() and f["id"] != exclude:
                raise ArchiveError(Msg("folder.err.exists"))
        return name

    def create_folder(self, name: str, parent_id: Optional[int], user: str) -> int:
        if parent_id is not None:
            self._require_folder(parent_id)
        name = self._clean_name(name, parent_id)
        cur = self.db.execute("INSERT INTO folders (name, parent_id, created_at) VALUES (?,?,?)",
                              (name, parent_id, now_iso()))
        self._audit(user, "folder_created", str(cur.lastrowid), name)
        return int(cur.lastrowid)

    def rename_folder(self, folder_id: int, name: str, user: str) -> None:
        f = self._require_folder(folder_id)
        if is_projects_folder(f):
            raise ArchiveError(Msg("folder.err.fixed"))
        name = self._clean_name(name, f["parent_id"], exclude=folder_id)
        self.db.execute("UPDATE folders SET name = ? WHERE id = ?", (name, folder_id))
        self._audit(user, "folder_renamed", str(folder_id), name)

    def delete_folder(self, folder_id: int, user: str) -> None:
        self._require_folder(folder_id)
        if self.folders(folder_id) or self.files(folder_id):
            raise ArchiveError(Msg("folder.err.not_empty"))
        # Files in the trash from this folder end up in the root if they are restored.
        self.db.execute("DELETE FROM folders WHERE id = ?", (folder_id,))
        self._audit(user, "folder_deleted", str(folder_id))

    # --- migrering -----------------------------------------------------------------
    def hide_emptied(self) -> None:
        """At start: an emptied file is always in the trash, where no page shows it. 1.0.20 and older list it there
        and can restore it, if someone went back to such a version."""
        self.db.execute("UPDATE files SET deleted_at = ? WHERE deleted_at IS NULL AND sha256 LIKE ?", (now_iso(), PURGED + "%"))

    def adopt_jobs(self) -> int:
        """Jobs from before the archive existed get an archive file (the same content is shared). The files stay
        where they are.
        """
        n = 0
        emptied = {r["sha256"].rsplit(":", 1)[1] for r in self.db.all("SELECT sha256 FROM files WHERE sha256 LIKE ?",
                                                                      (PURGED + "%",))}
        for r in self.db.all("SELECT id, original_name, stored_path, sha256, size, profile, marker, created_by, "
                             "created_at FROM jobs WHERE file_id IS NULL ORDER BY id"):
            if not Path(r["stored_path"]).exists():
                continue
            row = self.db.one("SELECT id FROM files WHERE sha256 = ?", (r["sha256"],))
            if row is None and r["sha256"] in emptied:
                continue  # someone emptied it from the trash
            if row is None:
                thumb = self.files_dir / f"{r['marker']}.png"
                cur = self.db.execute(
                    "INSERT INTO files (sha256, size, original_name, stored_path, profile, thumb_path, folder_id, "
                    "created_by, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
                    (r["sha256"], r["size"], r["original_name"], r["stored_path"], r["profile"],
                     str(thumb) if thumb.exists() else None, None, r["created_by"], r["created_at"]),
                )
                file_id = int(cur.lastrowid)
            else:
                file_id = int(row["id"])
            self.db.execute("UPDATE jobs SET file_id = ? WHERE id = ?", (file_id, r["id"]))
            n += 1
        return n
