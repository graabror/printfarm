"""Starts the app on one or more ports: ``python -m app.serve`` (used by printfarm-server in the .deb package).

``PRINTFARM_PORT`` can be one port or a list, for example ``8000,80``. The first port must be possible to
open, otherwise the app stops. The others are optional: if one of them is busy (for example port 80 by another
web server), a warning is written to the log and the app answers on the rest. All the ports go straight to the
app, so the client's address is the real one (important for login from outside, app/web/access.py).
"""
from __future__ import annotations

import os
import socket
import sys
from typing import List, Optional


def ports(raw: Optional[str]) -> List[int]:
    """``"8000, 80"`` -> ``[8000, 80]``. An empty value gives 8000. Invalid numbers and duplicates stop the
    start-up.
    """
    out: List[int] = []
    for part in (raw or "8000").split(","):
        part = part.strip()
        if not part:
            continue
        if not part.isdigit() or not 0 < int(part) < 65536:
            raise SystemExit(f"printfarm: invalid port in PRINTFARM_PORT: {part!r}")
        if int(part) not in out:
            out.append(int(part))
    return out or [8000]


def bind(host: str, port: int) -> socket.socket:
    family = socket.AF_INET6 if ":" in host else socket.AF_INET
    sock = socket.socket(family, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind((host, port))
    except OSError:
        sock.close()
        raise
    return sock


def open_sockets(host: str, wanted: List[int]) -> List[socket.socket]:
    socks: List[socket.socket] = []
    for i, port in enumerate(wanted):
        try:
            socks.append(bind(host, port))
        except OSError as e:
            if i == 0:
                for s in socks:
                    s.close()
                raise SystemExit(f"printfarm: could not open port {port} ({e.strerror or e})")
            print(f"printfarm: port {port} is not available ({e.strerror or e}). Answering on the others only.",
                  file=sys.stderr, flush=True)
    return socks


def main() -> int:
    import uvicorn
    host = os.environ.get("PRINTFARM_HOST", "").strip() or "0.0.0.0"
    socks = open_sockets(host, ports(os.environ.get("PRINTFARM_PORT")))
    print("printfarm: answering on port " + ", ".join(str(s.getsockname()[1]) for s in socks), file=sys.stderr, flush=True)
    config = uvicorn.Config("app.main:app", workers=1, server_header=False)
    uvicorn.Server(config).run(sockets=socks)
    return 0


if __name__ == "__main__":
    sys.exit(main())
