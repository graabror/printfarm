"""Access control in one place: who is this, from which device, and from which network?

Login is a setting: ``PRINTFARM_REQUIRE_LOGIN`` gives the starting value, and once an administrator has chosen under
Settings › Remote access (or in the setup), that choice is kept in the database and wins (AccessPolicy.mode):

- ``off`` (default): no login on the closed network. All requests get an anonymous user with
  full access. Actions are logged with the device ID and network instead of the user name.
- ``remote``: login is required only for requests that do not come from local networks. With access from outside
  off it is the same as ``off``.
- ``all``: login is required for everyone, as in milestone 2.

On Settings › Remote access this is two questions (operator 2026-12-18), each on its own: "Access from outside the
local network" (Off or On: ``remote_access`` below) and "On the local network" (No login or Login required). Saved:
Off + No login = ``off``; Off + Login required = ``all``; On + No login = ``remote``; On + Login required = ``all``.
Access from outside on is never saved together with ``off``.

Inside or outside is decided by the client's address only: every private address (``DEFAULT_LOCAL_NETS``, or
``PRINTFARM_LOCAL_NETS``) is inside, a VPN's too.

Users, roles and the login page are kept in all modes. If someone is logged in, that session is always used
(also in ``off``), so that named accounts can be used where wanted.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import secrets
from dataclasses import dataclass
from typing import Iterable, List, Optional, Sequence

from app.auth import AuthService, Session, User

DEVICE_COOKIE = "pf_device"
ANON_ID = 0
MODES = ("off", "remote", "all")  # from the least to the most strict
LOGIN_MODE_KEY = "access.login_mode"  # the administrator's choice in the app; wins over PRINTFARM_REQUIRE_LOGIN
VPN_NETS_KEY = "access.vpn_nets"  # up to 1.0.21: VPN ranges set in the app; deleted at start (forget_vpn_nets)

# Local networks: private address space, loopback and IPv6 ULA/loopback. Can be overridden with
# PRINTFARM_LOCAL_NETS.
DEFAULT_LOCAL_NETS = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "127.0.0.0/8", "::1/128", "fc00::/7")



def docker_hides_addresses(root: str = "/") -> bool:
    """Docker Desktop (Mac, Windows) can hand on every connection from one address of its own, so someone from
    outside looks like the local network. Settings › Remote access says so (farm-46)."""
    from pathlib import Path
    base = Path(root)
    try:
        if not (base / ".dockerenv").exists():
            return False
        version = (base / "proc" / "version").read_text(encoding="utf-8", errors="replace").lower()
    except OSError:
        return False
    return "linuxkit" in version or "microsoft" in version


def docker_gateway(root: str = "/") -> Optional[str]:
    """The default gateway of the container's network, when the app runs in Docker on a Linux host; else None.

    On such a host Docker hands on connections it cannot pass with their own address (IPv6 to a network without
    IPv6, and the machine's own browser on localhost) from this address, which is in private address space and so
    counts as local (security review 2026-12-10, M3). Docker Desktop (Mac, Windows) hands on every connection that
    way, so it gives None there: its kernel says linuxkit or microsoft (WSL2).
    """
    from pathlib import Path
    base = Path(root)
    try:
        if not (base / ".dockerenv").exists():
            return None
        if docker_hides_addresses(root):
            return None
        for line in (base / "proc" / "net" / "route").read_text(encoding="utf-8").splitlines()[1:]:
            parts = line.split()
            if len(parts) > 2 and parts[1] == "00000000" and parts[2] != "00000000":
                return str(ipaddress.IPv4Address(bytes.fromhex(parts[2])[::-1]))
    except (OSError, ValueError):
        return None
    return None

def normalize_mode(value: str) -> str:
    v = (value or "").strip().lower()
    if v in ("", "0", "off", "false", "no", "nei"):
        return "off"
    if v in ("remote", "external", "utenfra"):
        return "remote"
    if v in ("1", "all", "true", "yes", "ja", "on"):
        return "all"
    raise ValueError(f"PRINTFARM_REQUIRE_LOGIN must be off, remote or all (got {value!r})")


def parse_nets(spec: Optional[str]) -> List[ipaddress._BaseNetwork]:
    items = [x.strip() for x in (spec or "").split(",") if x.strip()] or list(DEFAULT_LOCAL_NETS)
    return [ipaddress.ip_network(x, strict=False) for x in items]


def forget_vpn_nets(db) -> bool:
    """Deletes the VPN ranges saved by 1.0.21 and earlier: since 2026-12-18 every private address is inside, a VPN's
    too. True if there were any."""
    try:
        row = db.one("SELECT value FROM settings WHERE key = ?", (VPN_NETS_KEY,))
    except Exception:  # a database without the settings table (old tests)
        return False
    if row is None:
        return False
    db.execute("DELETE FROM settings WHERE key = ?", (VPN_NETS_KEY,))
    return bool(row["value"])


def in_nets(ip: str, nets: Iterable[ipaddress._BaseNetwork]) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return any(addr in n for n in nets)


@dataclass(frozen=True)
class Identity:
    """The result of identifying a request."""

    session: Optional[Session]  # None = not logged in and login is required
    device: str  # short device ID (from a cookie)
    origin: str  # "local:10.20.1.5" or "remote:203.0.113.9"
    remote: bool
    anonymous: bool  # True = full access without login (mode off/remote locally)

    @property
    def actor(self) -> str:
        return self.session.user.username if self.session else f"device:{self.device}"


class AccessPolicy:
    def __init__(self, auth: AuthService, *, mode: str = "off", local_nets: Optional[Sequence[str]] = None,
                 csrf_secret: Optional[bytes] = None, trust_forwarded: bool = False,
                 trusted_proxies: Optional[Sequence[str]] = None,
                 allowed_hosts: Optional[Sequence[str]] = None) -> None:
        self.auth = auth
        self.mode = mode  # the value from the environment; a choice saved in the app wins (below)
        self._saved: Optional[str] = None
        try:
            row = auth.db.one("SELECT value FROM settings WHERE key = ?", (LOGIN_MODE_KEY,))
            self._saved = normalize_mode(row["value"]) if row else None
        except Exception:  # a database without the settings table (old tests) or a damaged value
            self._saved = None
        self.nets = parse_nets(",".join(local_nets) if local_nets else None)
        self._csrf_secret = csrf_secret or secrets.token_bytes(32)
        # Behind a reverse proxy X-Forwarded-For can be used, but only when that is decided explicitly, and
        # only from proxies we trust (default: this machine). Review 2026-11-25, finding 12.
        self.trust_forwarded = trust_forwarded
        self.trusted_proxies = [ipaddress.ip_network(x.strip(), strict=False)
                                for x in (trusted_proxies or ("127.0.0.1", "::1")) if x.strip()]
        # Host names with a dot that the app answers to, in addition to IPs and local names (finding 2, DNS
        # rebinding).
        self.allowed_hosts = {h.strip().lower().rstrip(".") for h in (allowed_hosts or ()) if h.strip()}

    # --- nett ----------------------------------------------------------------
    def _trusted_proxy(self, ip: str) -> bool:
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            return False
        return any(addr in n for n in self.trusted_proxies)

    def client_ip(self, request) -> str:
        """The client's address. Behind a trusted proxy: the first address from the right in X-Forwarded-For that
        is not a
                trusted proxy. The first address from the left can be set by the client itself, and is never used (finding 12).
        """
        peer = request.client.host if request.client else "?"
        if not self.trust_forwarded or not self._trusted_proxy(peer):
            return peer
        hops = [h.strip() for h in request.headers.get("x-forwarded-for", "").split(",") if h.strip()]
        for hop in reversed(hops):
            if not self._trusted_proxy(hop):
                return hop
        return hops[0] if hops else peer

    # Local namespaces: an attacker on the internet cannot own these names in DNS.
    LOCAL_SUFFIXES = (".local", ".localhost", ".lan", ".home.arpa", ".internal", ".localdomain")

    def host_allowed(self, host_header: str) -> bool:
        """Protection against DNS rebinding (review 2026-11-25, finding 2). Accepts IP addresses, names without a
        dot
                (localhost, the machine name), local namespaces and the names in PRINTFARM_ALLOWED_HOSTS. A foreign domain that
                points to the app is rejected, so a web page cannot read pages or the CSRF token from the app.
        """
        h = (host_header or "").strip().lower()
        if h.startswith("["):  # [IPv6]:port
            h = h[1:h.find("]")] if "]" in h else h
        elif h.count(":") == 1:
            h = h.split(":", 1)[0]
        h = h.rstrip(".")
        if not h:
            return False
        try:
            ipaddress.ip_address(h)
            return True
        except ValueError:
            pass
        return "." not in h or h.endswith(self.LOCAL_SUFFIXES) or h in self.allowed_hosts

    def is_remote(self, ip: str) -> bool:
        try:
            addr = ipaddress.ip_address(ip)
        except ValueError:
            return True  # an unknown address counts as outside
        if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
            addr = addr.ipv4_mapped
        return not any(addr in n for n in self.nets)

    FORWARD_HEADERS = ("x-forwarded-for", "forwarded", "x-real-ip", "cf-connecting-ip")

    def forwarded_unverified(self, request) -> bool:
        """Did the request come through a proxy the app has not been told to believe? Then the sender is unknown
        and counts as outside. Without this, everyone behind a reverse proxy looks like the proxy's own local
        address, and login "remote" would let the whole internet in as a local device (review 2026-12-07). The
        fix for the installation is PRINTFARM_TRUST_FORWARDED=1 and PRINTFARM_TRUSTED_PROXIES.
        """
        peer = request.client.host if request.client else "?"
        if self.trust_forwarded and self._trusted_proxy(peer):
            return False
        return any(request.headers.get(h) for h in self.FORWARD_HEADERS)

    # --- identitet -----------------------------------------------------------------
    def csrf_for_device(self, device_id: str) -> str:
        return hmac.new(self._csrf_secret, f"device:{device_id}".encode(), hashlib.sha256).hexdigest()

    @property
    def mode(self) -> str:
        """Who must log in now: the administrator's choice in the app, else the environment's value."""
        return self._saved or self.env_mode

    @mode.setter
    def mode(self, value: str) -> None:
        self.env_mode = normalize_mode(value)

    @property
    def mode_from_app(self) -> bool:
        return self._saved is not None

    def save_mode(self, mode: str, user: str) -> None:
        from app.auth import now_iso
        mode = normalize_mode(mode)
        self.auth.db.execute(
            "INSERT INTO settings (key, value, updated_at, updated_by) VALUES (?,?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at, "
            "updated_by = excluded.updated_by", (LOGIN_MODE_KEY, mode, now_iso(), user))
        self._saved = mode

    def new_device_id(self) -> str:
        return secrets.token_urlsafe(9)

    def identify(self, request, session_cookie: str) -> Identity:
        raw_device = request.cookies.get(DEVICE_COOKIE) or ""
        device_id = raw_device if 8 <= len(raw_device) <= 32 and raw_device.replace("-", "").replace("_", "").isalnum() else ""
        if not device_id:
            # First visit: make the ID now, so that the CSRF token in the page matches the cookie that is set.
            device_id = self.new_device_id()
            request.state.new_device = device_id
        short = device_id[:6]
        ip = self.client_ip(request)
        remote = self.is_remote(ip) or self.forwarded_unverified(request)
        origin = f"{'remote' if remote else 'local'}:{ip}"
        sess = self.auth.session(request.cookies.get(session_cookie))
        if sess is not None:
            return Identity(sess, short, origin, remote, anonymous=False)
        needs_login = self.mode == "all" or (self.mode == "remote" and remote)
        if needs_login:
            return Identity(None, short, origin, remote, anonymous=False)
        user = User(id=ANON_ID, username=f"device:{short}", role="admin", active=True)
        csrf = self.csrf_for_device(device_id)
        return Identity(Session(user=user, csrf=csrf, token_hash=""), short, origin, remote, anonymous=True)


# --- sentral bryter for tilgang utenfra (fase 5) ---------------------------------------------
REMOTE_KEY = "remote_access"


def login_mode_for(outside: bool, local_login: bool) -> str:
    """The login mode the two answers on Settings › Remote access are saved as (operator 2026-12-18). Access from
    outside on is never ``off``: those outside always log in."""
    if local_login:
        return "all"
    return "remote" if outside else "off"


def remote_access_on(db) -> bool:
    """On when nothing is saved, as on every farm before 2026-12-18; a new database saves it off at start. Off: all requests from outside are rejected before login (the local network is not
    affected).
    """
    row = db.one("SELECT value FROM settings WHERE key = ?", (REMOTE_KEY,))
    return row is None or row["value"] != "off"


def set_remote_access(db, on: bool, user: str) -> None:
    from app.auth import now_iso
    db.execute("INSERT INTO settings (key, value, updated_at, updated_by) VALUES (?,?,?,?) "
               "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at, "
               "updated_by = excluded.updated_by", (REMOTE_KEY, "on" if on else "off", now_iso(), user))
