"""Local outgoing notifications (step 5b): one shared webhook (administrator) and one per user, only within the
network.

Formats:
- ``json``: generic JSON that Home Assistant (webhook) and Gotify (``/message``) accept directly.
- ``ntfy``: ntfy's JSON publishing (``POST /`` with ``topic``), so non-ASCII letters arrive safely.

The events are found by comparing the wall tiles before and after a change, the same way as the browser
notifications on the wall. The address must point within the network (localhost, a private IP, or a local name
such as ``.lan``/``.local``), and names are looked up before sending, so a local name that points out is
stopped. Redirects are not followed. The address and the key are encrypted in the database and never written
to the log.
"""
from __future__ import annotations

import asyncio
import base64
import ipaddress
import json
import logging
import socket
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Awaitable, Callable, Dict, List, Optional, Tuple
from urllib.parse import urlsplit, urlunsplit

import httpx

from app.i18n import DEFAULT_LANG, Msg, Translator

log = logging.getLogger("printfarm.notify")

EVENTS = ("attention", "failed", "done", "offline", "hold", "maintenance")
DEFAULT_EVENTS = ("attention", "failed")
FORMATS = ("json", "ntfy")
SHARED = "shared"
SHARED_KEY = "notify.shared"
USER_KEY = "notify.user."
LOCAL_SUFFIXES = (".local", ".lan", ".home.arpa", ".internal", ".home", ".localdomain")
HIGH: Tuple[str, ...] = ()  # the safety alarm was removed 2026-11-28 (K7)
MEDIUM = ("failed", "attention", "offline", "hold")
SUMMARIZE_OVER = 5  # several equal events in the same round become one summary message (for example a power cut in the hall)
REPEAT_S = 60.0  # the same event for the same printer is not sent again within one minute (flapping)


@dataclass
class Target:
    url: str = ""
    fmt: str = "json"
    token: str = ""
    events: Tuple[str, ...] = DEFAULT_EVENTS
    lang: str = DEFAULT_LANG
    enabled: bool = True

    @property
    def active(self) -> bool:
        return self.enabled and bool(self.url)


@dataclass
class Event:
    kind: str
    pid: str
    name: str
    model: str
    rack: Optional[str]
    texts: Dict[str, str] = field(default_factory=dict)  # body text per language
    on: Optional[bool] = None  # maintenance on/off


def _host_ok(host: str) -> bool:
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        h = host.lower().rstrip(".")
        return h == "localhost" or "." not in h or h.endswith(LOCAL_SUFFIXES)
    return _ip_ok(ip)


def _ip_ok(ip: Any) -> bool:
    if getattr(ip, "ipv4_mapped", None):
        ip = ip.ipv4_mapped
    return (ip.is_private or ip.is_loopback or ip.is_link_local) and not ip.is_multicast and not ip.is_unspecified


def check_url(url: str, fmt: str = "json") -> Optional[Msg]:
    """An error message if the address cannot be used, otherwise None. Only http/https within the network."""
    url = (url or "").strip()
    if not url:
        return Msg("notify.err.empty")
    try:
        u = urlsplit(url)
        host = u.hostname or ""
        u.port  # noqa: B018 – raises on an invalid port
    except ValueError:
        return Msg("notify.err.url")
    if u.scheme not in ("http", "https") or not host:
        return Msg("notify.err.url")
    if u.username or u.password:
        return Msg("notify.err.userinfo")
    if not _host_ok(host):
        return Msg("notify.err.not_lan", host=host)
    if fmt == "ntfy" and not u.path.strip("/"):
        return Msg("notify.err.ntfy_topic")
    return None


