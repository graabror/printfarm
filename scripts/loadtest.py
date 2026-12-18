"""Load test for the status wall: N simulated printers and K browsers on the status stream.

Usage:  .venv/bin/python scripts/loadtest.py --printers 700 --clients 10 --seconds 60
        .venv/bin/python scripts/loadtest.py --fleet config/demo-fleet.json --printers 1056 --history 20000

With --fleet the printers are the ones in that fleet file, repeated with unique ids, names and racks until there
are --printers of them. The repeated fleet is written to data/ (ignored by Git), so the same fleet can be started
in the app with PRINTFARM_SIM_FLEET (performance review 2026-12-09).

With --history N the database is filled with N old jobs (10 events each), and the job service and the
background queue run as in production. Then /api/wall (the same code the stream uses), requests.tick and how
long the event loop was blocked are also measured (review 2026-11-25, finding 63).

Simulates printers in the process (no network to printers). About 60 % print and send a partial status message
every second (like P1S), the rest are idle and send rarely. The browsers connect to /events directly via ASGI
and count messages and bytes. Reports CPU, memory, messages per browser per second, bytes per second and the
time it takes to build a full picture.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import random
import resource
import statistics
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.adapters.base import PrinterConfig  # noqa: E402
from app.adapters.registry import AdapterFactory, load_fleet  # noqa: E402
from app.auth import AuthService  # noqa: E402
from app.db import Database  # noqa: E402
from app.domain.manager import StatusManager  # noqa: E402
from app.domain.status import PrintState  # noqa: E402
from app.web.access import AccessPolicy  # noqa: E402
from app.web.app import create_app  # noqa: E402

PAGE_ROUNDS = 3  # rounds of the pages; the report gives the median longest block
MODELS = [("bambu", "P1S"), ("bambu", "P2S"), ("bambu", "H2S"), ("prusa", "CORE One"), ("prusa", "CORE One L")]


def fleet(n: int):
    out = []
    per_rack = 16
    for i in range(n):
        vendor, model = MODELS[(i // per_rack) % len(MODELS)]
        rack, pos = i // per_rack + 1, i % per_rack + 1
        out.append(PrinterConfig(id=f"sim-{i}", name=f"{model.replace(' ', '')}_{rack}-{pos:02d}", vendor=vendor,
                                 model=model, transport="sim", stale_after_s=30, rack_id=f"sim:RACK_{rack}",
                                 position=pos, short_name=f"{rack}-{pos:02d}", feeder="external"))
    return out


def fleet_from(path: Path, n: int) -> list:
    """The fleet file repeated until there are n printers: copy 2 and later get "-c2" on id, name and rack."""
    src = json.loads(path.read_text(encoding="utf-8"))["printers"]
    out = []
    copy = 1
    while len(out) < n:
        for raw in src:
            if len(out) >= n:
                break
            if copy == 1:
                out.append(dict(raw))
                continue
            sfx = f"-c{copy}"
            out.append({**raw, "id": raw["id"] + sfx, "name": raw["name"] + sfx,
                        **({"rack": raw["rack"] + sfx} if raw.get("rack") else {}),
                        **({"short": raw["short"] + sfx} if raw.get("short") else {})})
        copy += 1
    root = Path(__file__).resolve().parent.parent / "data"
    root.mkdir(exist_ok=True)
    dest = root / f"perf-fleet-{n}.json"
    dest.write_text(json.dumps({"_comment": f"{n} simulated printers from {path.name}, for scripts/loadtest.py",
                                "printers": out}, indent=1), encoding="utf-8")
    print(f"fleet: {n} printers from {path} written to {dest}", file=sys.stderr)
    return load_fleet(dest)


def cpu_s() -> float:
    ru = resource.getrusage(resource.RUSAGE_SELF)
    return ru.ru_utime + ru.ru_stime


async def drive(factory: AdapterFactory, cfgs, stop: asyncio.Event, counter: dict) -> None:
    rnd = random.Random(1)
    printing = {c.id for c in cfgs if rnd.random() < 0.6}
    for c in cfgs:
        factory.controls[c.id].set_initial(
            state=PrintState.PRINTING if c.id in printing else PrintState.IDLE, nozzle_diameter=0.4, errors=[],
            progress_pct=rnd.random() * 90 if c.id in printing else None, remaining_s=rnd.randint(600, 20000),
            job_name=f"job_{c.id}" if c.id in printing else None, nozzle_temp=250.0, bed_temp=70.0)
    while not stop.is_set():
        t0 = time.perf_counter()
        for c in cfgs:
            ctl = factory.controls[c.id]
            if c.id in printing:
                ctl.push(progress_pct=min(99.0, (ctl.current.get("progress_pct") or 0) + rnd.random() * 0.05),
                         nozzle_temp=250 + rnd.random(), remaining_s=max(0, (ctl.current.get("remaining_s") or 0) - 1))
                counter["updates"] += 1
            elif rnd.random() < 0.02:
                ctl.push(bed_temp=24 + rnd.random())
                counter["updates"] += 1
        await asyncio.sleep(max(0.0, 1.0 - (time.perf_counter() - t0)))


async def client(app, stop: asyncio.Event, stats: dict) -> None:
    done = asyncio.Event()

    async def receive():
        await done.wait()
        return {"type": "http.disconnect"}

    async def send(msg):
        if msg["type"] == "http.response.body":
            body = msg.get("body", b"")
            stats["bytes"] += len(body)
            text = body.decode(errors="ignore")
            stats["events"] += text.count("event: update")
            stats["snapshots"] += text.count("event: snapshot")
            for line in text.split("\n"):
                if line.startswith("data: {"):
                    d = json.loads(line[6:])
                    stats["tiles_sent"] += len(d.get("tiles") or d.get("patches") or [])

    scope = {"type": "http", "method": "GET", "path": "/events", "raw_path": b"/events", "query_string": b"",
             "headers": [(b"host", b"load")], "client": ("10.0.0.5", 1), "server": ("load", 80), "scheme": "http",
             "http_version": "1.1", "root_path": ""}
    task = asyncio.ensure_future(app(scope, receive, send))
    await stop.wait()
    done.set()
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)


def fill_history(db: Database, cfgs, n_jobs: int) -> None:
    """Old, finished jobs and events, so the queries are measured against a database with a long history."""
    ts = "2026-01-01T00:00:00+00:00"
    rows = [(cfgs[i % len(cfgs)].id, cfgs[i % len(cfgs)].name, cfgs[i % len(cfgs)].model, "gammel.gcode.3mf",
             "/dev/null", f"{i:064x}", 1, "PLA", "{}", "OK", "[]", f"k{i}", f"gammel_pf{i:08x}.gcode.3mf",
             "START_OBSERVED", "FINISHED", "loadtest", ts, ts) for i in range(n_jobs)]
    # One transaction: the connection autocommits, and one commit per row is one fsync per row (on a Raspberry Pi's
    # SD card the fill took 474 s instead of 2.4 s, 2026-12-18).
    db._conn.execute("BEGIN")
    db._conn.executemany(
        "INSERT INTO jobs (printer_id, printer_name, printer_model, original_name, stored_path, sha256, size, material, "
        "profile, verdict, verdict_reasons, marker, remote_name, state, outcome, created_by, created_at, updated_at) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
    db._conn.executemany("INSERT INTO job_events (job_id, at, state, actor, detail) VALUES (?,?,?,?,?)",
                         [(j, ts, "START_OBSERVED", "loadtest", '{"k":"job.ev.observed"}')
                          for j in range(1, n_jobs + 1) for _ in range(10)])
    db._conn.commit()


async def loop_lag(stop: asyncio.Event, out: dict) -> None:
    """The longest pause between two ticks in the event loop (blocking code shows up here)."""
    while not stop.is_set():
        t = time.perf_counter()
        await asyncio.sleep(0.01)
        out["max_ms"] = max(out.get("max_ms", 0.0), (time.perf_counter() - t - 0.01) * 1000)


async def timed_get(hc, path: str, n: int = 3) -> dict:
    """The page n times; ``ms`` is the average, ``first_ms`` the first (cold) call. The loop gets a turn between the
    calls (not counted in the time): with httpx's ASGI transport a call never waits for I/O, so calls in a row would
    be one block for the watcher, and the pages' block would be n requests instead of one (Pi load test 2026-12-18)."""
    times = []
    r = None
    for i in range(n):
        if i:
            await asyncio.sleep(0.02)
        t0 = time.perf_counter()
        r = await hc.get(path)
        times.append(time.perf_counter() - t0)
    return {"ms": round(sum(times) / n * 1000, 1), "first_ms": round(times[0] * 1000, 1),
            "kb": round(len(r.content) / 1024), "status": r.status_code}


