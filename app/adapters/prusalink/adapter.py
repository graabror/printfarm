"""PrusaLink adapter for CORE One / CORE One L: status, transfer and start.

HTTP with Digest authentication (the only scheme in the OpenAPI specification). The user name and password are
shown on the printer under Settings → Network → PrusaLink. Polling every 2 seconds.

Transfer: ``PUT /api/v1/files/{storage}/{name}`` with ``Print-After-Upload: ?0`` and ``Overwrite: ?0``, then
``GET`` of the metadata to confirm the size (verified on CORE One L, fw 6.8.1). Start: ``POST
/api/v1/files/{storage}/{name}`` → 204 is only an acknowledgement; 409 means the printer cannot start (busy).
"""
from __future__ import annotations

import asyncio
import time
import logging
import re
from pathlib import Path
from typing import Any, Dict, List, Optional
from urllib.parse import quote

import httpx

from app.i18n import Msg
from app.adapters.base import (
    ControlRejected,
    ControlUncertain,
    AuthenticationError,
    Capabilities,
    PrinterAdapter,
    PrinterConfig,
    PrinterUnreachable,
    ProtocolError,
    RemoteFile,
    StartRejected,
    StartSpec,
    StartUncertain,
    StatusSink,
    UploadFailed,
)
from app.adapters.prusalink.codec import job_display_name, job_id, parse_status
from app.domain.status import UNSET, StatusDelta

log = logging.getLogger("printfarm.prusalink")

_NO_CONTENT = object()



# The lowest transfer speed the app waits for. The whole body is sent in one write, so the limit applies to
# the whole file. CORE One L: about 88 KiB/s, XL 2T: 32 KiB/s, MK4S on weak Wi-Fi: 0.8 KiB/s (measured
# 2026-12-06). The limit was 20 kB/s, and stopped the MK4S. The operator chose to lower it (2026-12-06), so
# slow Wi-Fi gives a slow but successful transfer.
MIN_UPLOAD_BYTES_PER_S = 1024
MIN_UPLOAD_TIMEOUT_S = 120.0


def upload_timeout_s(size: int) -> float:
    """Seconds to send a file of ``size`` bytes and get an answer."""
    return max(MIN_UPLOAD_TIMEOUT_S, size / MIN_UPLOAD_BYTES_PER_S)

