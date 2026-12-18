"""Bulk import of printers from the template (app/printer_import.py, app/xlsx.py, docs/features/printer-import.md)."""
from __future__ import annotations

import io
import re
import zipfile

import pytest
from fastapi.testclient import TestClient

from app import printer_import as pi
from app import xlsx
from app.adapters.registry import AdapterFactory
from app.domain.manager import StatusManager
from app.i18n import Translator
from app.printers import PrinterInput
from app.racks import RackRepo
from app.web.app import create_app
from tests.conftest import VIEWER_PW, Services, csrf_of, login

HEAD = ["Name", "Vendor", "Model", "Address", "Serial number", "Access code", "PrusaLink username",
        "PrusaLink password", "Rack", "Level", "Position", "Short name", "Feeder", "Read-only"]
CODE = "0123abcd"  # an access code that starts with a zero, as many do


def t_en(key, **p):
    return Translator().t(key, "en", **p)


def book(rows):
    return xlsx.write([xlsx.Sheet("Printers", rows, text_columns=True)])


def bambu(name="P1S 1", host="192.0.2.10", serial="TESTSERIAL00001", code=CODE, **more):
    r = dict(zip(HEAD, [name, "Bambu Lab", "P1S", host, serial, code] + [""] * 8))
    r.update(more)
    return [r[h] for h in HEAD]


def prusa(name="CORE 1", host="192.0.2.20", user="maker", pw="prusa-pw-1", **more):
    r = dict(zip(HEAD, [name, "Prusa", "CORE One", host, "", "", user, pw] + [""] * 6))
    r.update(more)
    return [r[h] for h in HEAD]


@pytest.fixture
def svc():
    return Services()


# --- the file ----------------------------------------------------------------------------------------------
def test_the_template_reads_back_with_its_examples_skipped():
    raw = pi.template_xlsx(t_en)
    rows = xlsx.read_first_sheet(raw)
    assert rows[0][0] == "Name *" and rows[1][0].startswith("# Example")
    with pytest.raises(pi.FileError) as e:
        pi.read_table(raw)  # only the examples: nothing to import
    assert e.value.msg.key == "pimport.err.empty"
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        names = z.namelist()
        assert "xl/worksheets/sheet2.xml" in names  # the help sheet
        sheet = z.read("xl/worksheets/sheet1.xml").decode()
        assert "dataValidation" in sheet and 'style="2"' in sheet  # drop-downs, and columns kept as text
        assert 'promptTitle="Access code"' in sheet  # the column's help when a cell is selected
        assert 'state="hidden"' in z.read("xl/workbook.xml").decode()


def test_a_filled_xlsx_and_a_semicolon_csv_in_ukrainian_give_the_same_table():
    rows = [HEAD, bambu(), prusa()]
    a = pi.read_table(book(rows))
    uk = ["Назва", "Виробник", "Модель", "Адреса", "Серійний номер", "Код доступу", "Ім'я користувача PrusaLink",
          "Пароль PrusaLink", "Стелаж", "Рівень", "Позиція", "Коротка назва", "Подавач", "Лише читання"]
    csv_text = "﻿" + "\r\n".join(";".join(r) for r in [uk, bambu(), prusa()])
    b = pi.read_table(csv_text.encode("utf-8"))
    assert a == b and a[0][0] == 2 and a[0][1]["access_code"] == CODE and a[1][1]["password"] == "prusa-pw-1"


def test_numbers_and_shared_strings_as_excel_saves_them():
    """Excel writes typed numbers as numbers and text in a shared table; both read back as the cell shows."""
    raw = book([["x"]])
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(raw)) as src, zipfile.ZipFile(out, "w") as dst:
        for item in src.infolist():
            data = src.read(item)
            if item.filename == "xl/worksheets/sheet1.xml":
                data = (f'<worksheet xmlns="{xlsx.MAIN_NS}"><sheetData>'
                        '<row r="1"><c r="A1" t="s"><v>0</v></c><c r="C1" t="s"><v>1</v></c></row>'
                        '<row r="3"><c r="A3" t="s"><v>2</v></c><c r="C3"><v>12345678</v></c>'
                        '<c r="D3"><v>1.5</v></c></row></sheetData></worksheet>').encode()
            dst.writestr(item, data)
        dst.writestr("xl/sharedStrings.xml",
                     f'<sst xmlns="{xlsx.MAIN_NS}"><si><t>Name</t></si><si><r><t>Mo</t></r><r><t>del</t></r></si>'
                     '<si><t>P1S 7</t></si></sst>')
    assert xlsx.read_first_sheet(out.getvalue()) == [["Name", "", "Model"], [], ["P1S 7", "", "12345678", "1.5"]]


