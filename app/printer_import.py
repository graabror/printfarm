"""Bulk import of printers from a template (docs/features/printer-import.md).

The administrator downloads a template (.xlsx, or .csv), fills in one printer per row and uploads it. ``read_table``
reads the file, ``plan`` says per row what will happen (New, Update, Unchanged or Error with the reason) without
changing anything or contacting a printer, and ``apply`` saves the rows that have no error, in one transaction.

A row is the same printer as one already here when the serial number matches (Bambu Lab) or else the vendor and
the address (like ``import-printers`` and the setup import). On such a printer a filled cell overwrites and an
empty cell keeps what is there, access code and password included. A rack named in the file that does not exist
is created. Rows whose first filled cell starts with ``#`` are skipped: the template's examples.

Access codes and passwords are secrets: they are never shown back, logged or written to disk. Between the check
and the save the web page keeps them in memory, sealed (``seal_table``).
"""
from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

from app import xlsx
from app.i18n import I18N_DIR, LANGS, Msg
from app.printers import FEEDER_RE, MODELS, PrinterInput, PrinterRepo, ValidationError
from app.racks import MAX_LEVEL, SHORT_RE, RackError, RackRepo, _validate as validate_rack_name

COLUMNS: Tuple[str, ...] = ("name", "vendor", "model", "host", "serial", "access_code", "username", "password",
                            "rack", "level", "position", "short_name", "feeder", "read_only")
REQUIRED = ("name", "model", "host")
SECRET_COLUMNS = ("access_code", "username", "password")
WIDTHS = (22, 12, 12, 18, 20, 14, 14, 16, 14, 7, 7, 12, 14, 10)
MAX_BYTES = 1 << 20  # 1 MB: a thousand rows fill about a tenth of it
MAX_ROWS = 1000
VENDOR_NAMES = {"bambu": "Bambu Lab", "prusa": "Prusa"}

T = Callable[..., str]


class FileError(Exception):
    """The file as a whole cannot be read. ``msg`` is translatable."""

    def __init__(self, key: str, **params: Any) -> None:
        self.msg = Msg(key, **params)
        super().__init__(str(self.msg))


# --- words in the file ----------------------------------------------------------------------------------
def _norm(text: str) -> str:
    return " ".join(str(text).replace("*", " ").replace("_", " ").split()).casefold()


