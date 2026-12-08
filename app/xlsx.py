"""A small reader and writer for simple .xlsx workbooks (Office Open XML), with the standard library only.

Made for the printer template (``app/printer_import.py``): text cells in a few sheets, a bold header row, columns
formatted as text (so an access code like 01234567 keeps its zero), drop-down lists from a hidden sheet, and
reading back the first sheet of what Excel, LibreOffice or Numbers saves. It is not a general spreadsheet
library: formulas, dates and styles are not read, only the values shown in the cells.

The reader takes untrusted files: it limits the number of parts and their size before reading them, refuses
XML with a document type (entity expansion), and stops after ``max_rows`` rows.
"""
from __future__ import annotations

import io
import re
import zipfile
from typing import Dict, Iterator, List, Optional, Sequence, Tuple
from xml.etree import ElementTree as ET
from xml.parsers import expat
from xml.sax.saxutils import escape, quoteattr

MAIN_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
PKG_REL_NS = "http://schemas.openxmlformats.org/package/2006/relationships"
MAX_PARTS = 200
MAX_PART_BYTES = 20 << 20
MAX_TOTAL_BYTES = 60 << 20


MAX_COLS = 200


class XlsxError(Exception):
    """The file is not a workbook this module can read. ``kind``: rows (past the row limit), cols (past the
    column limit) or another word for a file that is broken or not allowed."""

    def __init__(self, kind: str) -> None:
        super().__init__(kind)
        self.kind = kind


# --- writing -----------------------------------------------------------------------------------------------
def col_name(i: int) -> str:
    """0 → A, 25 → Z, 26 → AA."""
    s = ""
    i += 1
    while i:
        i, r = divmod(i - 1, 26)
        s = chr(65 + r) + s
    return s


def _clean(text: str) -> str:
    # XML 1.0 cannot carry most control characters; a cell never needs them.
    return re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)


def _cell(ref: str, value: str, style: int) -> str:
    st = f' s="{style}"' if style else ""
    return (f'<c r="{ref}" t="inlineStr"{st}><is><t xml:space="preserve">{escape(_clean(value))}</t></is></c>')


class Sheet:
    def __init__(self, name: str, rows: Sequence[Sequence[str]], *, widths: Sequence[int] = (), header: bool = True,
                 text_columns: bool = False, hidden: bool = False,
                 lists: Optional[Dict[int, str]] = None, list_rows: int = 1000,
                 prompts: Optional[Dict[int, Tuple[str, str]]] = None) -> None:
        """``lists``: column index → a range in another sheet (``Lists!$A$1:$A$9``) offered as a drop-down.
        ``prompts``: column index → (title, text) shown when a cell in the column is selected (Excel)."""
        self.name = name[:31]
        self.rows = rows
        self.widths = widths
        self.header = header
        self.text_columns = text_columns
        self.hidden = hidden
        self.lists = lists or {}
        self.list_rows = list_rows
        self.prompts = prompts or {}

    def xml(self) -> str:
        parts = [f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<worksheet xmlns="{MAIN_NS}" '
                 f'xmlns:r="{REL_NS}">']
        if self.header:
            parts.append('<sheetViews><sheetView workbookViewId="0"><pane ySplit="1" topLeftCell="A2" '
                         'activePane="bottomLeft" state="frozen"/></sheetView></sheetViews>')
        ncols = max([len(r) for r in self.rows] + [len(self.widths), 1])
        cols = []
        for i in range(ncols):
            w = self.widths[i] if i < len(self.widths) else 14
            st = ' style="2"' if self.text_columns else ""
            cols.append(f'<col min="{i + 1}" max="{i + 1}" width="{w}" customWidth="1"{st}/>')
        parts.append("<cols>" + "".join(cols) + "</cols><sheetData>")
        for n, row in enumerate(self.rows, start=1):
            style = 1 if (self.header and n == 1) else (2 if self.text_columns else 0)
            cells = "".join(_cell(f"{col_name(i)}{n}", str(v), style) for i, v in enumerate(row) if str(v) != "")
            parts.append(f'<row r="{n}">{cells}</row>')
        parts.append("</sheetData>")
        dv = []
        for c in sorted(set(self.lists) | set(self.prompts)):
            attrs = f'allowBlank="1" sqref="{col_name(c)}2:{col_name(c)}{self.list_rows + 1}"'
            if c in self.prompts:  # Excel's limits: a title of 32 characters, a text of 255
                title, text = self.prompts[c]
                attrs += (f' showInputMessage="1" promptTitle={quoteattr(_clean(title)[:32])}'
                          f' prompt={quoteattr(_clean(text)[:255])}')
            if c in self.lists:
                dv.append(f'<dataValidation type="list" showErrorMessage="0" {attrs}>'
                          f'<formula1>{escape(self.lists[c])}</formula1></dataValidation>')
            else:
                dv.append(f'<dataValidation {attrs}/>')
        if dv:
            parts.append(f'<dataValidations count="{len(dv)}">' + "".join(dv) + "</dataValidations>")
        parts.append("</worksheet>")
        return "".join(parts)