@pytest.mark.parametrize("raw, key", [
    (b"\x00\x01binary", "pimport.err.format"),
    (b"PK\x03\x04 not really a zip", "pimport.err.format"),
    (b"a;b;c\r\n1;2;3", "pimport.err.headers"),
    (b"x" * (pi.MAX_BYTES + 1), "pimport.err.too_big"),
    (b"   ", "pimport.err.empty"),
])
def test_files_that_cannot_be_read_say_why(raw, key):
    with pytest.raises(pi.FileError) as e:
        pi.read_table(raw)
    assert e.value.msg.key == key


def with_sheet(sheet_xml: bytes) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(book([HEAD]))) as src, zipfile.ZipFile(out, "w") as dst:
        for item in src.infolist():
            dst.writestr(item, sheet_xml if item.filename == "xl/worksheets/sheet1.xml" else src.read(item))
    return out.getvalue()


LAUGHS = ('<?xml version="1.0" encoding="{enc}"?><!DOCTYPE x [<!ENTITY a "aaaaaaaaaa">'
          '<!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">]>'
          '<worksheet xmlns="' + xlsx.MAIN_NS + '"><sheetData><row r="1"><c r="A1" t="inlineStr"><is><t>&b;</t>'
          '</is></c></row></sheetData></worksheet>')


@pytest.mark.parametrize("data", [LAUGHS.format(enc="UTF-8").encode("utf-8"),
                                  LAUGHS.format(enc="UTF-16").encode("utf-16"),  # the bytes hide "<!DOCTYPE"
                                  b'<?xml version="1.0"?><!DOCTYPE worksheet SYSTEM "file:///etc/passwd"><worksheet/>'])
def test_xml_with_a_document_type_is_refused_in_any_encoding(data):
    """No entity is declared or expanded, whatever the encoding and the expat version (billion laughs)."""
    with pytest.raises(xlsx.XlsxError) as e:
        xlsx.read_first_sheet(with_sheet(data))
    assert e.value.kind == "doctype"
    with pytest.raises(pi.FileError) as e2:
        pi.read_table(with_sheet(data))
    assert e2.value.msg.key == "pimport.err.format"


@pytest.mark.parametrize("cell, key", [
    ('<row r="2000000000"><c r="A2000000000" t="inlineStr"><is><t>x</t></is></c></row>', "pimport.err.too_many"),
    ('<row r="1"><c r="XFD1" t="inlineStr"><is><t>x</t></is></c></row>', "pimport.err.too_wide"),
    ('<row r="2"><c r="ZZZZZZZZZZ2" t="inlineStr"><is><t>x</t></is></c></row>', "pimport.err.too_wide"),
    ('<row r="two"/>', "pimport.err.format"),
    ('<row r="5"/><row r="3"/>', "pimport.err.format"),
])
def test_row_and_column_numbers_never_decide_how_much_is_allocated(cell, key):
    """A few hundred bytes with a row number of two billion must be refused, not expanded into empty rows."""
    sheet = f'<worksheet xmlns="{xlsx.MAIN_NS}"><sheetData>{cell}</sheetData></worksheet>'.encode()
    with pytest.raises(pi.FileError) as e:
        pi.read_table(with_sheet(sheet))
    assert e.value.msg.key == key


def test_more_rows_than_the_limit_are_refused():
    lines = [",".join(HEAD)] + [f"P{i},Bambu Lab,P1S,192.0.2.{i % 250}" for i in range(pi.MAX_ROWS + 1)]
    with pytest.raises(pi.FileError) as e:
        pi.read_table("\n".join(lines).encode())
    assert e.value.msg.key == "pimport.err.too_many"


