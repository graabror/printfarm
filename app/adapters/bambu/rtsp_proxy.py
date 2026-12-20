"""A small RTSP proxy between ffmpeg and a Bambu printer's camera (RTSPS, port 322). Security fix, operator
2026-12-11 ("Ja, rett det først"; docs/features/camera-addon.md, decision 4).

ffmpeg used to get ``rtsps://bblp:<access code>@<printer>:322/...``. It does not check the printer's certificate, so
the code went to whatever answered on that address, and the code stood in ffmpeg's command line, where other users
on the machine can read it. Now:

- The app makes the TLS connection to the printer itself and checks the certificate against the printer's stored
  fingerprint, as for MQTT and port 6000 (``open_upstream``).
- ffmpeg gets ``rtsp://127.0.0.1:<port>/<token>/streaming/live/1``: a port on the loopback, a random token that is
  no secret worth having, and no access code. Only one connection is taken, and only with the token, and the first
  request must come within 5 s. What is left: a local user who reads the token from the process list and connects
  before ffmpeg gets the camera's picture, never the code; the still then fails and is tried again.
- The printer's certificate is checked against the fingerprint printfarm stored from MQTT; the camera never stores
  one (adapter.py, ``_open_camera_rtsps``), so a camera can never change what MQTT trusts.
- The access code travels inside the RTSP requests (``Authorization``), so this is an RTSP proxy, not a TCP relay:
  it rewrites the request addresses to the printer's, answers the printer's 401 challenge itself (Basic or Digest,
  MD5) by sending the same request again with the code and its own new CSeq (mapped back to ffmpeg's), and rewrites the printer's addresses in its answers back
  to the local one. Interleaved RTP (``$`` frames) passes unchanged.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import re
import secrets
from typing import Any, Awaitable, Callable, Dict, Optional, Tuple

from app.adapters.base import CameraError

MAX_HEAD = 16 * 1024
FIRST_REQUEST_S = 5.0
MAX_BODY = 256 * 1024

Streams = Tuple[asyncio.StreamReader, asyncio.StreamWriter]


class ProxyError(Exception):
    pass


def _md5(s: str) -> str:
    return hashlib.md5(s.encode()).hexdigest()  # noqa: S324  RTSP Digest is MD5 by definition


def parse_challenge(value: str) -> Tuple[str, Dict[str, str]]:
    """``Digest realm="x", nonce="y"`` → ("digest", {"realm": "x", "nonce": "y"})."""
    scheme, _, rest = value.strip().partition(" ")
    params = {k.lower(): v for k, v in re.findall(r'(\w+)\s*=\s*"?([^",]*)"?', rest)}
    return scheme.lower(), params


class Auth:
    """Answers the printer's challenge. The code never leaves this object except inside the header it makes."""

    def __init__(self, user: str, password: str) -> None:
        self.user, self.password = user, password
        self.scheme: Optional[str] = None
        self.params: Dict[str, str] = {}
        self.nc = 0

    def challenge(self, values: list) -> bool:
        """Takes the printer's ``WWW-Authenticate`` values; prefers Digest. False when none is understood."""
        got = [parse_challenge(v) for v in values]
        for want in ("digest", "basic"):
            for scheme, params in got:
                if scheme == want and (scheme == "basic" or (params.get("nonce") and params.get("realm") is not None
                                                             and params.get("algorithm", "MD5").upper() == "MD5")):
                    self.scheme, self.params, self.nc = scheme, params, 0
                    return True
        return False

    def header(self, method: str, uri: str) -> Optional[str]:
        if self.scheme == "basic":
            return "Basic " + base64.b64encode(f"{self.user}:{self.password}".encode()).decode()
        if self.scheme != "digest":
            return None
        p = self.params
        ha1 = _md5(f"{self.user}:{p['realm']}:{self.password}")
        ha2 = _md5(f"{method}:{uri}")
        parts = [f'username="{self.user}"', f'realm="{p["realm"]}"', f'nonce="{p["nonce"]}"', f'uri="{uri}"']
        if "auth" in [q.strip() for q in p.get("qop", "").split(",")]:
            self.nc += 1
            nc, cnonce = f"{self.nc:08x}", secrets.token_hex(8)
            resp = _md5(f"{ha1}:{p['nonce']}:{nc}:{cnonce}:auth:{ha2}")
            parts += ["qop=auth", f"nc={nc}", f'cnonce="{cnonce}"']
        else:
            resp = _md5(f"{ha1}:{p['nonce']}:{ha2}")
        parts.append(f'response="{resp}"')
        if p.get("opaque"):
            parts.append(f'opaque="{p["opaque"]}"')
        return "Digest " + ", ".join(parts)


