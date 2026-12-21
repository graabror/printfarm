"""The slicing settings of a sliced file, for the approval table of a project part (docs/features/projects.md).

Read on demand, never needed for printing: layer height, walls, infill, supports, the process profile and the
number of objects on the plate (the suggested parts per plate). A value the file does not give is None.

- Bambu ``.gcode.3mf``: ``Metadata/project_settings.config`` (JSON) and the ``<object>`` elements of the plate in
  ``Metadata/slice_info.config``.
- Prusa ``.bgcode``: the slicer and printer metadata blocks (``key=value``), and ``objects_info``.
- ``.gcode``: the ``; key = value`` comments at the end, and ``objects_info``; without it, the object table at the
  start (``M486 A<name>``, as OrcaSlicer writes for Prusa printers).
OrcaSlicer and PrusaSlicer name the same setting differently; both names are read.
"""
from __future__ import annotations

import json
import re
import struct
import zipfile
import zlib
from pathlib import Path
from typing import Any, Dict, Optional

MAX_TEXT = 4 * 1024 * 1024
KEYS = {
    "layer_height": ("layer_height",),
    "walls": ("wall_loops", "perimeters"),
    "infill": ("sparse_infill_density", "fill_density"),
    "supports": ("enable_support", "support_material"),
    "process": ("print_settings_id", "default_print_profile"),
}
# Lines are split by hand and keys checked with a linear pattern: a regular expression over a whole long line could
# backtrack for minutes on an uploaded file and hold the app (security review 2026-12-08). Longer lines are skipped.
_GC_KEY = re.compile(r"[A-Za-z_][\w \[\]()]*")
_MAX_LINE = 4096


def _short_lines(text: str):
    for line in text.splitlines():
        if len(line) <= _MAX_LINE:
            yield line


def empty() -> Dict[str, Any]:
    return {"layer_height": None, "walls": None, "infill": None, "supports": None, "process": None, "objects": None}


def _first(cfg: Dict[str, Any], names: tuple) -> Any:
    for n in names:
        v = cfg.get(n)
        if isinstance(v, list):
            v = v[0] if v else None
        if v not in (None, ""):
            return v
    return None


def _num(v: Any) -> Optional[float]:
    try:
        return float(str(v).strip().rstrip("%"))
    except (TypeError, ValueError):
        return None


def _normalise(cfg: Dict[str, Any], objects: Optional[int]) -> Dict[str, Any]:
    out = empty()
    lh = _num(_first(cfg, KEYS["layer_height"]))
    out["layer_height"] = round(lh, 3) if lh else None
    w = _num(_first(cfg, KEYS["walls"]))
    out["walls"] = int(w) if w is not None else None
    inf = _first(cfg, KEYS["infill"])
    n = _num(inf)
    if n is not None:
        # "15%" and 15 are percent; 0.15 (some PrusaSlicer configs) is a share.
        out["infill"] = round(n * 100 if n <= 1 and "%" not in str(inf) and n not in (0, 1) else n)
    sup = _first(cfg, KEYS["supports"])
    if sup is not None:
        out["supports"] = str(sup).strip().lower() in ("1", "true", "yes", "on")
    proc = _first(cfg, KEYS["process"])
    out["process"] = str(proc)[:120] if proc else None
    out["objects"] = objects if objects else None
    return out


def _objects_info(text: Optional[str]) -> Optional[int]:
    if not text:
        return None
    try:
        objs = json.loads(text).get("objects")
    except (ValueError, AttributeError):
        return None
    return len(objs) if isinstance(objs, list) else None


def _read_3mf(path: Path, settings: bool = True) -> Dict[str, Any]:
    cfg: Dict[str, Any] = {}
    objects = None
    with zipfile.ZipFile(path) as z:
        names = set(z.namelist())
        if settings and "Metadata/project_settings.config" in names and \
                z.getinfo("Metadata/project_settings.config").file_size <= MAX_TEXT:
            try:
                cfg = json.loads(z.read("Metadata/project_settings.config").decode("utf-8", "replace"))
            except ValueError:
                cfg = {}
        if "Metadata/slice_info.config" in names and z.getinfo("Metadata/slice_info.config").file_size <= MAX_TEXT:
            si = z.read("Metadata/slice_info.config").decode("utf-8", "replace")
            # [^<>] and not [^>]: a long run of "<object " without ">" was quadratic (Kvalitet 2, M1, 2026-12-21)
            objs = re.findall(r"<object\b[^<>]*>", si)
            kept = [o for o in objs if 'skipped="true"' not in o]
            objects = len(kept) or None
    return _normalise(cfg if isinstance(cfg, dict) else {}, objects)


