"""Fake Bambu printer: TLS MQTT broker on 127.0.0.1 with a self-signed certificate.

Behaves like the printer's built-in broker as far as we need: login with ``bblp``/access code, subscription to
the report topic, answers to pushall/get_version, PINGREQ and disconnects. Used only in tests.
"""
from __future__ import annotations

import asyncio
import datetime
import json
import ssl
from pathlib import Path
from typing import Any, Dict, List, Optional, Set

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from app.adapters.bambu import mqtt

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "bambu"


def fixture(name: str) -> Dict[str, Any]:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def make_cert(directory: Path, cn: str) -> ssl.SSLContext:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
    now = datetime.datetime.now(datetime.timezone.utc)
    cert = (
        x509.CertificateBuilder().subject_name(name).issuer_name(name).public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=30))
        .sign(key, hashes.SHA256())
    )
    cert_path, key_path = directory / f"{cn}.crt", directory / f"{cn}.key"
    cert_path.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_path.write_bytes(key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                                           serialization.NoEncryption()))
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(str(cert_path), str(key_path))
    return ctx


class FakeBambuPrinter:
    def __init__(self, tmp: Path, serial: str = "TESTSERIAL00001", access_code: str = "TESTCODE") -> None:
        self.tmp = tmp
        self.serial = serial
        self.access_code = access_code
        self.reject_auth = False
        self.reject_subscribe = False
        self.answer_ping = True
        self.full_status: Dict[str, Any] = fixture("p1s_push_full.json")
        self.version: Dict[str, Any] = fixture("p1s_get_version.json")
        self.requests: List[Dict[str, Any]] = []  # {"qos": int, "payload": dict}
        # project_file: success | fail | silent (no echo) | drop (disconnect after receipt)
        self.project_file_mode = "success"
        self.start_on_project_file = True
        # get_auto_nozzle_mapping (H2C): success (reply with ``nozzle_mapping``) | fail | silent (no reply)
        self.nozzle_map_mode = "success"
        self.nozzle_mapping: List[int] = [16, 1] + [-1] * 30
        self.connects = 0
        self.port = 0
        self._cert_n = 0
        self._ctx: Optional[ssl.SSLContext] = None
        self._server: Optional[asyncio.AbstractServer] = None
        self._writers: Set[asyncio.StreamWriter] = set()
        self._subscribed: Set[asyncio.StreamWriter] = set()

    @property
    def host(self) -> str:
        return f"127.0.0.1:{self.port}"

    @property
    def report_topic(self) -> str:
        return f"device/{self.serial}/report"

    async def start(self, new_cert: bool = False) -> None:
        if new_cert or self._ctx is None:
            self._cert_n += 1
            self._ctx = make_cert(self.tmp, f"fake-bambu-{self._cert_n}")
        ctx = self._ctx
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", self.port, ssl=ctx)
        self.port = self._server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        await self.drop()
        if self._server:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    async def rotate_cert(self) -> None:
        await self.stop()
        await self.start(new_cert=True)

    async def drop(self) -> None:
        for w in list(self._writers):
            w.close()
        self._writers.clear()
        self._subscribed.clear()

    def send(self, msg: Dict[str, Any]) -> None:
        data = mqtt.publish(self.report_topic, json.dumps(msg).encode(), 0)
        for w in list(self._subscribed):
            w.write(data)

    @property
    def connected(self) -> bool:
        return bool(self._subscribed)

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._writers.add(writer)
        try:
            pkt = await mqtt.read_packet(reader)
            if pkt.type != mqtt.CONNECT:
                return
            self.connects += 1
            _cid, user, pw, _ka = mqtt.parse_connect(pkt.body)
            if self.reject_auth or user != "bblp" or pw != self.access_code:
                writer.write(mqtt.connack(5))
                await writer.drain()
                return
            writer.write(mqtt.connack(0))
            while True:
                pkt = await mqtt.read_packet(reader)
                if pkt.type == mqtt.SUBSCRIBE:
                    pid, topic, _q = mqtt.parse_subscribe(pkt.body)
                    ok = not self.reject_subscribe and topic == self.report_topic
                    writer.write(mqtt.suback(pid, 0 if ok else 0x80))
                    if ok:
                        self._subscribed.add(writer)
                elif pkt.type == mqtt.PUBLISH:
                    topic, qos, pid, payload = mqtt.parse_publish(pkt)
                    if qos == 1 and pid is not None:
                        writer.write(mqtt.puback(pid))
                    body = json.loads(payload)
                    self.requests.append({"qos": qos, "topic": topic, "payload": body})
                    if "pushing" in body and body["pushing"].get("command") == "pushall":
                        writer.write(mqtt.publish(self.report_topic, json.dumps(self.full_status).encode(), 0))
                    if "info" in body and body["info"].get("command") == "get_version":
                        writer.write(mqtt.publish(self.report_topic, json.dumps(self.version).encode(), 0))
                    if body.get("print", {}).get("command") == "get_auto_nozzle_mapping":
                        p = body["print"]
                        if self.nozzle_map_mode in ("success", "fail"):
                            ok = self.nozzle_map_mode == "success"
                            reply = {"print": {"command": "get_auto_nozzle_mapping", "sequence_id": p["sequence_id"],
                                               "result": "success" if ok else "fail", "errno": 0 if ok else 5,
                                               "reason": "" if ok else "no nozzle", "type": "auto",
                                               "mapping": list(self.nozzle_mapping) if ok else []}}
                            writer.write(mqtt.publish(self.report_topic, json.dumps(reply).encode(), 0))
                    if body.get("print", {}).get("command") == "project_file":
                        if self.project_file_mode == "drop":
                            return
                        p = body["print"]
                        if self.project_file_mode == "error_state":  # H2C while it loads filament (2026-12-11)
                            echo = {"print": {**p, "result": "FAIL", "reason": "ERROR STATE", "err_code": 84033549}}
                            writer.write(mqtt.publish(self.report_topic, json.dumps(echo).encode(), 0))
                        if self.project_file_mode in ("success", "fail"):
                            echo = {"print": {**p, "result": self.project_file_mode, "reason": ""}}
                            writer.write(mqtt.publish(self.report_topic, json.dumps(echo).encode(), 0))
                        if self.project_file_mode == "success" and self.start_on_project_file:
                            status = {"print": {"command": "push_status", "gcode_state": "PREPARE",
                                                "subtask_name": p["subtask_name"], "mc_percent": 0}}
                            writer.write(mqtt.publish(self.report_topic, json.dumps(status).encode(), 0))
                elif pkt.type == mqtt.PINGREQ:
                    if self.answer_ping:
                        writer.write(mqtt.pingresp())
                elif pkt.type == mqtt.DISCONNECT:
                    return
                await writer.drain()
        except (ConnectionError, OSError, mqtt.MqttError, asyncio.IncompleteReadError, ssl.SSLError):
            pass
        finally:
            self._writers.discard(writer)
            self._subscribed.discard(writer)
            writer.close()


