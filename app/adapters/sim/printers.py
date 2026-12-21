"""Simulated printers at the contract level.

``SimControl`` controls the transport (network down, rejected login, drops, new data). The Bambu simulator
sends partial deltas as the P1 series does; the Prusa simulator sends whole snapshots as polling PrusaLink
gives.
"""
from __future__ import annotations

import asyncio
from typing import Any, AsyncIterator, Dict, List, Optional, Tuple

from pathlib import Path

from app.i18n import Msg
from app.adapters.base import (
    ControlRejected,
    ControlUncertain,
    AuthenticationError,
    CameraError,
    Capabilities,
    PrinterAdapter,
    PrinterConfig,
    PrinterUnreachable,
    RemoteFile,
    StartRejected,
    StartSpec,
    StartUncertain,
    StatusSink,
    UploadFailed,
)
from app.adapters.bambu.codec import needs_nozzle_mapping
from app.domain.status import PrintState, StatusDelta

# Start behaviour for tests and demo:
# ok           – acknowledges and starts printing (job name with marker)
# busy         – rejects because the printer is busy
# lost_started – starts, but the answer is lost (unresolved)
# lost_idle    – the answer is lost, and the printer did not start (unresolved)
# acked_idle   – acknowledges, but never starts
# error_state  – rejects with "ERROR STATE", as H2C does while it loads filament
# nozzle_map_refused – H2C: the printer gives no nozzle for the right extruder (get_auto_nozzle_mapping)
START_MODES = ("ok", "busy", "lost_started", "lost_idle", "acked_idle", "error_state", "nozzle_map_refused")


class SimControl:
    def __init__(self, initial: Optional[Dict[str, Any]] = None) -> None:
        self.reachable = True
        self.reject_auth = False
        self.initial: Dict[str, Any] = dict(initial or {})
        self.connect_attempts = 0
        self.sessions = 0
        self._queue: Optional["asyncio.Queue[Tuple[str, Any]]"] = None
        self.current: Dict[str, Any] = dict(self.initial)
        # Files and start
        self.files: Dict[str, int] = {}
        self.paths: Dict[str, str] = {}  # K11: local copy of uploaded files, for download
        self.printer_files: Dict[str, bytes] = {}  # K11: files that were on the printer already
        self.tuning_requests: list = []
        self.download_delay_s = 0.0
        self.upload_mode = "ok"  # ok | partial | conflict
        self.upload_delay_s = 0.0
        self.start_mode = "ok"
        self.nozzle_map_requests: list = []  # H2C: starts that asked for a nozzle mapping first
        # Called on each start with the job name; a message refuses the start with that reason (scenario
        # "start_failures", docs/design/start-failure-reason.md).
        self.on_start: Optional[Any] = None
        self.start_delay_s = 0.0
        self.start_requests: list = []
        self.start_specs: list = []  # StartSpec per request (multi-filament)
        self.control_requests: list = []
        self.live_opened = 0  # live views of the fake camera running now
        self.live_asked: list = []  # (width, fps) of every live stream opened
        self.control_mode = "ok"  # ok | reject | lost | ignore (acknowledges without effect)
        # The image of the file (K1): None = make an image from the job name, b"" = no image, otherwise these
        # bytes.
        self.job_thumb: Optional[bytes] = None
        self.thumb_requests: list = []
        self.job_objects: Optional[int] = None  # the objects the simulated file gives with its image

    # --- styring ------------------------------------------------------------
    def push(self, **fields: Any) -> None:
        """Send a status message in the active session (ignored without a session, like a lost packet)."""
        self.current.update(fields)
        if self._queue is not None:
            self._queue.put_nowait(("delta", fields))

    def live_progress(self) -> Optional[float]:
        """The progress the fake camera draws: the print's, or None (then the part grows with the clock)."""
        v = self.current.get("progress_pct")
        return float(v) if isinstance(v, (int, float)) else None

    def set_initial(self, **fields: Any) -> None:
        self.initial.update(fields)
        self.current.update(fields)

    def drop(self, *, reachable: bool = False) -> None:
        """Break the active session. ``reachable=False`` keeps the printer down until ``restore()``."""
        self.reachable = reachable
        if self._queue is not None:
            self._queue.put_nowait(("drop", None))

    def restore(self) -> None:
        self.reachable = True

    def crash(self) -> None:
        """Simuler en uventet feil i adapteren."""
        if self._queue is not None:
            self._queue.put_nowait(("crash", None))

    @property
    def in_session(self) -> bool:
        return self._queue is not None

    # --- used by the adapter -------------------------------------------------
    def _open_session(self) -> "asyncio.Queue[Tuple[str, Any]]":
        self._queue = asyncio.Queue()
        self.sessions += 1
        return self._queue

    def _close_session(self) -> None:
        self._queue = None