class Message:
    """An RTSP request or response: the first line, the header lines, the body."""

    def __init__(self, first: str, headers: list, body: bytes) -> None:
        self.first, self.headers, self.body = first, headers, body
        self.retried = False  # sent again with the code after the printer's 401
        self.client_cseq = ""  # ffmpeg's CSeq, put back on the printer's answer

    def get(self, name: str) -> list:
        return [v for k, v in self.headers if k.lower() == name.lower()]

    def drop(self, name: str) -> None:
        self.headers = [(k, v) for k, v in self.headers if k.lower() != name.lower()]

    def set(self, name: str, value: str) -> None:
        self.drop(name)
        self.headers.append((name, value))

    def encode(self) -> bytes:
        self.drop("Content-Length")
        lines = [self.first] + [f"{k}: {v}" for k, v in self.headers]
        if self.body:
            lines.append(f"Content-Length: {len(self.body)}")
        return ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1") + self.body


async def read_message(reader: asyncio.StreamReader, first: bytes = b"") -> Message:
    head = first + await reader.readuntil(b"\r\n\r\n")
    if len(head) > MAX_HEAD:
        raise ProxyError("header too large")
    text = head.decode("latin-1").split("\r\n")
    headers = []
    for line in text[1:]:
        if not line:
            continue
        k, sep, v = line.partition(":")
        if not sep:
            raise ProxyError("bad header")
        headers.append((k.strip(), v.strip()))
    msg = Message(text[0], headers, b"")
    n = msg.get("Content-Length")
    size = int(n[0]) if n and n[0].isdigit() else 0
    if size > MAX_BODY:
        raise ProxyError("body too large")
    msg.body = await reader.readexactly(size) if size else b""
    return msg


async def read_frame(reader: asyncio.StreamReader) -> bytes:
    """An interleaved frame after its ``$``: channel, length, data. Returned whole, with the ``$``."""
    head = await reader.readexactly(3)
    return b"$" + head + await reader.readexactly(int.from_bytes(head[1:3], "big"))


