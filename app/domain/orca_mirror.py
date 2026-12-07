"""The file archive shown inside the full OrcaSlicer in the browser, and files saved there taken into the archive
(docs/design/orca-gui.md, "The archive in OrcaSlicer"; operator 2026-12-07).

    <exchange>/archive/<folder>/<sub folder>/<file name>

- **Out:** the folder holds the archive's folders, and one link per file, named as the file is named in the
  archive. A link points to ``/printfarm-store/<stored name>``, where the OrcaSlicer container has the archive's
  files mounted read only. Nothing is copied. The app keeps the tree in step with the archive: a file that is
  moved, renamed or deleted in the app moves, changes name or disappears here.
- **In:** a regular file that a person saves anywhere in the tree is added to the archive, in the folder it
  was saved in, by the name "OrcaSlicer (browser)". A folder made in OrcaSlicer becomes a folder in the
  archive when a file is saved in it. The saved file is then replaced by a link like the others.
- **Never:** deleting, moving or changing anything in the tree from OrcaSlicer changes nothing in the archive.
  The links come back, and the archive's own files cannot be written through the read-only mount.

The OrcaSlicer container is not trusted (app/domain/orca_exchange.py): every folder here is opened without
following links, every file through its opened folder, and a file enters the archive only through the same
check as an upload.
"""
from __future__ import annotations

import logging
import os
import stat
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from app.files.profile import detect_format

log = logging.getLogger(__name__)

MIRROR_DIR = "archive"
STORE = "/printfarm-store"  # where the OrcaSlicer container has the archive's files, read only (compose.yaml)
ACTOR = "OrcaSlicer (browser)"  # has a space, so it can never be a user's name (app/auth.py)
MAX_DEPTH = 8
MAX_ADDED_PER_ROUND = 10
STRAY_DIR_AGE_S = 600.0
_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)


def link_name(name: str) -> str:
    """A file or folder name as it can stand in a folder on disk."""
    out = name.replace("/", "_").replace("\\", "_").replace("\x00", "").strip() or "file"
    if out.startswith("."):
        out = "_" + out
    while len(out.encode("utf-8")) > 200:
        stem, dot, ext = out.rpartition(".")
        out = (stem[:-1] + dot + ext) if dot and len(ext) <= 12 and stem else out[:-1]
    return out


def unique(names: List[Tuple[int, str]], taken: Optional[set] = None) -> Dict[int, str]:
    """One name per id in a folder. The first keeps its name; a later one with the same name gets its id added."""
    used = {t.lower() for t in (taken or set())}
    out: Dict[int, str] = {}
    for ident, raw in sorted(names):
        name = link_name(raw)
        if name.lower() in used:
            stem, dot, ext = name.rpartition(".")
            if stem.lower().endswith(".gcode"):  # "part.gcode.3mf" is one ending
                stem, ext = stem[:-6], "gcode." + ext
            name = f"{stem} ({ident}).{ext}" if dot and stem else f"{name} ({ident})"
        used.add(name.lower())
        out[ident] = name
    return out


class _Ref:
    """An archive folder that is known (``id``; None is the top) or still to be made from a folder a person
    created in OrcaSlicer (``parent`` and ``name``).
    """

    def __init__(self, folder_id: Optional[int] = None, *, parent: Optional["_Ref"] = None, name: str = "",
                 known: bool = True) -> None:
        self.id, self.parent, self.name, self.known = folder_id, parent, name, known


