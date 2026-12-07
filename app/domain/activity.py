"""What the app does in the background, for the messages at the bottom of the screen (operator 2026-11-28).

The events are kept only in memory (the latest 500). The browser fetches new ones with ``since(seq)`` every
few seconds. After a restart of the app the counting starts again, and the browser starts from the newest.

- ``info``: shown for a few seconds (start sent, started, waiting with a new reason, print finished).
- ``need``: someone must look at the printer (stopped send, failed print). Shown for at most one minute, and
  the case
  stays under Attention.
- A **batch** is the sends from one "Send to printer" to several printers. The browser shows one message with
  a progress bar and a status line instead of one per printer.
"""
from __future__ import annotations

import collections
import re
import itertools
import threading
import time
from typing import Any, Callable, Deque, Dict, List, Optional

from app.i18n import Msg

INFO, NEED = "info", "need"
KEEP = 500
BATCH_KEEP_S = 3600.0  # a batch is not shown for longer than an hour


def short_name(name: str, n: int = 42) -> str:
    """File names in the messages: without .gcode/.3mf extensions and shortened with … in the middle (physical
    test 2026-11-29).
    """
    s = clean_name(name)
    return s if len(s) <= n else s[: n - 12] + "…" + s[-11:]


def clean_name(name: str) -> str:
    """Without .gcode/.3mf extensions and without the app's mark ("_pf" and 8 characters) in the name on the
    printer.
    """
    s = re.sub(r"(\.gcode)?(\.gcode)?(\.3mf|\.bgcode|\.gcode)$", "", str(name or "?"), flags=re.I)
    s = re.sub(r"_pf[0-9a-f]{8}$", "", s)
    return re.sub(r"(_gcode)+$", "", s, flags=re.I)  # a dot in the extension becomes "_" in the name on the printer


class Activity:
    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self.clock = clock
        self._lock = threading.Lock()
        self._seq = 0
        self._events: Deque[Dict[str, Any]] = collections.deque(maxlen=KEEP)
        self._batches: Dict[str, Dict[str, Any]] = {}
        self._batch_of: Dict[int, str] = {}  # sending → pulje
        self._ids = itertools.count(1)

    @property
    def seq(self) -> int:
        return self._seq

    def add(self, kind: str, text: Msg, *, level: str = INFO, printer: Optional[str] = None,
            request_id: Optional[int] = None, job_id: Optional[int] = None) -> None:
        with self._lock:
            self._seq += 1
            batch = self._batch_of.get(request_id) if request_id else None
            self._events.append({"seq": self._seq, "at": self.clock(), "kind": kind, "level": level, "text": text,
                                 "printer": printer, "request_id": request_id, "job_id": job_id, "batch": batch})
            if batch in self._batches:
                self._batches[batch]["last"] = text  # statuslinja i puljemeldingen

    def since(self, seq: int) -> List[Dict[str, Any]]:
        with self._lock:
            return [e for e in self._events if e["seq"] > seq]

    # --- puljer ----------------------------------------------------------------------------------
    def batch(self, request_ids: List[int], file_name: str) -> Optional[str]:
        """The sends from one send to several printers belong together. One printer is not a batch."""
        if len(request_ids) < 2:
            return None
        bid = f"b{next(self._ids)}"
        with self._lock:
            self._batches[bid] = {"id": bid, "requests": list(request_ids), "file": file_name, "at": self.clock()}
            for rid in request_ids:
                self._batch_of[rid] = bid
            old = [b for b, x in self._batches.items() if self.clock() - x["at"] > BATCH_KEEP_S]
            for b in old:
                for rid in self._batches.pop(b)["requests"]:
                    self._batch_of.pop(rid, None)
        return bid

    def batches(self) -> List[Dict[str, Any]]:
        with self._lock:
            return [dict(b) for b in self._batches.values() if self.clock() - b["at"] <= BATCH_KEEP_S]
