"""Texts for Bambu error codes (HMS and print_error), imported from Bambu Studio.

The app does not ship the texts itself: Bambu Studio is AGPL-3.0 and the texts belong to Bambu. The
administrator imports the files from a local Bambu Studio installation or uploads them (decision 2026-11-23).

File format (verified against Bambu Studio, 2026-11-23): ``hms_<language>_<device>.json`` with
``data.device_hms.<language>[] = {ecode: "0700600000020001", intro: "..."}`` and
``data.device_error.<language>[] = {ecode: "07008010", intro: "..."}``.

Codes in the app: ``HMS_0700_6000_0002_0001`` and ``PRINT_ERROR_0700_8010`` (see adapters/bambu/codec.py).
Display: override on the translation page (``hms.<code>``) → the text for the printer's model → the shared
text.

Per model (beta report #17, operator 2026-11-27): the suffix in the file name (``093``, ``22E``, ``31B`` …) is
the first three characters of the serial number. The same code can mean something else on another model (1596
of 8358 codes in Bambu Studio 2.x). A shared text is stored only when all the model files that have the code
agree, and at least two have it. If there is no text for the model and no shared text, only the code is shown
(unknown text), never a text from another model.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Dict, Iterable, Optional, Tuple

from app.auth import now_iso
from app.db import Database
from app.i18n import DEFAULT_LANG, Translator

FILE_RE = re.compile(r"^hms_([A-Za-z\-]+)_([A-Za-z0-9]+)\.json$")
MAX_FILE = 20 * 1024 * 1024
# Bambu language code → language code in the app (only languages the app can show are stored)
LANG_MAP = {"en": "en"}

# B2 (operator 2026-12-10): a code Bambu gives no text for gets a hint from the codes next to it on the same model,
# "probably the camera or USB storage". The words are looked for in the English texts; the hint is our own text
# (hms.fam.*), marked "probably", and never a text Bambu wrote for another code or model.
FAMILIES = (
    ("camera", re.compile(r"\bcamera|live ?view", re.I)),
    ("lidar", re.compile(r"lidar", re.I)),
    ("storage", re.compile(r"\bUSB\b|storage|SD card|micro ?SD", re.I)),
    ("ams", re.compile(r"\bAMS\b")),
    ("nozzle", re.compile(r"nozzle|hot ?end|extruder", re.I)),
    ("bed", re.compile(r"heat ?bed|hot ?bed|build plate", re.I)),
    ("fan", re.compile(r"\bfans?\b", re.I)),
    ("filament", re.compile(r"filament", re.I)),
    ("motion", re.compile(r"motor|\baxis|homing", re.I)),
    ("door", re.compile(r"\bdoor\b", re.I)),
    ("chamber", re.compile(r"chamber", re.I)),
    ("cutter", re.compile(r"cutter", re.I)),
    ("network", re.compile(r"wi-?fi|network|\bcloud\b", re.I)),
    ("power", re.compile(r"power supply|voltage", re.I)),
    ("firmware", re.compile(r"firmware|upgrade", re.I)),
)


# Codes the app knows to be a note, not a fault: shown calmly in the printer panel with the app's own text (en.json
# ``hms.<code>``), never on the tile or as a warning. HMS_0500_0600_0002_0070: Bambu has no text. Test on the farm
# 2026-12-11: a P2S on firmware 01.02.00.00 sets it at start-up when LAN-only liveview is off, and it stays until
# the next restart, also after liveview is turned on (30 of 30 with liveview off had it, 0 of 11 with it on).
APP_NOTES = {"HMS_0500_0600_0002_0070": "hms.note.liveview_off_at_start"}  # code → the app's text


class HmsImportError(Exception):
    pass


def hms_code(ecode: str) -> Optional[str]:
    e = ecode.strip().upper()
    if re.fullmatch(r"[0-9A-F]{16}", e):
        return "HMS_" + "_".join(e[i:i + 4] for i in range(0, 16, 4))
    if re.fullmatch(r"[0-9A-F]{8}", e):
        return f"PRINT_ERROR_{e[:4]}_{e[4:]}"
    return None


def normal_code(raw: str) -> Optional[str]:
    """A code as a person types or copies it, in the form the catalogue uses, or None: "0500-0600-0002-0074" and
    "0500 0600 0002 0074" become HMS_0500_0600_0002_0074, "0700-8010" PRINT_ERROR_0700_8010, a bare 16 or 8 hex digits go through hms_code()."""
    s = re.sub(r"[\s-]+", "_", (raw or "").strip().upper())
    if re.fullmatch(r"[0-9A-F]{4}(_[0-9A-F]{4}){3}", s):
        s = "HMS_" + s
    elif re.fullmatch(r"[0-9A-F]{4}_[0-9A-F]{4}", s):  # a print error as the tile shows it, 0700-8010
        s = "PRINT_ERROR_" + s
    s = hms_code(s) or s
    return s if re.fullmatch(r"[A-Z0-9_]{1,64}", s) else None


def device_of(serial: Optional[str]) -> Optional[str]:
    """The model key in Bambu Studio's file name: the first three characters of the serial number."""
    s = (serial or "").strip().upper()
    return s[:3] if len(s) >= 3 else None


