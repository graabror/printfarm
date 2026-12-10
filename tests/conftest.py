from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone
from typing import Callable, List, Tuple

import pytest

from app.adapters.base import PrinterConfig
from app.adapters.registry import AdapterFactory
from app.domain.manager import Backoff, StatusManager


@pytest.fixture
def anyio_backend():
    return "asyncio"


class FakeClock:
    """Monotonic clock + wall clock controlled by the tests."""

    def __init__(self) -> None:
        self.t = 1000.0
        self.base = datetime(2026, 1, 1, tzinfo=timezone.utc)

    def __call__(self) -> float:
        return self.t

    def wall(self) -> datetime:
        return self.base + timedelta(seconds=self.t)

    def advance(self, s: float) -> None:
        self.t += s


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


P1S = PrinterConfig(id="p1s", name="P1S", vendor="bambu", model="P1S", transport="sim", stale_after_s=30)
CORE = PrinterConfig(id="core", name="CORE One", vendor="prusa", model="CORE One", transport="sim", stale_after_s=10)

FAST = Backoff(initial_s=0.01, max_s=0.05, auth_s=0.05)


def make_manager(clock: FakeClock, printers: List[PrinterConfig] = None) -> Tuple[StatusManager, AdapterFactory]:
    factory = AdapterFactory()
    m = StatusManager(
        printers or [P1S, CORE], factory, clock=clock, wall=clock.wall, backoff=FAST, watchdog_interval_s=0.01
    )
    return m, factory


async def wait_until(pred: Callable[[], bool], timeout: float = 2.0, msg: str = "") -> None:
    loop = asyncio.get_event_loop()
    end = loop.time() + timeout
    while not pred():
        if loop.time() > end:
            raise AssertionError(f"Tidsavbrudd: {msg}")
        await asyncio.sleep(0.005)


# --- M2: database, hemmeligheter, innlogging --------------------------------
import re as _re

from cryptography.fernet import Fernet

from app.auth import AuthService
from app.db import Database
from app.printers import PrinterRepo
from app.secretbox import SecretBox

ADMIN_PW = "admin-passord-123"
VIEWER_PW = "viewer-passord-123"


class Services:
    def __init__(self, path: str = ":memory:") -> None:
        self.db = Database(path)
        self.box = SecretBox(Fernet.generate_key())
        self.repo = PrinterRepo(self.db, self.box)
        self.auth = AuthService(self.db)
        self.auth.create_user("admin", ADMIN_PW, "admin")
        self.auth.create_user("leser", VIEWER_PW, "viewer")


@pytest.fixture
def services() -> Services:
    return Services()


def login(client, username: str = "admin", password: str = ADMIN_PW):
    page = client.get("/login")
    token = _re.search(r'name="csrf" value="([^"]+)"', page.text).group(1)
    return client.post("/login", data={"username": username, "password": password, "csrf": token},
                       follow_redirects=False)


def csrf_of(html: str) -> str:
    return _re.search(r'name="csrf" value="([^"]+)"', html).group(1)


# --- milestone A: messages are translatable keys -----------------------------------
import contextlib as _contextlib

from app.i18n import Msg as _Msg


def keys_of(obj):
    """Message keys in an exception, a message, a stored message or a list of them."""
    if obj is None:
        return []
    if isinstance(obj, (list, tuple)):
        return [k for x in obj for k in keys_of(x)]
    if isinstance(obj, BaseException):
        if getattr(obj, "messages", None):
            return keys_of(obj.messages)
        if getattr(obj, "msg", None) is not None:
            return keys_of(obj.msg)
        return keys_of(obj.args[0]) if obj.args else []
    if isinstance(obj, _Msg):
        return [obj.key]
    if isinstance(obj, str):
        parsed = _Msg.parse(obj)
        return [parsed.key] if isinstance(parsed, _Msg) else []
    return []


@_contextlib.contextmanager
def raises_key(exc_type, key):
    with pytest.raises(exc_type) as ei:
        yield ei
    assert key in keys_of(ei.value), (keys_of(ei.value), key)


def features_on(db, *names: str) -> None:
    """Switch features on, as an administrator would under Settings › Features. A new installation (every test
    database) has most of them off since 1.0.16 (app/features.py)."""
    from app.features import Features
    f = Features(db)
    for name in names:
        f.set(name, True, "admin")
