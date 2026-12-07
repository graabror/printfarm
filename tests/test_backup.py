"""Backup and restore (app/backup.py)."""
from __future__ import annotations

import json
import re
import shutil
import sqlite3
import zipfile
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from app.backup import KEEP_AUTO, BackupError, Backups, apply_pending
from app.db import Database


def _setup(tmp_path: Path):
    data = tmp_path / "data"
    data.mkdir()
    db = Database(str(data / "printfarm.sqlite3"))
    key = Fernet.generate_key()
    (data / "secret.key").write_bytes(key)
    db.execute("INSERT INTO printers (id, name, vendor, model, transport, host, created_at, updated_at) "
               "VALUES ('p1', 'P2S 871', 'bambu', 'P2S', 'bambu_lan', '10.0.0.5', 'x', 'x')")
    db.execute("INSERT INTO printer_secrets (printer_id, blob) VALUES ('p1', ?)", (Fernet(key).encrypt(b"kode"),))
    db.execute("INSERT INTO event_log (at, level, source, detail) VALUES ('x', 'info', 'app', 'hei')")
    db.execute("INSERT INTO users (id, username, pw_hash, role, created_at) VALUES (1, 'u', 'x', 'admin', 'x')")
    db.execute("INSERT INTO sessions (token_hash, user_id, csrf, expires_at) VALUES ('t', 1, 'c', 2)")
    (data / "files").mkdir()
    (data / "files" / "abc.gcode.3mf").write_bytes(b"G28\n" * 100)
    (data / "feedback").mkdir()
    (data / "feedback" / "feedback-1.png").write_bytes(b"\x89PNG\r\n\x1a\nxx")
    return data, db, Backups(data, data / "printfarm.sqlite3", data / "secret.key", "0.4.0-test")


def _count(path: Path, table: str) -> int:
    with sqlite3.connect(path) as c:
        return c.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]


def test_full_backup_roundtrip_with_passphrase_on_new_machine(tmp_path):
    data, db, b = _setup(tmp_path)
    z = b.create(passphrase="riktig passordfrase", live_db=db)
    with zipfile.ZipFile(z) as zf:
        names = set(zf.namelist())
        m = json.loads(zf.read("manifest.json"))
    assert {"manifest.json", "printfarm.sqlite3", "files/abc.gcode.3mf", "feedback/feedback-1.png", "key.enc"} <= names
    assert m["sections"] == ["settings", "history", "files"] and m["key"]["kdf"] == "scrypt"
    assert b"kode" not in z.read_bytes()  # the printer code is encrypted, the key too

    # New machine: another key, empty data
    new = tmp_path / "ny"
    new.mkdir()
    db2 = Database(str(new / "printfarm.sqlite3"))
    (new / "secret.key").write_bytes(Fernet.generate_key())
    b2 = Backups(new, new / "printfarm.sqlite3", new / "secret.key")
    with pytest.raises(BackupError, match="passphrase_needed"):
        b2.inspect(z)
    with pytest.raises(BackupError, match="err.passphrase"):
        b2.inspect(z, "feil frase")
    info = b2.inspect(z, "riktig passordfrase")
    assert info["key_included"] and info["secrets_ok"] and info["counts"]["printers"] == 1
    safety = b2.stage(z, "riktig passordfrase", live_db=db2)
    assert safety.name.startswith("before-restore-")
    db2._conn.close()
    assert apply_pending(new, new / "printfarm.sqlite3", new / "secret.key")["sections"] == ["settings", "history", "files"]
    assert _count(new / "printfarm.sqlite3", "printers") == 1 and _count(new / "printfarm.sqlite3", "event_log") == 1
    assert _count(new / "printfarm.sqlite3", "sessions") == 0  # sessions are never included
    assert (new / "files" / "abc.gcode.3mf").exists() and (new / "secret.key").read_bytes() == (data / "secret.key").read_bytes()
    assert not (new / "restore-pending").exists()
    with sqlite3.connect(new / "printfarm.sqlite3") as c:
        blob = c.execute("SELECT blob FROM printer_secrets").fetchone()[0]
    assert Fernet((new / "secret.key").read_bytes()).decrypt(blob) == b"kode"


