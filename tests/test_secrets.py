"""Secrets: encryption, key file, removal from logs, and clean test data."""
from __future__ import annotations

import json
import logging
import re
import stat
from pathlib import Path

import pytest
from cryptography.fernet import Fernet

from app.secretbox import RedactingFilter, SecretBox, load_or_create_key, mask_serial, redactor

FIXTURES = Path(__file__).resolve().parent / "fixtures"


def test_seal_open_roundtrip_and_wrong_key():
    box = SecretBox(Fernet.generate_key())
    blob = box.seal({"access_code": "ZXCV9876"})
    assert b"ZXCV9876" not in blob
    assert box.open(blob) == {"access_code": "ZXCV9876"}
    with pytest.raises(RuntimeError):
        SecretBox(Fernet.generate_key()).open(blob)


def test_key_file_created_private_and_reused(tmp_path):
    k = tmp_path / "secret.key"
    first = load_or_create_key(k)
    assert stat.S_IMODE(k.stat().st_mode) == 0o600
    assert load_or_create_key(k) == first


def test_log_redaction_of_secret_and_serial(caplog):
    SecretBox(Fernet.generate_key()).seal({"password": "veldig-hemmelig"})
    logger = logging.getLogger("printfarm.test")
    logger.addFilter(RedactingFilter())
    with caplog.at_level(logging.INFO, logger="printfarm.test"):
        logger.info("feil for %s med %s", "01P00A123456789", "veldig-hemmelig")
    text = caplog.text
    assert "veldig-hemmelig" not in text and "***" in text
    assert "01P00A123456789" not in text and mask_serial("01P00A123456789") in text
    redactor.clear()


SECRET_KEYS = {"access_code", "password", "psk", "token", "api_key"}
SERIAL_LIKE = re.compile(r"\b(?:0[0-9A-Z]{14}|[0-9]{2}[A-Z][0-9A-Z]{12})\b")
PRIVATE_IP = re.compile(r"\b(?:10|192\.168|172\.(?:1[6-9]|2\d|3[01]))\.\d+\.\d+")


def _walk(obj, path=""):
    if isinstance(obj, dict):
        for k, v in obj.items():
            yield from _walk(v, f"{path}.{k}")
            yield path + "." + k, k, v
    elif isinstance(obj, list):
        for i, v in enumerate(obj):
            yield from _walk(v, f"{path}[{i}]")


@pytest.mark.parametrize("f", sorted(FIXTURES.rglob("*.json")), ids=lambda p: p.name)
def test_fixtures_are_anonymized(f):
    text = f.read_text(encoding="utf-8")
    data = json.loads(text)
    assert not SERIAL_LIKE.search(text), "ser ut som ekte serienummer"
    assert not PRIVATE_IP.search(text), "inneholder IP-adresse"
    for path, key, value in _walk(data):
        if key in SECRET_KEYS:
            pytest.fail(f"hemmelighetsfelt i testdata: {path}")
        if key in ("sn", "serial") and isinstance(value, str):
            assert value in ("SERIAL-ANON", "SERIAL00000000"), path  # syntetisk / opptaksskriptet
