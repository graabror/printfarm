"""One build of each status tile, shared by every open status stream, the notifications and the Attention count.

Performance review 2026-12-09 (M1, M3). Before, each open browser built every changed tile itself, and the
notifications built them once more per language, even with no browser open. Now:

- the hub follows the status stream and builds a changed printer's tile once per language in use, per round
  (the coalesce window, 1 s);
- a stream gets only the fields that changed (``patches``), as one text made once per language and round and sent
  to every browser with that language;
- a browser that connects gets the hub's picture, not a new build; the picture text is made once per round;
- the work is done in slices, with a pause for the event loop every ``SLICE`` tiles, so pages and static files are
  not held up behind it;
- every ``PROBE_S`` the hub asks ``probe`` for each printer's small key of what can change without a status message
  (a hold in the background queue, maintenance, an uncertain start, the queue's next start, the door's undo); a
  printer whose key changed is built in the next round, so the Attention count is never more than about 2 s old
  (code review 2026-12-09, L1);
- every ``REFRESH_S`` the whole picture is built again in slices, for anything the probe does not cover;
- one tile that cannot be built keeps its last picture and is logged, a round that fails is logged and the next one
  goes on, and the hub is started again if it stops all the same (code review 2026-12-09, M1).

The languages in use are those of the open streams, and ``base_langs`` (the notification targets' languages and
the app's default language, which the Attention count reads).
"""
from __future__ import annotations

import asyncio
import json
import logging
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple


log = logging.getLogger(__name__)

SLICE = 50  # tiles built between two pauses for the event loop (about 6 ms)
REFRESH_S = 60.0  # the whole picture is built again this often
PROBE_S = 2.0  # what changes without a status message is looked for this often
RESTART_S = 1.0  # a hub that stopped with an error is started again after this
LOG_EVERY_S = 60.0  # the same tile's build error is logged at most this often
AGE_EVERY_S = 60.0  # a connected printer with nothing else new gets its age again this often (wall.js counts it)
# Not compared while the printer is connected: the last contact changes with every status message, and wall.js
# reads it only on a tile without a connection (improvement 2, 2026-12-09). The age is counted by the browser.
QUIET_CONNECTED = ("seen_ts",)
MAX_PENDING = 30  # rounds a slow stream may fall behind before it gets a new picture instead
# The fields the Attention page needs (attention.js): its stream sends only these.
ATTENTION_KEYS = ("id", "attention", "attention_text")
ONLY = {"attention": ATTENTION_KEYS}
NESTED = ("d", "temps")  # sent as a patch of their own (``_dm`` names them; wall.js merges them)


def dumps(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, separators=(",", ":"))


def patch_of(old: Dict[str, Any], new: Dict[str, Any]) -> Dict[str, Any]:
    """What changed from ``old`` to ``new``: the changed and new fields, and ``_del`` for the fields that went."""
    p: Dict[str, Any] = {"id": new["id"]}
    connected = new.get("conn") == "CONNECTED" and old.get("conn") == "CONNECTED"
    quiet = QUIET_CONNECTED if connected else ()
    for k, v in new.items():
        if k == "age_s" or k in quiet:
            continue  # counted by the browser; sent with any other change below
        if k not in old or old[k] != v:
            ov = old.get(k)
            if k in NESTED and isinstance(v, list) and isinstance(ov, list):
                # A list (the temperatures): only the entries that changed, by their place, and "_len" when the
                # list grew or shrank (improvement 3, 2026-12-09).
                sub = {str(i): e for i, e in enumerate(v) if i >= len(ov) or ov[i] != e}
                if len(v) != len(ov):
                    sub["_len"] = len(v)
                p[k] = sub
                p.setdefault("_dm", []).append(k)
            elif k in NESTED and isinstance(v, dict) and isinstance(ov, dict):
                # Only the changed display texts of ``d``, and ``_dm`` so the browser merges them (review N4).
                sub = {dk: dv for dk, dv in v.items() if dk not in ov or ov[dk] != dv}
                gone_d = [dk for dk in ov if dk not in v]
                if gone_d:
                    sub["_del"] = gone_d
                p[k] = sub
                p.setdefault("_dm", []).append(k)
            else:
                p[k] = v
    if new.get("conn") != old.get("conn"):
        # The connection changed: the last contact goes with the patch even when the kept tile already has it, as the
        # browser last got it before the quiet stretch (code review 2026-12-10, M1). Without a connection it is
        # sent whenever it changes (the loop above).
        for k in QUIET_CONNECTED:
            if k in new:
                p[k] = new[k]
    gone = [k for k in old if k not in new]
    if gone:
        p["_del"] = gone
    if len(p) > 1 and "age_s" in new:
        p["age_s"] = new["age_s"]
    return p