def test_restore_into_an_empty_data_dir_like_a_fresh_docker_install(tmp_path):
    """First start in Docker: the data folder is empty, and the copy from the old machine is restored before the
    app starts
        There is no database to copy, and the copy is checked against the app's version.
    """
    data, db, b = _setup(tmp_path)
    z = b.create(passphrase="riktig passordfrase", live_db=db)
    empty = tmp_path / "docker-data"
    empty.mkdir()
    b2 = Backups(empty, empty / "printfarm.sqlite3", empty / "secret.key")
    info = b2.inspect(z, "riktig passordfrase")
    assert info["key_included"] and info["counts"]["printers"] == 1
    assert b2.stage(z, "riktig passordfrase") is None  # nothing to copy
    apply_pending(empty, empty / "printfarm.sqlite3", empty / "secret.key")
    assert _count(empty / "printfarm.sqlite3", "printers") == 1
    assert (empty / "secret.key").read_bytes() == (data / "secret.key").read_bytes()
    with zipfile.ZipFile(z) as zf:  # a copy from a newer version is rejected on an empty machine too
        m = json.loads(zf.read("manifest.json"))
        items = {n: zf.read(n) for n in zf.namelist()}
    m["schema_version"] = 999
    newer = tmp_path / "nyere.zip"
    with zipfile.ZipFile(newer, "w") as zf:
        for n, d in items.items():
            zf.writestr(n, json.dumps(m) if n == "manifest.json" else d)
    other = tmp_path / "tom2"
    other.mkdir()
    with pytest.raises(BackupError, match="newer"):
        Backups(other, other / "printfarm.sqlite3", other / "secret.key").inspect(newer, "riktig passordfrase")


def test_settings_only_and_key_check_without_passphrase(tmp_path):
    data, db, b = _setup(tmp_path)
    z = b.create(["settings"], live_db=db)
    with zipfile.ZipFile(z) as zf:
        names = set(zf.namelist())
        zf.extract("printfarm.sqlite3", tmp_path / "x")
    assert "key.enc" not in names and not any(n.startswith(("files/", "feedback/")) for n in names)
    assert _count(tmp_path / "x" / "printfarm.sqlite3", "event_log") == 0
    assert _count(tmp_path / "x" / "printfarm.sqlite3", "printers") == 1
    assert b.inspect(z)["secrets_ok"] is True  # the same machine: the key here reads the codes
    (data / "secret.key").write_bytes(Fernet.generate_key())
    assert b.inspect(z)["secrets_ok"] is False  # another key: the codes must be entered again


def test_damaged_or_newer_backups_are_refused(tmp_path):
    data, db, b = _setup(tmp_path)
    z = b.create(live_db=db)
    bad = tmp_path / "bad.zip"
    with zipfile.ZipFile(z) as src, zipfile.ZipFile(bad, "w") as dst:
        for n in src.namelist():
            dst.writestr(n, src.read(n) + (b"x" if n == "files/abc.gcode.3mf" else b""))
    with pytest.raises(BackupError, match="checksum"):
        b.inspect(bad)
    newer = tmp_path / "newer.zip"
    with zipfile.ZipFile(z) as src, zipfile.ZipFile(newer, "w") as dst:
        for n in src.namelist():
            body = src.read(n)
            if n == "manifest.json":
                m = json.loads(body)
                m["schema_version"] += 1
                body = json.dumps(m).encode()
            dst.writestr(n, body)
    with pytest.raises(BackupError, match="newer"):
        b.inspect(newer)
    (tmp_path / "junk.zip").write_bytes(b"ikke zip")
    with pytest.raises(BackupError, match="not_zip"):
        b.inspect(tmp_path / "junk.zip")


def test_auto_backups_keep_14(tmp_path):
    data, db, b = _setup(tmp_path)
    b.folder.mkdir()
    for i in range(20):
        (b.folder / f"auto-202611{i:02d}-030000.zip").write_bytes(b"")
    (b.folder / "manual-20261101-120000.zip").write_bytes(b"")
    b.prune()
    assert len(list(b.folder.glob("auto-*.zip"))) == KEEP_AUTO
    assert (b.folder / "manual-20261101-120000.zip").exists()  # manual ones are not deleted



def test_weekly_kept_two_and_leftover_parts_removed(tmp_path):
    """Gjennomgang 2026-11-25, funn 10."""
    data, db, b = _setup(tmp_path)
    b.folder.mkdir()
    for i in range(5):
        (b.folder / f"weekly-202611{i:02d}-030000.zip").write_bytes(b"")
    (b.folder / "auto-20261101-030000.part").write_bytes(b"halv")
    b.prune()
    assert len(list(b.folder.glob("weekly-*.zip"))) == 2 and not list(b.folder.glob("*.part"))


def test_no_space_refuses_and_leaves_nothing(tmp_path, monkeypatch):
    data, db, b = _setup(tmp_path)
    import app.backup as B
    monkeypatch.setattr(B.shutil, "disk_usage", lambda p: type("U", (), {"free": 1024})())
    with pytest.raises(BackupError, match="no_space"):
        b.create(live_db=db)
    assert not list(b.folder.glob("*.zip")) and not list(b.folder.glob("*.part"))


def test_failed_write_removes_partial(tmp_path, monkeypatch):
    data, db, b = _setup(tmp_path)
    monkeypatch.setattr(Backups, "_add_dir", staticmethod(lambda *a: (_ for _ in ()).throw(OSError("disk full"))))
    with pytest.raises(OSError):
        b.create(live_db=db)
    assert not list(b.folder.glob("*.part")) and not list(b.folder.glob("*.zip"))


