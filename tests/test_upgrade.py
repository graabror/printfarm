"""Step 6: safe updates and export/import of the setup."""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import sqlite3
from pathlib import Path

import pytest
from cryptography.fernet import Fernet
from fastapi.testclient import TestClient

from app import setup_io, upgrade
from app.adapters.registry import AdapterFactory
from app.backup import Backups
from app.db import SCHEMA, Database, DatabaseTooNew
from app.domain.manager import StatusManager
from app.printers import PrinterRepo
from app.secretbox import SecretBox
from app.web.app import create_app
from tests.conftest import FAST, VIEWER_PW, Services, csrf_of, login
from tests.fixtures.upgrade.seed import HERE as FIX, TEST_KEY, seed

# Locked migrations: a released migration is never changed. A new migration = a new line here (sha256 of the
# script).
LOCK = Path(__file__).resolve().parent / "fixtures" / "upgrade" / "schema.lock"
CHECKED = ("users", "racks", "printers", "settings", "translation_overrides", "hms_texts", "folders", "files",
           "print_requests", "printer_maintenance")


def _sha(s: str) -> str:
    return hashlib.sha256(s.encode("utf-8")).hexdigest()


def test_released_migrations_never_change_and_only_add():
    locked = LOCK.read_text(encoding="utf-8").split()
    assert len(SCHEMA) >= len(locked)
    for i, h in enumerate(locked):
        assert _sha(SCHEMA[i]) == h, f"migrering {i + 1} er endret etter utgivelse: lag en ny migrering i stedet"
    assert len(SCHEMA) == len(locked), "ny migrering: legg sha256 til i tests/fixtures/upgrade/schema.lock"
    for i, script in enumerate(SCHEMA, start=1):
        # Additions only: columns and tables are not removed or renamed (an older version and copy must be
        # readable).
        assert not re.search(r"\b(DROP\s+(TABLE|COLUMN)|RENAME)\b", script, re.I), f"migrering {i}"


def test_a_sample_database_exists_for_the_current_version():
    assert (FIX / f"schema-{len(SCHEMA)}.sqlite3").is_file(), "lag den med: python -m tests.fixtures.upgrade.seed"


def _rows(path: Path, table: str, cols):
    c = sqlite3.connect(path)
    try:
        return [tuple(r) for r in c.execute(f"SELECT {', '.join(cols)} FROM {table} ORDER BY 1")]
    finally:
        c.close()


@pytest.mark.parametrize("version", range(1, len(SCHEMA)))
def test_upgrade_from_every_older_schema_keeps_the_setup(tmp_path, version):
    """A database on schema n with a setup → the current version: printers, racks, users, settings and queue are
    untouched.
    """
    data = tmp_path / "data"
    data.mkdir()
    db_path = data / "printfarm.sqlite3"
    conn = sqlite3.connect(db_path)
    for i, script in enumerate(SCHEMA[:version], start=1):
        conn.executescript("BEGIN;" + script + f"PRAGMA user_version = {i}; COMMIT;")
    filled = seed(conn)
    conn.close()
    before = {t: _rows(db_path, t, cols) for t, cols in filled.items()}
    (data / "secret.key").write_bytes(Fernet.generate_key())
    copy = upgrade.prepare(data, db_path, data / "secret.key", "test")
    assert copy is not None and (copy / "printfarm.sqlite3").is_file() and (copy / "secret.key").is_file()
    assert upgrade.schema_of(copy / "printfarm.sqlite3") == version  # the copy is untouched
    Database(db_path).close()
    assert upgrade.schema_of(db_path) == len(SCHEMA)
    for t, cols in filled.items():
        assert _rows(db_path, t, cols) == before[t], t


def test_sample_databases_upgrade_with_secrets_intact(tmp_path):
    samples = sorted(FIX.glob("schema-*.sqlite3"))
    assert samples
    box = SecretBox(TEST_KEY.read_bytes().strip())
    for sample in samples:
        path = tmp_path / sample.name
        shutil.copy(sample, path)
        before = {t: _rows(path, t, ["*"]) for t in CHECKED}
        db = Database(path)
        for t in CHECKED:
            n = len(before[t][0]) if before[t] else 0
            after = [r[:n] for r in _rows(path, t, ["*"])]
            assert after == before[t], (sample.name, t)
        repo = PrinterRepo(db, box)
        assert repo.secret("bambu-test0001") == {"access_code": "12345678"}
        db.close()


