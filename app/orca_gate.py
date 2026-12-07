"""The gate in front of the full OrcaSlicer in the browser (docs/design/orca-gui.md, step B1).

Run as ``python -m app.orca_gate`` in its own container, from the printfarm image. It is the only way in to the
OrcaSlicer container, which has no login of its own and no port on the host.

- Listens with HTTPS (a self-signed certificate it makes itself: the picture in the browser needs a secure
  context).
- ``/__printfarm/enter?ticket=…`` asks the app whether the ticket is good. "Open OrcaSlicer" in the app made
  it, for one use and a short time. A good ticket gives a session cookie of the gate's own.
- Every other request needs that cookie. Without it the gate answers with one page: open OrcaSlicer from
  printfarm.
- Named sessions are asked about again every minute, so access ends when the account is logged out, removed or
  loses the operator role.

The OrcaSlicer container is not trusted, and it is served from the same host name as the app (another port).
Cookies do not care about ports, so the gate never passes a cookie on to it and never lets it set one, and it
removes the response headers that reach beyond one origin (HSTS, Clear-Site-Data, Alt-Svc).

Only the standard library and ``cryptography`` (already in the image) are used. One request per connection
(``Connection: close``), except an upgraded connection (WebSocket), which is passed through as bytes.
"""
from __future__ import annotations

import asyncio
import datetime
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import secrets
import ssl
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple
from urllib.parse import parse_qs, urlsplit

log = logging.getLogger("orca_gate")

COOKIE = "pf_orca_gate"
OWN_PREFIX = "/__printfarm/"
KEY_HEADER = "X-Printfarm-Gate-Key"
MAX_HEAD = 32 * 1024
HEAD_TIMEOUT_S = 15.0
IDLE_TIMEOUT_S = 120.0  # a plain response that stops coming; an upgraded connection has no limit
MAX_CONNECTIONS = 256
SESSION_TTL_S = 12 * 3600.0
RECHECK_S = 60.0
RECHECK_FAILS = 3  # the app has not answered this many times in a row: named sessions end
CERT_DAYS = 800
CERT_RENEW_DAYS = 30
MIN_KEY = 24

# Never passed on to OrcaSlicer: cookies (the app's session lives on the same host name) and what a proxy sets.
DROP_REQUEST = {"cookie", "expect", "proxy-authorization", "proxy-connection", "forwarded", "x-forwarded-for",
                "x-forwarded-host", "x-forwarded-proto", "x-real-ip", "keep-alive", "te", "trailer"}
# Never passed back to the browser: these reach beyond this one port.
DROP_RESPONSE = {"set-cookie", "set-cookie2", "strict-transport-security", "clear-site-data", "alt-svc",
                 "public-key-pins", "keep-alive"}

PAGE = ("<!doctype html><html lang=\"en\"><meta charset=\"utf-8\"><meta name=\"viewport\" "
        "content=\"width=device-width, initial-scale=1\"><title>OrcaSlicer</title>"
        "<h1>{title}</h1><p>{text}</p></html>")
PAGE_HEADERS = ("Content-Type: text/html; charset=utf-8\r\nCache-Control: no-store\r\n"
                "Content-Security-Policy: default-src 'none'\r\nX-Content-Type-Options: nosniff\r\n"
                "Referrer-Policy: no-referrer\r\nX-Frame-Options: DENY\r\n")


class BadRequest(Exception):
    def __init__(self, status: int, reason: str) -> None:
        self.status, self.reason = status, reason
        super().__init__(reason)


@dataclass
class Head:
    """The first line and the headers of a request or a response, as they were sent."""

    first: str
    headers: List[Tuple[str, str]]

    def get(self, name: str) -> Optional[str]:
        vals = self.all(name)
        return vals[0] if vals else None

    def all(self, name: str) -> List[str]:
        name = name.lower()
        return [v for k, v in self.headers if k.lower() == name]

    def tokens(self, name: str) -> Set[str]:
        return {t.strip().lower() for v in self.all(name) for t in v.split(",") if t.strip()}


