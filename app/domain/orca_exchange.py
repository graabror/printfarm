"""The exchange folder between the app and the full OrcaSlicer in the browser (docs/design/orca-gui.md, B2).

    <folder>/to-slice/   the project of each failed slice job, written by the app
    <folder>/sliced/     what a person exported from OrcaSlicer, read by the app

The OrcaSlicer container is not trusted: anyone who reaches it is root inside it and owns this folder. So the
app treats everything here as written by a stranger:

- The two folders are opened without following links, and every file in them through the opened folder, so a
  link placed here can never make the app read or write somewhere else (its own data folder, for example).
- Only regular files directly in ``sliced/`` with a known ending and a size within the upload limit are shown.
- A file is copied out before it is read, and it enters the archive only through the same check as an upload,
  after a click by a logged-in operator. Nothing here happens by itself.
"""
from __future__ import annotations

import logging
import os
import re
import shutil
import stat
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Tuple

log = logging.getLogger(__name__)

OUT_DIR = "to-slice"
IN_DIR = "sliced"
ENDINGS = (".3mf", ".gcode", ".bgcode")
MAX_LISTED = 50
OURS = re.compile(r"^job(\d+)-[A-Za-z0-9._ +-]{1,150}\.3mf$")
ENV = "PRINTFARM_ORCA_EXCHANGE"


def safe_part(text: str) -> str:
    """A piece of a file name: letters, digits and a few signs. Everything else becomes "_"."""
    out = re.sub(r"[^A-Za-z0-9._+-]+", "_", text).strip("._")
    return out[:60] or "file"


def project_name(jid: int, source_name: str, model: str, nozzle: float, material: str) -> str:
    stem = Path(source_name or "model").stem
    return f"job{int(jid)}-{safe_part(stem)}-{safe_part(model)}-{nozzle:g}-{safe_part(material)}.3mf"


@dataclass(frozen=True)
class Incoming:
    name: str
    size: int
    mtime_ns: int
    inode: int

    @property
    def key(self) -> Tuple[str, int, int, int]:
        return (self.name, self.size, self.mtime_ns, self.inode)