def _ini(text: str, into: Dict[str, Any]) -> None:
    for line in text.splitlines():
        k, sep, v = line.partition("=")
        if sep:
            into.setdefault(k.strip(), v.strip())


def inflate(data: bytes, comp: int, limit: int = MAX_TEXT) -> Optional[bytes]:
    """A bgcode block's text, or None when it is compressed in another way, is not valid zlib or would
    inflate past `limit` (the declared size is not trusted: a small block can hold a zlib bomb)."""
    if comp == 0:
        return data if len(data) <= limit else None
    if comp != 1:
        return None
    d = zlib.decompressobj()
    try:
        out = d.decompress(data, limit + 1)
    except zlib.error:
        return None
    # inflate stops when the output is full or the input is used up: more than `limit` bytes means it is too big
    if len(out) > limit or not d.eof:
        return None
    return out


def _read_bgcode(path: Path) -> Dict[str, Any]:
    cfg: Dict[str, Any] = {}
    size = path.stat().st_size
    with open(path, "rb") as f:
        head = f.read(10)
        if len(head) < 10 or head[:4] != b"GCDE":
            return empty()
        crc_len = 4 if struct.unpack_from("<H", head, 8)[0] == 1 else 0
        pos = 10
        while pos < size:
            hdr = f.read(8)
            if len(hdr) < 8:
                break
            btype, comp, usize = struct.unpack("<HHI", hdr)
            hlen, csize = 8, usize
            if comp:
                extra = f.read(4)
                if len(extra) < 4:
                    break
                csize = struct.unpack("<I", extra)[0]
                hlen += 4
            plen = 6 if btype == 5 else 2
            end = pos + hlen + plen + csize + crc_len
            if btype in (2, 3, 4) and usize <= MAX_TEXT and csize <= MAX_TEXT:
                f.read(plen)
                data = inflate(f.read(csize), comp)
                if data is not None:
                    _ini(data.decode("utf-8", "replace"), cfg)
            f.seek(end)
            pos = end
    return _normalise(cfg, _objects_info(cfg.get("objects_info")))


def _read_gcode(path: Path) -> Dict[str, Any]:
    size = path.stat().st_size
    chunk = 512 * 1024
    with open(path, "rb") as f:
        head = f.read(chunk)
        if size > chunk:
            f.seek(max(size - chunk, chunk))
        tail = f.read(chunk)
    cfg: Dict[str, Any] = {}
    for line in _short_lines((head + b"\n" + tail).decode("utf-8", "replace")):
        if not line.startswith(";"):
            continue
        key, sep, value = line[1:].partition("=")
        key = key.strip()
        if sep and _GC_KEY.fullmatch(key):
            cfg.setdefault(key, value.strip())
    return _normalise(cfg, _objects_info(cfg.get("objects_info")) or _m486_objects(head))


def _m486_objects(head: bytes) -> Optional[int]:
    """The objects in the M486 table at the start of the G-code (OrcaSlicer for Prusa printers: one ``M486 A``
    per object and copy). Found in a hand trial 2026-12-08: such files gave no count."""
    names = {line[6:].strip() for line in _short_lines(head.decode("utf-8", "replace"))
             if line.startswith("M486 A") and line[6:].strip()}
    return len(names) or None


def read_objects(path: Path, fmt: Optional[str]) -> Optional[int]:
    """Only the objects on the plate (Statistics): a Bambu file's project settings are not read."""
    try:
        if fmt == "bambu_3mf":
            return _read_3mf(path, settings=False)["objects"]
    except (OSError, zipfile.BadZipFile, ValueError):
        return None
    return read_settings(path, fmt)["objects"]


def read_settings(path: Path, fmt: Optional[str]) -> Dict[str, Any]:
    """The file's settings, or every value None when the file does not give them or cannot be read."""
    try:
        if fmt == "bambu_3mf":
            return _read_3mf(path)
        if fmt == "bgcode":
            return _read_bgcode(path)
        if fmt == "gcode":
            return _read_gcode(path)
    except (OSError, zipfile.BadZipFile, ValueError, struct.error):
        pass
    return empty()
