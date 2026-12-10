"""Status manager: one supervised task per printer, a shared view and events.

Errors at one printer never affect the others: each adapter runs in its own task, all exceptions are caught
and translated into connection status, and reconnection happens with backoff. Printers can be added, changed
and removed while the app is running.
"""
from __future__ import annotations

import asyncio
import random
import dataclasses
import logging
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Set

from app.adapters.base import (
    AuthenticationError,
    CertificateMismatch,
    PrinterAdapter,
    PrinterConfig,
    PrinterUnreachable,
    ProtocolError,
)
from app.domain.status import Connection, Freshness, PrinterSnapshot, StatusDelta, STATUS_FIELDS

log = logging.getLogger("printfarm.manager")

# Connection details are translation keys (see app/web/i18n). The view translates them.
DETAIL_AUTH = "conn.detail.auth"
DETAIL_CERT = "conn.detail.cert"
DETAIL_NO_STATUS = "conn.detail.no_status"
DETAIL_NO_STATUS_SERIAL = "conn.detail.no_status_serial"  # Bambu: the serial number is part of the address
DETAIL_UNREACHABLE = "conn.detail.unreachable"
DETAIL_PROTOCOL = "conn.detail.protocol"
DETAIL_CLOSED = "conn.detail.closed"
DETAIL_INTERNAL = "conn.detail.internal"


class LatestSubscription:
    """A subscription that remembers only the latest message per printer (merges updates).

    Used by the SSE stream: a slow browser cannot fill up a queue, and 700 printers that update several times
    a second become at most one message per printer per take.
    """

    def __init__(self) -> None:
        self.pending: Dict[str, Dict[str, Any]] = {}
        self.event = asyncio.Event()

    def push(self, payload: Dict[str, Any]) -> None:
        self.pending[payload["id"]] = payload
        self.event.set()

    def take(self) -> List[Dict[str, Any]]:
        items = list(self.pending.values())
        self.pending.clear()
        self.event.clear()
        return items


@dataclass(frozen=True)
class Backoff:
    initial_s: float = 1.0
    max_s: float = 30.0
    auth_s: float = 60.0  # rejected login / changed certificate are retried less often
    jitter: bool = True  # random jitter (off in tests that measure times)

    def delay(self, attempt: int, auth_failed: bool) -> float:
        if auth_failed:
            return self.auth_s
        # Random jitter (0.5–1.5 ×), so 700 printers that lost contact at the same time do not reconnect in
        # step with 700 TLS handshakes at once (review 2026-11-25, finding 60).
        base = min(self.initial_s * (2 ** max(attempt - 1, 0)), self.max_s)
        return base * random.uniform(0.5, 1.5) if self.jitter else base


class _Sink:
    def __init__(self, manager: "StatusManager", printer_id: str, snap: PrinterSnapshot) -> None:
        self._m = manager
        self._id = printer_id
        self._snap = snap
        self.got_session = False

    def _current(self) -> bool:
        # An old adapter task (from before a change/removal) must not write into the new state.
        return self._m._snapshots.get(self._id) is self._snap

    def session_started(self) -> None:
        if not self._current():
            return
        self.got_session = True
        self._snap.start_session(self._m.clock(), self._m.wall())
        self._m._save_seen(self._id, self._snap, force=True)
        self._m._publish(self._id)

    def update(self, delta: StatusDelta) -> None:
        if not self._current():
            return
        self._snap.apply(delta, self._m.clock(), self._m.wall())
        for fn in self._m._listeners:
            try:
                fn(self._id, self._snap)
            except Exception:
                log.warning("Listener failed for %s", self._id)
        fw = delta.values.get("firmware")
        if fw and self._m.on_firmware is not None and self._m._firmware_due(self._id, str(fw)):
            try:
                self._m.on_firmware(self._id, str(fw))
            except Exception:
                log.warning("Could not store the firmware for %s", self._id)
        self._m._save_seen(self._id, self._snap)
        self._m._publish(self._id)

    def alive(self) -> None:
        if not self._current():
            return
        self._snap.touch(self._m.clock(), self._m.wall())
        self._m._save_seen(self._id, self._snap)
        if self._m._changed(self._id):
            self._m._publish(self._id)


