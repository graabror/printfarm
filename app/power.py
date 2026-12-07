"""Power relays (roadmap P4b, operator 2026-11-24): interface, Shelly adapter and simulator.

The alarm, the smoke input and "cut power on alarm" were removed 2026-11-28 (docs/features/queue-and-start.md, K7)
and are reconsidered in the roadmap. The relays can still be read and switched on and off by the
administrator.

- The first relay type is Shelly Gen2+ with local HTTP RPC (shelly-api-docs.shelly.cloud/gen2, read
  2026-11-24):
  ``Shelly.GetDeviceInfo`` (does not require login), ``Switch.GetStatus`` (``output``, ``apower``,
  ``temperature``, ``errors``) and ``Switch.Set`` (``id``, ``on``; answers only ``was_on``, so the new state
  is read
  with GetStatus afterwards). Login is HTTP Digest with SHA-256 and the user "admin".
- The relay can control one printer or a whole rack. The password is stored encrypted like the printer codes.
"""
from __future__ import annotations

import logging
from typing import Any, Callable, Dict, List, Optional

import httpx

from app.auth import now_iso
from app.i18n import Msg

log = logging.getLogger(__name__)
KINDS = ("shelly", "sim")


class RelayError(Exception):
    pass


class RelayAdapter:
    async def info(self) -> Dict[str, Any]: ...
    async def status(self, channel: int) -> Dict[str, Any]: ...
    async def set(self, channel: int, on: bool) -> Dict[str, Any]: ...


class ShellyGen2(RelayAdapter):
    def __init__(self, host: str, password: Optional[str] = None, *, timeout_s: float = 4.0,
                 transport: Optional[httpx.AsyncBaseTransport] = None) -> None:
        self.host = host
        self.auth = httpx.DigestAuth("admin", password) if password else None
        self.timeout_s = timeout_s
        self.transport = transport

    async def _rpc(self, method: str, **params: Any) -> Dict[str, Any]:
        q = {k: (str(v).lower() if isinstance(v, bool) else v) for k, v in params.items()}
        try:
            async with httpx.AsyncClient(base_url=f"http://{self.host}", auth=self.auth, timeout=self.timeout_s,
                                         transport=self.transport) as c:
                r = await c.get(f"/rpc/{method}", params=q)
        except httpx.TransportError as exc:
            raise RelayError("power.err.unreachable") from exc
        if r.status_code == 401:
            raise RelayError("power.err.auth")
        if r.status_code != 200:
            raise RelayError("power.err.http")
        try:
            data = r.json()
        except ValueError as exc:
            raise RelayError("power.err.answer") from exc
        if not isinstance(data, dict):
            raise RelayError("power.err.answer")
        return data

    async def info(self) -> Dict[str, Any]:
        d = await self._rpc("Shelly.GetDeviceInfo")
        return {"model": d.get("model"), "gen": d.get("gen"), "fw": d.get("ver"), "auth": d.get("auth_en")}

    async def status(self, channel: int) -> Dict[str, Any]:
        d = await self._rpc("Switch.GetStatus", id=channel)
        temp = d.get("temperature") if isinstance(d.get("temperature"), dict) else {}
        return {"on": d.get("output"), "watts": d.get("apower"), "temp": temp.get("tC"), "errors": d.get("errors") or []}

    async def set(self, channel: int, on: bool) -> Dict[str, Any]:
        await self._rpc("Switch.Set", id=channel, on=on)
        st = await self.status(channel)  # Switch.Set answers only was_on: read the new state
        if st.get("on") is not on:
            raise RelayError("power.err.not_confirmed")
        return st