class Exchange:
    def __init__(self, root: Optional[Path], max_bytes: int = 1 << 30) -> None:
        self.root = Path(root) if root else None
        self.max_bytes = max_bytes

    @classmethod
    def from_env(cls, max_bytes: int = 1 << 30, env: Optional[Dict[str, str]] = None) -> "Exchange":
        raw = (os.environ if env is None else env).get(ENV, "").strip()
        return cls(Path(raw) if raw else None, max_bytes)

    @property
    def configured(self) -> bool:
        return self.root is not None

    # --- folders, opened without following links ------------------------------------------------
    def _open_dir(self, name: str, create: bool = False) -> Optional[int]:
        """An open handle on one of the two folders, or None. A link in its place is refused."""
        if self.root is None:
            return None
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | getattr(os, "O_CLOEXEC", 0)
        try:
            root_fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_CLOEXEC", 0))
        except OSError:
            return None
        try:
            try:
                return os.open(name, flags, dir_fd=root_fd)
            except FileNotFoundError:
                if not create:
                    return None
                try:
                    os.mkdir(name, 0o775, dir_fd=root_fd)
                    return os.open(name, flags, dir_fd=root_fd)
                except OSError:
                    return None
            except OSError:  # a link, or not a folder
                return None
        finally:
            os.close(root_fd)

    @staticmethod
    def _create(name: str, mode: int, dir_fd: int) -> int:
        """A new, empty, regular file of our own. Whatever stood there is removed first, and the file must not
        exist when it is made: the other side of the folder is not trusted, and opening a link or a named pipe
        it left under this name could write somewhere else or wait for ever.
        """
        try:
            os.unlink(name, dir_fd=dir_fd)
        except FileNotFoundError:
            pass
        return os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode, dir_fd=dir_fd)

    def status(self) -> Dict[str, Any]:
        """For Settings › Slicing: whether the folder is there, can be written to, and how much waits."""
        if self.root is None:
            return {"configured": False, "found": False, "writable": False, "waiting": 0}
        found = self.root.is_dir()
        fd = self._open_dir(OUT_DIR, create=True) if found else None
        writable = False
        if fd is not None:
            try:
                os.close(self._create(".printfarm-write-test", 0o600, fd))
                os.unlink(".printfarm-write-test", dir_fd=fd)
                writable = True
            except OSError:
                writable = False
            finally:
                os.close(fd)
        if found:
            in_fd = self._open_dir(IN_DIR, create=True)
            if in_fd is not None:
                os.close(in_fd)
        return {"configured": True, "found": found, "writable": writable, "waiting": len(self.incoming()) if found else 0}

    # --- out: projects of failed slice jobs ------------------------------------------------------
    def sync_projects(self, wanted: Dict[str, Path]) -> None:
        """Makes ``to-slice/`` hold exactly these projects (name -> the file in the app's own storage). Files the
        app did not name are left alone, so nothing a person put there is removed.
        """
        fd = self._open_dir(OUT_DIR, create=True)
        if fd is None:
            return
        try:
            have = set()
            for name in os.listdir(fd):
                if not OURS.match(name):
                    continue
                if name in wanted:
                    try:  # there already, as a plain file of the right size: leave it
                        st = os.stat(name, dir_fd=fd, follow_symlinks=False)
                        if stat.S_ISREG(st.st_mode) and st.st_size == wanted[name].stat().st_size:
                            have.add(name)
                    except OSError:
                        pass
                    continue
                try:
                    os.unlink(name, dir_fd=fd)
                except OSError:
                    pass
            for name, src in wanted.items():
                if name in have or not OURS.match(name):
                    continue
                tmp = f".{name}.part"
                try:
                    out = self._create(tmp, 0o664, fd)
                    with os.fdopen(out, "wb") as dst, open(src, "rb") as s:
                        shutil.copyfileobj(s, dst, 1024 * 1024)
                    os.replace(tmp, name, src_dir_fd=fd, dst_dir_fd=fd)  # replaces a link by that name, never follows it
                except OSError:
                    log.info("Exchange: could not write %s", name, exc_info=True)
                    try:
                        os.unlink(tmp, dir_fd=fd)
                    except OSError:
                        pass
        finally:
            os.close(fd)

    # --- in: files a person exported ----------------------------------------------------------------
    def incoming(self) -> List[Incoming]:
        fd = self._open_dir(IN_DIR)
        if fd is None:
            return []
        out: List[Incoming] = []
        try:
            for name in sorted(os.listdir(fd)):
                if name.startswith(".") or not name.lower().endswith(ENDINGS) or len(name) > 200:
                    continue
                try:
                    st = os.stat(name, dir_fd=fd, follow_symlinks=False)
                except OSError:
                    continue
                if not stat.S_ISREG(st.st_mode) or st.st_size <= 0 or st.st_size > self.max_bytes:
                    continue
                out.append(Incoming(name, st.st_size, st.st_mtime_ns, st.st_ino))
                if len(out) >= MAX_LISTED:
                    break
        finally:
            os.close(fd)
        return out

    def copy_out(self, name: str, dest: Path) -> Optional[Incoming]:
        """Copies one waiting file to ``dest`` (in the app's own storage). None when it is not there any more, is
        not a regular file or is too large. Never follows a link.
        """
        if "/" in name or "\\" in name or name in (".", "..") or name.startswith(".") or not name.lower().endswith(ENDINGS):
            return None
        fd = self._open_dir(IN_DIR)
        if fd is None:
            return None
        try:
            try:
                src = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd)
            except OSError:
                return None
            with os.fdopen(src, "rb") as s:
                st = os.fstat(s.fileno())
                if not stat.S_ISREG(st.st_mode) or st.st_size <= 0 or st.st_size > self.max_bytes:
                    return None
                left = self.max_bytes
                with open(dest, "wb") as out:
                    while True:
                        chunk = s.read(min(1024 * 1024, left + 1))
                        if not chunk:
                            break
                        left -= len(chunk)
                        if left < 0:  # it grew while we read
                            return None
                        out.write(chunk)
            return Incoming(name, st.st_size, st.st_mtime_ns, st.st_ino)
        finally:
            os.close(fd)

    def remove_incoming(self, name: str) -> None:
        if "/" in name or name.startswith("."):
            return
        fd = self._open_dir(IN_DIR)
        if fd is None:
            return
        try:
            os.unlink(name, dir_fd=fd)
        except OSError:
            pass
        finally:
            os.close(fd)


def wanted_projects(slicing: Any, jobs: Iterable[Dict[str, Any]]) -> Dict[str, Path]:
    """The projects that belong in ``to-slice/``: one per failed slice job that has a project."""
    out: Dict[str, Path] = {}
    for j in jobs:
        p = slicing.project_for(j["id"])
        if p is None:
            continue
        src = slicing.archive.get(j["source_id"]) or {}
        out[project_name(j["id"], src.get("original_name") or "model", j["model"], j["nozzle"], j["material"])] = p
    return out
