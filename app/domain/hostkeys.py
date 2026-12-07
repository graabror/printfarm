"""The keys OrcaSlicer on a PC sends files with (docs/features/slicer-link.md).

A key belongs to one person, or to the installation when login is off, and gives two things only: put a file in
the archive, and ask for it to be printed through the queue. A key stays the same until someone revokes it, so
that every PC that has it keeps working. A request is checked against the key's hash; the key itself is kept
sealed with the installation's own key, so that its page can show it and put it into profile files.
"""
from __future__ import annotations

import hashlib
import secrets
from typing import Any, Dict, List, Optional

from app.auth import now_iso

MAX_KEY = 200
SHARED = "shared"  # the owner of the one key an installation without login has


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


class HostKeys:
    def __init__(self, db: Any, box: Any = None) -> None:
        self.db = db
        self.box = box  # app.secretbox.SecretBox, or None: then a key can be read only when it is made

    def make(self, username: str) -> Optional[str]:
        """A key for the owner, or None when they have one: a key is never replaced, only revoked."""
        if self.of(username) is not None:
            return None
        key = secrets.token_urlsafe(24)
        sealed = self.box.seal({"key": key}) if self.box is not None else None
        self.db.execute("INSERT INTO host_keys (username, key_hash, hint, created_at, key_sealed) VALUES (?,?,?,?,?)",
                        (username, _hash(key), key[-4:], now_iso(), sealed))
        return key

    def revoke(self, username: str) -> bool:
        return self.db.execute("DELETE FROM host_keys WHERE username = ?", (username,)).rowcount > 0

    def of(self, username: str) -> Optional[Dict[str, Any]]:
        r = self.db.one("SELECT username, hint, created_at, last_used_at FROM host_keys WHERE username = ?", (username,))
        return dict(r) if r else None

    def all(self) -> List[Dict[str, Any]]:
        return [dict(r) for r in self.db.all(
            "SELECT username, hint, created_at, last_used_at FROM host_keys ORDER BY username")]

    def read(self, username: str) -> Optional[str]:
        """The owner's key as it is, for their own page and their profile files. None when it cannot be read."""
        r = self.db.one("SELECT key_sealed FROM host_keys WHERE username = ?", (username,))
        if r is None or r["key_sealed"] is None or self.box is None:
            return None
        try:
            return self.box.open(bytes(r["key_sealed"])).get("key")
        except Exception:  # noqa: BLE001  sealed with another installation's key (a moved database)
            return None

    def owner(self, key: str) -> Optional[str]:
        """Whose key it is, or None. The hash is looked up, so the time taken says nothing about the key."""
        key = key.strip()
        if not key or len(key) > MAX_KEY:
            return None
        r = self.db.one("SELECT username FROM host_keys WHERE key_hash = ?", (_hash(key),))
        if r is None:
            return None
        self.db.execute("UPDATE host_keys SET last_used_at = ? WHERE username = ?", (now_iso(), r["username"]))
        return str(r["username"])