class RtspProxy:
    """``async with RtspProxy(open_upstream, host, port, user, code) as url:`` gives the address for ffmpeg."""

    def __init__(self, open_upstream: Callable[[], Awaitable[Streams]], host: str, port: int, user: str,
                 password: str) -> None:
        self.open_upstream = open_upstream
        self.remote = f"rtsps://{host}:{port}"
        self.auth = Auth(user, password)
        self.token = secrets.token_hex(16)
        self.local = ""
        self.error: Optional[BaseException] = None  # what went wrong upstream (for example the certificate)
        self._server: Any = None
        self._taken = False
        self._cseq = 0  # the CSeq numbers the proxy gives its requests to the printer
        self._tasks: set = set()

    async def __aenter__(self) -> str:
        self._server = await asyncio.start_server(self._accept, "127.0.0.1", 0)
        port = self._server.sockets[0].getsockname()[1]
        self.local = f"rtsp://127.0.0.1:{port}/{self.token}"
        return f"{self.local}/streaming/live/1"

    async def __aexit__(self, *exc: Any) -> None:
        self._server.close()
        for t in list(self._tasks):
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        await self._server.wait_closed()

    # --- addresses --------------------------------------------------------------------------------------------
    def to_remote(self, uri: str) -> Optional[str]:
        """The local address with the token → the printer's. Anything else is refused (None)."""
        if uri == self.local or uri.startswith(self.local + "/"):
            return self.remote + uri[len(self.local):]
        return None

    def to_local(self, data: bytes) -> bytes:
        """The printer's addresses in an answer (Content-Base, the SDP's a=control) → the local one."""
        return re.sub(rb"rtsps?://[^/\s\"';]+(?=[/\s\"';]|$)", self.local.encode(), data)

    # --- the connection -----------------------------------------------------------------------------------------
    async def _accept(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        if task is not None:
            self._tasks.add(task)
        up_w = None
        try:
            if self._taken:  # one connection: ffmpeg's
                return
            first = await asyncio.wait_for(read_message(reader), FIRST_REQUEST_S)
            if self._request_uri(first) is None:  # without the token: refused, and the slot stays free
                writer.write(b"RTSP/1.0 404 Not Found\r\nCSeq: " + (first.get("CSeq") or ["0"])[0].encode() + b"\r\n\r\n")
                return
            if self._taken:
                return
            self._taken = True
            try:
                up_r, up_w = await self.open_upstream()
            except Exception as exc:  # noqa: BLE001  the certificate or the connection: kept for the caller
                self.error = exc
                return
            pending: Dict[str, Message] = {}
            await self._send(first, up_w, pending)
            back = asyncio.ensure_future(self._from_printer(up_r, up_w, writer, pending))
            self._tasks.add(back)
            try:
                while True:
                    b = await reader.readexactly(1)
                    if b == b"$":
                        up_w.write(await read_frame(reader))
                    else:
                        msg = await read_message(reader, b)
                        if self._request_uri(msg) is None:
                            return
                        await self._send(msg, up_w, pending)
                    await up_w.drain()
            finally:
                back.cancel()
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, asyncio.TimeoutError, ConnectionError,
                ProxyError, OSError):
            return
        finally:
            writer.close()
            if up_w is not None:
                up_w.close()

    def _request_uri(self, msg: Message) -> Optional[str]:
        parts = msg.first.split(" ")
        if len(parts) != 3 or not parts[2].startswith("RTSP/"):
            return None
        return self.to_remote(parts[1])

    async def _send(self, msg: Message, up_w: asyncio.StreamWriter, pending: Dict[str, Message]) -> None:
        method, uri, version = msg.first.split(" ")
        remote = self.to_remote(uri)
        assert remote is not None
        msg.first = f"{method} {remote} {version}"
        msg.drop("Authorization")  # ffmpeg has no code; never pass on one it made up
        h = self.auth.header(method, remote)
        if h:
            msg.headers.append(("Authorization", h))
        msg.client_cseq = (msg.get("CSeq") or [""])[0]
        self._to_printer(msg, up_w, pending)
        await up_w.drain()

    def _to_printer(self, msg: Message, up_w: asyncio.StreamWriter, pending: Dict[str, Message]) -> None:
        """Each request to the printer gets the proxy's own next CSeq, also when it is sent again after a 401."""
        self._cseq += 1
        msg.set("CSeq", str(self._cseq))
        pending[str(self._cseq)] = msg
        up_w.write(msg.encode())

    async def _from_printer(self, up_r: asyncio.StreamReader, up_w: asyncio.StreamWriter,
                            writer: asyncio.StreamWriter, pending: Dict[str, Message]) -> None:
        try:
            while True:
                b = await up_r.readexactly(1)
                if b == b"$":
                    writer.write(await read_frame(up_r))
                    await writer.drain()
                    continue
                msg = await read_message(up_r, b)
                cseq = (msg.get("CSeq") or [""])[0]
                req = pending.pop(cseq, None)
                if " 401 " in msg.first + " " and req is not None and not req.retried \
                        and self.auth.challenge(msg.get("WWW-Authenticate")):
                    req.retried = True
                    method, remote, _version = req.first.split(" ")
                    req.set("Authorization", self.auth.header(method, remote) or "")
                    self._to_printer(req, up_w, pending)
                    await up_w.drain()
                    continue
                if " 401 " in msg.first + " " and self.error is None:
                    self.error = CameraError("camera.err.auth")  # the printer refused the access code
                if req is not None:
                    msg.set("CSeq", req.client_cseq)
                msg.drop("WWW-Authenticate")
                msg.headers = [(k, self.to_local(v.encode("latin-1")).decode("latin-1")) for k, v in msg.headers]
                msg.body = self.to_local(msg.body)
                writer.write(msg.encode())
                await writer.drain()
        except (asyncio.IncompleteReadError, asyncio.LimitOverrunError, ConnectionError, ProxyError, OSError):
            writer.close()
