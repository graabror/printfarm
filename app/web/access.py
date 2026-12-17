"""Access control in one place: who is this, from which device, and from which network?

Login is a setting: ``PRINTFARM_REQUIRE_LOGIN`` gives the starting value, and once an administrator has chosen under
Settings › Remote access (or in the setup), that choice is kept in the database and wins (AccessPolicy.mode):

- ``off`` (default): no login on the closed network. All requests get an anonymous user with
  full access. Actions are logged with the device ID and network instead of the user name.
- ``remote``: login is required only for requests that do not come from local networks (VPN, internet).
- ``all``: login is required for everyone, as in milestone 2.

On Settings › Remote access this is two choices (farm-46): "Let people in from outside" (``remote_access`` below) and
"Log in on the local network too" (mode ``all``). Saving there writes ``remote`` or ``all``, never ``off``; ``off`` is
the environment's value or one saved before, and is the same as ``remote`` with access from outside off.

Users, roles and the login page are kept in all modes. If someone is logged in, that session is always used
(also in ``off``), so that named accounts can be used where wanted.
"""
from __future__ import annotations

import hashlib
import hmac
import ipaddress
import re
import secrets
from dataclasses import dataclass
from typing import Iterable, List, Optional, Sequence

from app.auth import AuthService, Session, User

DEVICE_COOKIE = "pf_device"
ANON_ID = 0
MODES = ("off", "remote", "all")  # from the least to the most strict
LOGIN_MODE_KEY = "access.login_mode"  # the administrator's choice in the app; wins over PRINTFARM_REQUIRE_LOGIN
VPN_NETS_KEY = "access.vpn_nets"  # VPN ranges set in the app; they come in addition to PRINTFARM_REMOTE_NETS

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


class VpnNetsError(ValueError):
    """``key`` is the text that says what is wrong; ``part`` is the piece it is about."""

    def __init__(self, key: str, part: str = "") -> None:
        super().__init__(key)
        self.key, self.part = key, part


VPN_NETS_MAX = 20
VPN_TEXT_MAX = 1000  # as the field; read on the event loop, so never more than this (Kvalitet, L1)
VPN_WIDEST = {4: 8, 6: 32}  # a wider range than this is a typing mistake, not a VPN


def parse_vpn_nets(text: str, machine: Sequence[str] = ()) -> List[ipaddress._BaseNetwork]:
    """The VPN ranges as typed on Settings › Remote access. The machine itself is never in one: a browser on the
    printfarm machine is the way back in when a range was wrong. ``machine``: more addresses such a browser can come
    from (in Docker on Linux, the gateway of the container's network)."""
    if len(text) > VPN_TEXT_MAX:
        raise VpnNetsError("access.vpn_err.many")
    out: List[ipaddress._BaseNetwork] = []
    for part in re.split(r"[\s,;]+", text.strip()):
        if not part:
            continue
        try:
            net = ipaddress.ip_network(part, strict=False)
        except ValueError:
            raise VpnNetsError("access.vpn_err.bad", part[:60]) from None
        if net.prefixlen < VPN_WIDEST[net.version]:
            raise VpnNetsError("access.vpn_err.wide", part[:60])
        # An IPv4 address written as IPv6 counts as the IPv4 one, so such a range would never match anything.
        if "%" in part or (net.version == 6 and net.overlaps(_MAPPED)):
            raise VpnNetsError("access.vpn_err.bad", part[:60])
        if net.is_loopback or any(net.version == m.version and net.overlaps(m) for m in _MACHINE) or any(in_nets(ip, [net]) for ip in machine):
            raise VpnNetsError("access.vpn_err.machine", part[:60])
        if net not in out:
            out.append(net)
        if len(out) > VPN_NETS_MAX:
            raise VpnNetsError("access.vpn_err.many")
    return out


_MAPPED = ipaddress.ip_network("::ffff:0:0/96")
_MACHINE = (ipaddress.ip_network("127.0.0.0/8"), ipaddress.ip_network("::1/128"))


def _saved_vpn_nets(db) -> List[ipaddress._BaseNetwork]:
    """What is saved, one by one: a damaged piece never takes the others away (that would let their devices in)."""
    try:
        row = db.one("SELECT value FROM settings WHERE key = ?", (VPN_NETS_KEY,))
    except Exception:  # a database without the settings table (old tests)
        return []
    out: List[ipaddress._BaseNetwork] = []
    for part in (row["value"] if row else "").split(","):
        try:
            out += parse_vpn_nets(part)
        except VpnNetsError:
            continue
    return out


def in_nets(ip: str, nets: Iterable[ipaddress._BaseNetwork]) -> bool:
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return False
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    return any(addr in n for n in nets)


def suggest_vpn_net(ip: str) -> str:
    """The usual size of network around an address, for "I am on the VPN now": /24, or /64 with IPv6."""
    try:
        addr = ipaddress.ip_address(ip)
    except ValueError:
        return ""
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped:
        addr = addr.ipv4_mapped
    if addr.is_loopback or addr.is_link_local or addr.is_unspecified:
        return ""
    return str(ipaddress.ip_network(f"{addr}/{24 if addr.version == 4 else 64}", strict=False))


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
                 remote_nets: Optional[Sequence[str]] = None, trusted_proxies: Optional[Sequence[str]] = None,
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
        # VPN addresses are often in private address space (for example 10.99.0.0/24 for WireGuard). Networks
        # here count as outside even if they are also local (PRINTFARM_REMOTE_NETS).
        self.env_remote_nets = [ipaddress.ip_network(x.strip(), strict=False) for x in (remote_nets or ()) if x.strip()]
        self.vpn_nets = _saved_vpn_nets(auth.db)  # set in the app, always in addition to the environment's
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
        if any(addr in n for n in self.env_remote_nets) or any(addr in n for n in self.vpn_nets):
            return True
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

    @property
    def remote_nets(self) -> List[ipaddress._BaseNetwork]:
        return self.env_remote_nets + [n for n in self.vpn_nets if n not in self.env_remote_nets]

    def save_vpn_nets(self, nets: Sequence[ipaddress._BaseNetwork], user: str) -> None:
        from app.auth import now_iso
        self.auth.db.execute(
            "INSERT INTO settings (key, value, updated_at, updated_by) VALUES (?,?,?,?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at, "
            "updated_by = excluded.updated_by", (VPN_NETS_KEY, ",".join(str(n) for n in nets), now_iso(), user))
        self.vpn_nets = list(nets)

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


def remote_access_on(db) -> bool:
    """On by default. Off: all requests from outside are rejected before login (the local network is not
    affected).
    """
    row = db.one("SELECT value FROM settings WHERE key = ?", (REMOTE_KEY,))
    return row is None or row["value"] != "off"


def set_remote_access(db, on: bool, user: str) -> None:
    from app.auth import now_iso
    db.execute("INSERT INTO settings (key, value, updated_at, updated_by) VALUES (?,?,?,?) "
               "ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at, "
               "updated_by = excluded.updated_by", (REMOTE_KEY, "on" if on else "off", now_iso(), user))