def test_newer_database_is_refused_with_the_fitting_copy(tmp_path):
    data = tmp_path / "data"
    db_path = data / "printfarm.sqlite3"
    Database(db_path).close()
    (data / "secret.key").write_bytes(Fernet.generate_key())
    # As if an older version took a copy before the update, and a newer version then added schema.
    c = sqlite3.connect(db_path)
    c.execute(f"PRAGMA user_version = {len(SCHEMA) - 1}")
    c.close()
    copy = upgrade.prepare(data, db_path, data / "secret.key", "0.4.0")
    c = sqlite3.connect(db_path)
    c.execute(f"PRAGMA user_version = {len(SCHEMA) + 1}")
    c.execute("INSERT INTO settings (key, value, updated_at) VALUES ('app.version', ?, 'x')",
              (json.dumps({"version": "0.9.0", "schema": len(SCHEMA) + 1}),))
    c.commit()
    c.close()
    with pytest.raises(upgrade.SchemaTooNew) as err:
        upgrade.prepare(data, db_path, data / "secret.key", "0.4.0")
    text = str(err.value)
    assert "0.9.0" in text and copy.name in text and "does not start" in text
    with pytest.raises(DatabaseTooNew):
        Database(db_path)
    assert upgrade.schema_of(db_path) == len(SCHEMA) + 1  # not touched


def test_copies_before_upgrade_keep_the_last_five(tmp_path, monkeypatch):
    data = tmp_path / "data"
    db_path = data / "printfarm.sqlite3"
    Database(db_path).close()
    stamps = iter(f"20260101-0000{i:02d}" for i in range(10))

    class FakeNow:
        @staticmethod
        def now(tz=None):
            class S:
                def strftime(self, _):
                    return next(stamps)

                def isoformat(self, **_):
                    return "2026-01-01T00:00:00+00:00"
            return S()
    monkeypatch.setattr(upgrade, "datetime", FakeNow)
    for _ in range(7):
        upgrade.snapshot(data, db_path, data / "secret.key", from_schema=1, app_version="t")
    assert len(upgrade.copies(data)) == 5
    assert upgrade.prepare(data, db_path, data / "secret.key", "t") is None  # the same schema: no copy


def test_failed_migration_rolls_back(tmp_path, monkeypatch):
    path = tmp_path / "db.sqlite3"
    Database(path).close()
    import app.db as dbmod
    monkeypatch.setattr(dbmod, "SCHEMA", SCHEMA + ["CREATE TABLE halv (a); INSERT INTO finnes_ikke VALUES (1);"])
    with pytest.raises(sqlite3.Error):
        Database(path)
    c = sqlite3.connect(path)
    assert c.execute("PRAGMA user_version").fetchone()[0] == len(SCHEMA)
    assert c.execute("SELECT count(*) FROM sqlite_master WHERE name = 'halv'").fetchone()[0] == 0
    c.close()


def test_record_marks_the_app_version(tmp_path):
    db = Database(tmp_path / "db.sqlite3")
    upgrade.record(db, "0.4.0+abc")
    db.close()
    assert upgrade.recorded_version(tmp_path / "db.sqlite3") == {"version": "0.4.0+abc", "schema": len(SCHEMA)}


# --- export and import of the setup --------------------------------------------------------------
def _farm():
    svc = Services()
    db = svc.db
    c = sqlite3.connect(FIX / f"schema-{len(SCHEMA)}.sqlite3")
    c.row_factory = sqlite3.Row
    for t in ("racks", "printers"):
        for r in c.execute(f"SELECT * FROM {t}"):
            d = dict(r)
            db.execute(f"INSERT INTO {t} ({', '.join(d)}) VALUES ({', '.join('?' * len(d))})", tuple(d.values()))
    c.close()
    svc.repo._store_secret("bambu-test0001", {"access_code": "12345678"})
    db.execute("INSERT INTO settings (key, value, updated_at) VALUES ('start_rules', '{\"x\": 1}', 't')")
    db.execute("INSERT INTO settings (key, value, updated_at) VALUES ('notify.shared', ?, 't')",
               (json.dumps({"fmt": "ntfy", "events": ["alarm"], "url": "http://10.0.0.1/x", "token": "hemmelig"}),))
    # An override the export carries
    db.execute("INSERT INTO translation_overrides (lang, key, text, updated_at) VALUES ('uk', 'wall.title', 'Hallen', 't')")
    # an override in Norwegian, dropped 2026-12-18, is left out of the export
    db.execute("INSERT INTO translation_overrides (lang, key, text, updated_at) VALUES ('nb', 'nav.status', 'Status', 't')")
    return svc


