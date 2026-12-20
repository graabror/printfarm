"""The RTSPS camera through the app's RTSP proxy (security fix, operator 2026-12-11; app/adapters/bambu/rtsp_proxy.py):
the printer's certificate is checked as for MQTT and port 6000, the access code goes only to that printer inside
the RTSP requests, and ffmpeg never sees it. A stand-in printer (TLS, Digest or Basic) and a stand-in ffmpeg."""
from __future__ import annotations

import asyncio
import base64
import dataclasses
import datetime
import hashlib
import re
import ssl
import sys
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from app.adapters.base import CameraError
from app.adapters.bambu import adapter as bambu
from app.adapters.bambu.adapter import BambuLanAdapter, fingerprint
from app.adapters.bambu.rtsp_proxy import Auth
from tests.conftest import P1S

CODE = "87654321"
JPEG = b"\xff\xd8" + b"picture" * 10 + b"\xff\xd9"


class Store:
    def __init__(self, fp=None):
        self.fp = fp

    def get(self):
        return self.fp

    def set(self, fp):
        self.fp = fp


def _cert(tmp: Path):
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "01P00TEST")])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
            .serial_number(1).not_valid_before(now - datetime.timedelta(days=1))
            .not_valid_after(now + datetime.timedelta(days=1)).sign(key, hashes.SHA256()))
    (tmp / "cert.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    (tmp / "key.pem").write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                                    serialization.NoEncryption()))
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(tmp / "cert.pem", tmp / "key.pem")
    return ctx, fingerprint(cert.public_bytes(serialization.Encoding.DER))


class Printer:
    """An RTSPS camera like the printer's: every request needs the code (Digest with qop, or Basic)."""

    def __init__(self, scheme="digest"):
        self.scheme = scheme
        self.requests = []
        self.cseqs = []
        self.port = 0

    def _ok_auth(self, method, uri, header):
        if self.scheme == "basic":
            return header == "Basic " + base64.b64encode(f"bblp:{CODE}".encode()).decode()
        if not header.startswith("Digest "):
            return False
        p = dict(re.findall(r'(\w+)="?([^",]*)"?', header[7:]))
        md5 = lambda s: hashlib.md5(s.encode()).hexdigest()  # noqa: E731,S324
        ha1, ha2 = md5(f"{p['username']}:cam:{CODE}"), md5(f"{method}:{p['uri']}")
        want = md5(f"{ha1}:n0nce:{p['nc']}:{p['cnonce']}:auth:{ha2}")
        return p["username"] == "bblp" and p["uri"] == uri and p["response"] == want

    async def handle(self, reader, writer):
        try:
            while True:
                head = (await reader.readuntil(b"\r\n\r\n")).decode()
                lines = head.split("\r\n")
                method, uri, _ = lines[0].split(" ")
                h = {k.lower(): v.strip() for k, _, v in (l.partition(":") for l in lines[1:] if l)}
                self.requests.append((method, uri, h.get("authorization", "")))
                cseq = h.get("cseq", "0")
                self.cseqs.append(cseq)
                if not self._ok_auth(method, uri, h.get("authorization", "")):
                    chal = ('Digest realm="cam", nonce="n0nce", qop="auth"' if self.scheme == "digest"
                            else 'Basic realm="cam"')
                    writer.write(f"RTSP/1.0 401 Unauthorized\r\nCSeq: {cseq}\r\nWWW-Authenticate: {chal}\r\n\r\n".encode())
                elif method == "DESCRIBE":
                    base = f"rtsps://127.0.0.1:{self.port}/streaming/live/1/"
                    sdp = f"v=0\r\nm=video 0 RTP/AVP 96\r\na=control:{base}trackID=1\r\n".encode()
                    writer.write(f"RTSP/1.0 200 OK\r\nCSeq: {cseq}\r\nContent-Base: {base}\r\n"
                                 f"Content-Type: application/sdp\r\nContent-Length: {len(sdp)}\r\n\r\n".encode() + sdp)
                elif method == "PLAY":
                    writer.write(f"RTSP/1.0 200 OK\r\nCSeq: {cseq}\r\nSession: 1\r\n\r\n".encode())
                    writer.write(b"$\x00" + len(JPEG).to_bytes(2, "big") + JPEG)
                else:
                    writer.write(f"RTSP/1.0 200 OK\r\nCSeq: {cseq}\r\nSession: 1\r\n\r\n".encode())
                await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()


FFMPEG = r'''#!PYTHON
# A stand-in for ffmpeg: OPTIONS, DESCRIBE, SETUP (the address from the SDP), PLAY, then the first frame's data
# on standard output. It writes its command line to a file, and stops on anything but 200.
import os, re, socket, sys
open(os.environ["ARGV_FILE"], "w").write("\n".join(sys.argv))
url = sys.argv[sys.argv.index("-i") + 1]
host, port = re.match(r"rtsp://([^:/]+):(\d+)/", url).groups()
s = socket.create_connection((host, int(port)), timeout=5)
f = s.makefile("rb")
def ask(n, method, uri):
    s.sendall(f"{method} {uri} RTSP/1.0\r\nCSeq: {n}\r\nUser-Agent: fake\r\n\r\n".encode())
    head = b""
    while not head.endswith(b"\r\n\r\n"):
        c = f.read(1)
        if not c:  # the proxy closed: like ffmpeg, give up
            sys.exit(1)
        head += c
    text = head.decode()
    if " 200 " not in text.split("\r\n")[0] + " ":
        sys.exit(1)
    m = re.search(r"Content-Length: (\d+)", text)
    return text, f.read(int(m.group(1))) if m else b""
ask(1, "OPTIONS", url)
_, sdp = ask(2, "DESCRIBE", url)
track = re.search(rb"a=control:(\S+)", sdp).group(1).decode()
ask(3, "SETUP", track)
ask(4, "PLAY", url)
assert f.read(1) == b"$"
f.read(1)
n = int.from_bytes(f.read(2), "big")
sys.stdout.buffer.write(f.read(n))
'''


async def _setup(tmp_path, monkeypatch, scheme="digest", stored=None):
    ctx, fp = _cert(tmp_path)
    printer = Printer(scheme)
    server = await asyncio.start_server(printer.handle, "127.0.0.1", 0, ssl=ctx)
    printer.port = server.sockets[0].getsockname()[1]
    ff = tmp_path / "ffmpeg"
    ff.write_text(FFMPEG.replace("PYTHON", sys.executable))
    ff.chmod(0o755)
    monkeypatch.setenv("PRINTFARM_FFMPEG", str(ff))
    monkeypatch.setenv("ARGV_FILE", str(tmp_path / "argv"))
    cfg = dataclasses.replace(P1S, model="X1C", transport="bambu_lan", host="127.0.0.1", serial="01P00TEST")
    a = BambuLanAdapter(cfg, CODE, Store(fp if stored == "same" else stored))
    a.camera_port_rtsps = printer.port
    return a, printer, server, fp


@pytest.mark.anyio
@pytest.mark.parametrize("scheme", ["digest", "basic"])
async def test_the_still_comes_through_the_proxy_and_ffmpeg_never_sees_the_code(tmp_path, monkeypatch, scheme):
    a, printer, server, fp = await _setup(tmp_path, monkeypatch, scheme, stored="same")
    async with server:
        data, mime = await a.camera_snapshot()
    assert data == JPEG and mime == "image/jpeg"
    argv = (tmp_path / "argv").read_text()
    assert CODE not in argv and "bblp" not in argv and "rtsps" not in argv
    assert re.search(r"-i\nrtsp://127\.0\.0\.1:\d+/[0-9a-f]{32}/streaming/live/1\n", argv)
    # The printer got its own addresses, and every request it answered had the code
    methods = [m for m, _, auth in printer.requests if auth]
    assert methods == ["OPTIONS", "DESCRIBE", "SETUP", "PLAY"]
    assert all(uri.startswith(f"rtsps://127.0.0.1:{printer.port}/streaming/live/1") for _, uri, _ in printer.requests)
    assert printer.requests[0][2] == ""  # the first one is sent without: the code only goes after its challenge
    # N1: every request to the printer has its own CSeq, the one sent again after the 401 too
    assert len(set(printer.cseqs)) == len(printer.cseqs) == len(printer.requests)


@pytest.mark.anyio
async def test_a_printer_with_another_certificate_never_gets_the_code(tmp_path, monkeypatch):
    a, printer, server, fp = await _setup(tmp_path, monkeypatch, stored="AA:" * 31 + "AA")
    async with server:
        with pytest.raises(CameraError, match="certificate"):
            await a.camera_snapshot()
    assert printer.requests == []  # not one request, so no code, reached what answered


@pytest.mark.anyio
async def test_the_camera_never_stores_a_certificate(tmp_path, monkeypatch):
    """Review L1: with no fingerprint from MQTT yet, the camera refuses before it connects, so whatever answers on
    port 322 can never change what MQTT trusts."""
    a, printer, server, fp = await _setup(tmp_path, monkeypatch, stored=None)
    async with server:
        with pytest.raises(CameraError, match="no_certificate"):
            await a.camera_snapshot()
    assert printer.requests == [] and a._fingerprints.get() is None
    assert not (tmp_path / "argv").exists()  # ffmpeg was not even started


@pytest.mark.anyio
async def test_the_proxy_takes_only_ffmpeg_with_its_token(tmp_path, monkeypatch):
    import app.adapters.bambu.rtsp_proxy as rp
    from app.adapters.bambu.rtsp_proxy import RtspProxy
    opened = []

    async def never():
        opened.append(1)
        raise OSError("no printer here")
    async with RtspProxy(never, "192.0.2.9", 322, "bblp", CODE) as url:
        port = int(re.search(r":(\d+)/", url).group(1))
        r, w = await asyncio.open_connection("127.0.0.1", port)
        w.write(f"OPTIONS rtsp://127.0.0.1:{port}/streaming/live/1 RTSP/1.0\r\nCSeq: 1\r\n\r\n".encode())
        await w.drain()
        assert (await r.read()).startswith(b"RTSP/1.0 404")  # without the token: nothing reaches the printer
        w.close()
        # Review L2: a request without the token, or none at all, does not take the slot
        monkeypatch.setattr(rp, "FIRST_REQUEST_S", 0.2)
        r2, w2 = await asyncio.open_connection("127.0.0.1", port)
        assert await r2.read() == b""  # silent: closed after the time limit
        w2.close()
        r3, w3 = await asyncio.open_connection("127.0.0.1", port)
        w3.write(f"OPTIONS {url} RTSP/1.0\r\nCSeq: 1\r\n\r\n".encode())
        await w3.drain()
        try:
            await r3.read()
        except ConnectionResetError:
            pass
        w3.close()
        assert opened == [1]  # ffmpeg's request still got through
        r4, w4 = await asyncio.open_connection("127.0.0.1", port)
        w4.write(f"OPTIONS {url} RTSP/1.0\r\nCSeq: 1\r\n\r\n".encode())
        await w4.drain()
        try:
            assert await r4.read() == b""  # one connection only
        except ConnectionResetError:
            pass
        w4.close()
    assert opened == [1]


def test_addresses_without_a_path_are_rewritten_too():
    from app.adapters.bambu.rtsp_proxy import RtspProxy
    px = RtspProxy(None, "192.0.2.9", 322, "bblp", CODE)
    px.local = "rtsp://127.0.0.1:1/tok"
    assert px.to_local(b"Content-Base: rtsps://192.0.2.9:322") == b"Content-Base: rtsp://127.0.0.1:1/tok"
    assert px.to_local(b'a=control:rtsps://192.0.2.9:322/x\r\n') == b"a=control:rtsp://127.0.0.1:1/tok/x\r\n"


def test_digest_answer_follows_rfc_2617():
    a = Auth("Mufasa", "Circle Of Life")
    assert a.challenge(['Digest realm="testrealm@host.com", qop="auth,auth-int", nonce="dcd98b7102dd2f0e8b11d0f600bfb0c093", '
                        'opaque="5ccc069c403ebaf9f0171e9517f40e41"'])
    import app.adapters.bambu.rtsp_proxy as rp
    rp_token = rp.secrets.token_hex
    rp.secrets.token_hex = lambda n: "0a4f113b"
    try:
        h = a.header("GET", "/dir/index.html")
    finally:
        rp.secrets.token_hex = rp_token
    assert 'response="6629fae49393a05397450978507c4ef1"' in h and "nc=00000001" in h  # the RFC's own example
    assert not Auth("u", "p").challenge(['Digest realm="x", nonce="y", algorithm="SHA-256"'])  # not understood: refused


@pytest.mark.anyio
async def test_a_wrong_access_code_is_named_for_the_still_and_the_live_view(tmp_path, monkeypatch):
    """Tried on an H2S (2026-12-20): the camera refused the code and the page said "not answering"."""
    from app.adapters.base import CameraError
    a, printer, server, fp = await _setup(tmp_path, monkeypatch, "digest", stored="same")
    a._access_code = "00000000"
    async with server:
        with pytest.raises(CameraError) as exc:
            await a.camera_snapshot()
        assert str(exc.value) == "camera.err.auth"
        with pytest.raises(CameraError) as exc:
            async for _ in a.camera_live(1280, 5):
                pass
        assert str(exc.value) == "camera.err.auth"