STYLES = ('<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
          f'<styleSheet xmlns="{MAIN_NS}">'
          '<fonts count="2"><font><sz val="11"/><name val="Calibri"/></font>'
          '<font><b/><sz val="11"/><name val="Calibri"/></font></fonts>'
          '<fills count="2"><fill><patternFill patternType="none"/></fill>'
          '<fill><patternFill patternType="gray125"/></fill></fills>'
          '<borders count="1"><border><left/><right/><top/><bottom/><diagonal/></border></borders>'
          '<cellStyleXfs count="1"><xf numFmtId="0" fontId="0" fillId="0" borderId="0"/></cellStyleXfs>'
          '<cellXfs count="3"><xf numFmtId="0" fontId="0" fillId="0" borderId="0" xfId="0"/>'
          '<xf numFmtId="49" fontId="1" fillId="0" borderId="0" xfId="0" applyFont="1" applyNumberFormat="1"/>'
          '<xf numFmtId="49" fontId="0" fillId="0" borderId="0" xfId="0" applyNumberFormat="1"/></cellXfs>'
          '<cellStyles count="1"><cellStyle name="Normal" xfId="0" builtinId="0"/></cellStyles>'
          '</styleSheet>')


def write(sheets: Sequence[Sheet]) -> bytes:
    """A workbook with these sheets, the first one open."""
    buf = io.BytesIO()
    n = len(sheets)
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("[Content_Types].xml",
                   '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n'
                   '<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types">'
                   '<Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/>'
                   '<Default Extension="xml" ContentType="application/xml"/>'
                   '<Override PartName="/xl/workbook.xml" ContentType="application/vnd.openxmlformats-officedocument.'
                   'spreadsheetml.sheet.main+xml"/>'
                   '<Override PartName="/xl/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.'
                   'spreadsheetml.styles+xml"/>'
                   + "".join(f'<Override PartName="/xl/worksheets/sheet{i}.xml" ContentType="application/'
                             f'vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>' for i in range(1, n + 1))
                   + "</Types>")
        z.writestr("_rels/.rels",
                   f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Relationships xmlns="{PKG_REL_NS}">'
                   '<Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
                   'relationships/officeDocument" Target="xl/workbook.xml"/></Relationships>')
        z.writestr("xl/workbook.xml",
                   f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<workbook xmlns="{MAIN_NS}" '
                   f'xmlns:r="{REL_NS}"><sheets>'
                   + "".join(f'<sheet name={quoteattr(s.name)} sheetId="{i}"'
                             + (' state="hidden"' if s.hidden else "") + f' r:id="rId{i}"/>'
                             for i, s in enumerate(sheets, start=1))
                   + "</sheets></workbook>")
        z.writestr("xl/_rels/workbook.xml.rels",
                   f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>\n<Relationships xmlns="{PKG_REL_NS}">'
                   + "".join(f'<Relationship Id="rId{i}" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
                             f'relationships/worksheet" Target="worksheets/sheet{i}.xml"/>' for i in range(1, n + 1))
                   + f'<Relationship Id="rId{n + 1}" Type="http://schemas.openxmlformats.org/officeDocument/2006/'
                     f'relationships/styles" Target="styles.xml"/></Relationships>')
        z.writestr("xl/styles.xml", STYLES)
        for i, s in enumerate(sheets, start=1):
            z.writestr(f"xl/worksheets/sheet{i}.xml", s.xml())
    return buf.getvalue()


# --- reading -----------------------------------------------------------------------------------------------
def _local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def _no_dtd(*_args: object) -> None:
    raise XlsxError("doctype")


def _parse_xml(raw: bytes) -> ET.Element:
    """Parse one part with expat, refusing any document type or entity declaration.

    The handlers see the declarations after expat has decoded the part, whatever its encoding (UTF-16 too), so
    no entity is ever declared, let alone expanded, whatever the expat version.
    """
    parser = expat.ParserCreate(namespace_separator="}")
    parser.SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)
    parser.StartDoctypeDeclHandler = _no_dtd
    parser.EntityDeclHandler = _no_dtd
    parser.UnparsedEntityDeclHandler = _no_dtd
    parser.ExternalEntityRefHandler = _no_dtd
    builder = ET.TreeBuilder()

    def name(n: str) -> str:
        return "{" + n if "}" in n else n

    parser.StartElementHandler = lambda tag, attrs: builder.start(name(tag), {name(k): v for k, v in attrs.items()})
    parser.EndElementHandler = lambda tag: builder.end(name(tag))
    parser.CharacterDataHandler = builder.data
    try:
        parser.Parse(raw, True)
        return builder.close()
    except expat.ExpatError as exc:
        raise XlsxError("xml") from exc
    except AssertionError as exc:  # pragma: no cover - TreeBuilder on a document without a root
        raise XlsxError("xml") from exc


def _read_part(z: zipfile.ZipFile, name: str) -> Optional[bytes]:
    try:
        info = z.getinfo(name)
    except KeyError:
        return None
    if info.file_size > MAX_PART_BYTES:
        raise XlsxError("too large")
    with z.open(info) as f:
        data = f.read(MAX_PART_BYTES + 1)
    if len(data) > MAX_PART_BYTES:
        raise XlsxError("too large")
    return data