# --- the plan -----------------------------------------------------------------------------------------
def test_new_rows_errors_and_a_new_rack(svc):
    racks = RackRepo(svc.db)
    table = pi.read_table(book([
        HEAD,
        bambu(**{"Rack": "Reol 9", "Level": "2", "Position": "1", "Short name": "R9-1", "Feeder": "AMS 1-2"}),
        prusa(**{"Rack": "reol 9", "Read-only": "ja"}),
        bambu(name="No code", host="192.0.2.11", serial="TESTSERIAL00002", code=""),
        bambu(name="Twin", host="192.0.2.10", serial="TESTSERIAL00003"),
        bambu(name="Bad model", host="192.0.2.12", serial="TESTSERIAL00004", **{"Model": "P9X"}),
        bambu(name="Wrong vendor", host="192.0.2.15", serial="TESTSERIAL00007", **{"Vendor": "Prusa"}),
        bambu(name="Bad flag", host="192.0.2.13", serial="TESTSERIAL00005", **{"Read-only": "maybe"}),
        bambu(name="No rack", host="192.0.2.14", serial="TESTSERIAL00006", **{"Level": "1"}),
        prusa(name="Vendor from model", host="192.0.2.21", **{"Vendor": ""}),
    ]))
    rows = pi.plan(svc.repo, racks, table)
    st = {r.name: (r.status, [m.key for m in r.errors]) for r in rows}
    assert st["P1S 1"] == ("new", []) and st["CORE 1"] == ("new", [])
    assert st["No code"] == ("error", ["pimport.err.secret_new"])
    assert st["Twin"] == ("error", ["pimport.err.dup"]) and rows[3].errors[0].params == {"n": 2}
    assert st["Bad model"][1] == ["pimport.err.model_unknown"] and st["Wrong vendor"][1] == ["printer.err.model"]
    assert st["Bad flag"][1] == ["pimport.err.read_only"]
    assert st["No rack"][1] == ["pimport.err.no_rack"] and st["Vendor from model"] == ("new", [])
    assert rows[0].new_rack == "Reol 9" and rows[0].inp.feeder == "ams:1" and rows[1].inp.read_only is True
    assert pi.counts(rows) == {"new": 3, "update": 0, "same": 0, "error": 6}
    assert svc.repo.list() == []  # the plan changes nothing

    result = pi.apply(svc.db, svc.repo, racks, rows)
    assert len(result["created"]) == 3 and result["racks"] == ["Reol 9"]
    made = {p["name"]: p for p in svc.repo.list()}
    rack = [r for r in racks.list() if r.name == "Reol 9"]
    assert len(rack) == 1 and made["P1S 1"]["rack_id"] == rack[0].id and made["P1S 1"]["level"] == 2
    assert made["P1S 1"]["short_name"] == "R9-1" and made["CORE 1"]["rack_id"] == rack[0].id
    assert svc.repo.secret(made["P1S 1"]["id"]) == {"access_code": CODE}
    assert svc.repo.secret(made["CORE 1"]["id"]) == {"username": "maker", "password": "prusa-pw-1"}


def test_a_printer_here_is_updated_and_an_empty_cell_keeps_what_it_has(svc):
    racks = RackRepo(svc.db)
    rid = racks.create("A")
    pid = svc.repo.create(PrinterInput(name="Old", vendor="bambu", model="P1S", host="192.0.2.10",
                                       serial="TESTSERIAL00001", access_code="keepcode", feeder="ams:3"))
    racks.place(pid, rid, 1, "A1", 1)
    ppid = svc.repo.create(PrinterInput(name="Core", vendor="prusa", model="CORE One", host="192.0.2.20",
                                        username="maker", password="old-pw"))
    table = pi.read_table(book([
        HEAD,
        bambu(name="New name", host="192.0.2.99", code=""),  # found by its serial number; the address changes
        prusa(name="Core", user="", pw="new-pw"),  # found by vendor and address; only the password changes
        bambu(name="Clash", host="192.0.2.20", serial="TESTSERIAL00001"),
    ]))
    # The third row: its serial is the first printer's, but Prusa's address is not Bambu's: no clash there.
    rows = pi.plan(svc.repo, racks, table)
    assert rows[0].status == "update" and rows[0].pid == pid and set(rows[0].changes) == {"name", "host"}
    assert rows[1].status == "update" and rows[1].changes == ["secret"]
    assert rows[2].status == "error" and rows[2].errors[0].key == "pimport.err.dup"
    pi.apply(svc.db, svc.repo, racks, rows)
    p = svc.repo.get(pid)
    assert (p["name"], p["host"], p["feeder"], p["rack_id"], p["level"], p["short_name"]) == \
        ("New name", "192.0.2.99", "ams:3", rid, 1, "A1")
    assert rows[0].secret == "removed"  # a new address without a code: the code is not sent to the new address
    assert svc.repo.secret(pid) == {}
    assert svc.repo.secret(ppid) == {"username": "maker", "password": "new-pw"}
    # The same file again: nothing left to change.
    again = pi.plan(svc.repo, racks, pi.read_table(book([HEAD, bambu(name="New name", host="192.0.2.99", code="")])))
    assert again[0].status == "same"