async def main(n: int, k: int, seconds: float, history: int = 0, fleet_file: str = "", idle_s: float = 10.0) -> None:
    import httpx
    tmp = Path(tempfile.mkdtemp())
    db = Database(str(tmp / "db.sqlite3"))
    auth = AuthService(db)
    factory = AdapterFactory()
    cfgs = fleet_from(Path(fleet_file), n) if fleet_file else fleet(n)
    manager = StatusManager(cfgs, factory)
    jobs = None
    if history:
        from app.domain.jobs import JobService, JobServiceConfig
        t0 = time.perf_counter()
        fill_history(db, cfgs, history)
        print(f"history: {history} jobs and {history * 10} events in {time.perf_counter() - t0:.1f} s",
              file=sys.stderr)
        jobs = JobService(db, manager, JobServiceConfig(files_dir=tmp / "files"))
    app = create_app(manager, auth, None, start_manager=False, access=AccessPolicy(auth, mode="off"), jobs=jobs,
                     freeze_gc=True)  # as in production (app/main.py)
    lag: dict = {}
    counter = {"updates": 0}
    stop = asyncio.Event()
    # The app's own background tasks run as in production (the notifications follow the status stream too).
    async with app.router.lifespan_context(app):
        await manager.start()
        driver = asyncio.ensure_future(drive(factory, cfgs, stop, counter))
        await asyncio.sleep(3)  # connection of all simulated printers
        connected = sum(1 for v in manager.views() if v["connection"] == "CONNECTED")
        lagger = asyncio.ensure_future(loop_lag(stop, lag))

        # CPU with no visitors: only the printers' status, the notifications and the other background work.
        c0, w0 = cpu_s(), time.perf_counter()
        await asyncio.sleep(idle_s)
        idle_cpu = round((cpu_s() - c0) / (time.perf_counter() - w0) * 100, 1)
        idle_lag = round(lag.get("max_ms", 0.0), 1)

        pages: Dict[str, Any] = {}
        page_lags: List[float] = []
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://localhost",
                                     timeout=600) as hc:
            # Three rounds of the pages; the report gives the median round's longest block (code review
            # 2026-12-10, N2), as one round can meet a full refresh of the tiles or a collection by chance.
            for _ in range(PAGE_ROUNDS):
                lag["max_ms"] = 0.0
                for path in ("/", "/attention", "/api/wall", "/api/printers"):
                    pages[path] = await timed_get(hc, path)
                    await asyncio.sleep(0.05)  # the loop's watcher counts this page's block before the next one
                # The pages run in this task without real I/O (httpx's ASGI transport): their block is counted
                # here, and the watcher wakes before the count for the browsers starts, so it is not put on them.
                await asyncio.sleep(0.1)
                page_lags.append(round(lag.get("max_ms", 0.0), 1))
        pages_lag = statistics.median(page_lags)
        extra = {}
        if jobs is not None:
            t0 = time.perf_counter()
            for _ in range(10):
                jobs.requests.tick()
            extra["requests_tick_ms"] = round((time.perf_counter() - t0) / 10 * 1000, 2)

        stats = [{"bytes": 0, "events": 0, "snapshots": 0, "tiles_sent": 0} for _ in range(k)]
        lag["max_ms"] = 0.0
        c0, wall0 = cpu_s(), time.perf_counter()
        upd0 = counter["updates"]
        cstop = asyncio.Event()
        clients = [asyncio.ensure_future(client(app, cstop, s)) for s in stats]
        await asyncio.sleep(seconds)
        cstop.set()
        await asyncio.gather(*clients, return_exceptions=True)
        elapsed = time.perf_counter() - wall0
        cpu = cpu_s() - c0
        stop.set()
        await asyncio.gather(driver, lagger, return_exceptions=True)
        await manager.stop()

    rss_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / (1024 * 1024 if sys.platform == "darwin" else 1024)
    per = stats[0] if stats else {"bytes": 0, "events": 0, "snapshots": 0, "tiles_sent": 0}
    print(json.dumps({
        "printers": n, "connected": connected, "clients": k, "seconds": round(elapsed, 1),
        "status_updates_per_s": round((counter["updates"] - upd0) / elapsed),
        "idle": {"cpu_percent_of_one_core": idle_cpu, "event_loop_max_block_ms": idle_lag},
        # The median of PAGE_ROUNDS rounds; the longest block of one request (before 2026-12-18: of three in a row,
        # so about three times higher; not comparable with older baseline rows).
        "pages_event_loop_max_block_ms": pages_lag,
        "pages_event_loop_max_block_ms_rounds": page_lags,
        "pages": pages,
        "with_clients": {"cpu_percent_of_one_core": round(cpu / elapsed * 100, 1),
                         "event_loop_max_block_ms": round(lag.get("max_ms", 0.0), 1)},
        "max_rss_mb": round(rss_mb), **extra,
        "per_client": {
            "update_messages_per_s": round(per["events"] / elapsed, 2),
            "tiles_per_s": round(per["tiles_sent"] / elapsed),
            "kb_per_s": round(per["bytes"] / elapsed / 1024, 1),
            "snapshots": per["snapshots"],
        },
    }, indent=2))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--printers", type=int, default=700)
    ap.add_argument("--clients", type=int, default=10)
    ap.add_argument("--seconds", type=float, default=60)
    ap.add_argument("--history", type=int, default=0, help="old jobs in the database (0 = without the job service)")
    ap.add_argument("--fleet", default="", help="a fleet file (config/demo-fleet.json), repeated to --printers")
    ap.add_argument("--idle-seconds", type=float, default=10, help="how long CPU is measured with no visitors")
    a = ap.parse_args()
    asyncio.run(main(a.printers, a.clients, a.seconds, a.history, a.fleet, a.idle_seconds))