class PrusaLinkAdapter(PrinterAdapter):
    def __init__(
        self,
        config: PrinterConfig,
        username: str,
        password: str,
        *,
        poll_interval_s: float = 2.0,
        idle_interval_s: float = 10.0,
        fast_window_s: float = 120.0,
        timeout_s: float = 5.0,
        start_timeout_s: float = 15.0,
        storage: str = "usb",
        transport: Optional[httpx.AsyncBaseTransport] = None,
    ) -> None:
        super().__init__(config)
        self._username, self._password = username, password
        self._auth = httpx.DigestAuth(username, password)
        self.poll_interval_s = poll_interval_s
        # Adaptive polling ("700 printers" item 4): fast during a print and right after changes or commands
        # from the app, slower when the printer is idle. Never so slow that the status becomes stale.
        self.idle_interval_s = max(poll_interval_s, min(idle_interval_s, config.stale_after_s * 0.4))
        self.fast_window_s = fast_window_s
        self._fast_until = 0.0
        self._last_state: Any = None
        self.timeout_s = timeout_s
        self.start_timeout_s = start_timeout_s
        self.storage = storage
        self._transport = transport

    def capabilities(self) -> Capabilities:
        return Capabilities(
            upload=True,
            start=True,
            storage_media=(self.storage,),
            file_formats=(".bgcode", ".gcode"),
            feeder_setups=("single",),
            control=("pause", "resume", "stop"),
            extra={"partial_updates": False, "protocol": "prusalink-http", "files": True},
        )

    def _client(self, timeout: httpx.Timeout) -> httpx.AsyncClient:
        # A separate client and separate Digest state per operation; the polling is not affected.
        return httpx.AsyncClient(
            base_url=f"http://{self.config.host}",
            auth=httpx.DigestAuth(self._username, self._password),
            timeout=timeout,
            transport=self._transport,
            follow_redirects=False,
        )

    def _file_url(self, name: str) -> str:
        return f"/api/v1/files/{quote(self.storage)}/{quote(name)}"

    async def upload(self, local_path: str, remote_name: str) -> RemoteFile:
        self.poke()  # a start often follows right after the transfer
        # In memory: Digest must be able to send the body again after 401. Read in a thread, so the event loop
        # does not stall while a large file is read from disk (review 2026-11-25, finding 39).
        data = await asyncio.to_thread(Path(local_path).read_bytes)
        limit = upload_timeout_s(len(data))
        timeout = httpx.Timeout(self.timeout_s, read=limit, write=limit)
        url = self._file_url(remote_name)
        async with self._client(timeout) as c:
            # The same name and size is the same content (the name has part of the SHA-256): send nothing.
            try:
                pre = await c.get(url)
                pre_info = pre.json() if pre.status_code == 200 else None
            except (httpx.TransportError, ValueError):
                pre_info = None  # we do not know; try an ordinary transfer (Overwrite: ?0 protects)
            if isinstance(pre_info, dict) and pre_info.get("size") == len(data):
                return RemoteFile(storage=self.storage, name=str(pre_info.get("name") or remote_name),
                                  display_name=str(pre_info.get("display_name") or remote_name),
                                  size=len(data), existed=True)
            try:
                r = await c.put(url, content=data, headers={
                    "Content-Type": "application/octet-stream",
                    "Print-After-Upload": "?0",
                    "Overwrite": "?0",
                })
            except httpx.TransportError as exc:
                await self._cleanup(c, url)
                raise UploadFailed(Msg("upload.err.broken", error=type(exc).__name__)) from exc
            if r.status_code == 401:
                raise UploadFailed(Msg("upload.err.auth"))
            if r.status_code not in (201, 409):
                raise UploadFailed(Msg("upload.err.http", status=r.status_code))
            try:
                meta = await c.get(url)
                info = meta.json() if meta.status_code == 200 else None
            except (httpx.TransportError, ValueError) as exc:
                raise UploadFailed(Msg("upload.err.verify")) from exc
            existed = r.status_code == 409
            if existed:
                # Exists already: accept only the same content (equal size). Never delete.
                if not isinstance(info, dict) or info.get("size") != len(data):
                    raise UploadFailed(Msg("upload.err.exists"))
            elif not isinstance(info, dict) or info.get("size") != len(data):
                await self._cleanup(c, url)
                raise UploadFailed(Msg("upload.err.size_deleted"))
            return RemoteFile(
                storage=self.storage,
                name=str(info.get("name") or remote_name),
                display_name=str(info.get("display_name") or remote_name),
                size=len(data),
                existed=existed,
            )

    async def _cleanup(self, c: httpx.AsyncClient, url: str) -> None:
        try:
            await c.delete(url)
        except httpx.TransportError:
            log.info("Printer %s: could not delete the incomplete file", self.config.id)

    async def start(self, spec: StartSpec) -> None:
        self.poke()
        # The path we uploaded to (long name) is confirmed to work for GET on CORE One L.
        url = self._file_url(spec.remote.display_name)
        async with self._client(httpx.Timeout(self.timeout_s, read=self.start_timeout_s)) as c:
            try:
                r = await c.post(url)
            except httpx.ConnectError as exc:
                # No connection was made, so the request cannot have reached the printer.
                raise StartRejected(Msg("start.err.not_sent")) from exc
            except httpx.TransportError as exc:
                raise StartUncertain(Msg("start.err.no_answer_error", error=type(exc).__name__)) from exc
        if r.status_code == 204:
            return
        if r.status_code == 409:
            raise StartRejected(Msg("start.err.busy"))
        if r.status_code == 404:
            raise StartRejected(Msg("start.err.file_missing"))
        if r.status_code == 401:
            raise StartRejected(Msg("start.err.auth"))
        raise StartUncertain(Msg("start.err.http", status=r.status_code))

    # --- files on the printer (K11). PrusaLink OpenAPI: GET /api/v1/files/{storage}/ and refs.download ---------
    async def _children(self, c: httpx.AsyncClient) -> List[Dict[str, Any]]:
        try:
            r = await c.get(f"/api/v1/files/{quote(self.storage)}/")
        except httpx.TransportError as exc:
            raise PrinterUnreachable(type(exc).__name__) from exc
        if r.status_code == 401:
            raise AuthenticationError("PrusaLink rejected the login")
        if r.status_code != 200:
            raise ProtocolError(f"The file list answered {r.status_code}")
        try:
            data = r.json()
        except ValueError as exc:
            raise ProtocolError("The file list is not JSON") from exc
        return [x for x in (data.get("children") or []) if isinstance(x, dict) and x.get("type") == "PRINT_FILE"]

    async def list_files(self) -> List[Dict[str, Any]]:
        """The print files in the root of the storage (CORE One 2026-11-26: name, display_name, m_timestamp,
        refs). Read only.
        """
        import datetime
        async with self._client(httpx.Timeout(self.timeout_s)) as c:
            kids = await self._children(c)
        out = []
        for x in kids:
            ts = x.get("m_timestamp")
            mtime = (datetime.datetime.fromtimestamp(ts).strftime("%Y-%m-%dT%H:%M")
                     if isinstance(ts, (int, float)) and ts > 0 else None)
            size = x.get("size") if isinstance(x.get("size"), int) else None
            out.append({"name": str(x.get("name")), "display": str(x.get("display_name") or x.get("name")),
                        "size": size, "mtime": mtime})
        return sorted(out, key=lambda f: f["mtime"] or "", reverse=True)

    async def download_file(self, name: str, dest: str, max_bytes: int,
                            progress: Optional[Any] = None) -> int:
        """Copy a file from the printer to ``dest`` via ``refs.download``. Read only (GET). During a print CORE
        One sends only about 20 KB/s (2026-11-26), so this runs in the background.
        """
        async with self._client(httpx.Timeout(self.timeout_s, read=120.0)) as c:
            kids = await self._children(c)
            hit = next((x for x in kids if x.get("name") == name), None)
            link = ((hit or {}).get("refs") or {}).get("download")
            if not hit or not isinstance(link, str) or not link.startswith("/"):
                raise FileNotFoundError(name)
            got = 0
            try:
                async with c.stream("GET", link) as r:
                    if r.status_code != 200:
                        raise ProtocolError(f"The download answered {r.status_code}")
                    total = int(r.headers["content-length"]) if r.headers.get("content-length", "").isdigit() else None
                    with open(dest, "wb") as f:
                        async for chunk in r.aiter_bytes():
                            got += len(chunk)
                            if got > max_bytes:
                                raise ValueError("The file is too large")
                            f.write(chunk)
                            if progress:
                                progress(got, total)
            except httpx.TransportError as exc:
                raise PrinterUnreachable(type(exc).__name__) from exc
        if got == 0:
            raise OSError("empty file")
        return got

    ACTIVE_STATES = ("PREPARING", "PRINTING", "PAUSED", "BUSY", "ATTENTION")

    def poke(self) -> None:
        """Poll fast for a while: the app has just sent something to the printer (start, control, transfer).
        """
        self._fast_until = time.monotonic() + self.fast_window_s

    def next_interval(self, state: Any) -> float:
        """2 s during a print, on errors and for two minutes after a change or command. Otherwise the idle
        interval.
        """
        sv = getattr(state, "value", state)
        if sv is not None and sv != self._last_state:
            if self._last_state is not None:
                self.poke()
            self._last_state = sv
        if sv in self.ACTIVE_STATES or sv is None or time.monotonic() < self._fast_until:
            return self.poll_interval_s
        return self.idle_interval_s

    async def send_control(self, action: str, job_name: Optional[str] = None) -> None:
        """PrusaLink OpenAPI: ``PUT /api/v1/job/{id}/pause``, ``…/resume`` and ``DELETE /api/v1/job/{id}``.

        The job's id is fetched right before the command. If the printer shows another job than the app,
        nothing is sent.
        """
        if action not in ("pause", "resume", "stop"):
            raise ControlRejected(Msg("control.err.unknown"))
        self.poke()
        async with self._client(httpx.Timeout(self.timeout_s, read=self.start_timeout_s)) as c:
            try:
                r = await c.get("/api/v1/job")
            except httpx.TransportError as exc:
                raise ControlRejected(Msg("control.err.not_sent")) from exc
            if r.status_code == 204:
                raise ControlRejected(Msg("control.err.no_job"))
            try:
                job = r.json() if r.status_code == 200 else None
            except ValueError:
                job = None
            if not isinstance(job, dict) or not isinstance(job.get("id"), int):
                raise ControlRejected(Msg("control.err.no_job"))
            f = job.get("file") or {}
            shown = {str(f.get("display_name") or ""), str(f.get("name") or "")}
            if job_name and job_name not in shown:
                raise ControlRejected(Msg("control.err.other_job"))
            path = f"/api/v1/job/{job['id']}"
            try:
                if action == "stop":
                    r = await c.delete(path)
                else:
                    r = await c.put(f"{path}/{action}")
            except httpx.ConnectError as exc:
                raise ControlRejected(Msg("control.err.not_sent")) from exc
            except httpx.TransportError as exc:
                raise ControlUncertain(Msg("control.err.broken", error=type(exc).__name__)) from exc
        if r.status_code == 204:
            return
        if r.status_code == 409:
            raise ControlRejected(Msg("control.err.wrong_state"))
        if r.status_code == 404:
            raise ControlRejected(Msg("control.err.no_job"))
        if r.status_code == 401:
            raise ControlRejected(Msg("start.err.auth"))
        raise ControlUncertain(Msg("start.err.http", status=r.status_code))

    async def job_thumbnail(self, job_file: Optional[str], job_name: Optional[str],
                            plate: Optional[int]) -> Optional[bytes]:
        """The thumbnail for the active job (K1): ``GET /api/v1/job`` gives ``file.refs.thumbnail`` (PrusaLink
        OpenAPI). Read only. Applies only when the printer still shows the job with the same name.
        """
        async with self._client(httpx.Timeout(self.timeout_s)) as c:
            try:
                r = await c.get("/api/v1/job")
                job = r.json() if r.status_code == 200 else None
            except (httpx.TransportError, ValueError):
                return None
            f = job.get("file") if isinstance(job, dict) else None
            refs = f.get("refs") if isinstance(f, dict) else None
            ref = refs.get("thumbnail") if isinstance(refs, dict) else None
            if not isinstance(ref, str) or not ref.startswith("/"):
                return None
            if job_name and job_name not in {str(f.get("display_name") or ""), str(f.get("name") or "")}:
                return None
            try:
                r = await c.get(ref)
            except httpx.TransportError:
                return None
        data = r.content if r.status_code == 200 else b""
        return data if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) <= 2 * 1024 * 1024 else None

    async def _get(self, client: httpx.AsyncClient, path: str) -> Any:
        try:
            r = await client.get(path)
        except httpx.TimeoutException as exc:
            raise PrinterUnreachable("Tidsavbrudd") from exc
        except httpx.TransportError as exc:
            raise PrinterUnreachable(type(exc).__name__) from exc
        if r.status_code == 401:
            # Troubleshooting without secrets: which scheme the printer requires (Digest realm, algorithm,
            # qop).
            challenge = r.headers.get("www-authenticate", "")
            scheme = challenge.split(" ", 1)[0] or "ingen"
            params = {k: v for k, v in re.findall(r'(realm|algorithm|qop|stale)="?([^",]+)', challenge)}
            log.warning("Printer %s: 401 from PrusaLink, scheme=%s %s", self.config.id, scheme, params)
            raise AuthenticationError("401")
        if r.status_code == 204:
            return _NO_CONTENT
        if r.status_code >= 400:
            raise ProtocolError(f"HTTP {r.status_code} on {path}")
        try:
            return r.json()
        except ValueError as exc:
            raise ProtocolError(f"Invalid JSON on {path}") from exc

    async def run(self, sink: StatusSink) -> None:
        async with httpx.AsyncClient(
            base_url=f"http://{self.config.host}",
            auth=self._auth,
            timeout=self.timeout_s,
            transport=self._transport,
            follow_redirects=False,
        ) as client:
            version = await self._get(client, "/api/version")
            info = await self._get(client, "/api/v1/info")
            sink.session_started()
            first: dict = {}
            if isinstance(version, dict) and version.get("firmware"):
                first["firmware"] = str(version["firmware"])
            if isinstance(info, dict) and isinstance(info.get("nozzle_diameter"), (int, float)):
                first["nozzle_diameter"] = float(info["nozzle_diameter"])
            if first:
                sink.update(StatusDelta(**first))

            known_job: Optional[int] = None
            name: Any = UNSET
            while True:
                status = await self._get(client, "/api/v1/status")
                if not isinstance(status, dict):
                    raise ProtocolError("Unexpected answer from /api/v1/status")
                jid = job_id(status)
                if jid is None:
                    known_job, name = None, UNSET
                elif jid != known_job:
                    job = await self._get(client, "/api/v1/job")
                    name = job_display_name(job) if job is not _NO_CONTENT else UNSET
                    known_job = jid
                    if name is None:
                        name = UNSET
                try:
                    delta = parse_status(status, name)
                except ValueError as exc:
                    raise ProtocolError(str(exc)) from exc
                sink.update(delta)
                await asyncio.sleep(self.next_interval(delta.values.get("state")))