def narrow(tile: Dict[str, Any], keys: Optional[Tuple[str, ...]]) -> Dict[str, Any]:
    return tile if keys is None else {k: tile[k] for k in keys if k in tile}


class Listener:
    """One open stream: the texts of the rounds it has not sent yet."""

    def __init__(self, lang: str, only: Optional[str] = None) -> None:
        self.lang = lang
        self.only = only if only in ONLY else None
        self.pending: List[Tuple[int, str]] = []
        self.resync = False  # fell behind or the layout changed: send a new picture
        self.event = asyncio.Event()

    def push(self, rnd: int, text: str) -> None:
        if self.resync:
            return
        if len(self.pending) >= MAX_PENDING:
            self.pending.clear()
            self.resync = True
        else:
            self.pending.append((rnd, text))
        self.event.set()

    def layout(self) -> None:
        self.pending.clear()
        self.resync = True
        self.event.set()

    def take(self, after: int) -> List[str]:
        """The rounds after ``after`` (the round the stream's picture was made in)."""
        out = [t for r, t in self.pending if r > after]
        self.pending.clear()
        self.event.clear()
        return out


class TileHub:
    def __init__(self, manager: Any, build: Callable[[Dict[str, Any], str], Dict[str, Any]], *,
                 coalesce_s: float = 1.0, base_langs: Callable[[], Iterable[str]] = lambda: (),
                 health: Callable[[], Any] = lambda: None, refresh_s: float = REFRESH_S,
                 probe: Optional[Callable[[str], Any]] = None, probe_s: float = PROBE_S) -> None:
        self.manager = manager
        self.build = build
        self.coalesce_s = coalesce_s
        self.base_langs = base_langs
        self.health = health
        self.refresh_s = refresh_s
        self.probe = probe
        self.probe_s = probe_s
        self._probed: Dict[str, Any] = {}  # printer → the probe's key at the last look
        self._failed_at: Dict[str, float] = {}  # printer → when its build error was last logged
        self.restarts = 0
        self.tiles: Dict[str, Dict[str, Dict[str, Any]]] = {}  # language → printer → tile
        self._age_sent: Dict[Tuple[str, str], float] = {}  # (language, printer) → when its age was last sent
        self.built_at: Dict[str, Dict[str, float]] = {}  # language → printer → monotonic time of the build
        self.round = 0  # goes up with every round that changed something
        self.listeners: Set[Listener] = set()
        self.on_round: List[Callable[[Dict[str, Dict[str, Dict[str, Any]]], List[str]], None]] = []
        self._lock: Optional[asyncio.Lock] = None
        self._texts: Dict[Tuple[str, Optional[str]], Tuple[int, str]] = {}  # (language, only) → (round, picture text)
        self._task: Optional["asyncio.Future[None]"] = None
        self._lock_loop: Any = None
        self._sub: Any = None

    def start(self) -> "asyncio.Future[None]":
        """Start following the status stream, once. The subscription is made here, before anything awaits, so no
        update between a stream's first picture and the hub's first round is lost. Called at start-up, and by a
        stream that finds it not running (an app used without its start-up, as in some tests)."""
        loop = asyncio.get_event_loop()
        if self._task is not None and not self._task.done() and self._task.get_loop() is loop:
            return self._task
        if self._task is not None and self._task.get_loop() is not loop:
            # The app was started again in a new event loop (tests do): what belonged to the old one is dropped.
            self.listeners = set()
            self._lock = None
        if self._sub is not None:
            self.manager.unsubscribe_latest(self._sub)
        self._sub = self.manager.subscribe_latest()
        self._task = asyncio.ensure_future(self.run())
        self._task.add_done_callback(self._ended)
        return self._task

    def _ended(self, task: "asyncio.Future[None]") -> None:
        """The watchdog: a hub that stopped with an error is started again (code review 2026-12-09, M1). One that
        was cancelled (the app stops) is left alone."""
        if task.cancelled() or task is not self._task:
            return
        exc = task.exception()
        if exc is None:
            return
        log.error("The live tiles stopped; starting them again", exc_info=exc)
        self.restarts += 1
        loop = task.get_loop()
        if not loop.is_closed():
            loop.call_later(RESTART_S, self._restart, task)

    def _restart(self, task: "asyncio.Future[None]") -> None:
        if self._task is task:  # nothing else started it meanwhile
            self.start()

    def _build(self, view: Dict[str, Any], lang: str) -> Optional[Dict[str, Any]]:
        """One tile, or None when it cannot be built (logged, at most once a minute per printer). The caller keeps
        the last picture of that tile, so one printer's bad data never stops the others (review M1)."""
        try:
            return self.build(view, lang)
        except Exception:  # noqa: BLE001 – one tile must never stop the wall
            pid = view.get("id", "?")
            now = time.monotonic()
            if now - self._failed_at.get(pid, -1e9) >= LOG_EVERY_S:
                self._failed_at[pid] = now
                log.exception("The tile for %s could not be built; its last picture is kept", pid)
            return None

    # --- building -----------------------------------------------------------------------------
    def lock(self) -> asyncio.Lock:
        loop = asyncio.get_event_loop()
        if self._lock is None or self._lock_loop is not loop:
            self._lock = asyncio.Lock()  # made in the event loop it is used in (Python 3.9 binds it there)
            self._lock_loop = loop
        return self._lock

    def langs(self) -> List[str]:
        return list(dict.fromkeys([*self.base_langs(), *(li.lang for li in self.listeners)]))

    async def build_views(self, views: List[Dict[str, Any]], lang: str) -> List[Dict[str, Any]]:
        """Fresh tiles for these views, with a pause for the event loop every SLICE tiles (review M3)."""
        out = []
        for i, v in enumerate(views):
            if i and i % SLICE == 0:
                await asyncio.sleep(0)
            if v["id"] in self.manager.configs:  # removed while the picture was built
                t = self._build(v, lang)
                if t is None:
                    t = self.tile(lang, v["id"])
                if t is not None:
                    out.append(t)
        return out

    async def _fill(self, lang: str) -> None:
        """The whole picture for a language not built yet."""
        tiles: Dict[str, Dict[str, Any]] = {}
        at: Dict[str, float] = {}
        views = self.manager.views()
        for i, v in enumerate(views):
            if i and i % SLICE == 0:
                await asyncio.sleep(0)
            pid = v["id"]
            if pid not in self.manager.configs:
                continue
            t = self._build(v, lang)
            if t is None:  # kept as it was, if it was there
                old = self.tiles.get(lang, {}).get(pid)
                if old is not None:
                    tiles[pid] = old
                    at[pid] = self.built_at[lang].get(pid, time.monotonic())
                continue
            tiles[pid], at[pid] = t, time.monotonic()
        self.tiles[lang], self.built_at[lang] = tiles, at

    async def ensure(self, lang: str) -> None:
        if lang not in self.tiles:
            async with self.lock():
                if lang not in self.tiles:
                    await self._fill(lang)

    def tile(self, lang: str, pid: str) -> Optional[Dict[str, Any]]:
        return self.tiles.get(lang, {}).get(pid)

    def ordered(self, lang: str) -> List[Dict[str, Any]]:
        """The language's tiles in the views' order, with the age counted to now."""
        tiles, at = self.tiles.get(lang, {}), self.built_at.get(lang, {})
        now = time.monotonic()
        out = []
        for pid in self.manager.order():
            t = tiles.get(pid)
            if t is None:
                continue
            if t.get("age_s") is not None and pid in at:
                t = {**t, "age_s": t["age_s"] + (now - at[pid])}
            out.append(t)
        return out

    async def picture_text(self, lang: str, only: Optional[str], extra: Callable[[], Dict[str, Any]]) -> Tuple[int, str]:
        """The tiles as JSON text for a picture, made once per round and language (and shared by every stream that
        connects in it). ``extra`` gives the rest of the picture (racks, time, health); its JSON goes around the
        tiles. Returns the round it is true for."""
        await self.ensure(lang)
        key = (lang, only if only in ONLY else None)
        got = self._texts.get(key)
        if got is None or got[0] != self.round:
            keys = ONLY.get(only or "")
            got = (self.round, dumps([narrow(t, keys) for t in self.ordered(lang)]))
            self._texts[key] = got
        rnd, tiles_text = got
        rest = dumps(extra())
        return rnd, '{"tiles":' + tiles_text + ("," + rest[1:] if rest != "{}" else "}")

    def live(self) -> bool:
        """True when the hub runs in this event loop, so its tiles are kept up to date."""
        t = self._task
        return t is not None and not t.done() and t.get_loop() is asyncio.get_event_loop()

    async def kept(self, lang: str) -> Optional[List[Dict[str, Any]]]:
        """The kept tiles in the views' order (at most about 2 s old), or None when the hub does not run and a fresh
        build is needed (improvement 4, 2026-12-09)."""
        if not self.live():
            return None
        await self.flush()  # first: a round drops the languages nobody follows, so this one is built after it
        await self.ensure(lang)
        return self.ordered(lang)

    async def flush(self) -> None:
        """Build now what the status stream has published since the last round, so a page asked for right after an
        action (maintenance on, a plate cleared) shows it, instead of waiting for the next round."""
        sub = self._sub
        if sub is None or not sub.pending:
            return
        items = sub.take()
        inf = float("inf")
        try:
            await self._step(items, inf, inf)
        except Exception:  # noqa: BLE001 – the page is answered from the tiles as they are
            log.exception("A round of the live tiles failed; the next one goes on")
            self.resync_all()

    def attention_count(self, lang: str) -> int:
        return sum(1 for t in self.tiles.get(lang, {}).values() if t.get("attention"))

    def probed(self) -> List[str]:
        """The printers whose probe key changed since the last look (none on the first look)."""
        if self.probe is None:
            return []
        out = []
        seen: Dict[str, Any] = {}
        for pid in self.manager.order():
            try:
                k = self.probe(pid)
            except Exception:  # noqa: BLE001
                continue
            seen[pid] = k
            if pid in self._probed and self._probed[pid] != k:
                out.append(pid)
        first = not self._probed
        self._probed = seen
        return [] if first else out

    def resync_all(self) -> None:
        """Every stream gets a new picture. After a round that failed part way, tiles kept here may have changed
        without their patches having been sent; a picture made from the kept tiles puts every browser right again
        (code review 2026-12-09, N6)."""
        self.round += 1
        for li in list(self.listeners):
            li.layout()

    # --- the streams --------------------------------------------------------------------------
    def listen(self, lang: str, only: Optional[str] = None) -> Listener:
        li = Listener(lang, only)
        self.listeners.add(li)
        return li

    def unlisten(self, li: Listener) -> None:
        self.listeners.discard(li)

    def _drop_unused(self) -> None:
        keep = set(self.langs())
        for lang in [lg for lg in self.tiles if lg not in keep]:
            for d in (self.tiles, self.built_at):
                d.pop(lang, None)
            for k in [k for k in self._texts if k[0] == lang]:
                self._texts.pop(k, None)

    async def _round(self, pids: Iterable[str], removed: List[str]) -> None:
        """Build the changed printers' tiles for every language in use, and send what changed."""
        langs = [lg for lg in self.langs() if lg in self.tiles]
        pids = [p for p in dict.fromkeys(pids) if p in self.manager.configs]
        changed: Dict[str, Dict[str, Dict[str, Any]]] = {lg: {} for lg in langs}
        patches: Dict[str, List[Dict[str, Any]]] = {lg: [] for lg in langs}
        n = 0
        for pid in pids:
            view = None
            for lg in langs:
                if n and n % SLICE == 0:
                    await asyncio.sleep(0)
                n += 1
                if pid not in self.manager.configs:
                    break
                view = view or self.manager.view(pid)
                t = self._build(view, lg)
                if t is None:
                    continue  # the last picture stays
                old = self.tiles[lg].get(pid)
                now = time.monotonic()
                self.tiles[lg][pid] = t
                self.built_at[lg][pid] = now
                # One pass compares and makes the patch (improvement 7: no sorted JSON of every tile).
                p = t if old is None else patch_of(old, t)
                if len(p) > 1:
                    changed[lg][pid] = t
                    patches[lg].append(p)
                    if "age_s" in t:
                        self._age_sent[(lg, pid)] = now
                elif t.get("age_s") is not None and now - self._age_sent.get((lg, pid), 0.0) >= AGE_EVERY_S:
                    # Heard from, nothing else new: the age again now and then, so the browser does not count
                    # a printer that is talking as silent.
                    patches[lg].append({"id": pid, "age_s": t["age_s"]})
                    self._age_sent[(lg, pid)] = now
        for pid in removed:
            for lg in langs:
                self.tiles[lg].pop(pid, None)
                self.built_at[lg].pop(pid, None)
                self._age_sent.pop((lg, pid), None)
        if not removed and not any(patches.values()):
            return
        self.round += 1
        # The notifications see every language's tile of a printer that changed in any language.
        if self.on_round:
            any_pid = set().union(*(set(c) for c in changed.values())) if changed else set()
            full = {lg: {p: self.tiles[lg][p] for p in any_pid if p in self.tiles[lg]} for lg in langs}
            for fn in self.on_round:
                try:
                    fn(full, removed)
                except Exception:  # noqa: BLE001 – a listener must never stop the wall
                    log.warning("A tile listener failed", exc_info=True)
        texts: Dict[Tuple[str, Optional[str]], Optional[str]] = {}
        now, health = time.time(), self.health()
        for li in list(self.listeners):
            key = (li.lang, li.only)
            if key not in texts:
                keys = ONLY.get(li.only or "")
                ps = patches.get(li.lang, [])
                if keys is not None:
                    ps = [q for q in (narrow(p, keys) for p in ps) if len(q) > 1]
                texts[key] = (sse("update", {"patches": ps, "removed": removed, "now": now, "health": health})
                              if ps or removed else None)
            if texts[key] is not None:
                li.push(self.round, texts[key])  # type: ignore[arg-type]

    async def run(self) -> None:
        """Follow the status stream. Runs for as long as the app does. Started with ``start()``."""
        sub = self._sub if self._sub is not None else self.manager.subscribe_latest()
        try:
            for lg in self.langs():
                await self.ensure(lg)
            for fn in self.on_round:  # the notifications' baseline: the wall as it is at start-up
                try:
                    fn({lg: dict(self.tiles[lg]) for lg in self.tiles}, [])
                except Exception:  # noqa: BLE001
                    log.warning("A tile listener failed", exc_info=True)
            self.probed()
            next_refresh = time.monotonic() + self.refresh_s
            next_probe = time.monotonic() + self.probe_s
            last_take = time.monotonic()
            while True:
                wake = min(next_refresh, next_probe) if self.probe is not None else next_refresh
                try:
                    await asyncio.wait_for(sub.event.wait(), timeout=max(0.05, wake - time.monotonic()))
                except asyncio.TimeoutError:
                    pass
                # Merge the updates of one window: a round at most every coalesce_s, counted from the last one, so a
                # steady stream gives one round a second (not one every two) and a quiet farm answers at once.
                await asyncio.sleep(max(0.0, self.coalesce_s - (time.monotonic() - last_take)))
                last_take = time.monotonic()
                items = sub.take()
                try:
                    next_refresh, next_probe = await self._step(items, next_refresh, next_probe)
                except asyncio.CancelledError:
                    raise
                except Exception:  # noqa: BLE001 – one round that fails must not stop the wall (review M1)
                    log.exception("A round of the live tiles failed; the next one goes on")
                    self.resync_all()
        finally:
            self.manager.unsubscribe_latest(sub)
            if self._sub is sub:
                self._sub = None

    async def _step(self, items: List[Dict[str, Any]], next_refresh: float, next_probe: float) -> Tuple[float, float]:
        """One round: the updates of one window, the probe when it is due, the full refresh when it is due."""
        async with self.lock():
            self._drop_unused()
            for lg in self.langs():
                if lg not in self.tiles:
                    await self._fill(lg)
            if any(i.get("layout") for i in items):
                # Racks, texts or placement changed: every tile is built again, and every stream gets a new picture.
                for lg in list(self.tiles):
                    await self._fill(lg)
                self.round += 1
                for li in list(self.listeners):
                    li.layout()
                return time.monotonic() + self.refresh_s, next_probe
            pids = [i["id"] for i in items if not i.get("removed")]
            removed = [i["id"] for i in items if i.get("removed")]
            now = time.monotonic()
            if self.probe is not None and now >= next_probe:
                pids = pids + self.probed()
                next_probe = now + self.probe_s
            if now >= next_refresh:
                pids = self.manager.order() + pids
                next_refresh = now + self.refresh_s
            await self._round(pids, removed)
        return next_refresh, next_probe


def sse(event: str, data: Any) -> str:
    return f"event: {event}\ndata: {dumps(data)}\n\n"