def test_a_serial_and_an_address_of_two_printers_is_an_error(svc):
    racks = RackRepo(svc.db)
    svc.repo.create(PrinterInput(name="A", vendor="bambu", model="P1S", host="192.0.2.10",
                                 serial="TESTSERIAL00001", access_code="aaaa1111"))
    svc.repo.create(PrinterInput(name="B", vendor="bambu", model="P1S", host="192.0.2.11",
                                 serial="TESTSERIAL00002", access_code="bbbb2222"))
    rows = pi.plan(svc.repo, racks, pi.read_table(book([HEAD, bambu(host="192.0.2.11", code="")])))
    assert rows[0].status == "error" and rows[0].errors[0].key == "pimport.err.conflict"


def test_the_list_of_printers_here_has_no_secrets_and_imports_as_unchanged(svc):
    racks = RackRepo(svc.db)
    svc.repo.create(PrinterInput(name="=cmd", vendor="bambu", model="P1S", host="192.0.2.10",
                                 serial="TESTSERIAL00001", access_code=CODE))
    raw = pi.template_xlsx(t_en, svc.repo, racks)
    csv_raw = pi.template_csv(t_en, "uk", svc.repo, racks)
    assert CODE.encode() not in raw and CODE.encode() not in csv_raw
    assert "'=cmd" in csv_raw.decode("utf-8")  # a spreadsheet does not run it as a formula
    for r in (raw, csv_raw):
        rows = pi.plan(svc.repo, racks, pi.read_table(r))
        assert [(x.name, x.status) for x in rows] == [("=cmd", "same")]


# --- the page ---------------------------------------------------------------------------------------------
@pytest.fixture
def web(tmp_path):
    svc = Services(str(tmp_path / "db.sqlite3"))
    manager = StatusManager([], AdapterFactory(svc.repo))
    client = TestClient(create_app(manager, svc.auth, svc.repo, start_manager=False))
    return svc, manager, client