def parse_head(raw: bytes) -> Head:
    """Strict parsing: anything unusual is refused, so the gate and OrcaSlicer never read a request differently."""
    try:
        text = raw.decode("latin-1")
    except UnicodeDecodeError:  # pragma: no cover - latin-1 decodes everything
        raise BadRequest(400, "Bad request")
    lines = text.split("\r\n")
    while lines and lines[-1] == "":
        lines.pop()
    if not lines or "\n" in text.replace("\r\n", "") or "\r" in text.replace("\r\n", "") or "\x00" in text:
        raise BadRequest(400, "Bad request")
    headers: List[Tuple[str, str]] = []
    for line in lines[1:]:
        name, sep, value = line.partition(":")
        if not sep or not name or name != name.strip() or any(c in name for c in " \t()<>@,;\\\"/[]?={}"):
            raise BadRequest(400, "Bad request")
        headers.append((name, value.strip()))
    return Head(lines[0], headers)


def request_parts(head: Head) -> Tuple[str, str, int]:
    """Method, target and the length of the body. Refuses what could be read in two ways (request smuggling)."""
    parts = head.first.split(" ")
    if len(parts) != 3 or parts[2] not in ("HTTP/1.1", "HTTP/1.0") or not parts[0].isalpha():
        raise BadRequest(400, "Bad request")
    method, target = parts[0].upper(), parts[1]
    if not target.startswith("/") or method == "CONNECT":
        raise BadRequest(400, "Bad request")
    if head.all("transfer-encoding"):
        raise BadRequest(411, "Length required")
    lengths = head.all("content-length")
    if len(lengths) > 1 or (lengths and not lengths[0].isdigit()):
        raise BadRequest(400, "Bad request")
    if len(head.all("host")) != 1:
        raise BadRequest(400, "Bad request")
    return method, target, int(lengths[0]) if lengths else 0


def cookie_value(head: Head, name: str) -> str:
    for line in head.all("cookie"):
        for part in line.split(";"):
            k, _, v = part.strip().partition("=")
            if k == name:
                return v
    return ""


def same_origin(head: Head, method: str = "GET") -> bool:
    """A request another site makes the browser send is refused, also a WebSocket (cookies follow those too).
    Opening the page itself from another site is let through: the first page after the ticket comes that way.
    """
    origin = head.get("origin")
    if origin is not None:
        return origin.lower() == "https://" + (head.get("host") or "").lower()
    if head.get("sec-fetch-site") != "cross-site":
        return True
    return method == "GET" and head.get("sec-fetch-mode") == "navigate" and not is_upgrade(head)


def is_upgrade(head: Head) -> bool:
    return "upgrade" in head.tokens("connection") and bool(head.get("upgrade"))


def upstream_head(head: Head, client_ip: str) -> bytes:
    upgrade = is_upgrade(head)
    out = [head.first]
    for k, v in head.headers:
        low = k.lower()
        if low in DROP_REQUEST or low == "connection" or (low == "upgrade" and not upgrade):
            continue
        out.append(f"{k}: {v}")
    out.append("Connection: Upgrade" if upgrade else "Connection: close")
    out.append(f"X-Forwarded-For: {client_ip}")
    out.append("X-Forwarded-Proto: https")
    return ("\r\n".join(out) + "\r\n\r\n").encode("latin-1")


def client_head(head: Head) -> Tuple[bytes, bool]:
    """The response head for the browser, and whether the connection was upgraded."""
    parts = head.first.split(" ", 2)
    if len(parts) < 2 or not parts[0].startswith("HTTP/1.") or not parts[1].isdigit():
        raise BadRequest(502, "Bad gateway")
    upgraded = parts[1] == "101"
    out = [head.first]
    for k, v in head.headers:
        low = k.lower()
        if low in DROP_RESPONSE or (low == "connection" and not upgraded):
            continue
        out.append(f"{k}: {v}")
    if not upgraded:
        out.append("Connection: close")
    return ("\r\n".join(out) + "\r\n\r\n").encode("latin-1"), upgraded