class SimRelay(RelayAdapter):
    """Simulator: for tests and demonstration without hardware."""

    def __init__(self) -> None:
        self.on: Dict[int, bool] = {}
        self.calls: List[tuple] = []

    async def info(self) -> Dict[str, Any]:
        return {"model": "SIM", "gen": 2, "fw": "sim", "auth": False}

    async def status(self, channel: int) -> Dict[str, Any]:
        return {"on": self.on.get(channel, True), "watts": 120.0 if self.on.get(channel, True) else 0.0, "temp": 35.0,
                "errors": []}

    async def set(self, channel: int, on: bool) -> Dict[str, Any]:
        self.calls.append(("set", channel, on))
        self.on[channel] = on
        return await self.status(channel)


class PowerService:
    def __init__(self, db: Any, box: Any = None, *, eventlog: Any = None, audit: Optional[Callable[..., None]] = None,
                 rack_of: Optional[Callable[[str], Optional[str]]] = None) -> None:
        self.db = db
        self.box = box
        self.eventlog = eventlog
        self.audit = audit or (lambda *a, **k: None)
        self.rack_of = rack_of or (lambda pid: None)
        self._sims: Dict[int, SimRelay] = {}
        self.transport: Optional[httpx.AsyncBaseTransport] = None  # tester

    # --- register ---------------------------------------------------------------------------
    def list(self) -> List[Dict[str, Any]]:
        return [dict(r) for r in self.db.all("SELECT * FROM power_relays ORDER BY name")]

    def get(self, rid: int) -> Optional[Dict[str, Any]]:
        r = self.db.one("SELECT * FROM power_relays WHERE id = ?", (rid,))
        return dict(r) if r else None

    def add(self, *, name: str, kind: str, host: str, channel: int, printer_id: Optional[str], rack_id: Optional[str],
            password: Optional[str], user: str) -> int:
        if kind not in KINDS:
            raise ValueError("power.err.kind")
        if not name.strip() or (kind == "shelly" and not host.strip()):
            raise ValueError("power.err.fields")
        if not printer_id and not rack_id:
            raise ValueError("power.err.target")
        secret = self.box.seal({"password": password}) if (password and self.box is not None) else None
        cur = self.db.execute(
            "INSERT INTO power_relays (name, kind, host, channel, printer_id, rack_id, secret, cut_on_alarm, "
            "created_at) VALUES (?,?,?,?,?,?,?,0,?)",
            (name.strip()[:80], kind, host.strip()[:120], int(channel), printer_id or None, rack_id or None,
             secret, now_iso()))
        self.audit(user, "relay_added", name, kind)
        return int(cur.lastrowid)

    def delete(self, rid: int, user: str) -> None:
        self.db.execute("DELETE FROM power_relays WHERE id = ?", (rid,))
        self._sims.pop(rid, None)
        self.audit(user, "relay_deleted", str(rid), None)

    def adapter(self, relay: Dict[str, Any]) -> RelayAdapter:
        if relay["kind"] == "sim":
            return self._sims.setdefault(relay["id"], SimRelay())
        pw = None
        if relay.get("secret") and self.box is not None:
            pw = self.box.open(relay["secret"]).get("password")
        return ShellyGen2(relay["host"], pw, transport=self.transport)

    def for_printer(self, pid: str) -> List[Dict[str, Any]]:
        rack = self.rack_of(pid)
        return [r for r in self.list() if r["printer_id"] == pid or (rack and r["rack_id"] == rack)]

    # --- handlinger --------------------------------------------------------------------------
    async def switch(self, rid: int, on: bool, user: str) -> Dict[str, Any]:
        relay = self.get(rid)
        if relay is None:
            raise RelayError("power.err.unknown")
        st = await self.adapter(relay).set(int(relay["channel"]), on)
        self.audit(user, "relay_on" if on else "relay_off", relay["name"], None)
        self._log("warning" if not on else "info", relay,
                  Msg("log.ev.relay_on" if on else "log.ev.relay_off", relay=relay["name"], user=user))
        return st

    def _log(self, level: str, relay: Dict[str, Any], msg: Msg) -> None:
        if self.eventlog is not None:
            self.eventlog.add(level, "printer" if relay.get("printer_id") else "app", msg, printer_id=relay.get("printer_id"))
