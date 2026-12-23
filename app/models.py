"""Model profiles: what the app knows about each printer model, and how certain it is.

One table instead of scattered constants. Each piece of information has a source:

- ``verified``: confirmed with a real file or a real printer (the date and how are in the comment)
- ``assumed``: from documentation or the community, not checked yet. Used only where a wrong
  answer gives "unknown" and not a wrong action.

The model key in the file is what the file check compares with. If it is missing, the check gives "unknown",
and the job cannot be transferred. See docs/compat-matrix.md.
"""
from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple


SDCARD = "file:///sdcard/{name}"
# Support level per model:
TESTED = "tested"  # reading, file check, material block and start are verified on a printer
ASSUMED = "assumed"  # like tested models in the same family; the operator checks the filament themselves
READ_ONLY = "read_only"  # read only until the model is tested
FTP_ROOT = "ftp:///{name}"


@dataclass(frozen=True)
class ModelProfile:
    vendor: str
    model: str
    file_key: Optional[str]  # printer_model_id (Bambu 3MF) or printer_model (Prusa)
    file_key_source: str  # how the key is confirmed
    nozzles: int = 1  # number of nozzles that can be in use in the same job
    chamber_sensor: Optional[bool] = None  # None = unknown
    chamber_sensor_source: str = "assumed"
    storage: Tuple[str, ...] = ()
    # Bambu: url in project_file. P1S is verified with file:///sdcard/. The H2 series rejects it with
    # PRINT_ERROR_0500_4002. ftp:/// is verified on H2S 2026-11-23 and P2S 2026-11-24.
    start_url: Optional[str] = None
    start_url_source: str = ""
    support: str = ASSUMED
    # Other keys the file check accepts for the model (Prusa XL: OrcaSlicer writes M862.3 P "XL" for all XLs).
    alt_keys: Tuple[str, ...] = ()


STUDIO = "Bambu Studio 02.09.00.74, profiles/BBL/machine (model_id)"