def test_export_without_phrase_has_no_secrets_and_strips_receivers():
    svc = _farm()
    data = setup_io.export(svc.db, svc.box)
    text = json.dumps(data)
    assert data["secrets"] is None and "12345678" not in text and "hemmelig" not in text and "10.0.0.1" not in text
    assert {p["host"] for p in data["printers"]} == {"192.0.2.11", "192.0.2.12"}  # "All": the address is included
    assert "pw_hash" not in text and {u["username"] for u in data["users"]} == {"admin", "leser"}
    with pytest.raises(setup_io.SetupError):
        setup_io.export(svc.db, svc.box, passphrase="kort")


def test_import_on_a_new_machine_with_phrase():
    old = _farm()
    data = setup_io.parse(json.dumps(setup_io.export(old.db, old.box, passphrase="lang-frase-123")).encode())
    assert "12345678" not in json.dumps(data)
    new = Services()  # another machine, another key
    new.auth.create_user("leser2", VIEWER_PW, "viewer")
    pv = setup_io.preview(new.db, data, None)
    assert pv["secrets"] == "missing" and sorted(pv["printers_without_secret"]) == ["CORE One test", "P1S test 1"]
    assert setup_io.preview(new.db, data, "feil-frase-123")["secrets"] == "wrong"
    with pytest.raises(setup_io.SetupError):
        setup_io.apply(new.db, new.box, data, passphrase="feil-frase-123")
    data["translations"].append({"lang": "nb", "key": "nav.jobs", "text": "Jobber"})  # a file from before 1.0.22
    pv = setup_io.preview(new.db, data, "lang-frase-123")
    assert not [k for st in pv["sections"]["translations"].values() for k in st if k.startswith("nb:")]
    assert pv["secrets"] == "ok" and pv["printers_without_secret"] == ["CORE One test"]  # Prusa without a key here
    assert sorted(pv["sections"]["printers"]["new"]) == ["CORE One test", "P1S test 1"]
    res = setup_io.apply(new.db, new.box, data, passphrase="lang-frase-123", user="admin")
    assert sorted(res["printer_ids"]) == ["bambu-test0001", "prusa-test0002"]
    assert new.repo.secret("bambu-test0001") == {"access_code": "12345678"}
    rows = {r["id"]: r for r in new.repo.list()}
    assert rows["bambu-test0001"]["enabled"] == 1 and rows["prusa-test0002"]["enabled"] == 0
    assert rows["bambu-test0001"]["rack_id"] == "rack-a"
    assert new.db.one("SELECT value FROM settings WHERE key = 'start_rules'")["value"] == '{"x": 1}'
    nf = json.loads(new.db.one("SELECT value FROM settings WHERE key = 'notify.shared'")["value"])
    assert nf == {"fmt": "ntfy", "events": ["alarm"]}
    assert new.db.one("SELECT text FROM translation_overrides WHERE key = 'wall.title'")["text"] == "Hallen"
    assert not new.db.all("SELECT * FROM translation_overrides WHERE lang = 'nb'")
    # Existing users untouched, nobody knows the password of the new ones
    assert new.auth.authenticate("leser", VIEWER_PW, "127.0.0.1") is not None
    # The second time: everything is the same, nothing changes
    again = setup_io.preview(new.db, data, "lang-frase-123")
    assert again["sections"]["printers"]["new"] == [] and again["sections"]["racks"]["new"] == []