def sim_png(seed: str, size: int = 96) -> bytes:
    """A small PNG with a coloured ball on a light background. Only for the simulator and tests."""
    import hashlib
    import math
    import struct
    import zlib
    h = hashlib.sha256(seed.encode()).digest()
    col = bytes((40 + h[0] % 160, 80 + h[1] % 140, 60 + h[2] % 160))
    rows = []
    for y in range(size):
        row = bytearray(b"\x00")
        for x in range(size):
            row += col if math.hypot(x - size / 2, y - size / 2) < size * 0.38 else b"\xe6\xea\xef"
        rows.append(bytes(row))

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(b"".join(rows))) + chunk(b"IEND", b""))


class _SimAdapter(PrinterAdapter):
    connect_delay_s = 0.0

    def __init__(self, config: PrinterConfig, control: SimControl) -> None:
        super().__init__(config)
        self.control = control

    async def run(self, sink: StatusSink) -> None:
        ctl = self.control
        ctl.connect_attempts += 1
        if self.connect_delay_s:
            await asyncio.sleep(self.connect_delay_s)
        if not ctl.reachable:
            raise PrinterUnreachable("simulated: no contact")
        if ctl.reject_auth:
            raise AuthenticationError("simulated: login rejected")
        queue = ctl._open_session()
        try:
            sink.session_started()
            self._emit(sink, dict(ctl.initial), full=True)
            while True:
                kind, payload = await queue.get()
                if kind == "drop":
                    raise PrinterUnreachable("simulert: forbindelse brutt")
                if kind == "crash":
                    raise RuntimeError("simulated unexpected error")
                self._emit(sink, payload, full=False)
        finally:
            ctl._close_session()

    def _emit(self, sink: StatusSink, fields: Dict[str, Any], full: bool) -> None:
        raise NotImplementedError

    storage = "sim"

    def _job_name(self, spec: StartSpec) -> str:
        raise NotImplementedError

    async def upload(self, local_path: str, remote_name: str) -> RemoteFile:
        ctl = self.control
        if not ctl.reachable:
            raise UploadFailed(Msg("upload.err.unreachable"))
        if ctl.upload_delay_s:
            await asyncio.sleep(ctl.upload_delay_s)
        size = Path(local_path).stat().st_size
        ctl.paths[remote_name] = local_path
        if remote_name in ctl.files and ctl.files[remote_name] == size and ctl.upload_mode != "conflict":
            return RemoteFile(storage=self.storage, name=remote_name, display_name=remote_name, size=size, existed=True)
        if ctl.upload_mode == "conflict" or remote_name in ctl.files:
            raise UploadFailed(Msg("upload.err.exists"))
        if ctl.upload_mode == "partial":
            raise UploadFailed(Msg("upload.err.size_deleted"))
        ctl.files[remote_name] = size
        return RemoteFile(storage=self.storage, name=remote_name, display_name=remote_name, size=size)

    async def start(self, spec: StartSpec) -> None:
        ctl = self.control
        ctl.start_requests.append(spec.marker)
        ctl.start_specs.append(spec)  # flerfilament: testene ser hvilke spor starten ba om
        if not ctl.in_session:
            raise StartRejected(Msg("start.err.not_sent"))
        if spec.remote.name not in ctl.files:
            raise StartRejected(Msg("start.err.file_missing"))
        if ctl.start_delay_s:
            await asyncio.sleep(ctl.start_delay_s)
        mode = ctl.start_mode
        if needs_nozzle_mapping(self.config.model, spec.filaments):
            # H2C, right extruder: the nozzle mapping comes before the start (docs/features/two-extruders.md)
            ctl.nozzle_map_requests.append(spec.marker)
            if not spec.nozzle_inventory:
                raise StartRejected(Msg("start.err.nozzles_unknown"))
            if mode == "nozzle_map_refused":
                raise StartRejected(Msg("start.err.nozzle_map_failed", reason="simulated"))
        if mode == "error_state":
            raise StartRejected(Msg("start.err.error_state"))
        if ctl.on_start is not None and mode == "ok":
            refused = ctl.on_start(self._job_name(spec))
            if refused is not None:
                raise StartRejected(refused)
        state = ctl.current.get("state")
        if mode == "busy" or state in (PrintState.PRINTING, PrintState.PREPARING, PrintState.PAUSED):
            raise StartRejected(Msg("start.err.busy"))
        if mode in ("ok", "lost_started"):
            ctl.push(state=PrintState.PRINTING, raw_state="RUNNING", progress_pct=0.0,
                     job_name=self._job_name(spec), errors=[])
        if mode == "acked_idle":  # acknowledged, our name, but stays idle (1-09, 2026-11-28)
            ctl.push(state=PrintState.IDLE, job_name=self._job_name(spec))
        if mode == "acked_failed":  # acknowledged, our name, error during preparation
            ctl.push(state=PrintState.FAILED, job_name=self._job_name(spec))
        if mode in ("lost_started", "lost_idle"):
            raise StartUncertain(Msg("start.err.no_ack"))


    async def send_control(self, action: str, job_name: Optional[str] = None) -> None:
        ctl = self.control
        ctl.control_requests.append(action)
        if not ctl.in_session:
            raise ControlRejected(Msg("control.err.not_sent"))
        if ctl.control_mode == "reject":
            raise ControlRejected(Msg("control.err.rejected", reason="simulert"))
        if ctl.control_mode == "lost":
            raise ControlUncertain(Msg("control.err.no_ack"))
        if ctl.control_mode == "ignore":
            return
        state = ctl.current.get("state")
        if action == "pause" and state in (PrintState.PRINTING, PrintState.PREPARING):
            ctl.push(state=PrintState.PAUSED, raw_state="PAUSE")
        elif action == "resume" and state == PrintState.PAUSED:
            ctl.push(state=PrintState.PRINTING, raw_state="RUNNING", errors=[])
        elif action == "stop" and state in (PrintState.PRINTING, PrintState.PREPARING, PrintState.PAUSED):
            ctl.push(**self._stopped_fields())
        else:
            raise ControlRejected(Msg("control.err.wrong_state"))

    async def list_files(self) -> List[Dict[str, Any]]:
        """K11: the files the simulator has (uploaded by the app, or added by a test)."""
        ctl = self.control
        if not ctl.reachable:
            raise PrinterUnreachable("simulert: utilgjengelig")
        fmt = self.capabilities().file_formats
        names = {n: sz for n, sz in ctl.files.items() if n.lower().endswith(fmt)}
        names.update({n: len(b) for n, b in ctl.printer_files.items()})  # like PrusaLink: also short 8.3 names
        return [{"name": n, "display": n, "size": sz, "mtime": "2026-11-26T08:00"} for n, sz in sorted(names.items())]

    async def download_file(self, name: str, dest: str, max_bytes: int, progress: Any = None) -> int:
        ctl = self.control
        if not ctl.reachable:
            raise PrinterUnreachable("simulert: utilgjengelig")
        if name in ctl.printer_files:
            data = ctl.printer_files[name]
        elif name in ctl.paths and Path(ctl.paths[name]).exists():
            data = Path(ctl.paths[name]).read_bytes()
        else:
            raise FileNotFoundError(name)
        if len(data) > max_bytes:
            raise ValueError("The file is too large")
        half = len(data) // 2
        if progress:
            progress(half, len(data))
        if ctl.download_delay_s:
            await asyncio.sleep(ctl.download_delay_s)
        Path(dest).write_bytes(data)
        if progress:
            progress(len(data), len(data))
        return len(data)

    async def job_thumbnail(self, job_file: Optional[str], job_name: Optional[str],
                            plate: Optional[int]) -> Optional[bytes]:
        """Simulated image of the file: a coloured ball (the colour follows the job name)."""
        if not self.control.reachable:
            raise PrinterUnreachable("simulert: utilgjengelig")
        self.control.thumb_requests.append((job_file, job_name, plate))
        if self.control.job_thumb is not None:
            return self.control.job_thumb or None
        return sim_png(job_name) if job_name else None

    def job_objects(self, job_file: Optional[str], job_name: Optional[str], plate: Optional[int]) -> Optional[int]:
        return self.control.job_objects

    def _stopped_fields(self) -> Dict[str, Any]:
        return {"state": PrintState.STOPPED, "raw_state": "STOPPED"}