PROFILES: Tuple[ModelProfile, ...] = (
    # Tested on a printer: reading, file check, material block, transfer and start.
    ModelProfile("bambu", "P1S", "C12", "verified 2026-11-22: sliced file and physical printer",
                 chamber_sensor=False, chamber_sensor_source="verified 2026-11-23: P1S sends 5 without a sensor",
                 storage=("sdcard",), start_url=SDCARD, start_url_source="verified 2026-11-23: M3 operator test",
                 support=TESTED),
    ModelProfile("bambu", "P2S", "N7", "verified 2026-11-23: file sliced in Bambu Studio 02.09.01.70",
                 chamber_sensor=True, storage=("sdcard",), start_url=FTP_ROOT,
                 start_url_source="verified 2026-11-24: a P2S test printer started with ftp:/// (job 10)", support=TESTED),
    ModelProfile("bambu", "H2S", "O1S", "verified 2026-11-23: file sliced in Bambu Studio 02.09.01.70",
                 chamber_sensor=True, storage=("sdcard",), start_url=FTP_ROOT,
                 start_url_source="verified 2026-11-23: file:///sdcard rejected with 0500_4002, ftp:/// started (job 7)",
                 support=TESTED),
    # Assumed (operator 2026-11-24): one nozzle, the same interface as the tested ones. The start URL by
    # family (P1/X1/A1 like P1S). A wrong URL gives a rejected start. The operator checks the filament
    # together with the plate.
    ModelProfile("bambu", "X1C", "BL-P001", "verified 2026-11-23: file sliced in Bambu Studio 02.09.01.70",
                 chamber_sensor=True, storage=("sdcard",), start_url=SDCARD, start_url_source="assumed like P1S (family)"),
    ModelProfile("bambu", "X1", "BL-P002", STUDIO, chamber_sensor=True, storage=("sdcard",), start_url=SDCARD,
                 start_url_source="assumed like P1S (family)"),
    ModelProfile("bambu", "X1E", "C13", STUDIO, chamber_sensor=True, storage=("sdcard",), start_url=SDCARD,
                 start_url_source="assumed like P1S (family)"),
    ModelProfile("bambu", "P1P", "C11", STUDIO, chamber_sensor=False, storage=("sdcard",), start_url=SDCARD,
                 start_url_source="assumed like P1S (family)"),
    ModelProfile("bambu", "A1", "N2S", STUDIO, chamber_sensor=False, storage=("sdcard",), start_url=SDCARD,
                 start_url_source="assumed like P1S (family)"),
    ModelProfile("bambu", "A1 mini", "N1", STUDIO, chamber_sensor=False, storage=("sdcard",), start_url=SDCARD,
                 start_url_source="assumed like P1S (family)"),
    # Assumed (operator 2026-12-11): two extruders and a nozzle rack on the right. Each side is checked on its
    # own, and the printer chooses the rack nozzle before a start on the right (docs/features/two-extruders.md).
    # Starts on the left, and on both sides with a hotend swap, were tried on test printer 2026-12-11.
    ModelProfile("bambu", "H2C", "O1C2", "verified 2026-12-11: file sliced in Bambu Studio 02.09.01.70", nozzles=2,
                 chamber_sensor=True, storage=("sdcard",), start_url=FTP_ROOT,
                 start_url_source="verified 2026-12-11: H2C 01.01.05.00 started with ftp:///"),
    # Assumed (operator 2026-12-22): treated like the H2C, two extruders checked per side, with no print tried on
    # a printer. The X2D has two fixed nozzles and no rack; its AMS units sit behind a filament switch and feed
    # both sides. Over FTPS it takes files only with a USB stick in it (X2D test 2026-12-11).
    ModelProfile("bambu", "H2D", "O1D", STUDIO, nozzles=2, chamber_sensor=True, storage=("sdcard",),
                 start_url=FTP_ROOT, start_url_source="assumed like H2S (family)"),
    ModelProfile("bambu", "H2D Pro", "O1E", STUDIO, nozzles=2, chamber_sensor=True, storage=("sdcard",),
                 start_url=FTP_ROOT, start_url_source="assumed like H2S (family)"),
    ModelProfile("bambu", "X2D", "N6", STUDIO, nozzles=2, chamber_sensor=True,
                 chamber_sensor_source="recorded 2026-12-11: only device.ctc.info.temp, no chamber_temper",
                 storage=("sdcard",), start_url=FTP_ROOT, start_url_source="assumed like H2C (two extruders)"),
    # Read only until they are tested: the newest models.
    ModelProfile("bambu", "A2L", "N9", STUDIO, storage=("sdcard",), support=READ_ONLY),
    ModelProfile("bambu", "H3C", "N10", STUDIO, storage=("sdcard",), support=READ_ONLY),
    ModelProfile("prusa", "CORE One", "COREONE", "verified 2026-11-23: sliced bgcode and physical printer",
                 chamber_sensor=None, storage=("usb",), support=TESTED),
    ModelProfile("prusa", "CORE One L", "COREONEL", "verified 2026-11-22: sliced bgcode and physical printer",
                 chamber_sensor=None, storage=("usb",), support=TESTED),
    # Assumed (operator 2026-12-06): full control on test printers, start only with the operator's go-ahead
    # until they are tested. The same PrusaLink as CORE One. The keys are confirmed with files sliced in
    # PrusaSlicer 2.9.7 (2026-12-06), not on a printer. "XL" is the printer's own model check (M862.3 P "XL")
    # in OrcaSlicer 2.5.2 for all XLs.
    ModelProfile("prusa", "MK4S", "MK4S", "verified 2026-12-06: PrusaSlicer 2.9.7 bgcode, not on printer",
                 chamber_sensor=False, storage=("usb",)),
    # MK4 (operator 2026-12-06): a model of its own, because the printer rejects files sliced for MK4S and
    # vice versa. MK4IS is PrusaSlicer's "Original Prusa MK4 Input Shaper" and MK4 the older profile
    # (PrusaResearch 2.5.18). OrcaSlicer 2.5.3 writes M862.3 P "MK4" (seen in a file 2026-12-06).
    ModelProfile("prusa", "MK4", "MK4IS", "PrusaResearch 2.5.18 printer_model; OrcaSlicer 2.5.3 file M862.3 P \"MK4\"",
                 chamber_sensor=False, storage=("usb",), alt_keys=("MK4",)),
    # XL: one model in the app per number of heads. PrusaSlicer has its own keys for Original Prusa XL (XLIS,
    # XL2IS, XL5IS), XL+ (XLP1T, XLP2T, XLP5T) and older profiles (XL, XL2, XL5) (PrusaResearch 2.5.18). The
    # printer checks only M862.3 P "XL" (OrcaSlicer 2.5.3, seen in a file), so all the keys with the same
    # number of heads are accepted.
    ModelProfile("prusa", "XL", "XLIS", "verified 2026-12-06: PrusaSlicer 2.9.7 bgcode, not on printer",
                 chamber_sensor=False, storage=("usb",), alt_keys=("XLP1T", "XL")),
    ModelProfile("prusa", "XL 2T", "XLP2T", "verified 2026-12-06: PrusaSlicer 2.9.7 bgcode, not on printer",
                 nozzles=2, chamber_sensor=False, storage=("usb",), alt_keys=("XL2IS", "XL2", "XL")),
    ModelProfile("prusa", "XL 5T", "XLP5T", "verified 2026-12-06: PrusaSlicer 2.9.7 bgcode, not on printer",
                 nozzles=5, chamber_sensor=False, storage=("usb",), alt_keys=("XL5IS", "XL5", "XL")),
    # One head with Buddy firmware and PrusaLink, like CORE One (operator 2026-12-06: assumed, full control).
    # The keys are printer_model in PrusaResearch 2.5.18 (PrusaSlicer 2.9.7) and the printer's model check
    # M862.3 in OrcaSlicer 2.5.3. MINI covers MINI+ and MK3.5 covers MK3.5S (the same profile in PrusaSlicer).
    # None of them has been tried on a printer.
    ModelProfile("prusa", "MINI", "MINIIS", "PrusaResearch 2.5.18 (MINIIS, MINI); OrcaSlicer 2.5.3 M862.3 P \"MINI\"",
                 chamber_sensor=False, storage=("usb",), alt_keys=("MINI",)),
    ModelProfile("prusa", "MK3.5", "MK3.5", "PrusaResearch 2.5.18; OrcaSlicer 2.5.3 M862.3 P \"MK3.5\"",
                 chamber_sensor=False, storage=("usb",)),
    ModelProfile("prusa", "MK3.9", "MK3.9", "PrusaResearch 2.5.18", chamber_sensor=False, storage=("usb",)),
    ModelProfile("prusa", "MK3.9S", "MK3.9S", "PrusaResearch 2.5.18", chamber_sensor=False, storage=("usb",)),
    # Prusa Pro HT90 (operator 2026-12-06: PrusaLink assumed). The file from PrusaSlicer 2.9.7 is ordinary
    # G-code with gcode_flavor=klipper and host_type=prusalink, "; printer_model = HT90", without M862.3.
    # Heated chamber (M141/M191).
    ModelProfile("prusa", "HT90", "HT90", "verified 2026-12-06: PrusaSlicer 2.9.7 gcode, not on printer",
                 chamber_sensor=True, storage=("usb",)),
    # HT90 with the High Temp hotend: a model of its own (operator 2026-12-06), because the hotend and
    # temperatures differ.
    ModelProfile("prusa", "HT90 HT", "HT90_HT", "PrusaProHT 1.1.1 (PrusaSlicer 2.9.7), not verified",
                 chamber_sensor=True, storage=("usb",)),
)

