"""Reading and checking finished sliced files against a printer.

The file extension alone does not count. We read the profile from the file itself:

- Bambu ``.gcode.3mf`` (ZIP): ``Metadata/slice_info.config`` gives the model ID, nozzle and filament;
  ``Metadata/plate_N.gcode`` must exist (otherwise the file is not sliced). The MD5 of the G-code is needed in
  the start command.
- Prusa ``.bgcode`` (the libbgcode format): the printer metadata block gives ``printer_model``,
  ``nozzle_diameter`` and ``filament_type``. The whole block structure is walked, so a truncated file
  is rejected.
- Prusa ``.gcode``: comments ``; printer_model = …`` and others at the start/end of the file.

The result is ``OK``, ``MISMATCH`` or ``UNKNOWN``. Only ``OK`` can be started. The model IDs are confirmed
with real, sliced files (see docs/compat-matrix.md).
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import json
import re
import struct
import zipfile
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from app.files.settings import inflate
from app.i18n import Msg
from app.models import PROFILES, VENDOR_NAMES, display_model

OK, MISMATCH, UNKNOWN = "OK", "MISMATCH", "UNKNOWN"

# Model key in the file per model in the app. Only confirmed values (see app/models.py).
MODEL_FILE_KEY: Dict[str, str] = {p.model: p.file_key for p in PROFILES if p.file_key}
# All keys a model accepts: its own key and the shared key the firmware also accepts (XL: "XL" from
# OrcaSlicer).
MODEL_FILE_KEYS: Dict[str, Tuple[str, ...]] = {p.model: (p.file_key,) + p.alt_keys for p in PROFILES if p.file_key}
FORMATS_BY_VENDOR = {"bambu": ("bambu_3mf",), "prusa": ("bgcode", "gcode")}

MAX_ZIP_ENTRIES = 5000
MAX_ZIP_TOTAL = 2 * 1024 ** 3  # ukomprimert
MAX_METADATA = 4 * 1024 ** 2
NOZZLE_TOLERANCE = 0.01


class FileFormatError(Exception):
    """The file cannot be read as a sliced print file. ``msg`` (translatable) is shown to the operator."""

    def __init__(self, msg: Msg) -> None:
        self.msg = msg
        super().__init__(str(msg))


@dataclass
class FileProfile:
    format: str  # bambu_3mf | bgcode | gcode
    printer_key: Optional[str] = None
    nozzle: Optional[float] = None
    materials: Tuple[str, ...] = ()
    plate_param: Optional[str] = None  # Bambu: "Metadata/plate_1.gcode"
    gcode_md5: Optional[str] = None  # Bambu
    estimated_s: Optional[int] = None
    # Multi-filament F1 (docs/features/multi-filament.md): one filament per row, only those the plate uses.
    # {"id": int|None, "type": str, "color": "#rrggbb"|None, "used_g": float|None}. Empty for Prusa and older
    # files.
    filaments: Tuple[Dict, ...] = ()

    def to_dict(self) -> Dict:
        return {
            "format": self.format, "printer_key": self.printer_key, "nozzle": self.nozzle,
            "materials": list(self.materials), "plate_param": self.plate_param,
            "gcode_md5": self.gcode_md5, "estimated_s": self.estimated_s,
            "filaments": [dict(f) for f in self.filaments],
        }

    @classmethod
    def from_dict(cls, d: Dict) -> "FileProfile":
        return cls(format=d["format"], printer_key=d.get("printer_key"), nozzle=d.get("nozzle"),
                   materials=tuple(d.get("materials") or ()), plate_param=d.get("plate_param"),
                   gcode_md5=d.get("gcode_md5"), estimated_s=d.get("estimated_s"),
                   filaments=tuple(dict(f) for f in d.get("filaments") or ()))


@dataclass
class Verdict:
    status: str
    reasons: List[Msg] = field(default_factory=list)


SOURCE_EXTS = (".stl", ".3mf", ".obj", ".step", ".stp")


def detect_format(filename: str) -> Optional[str]:
    n = filename.lower()
    if n.endswith(".gcode.3mf"):
        return "bambu_3mf"
    if n.endswith(".bgcode"):
        return "bgcode"
    if n.endswith(".gcode"):
        return "gcode"
    if n.endswith(SOURCE_EXTS):
        return "source"  # a model that must be sliced before printing (docs/features/slicing.md)
    return None


def read_profile(path: Path, filename: str) -> FileProfile:
    fmt = detect_format(filename)
    if fmt == "bambu_3mf":
        return _read_3mf(path)
    if fmt == "bgcode":
        return _read_bgcode(path)
    if fmt == "gcode":
        return _read_gcode(path)
    if fmt == "source":
        return _read_source(path, filename)
    raise FileFormatError(Msg("file.err.unknown_type"))


def _read_source(path: Path, filename: str) -> FileProfile:
    """Source file (STL, 3MF project, OBJ, STEP). From a 3MF project the printer model, nozzle and materials are
    read, so that the operator sees what the project was made for. The file cannot be printed until it is
    sliced.
    """
    if not filename.lower().endswith(".3mf"):
        return FileProfile(format="source")
    try:
        with zipfile.ZipFile(path) as z:
            infos = z.infolist()
            if len(infos) > MAX_ZIP_ENTRIES or sum(i.file_size for i in infos) > MAX_ZIP_TOTAL:
                raise FileFormatError(Msg("file.err.zip_too_big"))
            names = {i.filename for i in infos}
            if any(_PLATE_RE.match(n) for n in names):
                raise FileFormatError(Msg("file.err.sliced_name"))  # a sliced 3MF without .gcode in the name
            cfg = {}
            if "Metadata/project_settings.config" in names and \
                    z.getinfo("Metadata/project_settings.config").file_size <= MAX_METADATA * 8:
                try:
                    cfg = json.loads(z.read("Metadata/project_settings.config").decode("utf-8", "replace"))
                except ValueError:
                    cfg = {}
    except (zipfile.BadZipFile, OSError):
        raise FileFormatError(Msg("file.err.not_zip"))
    nozzle = cfg.get("nozzle_diameter")
    nozzle = _float(nozzle[0] if isinstance(nozzle, list) and nozzle else nozzle if isinstance(nozzle, str) else None)
    mats = cfg.get("filament_type") or []
    return FileProfile(format="source", printer_key=None, nozzle=nozzle,
                       materials=tuple(str(m).upper() for m in (mats if isinstance(mats, list) else [mats]) if m))


# --- Bambu .gcode.3mf ------------------------------------------------------
_PLATE_RE = re.compile(r"^Metadata/plate_(\d+)\.gcode$")


def _float(v: Optional[str]) -> Optional[float]:
    try:
        return float(v) if v not in (None, "") else None
    except ValueError:
        return None


_ATTR_RE = re.compile(r'([\w:-]+)="([^"]*)"')
_HEX_RE = re.compile(r"^#?([0-9a-fA-F]{6})(?:[0-9a-fA-F]{2})?$")


# Two-extruder files (H2C, H2D): the plate's ``filament_maps`` gives the slicer extruder per filament in the
# project, 1 = left and 2 = right (verified on an H2C file from Bambu Studio 02.09.01.70, 2026-12-11).
SIDE_BY_SLICER_EXTRUDER = {"1": "left", "2": "right"}


# A tool change in the G-code: "T<n>" with n below 32 (T1000, T65279 and the like are other commands). Tool n
# is filament n + 1.
_TOOL_RE = re.compile(rb"^T(\d+)\b")
MAX_TOOL = 32


def _filament_sides(si: str) -> Dict[int, str]:
    """Filament id → "left" | "right", only for a file sliced for two extruders (two ``nozzle_diameters``)."""
    def meta(key: str) -> str:
        m = re.search(r'<metadata\s+key="%s"\s+value="([^"]*)"' % re.escape(key), si)
        return m.group(1) if m else ""
    if len([x for x in re.split(r"[\s,]+", meta("nozzle_diameters")) if x]) < 2:
        return {}
    maps = [x for x in re.split(r"[\s,]+", meta("filament_maps")) if x]
    return {i: SIDE_BY_SLICER_EXTRUDER[v] for i, v in enumerate(maps, start=1) if v in SIDE_BY_SLICER_EXTRUDER}


def _slice_filaments(si: str) -> List[Dict]:
    """The filaments in ``slice_info.config`` (one plate). Filaments with a consumption of 0 are not included:
    the slicer often lists filaments that are not used on the plate. If the consumption is missing, the
    filament counts as used (unknown amount).

    A file for two extruders also gives each filament its ``side`` (left/right), the ``nozzle`` diameter and
    the flow type (``volume``: Standard, High Flow), and the filament id the printer knows (``cate``, for
    example GFL99) and the nozzle ``group``. The start on H2C needs them (docs/features/two-extruders.md).
    """
    sides = _filament_sides(si)
    out: List[Dict] = []
    for tag in re.findall(r"<filament\b[^>]*>", si):
        a = dict(_ATTR_RE.findall(tag))
        typ = (a.get("type") or "").strip().upper()
        if not typ:
            continue
        used = _float((a.get("used_g") or "").strip() or None)
        if used is not None and used <= 0:
            continue
        fid = (a.get("id") or "").strip()
        hexm = _HEX_RE.match((a.get("color") or "").strip())
        row: Dict = {"id": int(fid) if fid.isdigit() else None, "type": typ,
                     "color": "#" + hexm.group(1).lower() if hexm else None, "used_g": used}
        if sides and row["id"] in sides:
            group = (a.get("group_id") or "").strip().split(",")[0].strip()
            row.update(side=sides[row["id"]], nozzle=_float((a.get("nozzle_diameter") or "").strip() or None),
                       volume=(a.get("volume_type") or "").strip() or None,
                       cate=(a.get("tray_info_idx") or "").strip() or None,
                       group=int(group) if group.isdigit() else None)
        out.append(row)
    return out


def _read_3mf(path: Path) -> FileProfile:
    try:
        z = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError):
        raise FileFormatError(Msg("file.err.not_zip"))
    with z:
        infos = z.infolist()
        if len(infos) > MAX_ZIP_ENTRIES or sum(i.file_size for i in infos) > MAX_ZIP_TOTAL:
            raise FileFormatError(Msg("file.err.zip_too_big"))
        names = {i.filename for i in infos}
        plates = sorted(n for n in names if _PLATE_RE.match(n))
        if not plates:
            raise FileFormatError(Msg("file.err.no_gcode"))
        if len(plates) > 1:
            raise FileFormatError(Msg("file.err.multi_plate"))
        if "Metadata/slice_info.config" not in names:
            raise FileFormatError(Msg("file.err.no_slice_info"))
        info = z.getinfo("Metadata/slice_info.config")
        if info.file_size > MAX_METADATA:
            raise FileFormatError(Msg("file.err.slice_info_big"))
        try:
            si = z.read("Metadata/slice_info.config").decode("utf-8", errors="replace")
            md5 = hashlib.md5()
            first_use: Dict[int, int] = {}
            with z.open(plates[0]) as f:
                if _filament_sides(si):
                    # Two extruders: the order each filament is first used, for the nozzle mapping
                    # (filament_seq). Read line by line from the same pass as the MD5.
                    changes, last = 0, None
                    for line in f:
                        md5.update(line)
                        m = _TOOL_RE.match(line)
                        if m and int(m.group(1)) < MAX_TOOL and int(m.group(1)) != last:
                            last = int(m.group(1))
                            first_use.setdefault(last + 1, changes)
                            changes += 1
                else:
                    for chunk in iter(lambda: f.read(1024 * 1024), b""):
                        md5.update(chunk)
        except (zipfile.BadZipFile, zlib.error, OSError, EOFError) as exc:
            raise FileFormatError(Msg("file.err.zip_damaged", error=type(exc).__name__))

    def meta(key: str) -> Optional[str]:
        m = re.search(r'<metadata\s+key="%s"\s+value="([^"]*)"' % re.escape(key), si)
        return m.group(1) if m else None

    filaments = _slice_filaments(si)
    for fil in filaments:
        if fil.get("side") and fil.get("id") in first_use:
            fil["first_use"] = first_use[fil["id"]]
    nozzle = _float((meta("nozzle_diameters") or "").split(",")[0].strip() or None)
    sided = {f.get("nozzle") for f in filaments if f.get("side")}
    if len(sided) == 1 and None not in sided:
        nozzle = sided.pop()  # two extruders: the nozzle the filaments use, not the left one by default
    pred = meta("prediction")
    return FileProfile(
        format="bambu_3mf",
        printer_key=meta("printer_model_id"),
        nozzle=nozzle,
        materials=tuple(f["type"] for f in filaments),
        filaments=tuple(filaments),
        plate_param=plates[0],
        gcode_md5=md5.hexdigest(),
        estimated_s=int(pred) if pred and pred.isdigit() else None,
    )


# --- Prusa .bgcode ---------------------------------------------------------
_BG_MAGIC = b"GCDE"
_BG_PRINTER_META = 3
_BG_THUMBNAIL = 5


def _ini(text: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for line in text.splitlines():
        k, sep, v = line.partition("=")
        if sep:
            out.setdefault(k.strip(), v.strip())
    return out


def _read_bgcode(path: Path) -> FileProfile:
    size = path.stat().st_size
    with open(path, "rb") as f:
        head = f.read(10)
        if len(head) < 10 or head[:4] != _BG_MAGIC:
            raise FileFormatError(Msg("file.err.not_bgcode"))
        checksum_type = struct.unpack_from("<H", head, 8)[0]
        crc_len = 4 if checksum_type == 1 else 0
        pos, printer_meta, blocks = 10, None, 0
        while pos < size:
            hdr = f.read(8)
            if len(hdr) < 8:
                raise FileFormatError(Msg("file.err.bgcode_truncated"))
            btype, comp, usize = struct.unpack("<HHI", hdr)
            hlen, csize = 8, usize
            if comp:
                extra = f.read(4)
                if len(extra) < 4:
                    raise FileFormatError(Msg("file.err.bgcode_truncated"))
                csize = struct.unpack("<I", extra)[0]
                hlen += 4
            plen = 6 if btype == _BG_THUMBNAIL else 2
            end = pos + hlen + plen + csize + crc_len
            if end > size:
                raise FileFormatError(Msg("file.err.bgcode_truncated"))
            if btype == _BG_PRINTER_META and printer_meta is None:
                params = f.read(plen)
                data = f.read(csize)
                crc = f.read(crc_len)
                if crc_len and struct.unpack("<I", crc)[0] != zlib.crc32(hdr + (extra if comp else b"") + params + data) & 0xFFFFFFFF:
                    raise FileFormatError(Msg("file.err.bgcode_checksum"))
                if comp not in (0, 1):
                    raise FileFormatError(Msg("file.err.bgcode_compression"))
                if csize > MAX_METADATA:
                    raise FileFormatError(Msg("file.err.bgcode_meta_too_big"))
                data = inflate(data, comp, MAX_METADATA)
                if data is None:
                    raise FileFormatError(Msg("file.err.bgcode_meta_too_big"))
                printer_meta = _ini(data.decode("utf-8", errors="replace"))
            f.seek(end)
            pos = end
            blocks += 1
    if printer_meta is None:
        raise FileFormatError(Msg("file.err.bgcode_no_meta"))
    materials, nozzle = _tools(printer_meta.get("filament_type"), printer_meta.get("nozzle_diameter"),
                               printer_meta.get("filament used [g]"))
    return FileProfile(
        format="bgcode",
        printer_key=printer_meta.get("printer_model") or None,
        nozzle=nozzle,
        materials=materials,
        estimated_s=_duration(printer_meta.get("estimated printing time (normal mode)")),
    )


def _tools(types: Optional[str], nozzles: Optional[str], used: Optional[str]) -> Tuple[Tuple[str, ...], Optional[float]]:
    """Materials and nozzle for the tool heads the file actually uses.

    PrusaSlicer lists the filament type and nozzle for all the heads the printer has (XL:
    "PETG;PLA;PETG;PETG;ABS" and "0.4,0.4,…"), also when the print uses only one. "filament used [g]" has one
    value per head, and 0 means unused (seen in PrusaSlicer 2.9.7 files for XL 2T and 5T, 2026-12-06). Without
    it, or when the count does not match, all the heads count as used. The nozzle is unknown when the used
    heads have different nozzles.
    """
    mats = [m.strip().upper() for m in (types or "").split(";")]
    sizes = [_float(n.strip() or None) for n in (nozzles or "").split(",")]
    idx = list(range(len(mats)))
    grams = [_float(g.strip() or None) for g in (used or "").split(",")] if used else []
    if len(grams) == len(mats) > 1 and all(g is not None for g in grams):
        busy = [i for i, g in enumerate(grams) if g and g > 0]
        if busy:
            idx = busy
    materials = tuple(mats[i] for i in idx if mats[i])
    chosen = {sizes[i] for i in idx if i < len(sizes)} if len(sizes) == len(mats) else set(sizes[:1])
    nozzle = chosen.pop() if len(chosen) == 1 else None
    return materials, nozzle


def _duration(text: Optional[str]) -> Optional[int]:
    if not text:
        return None
    parts = re.findall(r"(\d+)\s*([dhms])", text)
    if not parts:
        return None
    mult = {"d": 86400, "h": 3600, "m": 60, "s": 1}
    return sum(int(n) * mult[u] for n, u in parts)


# --- Prusa .gcode ----------------------------------------------------------
# [ \t]* and not \s*: an empty value ("; printer_model =") must not take the next line along.
_GC_KEY = re.compile(r"^;[ \t]*(printer_model|nozzle_diameter|filament_type|filament used \[g\]|"
                     r"estimated printing time \(normal mode\))[ \t]*=[ \t]*(.*)$", re.M)
# Keys can have dots and underscores (MK3.5, MK3.9S, HT90_HT; OrcaSlicer 2.5.3 writes M862.3 P "MK3.5").
_GC_M862 = re.compile(r'^M862\.3[ \t]+P[ \t]*"?([A-Z0-9][A-Z0-9._+-]*)"?', re.M)


def _read_gcode(path: Path) -> FileProfile:
    size = path.stat().st_size
    chunk = 256 * 1024
    with open(path, "rb") as f:
        head = f.read(chunk)
        if size > chunk:
            f.seek(max(size - chunk, chunk))
        tail = f.read(chunk)
    text = (head + b"\n" + tail).decode("utf-8", errors="replace")
    found: Dict[str, str] = {}
    for m in _GC_KEY.finditer(text):
        found.setdefault(m.group(1), m.group(2).strip())
    # The printer's own model check (M862.3 P "COREONE") goes before "; printer_model", because it is the one
    # the firmware uses. OrcaSlicer writes "printer_model = Prusa CORE One", PrusaSlicer "COREONE" (seen
    # 2026-11-25).
    m = _GC_M862.search(text)
    key = (m.group(1) if m else None) or found.get("printer_model") or None
    if not found and not key:
        raise FileFormatError(Msg("file.err.gcode_no_meta"))
    materials, nozzle = _tools(found.get("filament_type"), found.get("nozzle_diameter"), found.get("filament used [g]"))
    return FileProfile(
        format="gcode",
        printer_key=key,
        nozzle=nozzle,
        materials=materials,
        estimated_s=_duration(found.get("estimated printing time (normal mode)")),
    )


# --- check against a printer --------------------------------------------------
def check(profile: FileProfile, *, vendor: str, model: str, printer_nozzle: Optional[float],
          material: Optional[str] = None, by_side: Optional[Tuple[List[Msg], List[Msg]]] = None) -> Verdict:
    """Compare the file profile with the printer. Order: mismatch before unknown.

    ``by_side``: a two-extruder printer, with the nozzle checked per side (app/domain/extruders.py) as
    (mismatch, unknown); it takes the place of the one-nozzle check.
    """
    mismatch: List[Msg] = []
    unknown: List[Msg] = []
    if profile.format == "source":
        return Verdict(MISMATCH, [Msg("file.chk.needs_slicing")])

    wrong_format = profile.format not in FORMATS_BY_VENDOR.get(vendor, ())
    if wrong_format:  # B5: the vendor's name, not the system's key
        mismatch.append(Msg("file.chk.format", vendor=VENDOR_NAMES.get(vendor, vendor)))

    expected = MODEL_FILE_KEY.get(model)
    if wrong_format:
        pass  # a wrong file type says enough; the model code is not repeated
    elif expected is None:
        unknown.append(Msg("file.chk.model_unconfirmed", model=model))
    elif profile.printer_key is None:
        unknown.append(Msg("file.chk.no_model"))
    elif profile.printer_key not in MODEL_FILE_KEYS[model]:
        mismatch.append(Msg("file.chk.model", file_model=display_model(profile.printer_key), model=model))

    if by_side is not None:
        mismatch.extend(by_side[0])
        unknown.extend(by_side[1])
    elif profile.nozzle is None:
        unknown.append(Msg("file.chk.no_nozzle"))
    elif printer_nozzle is None:
        unknown.append(Msg("file.chk.printer_nozzle_unknown"))
    elif abs(profile.nozzle - printer_nozzle) > NOZZLE_TOLERANCE:
        mismatch.append(Msg("file.chk.nozzle", file_nozzle=f"{profile.nozzle:g}", nozzle=f"{printer_nozzle:g}"))

    mats = set(profile.materials)
    if not mats:
        unknown.append(Msg("file.chk.no_material"))
    elif len(profile.materials) > 1:
        # Multi-filament (docs/features/multi-filament.md): on models where it is turned on, the filaments are
        # mapped to AMS slots when sending. That the printer has an AMS and the slots is checked per printer
        # (JobService.fit).
        from app.domain.slots import is_multi, multi_supported
        if not (multi_supported(vendor, model) and is_multi(profile.to_dict())):
            mismatch.append(Msg("file.chk.multi_material"))
    elif material is not None and mats != {material.upper()}:
        mismatch.append(Msg("file.chk.material", file_material=", ".join(sorted(mats)), material=material))

    if profile.format == "bambu_3mf" and not (profile.plate_param and profile.gcode_md5):
        unknown.append(Msg("file.chk.no_plate"))

    if mismatch:
        return Verdict(MISMATCH, mismatch + unknown)
    if unknown:
        return Verdict(UNKNOWN, unknown)
    return Verdict(OK, [])


# --- thumbnail (image of the job) ------------------------------------------
MAX_THUMB = 2 * 1024 * 1024


def extract_thumbnail(path: Path, filename: str) -> Optional[bytes]:
    """The largest PNG thumbnail from the file, or None. Never fails: an image is decoration, not a requirement.
    """
    try:
        fmt = detect_format(filename)
        if fmt == "bambu_3mf" or (fmt == "source" and filename.lower().endswith(".3mf")):
            with zipfile.ZipFile(path) as z:
                names = [n for n in z.namelist() if re.match(r"^Metadata/plate_\d+\.png$", n)]
                if names:
                    info = z.getinfo(names[0])
                    if info.file_size <= MAX_THUMB:
                        return z.read(info)
        elif fmt == "bgcode":
            return _bgcode_png(path)
        elif fmt == "gcode":
            return _gcode_png(path)
    except (OSError, zipfile.BadZipFile, zlib.error, struct.error, ValueError, binascii.Error):
        return None
    return None


_GCODE_THUMB_SCAN = 4 * 1024 * 1024  # the images come first in the file (PrusaSlicer, OrcaSlicer)


def _gcode_png(path: Path) -> Optional[bytes]:
    """The largest PNG from "; thumbnail begin WxH len" … "; thumbnail end" in plain G-code (base64 in comments).
    """
    best: Optional[bytes] = None
    chunk: Optional[List[str]] = None
    read = 0
    with open(path, "r", encoding="ascii", errors="replace") as f:
        for line in f:
            read += len(line)
            if read > _GCODE_THUMB_SCAN:
                break
            s = line.strip()
            if chunk is None:
                if s.startswith("; thumbnail begin "):
                    chunk = []
            elif s.startswith("; thumbnail end"):
                data = base64.b64decode("".join(chunk), validate=False)
                chunk = None
                if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) <= MAX_THUMB and (best is None or len(data) > len(best)):
                    best = data
            else:
                chunk.append(s.lstrip("; ").strip())
    return best


def _bgcode_png(path: Path) -> Optional[bytes]:
    best: Optional[bytes] = None
    size = path.stat().st_size
    with open(path, "rb") as f:
        head = f.read(10)
        if len(head) < 10 or head[:4] != _BG_MAGIC:
            return None
        crc_len = 4 if struct.unpack_from("<H", head, 8)[0] == 1 else 0
        pos = 10
        while pos < size:
            hdr = f.read(8)
            if len(hdr) < 8:
                break
            btype, comp, usize = struct.unpack("<HHI", hdr)
            csize, hlen = usize, 8
            if comp:
                csize = struct.unpack("<I", f.read(4))[0]
                hlen += 4
            plen = 6 if btype == _BG_THUMBNAIL else 2
            end = pos + hlen + plen + csize + crc_len
            if btype == _BG_THUMBNAIL and comp == 0 and csize <= MAX_THUMB:
                fmt, w, h = struct.unpack("<HHH", f.read(6))
                data = f.read(csize)
                if fmt == 0 and data[:8] == b"\x89PNG\r\n\x1a\n" and (best is None or len(data) > len(best)):
                    best = data
            elif btype == 1:
                break  # the G-code begins; the thumbnails come before it
            f.seek(end)
            pos = end
    return best