@lru_cache(maxsize=1)
def _base_texts() -> Dict[str, Dict[str, str]]:
    out = {}
    for lang in LANGS:
        try:
            out[lang] = json.loads((I18N_DIR / f"{lang}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):  # pragma: no cover - the files are part of the app
            out[lang] = {}
    return out


def _words(key: str) -> List[str]:
    """The text of ``key`` in every language, normalised: a file may come from someone using another one."""
    return [_norm(d[key]) for d in _base_texts().values() if d.get(key)]


@lru_cache(maxsize=1)
def _aliases() -> Dict[str, str]:
    out: Dict[str, str] = {}
    for col in COLUMNS:
        for w in [_norm(col)] + _words(f"pimport.col.{col}"):
            out.setdefault(w, col)
    return out


def _yes_no(value: str) -> Optional[bool]:
    v = _norm(value)
    if v in ("1", "true", "x", "y", "j") or v in _words("pimport.val.yes") + ["yes", "ja"]:
        return True
    if v in ("0", "false", "n") or v in _words("pimport.val.no") + ["no", "nei"]:
        return False
    raise ValueError(value)


def _vendor(value: str) -> Optional[str]:
    v = _norm(value)
    if not v:
        return None
    for key, name in VENDOR_NAMES.items():
        if v in (key, _norm(name)):
            return key
    raise ValueError(value)


def _model(value: str, vendor: Optional[str]) -> Optional[Tuple[str, str]]:
    """(vendor, model) with the model's own spelling, or None."""
    v = _norm(value)
    for vend, models in MODELS.items():
        if vendor and vend != vendor:
            continue
        for m in models:
            if _norm(m) == v:
                return vend, m
    return None


AMS_RE = re.compile(r"^(?:ams\s*)?([1-4])\s*[-/ .:]\s*([1-4])$")
HT_RE = re.compile(r"^ams\s*ht\s*([1-8])$")  # an AMS HT: "AMS HT 1" (unit 128) to "AMS HT 8"


def feeder_value(text: str) -> Optional[str]:
    """``external`` or ``ams:N`` from what the file says: external, AMS 1-2, ams:5. Empty is None."""
    v = _norm(text)
    if not v:
        return None
    if v == "external" or v in _words("pimport.val.external"):
        return "external"
    if FEEDER_RE.match(v):
        return v
    m = HT_RE.match(v)
    if m:
        return f"ams:{(int(m.group(1)) + 127) * 4}"
    m = AMS_RE.match(v)
    if m:
        return f"ams:{(int(m.group(1)) - 1) * 4 + int(m.group(2)) - 1}"
    raise ValueError(text)


def feeder_text(feeder: Optional[str], t: T) -> str:
    if not feeder or feeder == "single":
        return ""
    if feeder == "external":
        return t("pimport.val.external")
    if feeder.startswith("external:"):  # the left or right spool on two extruders; read back as it is written
        return feeder
    n = int(feeder.split(":", 1)[1])
    if n >= 512:  # AMS HT, unit 128–135: "AMS HT 1"
        return f"AMS HT {n // 4 - 127}"
    return f"AMS {n // 4 + 1}-{n % 4 + 1}"


def _uncell(value: str) -> str:
    """A cell value as typed: the guard against formulas the CSV template puts in front is taken off."""
    v = str(value).strip()
    if len(v) > 1 and v[0] == "'" and v[1] in "=+-@":
        return v[1:]
    return v


# --- reading the file -------------------------------------------------------------------------------------
def _csv_rows(raw: bytes) -> List[List[str]]:
    if b"\x00" in raw[:4096]:
        raise FileError("pimport.err.format")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp1252", errors="replace")  # "CSV" from an older Excel; the help asks for UTF-8
    first = next((ln for ln in text.splitlines() if ln.strip()), "")
    if first.lower().startswith("sep=") and len(first) >= 5:
        delim, text = first[4], text.split("\n", 1)[1] if "\n" in text else ""
    else:
        delim = max((";", ",", "\t"), key=first.count)
    try:
        return [list(r) for r in csv.reader(io.StringIO(text), delimiter=delim)]
    except csv.Error as exc:
        raise FileError("pimport.err.format") from exc


class Table(list):
    """The printer rows, (row number in the sheet, {column: value}), and ``skipped``: the numbers of the rows
    that start with # (the examples, or a row someone commented out), so the check can say so."""

    skipped: List[int]


def read_table(raw: bytes) -> "Table":
    """(row number in the sheet, {column: value}) for every printer row. Raises ``FileError``."""
    if len(raw) > MAX_BYTES:
        raise FileError("pimport.err.too_big")
    if not raw.strip():
        raise FileError("pimport.err.empty")
    if xlsx.is_xlsx(raw):
        try:
            rows = xlsx.read_first_sheet(raw, MAX_ROWS + 200)
        except xlsx.XlsxError as exc:
            if exc.kind == "rows":
                raise FileError("pimport.err.too_many", n=MAX_ROWS) from exc
            if exc.kind == "cols":
                raise FileError("pimport.err.too_wide", n=xlsx.MAX_COLS) from exc
            raise FileError("pimport.err.format") from exc
    else:
        rows = _csv_rows(raw)
    header_at = next((i for i, r in enumerate(rows) if any(str(c).strip() for c in r)), None)
    if header_at is None:
        raise FileError("pimport.err.empty")
    cols: Dict[int, str] = {}
    aliases = _aliases()
    for i, cell in enumerate(rows[header_at]):
        col = aliases.get(_norm(cell))
        if col and col not in cols.values():
            cols[i] = col
    missing = [c for c in REQUIRED if c not in cols.values()]
    if missing:
        raise FileError("pimport.err.headers")
    out = Table()
    out.skipped = []
    for n, row in enumerate(rows[header_at + 1:], start=header_at + 2):
        cells = {col: _uncell(row[i]) if i < len(row) else "" for i, col in cols.items()}
        filled = [_uncell(c) for c in row if str(c).strip()]
        if not filled:
            continue
        if filled[0].startswith("#"):
            out.skipped.append(n)
            continue
        out.append((n, cells))
        if len(out) > MAX_ROWS:
            raise FileError("pimport.err.too_many", n=MAX_ROWS)
    if not out:
        raise FileError("pimport.err.empty")
    return out


def seal_table(table: List[Tuple[int, Dict[str, str]]], box: Any) -> List[Tuple[int, Dict[str, Any]]]:
    """The table with the secret cells sealed, to keep between the check and the save."""
    out = []
    for n, cells in table:
        secret = {k: cells[k] for k in SECRET_COLUMNS if cells.get(k)}
        rest: Dict[str, Any] = {k: v for k, v in cells.items() if k not in SECRET_COLUMNS}
        rest["_sealed"] = box.seal(secret) if secret else None
        out.append((n, rest))
    return out


def open_table(sealed: List[Tuple[int, Dict[str, Any]]], box: Any) -> List[Tuple[int, Dict[str, str]]]:
    out = []
    for n, rest in sealed:
        cells = {k: v for k, v in rest.items() if k != "_sealed"}
        if rest.get("_sealed") is not None:
            cells.update(box.open(rest["_sealed"]))
        out.append((n, cells))
    return out


# --- the plan --------------------------------------------------------------------------------------------
@dataclass
class Row:
    line: int
    name: str
    status: str = "error"  # new | update | same | error
    errors: List[Msg] = field(default_factory=list)
    changes: List[str] = field(default_factory=list)  # column keys; "secret" for the access code or password
    secret: str = ""  # set | changes | removed (new address, no code) | "" (none given, or the same as stored)
    new_rack: Optional[str] = None
    pid: Optional[str] = None
    vendor: str = ""
    model: str = ""
    inp: Optional[PrinterInput] = None
    rack: Optional[str] = None  # a rack id, or "new:<name>"
    level: Optional[int] = None
    position: Optional[int] = None
    short_name: Optional[str] = None
    place_changed: bool = False


def _int(value: str, key: str, low: int, high: int, errors: List[Msg]) -> Optional[int]:
    v = value.strip()
    if not v:
        return None
    try:
        n = int(float(v.replace(",", ".")))
        if float(v.replace(",", ".")) != n or not low <= n <= high:
            raise ValueError(v)
    except ValueError:
        errors.append(Msg(key))
        return None
    return n


def plan(repo: PrinterRepo, racks: RackRepo, table: Sequence[Tuple[int, Dict[str, str]]]) -> List[Row]:
    """What saving the table would do, row by row. Changes nothing and contacts no printer."""
    existing = {p["id"]: p for p in repo.list()}
    by_serial = {str(p["serial"]).upper(): p["id"] for p in existing.values() if p["vendor"] == "bambu" and p["serial"]}
    by_host = {(p["vendor"], str(p["host"]).strip().lower()): p["id"] for p in existing.values() if p["host"]}
    rack_ids = {r.name.casefold(): r.id for r in racks.list() if not r.simulated}
    seen: Dict[Tuple[str, ...], int] = {}
    seen_place: Dict[Tuple[str, ...], int] = {}
    out: List[Row] = []
    for line, cells in table:
        g = lambda k: (cells.get(k) or "").strip()  # noqa: E731
        row = Row(line=line, name=g("name"))
        errs = row.errors
        try:
            vendor = _vendor(g("vendor"))
        except ValueError:
            errs.append(Msg("printer.err.vendor"))
            vendor = None
        found = _model(g("model"), vendor) if g("model") else None
        if g("model") and found is None and not errs:
            # Another vendor's model only when both are filled in; otherwise the model is unknown (or misspelt).
            errs.append(Msg("printer.err.model") if vendor and _model(g("model"), None)
                        else Msg("pimport.err.model_unknown", model=g("model")[:40]))
        if found:
            vendor = found[0]
        if vendor is None and not errs:
            errs.append(Msg("printer.err.vendor"))
        row.vendor, row.model = vendor or "", found[1] if found else g("model")
        host = g("host")
        serial = g("serial").upper()
        # The same printer as one here: the serial number first, then the vendor and the address.
        pid_serial = by_serial.get(serial) if vendor == "bambu" and serial else None
        pid_host = by_host.get((vendor or "", host.lower())) if host else None
        if pid_serial and pid_host and pid_serial != pid_host:
            errs.append(Msg("pimport.err.conflict"))
        pid = pid_serial or pid_host
        keys: List[Tuple[str, ...]] = []
        if vendor == "bambu" and serial:
            keys.append(("serial", serial))
        if host:
            keys.append(("host", vendor or "", host.lower()))
        if pid:  # two rows that find the same printer here by different keys (code review 2026-12-08)
            keys.append(("pid", pid))
        dup = next((seen[k] for k in keys if k in seen), None)
        if dup is not None:
            errs.append(Msg("pimport.err.dup", n=dup))
        for k in keys:
            seen.setdefault(k, line)
        old = existing.get(pid) if pid else None
        row.pid = pid
        if errs:
            out.append(row)
            continue
        assert vendor is not None
        username = g("username") or None
        password = g("password") or None
        if old and vendor == "prusa" and password and not username:
            username = repo.secret(pid).get("username") or None
        try:
            feeder = feeder_value(g("feeder"))
        except ValueError:
            errs.append(Msg("pimport.err.feeder"))
            feeder = None
        if vendor == "prusa":
            feeder = None
        read_only: Optional[bool] = None
        if g("read_only"):
            try:
                read_only = _yes_no(g("read_only"))
            except ValueError:
                errs.append(Msg("pimport.err.read_only"))
        inp = PrinterInput(
            name=g("name") or (old["name"] if old else ""), vendor=vendor,
            model=row.model or (old["model"] if old else ""), host=host or (old["host"] if old else ""),
            serial=serial or (old["serial"] if old else None), access_code=g("access_code") or None,
            username=username, password=password,
            stale_after_s=old["stale_after_s"] if old else None,
            feeder=feeder or (old.get("feeder") if old else None),
            read_only=read_only if read_only is not None else (None if old else False),
        )
        if not old and inp.secret() is None:
            errs.append(Msg("pimport.err.secret_new"))
        try:
            inp.validate(require_secret=False)
        except ValidationError as exc:
            errs.append(exc.msg)
        row.name = inp.name
        # The place in a rack. On a printer here an empty cell keeps its place.
        level = _int(g("level"), "rack.err.level", 1, MAX_LEVEL, errs)
        position = _int(g("position"), "rack.err.position", 1, 999, errs)
        short = g("short_name") or None
        if short and not SHORT_RE.match(short):
            errs.append(Msg("rack.err.short"))
        rack: Optional[str] = None
        if g("rack"):
            rack = rack_ids.get(g("rack").casefold())
            if rack is None:
                try:
                    name = validate_rack_name(g("rack"), None)
                    rack, row.new_rack = "new:" + name.casefold(), name
                except RackError as exc:
                    errs.append(exc.msg)
        elif old:
            rack = old.get("rack_id")
        elif level or position:
            errs.append(Msg("pimport.err.no_rack"))
        if old:
            same_shelf = rack == old.get("rack_id") and (level if g("level") else old.get("level")) == old.get("level")
            row.level = level if g("level") else (old.get("level") if rack == old.get("rack_id") else None)
            row.position = position if g("position") else (old.get("position") if same_shelf else None)
            row.short_name = short or old.get("short_name")
        else:
            row.level, row.position, row.short_name = level, position, short
        row.rack = rack
        # Two rows for one place or one short name: the second would push the first along (code review 2026-12-08).
        place_keys: List[Tuple[str, ...]] = []
        if rack and row.position is not None:
            place_keys.append(("place", rack, str(row.level), str(row.position)))
        if row.short_name:
            place_keys.append(("short", row.short_name.casefold()))
        for k in place_keys:
            if k in seen_place:
                errs.append(Msg("pimport.err.place_dup" if k[0] == "place" else "pimport.err.short_dup", n=seen_place[k]))
            else:
                seen_place[k] = line
        if errs:
            out.append(row)
            continue
        row.inp = inp
        if not old:
            row.status, row.secret = "new", "set"
            row.place_changed = bool(rack or short)
            out.append(row)
            continue
        for col, new, before in (("name", inp.name, old["name"]), ("model", inp.model, old["model"]),
                                 ("host", inp.host, old["host"]), ("serial", inp.serial, old["serial"]),
                                 ("feeder", inp.feeder, old.get("feeder")),
                                 ("read_only", None if inp.read_only is None else int(inp.read_only),
                                  None if inp.read_only is None else int(old.get("read_only") or 0)),
                                 ("rack", rack, old.get("rack_id")), ("level", row.level, old.get("level")),
                                 ("position", row.position, old.get("position")),
                                 ("short_name", row.short_name, old.get("short_name"))):
            if new != before:
                row.changes.append(col)
        row.place_changed = any(c in row.changes for c in ("rack", "level", "position", "short_name"))
        secret = inp.secret()
        if secret and secret != repo.secret(pid):
            row.changes.append("secret")
            row.secret = "changes"
        elif not secret and "host" in row.changes:
            row.secret = "removed"  # a new address without a code drops the stored one (PrinterRepo.update)
        row.status = "update" if row.changes else "same"
        out.append(row)
    return out


def counts(rows: Sequence[Row]) -> Dict[str, int]:
    c = {k: 0 for k in ("new", "update", "same", "error")}
    for r in rows:
        c[r.status] += 1
    return c


def apply(db: Any, repo: PrinterRepo, racks: RackRepo, rows: Sequence[Row]) -> Dict[str, Any]:
    """Save the rows that are New or Update, all or none (one transaction). Rows with an error are skipped.

    Returns {"created": [id], "updated": [id], "moved": {id: previous address}, "racks": [name]}.
    """
    created: List[str] = []
    updated: List[str] = []
    moved: Dict[str, str] = {}  # printer id -> previous address, for the audit line
    new_racks: Dict[str, str] = {}
    shelves: set = set()
    with db._lock:
        db.execute("BEGIN")
        try:
            for r in rows:
                if r.status not in ("new", "update") or r.inp is None:
                    continue
                rack = r.rack
                if rack and rack.startswith("new:"):
                    if rack not in new_racks:
                        new_racks[rack] = racks.create(r.new_rack or rack[4:])
                    rack = new_racks[rack]
                if r.status == "new":
                    pid = repo.create(r.inp)
                    created.append(pid)
                else:
                    pid = str(r.pid)
                    before = repo.update(pid, r.inp)
                    if before is not None:
                        moved[pid] = before
                    updated.append(pid)
                r.pid = pid
                if r.place_changed:
                    racks.place(pid, rack, r.position, r.short_name, r.level)
                    if rack:
                        shelves.add((rack, r.level))
                r.rack = rack
            # Putting a printer in at a place moves the others on that level along, also rows of the file that
            # were already where the file says. Put every row of the file on a touched level at its place again,
            # from the left, so each ends where the file says (code review 2026-12-08).
            again = [r for r in rows if r.status in ("new", "update", "same") and r.pid and r.position is not None
                     and (r.rack, r.level) in shelves]
            for r in sorted(again, key=lambda x: (str(x.rack), x.level or 0, x.position or 0)):
                racks.place(str(r.pid), r.rack, r.position, r.short_name, r.level)
            db.execute("COMMIT")
        except BaseException:
            db.execute("ROLLBACK")
            raise
    return {"created": created, "updated": updated, "moved": moved,
            "racks": [racks.get(i).name for i in new_racks.values() if racks.get(i)]}


# --- the template ----------------------------------------------------------------------------------------
def _labels(t: T) -> List[str]:
    return [t(f"pimport.col.{c}") + (" *" if c in REQUIRED else "") for c in COLUMNS]


def _examples(t: T) -> List[List[str]]:
    ex = {
        "bambu": {"name": "# " + t("pimport.ex.bambu"), "vendor": "Bambu Lab", "model": "P1S", "host": "192.0.2.10",
                  "serial": "01P00A000000001", "access_code": "12345678", "rack": t("pimport.ex.rack"),
                  "level": "1", "position": "1", "short_name": "A1", "feeder": t("pimport.val.external"),
                  "read_only": t("pimport.val.no")},
        "prusa": {"name": "# " + t("pimport.ex.prusa"), "vendor": "Prusa", "model": "CORE One", "host": "192.0.2.11",
                  "username": "maker", "password": t("pimport.ex.password"), "rack": t("pimport.ex.rack"),
                  "level": "1", "position": "2", "short_name": "A2", "read_only": t("pimport.val.no")},
    }
    return [[e.get(c, "") for c in COLUMNS] for e in ex.values()]


def _mine(repo: PrinterRepo, racks: RackRepo, t: T) -> List[List[str]]:
    """The printers registered here, without access codes and passwords (an empty cell keeps them)."""
    names = {r.id: r.name for r in racks.list()}
    out = []
    for p in repo.list():
        v = {"name": p["name"], "vendor": VENDOR_NAMES.get(p["vendor"], p["vendor"]), "model": p["model"],
             "host": p["host"], "serial": p["serial"] or "", "rack": names.get(p.get("rack_id"), ""),
             "level": str(p["level"] or ""), "position": str(p["position"] or ""), "short_name": p["short_name"] or "",
             "feeder": feeder_text(p.get("feeder"), t),
             "read_only": t("pimport.val.yes") if p.get("read_only") else t("pimport.val.no")}
        out.append([v.get(c, "") for c in COLUMNS])
    return out


def template_xlsx(t: T, repo: Optional[PrinterRepo] = None, racks: Optional[RackRepo] = None) -> bytes:
    """The template workbook: the printers sheet (with the examples, and the printers here when ``repo`` is
    given), a help sheet and a hidden sheet with the drop-down lists."""
    rows = [_labels(t)] + _examples(t) + (_mine(repo, racks, t) if repo is not None and racks is not None else [])
    models = [m for v in ("bambu", "prusa") for m in MODELS[v]]
    feeders = [t("pimport.val.external")] + [f"AMS {a}-{s}" for a in range(1, 5) for s in range(1, 5)]
    lists = [list(VENDOR_NAMES.values()), models, feeders, [t("pimport.val.yes"), t("pimport.val.no")]]
    height = max(len(x) for x in lists)
    list_rows = [[col[i] if i < len(col) else "" for col in lists] for i in range(height)]
    ref = lambda c, n: f"Lists!${c}$1:${c}${n}"  # noqa: E731
    sheet = xlsx.Sheet(t("pimport.sheet.printers"), rows, widths=WIDTHS, text_columns=True,
                       lists={COLUMNS.index("vendor"): ref("A", len(lists[0])),
                              COLUMNS.index("model"): ref("B", len(lists[1])),
                              COLUMNS.index("feeder"): ref("C", len(lists[2])),
                              COLUMNS.index("read_only"): ref("D", len(lists[3]))},
                       list_rows=max(MAX_ROWS, len(rows)),
                       prompts={i: (t(f"pimport.col.{c}"), t(f"pimport.colinfo.{c}")) for i, c in enumerate(COLUMNS)})
    help_rows = [[t("pimport.sheet.column"), t("pimport.sheet.about")]]
    help_rows += [[label, t(f"pimport.colinfo.{c}")] for label, c in zip(_labels(t), COLUMNS)]
    help_rows += [[], [t("pimport.sheet.rules"), ""]] + [[t(f"pimport.rule.{i}"), ""] for i in range(1, 6)]
    return xlsx.write([sheet, xlsx.Sheet(t("pimport.sheet.help"), help_rows, widths=(24, 100)),
                       xlsx.Sheet("Lists", list_rows, header=False, hidden=True)])


def _guard(v: str) -> str:
    """A cell that a spreadsheet would take as a formula gets an apostrophe in front (read back by ``_uncell``)."""
    return "'" + v if v[:1] in ("=", "+", "-", "@") else v


def template_csv(t: T, lang: str, repo: Optional[PrinterRepo] = None, racks: Optional[RackRepo] = None) -> bytes:
    """The template as CSV, UTF-8 with a byte order mark. Semicolons except in English, which is what a
    spreadsheet in that language expects when it opens the file."""
    rows = [_labels(t)] + _examples(t) + (_mine(repo, racks, t) if repo is not None and racks is not None else [])
    buf = io.StringIO()
    w = csv.writer(buf, delimiter="," if lang == "en" else ";", quoting=csv.QUOTE_MINIMAL, lineterminator="\r\n")
    for r in rows:
        w.writerow([_guard(str(c)) for c in r])
    return ("﻿" + buf.getvalue()).encode("utf-8")
