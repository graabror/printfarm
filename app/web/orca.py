"""The app's side of the OrcaSlicer gate (docs/design/orca-gui.md, step B1; the gate is app/orca_gate.py).

"Open OrcaSlicer" makes a ticket for one use and sends the browser to the gate with it. The gate asks here
whether the ticket is good, and later whether the session behind it still is. The gate proves itself with a
key both sides have from ``printfarm.env`` (``PRINTFARM_ORCA_GATE_KEY``). Without the key all of this is off,
and the app only links to the address the administrator has saved.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

from app.domain.slicing import load_gui_url

OPEN_PATH = "/orca/open"
KEY_HEADER = "x-printfarm-gate-key"
MIN_KEY = 24
TICKET_TTL_S = 30.0
MAX_TICKETS = 500
ROLE = "operator"
HOST_NAME = re.compile(r"^[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?$")
HOST_V6 = re.compile(r"^\[[0-9A-Fa-f:.]{2,45}\]$")


def gate_key(env: Optional[Dict[str, str]] = None) -> str:
    key = (os.environ if env is None else env).get("PRINTFARM_ORCA_GATE_KEY", "").strip()
    return key if len(key) >= MIN_KEY else ""


def gate_port(env: Optional[Dict[str, str]] = None) -> int:
    raw = (os.environ if env is None else env).get("PRINTFARM_ORCA_GATE_PORT", "").strip()
    return int(raw) if raw.isdigit() and 0 < int(raw) < 65536 else 8443


def gate_on() -> bool:
    return bool(gate_key())


def open_link(db: Any) -> str:
    """Where "Open OrcaSlicer" goes: through the gate when it is set up, otherwise the saved address (or "")."""
    return OPEN_PATH if gate_on() else load_gui_url(db)


def host_name(host_header: str) -> str:
    """The host without the port, as it can stand in an address ("[::1]" keeps its brackets)."""
    h = (host_header or "").strip()
    if h.startswith("["):
        h = h[:h.find("]") + 1] if "]" in h else ""
        return h if HOST_V6.match(h) else ""
    h = h.split(":", 1)[0]
    return h if HOST_NAME.match(h) else ""  # goes into an address: nothing but a plain name or number


class Tickets:
    """Tickets live in memory, for one use and a short time. Only their hash is kept."""

    def __init__(self, clock: Callable[[], float] = time.monotonic, ttl_s: float = TICKET_TTL_S) -> None:
        self.clock = clock
        self.ttl_s = ttl_s
        self._items: Dict[str, Tuple[float, str, str]] = {}

    @staticmethod
    def _h(ticket: str) -> str:
        return hashlib.sha256(ticket.encode("utf-8")).hexdigest()

    def issue(self, ref: str, user: str) -> str:
        now = self.clock()
        for k in [k for k, v in self._items.items() if v[0] <= now]:
            del self._items[k]
        while len(self._items) >= MAX_TICKETS:  # the oldest go first
            del self._items[min(self._items, key=lambda k: self._items[k][0])]
        ticket = secrets.token_urlsafe(32)
        self._items[self._h(ticket)] = (now + self.ttl_s, ref, user)
        return ticket

    def redeem(self, ticket: str) -> Optional[Tuple[str, str]]:
        item = self._items.pop(self._h(ticket), None) if ticket and len(ticket) <= 128 else None
        if item is None or item[0] <= self.clock():
            return None
        return item[1], item[2]


def register(app: FastAPI, *, auth: Any, access: Any, require: Callable[..., Any],
             audit: Callable[..., None], clock: Callable[[], float] = time.monotonic) -> Tickets:
    tickets = Tickets(clock)

    def from_gate(request: Request) -> bool:
        key = gate_key()
        given = request.headers.get(KEY_HEADER, "")
        return bool(key) and hmac.compare_digest(key.encode("utf-8"), given.encode("utf-8"))

    @app.get(OPEN_PATH)
    async def orca_open(request: Request) -> Response:
        s = require(request, ROLE)
        if not gate_on():
            return Response(status_code=404)
        host = host_name(request.headers.get("host", ""))
        if not host:
            return Response(status_code=400)
        ident = request.state.ident
        # A named session is followed by its hash, so that logging out closes OrcaSlicer too. A device without
        # login (login off, or the local network with login "remote") has nothing to follow.
        ref = f"a:{ident.device}" if ident.anonymous else f"s:{s.token_hash}"
        ticket = tickets.issue(ref, s.user.username)
        audit(request, s, "orca.open")
        r = RedirectResponse(f"https://{host}:{gate_port()}/__printfarm/enter?ticket={ticket}", status_code=303)
        r.headers["Cache-Control"] = "no-store"
        return r

    @app.post("/internal/orca-gate/redeem")
    async def orca_gate_redeem(request: Request) -> Response:
        if not from_gate(request):
            return Response(status_code=404)
        try:
            body = await request.json()
            ticket = str(body.get("ticket", "")) if isinstance(body, dict) else ""
        except ValueError:
            ticket = ""
        got = tickets.redeem(ticket)
        if got is None:
            return JSONResponse({"ok": False})
        ref, user = got
        if ref.startswith("s:") and not auth.session_alive(ref[2:], ROLE):
            return JSONResponse({"ok": False})
        return JSONResponse({"ok": True, "ref": ref, "user": user})

    @app.post("/internal/orca-gate/check")
    async def orca_gate_check(request: Request) -> Response:
        if not from_gate(request):
            return Response(status_code=404)
        try:
            body = await request.json()
            refs: List[Any] = list(body.get("refs", []))[:1000] if isinstance(body, dict) else []
        except (ValueError, TypeError):
            refs = []
        alive = [r for r in refs if isinstance(r, str) and r.startswith("s:") and auth.session_alive(r[2:], ROLE)]
        return JSONResponse({"alive": alive})

    return tickets
