"""Adapter contract between the app and a printer.

An adapter owns transport, authentication and model-specific details. The app sees only normalised
``StatusDelta``s and typed errors.

Transfer and start (milestone 3) are two separate operations. A confirmed transfer is never a start, and an
acknowledged start answer is never an observed start: that is decided only by status from the printer (see
``app.domain.jobs``).
"""
from __future__ import annotations

import abc
from dataclasses import dataclass, field
from typing import Any, AsyncIterator, Callable, Dict, List, Optional, Protocol, Tuple

from app.domain.status import StatusDelta


class AdapterError(Exception):
    """Base error. The message must never contain secrets."""


class AuthenticationError(AdapterError):
    """The printer rejected the login (wrong access code / password)."""


class PrinterUnreachable(AdapterError):
    """No contact, a timeout or the connection was broken."""


class ProtocolError(AdapterError):
    """The printer answered with something the adapter cannot interpret."""


class CertificateMismatch(AdapterError):
    """The printer's TLS certificate has changed since registration. Requires approval by an admin."""


class NotSupported(AdapterError):
    """The operation is not supported (yet) for this adapter/model."""


class CameraError(AdapterError):
    """The image could not be fetched. The message is an i18n key (camera.err.*)."""


class UploadFailed(AdapterError):
    """The transfer was not completed or could not be confirmed. The file cannot be started."""


class StartRejected(AdapterError):
    """The printer explicitly rejected the start request. The print has certainly not started."""


class StartUncertain(AdapterError):
    """The request may have reached the printer, but the answer is missing or unclear.

    The outcome must be reconciled against the printer status before a new start can be sent.
    """


class ControlRejected(AdapterError):
    """The printer explicitly rejected pause, resume or cancel (for example 409 or ``result: fail``)."""


class ControlUncertain(AdapterError):
    """The answer to pause, resume or cancel is missing. The effect is decided by the printer's status."""


CONTROL_ACTIONS = ("pause", "resume", "stop")


@dataclass(frozen=True)
class RemoteFile:
    """A file as the printer itself has confirmed it after the transfer."""

    storage: str  # "sdcard" | "usb" | ...
    name: str  # the name the printer uses (for example an 8.3 name on Prusa USB)
    display_name: str  # the name we sent, with the job marker
    size: int
    existed: bool = False  # the same content was already on the printer; nothing was sent


@dataclass(frozen=True)
class StartSpec:
    """Everything the adapter needs to request a start. Made by the job service, not by the operator."""

    remote: RemoteFile
    marker: str  # unique job marker; must be found again in the printer's job name at an observed start
    plate_param: Optional[str] = None  # Bambu: "Metadata/plate_1.gcode"
    gcode_md5: Optional[str] = None  # Bambu
    feeder: Optional[str] = None  # Bambu: "external" | "ams:0".."ams:15"
    slots: Optional[Tuple[Any, ...]] = None  # Bambu, flerfilament: SlotRow per filament (app/domain/slots.py)
    timelapse: bool = False  # Bambu: record a timelapse of this print (ticked in the print dialog)
    # Two extruders (H2C): the file's filaments with side, nozzle and flow type, and the printer's nozzles
    # (status "nozzle_inventory"), for the nozzle mapping before the start (docs/features/two-extruders.md).
    filaments: Tuple[Dict[str, Any], ...] = ()
    nozzle_inventory: Tuple[Dict[str, Any], ...] = ()


@dataclass(frozen=True)
class Capabilities:
    status: bool = True
    upload: bool = False
    start: bool = False
    storage_media: Tuple[str, ...] = ()
    file_formats: Tuple[str, ...] = ()
    feeder_setups: Tuple[str, ...] = ()
    # Control of a running print (docs/features/tiles-and-control.md): a subset of CONTROL_ACTIONS.
    control: Tuple[str, ...] = ()
    camera: bool = False  # still image from the printer's camera (phase 5)
    # Model-specific additions (for example the tool choice on H2C) without changing the contract.
    extra: Dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class PrinterConfig:
    id: str
    name: str
    vendor: str  # "bambu" | "prusa"
    model: str  # f.eks. "P1S", "CORE One"
    transport: str  # "sim" now; "bambu_lan" / "prusalink" from M2
    stale_after_s: float
    host: Optional[str] = None
    serial: Optional[str] = None  # Bambu: needed for the MQTT topics. Masked in display/log.
    scenario: Optional[str] = None  # kun simulator
    secret_ref: Optional[str] = None  # points to a secret, never the value itself
    feeder: Optional[str] = None  # Bambu: "external" | "ams:N"; Prusa: "single". None = not set
    # Placement (display): rack id, place in the rack and short name (for example "1-01"). Does not affect the
    # connection.
    rack_id: Optional[str] = None
    position: Optional[int] = None
    level: Optional[int] = None  # the shelf in the rack, 1 = the bottom one; None = the rack has no levels
    short_name: Optional[str] = None
    # Read only: the app never sends files or start commands to the printer (for example production).
    read_only: bool = False


