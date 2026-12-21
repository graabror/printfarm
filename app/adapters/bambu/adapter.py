"""Bambu Lab LAN adapter: status over MQTT/TLS, transfer over FTPS and start over MQTT.

Requires LAN mode and Developer Mode on the printer (VERIFY per model/firmware). Login: user name ``bblp``,
password = the access code from the printer's screen. The printer's certificate is self-signed; instead we
verify the SHA-256 fingerprint against the one stored on the first connection (trust on first use).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import secrets
import ssl
import struct
from typing import Any, AsyncIterator, Callable, Dict, List, Optional, Tuple

from app.ffmpeg import find as find_ffmpeg, live_args, read_mpjpeg
from app.i18n import Msg
from app.adapters.base import (
    CameraError,
    ControlRejected,
    ControlUncertain,
    AuthenticationError,
    Capabilities,
    CertificateMismatch,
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
from app.models import CAMERA_JPEG, CAMERA_RTSPS, camera_kind
from app.adapters.bambu import ftps, mqtt
from app.adapters.bambu.rtsp_proxy import RtspProxy
from app.adapters.bambu.codec import (
    SDCARD_URL_TEMPLATE,
    BambuStatusParser,
    command_echo,
    get_version,
    mapping_covers,
    needs_nozzle_mapping,
    nozzle_mapping_request,
    light_control,
    print_control,
    project_file,
    pushall,
    speed_control,
)

log = logging.getLogger("printfarm.bambu")

DEFAULT_PORT = 8883
USERNAME = "bblp"


class FingerprintStore:
    """Interface to the stored fingerprint (database in the app, memory in tests)."""

    def __init__(self, get: Callable[[], Optional[str]], set_: Callable[[str], None]) -> None:
        self.get = get
        self.set = set_


def split_host(host: str, default_port: int) -> Tuple[str, int]:
    if host.count(":") == 1:
        h, p = host.split(":")
        return h, int(p)
    return host, default_port


def fingerprint(der: bytes) -> str:
    return ":".join(f"{b:02X}" for b in hashlib.sha256(der).digest())


_TLS: Optional[ssl.SSLContext] = None


def tls_context() -> ssl.SSLContext:
    """One context for every Bambu connection: making one loads the system's settings each time, and 1000
    printers reconnecting made 1000 of them (performance review 2026-12-09, N4). It holds no per-printer state:
    the certificate is checked against the printer's own fingerprint after the handshake."""
    global _TLS
    if _TLS is None:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE  # self-signed; replaced by the fingerprint check
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        _TLS = ctx
    return _TLS


