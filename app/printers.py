"""Registered printers: storage, validation and translation into ``PrinterConfig``."""
from __future__ import annotations

import ipaddress
import re
import secrets
from dataclasses import dataclass
from datetime import datetime
from typing import Dict, List, Optional

from app.i18n import Msg
from app.models import models_for, profile as model_profile, read_only_model
from app.adapters.base import PrinterConfig
from app.auth import now_iso
from app.db import Database
from app.secretbox import SecretBox

MODELS: Dict[str, List[str]] = {v: models_for(v) for v in ("bambu", "prusa")}
TRANSPORT = {"bambu": "bambu_lan", "prusa": "prusalink"}
DEFAULT_STALE_S = {"bambu_lan": 45.0, "prusalink": 10.0, "sim": 30.0}

HOST_RE = re.compile(r"^(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$")
SERIAL_RE = re.compile(r"^[0-9A-Z]{8,20}$")
BAMBU_SERIAL_LEN = 15  # what Bambu Lab uses; another length is allowed, with a warning on the form
ACCESS_CODE_RE = re.compile(r"^[0-9A-Za-z]{8}$")

# Feeder setup: one documented setup per printer. The default for Bambu is the external spool (the operator's
# choice 2026-11-23); the best way to choose the feeder is an open item (compat-matrix.md).
DEFAULT_FEEDER = {"bambu": "external", "prusa": "single"}
# Two extruders (H2C, H2D): external:254 is the left external spool and external:255 the right one.
# AMS slots: ams:0–15 (four-slot units 0–3) and ams:512–540 (AMS HT, unit 128–135; app/domain/feeders.py).
FEEDER_RE = re.compile(r"^(external|external:25[45]|ams:(?:[0-9]|1[0-5]|5(?:1[26]|2[048]|3[26]|40)))$")


def feeder_choices(vendor: str) -> List[tuple]:
    if vendor == "prusa":
        return [("single", "One extruder (no MMU)")]
    return [("external", "External spool"), ("external:254", "External spool, left (two extruders)"),
            ("external:255", "External spool, right (two extruders)")] + [
        (f"ams:{i}", f"AMS {i // 4 + 1}, slot {i % 4 + 1}") for i in range(16)
    ] + [(f"ams:{u * 4}", f"AMS HT {u - 127}") for u in range(128, 136)]


def feeder_label(vendor: str, feeder: Optional[str]) -> str:
    for value, label in feeder_choices(vendor):
        if value == feeder:
            return label
    return "ikke satt"


class ValidationError(Exception):
    """An error shown to the user. ``msg`` is translatable; ``str()`` gives English text."""

    def __init__(self, msg: Msg) -> None:
        self.msg = msg
        super().__init__(str(msg))


def validate_host(value: str) -> str:
    """IP or host name, optionally with :port. No scheme, path or user info."""
    value = value.strip()
    if not value or any(c in value for c in "/@?#") or any(c.isspace() for c in value):
        raise ValidationError(Msg("printer.err.host_url"))
    host, _, port = value.rpartition(":") if value.count(":") == 1 else (value, "", "")
    if not host:
        host, port = value, ""
    try:
        ipaddress.ip_address(host)
    except ValueError:
        if not HOST_RE.match(host):
            raise ValidationError(Msg("printer.err.host"))
    if port and not (port.isdigit() and 0 < int(port) < 65536):
        raise ValidationError(Msg("printer.err.port"))
    return value


