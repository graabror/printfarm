"""Local users, server-stored sessions, CSRF and simple login rate limiting."""
from __future__ import annotations

import hashlib
import hmac
import secrets
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from app.i18n import Msg
from app.db import Database

ROLES = ("viewer", "operator", "admin")
ROLE_RANK = {r: i for i, r in enumerate(ROLES)}
RESET_KEY = "sessions.reset."  # + user id: when the user's sessions were last ended (a wall time)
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
    expires_at: float = 0.0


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


def limiter_name(username: str) -> str:
    """The name the login limiter counts under: without surrounding whitespace and case-folded, so "admin",
    " Admin" and "admin" with 40 spaces after it share one counter (whole-project security review, M2). Cut to 64
    characters, the longest a user name can be.
    """
    return username.strip().casefold()[:64]  # no user name is longer, and it bounds what the limiter keeps


class LoginLimiter:
    """After ``max_failures`` failures on the same user name/address, attempts are blocked for ``lockout_s``.

    Sign-ins from outside also have a cap per user name over every outside address together (``per_account=True``):
    after ``account_max`` failures within ``account_window_s`` the name is blocked from outside until that window
    has passed, so a source that changes address on every try (a block of IPv6 addresses) cannot keep guessing
    (whole-project security review, M2). Sign-ins from the local network neither count towards it nor meet it,
    and a local success leaves it, so nobody outside can lock an administrator out of the farm (M2b). The name is
    normalised with ``limiter_name``.
    """

    def __init__(self, max_failures: int = 5, lockout_s: float = 60.0,
                 clock: Callable[[], float] = time.monotonic, account_max: int = 20,
                 account_window_s: float = 900.0) -> None:
        self.max_failures = max_failures
        self.lockout_s = lockout_s
        self.clock = clock
        self.account_max = account_max
        self.account_window_s = account_window_s
        self._state: Dict[Tuple[str, str], Tuple[int, float]] = {}
        self._accounts: Dict[str, Tuple[int, float]] = {}  # name: (failures, when the window began)

    def _account_blocked(self, name: str) -> bool:
        n, since = self._accounts.get(name, (0, 0.0))
        if self.clock() - since > self.account_window_s:
            self._accounts.pop(name, None)
            return False
        return n >= self.account_max

    def blocked(self, username: str, addr: str, per_account: bool = False) -> bool:
        name = limiter_name(username)
        if per_account and self._account_blocked(name):
            return True
        n, since = self._state.get((name, addr), (0, 0.0))
        if n < self.max_failures:
            return False
        if self.clock() - since > self.lockout_s:
            self._state.pop((name, addr), None)
            return False
        return True

    MAX_ENTRIES = 5000

    def failure(self, username: str, addr: str, per_account: bool = False) -> None:
        name = limiter_name(username)
        key = (name, addr)
        now = self.clock()
        n, _ = self._state.get(key, (0, 0.0))
        self._state[key] = (n + 1, now)
        if per_account:
            an, since = self._accounts.get(name, (0, now))
            if now - since > self.account_window_s:
                an, since = 0, now
            self._accounts[name] = (an + 1, since)
        if len(self._state) > self.MAX_ENTRIES or len(self._accounts) > self.MAX_ENTRIES:
            self._prune()

    def _prune(self) -> None:
        """Bound the memory: forget failures older than the lock-out, then the oldest (security review, part 3)."""
        now = self.clock()
        self._state = {k: v for k, v in self._state.items() if now - v[1] <= self.lockout_s}
        if len(self._state) > self.MAX_ENTRIES:
            keep = sorted(self._state.items(), key=lambda kv: kv[1][1])[-self.MAX_ENTRIES // 2:]
            self._state = dict(keep)
        self._accounts = {k: v for k, v in self._accounts.items() if now - v[1] <= self.account_window_s}
        if len(self._accounts) > self.MAX_ENTRIES:
            # keep the names under the most pressure, so flooding with new names cannot free a guessed one
            keep = sorted(self._accounts.items(), key=lambda kv: kv[1][0])[-self.MAX_ENTRIES // 2:]
            self._accounts = dict(keep)

    def paused(self) -> List[Tuple[str, int]]:
        """The names blocked by the cap per name now, each with the whole minutes left (rounded up)."""
        now = self.clock()
        out = []
        for name, (n, since) in sorted(self._accounts.items()):
            left = self.account_window_s - (now - since)
            if n >= self.account_max and left > 0:
                out.append((name, max(1, int(-(-left // 60)))))
        return out

    def success(self, username: str, addr: str, per_account: bool = False) -> None:
        name = limiter_name(username)
        self._state.pop((name, addr), None)
        if per_account:
            self._accounts.pop(name, None)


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
        self.db.execute(
            "INSERT INTO users (username, pw_hash, role, active, created_at) VALUES (?,?,?,1,?)",
            (username, _ph.hash(password), role, now_iso()),
        )
        # read back: the database may move a new id above every id given before (migration 48)
        return User(self.db.one("SELECT id FROM users WHERE username = ?", (username,))["id"], username, role, True)

    def verify_password(self, username: str, password: str) -> bool:
        """The user's own password, checked without the login limiter (the caller keeps its own count)."""
        row = self.db.one("SELECT pw_hash, active FROM users WHERE username = ?", (username,))
        try:
            _ph.verify(row["pw_hash"] if row else _DUMMY_HASH, password)
        except (VerificationError, InvalidHashError):
            return False
        return row is not None and bool(row["active"])

    def create_first_admin(self, username: str, password: str, *, first_account: bool = False) -> User:
        """The first administrator, only while there is no active one: the check and the insert are one write
        transaction, so two attempts at the same moment (or `printfarm create-admin` beside the browser) never
        give two (security review of part 3, nit 2). With first_account (no setup code, operator 2026-12-11) only
        while the farm has no account at all, checked in the same transaction."""
        username = validate_username(username)
        validate_password(password)
        pw_hash = _ph.hash(password)  # slow: before the transaction
        with self.db.transaction(immediate=True):
            if self.db.one("SELECT COUNT(*) FROM users WHERE role = 'admin' AND active = 1")[0]:
                raise AuthError(Msg("first_admin.err.exists"))
            if first_account and self.db.one("SELECT COUNT(*) FROM users")[0]:
                raise AuthError(Msg("first_admin.err.not_first"))
            if self.db.one("SELECT 1 FROM users WHERE username = ?", (username,)):
                raise AuthError(Msg("auth.err.exists"))
            self.db.execute("INSERT INTO users (username, pw_hash, role, active, created_at) VALUES (?,?,?,1,?)",
                            (username, pw_hash, "admin", now_iso()))
            uid = self.db.one("SELECT id FROM users WHERE username = ?", (username,))["id"]
        return User(uid, username, "admin", True)

    def set_password(self, username: str, password: str) -> None:
        validate_password(password)
        cur = self.db.execute("UPDATE users SET pw_hash = ? WHERE username = ?", (_ph.hash(password), username))
        if cur.rowcount == 0:
            raise AuthError(Msg("auth.err.not_found"))
        self._reset_sessions(self.db.one("SELECT id FROM users WHERE username = ?", (username,))["id"])

    def _reset_sessions(self, user_id: int) -> None:
        """End every session of the user and note when, so a live stream whose session began before then ends
        too, also after the session ran out and its row was cleared (see ``revoked``). Kept as a setting per
        user id (RESET_KEY), which delete_user removes and the setup file leaves out.
        """
        self.db.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        self.db.execute("INSERT INTO settings (key, value, updated_at, updated_by) VALUES (?,?,?,NULL) "
                        "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
                        (f"{RESET_KEY}{user_id}", repr(self.wall()), now_iso()))

    def set_active(self, user_id: int, active: bool) -> None:
        self.db.execute("UPDATE users SET active = ? WHERE id = ?", (1 if active else 0, user_id))
        if not active:
            self._reset_sessions(user_id)

    def _guard_last_admin(self, user_id: int) -> None:
        """Refuse taking away the farm's last active administrator. Call inside a transaction."""
        row = self.db.one("SELECT role, active FROM users WHERE id = ?", (user_id,))
        if row is None:
            raise AuthError(Msg("auth.err.not_found"))
        if row["role"] == "admin" and row["active"] and self.active_admins() <= 1:
            raise AuthError(Msg("users.err.last_admin_keep"))

    def set_role(self, user_id: int, role: str) -> bool:
        """Give a user another role. Every session of that user ends, so nobody keeps rights they lost.
        Returns False when the user already has that role (nothing changes then).
        """
        if role not in ROLES:
            raise AuthError(Msg("auth.err.role"))
        with self.db.transaction():
            row = self.db.one("SELECT role FROM users WHERE id = ?", (user_id,))
            if row is None:
                raise AuthError(Msg("auth.err.not_found"))
            if row["role"] == role:
                return False
            if role != "admin":
                self._guard_last_admin(user_id)
            self.db.execute("UPDATE users SET role = ? WHERE id = ?", (role, user_id))
            self._reset_sessions(user_id)
        return True

    def delete_user(self, user_id: int) -> None:
        """Remove a user's login, sessions and slicer-link key. What they did stays in the history, which names
        them as plain text, so nothing refers to the removed row. The name can be given to a new user later.
        """
        with self.db.transaction():
            self._guard_last_admin(user_id)
            row = self.db.one("SELECT username FROM users WHERE id = ?", (user_id,))
            self.db.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
            self.db.execute("DELETE FROM host_keys WHERE username = ?", (row["username"],))
            # what is stored per user id: the personal notification target (app.domain.notify.USER_KEY)
            self.db.execute("DELETE FROM settings WHERE key IN (?, ?)",
                            (f"notify.user.{user_id}", f"{RESET_KEY}{user_id}"))
            self.db.execute("DELETE FROM users WHERE id = ?", (user_id,))

    def users(self) -> List[User]:
        return [User(r["id"], r["username"], r["role"], bool(r["active"]))
                for r in self.db.all("SELECT * FROM users ORDER BY username")]

    def created_at(self, username: str) -> Optional[str]:
        """When the user with this name was made. Records that go by name (own feedback, undo in the stock) count
        from here, so someone given a deleted user's name gets nothing of theirs.
        """
        row = self.db.one("SELECT created_at FROM users WHERE username = ?", (username,))
        return row["created_at"] if row else None

    def has_users(self) -> bool:
        return self.db.one("SELECT 1 FROM users LIMIT 1") is not None

    def active_admins(self) -> int:
        return self.db.one("SELECT COUNT(*) FROM users WHERE role = 'admin' AND active = 1")[0]

    # --- innlogging ---------------------------------------------------------
    def authenticate(self, username: str, password: str, addr: str, per_account: bool = False) -> User:
        """``per_account``: the sign-in comes from outside, so the cap per name counts and applies (M2, M2b)."""
        username = username.strip()  # once, for both the limiter and the lookup (security review, M2)
        if self.limiter.blocked(username, addr, per_account=per_account):
            raise AuthError(Msg("auth.err.locked"))
        row = self.db.one("SELECT * FROM users WHERE username = ?", (username,))
        try:
            _ph.verify(row["pw_hash"] if row else _DUMMY_HASH, password)
            ok = row is not None and bool(row["active"])
        except (VerificationError, InvalidHashError):
            ok = False
        if not ok:
            self.limiter.failure(username, addr, per_account=per_account)
            raise AuthError(Msg("auth.err.wrong"))
        self.limiter.success(username, addr, per_account=per_account)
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
        return Session(User(row["id"], row["username"], row["role"], True), row["csrf"], row["token_hash"],
                       row["expires_at"])

    def session_alive(self, token_hash: str, role: str = "viewer") -> bool:
        """Whether the session with this hash is still good and its user has the role. For the OrcaSlicer gate,
        which only ever sees the hash.
        """
        row = self.db.one(
            "SELECT s.expires_at, u.role, u.active FROM sessions s JOIN users u ON u.id = s.user_id "
            "WHERE s.token_hash = ?", (token_hash,))
        return bool(row is not None and row["expires_at"] >= self.wall() and row["active"]
                    and ROLE_RANK[row["role"]] >= ROLE_RANK[role])

    def revoked(self, s: Session) -> bool:
        """Whether a session someone still uses (an open live stream) was taken back, as opposed to only having run
        out: the user was deleted or disabled, has a lower role than when the session began, or the session was
        removed before its time (logged out, a new password, another role). A session that only ran out is not
        revoked, so a wall screen keeps its stream; it meets the login at the next page load or reconnect. An
        expired session's row is cleared at the next login, so after its time a missing row says nothing.
        """
        row = self.db.one("SELECT role, active FROM users WHERE id = ?", (s.user.id,))
        if row is None or not row["active"] or ROLE_RANK[row["role"]] < ROLE_RANK[s.user.role]:
            return True
        mark = self.db.one("SELECT value FROM settings WHERE key = ?", (f"{RESET_KEY}{s.user.id}",))
        try:
            if mark is not None and float(mark["value"]) >= s.expires_at - self.session_ttl_s:
                return True  # a new password, another role or disabling since this session began
        except ValueError:
            pass
        if self.db.one("SELECT 1 FROM sessions WHERE token_hash = ?", (s.token_hash,)) is not None:
            return False
        return self.wall() < s.expires_at

    def end_session(self, token: Optional[str]) -> None:
        if token:
            self.db.execute("DELETE FROM sessions WHERE token_hash = ?", (_hash_token(token),))

    def audit(self, actor: Optional[str], action: str, target: Optional[str] = None,
              detail: Optional[str] = None, *, device: Optional[str] = None, origin: Optional[str] = None,
              signin: Optional[Dict[str, Any]] = None) -> None:
        """Audit log. ``device`` and ``origin`` (device and network) are set by the web layer; otherwise empty.
        ``signin`` is a sign-in's ``remote``, ``net`` and ``via`` (app/domain/remote_signins.py ``columns``).
        """
        sg = signin or {}
        self.db.execute(
            "INSERT INTO audit_log (at, actor, action, target, detail, device, origin, remote, net, via) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (now_iso(), actor, action, target, detail, device, origin, sg.get("remote"), sg.get("net"), sg.get("via")),
        )


def csrf_ok(expected: str, given: Optional[str]) -> bool:
    # Compared as bytes: compare_digest refuses a str with characters outside ASCII, and a forged token must
    # give 403, not 500.
    return bool(given) and hmac.compare_digest(expected.encode("utf-8"), (given or "").encode("utf-8"))
