"""Builds adapters from the configuration."""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import TYPE_CHECKING, Dict, List, Optional, Tuple

from app.models import start_url
from app.adapters.base import PrinterAdapter, PrinterConfig
from app.adapters.sim.printers import SimBambuAdapter, SimControl, SimPrusaAdapter

if TYPE_CHECKING:  # pragma: no cover
    from app.printers import PrinterRepo

DEFAULT_STALE_S = {"bambu": 30.0, "prusa": 10.0}
VENDORS = ("bambu", "prusa")


def load_fleet(path: Path) -> List[PrinterConfig]:
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    printers = []
    for raw in data["printers"]:
        vendor = raw["vendor"]
        if vendor not in VENDORS:
            raise ValueError(f"Unknown vendor: {vendor}")
        if raw.get("transport", "sim") != "sim":
            raise ValueError("The fleet file is for simulated printers only. Register real printers in the app.")
        printers.append(
            PrinterConfig(
                id=raw["id"],
                name=raw["name"],
                vendor=vendor,
                model=raw["model"],
                transport="sim",
                stale_after_s=float(raw.get("stale_after_s", DEFAULT_STALE_S[vendor])),
                scenario=raw.get("scenario"),
                feeder=raw.get("feeder", "external" if vendor == "bambu" else "single"),
                rack_id=f"sim:{raw['rack']}" if raw.get("rack") else None,
                position=raw.get("position"),
                short_name=raw.get("short"),
            )
        )
    return printers


class AdapterFactory:
    """Makes adapters. Real adapters fetch secrets from ``PrinterRepo``."""

    def __init__(self, repo: Optional["PrinterRepo"] = None) -> None:
        self.repo = repo
        self.controls: Dict[str, SimControl] = {}

    def __call__(self, cfg: PrinterConfig) -> PrinterAdapter:
        if cfg.transport == "sim":
            ctl = self.controls.setdefault(cfg.id, SimControl())
            if cfg.vendor == "bambu":
                return SimBambuAdapter(cfg, ctl)
            return SimPrusaAdapter(cfg, ctl)
        if self.repo is None:
            raise ValueError("Ekte skrivere krever database")
        try:
            secret = self.repo.secret(cfg.id)
        except RuntimeError:
            # A copy restored without the key (backup without a passphrase, or a new machine): the code cannot
            # be read. The printer is started without a code and stays disconnected until the code is entered
            # again. The rest of the farm must not stop because of one printer (docs/operations/usb.md).
            logging.getLogger(__name__).warning("The access code for printer %s cannot be read. Enter it again.", cfg.id)
            secret = {}
        if cfg.transport == "bambu_lan":
            from app.adapters.bambu.adapter import BambuLanAdapter, FingerprintStore

            repo, pid = self.repo, cfg.id
            store = FingerprintStore(lambda: repo.fingerprint(pid), lambda fp: repo.set_fingerprint(pid, fp))
            return BambuLanAdapter(cfg, secret.get("access_code", ""), store, url_template=start_url(cfg.model))
        if cfg.transport == "prusalink":
            from app.adapters.prusalink.adapter import PrusaLinkAdapter

            return PrusaLinkAdapter(cfg, secret.get("username", ""), secret.get("password", ""))
        raise ValueError(f"Unknown transport: {cfg.transport}")

    def items(self) -> List[Tuple[str, SimControl]]:
        return list(self.controls.items())