def _first_sheet_path(z: zipfile.ZipFile) -> str:
    wb = _read_part(z, "xl/workbook.xml")
    if wb is None:
        raise XlsxError("no workbook")
    root = _parse_xml(wb)
    rid = None
    for el in root.iter():
        if _local(el.tag) == "sheet":
            rid = next((v for k, v in el.attrib.items() if _local(k) == "id"), None)
            break
    if rid is None:
        raise XlsxError("no sheet")
    rels = _read_part(z, "xl/_rels/workbook.xml.rels")
    if rels is None:
        raise XlsxError("no rels")
    for el in _parse_xml(rels).iter():
        if _local(el.tag) == "Relationship" and el.get("Id") == rid:
            target = el.get("Target", "")
            return target.lstrip("/") if target.startswith("/") else "xl/" + target
    raise XlsxError("no sheet")


def _shared_strings(z: zipfile.ZipFile) -> List[str]:
    raw = _read_part(z, "xl/sharedStrings.xml")
    if raw is None:
        return []
    out = []
    for si in _parse_xml(raw):
        if _local(si.tag) != "si":
            continue
        # Rich text has runs (<r><t>); phonetic hints (<rPh>) are not part of the value.
        texts = []
        for el in si.iter():
            if _local(el.tag) == "rPh":
                continue
            if _local(el.tag) == "t" and not _in_phonetic(si, el):
                texts.append(el.text or "")
        out.append("".join(texts))
    return out


def _in_phonetic(si: ET.Element, target: ET.Element) -> bool:
    for ph in si:
        if _local(ph.tag) == "rPh" and any(x is target for x in ph.iter()):
            return True
    return False


REF_RE = re.compile(r"^([A-Z]+)([0-9]+)$")


def _col_index(letters: str) -> int:
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def _number_text(v: str) -> str:
    """A number as the cell shows it in the simplest case: 12345678.0 → 12345678."""
    try:
        f = float(v)
    except ValueError:
        return v
    if f.is_integer() and abs(f) < 1e15:
        return str(int(f))
    return v


def _rows(sheet: ET.Element, strings: List[str], max_rows: int) -> Iterator[List[str]]:
    data = next((el for el in sheet if _local(el.tag) == "sheetData"), None)
    if data is None:
        return
    next_row = 1
    for row in data:
        if _local(row.tag) != "row":
            continue
        try:
            r = int(row.get("r") or next_row)
        except ValueError as exc:
            raise XlsxError("xml") from exc
        # Never allocate by the row number in the file: past the limit the file is refused.
        if r > max_rows or r < next_row:
            raise XlsxError("rows" if r > max_rows else "xml")
        while next_row < r:  # rows left out because they are empty
            yield []
            next_row += 1
        cells: Dict[int, str] = {}
        col = 0
        for c in row:
            if _local(c.tag) != "c":
                continue
            m = REF_RE.match(c.get("r") or "")
            if m:
                col = _col_index(m.group(1)[:4])  # four letters are past any limit already
            t = c.get("t", "n")
            v = next((x.text or "" for x in c if _local(x.tag) == "v"), None)
            if t == "inlineStr":
                is_ = next((x for x in c if _local(x.tag) == "is"), None)
                value = "".join(x.text or "" for x in is_.iter() if _local(x.tag) == "t") if is_ is not None else ""
            elif t == "s":
                try:
                    value = strings[int(v or "")]
                except (ValueError, IndexError):
                    value = ""
            elif t in ("str", "e"):
                value = v or ""
            elif t == "b":
                value = "TRUE" if v == "1" else "FALSE"
            else:
                value = _number_text(v or "")
            if col >= MAX_COLS:
                raise XlsxError("cols")
            cells[col] = value
            col += 1
        yield [cells.get(i, "") for i in range(max(cells) + 1)] if cells else []
        next_row = r + 1


def read_first_sheet(raw: bytes, max_rows: int = 2000) -> List[List[str]]:
    """The values of the first sheet, row by row (an empty row is an empty list)."""
    try:
        z = zipfile.ZipFile(io.BytesIO(raw))
    except (zipfile.BadZipFile, ValueError) as exc:
        raise XlsxError("not a zip") from exc
    with z:
        infos = z.infolist()
        if len(infos) > MAX_PARTS or sum(i.file_size for i in infos) > MAX_TOTAL_BYTES:
            raise XlsxError("too large")
        path = _first_sheet_path(z)
        strings = _shared_strings(z)
        raw_sheet = _read_part(z, path)
        if raw_sheet is None:
            raise XlsxError("no sheet")
        try:
            return list(_rows(_parse_xml(raw_sheet), strings, max_rows))
        except (zipfile.BadZipFile, RuntimeError) as exc:  # pragma: no cover - a damaged part
            raise XlsxError("damaged") from exc


def is_xlsx(raw: bytes) -> bool:
    return raw[:4] == b"PK\x03\x04"

