"""Settings from environment variables. No secrets here."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from app.web.access import normalize_mode

ROOT = Path(__file__).resolve().parent.parent


def _bool(name: str, default: bool) -> bool:
    v = os.environ.get(name)
    if v is None:
        return default
    return v.strip().lower() in ("1", "true", "yes", "ja", "on")


@dataclass(frozen=True)
class Settings:
    data_dir: Path
    sim_fleet: Optional[Path]
    cookie_secure: bool
    session_ttl_s: int = 12 * 3600
    # Off by default: the closed network does not require login (decision 2026-11-23). Users and login from M2
    # are kept, so this can be turned on without new development.
    require_login: str = "off"  # off | remote | all (se app/web/access.py)
    local_nets: Optional[str] = None  # comma-separated CIDR; the default is the private address ranges
    trust_forwarded: bool = False
    remote_nets: Optional[str] = None  # PRINTFARM_REMOTE_NETS: ignored since 2026-12-18, read only to say so in the log
    trusted_proxies: Optional[str] = None  # comma-separated IP/CIDR for a reverse proxy (default: only this machine)
    allowed_hosts: Optional[str] = None  # comma-separated host names with a dot that the app answers to (see host_allowed)

    @property
    def db_path(self) -> Path:
        return self.data_dir / "printfarm.sqlite3"

    @property
    def key_file(self) -> Path:
        override = os.environ.get("PRINTFARM_SECRET_KEY_FILE")
        return Path(override) if override else self.data_dir / "secret.key"


def load_settings() -> Settings:
    sim = os.environ.get("PRINTFARM_SIM_FLEET", "").strip()
    return Settings(
        data_dir=Path(os.environ.get("PRINTFARM_DATA_DIR", ROOT / "data")),
        sim_fleet=Path(sim) if sim else None,
        cookie_secure=_bool("PRINTFARM_COOKIE_SECURE", False),
        require_login=normalize_mode(os.environ.get("PRINTFARM_REQUIRE_LOGIN", "off")),
        local_nets=os.environ.get("PRINTFARM_LOCAL_NETS") or None,
        trust_forwarded=_bool("PRINTFARM_TRUST_FORWARDED", False),
        remote_nets=os.environ.get("PRINTFARM_REMOTE_NETS") or None,
        trusted_proxies=os.environ.get("PRINTFARM_TRUSTED_PROXIES") or None,
        allowed_hosts=os.environ.get("PRINTFARM_ALLOWED_HOSTS") or None,
    )