async def _resolves_local(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True  # allerede sjekket
    except ValueError:
        pass
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    return bool(infos) and all(_ip_ok(ipaddress.ip_address(i[4][0].split("%")[0])) for i in infos)


class Notifier:
    def __init__(self, db: Any, tr: Translator, box: Any = None, *, timeout_s: float = 5.0,
                 transport: Optional[httpx.AsyncBaseTransport] = None,
                 resolve: Optional[Callable[[str], Awaitable[bool]]] = None,
                 clock: Callable[[], float] = time.monotonic, coalesce_s: float = 2.0) -> None:
        self.db = db
        self.tr = tr
        self.box = box
        self.timeout_s = timeout_s
        self.transport = transport
        self.resolve = resolve or _resolves_local
        self.clock = clock
        self.coalesce_s = coalesce_s
        self.last: Dict[str, Dict[str, Any]] = {}  # the latest send per receiver: ok, text (Msg), time
        self._prev: Dict[str, Dict[str, Any]] = {}
        self._sent: Dict[Tuple[str, str, str], float] = {}
        self._locks: Dict[str, asyncio.Lock] = {}
        self._tasks: set = set()

    # --- lagring -------------------------------------------------------------------------------
    def _key(self, who: str) -> str:
        return SHARED_KEY if who == SHARED else USER_KEY + who

    def load(self, who: str) -> Target:
        row = self.db.one("SELECT value FROM settings WHERE key = ?", (self._key(who),))
        if not row:
            return Target()
        try:
            d = json.loads(row["value"])
            secret = {"url": d.get("url", ""), "token": d.get("token", "")}
            if d.get("sealed") and self.box is not None:
                secret = self.box.open(base64.b64decode(d["sealed"]))
            events = tuple(e for e in d.get("events", DEFAULT_EVENTS) if e in EVENTS)
            return Target(url=secret.get("url", ""), token=secret.get("token", ""),
                          fmt=d.get("fmt") if d.get("fmt") in FORMATS else "json", events=events,
                          lang=d.get("lang") or DEFAULT_LANG, enabled=bool(d.get("enabled", True)))
        except Exception:  # noqa: BLE001 – a broken setting: show an empty form, do not crash the page
            log.warning("Could not read the notification setting %s", "shared" if who == SHARED else "user")
            return Target()

    def save(self, who: str, t: Target, by: str) -> None:
        d: Dict[str, Any] = {"fmt": t.fmt, "events": list(t.events), "lang": t.lang, "enabled": t.enabled}
        if self.box is not None:
            d["sealed"] = base64.b64encode(self.box.seal({"url": t.url, "token": t.token})).decode("ascii")
        else:
            d.update(url=t.url, token=t.token)
        now = datetime.now(timezone.utc).isoformat(timespec="seconds")
        self.db.execute("INSERT INTO settings (key, value, updated_at, updated_by) VALUES (?,?,?,?) "
                        "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at, "
                        "updated_by = excluded.updated_by", (self._key(who), json.dumps(d), now, by))

    def delete(self, who: str) -> None:
        self.db.execute("DELETE FROM settings WHERE key = ?", (self._key(who),))
        self.last.pop(who, None)

    def targets(self) -> List[Tuple[str, Target]]:
        """Active receivers: the shared one and the active users' own."""
        out: List[Tuple[str, Target]] = []
        shared = self.load(SHARED)
        if shared.active:
            out.append((SHARED, shared))
        rows = self.db.all("SELECT s.key FROM settings s JOIN users u ON u.id = CAST(substr(s.key, ?) AS INTEGER) "
                           "WHERE s.key LIKE 'notify.user.%' AND u.active = 1", (len(USER_KEY) + 1,))
        for r in rows:
            who = r["key"][len(USER_KEY):]
            t = self.load(who)
            if t.active:
                out.append((who, t))
        return out

    # --- events from the wall tiles ---------------------------------------------------------------
    @staticmethod
    def _state(tile: Dict[str, Any]) -> Dict[str, Any]:
        return {"cls": tile.get("cls"), "code": tile.get("state_code"), "attention": bool(tile.get("attention")),
                "maint": bool(tile.get("maintenance")),
                "hold": bool(tile.get("hold_queue"))}

    def detect(self, tiles: Dict[str, Dict[str, Dict[str, Any]]]) -> List[Event]:
        """``tiles``: language → printer id → tile. The first time a printer is seen, only the baseline is
        stored.
        """
        out: List[Event] = []
        if not tiles:
            return out
        langs = list(tiles)
        for pid, tile in tiles[langs[0]].items():
            after = self._state(tile)
            before = self._prev.get(pid)
            self._prev[pid] = after
            if before is None:
                continue

            def ev(kind: str, text: Callable[[Dict[str, Any]], str], on: Optional[bool] = None) -> None:
                out.append(Event(kind, pid, tile["name"], tile.get("model", ""), tile.get("rack"),
                                 {lg: text(tiles[lg].get(pid, tile)) for lg in langs}, on))

            running = before["cls"] in ("print", "pause")
            if running and after["code"] in ("FAILED", "STOPPED"):
                ev("failed", lambda t: (t.get("d") or {}).get("job") or "")
            elif running and after["code"] == "FINISHED":
                ev("done", lambda t: (t.get("d") or {}).get("job") or "")
            elif after["hold"] and not before["hold"]:
                ev("hold", lambda t: t.get("hold_text") or "")
            elif after["cls"] == "off" and before["cls"] != "off":
                ev("offline", lambda t: (t.get("d") or {}).get("connection_detail") or "")
            elif after["attention"] and not before["attention"]:
                ev("attention", lambda t: " · ".join(t.get("attention_text") or []))
            if after["maint"] != before["maint"]:
                ev("maintenance", lambda t: "", on=after["maint"])
        return out

    def forget(self, pid: str) -> None:
        self._prev.pop(pid, None)

    # --- meldinger -----------------------------------------------------------------------------
    def _title(self, e: Event, lang: str) -> str:
        if e.kind == "maintenance":
            return self.tr.t("notify.title.maintenance_on" if e.on else "notify.title.maintenance_off", lang, name=e.name)
        return self.tr.t("notify.title." + e.kind, lang, name=e.name)

    def messages(self, who: str, t: Target, events: List[Event]) -> List[Dict[str, Any]]:
        """The messages one receiver is to get: only chosen events, without repeats, and collected when there are
        many equal ones.
        """
        now = self.clock()
        mine: List[Event] = []
        for e in events:
            if e.kind not in t.events:
                continue
            k = (who, e.pid, e.kind + ("" if e.on is None else str(e.on)))
            if now - self._sent.get(k, -1e9) < REPEAT_S:
                continue
            self._sent[k] = now
            mine.append(e)
        by_kind: Dict[str, List[Event]] = {}
        for e in mine:
            by_kind.setdefault(e.kind, []).append(e)
        out = []
        for kind, evs in by_kind.items():
            if len(evs) > SUMMARIZE_OVER:
                names = ", ".join(e.name for e in evs[:10]) + (" …" if len(evs) > 10 else "")
                out.append({"event": kind, "count": len(evs), "printer": None,
                            "title": self.tr.t("notify.sum", t.lang, event=self.tr.t("notify.ev." + kind, t.lang), n=len(evs)),
                            "message": names})
                continue
            for e in evs:
                out.append({"event": kind, "count": 1, "title": self._title(e, t.lang),
                            "message": e.texts.get(t.lang) or next(iter(e.texts.values()), ""),
                            "printer": {"id": e.pid, "name": e.name, "model": e.model, "rack": e.rack}})
        return out

    def test_message(self, t: Target) -> Dict[str, Any]:
        return {"event": "test", "count": 0, "printer": None, "title": self.tr.t("notify.test_title", t.lang),
                "message": self.tr.t("notify.test_body", t.lang)}

    # --- sending -------------------------------------------------------------------------------
    @staticmethod
    def build(t: Target, m: Dict[str, Any]) -> Tuple[str, Dict[str, Any], Dict[str, str]]:
        """Address, JSON body and headers for one message."""
        kind = m["event"]
        headers = {"User-Agent": "printfarm"}
        if t.token:
            headers["Authorization"] = "Bearer " + t.token
        if t.fmt == "ntfy":
            u = urlsplit(t.url.strip())
            parts = [p for p in u.path.split("/") if p]
            base = urlunsplit((u.scheme, u.netloc, "/" + "/".join(parts[:-1]), "", ""))
            prio = 5 if kind in HIGH else 4 if kind in MEDIUM else 3
            tags = {"failed": ["x"], "done": ["white_check_mark"],
                    "offline": ["electric_plug"], "attention": ["warning"], "hold": ["pause_button"],
                    "maintenance": ["wrench"], "test": ["bell"]}.get(kind, [])
            return base, {"topic": parts[-1], "title": m["title"], "message": m["message"] or m["title"],
                          "priority": prio, "tags": tags}, headers
        body = {"app": "printfarm", "event": kind, "title": m["title"], "message": m["message"] or m["title"],
                "priority": 8 if kind in HIGH else 5, "level": "high" if kind in HIGH else "normal",
                "printer": m.get("printer"), "count": m.get("count", 1),
                "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        return t.url.strip(), body, headers

    async def send(self, who: str, t: Target, m: Dict[str, Any]) -> Tuple[bool, Msg]:
        """Send one message. Returns (ok, explanation). The address and the key never go into the log."""
        err = check_url(t.url, t.fmt)
        if err is None:
            host = urlsplit(t.url.strip()).hostname or ""
            try:
                if not await self.resolve(host):
                    err = Msg("notify.err.resolves_out", host=host)
            except OSError:
                err = Msg("notify.err.dns", host=host)
        if err is not None:
            self._record(who, False, err)
            return False, err
        url, body, headers = self.build(t, m)
        try:
            async with httpx.AsyncClient(timeout=self.timeout_s, follow_redirects=False, transport=self.transport,
                                         trust_env=False) as client:
                r = await client.post(url, json=body, headers=headers)
            if 200 <= r.status_code < 300:
                res = (True, Msg("notify.ok", code=r.status_code))
            elif r.status_code in (401, 403):
                res = (False, Msg("notify.err.auth", code=r.status_code))
            elif 300 <= r.status_code < 400:
                res = (False, Msg("notify.err.redirect", code=r.status_code))
            else:
                res = (False, Msg("notify.err.status", code=r.status_code))
        except httpx.TimeoutException:
            res = (False, Msg("notify.err.timeout", s=int(self.timeout_s)))
        except httpx.ConnectError:
            res = (False, Msg("notify.err.connect", host=urlsplit(url).hostname or ""))
        except httpx.HTTPError as exc:
            res = (False, Msg("notify.err.other", kind=type(exc).__name__))
        if not res[0]:
            log.warning("Notification to %s failed: %s", "felles mottaker" if who == SHARED else "bruker " + who, res[1].key)
        self._record(who, *res)
        return res

    def _record(self, who: str, ok: bool, msg: Msg) -> None:
        self.last[who] = {"ok": ok, "msg": msg, "at": time.time()}

    async def test(self, who: str, t: Target) -> Tuple[bool, Msg]:
        return await self.send(who, t, self.test_message(t))

    async def _deliver(self, who: str, t: Target, msgs: List[Dict[str, Any]]) -> None:
        lock = self._locks.setdefault(who, asyncio.Lock())
        async with lock:  # one receiver at a time, in order; a slow receiver does not hold back the others
            for m in msgs:
                await self.send(who, t, m)

    def dispatch(self, events: List[Event]) -> None:
        if not events:
            return
        for who, t in self.targets():
            msgs = self.messages(who, t, events)
            if msgs:
                task = asyncio.ensure_future(self._deliver(who, t, msgs))
                self._tasks.add(task)
                task.add_done_callback(self._tasks.discard)

    def langs(self) -> List[str]:
        langs = list(dict.fromkeys(t.lang for _, t in self.targets()))
        return langs or [DEFAULT_LANG]

    async def run(self, manager: Any, tile_for: Callable[[Dict[str, Any], str], Dict[str, Any]]) -> None:
        """Follows the status stream and sends notifications. The baseline is the wall as it is at start-up.
        """
        sub = manager.subscribe_latest()
        try:
            langs = self.langs()
            self.detect({lg: {v["id"]: tile_for(v, lg) for v in manager.views()} for lg in langs})
            while True:
                await sub.event.wait()
                await asyncio.sleep(self.coalesce_s)
                items = sub.take()
                langs = self.langs()
                tiles: Dict[str, Dict[str, Dict[str, Any]]] = {lg: {} for lg in langs}
                for v in items:
                    if v.get("layout"):
                        continue
                    if v.get("removed"):
                        self.forget(v["id"])
                        continue
                    if v["id"] not in manager.configs:
                        continue
                    for lg in langs:
                        tiles[lg][v["id"]] = tile_for(v, lg)
                try:
                    self.dispatch(self.detect(tiles))
                except Exception:  # noqa: BLE001 – notifications must never stop the app
                    log.warning("Notification failed", exc_info=True)
        finally:
            manager.unsubscribe_latest(sub)
            for task in list(self._tasks):
                task.cancel()


def target_dict(t: Target) -> Dict[str, Any]:
    d = asdict(t)
    d.pop("token")
    return d