BY_MODEL: Dict[str, ModelProfile] = {p.model: p for p in PROFILES}


# Form family for the small model image on the tiles (operator test B): our own simple line drawings.
# Pictures (operator 2026-11-25, changed twice 2026-12-07): the tiles show a picture of the enclosed Bambu
# models, the CORE One, the MK4 family and the XL. An
# installation can put its own pictures by the same names in ``printer-images`` in the data folder: those win.
# Without a picture the drawing is shown.
PHOTO_NAMES = ("bambu-h2.png", "bambu-enclosed.png", "prusa-core-one.png", "prusa-mk4.png", "prusa-xl.png",
               "prusa-xl-multi.png")
PHOTO_MAX_BYTES = 200_000  # small enough for a wall with hundreds of tiles
PHOTO_DIR: Optional[Path] = None  # the installation's own pictures; set by the app at start-up
BUILT_IN_PHOTO_DIR: Optional[Path] = Path(__file__).parent / "web" / "static" / "img" / "printers"


PHOTO_RECHECK_S = 30.0  # how long the answer for a name is kept (a picture put in the folder shows after this)
_photo_seen: Dict[str, Tuple[float, tuple, Optional[Path]]] = {}  # name → (when, the folders, answer)


def photo_file(name: str) -> Optional[Path]:
    """The picture by this name: the installation's own when it is there, is a plain file and is small enough,
    else the one that comes with the app. Kept for PHOTO_RECHECK_S: every tile asks, and each answer took three
    file checks (performance review 2026-12-09, N2).
    """
    if name not in PHOTO_NAMES:
        return None
    now = time.monotonic()
    folders = (PHOTO_DIR, BUILT_IN_PHOTO_DIR)
    got = _photo_seen.get(name)
    if got is not None and got[1] == folders and now - got[0] < PHOTO_RECHECK_S:
        return got[2]
    found = _photo_lookup(name)
    _photo_seen[name] = (now, folders, found)
    return found


