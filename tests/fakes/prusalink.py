"""Fake PrusaLink server as an httpx transport, with real Digest verification (RFC 7616, MD5/qop=auth)."""
from __future__ import annotations

import hashlib
import json
import re
import secrets
from pathlib import Path
from typing import Any, Dict, List, Optional

import httpx

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "prusalink"


def fixture(name: str) -> Dict[str, Any]:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _md5(s: str) -> str:
    return hashlib.md5(s.encode("utf-8")).hexdigest()


class FakePrusaLink:
    realm = "Printer API"

    def __init__(self, username: str = "maker", password: str = "testpassord") -> None:
        self.username = username
        self.password = password
        self.status: Dict[str, Any] = fixture("status_idle.json")
        self.job: Optional[Dict[str, Any]] = None
        self.version = fixture("version.json")
        self.info = fixture("info.json")
        self.down = False
        self.nonce = secrets.token_hex(8)
        self.requests: List[str] = []
        self.unauthorized = 0
        # A physical CORE One L (fw 6.8.1) sends Digest without qop/algorithm (RFC 2069 style).
        self.qop = True
        # Files: long name -> (8.3 name, content). Like USB on the CORE One L.
        self.files: Dict[str, tuple] = {}
        self.truncate: Optional[int] = None  # store only N bytes (partial transfer)
        self.start_status = 204  # answer to POST start
        self.start_raises: Optional[Exception] = None
        self.started: List[str] = []
        self.thumbs: Dict[str, bytes] = {}

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def _auth_ok(self, req: httpx.Request) -> bool:
        h = req.headers.get("authorization", "")
        if not h.startswith("Digest "):
            return False
        p = {m.group(1): m.group(3) if m.group(3) is not None else m.group(2)
             for m in re.finditer(r'(\w+)=("([^"]*)"|[^,\s]+)', h[7:])}
        if p.get("username") != self.username or p.get("realm") != self.realm or p.get("nonce") != self.nonce:
            return False
        ha1 = _md5(f"{self.username}:{self.realm}:{self.password}")
        ha2 = _md5(f"{req.method}:{p.get('uri')}")
        if self.qop:
            expected = _md5(f"{ha1}:{p.get('nonce')}:{p.get('nc')}:{p.get('cnonce')}:{p.get('qop')}:{ha2}")
        else:
            expected = _md5(f"{ha1}:{p.get('nonce')}:{ha2}")
        return p.get("response") == expected

    def handle(self, req: httpx.Request) -> httpx.Response:
        if self.down:
            raise httpx.ConnectError("simulert nettbrudd", request=req)
        if not self._auth_ok(req):
            self.unauthorized += 1
            challenge = f'Digest realm="{self.realm}", nonce="{self.nonce}"'
            challenge += ', qop="auth", algorithm=MD5' if self.qop else ', stale=false'
            return httpx.Response(401, headers={"WWW-Authenticate": challenge})
        path = req.url.path
        self.requests.append(path)
        if path.startswith("/api/v1/files/usb/"):
            return self._files(req, path[len("/api/v1/files/usb/"):])
        if path == "/api/version":
            return httpx.Response(200, json=self.version)
        if path == "/api/v1/info":
            return httpx.Response(200, json=self.info)
        if path == "/api/v1/status":
            return httpx.Response(200, json=self.status)
        if path == "/api/v1/job":
            return httpx.Response(204) if self.job is None else httpx.Response(200, json=self.job)
        if path in self.thumbs:  # thumbnails (file.refs.thumbnail in the job)
            return httpx.Response(200, content=self.thumbs[path], headers={"Content-Type": "image/png"})
        return httpx.Response(404)

    def _files(self, req: httpx.Request, name: str) -> httpx.Response:
        from urllib.parse import unquote
        name = unquote(name)
        if req.method == "PUT":
            if req.headers.get("print-after-upload") != "?0":
                return httpx.Response(400)
            if name in self.files and req.headers.get("overwrite") != "?1":
                return httpx.Response(409)
            body = req.content
            short = f"{name[:6].upper()}~{len(self.files) + 1}.BGC"
            self.files[name] = (short, body[: self.truncate] if self.truncate is not None else body)
            return httpx.Response(201)
        if name not in self.files:
            return httpx.Response(404)
        short, body = self.files[name]
        if req.method == "GET":
            return httpx.Response(200, json={"name": short, "display_name": name, "size": len(body),
                                             "type": "PRINT_FILE", "read_only": False, "m_timestamp": 0})
        if req.method == "DELETE":
            del self.files[name]
            return httpx.Response(204)
        if req.method == "POST":
            if self.start_raises is not None:
                raise self.start_raises
            if self.start_status == 204:
                self.started.append(name)
            return httpx.Response(self.start_status)
        return httpx.Response(405)