class StatusManager:
    def __init__(
        self,
        printers: List[PrinterConfig],
        adapter_factory: Callable[[PrinterConfig], PrinterAdapter],
        *,
        clock: Callable[[], float] = time.monotonic,
        wall: Callable[[], datetime] = lambda: datetime.now(timezone.utc),
        backoff: Backoff = Backoff(),
        watchdog_interval_s: float = 1.0,
        on_firmware: Optional[Callable[[str, str], None]] = None,
        on_seen: Optional[Callable[[str, datetime], None]] = None,
        seen_every_s: float = 300.0,
    ) -> None:
        ids = [p.id for p in printers]
        if len(set(ids)) != len(ids):
            raise ValueError("Printer ids must be unique")
        self.factory = adapter_factory
        self.clock = clock
        self.wall = wall
        self.backoff = backoff
        self.watchdog_interval_s = watchdog_interval_s
        self.on_firmware = on_firmware
        # The last contact is stored when a connection starts or ends, and at most every ``seen_every_s`` while
        # it lasts (after a power cut the stored time can be that much too old).
        self.on_seen = on_seen
        self.seen_every_s = seen_every_s
        self._seen_saved: Dict[str, float] = {}
        self.configs: Dict[str, PrinterConfig] = {}
        self.adapters: Dict[str, PrinterAdapter] = {}
        self._snapshots: Dict[str, PrinterSnapshot] = {}
        self._tasks: Dict[str, "asyncio.Task[None]"] = {}
        self._last_freshness: Dict[str, Freshness] = {}
        self._subscribers: Set["asyncio.Queue[Dict[str, Any]]"] = set()
        self._latest: Set[LatestSubscription] = set()
        self._listeners: List[Callable[[str, PrinterSnapshot], None]] = []
        self._watchdog_task: Optional["asyncio.Task[None]"] = None
        self._running = False
        # Watchdog (step 5b): the latest round of the supervision loop, monotonic and as wall-clock time.
        self.beat_mono: Optional[float] = None
        self.beat_wall: Optional[float] = None
        # Goes up whenever a printer is added, removed or moved: what is built from the configs (the model labels,
        # the order of the views) is kept until it changes (performance review 2026-12-09, H1 and N1).
        self.config_version = 0
        self._fw_saved: Dict[str, tuple] = {}  # printer → (firmware, monotonic time it was stored)
        self._order: Optional[tuple] = None  # (config_version, printer ids by name)
        for p in printers:
            self._register(p)

    def _register(self, cfg: PrinterConfig) -> None:
        self.config_version += 1
        self.configs[cfg.id] = cfg
        self.adapters[cfg.id] = self.factory(cfg)
        self._snapshots[cfg.id] = PrinterSnapshot(cfg.id)

    def seed_seen(self, seen: Dict[str, datetime]) -> None:
        """The stored last contact per printer, read at startup (only for display)."""
        for pid, at in seen.items():
            snap = self._snapshots.get(pid)
            if snap is not None:
                snap.seen_before = at

    def _firmware_due(self, pid: str, fw: str) -> bool:
        """Store the firmware when it is new for the printer, else at most every ``seen_every_s`` (its "last seen").
        A Bambu printer sends it with every status message, which was a read and a write each time (performance
        review 2026-12-09, N5)."""
        now = self.clock()
        last = self._fw_saved.get(pid)
        if last is not None and last[0] == fw and now - last[1] < self.seen_every_s:
            return False
        self._fw_saved[pid] = (fw, now)
        return True

    def _save_seen(self, pid: str, snap: PrinterSnapshot, force: bool = False) -> None:
        if self.on_seen is None or snap.last_contact_wall is None or snap.last_contact_mono is None:
            return
        saved = self._seen_saved.get(pid)
        if saved is not None and (saved >= snap.last_contact_mono
                                  or (not force and snap.last_contact_mono - saved < self.seen_every_s)):
            return
        self._seen_saved[pid] = snap.last_contact_mono
        try:
            self.on_seen(pid, snap.last_contact_wall)
        except Exception:
            log.warning("Could not store the last contact for %s", pid)

    # --- livssyklus ---------------------------------------------------------
    async def start(self) -> None:
        self._running = True
        for pid in self.configs:
            self._spawn(pid)
        self._watchdog_task = asyncio.ensure_future(self._watchdog())

    async def stop(self) -> None:
        self._running = False
        for pid, snap in self._snapshots.items():
            self._save_seen(pid, snap, force=True)
        await asyncio.gather(*(self._stop_task(t, self.adapters.get(pid)) for pid, t in self._tasks.items()),
                             *([self._stop_task(self._watchdog_task)] if self._watchdog_task else []))
        self._tasks = {}
        self._watchdog_task = None
        for a in self.adapters.values():
            await self._close(a)

    def _spawn(self, pid: str) -> None:
        self._tasks[pid] = asyncio.ensure_future(self._supervise(pid, self.adapters[pid], self._snapshots[pid]))

    @classmethod
    async def _stop_task(cls, task: "asyncio.Future[None]", adapter: Optional[PrinterAdapter] = None) -> None:
        """Cancel a task and wait until it is done.

        In Python before 3.12, ``asyncio.wait_for`` can swallow a cancellation when the read completes at the
        same moment. Then the adapter keeps reading on a fresh connection. If the task is not done after one
        second, the connection is closed (the read fails) and the task is cancelled again.
        """
        while not task.done():
            task.cancel()
            await asyncio.wait([task], timeout=1.0)
            if not task.done() and adapter is not None:
                await cls._close(adapter)
        if not task.cancelled():
            task.exception()  # retrieve it, so asyncio does not log "never retrieved"

    @staticmethod
    async def _close(adapter: PrinterAdapter) -> None:
        try:
            await adapter.close()
        except Exception:
            log.warning("Closing the adapter failed")

    async def _cancel(self, pid: str) -> None:
        task = self._tasks.pop(pid, None)
        adapter = self.adapters.get(pid)
        if task:
            await self._stop_task(task, adapter)
        if adapter:
            await self._close(adapter)

    async def upsert(self, cfg: PrinterConfig) -> None:
        """Add or replace a printer (new adapter, new connection, blank fields)."""
        await self._cancel(cfg.id)
        self._register(cfg)
        if self._running:
            self._spawn(cfg.id)
        self._publish(cfg.id)

    def update_placement(self, pid: str, rack_id: Optional[str], position: Optional[int],
                         short_name: Optional[str], level: Optional[int] = None) -> None:
        """Move the printer in the view without touching the connection."""
        cfg = self.configs.get(pid)
        if cfg is None:
            return
        self.configs[pid] = dataclasses.replace(cfg, rack_id=rack_id, position=position, short_name=short_name,
                                                level=level)
        self.config_version += 1
        self._publish(pid)

    def update_placements(self, mapping: Dict[str, tuple]) -> None:
        """Set the placement of many printers at once (without one message per printer). Call ``poke()``
        afterwards.
        """
        for pid, (rack_id, position, short_name, *rest) in mapping.items():
            cfg = self.configs.get(pid)
            if cfg is not None:
                self.configs[pid] = dataclasses.replace(cfg, rack_id=rack_id, position=position, short_name=short_name,
                                                        level=rest[0] if rest else None)
        self.config_version += 1

    def refresh(self, pid: str) -> None:
        """Publish the printer's view again (for example after "Plate cleared")."""
        self._publish(pid)

    async def remove(self, pid: str) -> None:
        await self._cancel(pid)
        for d in (self.configs, self.adapters, self._snapshots, self._last_freshness):
            d.pop(pid, None)  # type: ignore[attr-defined]
        self.config_version += 1
        self._broadcast({"id": pid, "removed": True})

    def sink_for(self, printer_id: str) -> _Sink:
        return _Sink(self, printer_id, self._snapshots[printer_id])

    async def _supervise(self, pid: str, adapter: PrinterAdapter, snap: PrinterSnapshot) -> None:
        attempt = 0
        while self._running:
            snap.set_connection(Connection.CONNECTING, snap.connection_detail)
            self._publish(pid)
            sink = _Sink(self, pid, snap)
            conn, detail = Connection.DISCONNECTED, DETAIL_CLOSED
            try:
                await adapter.run(sink)
            except asyncio.CancelledError:
                raise
            except AuthenticationError:
                conn, detail = Connection.AUTH_FAILED, DETAIL_AUTH
                log.warning("Printer %s: login rejected", pid)
            except CertificateMismatch:
                conn, detail = Connection.CERT_MISMATCH, DETAIL_CERT
                log.warning("Printer %s: certificate changed", pid)
            except ProtocolError as exc:
                conn, detail = Connection.DISCONNECTED, DETAIL_PROTOCOL
                log.warning("Printer %s: protocol error (%s)", pid, exc)
            except (PrinterUnreachable, OSError, asyncio.TimeoutError) as exc:
                conn, detail = Connection.DISCONNECTED, DETAIL_UNREACHABLE
                log.info("Printer %s: no contact (%s)", pid, type(exc).__name__)
            except Exception as exc:
                conn, detail = Connection.DISCONNECTED, DETAIL_INTERNAL
                # Only the type in the log; messages can contain the host/secrets.
                log.error("Printer %s: unexpected adapter error %s", pid, type(exc).__name__)
            if self._snapshots.get(pid) is not snap:
                return
            self._save_seen(pid, snap, force=True)
            snap.set_connection(conn, detail)
            self._publish(pid)
            attempt = 1 if sink.got_session else attempt + 1
            slow = conn in (Connection.AUTH_FAILED, Connection.CERT_MISMATCH)
            await asyncio.sleep(self.backoff.delay(attempt, slow))

    async def _watchdog(self) -> None:
        """Publishes when a printer goes from fresh to stale without new messages."""
        while self._running:
            self.check_freshness()
            self.beat_mono, self.beat_wall = self.clock(), self.wall().timestamp()
            await asyncio.sleep(self.watchdog_interval_s)

    def health(self, stall_after_s: float = 30.0) -> Dict[str, Any]:
        """Is the supervision alive? ``ok`` is false when the loop has stood still for ``stall_after_s`` (or
        never ran after the start). ``since`` is the wall-clock time of the latest round (Unix seconds), or
        None.
        """
        if not self._running:
            return {"ok": True, "since": self.beat_wall}
        if self.beat_mono is None:
            return {"ok": True, "since": None}  # the first round has not run yet
        stalled = self.clock() - self.beat_mono > max(stall_after_s, 3 * self.watchdog_interval_s)
        if not stalled and self._watchdog_task is not None and self._watchdog_task.done():
            stalled = True  # the task is dead, even if the latest round is fresh
        return {"ok": not stalled, "since": self.beat_wall}

    def check_freshness(self) -> None:
        for pid in list(self.configs):
            if self._changed(pid):
                self._publish(pid)

    # --- view and events ----------------------------------------------
    def _freshness(self, pid: str) -> Freshness:
        return self._snapshots[pid].freshness(self.clock(), self.configs[pid].stale_after_s)

    def _mark(self, pid: str) -> tuple:
        return (self._freshness(pid), self._snapshots[pid].no_status(self.clock()))

    def _changed(self, pid: str) -> bool:
        """Has what is shown changed with time alone (out of date, or connected and silent for too long)?"""
        return self._last_freshness.get(pid) != self._mark(pid)

    def snapshot(self, pid: str) -> PrinterSnapshot:
        return self._snapshots[pid]

    def freshness(self, pid: str) -> Freshness:
        return self._freshness(pid)

    def view(self, pid: str) -> Dict[str, Any]:
        cfg = self.configs[pid]
        snap = self._snapshots[pid]
        now = self.clock()
        age = None if snap.last_contact_mono is None else max(0.0, now - snap.last_contact_mono)
        silent = snap.no_status(now)
        return {
            "id": cfg.id,
            "name": cfg.name,
            "vendor": cfg.vendor,
            "model": cfg.model,
            "simulated": cfg.transport == "sim",
            "rack_id": cfg.rack_id,
            "position": cfg.position,
            "level": cfg.level,
            "short_name": cfg.short_name,
            "read_only": cfg.read_only,
            "connection": snap.connection.value,
            "connection_detail": ((DETAIL_NO_STATUS_SERIAL if cfg.vendor == "bambu" else DETAIL_NO_STATUS) if silent
                                  else snap.connection_detail),
            "no_status": silent,
            "freshness": snap.freshness(now, cfg.stale_after_s).value,
            "stale_after_s": cfg.stale_after_s,
            "last_contact_age_s": age,
            "last_contact_wall": snap.last_contact_wall.isoformat() if snap.last_contact_wall else None,
            # The last contact, in this run or stored from before (Unix seconds), for "Last contact" on the tile.
            "last_seen_ts": (snap.last_contact_wall or snap.seen_before).timestamp()
            if (snap.last_contact_wall or snap.seen_before) else None,
            "session": snap.session,
            "fields": {k: snap.get(k).to_dict() for k in STATUS_FIELDS},
        }

    def order(self) -> List[str]:
        """The printer ids by name, as the views come. Sorted again only when a printer is added, removed or moved."""
        if self._order is None or self._order[0] != self.config_version or len(self._order[1]) != len(self.configs):
            self._order = (self.config_version, tuple(sorted(self.configs, key=lambda p: self.configs[p].name.lower())))
        return list(self._order[1])

    def views(self) -> List[Dict[str, Any]]:
        return [self.view(pid) for pid in self.order()]

    BRIEF_FIELDS = ("state", "errors", "job_name", "progress_pct")  # progress_pct: the result strip (B1)

    def briefs(self) -> List[Dict[str, Any]]:
        """A short view of every printer for what checks it every few seconds (the event log, the statistics): id,
        name, model, connection and the fields in ``BRIEF_FIELDS``, in the views' shape. A full view turns some 30
        fields of each printer into dicts; at 1000 printers every 2 s that was 1.5–2.5 % of the CPU for nothing
        (improvement 5, 2026-12-09)."""
        out = []
        for pid in self.order():
            cfg, snap = self.configs[pid], self._snapshots[pid]
            out.append({"id": cfg.id, "name": cfg.name, "model": cfg.model, "connection": snap.connection.value,
                        "fields": {k: snap.get(k).to_dict() for k in self.BRIEF_FIELDS}})
        return out

    def subscribe(self, maxsize: int = 256) -> "asyncio.Queue[Dict[str, Any]]":
        q: "asyncio.Queue[Dict[str, Any]]" = asyncio.Queue(maxsize=maxsize)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: "asyncio.Queue[Dict[str, Any]]") -> None:
        self._subscribers.discard(q)

    def is_subscribed(self, q: "asyncio.Queue[Dict[str, Any]]") -> bool:
        return q in self._subscribers

    def _publish(self, pid: str) -> None:
        if pid not in self._snapshots:
            return
        self._last_freshness[pid] = self._mark(pid)
        # The latest-subscriptions (the tile hub) need only the id: the hub reads the view when it builds the tile.
        # A full view is built only for a queue subscriber (improvement 6, 2026-12-09).
        for sub in self._latest:
            sub.push({"id": pid})
        if self._subscribers:
            self._send(self.view(pid))

    def add_listener(self, fn: Callable[[str, PrinterSnapshot], None]) -> None:
        """Called after each status update (before publishing). An error in a listener does not stop the stream.
        """
        self._listeners.append(fn)

    def republish(self, pid: str) -> None:
        """Send the printer's view again (something outside the status has changed, for example the file image
        has been fetched).
        """
        self._publish(pid)

    def poke(self) -> None:
        """Ask all streams to build the full picture again (racks, texts or placement have changed)."""
        for sub in self._latest:
            sub.push({"id": "__layout__", "layout": True})

    def subscribe_latest(self) -> LatestSubscription:
        sub = LatestSubscription()
        self._latest.add(sub)
        return sub

    def unsubscribe_latest(self, sub: LatestSubscription) -> None:
        self._latest.discard(sub)

    def _broadcast(self, payload: Dict[str, Any]) -> None:
        for sub in self._latest:
            sub.push(payload)
        self._send(payload)

    def _send(self, payload: Dict[str, Any]) -> None:
        for q in list(self._subscribers):
            try:
                q.put_nowait(payload)
            except asyncio.QueueFull:
                # Slow client: disconnected. EventSource reconnects and gets the full picture.
                self._subscribers.discard(q)