def simple_response(status: int, reason: str, title: str, text: str, extra: str = "") -> bytes:
    body = PAGE.format(title=title, text=text).encode("utf-8")
    return (f"HTTP/1.1 {status} {reason}\r\n{PAGE_HEADERS}{extra}Content-Length: {len(body)}\r\n"
            f"Connection: close\r\n\r\n").encode("latin-1") + body


# --- the certificate -----------------------------------------------------------------------
def ensure_certificate(folder: Path, names: List[str], now: Optional[datetime.datetime] = None) -> Tuple[Path, Path, bool]:
    """A self-signed certificate in ``folder``. Made when it is missing or about to run out. Returns the two
    files and whether a new one was made.
    """
    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    now = now or datetime.datetime.now(datetime.timezone.utc)
    cert_file, key_file = folder / "gate-cert.pem", folder / "gate-key.pem"
    if cert_file.is_file() and key_file.is_file():
        try:
            old = x509.load_pem_x509_certificate(cert_file.read_bytes())
            if old.not_valid_after_utc - now > datetime.timedelta(days=CERT_RENEW_DAYS):
                return cert_file, key_file, False
        except ValueError:
            pass
    folder.mkdir(parents=True, exist_ok=True)
    key = ec.generate_private_key(ec.SECP256R1())
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "printfarm OrcaSlicer gate")])
    alt: List[x509.GeneralName] = []
    for n in ["localhost", "127.0.0.1"] + names:
        n = n.strip()
        if not n:
            continue
        try:
            alt.append(x509.IPAddress(ipaddress.ip_address(n)))
        except ValueError:
            alt.append(x509.DNSName(n))
    cert = (x509.CertificateBuilder().subject_name(subject).issuer_name(subject).public_key(key.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=CERT_DAYS))
            .add_extension(x509.SubjectAlternativeName(alt), critical=False)
            .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
            .add_extension(x509.ExtendedKeyUsage([x509.oid.ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
            .sign(key, hashes.SHA256()))
    tmp = key_file.with_suffix(".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                  serialization.NoEncryption()))
    os.replace(tmp, key_file)
    cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    return cert_file, key_file, True


# --- the gate ------------------------------------------------------------------------------
@dataclass
class GateSession:
    ref: str  # the app's name for it: "s:<hash of the app session>" or "a:<device>"
    user: str
    expires: float
    tasks: Set["asyncio.Task[Any]"] = field(default_factory=set)


@dataclass
class GateConfig:
    key: str
    app_url: str = "http://printfarm:8000"
    upstream: Tuple[str, int] = ("orca-gui", 3000)
    listen: Tuple[str, int] = ("0.0.0.0", 8443)
    data: Path = Path("/data")
    names: List[str] = field(default_factory=list)

    @classmethod
    def from_env(cls, env: Optional[Dict[str, str]] = None) -> "GateConfig":
        env = dict(os.environ if env is None else env)
        key = env.get("PRINTFARM_ORCA_GATE_KEY", "").strip()
        if len(key) < MIN_KEY:
            raise SystemExit("orca-gate: PRINTFARM_ORCA_GATE_KEY is missing or shorter than "
                             f"{MIN_KEY} characters. Set the same long random value for the app and the gate "
                             "in printfarm.env (docs/operations/docker.md).")

        def pair(name: str, default: str) -> Tuple[str, int]:
            host, _, port = env.get(name, default).rpartition(":")
            if not host or not port.isdigit():
                raise SystemExit(f"orca-gate: {name} must be host:port")
            return host, int(port)
        return cls(key=key, app_url=env.get("ORCA_GATE_APP", "http://printfarm:8000").rstrip("/"),
                   upstream=pair("ORCA_GATE_UPSTREAM", "orca-gui:3000"),
                   listen=pair("ORCA_GATE_LISTEN", "0.0.0.0:8443"),
                   data=Path(env.get("ORCA_GATE_DATA", "/data")),
                   names=[n for n in env.get("ORCA_GATE_NAMES", "").split(",") if n.strip()])


class Gate:
    def __init__(self, cfg: GateConfig, *, clock: Any = time.monotonic) -> None:
        self.cfg = cfg
        self.clock = clock
        self.sessions: Dict[str, GateSession] = {}  # hash of the cookie value -> session
        self.open = 0
        self.fails = 0

    # --- the app -------------------------------------------------------------
    def _ask_sync(self, path: str, body: Dict[str, Any]) -> Dict[str, Any]:
        req = urllib.request.Request(self.cfg.app_url + path, data=json.dumps(body).encode("utf-8"), method="POST",
                                     headers={"Content-Type": "application/json", KEY_HEADER: self.cfg.key})
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))  # never through a proxy
        with opener.open(req, timeout=5) as r:
            data = json.loads(r.read(65536).decode("utf-8"))
        if not isinstance(data, dict):
            raise ValueError("unexpected answer")
        return data

    async def ask(self, path: str, body: Dict[str, Any]) -> Dict[str, Any]:
        return await asyncio.to_thread(self._ask_sync, path, body)

    # --- sessions ------------------------------------------------------------
    @staticmethod
    def _h(value: str) -> str:
        return hashlib.sha256(value.encode("utf-8")).hexdigest()

    def session_for(self, head: Head) -> Optional[GateSession]:
        raw = cookie_value(head, COOKIE)
        if not raw or len(raw) > 128:
            return None
        s = self.sessions.get(self._h(raw))
        if s is None:
            return None
        if s.expires <= self.clock():
            self.drop(self._h(raw))
            return None
        return s

    def drop(self, key: str) -> None:
        s = self.sessions.pop(key, None)
        if s is not None:
            for t in list(s.tasks):
                t.cancel()

    async def enter(self, ticket: str) -> Optional[str]:
        """A good ticket gives the value of a new session cookie."""
        if not ticket or len(ticket) > 128:
            return None
        try:
            ans = await self.ask("/internal/orca-gate/redeem", {"ticket": ticket})
        except (OSError, ValueError, urllib.error.URLError) as exc:
            log.warning("the app did not answer about a ticket: %s", type(exc).__name__)
            return None
        if ans.get("ok") is not True or not isinstance(ans.get("ref"), str):
            return None
        value = secrets.token_urlsafe(32)
        self.sessions[self._h(value)] = GateSession(ref=ans["ref"], user=str(ans.get("user", "")),
                                                    expires=self.clock() + SESSION_TTL_S)
        log.info("opened for %s", ans.get("user", "?"))
        return value

    async def recheck_once(self) -> None:
        now = self.clock()
        for k in [k for k, s in self.sessions.items() if s.expires <= now]:
            self.drop(k)
        named = {s.ref for s in self.sessions.values() if s.ref.startswith("s:")}
        if not named:
            self.fails = 0
            return
        try:
            ans = await self.ask("/internal/orca-gate/check", {"refs": sorted(named)})
            alive = set(ans.get("alive") or [])
            self.fails = 0
        except (OSError, ValueError, urllib.error.URLError) as exc:
            self.fails += 1
            log.warning("the app did not answer about open sessions (%d): %s", self.fails, type(exc).__name__)
            if self.fails < RECHECK_FAILS:
                return
            alive = set()
        for k in [k for k, s in self.sessions.items() if s.ref.startswith("s:") and s.ref not in alive]:
            log.info("closed for %s", self.sessions[k].user)
            self.drop(k)

    async def recheck_forever(self) -> None:
        while True:
            await asyncio.sleep(RECHECK_S)
            try:
                await self.recheck_once()
            except Exception:  # the loop must not stop
                log.exception("recheck failed")

    # --- one connection ------------------------------------------------------
    async def handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if self.open >= MAX_CONNECTIONS:
            writer.close()
            return
        self.open += 1
        up_writer: Optional[asyncio.StreamWriter] = None
        session: Optional[GateSession] = None
        task = asyncio.current_task()
        try:
            try:
                raw = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), HEAD_TIMEOUT_S)
                head = parse_head(raw)
                method, target, length = request_parts(head)
            except (asyncio.IncompleteReadError, asyncio.TimeoutError, ConnectionError):
                return
            except asyncio.LimitOverrunError:
                writer.write(simple_response(431, "Request Header Fields Too Large", "Request too large", ""))
                return
            except BadRequest as exc:
                writer.write(simple_response(exc.status, exc.reason, exc.reason, ""))
                return
            if target.startswith(OWN_PREFIX):
                writer.write(await self.own(method, target))
                return
            session = self.session_for(head)
            if session is None:
                writer.write(simple_response(
                    403, "Forbidden", "Open OrcaSlicer from printfarm",
                    "This OrcaSlicer follows printfarm's login. Open it with the button "
                    "&quot;Open OrcaSlicer&quot; on the Files page in printfarm."))
                return
            if not same_origin(head, method):
                writer.write(simple_response(403, "Forbidden", "Refused", "The request came from another site."))
                return
            if task is not None:
                session.tasks.add(task)
            peer = writer.get_extra_info("peername")
            try:
                up_reader, up_writer = await asyncio.wait_for(
                    asyncio.open_connection(*self.cfg.upstream, limit=MAX_HEAD), 10)
            except (OSError, asyncio.TimeoutError):
                writer.write(simple_response(502, "Bad Gateway", "OrcaSlicer is not answering",
                                             "It may still be starting. Try again in a moment."))
                return
            up_writer.write(upstream_head(head, str(peer[0]) if peer else "?"))
            await self._copy_exact(reader, up_writer, length)
            await up_writer.drain()
            try:
                raw = await asyncio.wait_for(up_reader.readuntil(b"\r\n\r\n"), IDLE_TIMEOUT_S)
                out, upgraded = client_head(parse_head(raw))
            except (asyncio.IncompleteReadError, asyncio.TimeoutError, asyncio.LimitOverrunError, BadRequest,
                    ConnectionError):
                writer.write(simple_response(502, "Bad Gateway", "OrcaSlicer gave no answer", ""))
                return
            writer.write(out)
            await writer.drain()
            if upgraded:
                await self._pipe_both(reader, writer, up_reader, up_writer)
            else:
                await self._pipe(up_reader, writer, IDLE_TIMEOUT_S)
        except (ConnectionError, asyncio.CancelledError, ssl.SSLError, OSError):
            pass
        finally:
            self.open -= 1
            if session is not None and task is not None:
                session.tasks.discard(task)
            for w in (up_writer, writer):
                if w is None:
                    continue
                try:
                    if w is writer:
                        await asyncio.wait_for(w.drain(), 5)
                    w.close()
                except Exception:
                    pass

    async def own(self, method: str, target: str) -> bytes:
        parts = urlsplit(target)
        if parts.path == OWN_PREFIX + "enter" and method == "GET":
            ticket = (parse_qs(parts.query).get("ticket") or [""])[0]
            value = await self.enter(ticket)
            if value is None:
                return simple_response(403, "Forbidden", "Open OrcaSlicer from printfarm again",
                                       "The link was used already or is too old. Go back to printfarm and press "
                                       "&quot;Open OrcaSlicer&quot; once more.")
            cookie = (f"Set-Cookie: {COOKIE}={value}; Path=/; Max-Age={int(SESSION_TTL_S)}; Secure; HttpOnly; "
                      "SameSite=Lax\r\n")
            return simple_response(303, "See Other", "OrcaSlicer", "Opening…", extra=cookie + "Location: /\r\n")
        if parts.path == OWN_PREFIX + "health" and method in ("GET", "HEAD"):
            return simple_response(200, "OK", "OK", "")
        return simple_response(404, "Not Found", "Not found", "")

    @staticmethod
    async def _copy_exact(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, n: int) -> None:
        while n > 0:
            chunk = await asyncio.wait_for(reader.read(min(65536, n)), IDLE_TIMEOUT_S)
            if not chunk:
                raise ConnectionError("body cut short")
            writer.write(chunk)
            await writer.drain()
            n -= len(chunk)

    @staticmethod
    async def _pipe(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, idle: Optional[float]) -> None:
        while True:
            chunk = await (asyncio.wait_for(reader.read(65536), idle) if idle else reader.read(65536))
            if not chunk:
                return
            writer.write(chunk)
            await writer.drain()

    async def _pipe_both(self, a_reader: asyncio.StreamReader, a_writer: asyncio.StreamWriter,
                         b_reader: asyncio.StreamReader, b_writer: asyncio.StreamWriter) -> None:
        one = asyncio.ensure_future(self._pipe(a_reader, b_writer, None))
        two = asyncio.ensure_future(self._pipe(b_reader, a_writer, None))
        try:
            await asyncio.wait({one, two}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in (one, two):
                t.cancel()
            await asyncio.gather(one, two, return_exceptions=True)


def tls_context(cert: Path, key: Path) -> ssl.SSLContext:
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.minimum_version = ssl.TLSVersion.TLSv1_2
    ctx.set_alpn_protocols(["http/1.1"])
    ctx.load_cert_chain(str(cert), str(key))
    return ctx


async def serve(cfg: GateConfig) -> None:
    cert, key, made = ensure_certificate(cfg.data, cfg.names)
    if made:
        log.info("made a new self-signed certificate in %s", cfg.data)
    try:
        ctx = tls_context(cert, key)
    except (ssl.SSLError, OSError):
        # The two files do not belong together (for example a stop between writing them). Make a new pair.
        log.warning("the certificate and its key did not load: making a new pair")
        cert.unlink(missing_ok=True)
        cert, key, _ = ensure_certificate(cfg.data, cfg.names)
        ctx = tls_context(cert, key)
    gate = Gate(cfg)
    server = await asyncio.start_server(gate.handle, cfg.listen[0], cfg.listen[1], ssl=ctx, limit=MAX_HEAD,
                                        ssl_handshake_timeout=10)
    log.info("listening on %s:%d, OrcaSlicer at %s:%d, the app at %s", *cfg.listen, *cfg.upstream, cfg.app_url)

    async def renew() -> None:
        while True:
            await asyncio.sleep(24 * 3600)
            try:
                c, k, new = ensure_certificate(cfg.data, cfg.names)
                if new:
                    ctx.load_cert_chain(str(c), str(k))
                    log.info("renewed the certificate")
            except Exception:
                log.exception("could not renew the certificate")
    extra = [asyncio.ensure_future(gate.recheck_forever()), asyncio.ensure_future(renew())]
    try:
        async with server:
            await server.serve_forever()
    finally:
        for t in extra:
            t.cancel()


def check(cfg_env: Optional[Dict[str, str]] = None) -> int:
    """The container's health check: the gate answers on its own page."""
    env = dict(os.environ if cfg_env is None else cfg_env)
    port = env.get("ORCA_GATE_LISTEN", "0.0.0.0:8443").rpartition(":")[2]
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE  # our own self-signed certificate, on this machine
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=ctx))
        opener.open(f"https://127.0.0.1:{port}{OWN_PREFIX}health", timeout=4)
    except Exception as exc:
        print(exc)
        return 1
    return 0


def main(argv: Optional[List[str]] = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["--check"]:
        return check()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
    cfg = GateConfig.from_env()
    try:
        asyncio.run(serve(cfg))
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