class SimBambuAdapter(_SimAdapter):
    async def camera_snapshot(self) -> Tuple[bytes, str]:
        """Simulated camera image: SVG with the printer name and the time (24 h). Fails if the printer is
        unreachable.
        """
        import html
        import time
        if not self.control.reachable:
            raise CameraError("camera.err.unreachable")
        name = html.escape(self.config.name)
        stamp = time.strftime("%H:%M:%S")
        svg = (
            '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 640 360" width="640" height="360">'
            '<rect width="640" height="360" fill="#1c1f24"/>'
            '<rect x="170" y="250" width="300" height="14" rx="3" fill="#4a5059"/>'
            '<rect x="270" y="170" width="100" height="80" rx="6" fill="#d9822b"/>'
            '<rect x="300" y="60" width="40" height="60" rx="4" fill="#8a9099"/>'
            f'<text x="20" y="36" fill="#f2f2f2" font-family="system-ui,sans-serif" font-size="22">{name}</text>'
            f'<text x="620" y="340" fill="#f2f2f2" font-family="system-ui,sans-serif" font-size="18" '
            f'text-anchor="end">SIM {stamp}</text></svg>')
        return svg.encode(), "image/svg+xml"

    def camera_live_missing(self) -> Optional[str]:
        return None

    async def camera_live(self, width: int, fps: float) -> AsyncIterator[bytes]:
        """The fake camera (fake_camera.py): 640 px pictures that move, at ``fps``. Breaks like the printer does when
        it is made unreachable."""
        from app.adapters.sim import fake_camera
        self.control.live_opened += 1
        self.control.live_asked.append((width, fps))
        try:
            while True:
                if not self.control.reachable:
                    raise CameraError("camera.err.unreachable")
                yield fake_camera.frame(progress=self.control.live_progress())
                await asyncio.sleep(1.0 / max(0.5, fps))
        finally:
            self.control.live_opened -= 1

    """Delvise meldinger: bare endrede felt sendes."""

    async def send_tuning(self, kind: str, value: Any) -> None:
        """K9: chamber light and speed level. The effect comes as status, as on the printer."""
        ctl = self.control
        ctl.tuning_requests.append((kind, value))
        if not ctl.in_session:
            raise ControlRejected(Msg("control.err.not_sent"))
        if ctl.control_mode == "reject":
            raise ControlRejected(Msg("control.err.rejected", reason="simulert"))
        if ctl.control_mode == "lost":
            raise ControlUncertain(Msg("control.err.no_ack"))
        if ctl.control_mode == "ignore":
            return
        if kind == "light":
            ctl.push(lights={"chamber": bool(value)})
        elif kind == "speed" and value in (1, 2, 3, 4):
            ctl.push(speed_level=int(value), speed_pct={1: 50, 2: 100, 3: 124, 4: 166}[int(value)])
        else:
            raise ControlRejected(Msg("control.err.wrong_state"))

    def capabilities(self) -> Capabilities:
        return Capabilities(
            upload=True,
            start=True,
            storage_media=("sdcard",),
            file_formats=(".gcode.3mf",),
            feeder_setups=("external", "ams"),
            control=("pause", "resume", "stop"),
            camera=True,
            extra={"simulated": True, "partial_updates": True, "tuning": ("light", "speed"), "files": True},
        )

    storage = "sdcard"

    def _stopped_fields(self) -> Dict[str, Any]:
        return {"state": PrintState.FAILED, "raw_state": "FAILED"}  # like P2S and H2S: cancelled is reported as FAILED

    def _job_name(self, spec: StartSpec) -> str:
        name = spec.remote.name
        return name[: -len(".gcode.3mf")] if name.endswith(".gcode.3mf") else name  # like subtask_name

    def _emit(self, sink: StatusSink, fields: Dict[str, Any], full: bool) -> None:
        if fields:
            sink.update(StatusDelta(**fields))


class SimPrusaAdapter(_SimAdapter):
    """Polling: each message is a whole snapshot of what the printer knows."""

    def capabilities(self) -> Capabilities:
        return Capabilities(
            upload=True,
            start=True,
            storage_media=("usb",),
            file_formats=(".bgcode", ".gcode"),
            feeder_setups=("single",),
            control=("pause", "resume", "stop"),
            extra={"simulated": True, "partial_updates": False, "files": True},
        )

    storage = "usb"

    def _job_name(self, spec: StartSpec) -> str:
        return spec.remote.display_name  # PrusaLink shows display_name

    def __init__(self, config: PrinterConfig, control: SimControl) -> None:
        super().__init__(config, control)
        self._last: Dict[str, Any] = {}

    def _emit(self, sink: StatusSink, fields: Dict[str, Any], full: bool) -> None:
        if full:
            self._last = dict(fields)
        else:
            self._last.update(fields)
        sink.update(StatusDelta(**self._last))