def _photo_lookup(name: str) -> Optional[Path]:
    for folder in (PHOTO_DIR, BUILT_IN_PHOTO_DIR):
        if folder is None:
            continue
        p = folder / name
        try:
            if not p.is_symlink() and p.is_file() and 0 < p.stat().st_size <= PHOTO_MAX_BYTES:
                return p
        except OSError:
            continue
    return None


OPEN_FRAME = {"P1P", "XL", "XL 2T", "XL 5T"}
BEDSLINGER = {"A1", "A1 mini", "MK4", "MK4S", "MK3.9", "MK3.9S", "MK3.5", "MINI+", "MINI"}


def form_family(vendor: str, model: str) -> str:
    """"enclosed" (enclosed cube), "open" (open frame), "bedslinger" (moving bed) or "prusa-enclosed"."""
    if model in BEDSLINGER:
        return "bedslinger"
    if model in OPEN_FRAME:
        return "open"
    if vendor == "prusa":
        return "prusa-enclosed"
    return "enclosed"


def model_photo(vendor: str, model: str) -> Optional[str]:
    """The address of the picture of the printer, for the enclosed Bambu models (the H2
    series and the rest: P1S, P2S, X1) and Prusa CORE One and CORE One L, the MK4 family, and XL with one
    tool head or with several. None when there is no such picture or the model has none: then the line drawing
    is shown.
    """
    up = model.upper()
    if vendor == "prusa":
        name = ("prusa-core-one.png" if up.startswith("CORE ONE") else
                "prusa-mk4.png" if up.startswith(("MK4", "MK3.9")) else
                "prusa-xl.png" if up == "XL" else
                "prusa-xl-multi.png" if up.startswith("XL ") else None)
    elif vendor == "bambu" and form_family(vendor, model) == "enclosed":
        name = "bambu-h2.png" if model.upper().startswith("H2") else "bambu-enclosed.png"
    else:
        name = None
    return f"/printer-images/{name}" if name and photo_file(name) is not None else None


def models_for(vendor: str) -> List[str]:
    return [p.model for p in PROFILES if p.vendor == vendor]


# Camera on the local network (phase 5). Source: OpenBambuAPI video.md (read 2026-11-24), not verified on a
# printer yet. P1 and A1: JPEG images over TLS on port 6000. X1, P2S and H2: RTSPS on port 322 (on H2
# "LAN-only liveview" must be turned on on the screen). Prusa CORE One: the camera is made for Prusa Connect,
# no documented local access.
CAMERA_JPEG, CAMERA_RTSPS = "jpeg6000", "rtsps"