def test_check_then_save_from_the_page(web, tmp_path):
    svc, manager, c = web
    with c:
        login(c)
        page = c.get("/admin/printers").text
        assert 'href="/admin/printers/import"' in page
        page = c.get("/admin/printers/import").text
        r = c.get("/admin/printers/import/template?format=xlsx")
        assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
        assert xlsx.read_first_sheet(r.content)[0][0] == "Name *"
        r = c.get("/admin/printers/import/template?format=csv")
        assert r.content.startswith("﻿".encode()) and b"Name *" in r.content
        f = book([HEAD, ["# Example", "Bambu Lab"], bambu(), prusa(),
                  bambu(name="Broken", host="192.0.2.30", serial="TESTSERIAL00009", code="")])
        r = c.post("/admin/printers/import/check", data={"csrf": csrf_of(page)},
                   files={"file": ("printers.xlsx", f, "application/octet-stream")})
        assert r.status_code == 200
        assert "2 new, 0 to update, 0 unchanged, 1 with errors." in r.text
        assert "Save 2 printers, skip 1 with errors" in r.text and "A new printer needs the access code" in r.text
        assert CODE not in r.text and "prusa-pw-1" not in r.text  # never echoed
        assert "Row 2 was skipped because it starts with #." in r.text
        assert r.text.index("Broken") < r.text.index("P1S 1")  # errors first
        assert svc.repo.list() == []
        token = re.search(r'name="token" value="([0-9a-f]+)"', r.text).group(1)
        assert not list(tmp_path.rglob("*.upload")) and not list(tmp_path.rglob("*.xlsx"))  # nothing on disk
        r = c.post("/admin/printers/import/save", data={"csrf": csrf_of(r.text), "token": token},
                   follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/admin/printers"
        page = c.get("/admin/printers").text
        assert "Import done: 2 added, 0 updated, 1 skipped with errors." in page
        assert {p["name"] for p in svc.repo.list()} == {"P1S 1", "CORE 1"}
        assert {p["id"] for p in svc.repo.list()} <= set(manager.configs)
        # The token is used: a second save is refused.
        r = c.post("/admin/printers/import/save", data={"csrf": csrf_of(page), "token": token})
        assert r.status_code == 400 and "expired" in r.text
    log = " ".join(str(tuple(x)) for x in svc.db.all("SELECT * FROM audit_log"))
    assert CODE not in log and "prusa-pw-1" not in log and "printers_imported" in log


def test_a_bad_file_and_a_viewer_are_refused(web):
    svc, _, c = web
    with c:
        login(c)
        page = c.get("/admin/printers/import").text
        r = c.post("/admin/printers/import/check", data={"csrf": csrf_of(page)},
                   files={"file": ("x.csv", b"a,b\n1,2", "text/csv")})
        assert r.status_code == 400 and "column names from the template" in r.text
        c.post("/logout", data={"csrf": csrf_of(page)})
        login(c, "leser", VIEWER_PW)
        assert c.get("/admin/printers/import", follow_redirects=False).status_code in (303, 403)
        assert c.get("/admin/printers/import/template", follow_redirects=False).status_code in (303, 403)


# --- the command line ---------------------------------------------------------------------------------------
def test_cli_takes_the_template(tmp_path, monkeypatch, capsys):
    from app import cli
    from app.config import load_settings
    from app.db import Database
    from app.printers import PrinterRepo
    from app.secretbox import SecretBox, load_or_create_key

    monkeypatch.setenv("PRINTFARM_DATA_DIR", str(tmp_path / "data"))
    f = tmp_path / "printers.xlsx"
    f.write_bytes(book([HEAD, bambu(), prusa()]))
    assert cli.main(["import-printers", str(f), "--dry-run"]) == 0
    s = load_settings()
    repo = PrinterRepo(Database(s.db_path), SecretBox(load_or_create_key(s.key_file)))
    assert repo.list() == []
    assert cli.main(["import-printers", str(f)]) == 0
    out = capsys.readouterr().out
    assert "Row 2\tNew\tP1S 1" in out and CODE not in out and "prusa-pw-1" not in out
    assert len(repo.list()) == 2


def test_a_backup_is_made_before_the_save(tmp_path):
    from pathlib import Path

    from cryptography.fernet import Fernet

    from app.backup import Backups

    svc = Services(str(tmp_path / "data" / "printfarm.sqlite3"))
    data = Path(svc.db.path).parent
    (data / "secret.key").write_bytes(Fernet.generate_key())
    b = Backups(data, Path(svc.db.path), data / "secret.key", "t")
    manager = StatusManager([], AdapterFactory(svc.repo))
    with TestClient(create_app(manager, svc.auth, svc.repo, start_manager=False, backups=b)) as c:
        login(c)
        page = c.get("/admin/printers/import").text
        assert "A backup is made first" not in page
        r = c.post("/admin/printers/import/check", data={"csrf": csrf_of(page)},
                   files={"file": ("p.csv", "\n".join(",".join(x) for x in [HEAD, bambu()]).encode(), "text/csv")})
        assert "A backup is made first" in r.text
        token = re.search(r'name="token" value="([0-9a-f]+)"', r.text).group(1)
        c.post("/admin/printers/import/save", data={"csrf": csrf_of(r.text), "token": token})
    assert [x for x in b.list() if x["kind"] == "preimport"] and len(svc.repo.list()) == 1


def test_two_rows_that_find_the_same_printer_by_different_keys_is_an_error(svc):
    """Code review 2026-12-08: row A by its serial, row B by the address, both the one printer here."""
    racks = RackRepo(svc.db)
    svc.repo.create(PrinterInput(name="X", vendor="bambu", model="P1S", host="192.0.2.10",
                                 serial="TESTSERIAL00001", access_code="aaaa1111"))
    rows = pi.plan(svc.repo, racks, pi.read_table(book([
        HEAD, bambu(name="A", host="192.0.2.11", code=""), bambu(name="B", serial="TESTSERIAL00002", code="")])))
    assert rows[0].status == "update" and rows[1].status == "error"
    assert rows[1].errors[0].key == "pimport.err.dup" and rows[1].errors[0].params == {"n": 2}


def test_one_place_or_short_name_twice_is_an_error_and_unchanged_rows_stay_put(svc):
    racks = RackRepo(svc.db)
    rid = racks.create("A")
    ids = {}
    for name, host, serial, pos in (("C", "192.0.2.30", "TESTSERIAL00030", 1), ("Keep", "192.0.2.31", "TESTSERIAL00031", 2)):
        ids[name] = svc.repo.create(PrinterInput(name=name, vendor="bambu", model="P1S", host=host, serial=serial,
                                                 access_code="aaaa1111"))
        racks.place(ids[name], rid, pos, None, 1)
    place = {"Rack": "A", "Level": "1"}
    rows = pi.plan(svc.repo, racks, pi.read_table(book([
        HEAD,
        bambu(name="Keep", host="192.0.2.31", serial="TESTSERIAL00031", code="", **place, Position="2"),
        bambu(name="New", host="192.0.2.40", serial="TESTSERIAL00040", **place, Position="1"),
        bambu(name="Twin place", host="192.0.2.41", serial="TESTSERIAL00041", **place, Position="1"),
        bambu(name="Twin short", host="192.0.2.42", serial="TESTSERIAL00042", **{"Short name": "Z1"}),
        bambu(name="Twin short 2", host="192.0.2.43", serial="TESTSERIAL00043", **{"Short name": "z1"}),
    ])))
    st = {r.name: (r.status, [m.key for m in r.errors]) for r in rows}
    assert st["Keep"] == ("same", []) and st["New"] == ("new", [])
    assert st["Twin place"] == ("error", ["pimport.err.place_dup"]) and st["Twin short 2"] == ("error", ["pimport.err.short_dup"])
    pi.apply(svc.db, svc.repo, racks, rows)
    order = [r["name"] for r in svc.db.all("SELECT name FROM printers WHERE rack_id = ? ORDER BY position", (rid,))]
    assert order[:2] == ["New", "Keep"]  # the row shown as Unchanged is still where the file says


def test_a_save_after_the_printers_changed_shows_the_new_result_first(web):
    svc, _, c = web
    with c:
        login(c)
        page = c.get("/admin/printers/import").text
        r = c.post("/admin/printers/import/check", data={"csrf": csrf_of(page)},
                   files={"file": ("p.xlsx", book([HEAD, bambu(), prusa()]), "application/octet-stream")})
        token = re.search(r'name="token" value="([0-9a-f]+)"', r.text).group(1)
        svc.repo.create(PrinterInput(name="Meanwhile", vendor="prusa", model="CORE One", host="192.0.2.20",
                                     username="maker", password="other-pw"))
        r = c.post("/admin/printers/import/save", data={"csrf": csrf_of(r.text), "token": token})
        assert r.status_code == 409 and "The printers changed after the check" in r.text
        assert len(svc.repo.list()) == 1  # nothing saved
        token2 = re.search(r'name="token" value="([0-9a-f]+)"', r.text).group(1)
        r = c.post("/admin/printers/import/save", data={"csrf": csrf_of(r.text), "token": token2},
                   follow_redirects=False)
        assert r.status_code == 303 and len(svc.repo.list()) == 2
        assert svc.repo.secret([p for p in svc.repo.list() if p["vendor"] == "prusa"][0]["id"])["password"] == "prusa-pw-1"
