"""Queue for slice jobs: one or more at the same time, the result in a temporary folder until the app has fetched
it.
"""
from __future__ import annotations

import asyncio
import secrets
import shutil
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, Optional

KEEP_S = 3600.0  # finished jobs and their files are deleted after an hour


@dataclass
class SliceJob:
    id: str
    workdir: Path
    request: Dict[str, Any]
    state: str = "queued"  # queued | slicing | done | failed
    error: Optional[str] = None
    detail: Optional[str] = None
    result: Optional[Path] = None
    project: Optional[Path] = None  # an OrcaSlicer project with the chosen profiles, made when slicing fails
    info: Dict[str, Any] = field(default_factory=dict)
    created: float = field(default_factory=time.monotonic)
    started: Optional[float] = None
    ended: Optional[float] = None

    def view(self) -> Dict[str, Any]:
        now = time.monotonic()
        return {"id": self.id, "state": self.state, "error": self.error, "detail": self.detail,
                "seconds": round(((self.ended or now) - (self.started or now)), 1) if self.started else 0.0,
                "result_name": self.result.name if self.result else None, "project": self.project is not None,
                "info": self.info}


Runner = Callable[[SliceJob], Awaitable[None]]


class JobQueue:
    def __init__(self, runner: Runner, *, workers: int = 1, root: Optional[Path] = None) -> None:
        self.runner = runner
        self.workers = max(1, workers)
        self.root = Path(root or tempfile.mkdtemp(prefix="printfarm-slicer-"))
        self.jobs: Dict[str, SliceJob] = {}
        self._queue: "Optional[asyncio.Queue[str]]" = None  # made in the event loop (start)
        self._pending: list = []
        self._tasks: list = []

    def start(self) -> None:
        self._queue = asyncio.Queue()
        for jid in self._pending:
            self._queue.put_nowait(jid)
        self._pending = []
        self._tasks = [asyncio.ensure_future(self._worker()) for _ in range(self.workers)]

    async def stop(self) -> None:
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    def prepare(self, request: Dict[str, Any]) -> SliceJob:
        """Make the job and the working folder, but do not queue it before the model file has been written
        (enqueue).
        """
        self._prune()
        jid = secrets.token_hex(8)
        workdir = self.root / jid
        workdir.mkdir(parents=True)
        job = SliceJob(jid, workdir, request)
        self.jobs[jid] = job
        return job

    def enqueue(self, job: SliceJob) -> None:
        if self._queue is None:
            self._pending.append(job.id)
        else:
            self._queue.put_nowait(job.id)

    def discard(self, job: SliceJob) -> None:
        shutil.rmtree(job.workdir, ignore_errors=True)
        self.jobs.pop(job.id, None)

    def submit(self, request: Dict[str, Any]) -> SliceJob:
        job = self.prepare(request)
        self.enqueue(job)
        return job

    def position(self, jid: str) -> int:
        return sum(1 for j in self.jobs.values() if j.state == "queued" and j.created <= self.jobs[jid].created)

    async def _worker(self) -> None:
        assert self._queue is not None
        while True:
            jid = await self._queue.get()
            job = self.jobs.get(jid)
            if job is None:
                continue
            job.state, job.started = "slicing", time.monotonic()
            try:
                await self.runner(job)
                job.state = "done" if job.result and job.result.exists() else "failed"
                if job.state == "failed" and not job.error:
                    job.error = "no_output"
            except Exception as exc:  # noqa: BLE001  the error must go to the app, not stop the queue
                job.state, job.error = "failed", job.error or "internal"
                job.detail = job.detail or f"{type(exc).__name__}: {exc}"[:500]
            finally:
                job.ended = time.monotonic()

    def _prune(self) -> None:
        now = time.monotonic()
        for jid in [j.id for j in self.jobs.values() if j.ended and now - j.ended > KEEP_S]:
            shutil.rmtree(self.jobs[jid].workdir, ignore_errors=True)
            self.jobs.pop(jid, None)