def camera_kind(vendor: str, model: str) -> Optional[str]:
    if vendor != "bambu":
        return None
    if model.startswith(("P1", "A1")):
        return CAMERA_JPEG
    if model.startswith(("X1", "H2")) or model == "P2S":
        return CAMERA_RTSPS
    return None  # unknown for newer models until it is documented


# The short model label on the Status tiles (1.0.14, operator review: a label in place of the drawn icon). Most
# model names are short already ("P2S", "MK4S"); the long ones get the short form their owners use. The full
# name is in the label's title and in the printer's panel.
SHORT_MODEL = {"CORE One": "C1", "CORE One L": "C1L", "A1 mini": "A1m", "H2D Pro": "H2DP", "HT90 HT": "HT90HT"}


def model_short(model: Optional[str]) -> str:
    """The model as a label of a few characters: "P2S", "C1L". An unknown long name keeps its first word and
    its first part with a number, so "Kobra 2" and "Kobra 3" stay apart ("Kobra2", "Kobra3")."""
    model = (model or "").strip()
    if model in SHORT_MODEL:
        return SHORT_MODEL[model]
    if len(model) <= 6:
        return model
    words = model.split()
    num = next((w for w in words[1:] if any(ch.isdigit() for ch in w)), "")
    return words[0][:8 - min(len(num), 4)] + num[:4]


def model_long(model: Optional[str]) -> str:
    """The label with what tells two models apart: the short label, then the remaining words ("Kobra2 Pro")."""
    model = (model or "").strip()
    short = model_short(model)
    if model in SHORT_MODEL or len(model) <= 6:
        return short
    words = model.split()
    num = next((w for w in words[1:] if any(ch.isdigit() for ch in w)), "")
    rest = [w for w in words[1:] if w != num]
    return " ".join([short] + rest)


def model_labels(models: Iterable[Optional[str]]) -> Dict[str, str]:
    """The tile label for each model in the farm. Two models that would share a short label ("Kobra 2 Pro" and
    "Kobra 2 Max" are both "Kobra2") get the long one each ("Kobra2 Pro", "Kobra2 Max")."""
    names = sorted({(m or "").strip() for m in models})
    seen: Dict[str, int] = {}
    for m in names:
        seen[model_short(m)] = seen.get(model_short(m), 0) + 1
    return {m: model_long(m) if seen[model_short(m)] > 1 else model_short(m) for m in names}


def profile(model: str) -> Optional[ModelProfile]:
    return BY_MODEL.get(model)


def file_key(model: str) -> Optional[str]:
    p = BY_MODEL.get(model)
    return p.file_key if p else None


def start_url(model: str) -> str:
    p = BY_MODEL.get(model)
    return p.start_url if p and p.start_url else SDCARD


def has_chamber_sensor(model: str) -> bool:
    p = BY_MODEL.get(model)
    return bool(p and p.chamber_sensor)


VENDOR_NAMES = {"bambu": "Bambu Lab", "prusa": "Prusa"}


def model_for_key(key: Optional[str]) -> Optional[ModelProfile]:
    """The model a sliced file is made for (the key in the file, for example "O1S"), or None."""
    if not key:
        return None
    return next((p for p in PROFILES if p.file_key == key), None) or next((p for p in PROFILES if key in p.alt_keys), None)


def display_model(key: Optional[str]) -> str:
    """"Bambu Lab H2S" for the key "O1S". An unknown key is shown as it is (B5: without parentheses)."""
    p = model_for_key(key)
    if p is None:
        return key or "?"
    return f"{VENDOR_NAMES.get(p.vendor, p.vendor)} {p.model}"


def read_only_model(model: str) -> bool:
    """The model is supported only for reading (no files or start commands)."""
    p = BY_MODEL.get(model)
    return bool(p and p.support == READ_ONLY)


def assumed_model(model: str) -> bool:
    """The model is not tested on a printer. The interpretation of slots and material is not confirmed."""
    p = BY_MODEL.get(model)
    return bool(p and p.support == ASSUMED)