def test_restore_only_unpacks_checked_files_and_paths_point_into_files_dir(tmp_path):
    """Findings 11 and 18: a copy with a file that is not in the manifest, and a database with paths from another
    machine
        or outside the archive. Only checked files are unpacked, and all paths point into the data folder afterwards.
    """
    from app.domain.archive import Archive
    data, db, b = _setup(tmp_path)
    db.execute("INSERT INTO files (sha256, size, original_name, stored_path, profile, thumb_path, created_by, created_at) "
               "VALUES ('s1', 1, 'a.gcode.3mf', '/old/machine/data/files/abc.gcode.3mf', '{}', '/etc/passwd', 'u', 'x')")
    z = b.create(live_db=db)
    with zipfile.ZipFile(z, "a") as zf:
        zf.writestr("files/sniket-inn.gcode", "M84")
    new = tmp_path / "ny"
    new.mkdir()
    db2 = Database(str(new / "printfarm.sqlite3"))
    (new / "secret.key").write_bytes((data / "secret.key").read_bytes())
    b2 = Backups(new, new / "printfarm.sqlite3", new / "secret.key")
    b2.stage(z, live_db=db2)
    db2._conn.close()
    apply_pending(new, new / "printfarm.sqlite3", new / "secret.key")
    assert (new / "files" / "abc.gcode.3mf").exists() and not (new / "files" / "sniket-inn.gcode").exists()
    db3 = Database(str(new / "printfarm.sqlite3"))
    Archive(db3, new / "files", max_file_bytes=10 ** 9)
    row = db3.one("SELECT stored_path, thumb_path FROM files WHERE sha256 = 's1'")
    assert Path(row["stored_path"]).parent.resolve() == (new / "files").resolve()
    assert Path(row["stored_path"]).exists()
    assert Path(row["thumb_path"]).parent.resolve() == (new / "files").resolve()  # not /etc/passwd

# --- nettsiden ------------------------------------------------------------------------------
def test_backup_page_admin_only_and_check_flow(tmp_path, clock):
    from fastapi.testclient import TestClient
    from app.web.app import create_app
    from tests.conftest import Services, login, make_manager
    services = Services(str(tmp_path / "data" / "printfarm.sqlite3"))  # its own data folder, never the project folder
    services.auth.create_user("ola", "operatør-passord-1", "operator")
    data = Path(services.auth.db.path).parent
    (data / "secret.key").write_bytes(Fernet.generate_key())
    b = Backups(data, Path(services.auth.db.path), data / "secret.key", "t")
    m, _ = make_manager(clock)
    app = create_app(m, services.auth, services.repo, start_manager=False, backups=b)
    with TestClient(app) as c:
        login(c, "ola", "operatør-passord-1")
        assert c.get("/admin/backup", follow_redirects=False).status_code in (303, 403)
    with TestClient(app) as c:
        login(c)
        page = c.get("/admin/backup")
        tok = re.search(r'name="csrf" value="([^"]+)"', page.text).group(1)
        r = c.post("/admin/backup/create", data={"csrf": tok, "history": "1", "passphrase": "kort", "passphrase2": "kort"})
        assert r.status_code == 400
        r = c.post("/admin/backup/create", data={"csrf": tok, "history": "1"})
        name = b.list()[0]["name"]
        assert name.startswith("manual-") and name in r.text
        dl = c.get(f"/admin/backup/download/{name}")
        assert dl.status_code == 200 and dl.content[:2] == b"PK"
        assert c.get("/admin/backup/download/..%2Fprintfarm.sqlite3").status_code == 404
        chk = c.post("/admin/backup/check", data={"csrf": tok}, files={"file": ("b.zip", dl.content, "application/zip")})
        assert chk.status_code == 200, re.findall(r"role=\"alert\">([^<]*)", chk.text)
        assert 'action="/admin/backup/restore"' in chk.text


def test_only_the_newest_copies_from_before_an_update_are_kept(tmp_path):
    """Operator 2026-12-07: every update from the app left its backup behind. The five newest stay."""
    from app.backup import KEEP_PREUPDATE
    folder = tmp_path / "backups"
    folder.mkdir()
    for i in range(KEEP_PREUPDATE + 3):
        (folder / f"preupdate-202612{i + 1:02d}-120000.zip").write_bytes(b"x")
    (folder / "manual-20260101-120000.zip").write_bytes(b"x")
    Backups(tmp_path, tmp_path / "printfarm.sqlite3", tmp_path / "secret.key", "t").prune()
    left = sorted(p.name for p in folder.glob("*.zip"))
    assert len(left) == KEEP_PREUPDATE + 1 and "manual-20260101-120000.zip" in left
    assert "preupdate-20261201-120000.zip" not in left and "preupdate-20261208-120000.zip" in left