def test_import_merges_by_rack_name_and_printer_address_and_keeps_secrets():
    old = _farm()
    data = setup_io.export(old.db, old.box)
    new = Services()
    new.db.execute("INSERT INTO racks (id, name, sort, cols, require_plate_clear, created_at, updated_at) "
                   "VALUES ('egen', 'Reol A', 1, 2, 0, 't', 't')")
    new.db.execute("INSERT INTO printers (id, name, vendor, model, transport, host, serial, stale_after_s, enabled, "
                   "created_at, updated_at) VALUES ('bambu-lokal', 'Gammelt navn', 'bambu', 'P1S', 'bambu_lan', "
                   "'192.0.2.11', 'TESTSERIAL00001', 30, 1, 't', 't')")
    new.repo._store_secret("bambu-lokal", {"access_code": "lokal-kode"})
    pv = setup_io.preview(new.db, data)
    assert pv["sections"]["racks"]["changed"] == ["Reol A"] and pv["sections"]["printers"]["changed"] == ["P1S test 1"]
    setup_io.apply(new.db, new.box, data)
    assert new.db.one("SELECT count(*) AS n FROM racks")["n"] == 2
    p = new.repo.get("bambu-lokal")
    assert p["name"] == "P1S test 1" and p["rack_id"] == "egen" and p["enabled"] == 1
    assert new.repo.secret("bambu-lokal") == {"access_code": "lokal-kode"}  # beholdt
    assert new.repo.get("bambu-test0001") is None


def test_bad_files_are_refused():
    for raw, key in ((b"\xff", "setup.err.not_json"), (b"[]", "setup.err.format"),
                     (json.dumps({"format": "printfarm-config", "format_version": 99}).encode(), "setup.err.newer")):
        with pytest.raises(setup_io.SetupError) as err:
            setup_io.parse(raw)
        assert err.value.key == key


def test_setup_export_check_and_import_in_the_app(tmp_path):
    old = _farm()
    exported = json.dumps(setup_io.export(old.db, old.box, passphrase="lang-frase-123")).encode()
    svc = Services(str(tmp_path / "db.sqlite3"))
    manager = StatusManager([], AdapterFactory(svc.repo), backoff=FAST)
    backups = Backups(tmp_path, tmp_path / "db.sqlite3", tmp_path / "secret.key", "test")
    (tmp_path / "secret.key").write_bytes(Fernet.generate_key())
    c = TestClient(create_app(manager, svc.auth, svc.repo, backups=backups, start_manager=False))
    with c:
        login(c)
        c.get("/lang/uk")
        page = c.get("/admin/backup").text
        assert "Перенести налаштування на іншу ферму" in page and page.count('id="setup-title"') == 1
        assert "<section" not in re.search(r"<title>(.*?)</title>", page, re.S).group(1)
        tok = csrf_of(page)
        r = c.post("/admin/setup/export", data={"csrf": tok, "passphrase": "", "passphrase2": ""})
        assert r.status_code == 200 and r.headers["content-disposition"].startswith('attachment; filename="printfarm-oppsett-')
        assert json.loads(r.content)["format"] == "printfarm-config"
        r = c.post("/admin/setup/check", data={"csrf": tok, "passphrase": "lang-frase-123"},
                   files={"file": ("oppsett.json", exported, "application/json")})
        assert r.status_code == 200 and "Що зробить імпорт" in r.text and "P1S test 1" in r.text
        token = re.search(r'name="token" value="([0-9a-f]+)"', r.text).group(1)
        r = c.post("/admin/setup/import", data={"csrf": tok, "token": token, "passphrase": "lang-frase-123"})
        assert r.status_code == 200 and "принтерів — 2," in r.text and "Налаштування імпортовано." in r.text
        assert svc.repo.secret("bambu-test0001") == {"access_code": "12345678"}
        assert "bambu-test0001" in manager.configs  # connected without a restart
        assert any(p.name.startswith("preimport-") for p in (tmp_path / "backups").glob("*.zip"))
        assert c.post("/admin/setup/import", data={"csrf": tok, "token": token}).status_code == 400  # brukt opp
    viewer = TestClient(c.app)
    with viewer:
        login(viewer, "leser", VIEWER_PW)
        assert viewer.get("/admin/backup").status_code in (302, 303, 403)


