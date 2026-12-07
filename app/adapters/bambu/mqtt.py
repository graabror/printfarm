"""Minimal MQTT 3.1.1 encoding (OASIS standard) for the small subset Bambu LAN needs.

Our own implementation instead of a thread-based library: everything runs in asyncio, and we have direct
access to the TLS certificate for the fingerprint check. Also used by the tests' fake printer. Supports
CONNECT/CONNACK, SUBSCRIBE/SUBACK, PUBLISH (QoS 0/1), PUBACK, PINGREQ/PINGRESP and DISCONNECT.
"""
from __future__ import annotations

import asyncio
import struct
from dataclasses import dataclass
from typing import Optional, Tuple

CONNECT, CONNACK, PUBLISH, PUBACK = 1, 2, 3, 4
SUBSCRIBE, SUBACK = 8, 9
PINGREQ, PINGRESP, DISCONNECT = 12, 13, 14

MAX_PACKET = 4 * 1024 * 1024  # protection against broken or hostile lengths


class MqttError(Exception):
    pass


@dataclass(frozen=True)
class Packet:
    type: int
    flags: int
    body: bytes


def _str(s: str) -> bytes:
    b = s.encode("utf-8")
    return struct.pack("!H", len(b)) + b


def _read_str(buf: bytes, pos: int) -> Tuple[str, int]:
    if pos + 2 > len(buf):
        raise MqttError("Avkuttet streng")
    (n,) = struct.unpack_from("!H", buf, pos)
    end = pos + 2 + n
    if end > len(buf):
        raise MqttError("Avkuttet streng")
    return buf[pos + 2:end].decode("utf-8"), end


def _remaining_length(n: int) -> bytes:
    out = bytearray()
    while True:
        byte, n = n % 128, n // 128
        out.append(byte | (0x80 if n else 0))
        if not n:
            return bytes(out)


def encode(ptype: int, flags: int, body: bytes = b"") -> bytes:
    return bytes([(ptype << 4) | flags]) + _remaining_length(len(body)) + body


async def read_packet(reader: asyncio.StreamReader, max_len: int = MAX_PACKET) -> Packet:
    try:
        first = await reader.readexactly(1)
        mult, length = 1, 0
        for _ in range(4):
            (b,) = await reader.readexactly(1)
            length += (b & 0x7F) * mult
            if not b & 0x80:
                break
            mult *= 128
        else:
            raise MqttError("Invalid length field")
        if length > max_len:
            raise MqttError("For stor melding")
        body = await reader.readexactly(length) if length else b""
    except asyncio.IncompleteReadError as exc:
        raise ConnectionResetError("Forbindelsen ble lukket") from exc
    return Packet(first[0] >> 4, first[0] & 0x0F, body)


# --- pakker ---------------------------------------------------------------
def connect(client_id: str, username: str, password: str, keepalive: int) -> bytes:
    flags = 0x80 | 0x40 | 0x02  # user name, password, clean session
    body = _str("MQTT") + bytes([4, flags]) + struct.pack("!H", keepalive)
    body += _str(client_id) + _str(username) + _str(password)
    return encode(CONNECT, 0, body)


def parse_connect(body: bytes) -> Tuple[str, Optional[str], Optional[str], int]:
    proto, pos = _read_str(body, 0)
    if proto != "MQTT" or body[pos] != 4:
        raise MqttError("Unknown protocol version")
    flags = body[pos + 1]
    (keepalive,) = struct.unpack_from("!H", body, pos + 2)
    pos += 4
    client_id, pos = _read_str(body, pos)
    user = pw = None
    if flags & 0x80:
        user, pos = _read_str(body, pos)
    if flags & 0x40:
        pw, pos = _read_str(body, pos)
    return client_id, user, pw, keepalive


def connack(rc: int) -> bytes:
    return encode(CONNACK, 0, bytes([0, rc]))


def subscribe(packet_id: int, topic: str, qos: int = 0) -> bytes:
    return encode(SUBSCRIBE, 0x02, struct.pack("!H", packet_id) + _str(topic) + bytes([qos]))


def parse_subscribe(body: bytes) -> Tuple[int, str, int]:
    (pid,) = struct.unpack_from("!H", body, 0)
    topic, pos = _read_str(body, 2)
    return pid, topic, body[pos]


def suback(packet_id: int, rc: int) -> bytes:
    return encode(SUBACK, 0, struct.pack("!H", packet_id) + bytes([rc]))


def publish(topic: str, payload: bytes, qos: int = 0, packet_id: int = 0) -> bytes:
    body = _str(topic) + (struct.pack("!H", packet_id) if qos else b"") + payload
    return encode(PUBLISH, (qos & 0x03) << 1, body)


def parse_publish(pkt: Packet) -> Tuple[str, int, Optional[int], bytes]:
    qos = (pkt.flags >> 1) & 0x03
    topic, pos = _read_str(pkt.body, 0)
    pid = None
    if qos:
        (pid,) = struct.unpack_from("!H", pkt.body, pos)
        pos += 2
    return topic, qos, pid, pkt.body[pos:]


def puback(packet_id: int) -> bytes:
    return encode(PUBACK, 0, struct.pack("!H", packet_id))


def pingreq() -> bytes:
    return encode(PINGREQ, 0)


def pingresp() -> bytes:
    return encode(PINGRESP, 0)


def disconnect() -> bytes:
    return encode(DISCONNECT, 0)