def parse_file(name: str, data: bytes) -> Tuple[str, Dict[str, str], Optional[str]]:
    """Returns (language, {code: text}, version). Raises HmsImportError on an unknown format."""
    m = FILE_RE.match(Path(name).name)
    if not m:
        raise HmsImportError(f"unexpected file name: {Path(name).name}")
    lang = m.group(1)
    if len(data) > MAX_FILE:
        raise HmsImportError("file too large")
    try:
        doc = json.loads(data.decode("utf-8"))
        payload = doc["data"]
    except (ValueError, KeyError, TypeError, UnicodeDecodeError) as exc:
        raise HmsImportError(f"not a Bambu Studio HMS file ({type(exc).__name__})")
    if not isinstance(payload, dict):
        raise HmsImportError("not a Bambu Studio HMS text file")
    out: Dict[str, str] = {}
    for section in ("device_hms", "device_error"):
        entries = (payload.get(section) or {}).get(lang) or []
        for e in entries:
            if not isinstance(e, dict):
                continue
            code = hms_code(str(e.get("ecode", "")))
            text = str(e.get("intro") or "").strip()
            if code and text and code not in out:
                out[code] = text[:1000]
    return lang, out, str(doc.get("ver")) if doc.get("ver") is not None else None


class HmsCatalog:
    def __init__(self, db: Database) -> None:
        self.db = db
        self._cache: Dict[Tuple[str, str], str] = {}
        self._dev: Dict[Tuple[str, str, str], str] = {}
        self.reload()

    def reload(self) -> None:
        self._cache = {(r["code"], r["lang"]): r["text"] for r in self.db.all("SELECT code, lang, text FROM hms_texts")}
        self._dev = {(r["code"], r["lang"], r["device"]): r["text"]
                     for r in self.db.all("SELECT code, lang, device, text FROM hms_device_texts")}
        self._devices = sorted({d for _, _, d in self._dev})
        self._families: Dict[Tuple[str, Optional[str]], Tuple[str, ...]] = {}

    def count(self) -> int:
        return len({c for c, _ in self._cache} | {c for c, _, _ in self._dev})

    def devices(self) -> list:
        """The model keys (the start of the serial number) that have their own texts."""
        return list(self._devices)

    def legacy(self) -> bool:
        """Imported before the texts were stored per model: must be imported again."""
        last = self.last_import()
        return bool(last) and not last.get("devices")

    def last_import(self) -> Optional[Dict]:
        r = self.db.one("SELECT * FROM hms_imports ORDER BY id DESC LIMIT 1")
        return dict(r) if r else None

    def text(self, code: str, lang: str, tr: Optional[Translator] = None, *, device: Optional[str] = None,
             any_device: bool = False) -> Optional[str]:
        """Text for the code. ``device`` = the printer's model key (see device_of). ``any_device``: without a
        model, take the first model text when there is no shared one (only for searching in text, for example
        the safety monitoring). The order is that of ``lookup``."""
        return self.lookup(code, lang, tr, device=device, any_device=any_device)[0]

    def lookup(self, code: str, lang: str, tr: Optional[Translator] = None, *, device: Optional[str] = None,
               any_device: bool = False) -> Tuple[Optional[str], bool]:
        """The text for the code and whether it is the reader's own (saved under Settings), not Bambu's.

        The order (Kvalitet 2, 2026-12-22): the reader's own text in this language, Bambu's text in this language,
        the reader's own English text, Bambu's English. So an English own text never hides Bambu's Ukrainian,
        and Bambu's text is never labelled as own (review L2).
        """
        key = f"hms.{code}"
        if tr is not None:
            ov = tr.override(key, lang)
            if ov is not None:
                return ov, True
        t = self._in(code, lang, device, any_device)
        if t or lang == DEFAULT_LANG:
            return t, False
        if tr is not None:
            ov = tr.override(key, DEFAULT_LANG)
            if ov is not None:
                return ov, True
        return self._in(code, DEFAULT_LANG, device, any_device), False

    def _in(self, code: str, lang: str, device: Optional[str], any_device: bool) -> Optional[str]:
        """Bambu's text in one language: the model's own, then the shared one, then (any_device) any model's."""
        if device:
            t = self._dev.get((code, lang, device))
            if t:
                return t
        t = self._cache.get((code, lang))
        if t or not any_device:
            return t
        for d in self._devices:
            t = self._dev.get((code, lang, d))
            if t:
                return t
        return None

    def families(self, code: str, device: Optional[str] = None) -> Tuple[str, ...]:
        """For a code without text: what the codes next to it on the same model are about, at most two families
        (keys of FAMILIES), most common first. Empty when fewer than two neighbours have a text or they do not
        agree. Neighbours: the same first three groups (HMS_0500_0600_0002_*), else the first two; a print error
        (PRINT_ERROR_0300_*) has only the first."""
        key = (code, device)
        if key not in self._families:
            self._families[key] = self._find_families(code, device)
        return self._families[key]

    def _find_families(self, code: str, device: Optional[str]) -> Tuple[str, ...]:
        if device:
            pool = {c: t for (c, l, d), t in self._dev.items() if d == device and l == DEFAULT_LANG and c != code and t}
        else:
            pool = {c: t for (c, l), t in self._cache.items() if l == DEFAULT_LANG and c != code and t}
        parts = code.split("_")
        texts: list = []  # a code with too few groups (PRUSALINK) has no neighbours
        # The wider cut only for HMS_ codes: for PRINT_ERROR_0300_400C it would be PRINT_ERROR_, every print
        # error on the model (Kvalitet L4).
        for cut in ((1, 2) if code.startswith("HMS_") else (1,)):
            if len(parts) - cut < 2:
                break
            prefix = "_".join(parts[:-cut]) + "_"
            texts = [t for c, t in pool.items() if c.startswith(prefix)]
            if len(texts) >= 2:
                break
        else:
            return ()
        if len(texts) < 2:
            return ()
        need = max(2, -(-len(texts) * 2 // 5))  # at least two, and at least 40 % of the neighbours
        counts = [(sum(1 for t in texts if rx.search(t)), name) for name, rx in FAMILIES]
        hits = sorted((c for c in counts if c[0] >= need), key=lambda c: -c[0])
        return tuple(name for _, name in hits[:2])

    def import_files(self, files: Iterable[Tuple[str, bytes]], actor: Optional[str], source: str) -> Dict[str, int]:
        per_dev: Dict[Tuple[str, str, str], str] = {}
        n_files, version, skipped = 0, None, 0
        for name, data in files:
            try:
                lang, texts, ver = parse_file(name, data)
            except HmsImportError:
                skipped += 1
                continue
            app_lang = LANG_MAP.get(lang)
            if app_lang is None:
                skipped += 1  # languages the app does not show (de, fr, action, ...)
                continue
            device = FILE_RE.match(Path(name).name).group(2).upper()
            n_files += 1
            version = max(version or "", ver or "") or version
            for code, text in texts.items():
                per_dev.setdefault((code, app_lang, device), text)
        if not n_files:
            raise HmsImportError("no usable HMS files (expected hms_en_*.json from Bambu Studio)")
        seen: Dict[Tuple[str, str], set] = {}
        for (code, lang, _d), text in per_dev.items():
            seen.setdefault((code, lang), set()).add(text)
        count: Dict[Tuple[str, str], int] = {}
        for (code, lang, _d) in per_dev:
            count[(code, lang)] = count.get((code, lang), 0) + 1
        common = {k: next(iter(v)) for k, v in seen.items() if len(v) == 1 and count[k] >= 2}
        devices = sorted({d for _, _, d in per_dev})
        with self.db.transaction():
            self.db.execute("DELETE FROM hms_texts")
            self.db.execute("DELETE FROM hms_device_texts")
            self.db.executemany("INSERT INTO hms_texts (code, lang, text) VALUES (?,?,?)",
                                ((c, l, t) for (c, l), t in common.items()))
            self.db.executemany("INSERT INTO hms_device_texts (code, lang, device, text) VALUES (?,?,?,?)",
                                ((c, l, d, t) for (c, l, d), t in per_dev.items()))
            codes = len({c for c, _, _ in per_dev})
            self.db.execute("INSERT INTO hms_imports (at, actor, source, files, codes, version, devices) "
                            "VALUES (?,?,?,?,?,?,?)", (now_iso(), actor, source, n_files, codes, version, ",".join(devices)))
        self.reload()
        return {"files": n_files, "codes": codes, "skipped": skipped, "devices": devices}

    def import_dir(self, directory: str, actor: Optional[str]) -> Dict[str, int]:
        d = Path(directory).expanduser()
        if not d.is_dir():
            raise HmsImportError("folder not found")
        files = [(p.name, p.read_bytes()) for p in sorted(d.glob("hms_*.json")) if p.stat().st_size <= MAX_FILE]
        return self.import_files(files, actor, str(d))
