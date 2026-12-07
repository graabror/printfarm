"""Encryption of printer secrets and removal of secrets from logs.

The key is in a separate file (default ``data/secret.key``, or a Docker secret via
``PRINTFARM_SECRET_KEY_FILE``). Without the key file the database alone cannot reveal anything.
"""
from __future__ import annotations

import json
import logging
import os
import re
import threading
from pathlib import Path
from typing import Dict, Set

from cryptography.fernet import Fernet, InvalidToken

MASK = "***"


def load_or_create_key(path: Path) -> bytes:
    if path.exists():
        return path.read_bytes().strip()
    path.parent.mkdir(parents=True, exist_ok=True)
    key = Fernet.generate_key()
    fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(key)
    return key


class SecretBox:
    def __init__(self, key: bytes) -> None:
        self._f = Fernet(key)

    def seal(self, data: Dict[str, str]) -> bytes:
        for v in data.values():
            redactor.add(v)
        return self._f.encrypt(json.dumps(data).encode("utf-8"))

    def open(self, blob: bytes) -> Dict[str, str]:
        try:
            data = json.loads(self._f.decrypt(bytes(blob)).decode("utf-8"))
        except InvalidToken as exc:
            raise RuntimeError("Cannot decrypt the printer secret: wrong key file?") from exc
        except (ValueError, UnicodeDecodeError) as exc:
            raise RuntimeError("The printer secret is damaged") from exc
        if not isinstance(data, dict):
            raise RuntimeError("The printer secret is damaged")
        for v in data.values():
            redactor.add(v)
        return data


# Bambu serial numbers are 15 characters (letters/digits). Masked in logs regardless.
SERIAL_RE = re.compile(r"\b[0-9A-Z]{15}\b")


def mask_serial(serial: str) -> str:
    if not serial:
        return ""
    return serial[:3] + "…" + serial[-2:] if len(serial) > 6 else MASK


class Redactor:
    """Kjente hemmeligheter erstattes i loggtekst."""

    def __init__(self) -> None:
        self._values: Set[str] = set()
        self._lock = threading.Lock()

    def add(self, value: str) -> None:
        if value and len(value) >= 4:
            with self._lock:
                self._values.add(value)

    def clear(self) -> None:
        with self._lock:
            self._values.clear()

    def redact(self, text: str) -> str:
        with self._lock:
            values = sorted(self._values, key=len, reverse=True)
        for v in values:
            text = text.replace(v, MASK)
        return SERIAL_RE.sub(lambda m: mask_serial(m.group(0)), text)


redactor = Redactor()


class RedactingFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        msg = record.getMessage()
        clean = redactor.redact(msg)
        if clean != msg:
            record.msg, record.args = clean, ()
        return True


def install_log_redaction() -> None:
    f = RedactingFilter()
    root = logging.getLogger()
    for h in root.handlers:
        h.addFilter(f)
    root.addFilter(f)