class Mirror:
    def __init__(self, exchange: Any, archive: Any, *, settle_s: float = 5.0,
                 clock: Callable[[], float] = time.time) -> None:
        self.exchange, self.archive, self.settle_s, self.clock = exchange, archive, settle_s, clock
        self._seen: Dict[Tuple[str, ...], Tuple[int, int, int]] = {}  # a file being written: wait until it rests
        self._refused: Dict[Tuple[str, ...], Tuple[int, int, int]] = {}  # tried and not accepted: not tried again
        self.last: Dict[str, int] = {"added": 0, "links": 0, "waiting": 0}
        self._ours: set = set()  # the archive folders shown in the last round, to tell them from a person's own
        self._ours_now: set = set()

    # --- the archive as it should stand in the folder -------------------------------------------
    def _wanted(self) -> Tuple[Dict[Optional[int], Dict[str, int]], Dict[Optional[int], Dict[str, str]]]:
        """(folders, links): per archive folder, its sub folders by name, and its files by name with the link's
        target.
        """
        db = self.archive.db
        by_parent: Dict[Optional[int], List[Tuple[int, str]]] = {}
        for r in db.all("SELECT id, name, parent_id FROM folders"):
            by_parent.setdefault(r["parent_id"], []).append((r["id"], r["name"]))
        folders = {parent: {name: fid for fid, name in unique(rows).items()} for parent, rows in by_parent.items()}
        by_folder: Dict[Optional[int], List[Tuple[int, str]]] = {}
        stored: Dict[int, str] = {}
        for r in db.all("SELECT id, original_name, stored_path, folder_id FROM files WHERE deleted_at IS NULL"):
            blob = Path(r["stored_path"]).name
            if not blob or blob.startswith("."):
                continue
            by_folder.setdefault(r["folder_id"], []).append((r["id"], r["original_name"]))
            stored[r["id"]] = f"{STORE}/{blob}"
        links = {folder: {name: stored[fid] for fid, name in unique(rows, set(folders.get(folder, {}))).items()}
                 for folder, rows in by_folder.items()}
        return folders, links

    # --- one round ----------------------------------------------------------------------------------
    def run_once(self) -> Dict[str, int]:
        """Take in what was saved, then make the folder show the archive. Safe to call often."""
        self.last = {"added": 0, "links": 0, "waiting": 0}
        if not self.exchange.configured:
            return self.last
        fd = self.exchange._open_dir(MIRROR_DIR, create=True)  # noqa: SLF001  same folder rules as the exchange
        if fd is None:
            return self.last
        try:
            self._live: set = set()
            self._ours_now = set()
            self._loose()
            folders, links = self._wanted()
            self._folder(fd, _Ref(None), folders, links, (), 0)
            self._ours = self._ours_now
            for store in (self._seen, self._refused):
                for key in [k for k in store if k not in self._live]:
                    del store[key]
        finally:
            os.close(fd)
        return self.last

    def _loose(self) -> None:
        """A file saved right in the folder ``printfarm``, beside ``archive``, goes to the top of the archive. It
        is the first place a person saves (operator 2026-12-07). Folders there are not touched.
        """
        try:
            fd = os.open(self.exchange.root, os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_CLOEXEC", 0))
        except OSError:
            return
        try:
            for name in sorted(os.listdir(fd)):
                try:
                    st = os.stat(name, dir_fd=fd, follow_symlinks=False)
                except OSError:
                    continue
                if stat.S_ISREG(st.st_mode):
                    self._take_in(fd, name, st, _Ref(None), ("", name))
        finally:
            os.close(fd)

    def _folder(self, fd: int, ref: _Ref, folders: Dict[Optional[int], Dict[str, int]],
                links: Dict[Optional[int], Dict[str, str]], path: Tuple[str, ...], depth: int) -> None:
        want_dirs = folders.get(ref.id, {}) if ref.known else {}
        want_links = links.get(ref.id, {}) if ref.known else {}
        have_links, have_dirs, busy = set(), set(), set()
        for name in sorted(os.listdir(fd)):
            try:
                st = os.stat(name, dir_fd=fd, follow_symlinks=False)
            except OSError:
                continue
            if stat.S_ISLNK(st.st_mode):
                try:
                    same = name in want_links and os.readlink(name, dir_fd=fd) == want_links[name]
                except OSError:
                    same = False
                if same:
                    have_links.add(name)
                else:
                    self._unlink(name, fd)
            elif stat.S_ISREG(st.st_mode):
                if not self._take_in(fd, name, st, ref, path + (name,)):
                    busy.add(name)  # still there: no link by this name in this round
            elif stat.S_ISDIR(st.st_mode):
                if name in want_dirs:
                    have_dirs.add(name)
                elif depth < MAX_DEPTH and not name.startswith("."):
                    self._stray(fd, name, st, ref, folders, links, path, depth)
            else:  # a named pipe, a socket, a device: nothing the app wrote
                self._unlink(name, fd)
        for name, sub_id in want_dirs.items():
            if name not in have_dirs:
                try:
                    os.mkdir(name, 0o775, dir_fd=fd)
                except OSError:
                    continue
            self._ours_now.add(path + (name,))
            self._enter(fd, name, _Ref(sub_id), folders, links, path + (name,), depth + 1)
        for name, target in want_links.items():
            if name in have_links or name in busy:
                continue
            try:
                os.symlink(target, name, dir_fd=fd)
            except OSError:
                continue
        self.last["links"] += len(want_links)

    def _enter(self, fd: int, name: str, ref: _Ref, folders: Any, links: Any, path: Tuple[str, ...], depth: int) -> bool:
        try:
            sub = os.open(name, _DIR_FLAGS, dir_fd=fd)
        except OSError:  # a link put in its place, or gone
            return False
        try:
            self._folder(sub, ref, folders, links, path, depth)
        finally:
            os.close(sub)
        return True

    def _stray(self, fd: int, name: str, st: os.stat_result, parent: _Ref, folders: Any, links: Any,
               path: Tuple[str, ...], depth: int) -> None:
        """A folder the archive does not have: made in OrcaSlicer. A file saved in it makes it an archive folder.
        An empty one is left for a while, so a person can make a folder and then save in it, and removed later.
        """
        self._enter(fd, name, _Ref(parent=parent, name=name, known=False), folders, links, path + (name,), depth + 1)
        # A folder that was the archive's own in the last round was deleted or renamed in the app: gone at once.
        if path + (name,) in self._ours or self.clock() - st.st_mtime >= STRAY_DIR_AGE_S:
            try:
                os.rmdir(name, dir_fd=fd)  # only when it is empty
            except OSError:
                pass

    @staticmethod
    def _unlink(name: str, fd: int) -> None:
        try:
            os.unlink(name, dir_fd=fd)
        except OSError:
            pass

    # --- in: a file a person saved --------------------------------------------------------------------
    def _resolve(self, ref: _Ref) -> Optional[int]:
        """The archive folder's id, making the folder (and those above it) when it came from OrcaSlicer."""
        if ref.known:
            return ref.id
        parent = self._resolve(ref.parent) if ref.parent is not None else None
        name = " ".join(link_name(ref.name).split())[:80]
        for f in self.archive.folders(parent):
            if f["name"].lower() == name.lower():
                ref.id, ref.known = f["id"], True
                return ref.id
        ref.id, ref.known = self.archive.create_folder(name, parent, ACTOR), True
        return ref.id

    def _take_in(self, fd: int, name: str, st: os.stat_result, ref: _Ref, key: Tuple[str, ...]) -> bool:
        """True when the file is in the archive and gone from the folder."""
        self._live.add(key)
        mark = (st.st_size, st.st_mtime_ns, st.st_ino)
        lower = name.lower()
        if (name.startswith(".") or lower.endswith((".part", ".tmp", ".crdownload", "~")) or len(name) > 200
                or detect_format(name) is None or st.st_size <= 0 or st.st_size > self.archive.max_file_bytes):
            return False  # not ours to take: left where it is
        if self._refused.get(key) == mark:
            return False
        self.last["waiting"] += 1
        if self._seen.get(key) != mark or self.clock() - st.st_mtime < self.settle_s:
            self._seen[key] = mark  # new or still changing: look again in the next round
            return False
        if self.last["added"] >= MAX_ADDED_PER_ROUND:
            return False
        tmp: Optional[Path] = None
        try:
            src = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
            with os.fdopen(src, "rb") as s:
                now = os.fstat(s.fileno())
                if not stat.S_ISREG(now.st_mode) or (now.st_size, now.st_mtime_ns, now.st_ino) != mark:
                    return False
                handle, raw = tempfile.mkstemp(prefix="pf-orca-", dir=str(self.archive.files_dir))
                tmp = Path(raw)
                left = self.archive.max_file_bytes
                with os.fdopen(handle, "wb") as out:
                    while True:
                        chunk = s.read(min(1024 * 1024, left + 1))
                        if not chunk:
                            break
                        left -= len(chunk)
                        if left < 0:  # it grew while we read
                            return False
                        out.write(chunk)
            file_id = self.archive.add(tmp, name, ACTOR, self._resolve(ref))
        except Exception as exc:  # noqa: BLE001  a file from a stranger: refused, never a reason to stop
            self._refused[key] = mark
            log.info("OrcaSlicer: %s was not taken into the archive (%s)", name, type(exc).__name__)
            return False
        finally:
            if tmp is not None:
                tmp.unlink(missing_ok=True)
        self._seen.pop(key, None)
        self.last["added"] += 1
        self.last["waiting"] -= 1
        log.info("OrcaSlicer: %s is in the archive as file %s", name, file_id)
        try:  # remove what was saved, if it is still the same file; its link is made in the next round
            again = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if (again.st_size, again.st_mtime_ns, again.st_ino) == mark:
                os.unlink(name, dir_fd=fd)
                return True
        except OSError:
            return True
        return False
