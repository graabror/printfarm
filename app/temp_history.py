"""K6: temperature history per printer, in memory only (operator 2026-11-25).

Every 30 seconds the nozzle, bed and chamber temperatures are read from the latest status. The last 30 minutes
are kept. The history is lost on restart, and the database is not used (700 printers would otherwise give many
writes). An unknown temperature is stored as None, so the graph shows a gap instead of inventing a value.
"""
from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple

log = logging.getLogger(__name__)

INTERVAL_S = 30.0
KEEP_S = 30 * 60
FIELDS = ("nozzle_temp", "bed_temp", "chamber_temp")

Sample = Tuple[float, Optional[float], Optional[float], Optional[float]]


class TempHistory:
    def __init__(self, manager: Any, *, interval_s: float = INTERVAL_S, keep_s: float = KEEP_S,
                 clock: Callable[[], float] = time.time) -> None:
        self.manager = manager
        self.interval_s = interval_s
        self.keep_s = keep_s
        self.clock = clock
        self._data: Dict[str, Deque[Sample]] = {}

    def sample(self) -> None:
        """Read the latest status for all printers. Called by run(), and directly in tests."""
        now = self.clock()
        for pid in list(self.manager.configs):
            try:
                snap = self.manager.snapshot(pid)
            except KeyError:
                continue
            vals: List[Optional[float]] = []
            for f in FIELDS:
                v = snap.get(f)
                vals.append(float(v.value) if v.known and v.value is not None else None)
            q = self._data.setdefault(pid, deque(maxlen=int(self.keep_s / self.interval_s) + 2))
            q.append((now, vals[0], vals[1], vals[2]))
            while q and q[0][0] < now - self.keep_s:
                q.popleft()
        for pid in list(self._data):
            if pid not in self.manager.configs:
                del self._data[pid]

    def series(self, pid: str) -> Dict[str, Any]:
        """{"interval_s", "keep_s", "points": [[t, dyse, seng, kammer], ...]} for grafen."""
        return {"interval_s": self.interval_s, "keep_s": self.keep_s,
                "points": [list(s) for s in self._data.get(pid, ())]}

    async def run(self) -> None:
        while True:
            try:
                self.sample()
            except Exception:  # noqa: BLE001  the history must never stop the app
                log.warning("Temperature history failed", exc_info=True)
            await asyncio.sleep(self.interval_s)