@dataclass
class PrinterInput:
    name: str
    vendor: str
    model: str
    host: str
    serial: Optional[str] = None
    access_code: Optional[str] = None  # Bambu
    username: Optional[str] = None  # PrusaLink
    password: Optional[str] = None  # PrusaLink
    stale_after_s: Optional[float] = None
    feeder: Optional[str] = None  # empty = not set (Bambu) / "single" (Prusa)
    read_only: Optional[bool] = None  # None = unchanged on update, no on creation

    def validate(self, require_secret: bool) -> None:
        self.name = self.name.strip()
        if not 1 <= len(self.name) <= 80:
            raise ValidationError(Msg("printer.err.name"))
        if self.vendor not in MODELS:
            raise ValidationError(Msg("printer.err.vendor"))
        if self.model not in MODELS[self.vendor]:
            raise ValidationError(Msg("printer.err.model"))
        self.host = validate_host(self.host)
        if self.vendor == "bambu":
            self.serial = (self.serial or "").strip().upper()
            if not SERIAL_RE.match(self.serial):
                raise ValidationError(Msg("printer.err.serial"))
            if require_secret or self.access_code:
                if not ACCESS_CODE_RE.match((self.access_code or "").strip()):
                    raise ValidationError(Msg("printer.err.access_code"))
        else:
            self.serial = None
            if require_secret or self.password or self.username:
                if not (self.username or "").strip() or not self.password:
                    raise ValidationError(Msg("printer.err.prusalink_login"))
        if self.stale_after_s is not None and not 5 <= self.stale_after_s <= 600:
            raise ValidationError(Msg("printer.err.stale_range"))
        if self.vendor == "prusa":
            self.feeder = "single"
        else:
            self.feeder = (self.feeder or "").strip() or None
            if self.feeder is not None and not FEEDER_RE.match(self.feeder):
                raise ValidationError(Msg("printer.err.feeder"))
            if self.feeder in ("external:254", "external:255") and (getattr(model_profile(self.model or ""), "nozzles", 1) < 2):
                raise ValidationError(Msg("printer.err.feeder_side"))

    def secret(self) -> Optional[Dict[str, str]]:
        if self.vendor == "bambu" and self.access_code:
            return {"access_code": self.access_code.strip()}
        if self.vendor == "prusa" and self.password:
            return {"username": (self.username or "").strip(), "password": self.password}
        return None