def test_cli_export_and_import(tmp_path, monkeypatch, capsys):
    from app import cli
    src, dst = tmp_path / "a", tmp_path / "b"
    for d in (src, dst):
        d.mkdir()
    old = _farm()
    # The source machine: a database on disk with the same setup
    monkeypatch.setenv("PRINTFARM_DATA_DIR", str(src))
    (src / "secret.key").write_bytes(Fernet.generate_key())
    box = SecretBox((src / "secret.key").read_bytes())
    db = Database(src / "printfarm.sqlite3")
    PrinterRepo(db, box)
    data = setup_io.export(old.db, old.box)
    setup_io.apply(db, box, data)
    db.close()
    out = tmp_path / "oppsett.json"
    assert cli.main(["export-config", str(out)]) == 0
    assert oct(out.stat().st_mode)[-3:] == "600"
    monkeypatch.setenv("PRINTFARM_DATA_DIR", str(dst))
    assert cli.main(["import-config", str(out), "--yes"]) == 0
    printed = capsys.readouterr().out
    assert "printers: 2 new" in printed and "Imported" in printed
    c = sqlite3.connect(dst / "printfarm.sqlite3")
    assert c.execute("SELECT count(*) FROM printers").fetchone()[0] == 2
    c.close()
    # An id that is not here stops the export of chosen printers, instead of leaving that printer out quietly.
    monkeypatch.setenv("PRINTFARM_DATA_DIR", str(src))
    some = tmp_path / "noen.json"
    assert cli.main(["export-config", str(some), "--printers", "bambu-test0001,bambu-skrivefeil"]) == 1
    assert "bambu-skrivefeil" in capsys.readouterr().err and not some.exists()
    assert cli.main(["export-config", str(some), "--printers", ","]) == 1 and not some.exists()
    assert cli.main(["export-config", str(some), "--printers", "bambu-test0001"]) == 0
    assert [p["id"] for p in json.loads(some.read_text())["printers"]] == ["bambu-test0001"]


def test_export_of_chosen_printers_carries_them_alone_to_another_farm():
    old = _farm()
    old.repo.set_enabled("bambu-test0001", False)  # archived here: the new farm decides for itself
    with pytest.raises(setup_io.SetupError):
        setup_io.export(old.db, old.box, printer_ids=["finnes-ikke"])
    data = setup_io.export(old.db, old.box, passphrase="lang-frase-123", printer_ids=["bambu-test0001"])
    assert [p["id"] for p in data["printers"]] == ["bambu-test0001"]
    assert not {"rack_id", "position", "level", "enabled"} & set(data["printers"][0])
    for part in ("racks", "rack_rows", "settings", "users", "translations", "hms_texts", "firmware_approved",
                 "power_relays"):
        assert data[part] == []
    assert "12345678" not in json.dumps(data) and data["secrets"]["count"] == 1
    new = Services()
    parsed = setup_io.parse(json.dumps(data).encode())
    pv = setup_io.preview(new.db, parsed, "lang-frase-123")
    assert pv["sections"]["printers"]["new"] == ["P1S test 1"] and pv["sections"]["users"]["new"] == []
    setup_io.apply(new.db, new.box, parsed, passphrase="lang-frase-123", user="admin")
    (row,) = new.repo.list()
    assert row["enabled"] == 1 and row["rack_id"] is None and row["host"] == "192.0.2.11"
    assert new.repo.secret("bambu-test0001") == {"access_code": "12345678"}


def test_personal_notification_targets_stay_out_of_the_setup_file():
    """They are stored by user id, and users get other ids on another machine (final review 1.0.12, N1)."""
    old = _farm()
    old.db.execute("INSERT INTO settings (key, value, updated_at) VALUES ('notify.user.1', ?, 't')",
                   (json.dumps({"fmt": "ntfy", "events": ["failed"], "lang": "nb"}),))
    data = setup_io.export(old.db, old.box)
    keys = [s["key"] for s in data["settings"]]
    assert "notify.user.1" not in keys and "notify.shared" in keys
    # a file from before carries them: they are neither shown nor imported
    data["settings"].append({"key": "notify.user.1", "value": json.dumps({"fmt": "ntfy", "events": ["done"]})})
    data = setup_io.parse(json.dumps(data).encode())
    new = Services()
    assert "notify.user.1" not in json.dumps(setup_io.preview(new.db, data, None)["sections"]["settings"])
    setup_io.apply(new.db, new.box, data, user="admin")
    assert new.db.one("SELECT 1 FROM settings WHERE key = 'notify.user.1'") is None
    assert new.db.one("SELECT 1 FROM settings WHERE key = 'notify.shared'") is not None
