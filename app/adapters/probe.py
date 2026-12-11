"""A one-off connection test for the printer form (feedback farm-42, operator 2026-12-11).

"Test connection" on the edit page tries what is in the form now, without saving: it opens the printer's normal
status connection once, waits for the first status, and says what it found or why it failed. It only reads: the
adapter's ``run`` asks for status and nothing else, and the test never uploads, starts or controls anything.
"""
from __future__ import annotations

import asyncio
import contextlib
from typing import Any, Dict, Optional

from app.adapters.base import (
    AuthenticationError,
    CertificateMismatch,
    PrinterAdapter,
    PrinterConfig,
    PrinterUnreachable,
)
from app.domain.status import StatusDelta

TIMEOUT_S = 15.0


class _Sink:
    """Collects what the printer reports until the first state arrives."""

    def __init__(self) -> None:
        self.session = False
        self.values: Dict[str, Any] = {}
        self.got = asyncio.Event()

    def session_started(self) -> None:
        self.session = True

    def update(self, delta: StatusDelta) -> None:
        self.values.update(delta.values)
        if self.values.get("state") is not None:
            self.got.set()

    def alive(self) -> None:
        pass


def _why(exc: Optional[BaseException]) -> str:
    if isinstance(exc, AuthenticationError):
        return "auth"
    if isinstance(exc, CertificateMismatch):
        return "cert"
    if isinstance(exc, (PrinterUnreachable, OSError)):
        return "unreach"
    return "protocol"


async def probe(adapter: PrinterAdapter, timeout_s: float = TIMEOUT_S) -> Dict[str, Any]:
    """``{"ok": True, "values": {...}}`` with what the printer reported, or ``{"ok": False, "why": ...}``: ``auth``
    (login refused), ``cert`` (another certificate than the stored one), ``unreach`` (no answer), ``no_status``
    (logged in, but no status came: on a Bambu, a wrong serial number) or ``protocol`` (an answer the app does not
    understand). The connection is closed before it returns."""
    sink = _Sink()
    task = asyncio.ensure_future(adapter.run(sink))
    waiter = asyncio.ensure_future(sink.got.wait())
    try:
        done, _ = await asyncio.wait({task, waiter}, timeout=timeout_s, return_when=asyncio.FIRST_COMPLETED)
        if waiter in done:
            return {"ok": True, "values": dict(sink.values)}
        if task in done:
            return {"ok": False, "why": _why(task.exception())}
        return {"ok": False, "why": "no_status" if sink.session else "unreach"}
    finally:
        waiter.cancel()
        task.cancel()
        with contextlib.suppress(Exception):
            await adapter.close()
        with contextlib.suppress(BaseException):
            await task


def build(cfg: PrinterConfig, secret: Dict[str, str], fingerprint: Optional[str]) -> PrinterAdapter:
    """The adapter the app would use for this printer, with the secret and certificate given here. The
    certificate is checked against ``fingerprint`` and never stored: a test does not change the printer's record."""
    from app.models import start_url

    if cfg.transport == "bambu_lan":
        from app.adapters.bambu.adapter import BambuLanAdapter, FingerprintStore

        store = FingerprintStore(lambda: fingerprint, lambda _fp: None)
        return BambuLanAdapter(cfg, secret.get("access_code", ""), store, url_template=start_url(cfg.model))
    if cfg.transport == "prusalink":
        from app.adapters.prusalink.adapter import PrusaLinkAdapter

        return PrusaLinkAdapter(cfg, secret.get("username", ""), secret.get("password", ""))
    raise ValueError(f"Unknown transport: {cfg.transport}")