class FakeBambuFtps:
    """Implicit FTPS server like the printer's (port 990), with the same certificate as the MQTT broker.

        Does not send a TLS close on the data connection, just like the P1S.
        ``truncate`` stores only the first N bytes (partial transfer).
    """

    def __init__(self, ctx: ssl.SSLContext, access_code: str) -> None:
        self.ctx = ctx
        self.access_code = access_code
        self.files: Dict[str, bytes] = {}
        self.truncate: Optional[int] = None
        # Answer after STOR. H2S (fw 01.03.00.00) answers "426 Failure reading network stream" even though the
        # whole file has been received, because the data channel is closed without a TLS close (verified
        # 2026-11-23).
        self.stor_reply = "226 ferdig"
        self.port = 0
        self._server: Optional[asyncio.AbstractServer] = None
        self.retr: list = []  # (name, from byte) per RETR, to check that only parts of the file are read
        self.retr_sent = 0
        self.rest_supported = True  # P1S answers 502 to REST (seen 2026-11-24)

    async def start(self) -> None:
        self._server = await asyncio.start_server(self._handle, "127.0.0.1", 0, ssl=self.ctx)
        self.port = self._server.sockets[0].getsockname()[1]

    async def stop(self) -> None:
        if self._server:
            self._server.close()
            await self._server.wait_closed()

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        def say(line: str) -> None:
            writer.write((line + "\r\n").encode())

        data_conn: "asyncio.Queue" = asyncio.Queue()
        data_server: Optional[asyncio.AbstractServer] = None
        authed = False
        rest = 0
        say("220 fake bambu")
        try:
            while True:
                await writer.drain()
                raw = await reader.readline()
                if not raw:
                    return
                cmd, _, arg = raw.decode().strip().partition(" ")
                cmd = cmd.upper()
                if cmd == "USER":
                    say("331 passord")
                elif cmd == "PASS":
                    authed = arg == self.access_code
                    say("230 ok" if authed else "530 feil")
                elif not authed:
                    say("530 logg inn")
                elif cmd in ("PBSZ", "PROT", "TYPE"):
                    say("200 ok")
                elif cmd == "PASV":
                    async def on_data(r, w):
                        await data_conn.put((r, w))
                    data_server = await asyncio.start_server(on_data, "127.0.0.1", 0, ssl=self.ctx)
                    port = data_server.sockets[0].getsockname()[1]
                    say(f"227 Entering Passive Mode (127,0,0,1,{port >> 8},{port & 255})")
                elif cmd == "SIZE":
                    say(f"213 {len(self.files[arg])}" if arg in self.files else "550 finnes ikke")
                elif cmd == "DELE":
                    self.files.pop(arg, None)
                    say("250 slettet")
                elif cmd == "STOR":
                    say("150 klar")
                    await writer.drain()
                    r, w = await asyncio.wait_for(data_conn.get(), 5)
                    buf = b""
                    while True:
                        try:
                            chunk = await r.read(65536)
                        except (ConnectionError, ssl.SSLError):
                            break
                        if not chunk:
                            break
                        buf += chunk
                    w.transport.abort()  # no TLS close_notify, like the P1S
                    if data_server:
                        data_server.close()
                    self.files[arg] = buf[: self.truncate] if self.truncate is not None else buf
                    say(self.stor_reply)
                elif cmd == "REST":
                    if not self.rest_supported:
                        say("502 Command not implemented")
                        continue
                    rest = int(arg)
                    say("350 ok")
                elif cmd == "RETR":
                    if arg not in self.files:
                        say("550 finnes ikke")
                        continue
                    say("150 sender")
                    await writer.drain()
                    r, w = await asyncio.wait_for(data_conn.get(), 5)
                    self.retr.append((arg, rest))
                    body, rest = self.files[arg][rest:], 0
                    complete = True
                    try:
                        for i in range(0, len(body), 16384):
                            w.write(body[i:i + 16384])
                            await w.drain()
                            self.retr_sent += len(body[i:i + 16384])
                    except (ConnectionError, ssl.SSLError, OSError):
                        complete = False
                    w.transport.abort()
                    if data_server:
                        data_server.close()
                    say("226 ferdig" if complete else "426 avbrutt")
                elif cmd == "QUIT":
                    say("221 ha det")
                    await writer.drain()
                    return
                else:
                    say("502 ikke støttet")
        except (ConnectionError, OSError, asyncio.IncompleteReadError, ssl.SSLError, asyncio.TimeoutError):
            pass
        finally:
            writer.close()
