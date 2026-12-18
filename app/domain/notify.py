"""Local outgoing notifications (step 5b): one shared webhook (administrator) and one per user, only within the
network.

Formats:
- ``json``: generic JSON that Home Assistant (webhook) and Gotify (``/message``) accept directly.
- ``ntfy``: ntfy's JSON publishing (``POST /`` with ``topic``), so non-ASCII letters arrive safely.

The events are found by comparing the wall tiles before and after a change, the same way as the browser
notifications on the wall. The address must point within the network (localhost, a private IP, or a local name
such as ``.lan``/``.local``), and names are looked up before sending, so a local name that points out is
stopped. Redirects are not followed. The address and the key are encrypted in the database and never written
to the log. A receiver that does not answer is tried again a few times, in memory only: nothing waits on disk, and
what still waits when the app stops is lost.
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
from collections import deque
from typing import Any, Awaitable, Callable, Deque, Dict, List, Optional, Tuple
from urllib.parse import urlsplit, urlunsplit

import httpx

from app.i18n import DEFAULT_LANG, Msg, Translator, pick_lang

log = logging.getLogger("printfarm.notify")

EVENTS = ("attention", "failed", "done", "offline", "hold", "maintenance", "stock_low")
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
SENT_MAX = 50_000  # most sends the repeat guard remembers
RETRY_WAITS = (10.0, 60.0)  # a receiver that does not answer is tried again after these pauses: three tries in all
PENDING_MAX = 20  # most messages waiting for one receiver; beyond it the oldest are dropped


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
        return True  # already checked
    except ValueError:
        pass
    loop = asyncio.get_running_loop()
    infos = await loop.getaddrinfo(host, None, type=socket.SOCK_STREAM)
    return bool(infos) and all(_ip_ok(ipaddress.ip_address(i[4][0].split("%")[0])) for i in infos)


class Notifier:
    def __init__(self, db: Any, tr: Translator, box: Any = None, *, timeout_s: float = 5.0,
                 transport: Optional[httpx.AsyncBaseTransport] = None,
                 resolve: Optional[Callable[[str], Awaitable[bool]]] = None,
                 clock: Callable[[], float] = time.monotonic, coalesce_s: float = 2.0,
                 sleep: Callable[[float], Awaitable[Any]] = asyncio.sleep) -> None:
        self.db = db
        self.tr = tr
        self.box = box
        self.timeout_s = timeout_s
        self.transport = transport
        self.resolve = resolve or _resolves_local
        self.clock = clock
        self.coalesce_s = coalesce_s
        self.sleep = sleep
        self.last: Dict[str, Dict[str, Any]] = {}  # the latest send per receiver: ok, text (Msg), time
        self._prev: Dict[str, Dict[str, Any]] = {}
        self._sent: Dict[Tuple[str, str, str], float] = {}
        self._pruned = clock()
        self._decoded: Dict[str, Target] = {}  # stored value → receiver, so a round does not decrypt them all again
        self._pending: Dict[str, Deque[Dict[str, Any]]] = {}  # messages per receiver, in memory only
        self._workers: Dict[str, "asyncio.Future[None]"] = {}
        self._dropped: Dict[str, int] = {}  # messages dropped while a receiver was behind, logged once it catches up
        self._tasks: set = set()

    # --- storage --------------------------------------------------------------------------------
    def _key(self, who: str) -> str:
        return SHARED_KEY if who == SHARED else USER_KEY + who

    def load(self, who: str) -> Target:
        row = self.db.one("SELECT value FROM settings WHERE key = ?", (self._key(who),))
        if not row:
            return Target()
        return self._decode(who, row["value"])

    @staticmethod
    def _switched_on(raw: str) -> bool:
        """Whether a stored receiver is switched on, read from its open part without decrypting it."""
        try:
            return bool(json.loads(raw).get("enabled", True))
        except (ValueError, AttributeError):
            return False

    def _decode(self, who: str, raw: str) -> Target:
        if raw in self._decoded:
            return self._decoded[raw]
        try:
            d = json.loads(raw)
            secret = {"url": d.get("url", ""), "token": d.get("token", "")}
            if d.get("sealed") and self.box is not None:
                secret = self.box.open(base64.b64decode(d["sealed"]))
            events = tuple(e for e in d.get("events", DEFAULT_EVENTS) if e in EVENTS)
            t = Target(url=secret.get("url", ""), token=secret.get("token", ""),
                       fmt=d.get("fmt") if d.get("fmt") in FORMATS else "json", events=events,
                       lang=pick_lang(d.get("lang")), enabled=bool(d.get("enabled", True)))
        except Exception:  # noqa: BLE001 – a broken setting: show an empty form, do not crash the page
            log.warning("Could not read the notification setting %s", "shared" if who == SHARED else "user")
            return Target()
        if len(self._decoded) > 1000:  # old values of receivers that were changed
            self._decoded.clear()
        self._decoded[raw] = t
        return t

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
        self._forget_pending(who)

    def delete(self, who: str) -> None:
        self.db.execute("DELETE FROM settings WHERE key = ?", (self._key(who),))
        self.last.pop(who, None)
        self._forget_pending(who)

    def _forget_pending(self, who: str) -> None:
        """A receiver that is saved or removed starts afresh: what waited for it is dropped."""
        q = self._pending.get(who)
        if q:
            q.clear()  # in place: a sender working on it sees it empty
        self._dropped.pop(who, None)

    def targets(self) -> List[Tuple[str, Target]]:
        """Active receivers: the shared one and the active users' own."""
        out: List[Tuple[str, Target]] = []
        rows = self.db.all("SELECT key, value FROM settings WHERE key = ?", (SHARED_KEY,))
        rows += self.db.all("SELECT s.key, s.value FROM settings s JOIN users u "
                            "ON u.id = CAST(substr(s.key, ?) AS INTEGER) "
                            "WHERE s.key LIKE 'notify.user.%' AND u.active = 1", (len(USER_KEY) + 1,))
        for r in rows:
            if not self._switched_on(r["value"]):  # switched off: never decrypted
                continue
            who = SHARED if r["key"] == SHARED_KEY else r["key"][len(USER_KEY):]
            t = self._decode(who, r["value"])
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

    # --- messages ------------------------------------------------------------------------------
    def _title(self, e: Event, lang: str) -> str:
        if e.kind == "maintenance":
            return self.tr.t("notify.title.maintenance_on" if e.on else "notify.title.maintenance_off", lang, name=e.name)
        return self.tr.t("notify.title." + e.kind, lang, name=e.name)

    def messages(self, who: str, t: Target, events: List[Event]) -> List[Dict[str, Any]]:
        """The messages one receiver is to get: only chosen events, without repeats, and collected when there are
        many equal ones.
        """
        now = self.clock()
        if now - self._pruned > REPEAT_S:  # forget the sends that no longer hold anything back
            self._sent = {k: at for k, at in self._sent.items() if now - at < REPEAT_S}
            self._pruned = now
        mine: List[Event] = []
        for e in events:
            if e.kind not in t.events:
                continue
            k = (who, e.pid, e.kind + ("" if e.on is None else str(e.on)))
            if now - self._sent.get(k, -1e9) < REPEAT_S:
                continue
            self._sent[k] = now
            mine.append(e)
        if len(self._sent) > SENT_MAX:  # a safeguard on top of the pruning: the oldest go first
            for k in sorted(self._sent, key=self._sent.__getitem__)[:len(self._sent) - SENT_MAX]:
                del self._sent[k]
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
                    "maintenance": ["wrench"], "stock_low": ["package"], "test": ["bell"]}.get(kind, [])
            return base, {"topic": parts[-1], "title": m["title"], "message": m["message"] or m["title"],
                          "priority": prio, "tags": tags}, headers
        body = {"app": "printfarm", "event": kind, "title": m["title"], "message": m["message"] or m["title"],
                "priority": 8 if kind in HIGH else 5, "level": "high" if kind in HIGH else "normal",
                "printer": m.get("printer"), "count": m.get("count", 1),
                "at": datetime.now(timezone.utc).isoformat(timespec="seconds")}
        return t.url.strip(), body, headers

    async def send(self, who: str, t: Target, m: Dict[str, Any], *, quiet: bool = False) -> Tuple[bool, Msg]:
        """Send one message. Returns (ok, explanation). The address and the key never go into the log; ``quiet``
        leaves a failure out of it too (a try that will be made again)."""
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
        if not res[0] and not quiet:
            log.warning("Notification to %s failed: %s", _who(who), res[1].key)
        self._record(who, *res)
        return res

    def _record(self, who: str, ok: bool, msg: Msg) -> None:
        self.last[who] = {"ok": ok, "msg": msg, "at": time.time()}

    async def test(self, who: str, t: Target) -> Tuple[bool, Msg]:
        return await self.send(who, t, self.test_message(t))

    def _current(self, who: str) -> Optional[Target]:
        """The receiver as it is stored now, or None when it is switched off, removed or its user disabled: a
        message waiting or tried again goes to the address of today, never to one changed since (quality review
        2026-12-18, Low 1)."""
        if who != SHARED and not self.db.one("SELECT 1 FROM users WHERE id = ? AND active = 1", (who,)):
            return None
        t = self.load(who)
        return t if t.active else None

    async def _send_with_retries(self, who: str, m: Dict[str, Any]) -> Optional[bool]:
        """A receiver that does not answer, or answers with a server error, is tried again after the pauses in
        RETRY_WAITS. A refusal (a wrong key, a redirect, an address outside the network) is not: waiting does not
        mend it. Only the last failure is logged. None: the receiver is no longer active, nothing was sent."""
        ok, msg = False, Msg("notify.err.other", kind="")
        for wait in (0.0, *RETRY_WAITS):
            if wait:
                await self.sleep(wait)
            t = self._current(who)  # read again before every try
            if t is None:
                return None
            ok, msg = await self.send(who, t, m, quiet=True)
            if ok or not _retryable(msg):
                break
        if not ok:
            log.warning("Notification to %s failed: %s", _who(who), msg.key)
        return ok

    async def _drain(self, who: str) -> None:
        """Send what waits for one receiver, in order; a slow receiver does not hold back the others."""
        q = self._pending.get(who)
        try:
            while q:
                m = q.popleft()
                if await self._send_with_retries(who, m) is None:
                    q.clear()  # switched off or removed while messages waited: they are dropped
                    self._dropped.pop(who, None)
        finally:
            self._workers.pop(who, None)
            dropped = self._dropped.pop(who, 0)
            if dropped:
                log.warning("Dropped %d notifications for %s while it did not answer", dropped, _who(who))

    def dispatch(self, events: List[Event]) -> None:
        if not events:
            return
        for who, t in self.targets():
            msgs = self.messages(who, t, events)
            if not msgs:
                continue
            q = self._pending.setdefault(who, deque())
            q.extend(msgs)
            while len(q) > PENDING_MAX:  # the receiver is behind: keep the newest, and say so once it catches up
                q.popleft()
                self._dropped[who] = self._dropped.get(who, 0) + 1
            if who not in self._workers:
                task = asyncio.ensure_future(self._drain(who))
                self._workers[who] = task
                self._tasks.add(task)
                task.add_done_callback(self._tasks.discard)

    def langs(self) -> List[str]:
        langs = list(dict.fromkeys(t.lang for _, t in self.targets()))
        return langs or [DEFAULT_LANG]

    async def close(self) -> None:
        """Cancel the notifications still being sent, when the app stops."""
        tasks = list(self._tasks)
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    def on_tiles(self, tiles: Dict[str, Dict[str, Dict[str, Any]]], removed: List[str]) -> None:
        """Called by the wall's tile hub (app/web/tilehub.py) after each round: the tiles that changed, per language
        (the first call is the whole wall at start-up, the baseline). The tiles are the ones the wall built, so the
        notifications build none of their own (performance review 2026-12-09, M1)."""
        for pid in removed:
            self.forget(pid)
        try:
            self.dispatch(self.detect(tiles))
        except Exception:  # noqa: BLE001 – notifications must never stop the app
            log.warning("Notification failed", exc_info=True)