class StatusSink(Protocol):
    def session_started(self) -> None:
        """The transport is up and authenticated. Fields from the previous session are discarded."""

    def update(self, delta: StatusDelta) -> None:
        """Partial or full status update."""

    def alive(self) -> None:
        """The transport has proven that the session is alive (for example MQTT PINGRESP) without new status.

        Used only by protocols where the printer sends changes (deltas): as long as the session is alive, the
        last merged status is current.
        """


class PrinterAdapter(abc.ABC):
    def __init__(self, config: PrinterConfig) -> None:
        self.config = config

    @abc.abstractmethod
    def capabilities(self) -> Capabilities: ...

    @abc.abstractmethod
    async def run(self, sink: StatusSink) -> None:
        """Hold one session. Returns or raises when the session ends.

        Raises ``AuthenticationError`` or ``PrinterUnreachable`` on known errors. Reconnection and backoff are
        controlled by the caller.
        """

    async def close(self) -> None:
        return None

    # --- Transfer and start (milestone 3) -----------------------------------
    async def upload(self, local_path: str, remote_name: str) -> RemoteFile:
        """Transfer the file and confirm the size at the printer. Never overwrites.

        If ``remote_name`` already exists with the same size, it is the same content (the name has part of the
        file's SHA-256). It is accepted without a new send, and ``existed`` is set. Another size:
        ``UploadFailed``. Raises ``UploadFailed`` if the file cannot be confirmed complete.
        """
        raise NotSupported("Transfer is not supported for this printer")

    async def start(self, spec: StartSpec) -> None:
        """Ask the printer to start the file. Returns when the printer has acknowledged the request.

        An acknowledgement is not a start. Raises ``StartRejected`` on an explicit refusal and
        ``StartUncertain`` when the outcome is unknown (timeout, drop, unclear answer).
        """
        raise NotSupported("Start is not supported for this printer")

    # --- Control of a running print (docs/features/tiles-and-control.md) ---------------
    async def send_control(self, action: str, job_name: Optional[str] = None) -> None:
        """Send pause, resume or cancel. Returns when the printer has acknowledged.

        An acknowledgement is not an effect: that is read from the printer's status. ``job_name`` is the job
        the app shows; adapters that address a specific job (PrusaLink) send nothing if it does not match.
        Raises ``ControlRejected`` on a refusal and ``ControlUncertain`` when the answer is missing.
        """
        raise NotSupported("Control is not supported for this printer")

    async def send_tuning(self, kind: str, value: Any) -> None:
        """K9: a setting during operation (``light``: bool, ``speed``: 1–4). Returns when the printer has
        acknowledged.

        The effect is read from the status (``lights``, ``speed_level``). Raises ``ControlRejected`` /
        ``ControlUncertain``.
        """
        raise NotSupported("The setting is not supported for this printer")

    async def list_files(self) -> List[Dict[str, Any]]:
        """K11: the print files on the printer: ``{name, display?, size?, mtime?}``. Read only."""
        raise NotSupported("The file list is not supported for this printer")

    async def download_file(self, name: str, dest: str, max_bytes: int,
                            progress: Optional[Callable[[int, Optional[int]], None]] = None) -> int:
        """K11: copy a file from the printer to ``dest`` and return the number of bytes. Read only.
        ``progress(fetched, total)`` is called along the way; total is None when the printer does not give the
        size.
        """
        raise NotSupported("Download is not supported for this printer")

    async def job_thumbnail(self, job_file: Optional[str], job_name: Optional[str],
                            plate: Optional[int]) -> Optional[bytes]:
        """The PNG image of the file the printer is printing now (K1), or None. Reads only; changes nothing on
        the printer.
        """
        raise NotSupported("The file image is not supported for this printer")

    def job_objects(self, job_file: Optional[str], job_name: Optional[str], plate: Optional[int]) -> Optional[int]:
        """The objects on the plate of the file ``job_thumbnail`` read last for this job, or None. Never reads
        anything of its own (statistics, operator 2026-12-21)."""
        return None

    async def camera_snapshot(self) -> Tuple[bytes, str]:
        """One still image from the camera: (data, MIME type). Raises ``CameraError`` or ``NotSupported``."""
        raise NotSupported("Camera is not supported for this printer")

    def camera_live_missing(self) -> Optional[str]:
        """Why this printer has no live view (an i18n key, ``camera.err.*``), or None when it has one
        (docs/features/camera-addon.md, "Live view")."""
        return "camera.err.unsupported"

    def camera_live(self, width: int, fps: float) -> AsyncIterator[bytes]:
        """The live view: JPEG pictures, at most ``width`` pixels wide and ``fps`` per second, until the caller stops
        reading. Raises ``CameraError`` or ``NotSupported`` when it cannot start or the stream breaks."""
        raise NotSupported("Live view is not supported for this printer")
