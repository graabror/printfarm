"""Anonymised example setup for the upgrade test (step 6).

Only invented names, TEST-NET addresses (192.0.2.0/24, RFC 5737) and a test key that is not used anywhere
else. ``seed(conn)`` inserts the rows in the tables and columns that exist in the database, so the same setup
can be used against all earlier schema versions. ``python -m tests.fixtures.upgrade.seed`` makes the example
database for the current schema (``schema-<n>.sqlite3``). Make it again only when a new version is released,
and add it to Git.
"""
from __future__ import annotations

import json
import sqlite3
import sys
from pathlib import Path
from typing import Any, Dict, List

HERE = Path(__file__).resolve().parent
TEST_KEY = HERE / "test.key"
T = "2026-01-01T00:00:00+00:00"

ROWS: Dict[str, List[Dict[str, Any]]] = {
    "users": [
        {"id": 1, "username": "admin", "pw_hash": "$argon2id$v=19$m=65536,t=3,p=4$dGVzdHNhbHQ$dGVzdA", "role": "admin", "active": 1, "created_at": T},
        {"id": 2, "username": "operator-a", "pw_hash": "$argon2id$v=19$m=65536,t=3,p=4$dGVzdHNhbHQ$dGVzdA", "role": "operator", "active": 1, "created_at": T},
    ],
    "racks": [
        {"id": "rack-a", "name": "Reol A", "sort": 1, "cols": 4, "require_plate_clear": 1, "created_at": T, "updated_at": T},
        {"id": "rack-b", "name": "Reol B", "sort": 2, "cols": None, "require_plate_clear": 0, "created_at": T, "updated_at": T},
    ],
    "printers": [
        {"id": "bambu-test0001", "name": "P1S test 1", "vendor": "bambu", "model": "P1S", "transport": "bambu_lan",
         "host": "192.0.2.11", "serial": "TESTSERIAL00001", "stale_after_s": 30, "cert_fingerprint": None, "enabled": 1,
         "created_at": T, "updated_at": T, "feeder": "ams", "rack_id": "rack-a", "position": 1, "short_name": "A1",
         "read_only": 0},
        {"id": "prusa-test0002", "name": "CORE One test", "vendor": "prusa", "model": "CORE One", "transport": "prusalink",
         "host": "192.0.2.12", "serial": None, "stale_after_s": 10, "cert_fingerprint": None, "enabled": 1,
         "created_at": T, "updated_at": T, "feeder": "single", "rack_id": "rack-b", "position": 1, "short_name": None,
         "read_only": 1},
    ],
    "settings": [
        {"key": "start_rules", "value": json.dumps({"groups": {"rack-a": {"max_per_round": 1, "gap_min": 2}}}),
         "updated_at": T, "updated_by": "admin"},
        {"key": "remote_access", "value": "0", "updated_at": T, "updated_by": "admin"},
    ],
    "translation_overrides": [{"lang": "nb", "key": "wall.title", "text": "Hallen", "updated_at": T, "updated_by": "admin"}],
    "hms_texts": [{"code": "0300-1000-0001-0001", "lang": "en", "text": "Test error"}],
    "folders": [{"id": 1, "name": "Kunder", "parent_id": None, "created_at": T}],
    "files": [{"id": 1, "sha256": "0" * 64, "size": 10, "original_name": "kube.gcode.3mf", "stored_path": "files/00/kube",
               "profile": "{}", "thumb_path": None, "folder_id": 1, "created_by": "admin", "created_at": T}],
    "print_requests": [{"id": 1, "file_id": 1, "kind": "any", "printers": "[]", "model": "P1S", "racks": "[]",
                        "copies": 3, "sort": 1, "source": "archive", "created_by": "admin", "created_at": T}],
    "printer_maintenance": [{"printer_id": "prusa-test0002", "since": T, "by_user": "admin"}],
    "printer_hours": [{"printer_id": "bambu-test0001", "counted_s": 7200.0, "base_hours": 1672.0, "since": T,
                       "updated_at": T}],
}


def seed(conn: sqlite3.Connection) -> Dict[str, List[str]]:
    """Insert the rows where the table exists. Returns table → the columns that were filled."""
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
    filled: Dict[str, List[str]] = {}
    for table, rows in ROWS.items():
        if table not in tables:
            continue
        cols = {r[1] for r in conn.execute(f"PRAGMA table_info({table})")}
        for row in rows:
            use = {k: v for k, v in row.items() if k in cols}
            conn.execute(f"INSERT INTO {table} ({', '.join(use)}) VALUES ({', '.join('?' * len(use))})", tuple(use.values()))
            filled[table] = sorted(use)
    conn.commit()
    return filled


def make_current() -> Path:
    sys.path.insert(0, str(HERE.parents[2]))
    from app.db import SCHEMA, Database
    from app.secretbox import SecretBox

    out = HERE / f"schema-{len(SCHEMA)}.sqlite3"
    out.unlink(missing_ok=True)
    db = Database(out)
    db.close()
    conn = sqlite3.connect(out)
    seed(conn)
    box = SecretBox(TEST_KEY.read_bytes().strip())
    conn.execute("INSERT INTO printer_secrets (printer_id, blob) VALUES (?, ?)",
                 ("bambu-test0001", box.seal({"access_code": "12345678"})))
    conn.execute("PRAGMA journal_mode = DELETE")
    conn.commit()
    conn.execute("VACUUM")
    conn.execute("PRAGMA journal_mode = DELETE")  # no -wal/-shm next to the file in Git
    conn.close()
    return out


if __name__ == "__main__":
    print(make_current())