NOT_A_FEATURE_KEY = "features.notify_retired"  # not "notify.": the setup file reads those as receivers


def retire_notify_feature(db: Any) -> int:
    """Once per installation, at start-up before ``Features.keep_what_was_on``: Notifications stopped being a feature
    (operator 2026-12-18). A farm that had it off keeps sending nothing, so each stored receiver is switched off,
    without decrypting it. Off means ``feature.notify`` is "0", or missing on an installation from 1.0.16 on (where
    off was the default); missing on an older one means it was on. Returns the number of receivers switched off."""
    if db.one("SELECT 1 FROM settings WHERE key = ?", (NOT_A_FEATURE_KEY,)):
        return 0
    row = db.one("SELECT value FROM settings WHERE key = 'feature.notify'")
    was_off = row["value"] == "0" if row else db.one("SELECT 1 FROM settings WHERE key = 'features.defaults'") is not None
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    n = 0
    if was_off:
        for r in db.all("SELECT key, value FROM settings WHERE key = ? OR key LIKE 'notify.user.%'", (SHARED_KEY,)):
            try:
                d = json.loads(r["value"])
            except ValueError:
                continue
            if d.get("enabled", True):
                d["enabled"] = False
                db.execute("UPDATE settings SET value = ?, updated_at = ?, updated_by = 'system' WHERE key = ?",
                           (json.dumps(d), now, r["key"]))
                n += 1
    if n:
        log.info("Notifications became a normal setting: %d receivers were switched off because the feature was off", n)
    db.execute("INSERT OR IGNORE INTO settings (key, value, updated_at, updated_by) VALUES (?,?,?,?)",
               (NOT_A_FEATURE_KEY, "1", now, "system"))
    return n


def _who(who: str) -> str:
    """A receiver as the log names it: never its address."""
    return "the shared receiver" if who == SHARED else "user " + who


def _retryable(msg: Msg) -> bool:
    """Whether a failed send may go through later: no contact, no answer in time, or a server error."""
    if msg.key in ("notify.err.connect", "notify.err.timeout", "notify.err.other"):
        return True
    return msg.key == "notify.err.status" and int(msg.params.get("code", 0)) >= 500


def target_dict(t: Target) -> Dict[str, Any]:
    d = asdict(t)
    d.pop("token")
    return d
