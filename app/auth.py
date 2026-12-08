"""Local users, server-stored sessions, CSRF and simple login rate limiting."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable, Dict, List, Optional, Tuple

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from app.i18n import Msg
from app.db import Database

ROLES = ("viewer", "operator", "admin")
ROLE_RANK = {r: i for i, r in enumerate(ROLES)}
MIN_PASSWORD_LEN = 10

_ph = PasswordHasher()
# Used to take the same time when the user does not exist.
_DUMMY_HASH = _ph.hash("not-a-real-user-" + secrets.token_hex(8))


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


@dataclass(frozen=True)
class User:
    id: int
    username: str
    role: str
    active: bool

    def has_role(self, role: str) -> bool:
        return self.active and ROLE_RANK[self.role] >= ROLE_RANK[role]


@dataclass(frozen=True)
class Session:
    user: User
    csrf: str
    token_hash: str


class AuthError(Exception):
    """An error shown to the user. ``msg`` is translatable; ``str()`` gives English text."""

    def __init__(self, msg: Msg) -> None:
        self.msg = msg
        super().__init__(str(msg))


def _hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def validate_password(pw: str) -> None:
    if len(pw) < MIN_PASSWORD_LEN:
        raise AuthError(Msg("auth.err.password_short", min=MIN_PASSWORD_LEN))


def validate_username(name: str) -> str:
    name = name.strip()
    if not (2 <= len(name) <= 64) or any(c.isspace() for c in name):
        raise AuthError(Msg("auth.err.username"))
    return name


class LoginLimiter:
    """After ``max_failures`` failures on the same user name/address, attempts are blocked for ``lockout_s``.
    """

    def __init__(self, max_failures: int = 5, lockout_s: float = 60.0,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self.max_failures = max_failures
        self.lockout_s = lockout_s
        self.clock = clock
        self._state: Dict[Tuple[str, str], Tuple[int, float]] = {}

    def blocked(self, username: str, addr: str) -> bool:
        n, since = self._state.get((username.lower(), addr), (0, 0.0))
        if n < self.max_failures:
            return False
        if self.clock() - since > self.lockout_s:
            self._state.pop((username.lower(), addr), None)
            return False
        return True

    def failure(self, username: str, addr: str) -> None:
        key = (username.lower(), addr)
        n, _ = self._state.get(key, (0, 0.0))
        self._state[key] = (n + 1, self.clock())

    def success(self, username: str, addr: str) -> None:
        self._state.pop((username.lower(), addr), None)


class AuthService:
    def __init__(self, db: Database, session_ttl_s: int = 12 * 3600,
                 wall: Callable[[], float] = time.time) -> None:
        self.db = db
        self.session_ttl_s = session_ttl_s
        self.wall = wall
        self.limiter = LoginLimiter()

    # --- brukere ------------------------------------------------------------
    def create_user(self, username: str, password: str, role: str) -> User:
        username = validate_username(username)
        validate_password(password)
        if role not in ROLES:
            raise AuthError(Msg("auth.err.role"))
        if self.db.one("SELECT 1 FROM users WHERE username = ?", (username,)):
            raise AuthError(Msg("auth.err.exists"))
        cur = self.db.execute(
            "INSERT INTO users (username, pw_hash, role, active, created_at) VALUES (?,?,?,1,?)",
            (username, _ph.hash(password), role, now_iso()),
        )
        return User(cur.lastrowid, username, role, True)

    def set_password(self, username: str, password: str) -> None:
        validate_password(password)
        cur = self.db.execute("UPDATE users SET pw_hash = ? WHERE username = ?", (_ph.hash(password), username))
        if cur.rowcount == 0:
            raise AuthError(Msg("auth.err.not_found"))
        self.db.execute(
            "DELETE FROM sessions WHERE user_id = (SELECT id FROM users WHERE username = ?)", (username,)
        )

    def set_active(self, user_id: int, active: bool) -> None:
        self.db.execute("UPDATE users SET active = ? WHERE id = ?", (1 if active else 0, user_id))
        if not active:
            self.db.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))

    def users(self) -> List[User]:
        return [User(r["id"], r["username"], r["role"], bool(r["active"]))
                for r in self.db.all("SELECT * FROM users ORDER BY username")]

    def has_users(self) -> bool:
        return self.db.one("SELECT 1 FROM users LIMIT 1") is not None

    def active_admins(self) -> int:
        return self.db.one("SELECT COUNT(*) FROM users WHERE role = 'admin' AND active = 1")[0]

    # --- innlogging ---------------------------------------------------------
    def authenticate(self, username: str, password: str, addr: str) -> User:
        if self.limiter.blocked(username, addr):
            raise AuthError(Msg("auth.err.locked"))
        row = self.db.one("SELECT * FROM users WHERE username = ?", (username.strip(),))
        try:
            _ph.verify(row["pw_hash"] if row else _DUMMY_HASH, password)
            ok = row is not None and bool(row["active"])
        except (VerificationError, InvalidHashError):
            ok = False
        if not ok:
            self.limiter.failure(username, addr)
            raise AuthError(Msg("auth.err.wrong"))
        self.limiter.success(username, addr)
        if _ph.check_needs_rehash(row["pw_hash"]):
            self.db.execute("UPDATE users SET pw_hash = ? WHERE id = ?", (_ph.hash(password), row["id"]))
        return User(row["id"], row["username"], row["role"], True)

    def start_session(self, user: User) -> str:
        token = secrets.token_urlsafe(32)
        self.db.execute("DELETE FROM sessions WHERE expires_at < ?", (self.wall(),))
        self.db.execute(
            "INSERT INTO sessions (token_hash, user_id, csrf, expires_at) VALUES (?,?,?,?)",
            (_hash_token(token), user.id, secrets.token_urlsafe(24), self.wall() + self.session_ttl_s),
        )
        return token

    def session(self, token: Optional[str]) -> Optional[Session]:
        if not token:
            return None
        row = self.db.one(
            "SELECT s.token_hash, s.csrf, s.expires_at, u.id, u.username, u.role, u.active "
            "FROM sessions s JOIN users u ON u.id = s.user_id WHERE s.token_hash = ?",
            (_hash_token(token),),
        )
        if row is None or row["expires_at"] < self.wall() or not row["active"]:
            return None
        return Session(User(row["id"], row["username"], row["role"], True), row["csrf"], row["token_hash"])

    def session_alive(self, token_hash: str, role: str = "viewer") -> bool:
        """Whether the session with this hash is still good and its user has the role. For the OrcaSlicer gate,
        which only ever sees the hash.
        """
        row = self.db.one(
            "SELECT s.expires_at, u.role, u.active FROM sessions s JOIN users u ON u.id = s.user_id "
            "WHERE s.token_hash = ?", (token_hash,))
        return bool(row is not None and row["expires_at"] >= self.wall() and row["active"]
                    and ROLE_RANK[row["role"]] >= ROLE_RANK[role])

    def end_session(self, token: Optional[str]) -> None:
        if token:
            self.db.execute("DELETE FROM sessions WHERE token_hash = ?", (_hash_token(token),))

    def audit(self, actor: Optional[str], action: str, target: Optional[str] = None,
              detail: Optional[str] = None, *, device: Optional[str] = None, origin: Optional[str] = None) -> None:
        """Audit log. ``device`` and ``origin`` (device and network) are set by the web layer; otherwise empty.
        """
        self.db.execute(
            "INSERT INTO audit_log (at, actor, action, target, detail, device, origin) VALUES (?,?,?,?,?,?,?)",
            (now_iso(), actor, action, target, detail, device, origin),
        )


def csrf_ok(expected: str, given: Optional[str]) -> bool:
    # Compared as bytes: compare_digest refuses a str with characters outside ASCII, and a forged token must
    # give 403, not 500.
    return bool(given) and hmac.compare_digest(expected.encode("utf-8"), (given or "").encode("utf-8"))