class BambuLanAdapter(PrinterAdapter):
    def __init__(
        self,
        config: PrinterConfig,
        access_code: str,
        fingerprints: FingerprintStore,
        *,
        keepalive_s: int = 20,
        connect_timeout_s: float = 10.0,
        pushall_interval_s: float = 300.0,
        start_ack_timeout_s: float = 10.0,
        ftps_port: int = ftps.DEFAULT_PORT,
        url_template: str = SDCARD_URL_TEMPLATE,
        ftps_context: Optional[ssl.SSLContext] = None,
    ) -> None:
        super().__init__(config)
        if not config.serial:
            raise ValueError("Bambu printer is missing the serial number")
        self._access_code = access_code
        self._fingerprints = fingerprints
        self.keepalive_s = keepalive_s
        self.connect_timeout_s = connect_timeout_s
        self.pushall_interval_s = pushall_interval_s
        self.start_ack_timeout_s = start_ack_timeout_s
        self.ftps_port = ftps_port
        self.url_template = url_template
        self._ftps_context = ftps_context
        self._writer: Optional[asyncio.StreamWriter] = None
        # Active session: sender and pending commands (sequence_id → answer). None without a session.
        self._send: Optional[Callable[[dict], "asyncio.Future"]] = None
        self._pending: Dict[str, "asyncio.Future[dict]"] = {}
        self._start_seq = 0
        # The objects on the plate of the last files read for their image (statistics, operator 2026-12-21)
        self._plate_objects: Dict[Tuple[Optional[str], Optional[str], Optional[int]], Optional[int]] = {}

    def capabilities(self) -> Capabilities:
        return Capabilities(
            upload=True,
            start=True,
            storage_media=("sdcard",),
            file_formats=(".gcode.3mf",),
            feeder_setups=("external", "ams"),
            control=("pause", "resume", "stop"),
            camera=camera_kind("bambu", self.config.model) is not None,
            extra={"partial_updates": True, "protocol": "mqtt-tls", "tuning": ("light", "speed"), "files": True},
        )

    # --- transfer and start ------------------------------------------------
    # R5 (2026-11-24): retries on drops on weak Wi-Fi. Applies only to the transfer, never the start, and only
    # to errors where the file was not left half-written (an aborted transfer is deleted by ftps.upload).
    # Login, certificate and "already exists with another size" are not retried.
    upload_retries = 2
    upload_retry_delay_s = 5.0
    RETRY_KEYS = ("upload.err.broken", "upload.err.ftps", "upload.err.size_deleted")

    def _retryable(self, exc: Exception) -> bool:
        if isinstance(exc, PrinterUnreachable):
            return True
        arg = exc.args[0] if exc.args else None
        return isinstance(exc, UploadFailed) and isinstance(arg, Msg) and arg.key in self.RETRY_KEYS

    async def upload(self, local_path: str, remote_name: str) -> RemoteFile:
        host, _ = split_host(self.config.host or "", DEFAULT_PORT)
        attempt = 0
        while True:
            try:
                size, existed = await asyncio.to_thread(
                    ftps.upload, host, self.ftps_port, self._access_code, self._fingerprints.get(), fingerprint,
                    local_path, remote_name, context=self._ftps_context,
                )
                break
            except (UploadFailed, PrinterUnreachable) as exc:
                if attempt >= self.upload_retries or not self._retryable(exc):
                    raise
                attempt += 1
                log.warning("Printer %s: the transfer broke (%s), retry %d of %d in %.0f s", self.config.id,
                            type(exc).__name__, attempt, self.upload_retries, self.upload_retry_delay_s)
                await asyncio.sleep(self.upload_retry_delay_s)
        return RemoteFile(storage="sdcard", name=remote_name, display_name=remote_name, size=size, existed=existed)

    async def start(self, spec: StartSpec) -> None:
        send = self._send
        if send is None:
            raise StartRejected(Msg("start.err.not_sent"))
        if not (spec.plate_param and spec.gcode_md5 and spec.feeder):
            raise StartRejected(Msg("start.err.incomplete"))
        self._start_seq += 1
        seq = f"pf{secrets.token_hex(3)}{self._start_seq}"
        nozzle_map = None
        if needs_nozzle_mapping(self.config.model, spec.filaments):
            nozzle_map = await self._nozzle_mapping(spec, f"{seq}n")
        try:
            # Job name on the screen and in the status: the file name without extension, which contains the
            # marker.
            subtask = spec.remote.name[: -len(".gcode.3mf")] if spec.remote.name.endswith(".gcode.3mf") else spec.remote.name
            if spec.marker not in subtask:
                subtask = spec.marker
            payload = project_file(seq, name=spec.remote.name, subtask_name=subtask,
                                   plate_param=spec.plate_param, md5=spec.gcode_md5, feeder=spec.feeder,
                                   url_template=self.url_template, slots=spec.slots,
                                   model=self.config.model, timelapse=spec.timelapse,
                                   nozzle_mapping=nozzle_map)
        except ValueError as exc:
            raise StartRejected(str(exc)) from exc
        fut: "asyncio.Future[dict]" = asyncio.get_event_loop().create_future()
        self._pending[seq] = fut
        try:
            try:
                await send(payload)
            except (ConnectionError, OSError) as exc:
                raise StartUncertain(Msg("start.err.broken_sending", error=type(exc).__name__)) from exc
            try:
                echo = await asyncio.wait_for(asyncio.shield(fut), self.start_ack_timeout_s)
            except asyncio.TimeoutError as exc:
                raise StartUncertain(Msg("start.err.no_ack")) from exc
        finally:
            self._pending.pop(seq, None)
        if echo.get("lost"):
            raise StartUncertain(Msg("start.err.lost_before_ack"))
        if echo.get("result") == "success":
            return
        if echo.get("result") in ("fail", "failed", "error"):
            if str(echo.get("reason") or "").upper() == "ERROR STATE":
                # The printer cannot take the command in its present state; H2C answers so while it loads
                # filament (ams_status 263, 2026-12-11), and to a pause when idle.
                raise StartRejected(Msg("start.err.error_state"))
            raise StartRejected(Msg("start.err.rejected_reason", reason=echo.get("reason") or "-"))
        raise StartUncertain(Msg("start.err.unclear", result=echo.get("result")))

    async def _nozzle_mapping(self, spec: StartSpec, seq: str) -> List[int]:
        """H2C, right extruder: ask the printer which nozzle each filament gets, before the start. Nothing has
        been started when this fails, so every failure is a refusal (docs/features/two-extruders.md).
        """
        send = self._send
        if send is None:
            raise StartRejected(Msg("start.err.not_sent"))
        if not spec.nozzle_inventory:
            raise StartRejected(Msg("start.err.nozzles_unknown"))
        sources: Dict[int, str] = {}
        if spec.slots:
            sources = {int(r.filament): str(r.source) for r in spec.slots if r.source}
        elif spec.feeder:
            sources = {int(f["id"]): spec.feeder for f in spec.filaments if isinstance(f, dict) and f.get("id")}
        payload = nozzle_mapping_request(seq, filaments=spec.filaments, sources=sources,
                                         inventory=spec.nozzle_inventory)
        fut: "asyncio.Future[dict]" = asyncio.get_event_loop().create_future()
        self._pending[seq] = fut
        try:
            try:
                await send(payload)
            except (ConnectionError, OSError) as exc:
                raise StartRejected(Msg("start.err.nozzle_map_failed", reason=type(exc).__name__)) from exc
            try:
                reply = await asyncio.wait_for(asyncio.shield(fut), self.start_ack_timeout_s)
            except asyncio.TimeoutError as exc:
                raise StartRejected(Msg("start.err.nozzle_map_failed", reason="-")) from exc
        finally:
            self._pending.pop(seq, None)
        if reply.get("lost"):
            raise StartRejected(Msg("start.err.nozzle_map_failed", reason="-"))
        mapping = reply.get("mapping")
        if reply.get("result") != "success" or not mapping_covers(mapping, spec.filaments):
            raise StartRejected(Msg("start.err.nozzle_map_failed",
                                    reason=reply.get("reason") or reply.get("result") or "-"))
        return list(mapping)

    async def send_control(self, action: str, job_name: Optional[str] = None) -> None:
        """Pause, resume or cancel. An echo with ``result`` is an acknowledgement; the effect is read from
        ``gcode_state``.
        """
        send = self._send
        if send is None:
            raise ControlRejected(Msg("control.err.not_sent"))
        try:
            self._start_seq += 1
            seq = f"pf{secrets.token_hex(3)}{self._start_seq}"
            payload = print_control(seq, action)
        except ValueError as exc:
            raise ControlRejected(Msg("control.err.unknown")) from exc
        fut: "asyncio.Future[dict]" = asyncio.get_event_loop().create_future()
        self._pending[seq] = fut
        try:
            try:
                await send(payload)
            except (ConnectionError, OSError) as exc:
                raise ControlUncertain(Msg("control.err.broken", error=type(exc).__name__)) from exc
            try:
                echo = await asyncio.wait_for(asyncio.shield(fut), self.start_ack_timeout_s)
            except asyncio.TimeoutError as exc:
                raise ControlUncertain(Msg("control.err.no_ack")) from exc
        finally:
            self._pending.pop(seq, None)
        if echo.get("lost"):
            raise ControlUncertain(Msg("control.err.no_ack"))
        if echo.get("result") in ("fail", "failed", "error"):
            raise ControlRejected(Msg("control.err.rejected", reason=echo.get("reason") or "-"))
        # "success" or a missing result: acknowledged. The effect is decided by the status
        # (docs/features/tiles-and-control.md).

    async def send_tuning(self, kind: str, value: Any) -> None:
        """K9: chamber light (``light``, bool) or speed level (``speed``, 1–4). An acknowledgement is not an
        effect.
        """
        send = self._send
        if send is None:
            raise ControlRejected(Msg("control.err.not_sent"))
        self._start_seq += 1
        seq = f"pf{secrets.token_hex(3)}{self._start_seq}"
        try:
            if kind == "light":
                nodes = ("chamber_light", "chamber_light2") if self.config.model in ("H2S", "H2D", "H2C") else ("chamber_light",)
                payloads = light_control(seq, bool(value), nodes)
            elif kind == "speed":
                payloads = [speed_control(seq, int(value))]
            else:
                raise ValueError(kind)
        except (TypeError, ValueError) as exc:
            raise ControlRejected(Msg("control.err.unknown")) from exc
        fut: "asyncio.Future[dict]" = asyncio.get_event_loop().create_future()
        self._pending[seq] = fut
        try:
            try:
                for payload in payloads:
                    await send(payload)
            except (ConnectionError, OSError) as exc:
                raise ControlUncertain(Msg("control.err.broken", error=type(exc).__name__)) from exc
            try:
                echo = await asyncio.wait_for(asyncio.shield(fut), self.start_ack_timeout_s)
            except asyncio.TimeoutError as exc:
                raise ControlUncertain(Msg("control.err.no_ack")) from exc
        finally:
            self._pending.pop(seq, None)
        if echo.get("result") in ("fail", "failed", "error"):
            raise ControlRejected(Msg("control.err.rejected", reason=echo.get("reason") or "-"))

    # --- files on the printer (K11) ----------------------------------------------------------
    async def list_files(self) -> List[Dict[str, Any]]:
        """The print files in the root of the memory card. Read only."""
        import datetime
        host, _ = split_host(self.config.host or "", DEFAULT_PORT)
        return await asyncio.to_thread(
            ftps.list_files, host, self.ftps_port, self._access_code, self._fingerprints.get(), fingerprint,
            this_year=datetime.date.today().year, context=self._ftps_context)

    async def download_file(self, name: str, dest: str, max_bytes: int,
                            progress: Optional[Callable[[int, Optional[int]], None]] = None) -> int:
        """Copy a file from the memory card to ``dest``. Read only (SIZE and RETR)."""
        host, _ = split_host(self.config.host or "", DEFAULT_PORT)
        return await asyncio.to_thread(
            ftps.download, host, self.ftps_port, self._access_code, self._fingerprints.get(), fingerprint,
            name, dest, max_bytes=max_bytes, context=self._ftps_context, progress=progress)

    @property
    def report_topic(self) -> str:
        return f"device/{self.config.serial}/report"

    # --- kamera (fase 5, OpenBambuAPI video.md) -----------------------------------------------
    camera_port_jpeg = 6000
    camera_port_rtsps = 322
    camera_timeout_s = 8.0

    async def job_thumbnail(self, job_file: Optional[str], job_name: Optional[str],
                            plate: Optional[int]) -> Optional[bytes]:
        """The plate image from the 3mf file on the printer (K1). Read only over FTPS."""
        candidates = ftps.thumb_candidates(job_file, job_name)
        if not candidates:
            return None
        host, _ = split_host(self.config.host or "", DEFAULT_PORT)
        png, objects = await asyncio.to_thread(
            ftps.fetch_plate, host, self.ftps_port, self._access_code, self._fingerprints.get(), fingerprint,
            candidates, plate, context=self._ftps_context,
        )
        if len(self._plate_objects) >= 16:
            self._plate_objects.pop(next(iter(self._plate_objects)))
        self._plate_objects[(job_file, job_name, plate)] = objects
        return png

    def job_objects(self, job_file: Optional[str], job_name: Optional[str], plate: Optional[int]) -> Optional[int]:
        """The objects on the plate, read with the image by ``job_thumbnail`` (no read of its own)."""
        return self._plate_objects.get((job_file, job_name, plate))

    async def camera_snapshot(self) -> Tuple[bytes, str]:
        kind = camera_kind("bambu", self.config.model)
        if kind == CAMERA_JPEG:
            return await self._camera_jpeg(), "image/jpeg"
        if kind == CAMERA_RTSPS:
            return await self._camera_rtsps(), "image/jpeg"
        return await super().camera_snapshot()

    def camera_auth_packet(self) -> bytes:
        """80 bytes: four little-endian integers (0x40, 0x3000, 0, 0), then the user name and the access code, 32
        bytes each.
        """
        user, code = USERNAME.encode(), self._access_code.encode()
        if len(code) > 32:
            raise CameraError("camera.err.auth")
        return struct.pack("<IIII", 0x40, 0x3000, 0, 0) + user.ljust(32, b"\0") + code.ljust(32, b"\0")

    async def _open_camera_jpeg(self) -> Tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        """The P1/A1 picture stream over port 6000, signed in. Like the RTSPS camera, it never stores a fingerprint: with
        none from MQTT yet it refuses before it connects, so what answers on port 6000 can never change what MQTT
        trusts."""
        if self._fingerprints.get() is None:
            raise CameraError("camera.err.no_certificate")
        host, _ = split_host(self.config.host or "", DEFAULT_PORT)
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(host, self.camera_port_jpeg, ssl=tls_context(), server_hostname=host),
                self.camera_timeout_s)
        except (OSError, asyncio.TimeoutError, ssl.SSLError) as exc:
            raise CameraError("camera.err.unreachable") from exc
        try:
            try:
                self._check_certificate(writer, store=False)  # MQTT's fingerprint (assumed: one certificate per printer)
            except (CertificateMismatch, ProtocolError) as exc:
                raise CameraError("camera.err.certificate") from exc
            writer.write(self.camera_auth_packet())
            await writer.drain()
        except CameraError:
            writer.close()
            raise
        except (OSError, ssl.SSLError) as exc:
            writer.close()
            raise CameraError("camera.err.unreachable") from exc
        return reader, writer

    async def _read_camera_jpeg(self, reader: asyncio.StreamReader) -> bytes:
        """One picture of the port 6000 stream: a 16-byte header with the size, then the JPEG."""
        try:
            header = await asyncio.wait_for(reader.readexactly(16), self.camera_timeout_s)
            size = struct.unpack("<I", header[:4])[0]
            if not 0 < size <= 4 * 1024 * 1024:
                raise CameraError("camera.err.answer")
            data = await asyncio.wait_for(reader.readexactly(size), self.camera_timeout_s)
        except asyncio.IncompleteReadError as exc:
            raise CameraError("camera.err.auth") from exc  # the printer closes on a wrong access code (assumed)
        except (OSError, asyncio.TimeoutError, ssl.SSLError) as exc:
            raise CameraError("camera.err.unreachable") from exc
        if not (data[:2] == b"\xff\xd8" and data[-2:] == b"\xff\xd9"):
            raise CameraError("camera.err.answer")
        return data

    async def _camera_jpeg(self) -> bytes:
        """One P1/A1 picture over port 6000."""
        reader, writer = await self._open_camera_jpeg()
        try:
            return await self._read_camera_jpeg(reader)
        finally:
            writer.close()

    async def _open_camera_rtsps(self) -> Tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        """The TLS connection to the camera (port 322), with the printer's certificate checked against its stored
        fingerprint, as for MQTT and port 6000 (assumed: one certificate per printer). Security fix 2026-12-11.

        The camera never stores a fingerprint (review L1): with none stored yet it refuses before it connects, so
        whatever answers on port 322 can never change what MQTT trusts."""
        if self._fingerprints.get() is None:
            raise CameraError("camera.err.no_certificate")
        host, _ = split_host(self.config.host or "", DEFAULT_PORT)
        try:
            reader, writer = await asyncio.wait_for(
                asyncio.open_connection(host, self.camera_port_rtsps, ssl=tls_context(), server_hostname=host),
                self.camera_timeout_s)
        except (OSError, asyncio.TimeoutError, ssl.SSLError) as exc:
            raise CameraError("camera.err.unreachable") from exc
        try:
            self._check_certificate(writer, store=False)
        except (CertificateMismatch, ProtocolError) as exc:
            writer.close()
            raise CameraError("camera.err.certificate") from exc
        return reader, writer

    async def _camera_rtsps(self) -> bytes:
        """One image from the RTSPS stream with ffmpeg, through the app's RTSP proxy (rtsp_proxy.py): the app
        checks the printer's certificate and adds the access code itself, so ffmpeg never sees the code and it is
        never in a command line or a log.
        """
        ffmpeg = find_ffmpeg()
        if not ffmpeg:
            raise CameraError("camera.err.no_ffmpeg")
        if self._fingerprints.get() is None:  # no ffmpeg started for a camera that would be refused (review L1)
            raise CameraError("camera.err.no_certificate")
        host, _ = split_host(self.config.host or "", DEFAULT_PORT)
        proxy = RtspProxy(self._open_camera_rtsps, host, self.camera_port_rtsps, USERNAME, self._access_code)
        async with proxy as url:
            proc = await asyncio.create_subprocess_exec(
                ffmpeg, "-hide_banner", "-loglevel", "error", "-rtsp_transport", "tcp", "-i", url,
                "-frames:v", "1", "-f", "image2", "-c:v", "mjpeg", "pipe:1",
                stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            try:
                out, _ = await asyncio.wait_for(proc.communicate(), self.camera_timeout_s + 4)
            except asyncio.TimeoutError as exc:
                proc.kill()
                await proc.wait()
                raise CameraError("camera.err.unreachable") from exc
        if isinstance(proxy.error, CameraError):  # the certificate, the access code, or no answer
            raise proxy.error
        if proc.returncode != 0 or out[:2] != b"\xff\xd8":
            raise CameraError("camera.err.unreachable")
        return out

    # --- live view (docs/features/camera-addon.md, "Live view") ------------------------------------------------
    def camera_live_missing(self) -> Optional[str]:
        kind = camera_kind("bambu", self.config.model)
        if kind == CAMERA_JPEG:
            return None
        if kind == CAMERA_RTSPS:
            return None if find_ffmpeg() else "camera.err.no_ffmpeg"
        return "camera.err.unsupported"

    async def camera_live(self, width: int, fps: float) -> AsyncIterator[bytes]:
        kind = camera_kind("bambu", self.config.model)
        if kind == CAMERA_JPEG:
            source = self._live_jpeg(fps)
        elif kind == CAMERA_RTSPS:
            source = self._live_rtsps(width, fps)
        else:
            raise NotSupported("Live view is not supported for this printer")
        try:
            async for picture in source:
                yield picture
        finally:
            await source.aclose()

    async def _live_jpeg(self, fps: float) -> AsyncIterator[bytes]:
        """P1/A1: the port 6000 pictures as they come, never more than ``fps`` a second (the rest are left out). No
        ffmpeg: the printer sends JPEG already. Not yet tried on a printer."""
        reader, writer = await self._open_camera_jpeg()
        gap, last = 1.0 / max(0.5, fps), 0.0
        loop = asyncio.get_running_loop()
        try:
            while True:
                data = await self._read_camera_jpeg(reader)
                if loop.time() - last >= gap * 0.9:
                    last = loop.time()
                    yield data
        finally:
            writer.close()

    async def _live_rtsps(self, width: int, fps: float) -> AsyncIterator[bytes]:
        """X1, H2, P2S: ffmpeg turns the H.264 into JPEG pictures, reading through the app's RTSP proxy, so the access
        code is never in its command line, and the printer's certificate is checked as for the stills."""
        ffmpeg = find_ffmpeg()
        if not ffmpeg:
            raise CameraError("camera.err.no_ffmpeg")
        if self._fingerprints.get() is None:
            raise CameraError("camera.err.no_certificate")
        host, _ = split_host(self.config.host or "", DEFAULT_PORT)
        proxy = RtspProxy(self._open_camera_rtsps, host, self.camera_port_rtsps, USERNAME, self._access_code)
        async with proxy as url:
            proc = await asyncio.create_subprocess_exec(
                *live_args(ffmpeg, url, width, fps),
                stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL)
            try:
                assert proc.stdout is not None
                async for picture in read_mpjpeg(proc.stdout, self.camera_timeout_s + 4):
                    yield picture
            except (asyncio.TimeoutError, ValueError):
                pass  # no picture in time, or output that is not ffmpeg's: as a stream that ended
            finally:
                if proc.returncode is None:
                    proc.kill()
                await proc.wait()
        if isinstance(proxy.error, CameraError):  # the certificate, the access code, or no answer
            raise proxy.error
        raise CameraError("camera.err.unreachable")  # the stream ended

    @property
    def request_topic(self) -> str:
        return f"device/{self.config.serial}/request"

    async def _open(self) -> Tuple[asyncio.StreamReader, asyncio.StreamWriter]:
        host, port = split_host(self.config.host or "", DEFAULT_PORT)
        try:
            return await asyncio.wait_for(
                asyncio.open_connection(host, port, ssl=tls_context(), server_hostname=host),
                self.connect_timeout_s,
            )
        except (OSError, asyncio.TimeoutError, ssl.SSLError) as exc:
            raise PrinterUnreachable(type(exc).__name__) from exc

    def _check_certificate(self, writer: asyncio.StreamWriter, store: bool = True) -> None:
        ssl_obj = writer.get_extra_info("ssl_object")
        der = ssl_obj.getpeercert(binary_form=True) if ssl_obj else None
        if not der:
            raise ProtocolError("Could not get the printer certificate")
        fp = fingerprint(der)
        known = self._fingerprints.get()
        if known is None and not store:
            raise CertificateMismatch("No stored fingerprint")
        if known is None:
            self._fingerprints.set(fp)
            log.info("Printer %s: certificate stored on first connection", self.config.id)
        elif known != fp:
            raise CertificateMismatch("Fingeravtrykk avviker")

    async def run(self, sink: StatusSink) -> None:
        reader, writer = await self._open()
        self._writer = writer
        pinger: Optional["asyncio.Task[None]"] = None
        try:
            self._check_certificate(writer)
            client_id = "printfarm-" + secrets.token_hex(4)
            writer.write(mqtt.connect(client_id, USERNAME, self._access_code, self.keepalive_s))
            await writer.drain()
            pkt = await self._read(reader, self.connect_timeout_s)
            if pkt.type != mqtt.CONNACK or len(pkt.body) < 2:
                raise ProtocolError("Forventet CONNACK")
            rc = pkt.body[1]
            if rc in (4, 5):
                raise AuthenticationError("CONNACK avvist")
            if rc != 0:
                raise ProtocolError(f"CONNACK returkode {rc}")

            writer.write(mqtt.subscribe(1, self.report_topic, 0))
            await writer.drain()
            pkt = await self._read(reader, self.connect_timeout_s)
            if pkt.type != mqtt.SUBACK or len(pkt.body) < 3 or pkt.body[2] == 0x80:
                # Some firmware versions reject a wrong serial number here.
                raise AuthenticationError("Subscription rejected (wrong serial number?)")

            sink.session_started()
            parser = BambuStatusParser(self.config.model)
            seq = 0
            next_pid = 2

            async def send(payload: dict) -> None:
                nonlocal next_pid
                next_pid = next_pid % 65535 + 1
                # QoS 1: the printer ignores QoS 0 while it is busy (Bambuddy observation).
                writer.write(mqtt.publish(self.request_topic, json.dumps(payload).encode(), 1, next_pid))
                await writer.drain()

            async def request(make) -> None:
                nonlocal seq
                seq += 1
                await send(make(seq))

            await request(get_version)
            await request(pushall)
            self._send = send
            pinger = asyncio.ensure_future(self._keepalive(writer, request))

            while True:
                pkt = await self._read(reader, self.keepalive_s * 1.5)
                if pkt.type == mqtt.PUBLISH:
                    topic, qos, pid, payload = mqtt.parse_publish(pkt)
                    if qos == 1 and pid is not None:
                        writer.write(mqtt.puback(pid))
                    if topic != self.report_topic:
                        continue
                    try:
                        msg = json.loads(payload.decode("utf-8"))
                    except (UnicodeDecodeError, ValueError):
                        log.debug("Printer %s: message that is not JSON ignored", self.config.id)
                        sink.alive()
                        continue
                    echo = command_echo(msg)
                    if echo is not None:
                        fut = self._pending.get(echo["sequence_id"])
                        if fut is not None and not fut.done() and not echo.get("pending"):
                            fut.set_result(echo)
                        sink.alive()
                        continue
                    delta = parser.parse(msg)
                    if delta is not None and delta.values:
                        sink.update(delta)
                    else:
                        sink.alive()
                elif pkt.type == mqtt.PINGRESP:
                    sink.alive()
                elif pkt.type in (mqtt.PUBACK, mqtt.SUBACK):
                    continue
                else:
                    raise ProtocolError(f"Uventet pakketype {pkt.type}")
        except mqtt.MqttError as exc:
            raise ProtocolError(str(exc)) from exc
        except (ConnectionError, OSError) as exc:
            raise PrinterUnreachable(type(exc).__name__) from exc
        finally:
            self._send = None
            for fut in list(self._pending.values()):
                if not fut.done():
                    fut.set_result({"lost": True})
            if pinger:
                pinger.cancel()
            self._writer = None
            writer.close()
            try:
                await asyncio.wait_for(writer.wait_closed(), 2)
            except Exception:
                pass

    async def _read(self, reader: asyncio.StreamReader, timeout: float) -> mqtt.Packet:
        try:
            return await asyncio.wait_for(mqtt.read_packet(reader), timeout)
        except asyncio.TimeoutError as exc:
            raise PrinterUnreachable("Tidsavbrudd") from exc

    async def _keepalive(self, writer: asyncio.StreamWriter, request) -> None:
        loop = asyncio.get_event_loop()
        last_push = loop.time()
        while True:
            await asyncio.sleep(self.keepalive_s)
            writer.write(mqtt.pingreq())
            await writer.drain()
            if loop.time() - last_push >= self.pushall_interval_s:
                last_push = loop.time()
                await request(pushall)

    async def close(self) -> None:
        w = self._writer
        if w is not None:
            try:
                w.write(mqtt.disconnect())
                w.close()
            except Exception:
                pass