class PrinterRepo:
    def __init__(self, db: Database, box: SecretBox) -> None:
        self.db = db
        self.box = box

    def list(self) -> List[Dict]:
        return [dict(r) for r in self.db.all("SELECT * FROM printers ORDER BY name")]

    def get(self, pid: str) -> Optional[Dict]:
        r = self.db.one("SELECT * FROM printers WHERE id = ?", (pid,))
        return dict(r) if r else None

    def create(self, inp: PrinterInput) -> str:
        inp.validate(require_secret=True)
        pid = f"{inp.vendor}-{secrets.token_hex(4)}"
        ts = now_iso()
        self.db.execute(
            "INSERT INTO printers (id, name, vendor, model, transport, host, serial, stale_after_s, "
            "feeder, read_only, enabled, created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?,1,?,?)",
            (pid, inp.name, inp.vendor, inp.model, TRANSPORT[inp.vendor], inp.host, inp.serial,
             inp.stale_after_s, inp.feeder, 1 if inp.read_only else 0, ts, ts),
        )
        self._store_secret(pid, inp.secret())
        return pid

    def update(self, pid: str, inp: PrinterInput) -> Optional[str]:
        """Saves the fields. Returns the previous address when the address (host or port) changed, else None.

        A new address never keeps the stored access code or password: otherwise anyone allowed to edit a printer
        could point it at their own machine and have the app send it the code. Without a code in the same form
        the stored one is dropped, and the printer shows as missing its code until it is entered again."""
        old = self.get(pid)
        if not old:
            raise ValidationError(Msg("printer.err.not_found"))
        if inp.vendor != old["vendor"]:
            raise ValidationError(Msg("printer.err.vendor_change"))
        inp.validate(require_secret=False)
        reset_cert = inp.host != old["host"]
        self.db.execute(
            "UPDATE printers SET name=?, model=?, host=?, serial=?, stale_after_s=?, feeder=?, read_only=?, updated_at=?"
            + (", cert_fingerprint=NULL" if reset_cert else "") + " WHERE id=?",
            (inp.name, inp.model, inp.host, inp.serial, inp.stale_after_s,
             inp.feeder if inp.feeder is not None else old.get("feeder"),
             int(bool(inp.read_only)) if inp.read_only is not None else old.get("read_only", 0), now_iso(), pid),
        )
        secret = inp.secret()
        if secret:
            self._store_secret(pid, secret)
        elif reset_cert:
            self.db.execute("DELETE FROM printer_secrets WHERE printer_id = ?", (pid,))
        return str(old["host"]) if reset_cert else None

    def set_model(self, pid: str, model: str) -> None:
        """Only the model, as the printer reports it (app/domain/model_fix.py)."""
        self.db.execute("UPDATE printers SET model=?, updated_at=? WHERE id=?", (model, now_iso(), pid))

    def delete(self, pid: str) -> None:
        self.db.execute("DELETE FROM printers WHERE id = ?", (pid,))
        self.db.execute("DELETE FROM printer_seen WHERE printer_id = ?", (pid,))

    def set_enabled(self, pid: str, enabled: bool) -> None:
        self.db.execute("UPDATE printers SET enabled=?, updated_at=? WHERE id=?", (1 if enabled else 0, now_iso(), pid))

    def _store_secret(self, pid: str, secret: Optional[Dict[str, str]]) -> None:
        if secret:
            self.db.execute(
                "INSERT INTO printer_secrets (printer_id, blob) VALUES (?, ?) "
                "ON CONFLICT(printer_id) DO UPDATE SET blob = excluded.blob",
                (pid, self.box.seal(secret)),
            )

    def secret(self, pid: str) -> Dict[str, str]:
        r = self.db.one("SELECT blob FROM printer_secrets WHERE printer_id = ?", (pid,))
        return self.box.open(r["blob"]) if r else {}

    def has_secret(self, pid: str) -> bool:
        return self.db.one("SELECT 1 FROM printer_secrets WHERE printer_id = ?", (pid,)) is not None

    # --- certificate and firmware -------------------------------------------
    def fingerprint(self, pid: str) -> Optional[str]:
        r = self.db.one("SELECT cert_fingerprint FROM printers WHERE id = ?", (pid,))
        return r["cert_fingerprint"] if r else None

    def set_fingerprint(self, pid: str, fp: Optional[str]) -> None:
        self.db.execute("UPDATE printers SET cert_fingerprint=?, updated_at=? WHERE id=?", (fp, now_iso(), pid))

    def record_firmware(self, pid: str, firmware: str) -> None:
        ts = now_iso()
        self.db.execute(
            "INSERT INTO printer_firmware (printer_id, firmware, first_seen, last_seen) VALUES (?,?,?,?) "
            "ON CONFLICT(printer_id, firmware) DO UPDATE SET last_seen = excluded.last_seen",
            (pid, firmware, ts, ts),
        )

    def record_seen(self, pid: str, at: datetime) -> None:
        """The last contact with the printer, kept across restarts (only for display)."""
        self.db.execute("INSERT INTO printer_seen (printer_id, at) VALUES (?, ?) "
                        "ON CONFLICT(printer_id) DO UPDATE SET at = excluded.at", (pid, at.isoformat()))

    def seen_all(self) -> Dict[str, datetime]:
        out: Dict[str, datetime] = {}
        for r in self.db.all("SELECT printer_id, at FROM printer_seen"):
            try:
                out[r["printer_id"]] = datetime.fromisoformat(r["at"])
            except ValueError:
                continue
        return out

    def firmware_history(self, pid: str) -> List[Dict]:
        return [dict(r) for r in self.db.all(
            "SELECT firmware, first_seen, last_seen FROM printer_firmware WHERE printer_id=? ORDER BY last_seen DESC",
            (pid,))]

    def to_config(self, row: Dict) -> PrinterConfig:
        return PrinterConfig(
            id=row["id"], name=row["name"], vendor=row["vendor"], model=row["model"],
            transport=row["transport"],
            stale_after_s=float(row["stale_after_s"] or DEFAULT_STALE_S[row["transport"]]),
            host=row["host"], serial=row["serial"], secret_ref=row["id"],
            feeder=row.get("feeder") or DEFAULT_FEEDER[row["vendor"]],
            rack_id=row.get("rack_id"), position=row.get("position"), level=row.get("level"),
            short_name=row.get("short_name"),
            read_only=bool(row.get("read_only")) or read_only_model(row["model"]),
        )

    def enabled_configs(self) -> List[PrinterConfig]:
        return [self.to_config(r) for r in self.list() if r["enabled"]]
