"""HTTP client that can only read.

The user (``claude-test``) is an operator, so the app does not stop changes from it. Therefore this layer is
the safeguard: after the login only GET is sent, and only to paths on the allowlist. Other methods do not
exist in the class.
"""
from __future__ import annotations

import re
from typing import Any, Optional, Tuple

import httpx

# Paths the client can read. Everything else is refused before it is sent.
ALLOWED_PATHS = (
    re.compile(r"/healthz"),
    re.compile(r"/api/printers"),
    re.compile(r"/api/printers/[A-Za-z0-9_.-]{1,64}/temps"),
    re.compile(r"/api/printers/[A-Za-z0-9_.-]{1,64}/camera"),
    re.compile(r"/api/jobs/\d{1,12}"),
    re.compile(r"/api/activity"),
    re.compile(r"/api/requests"),
)
_CSRF = re.compile(r'name="csrf" value="([^"]+)"')


class ReadOnlyError(Exception):
    """A call that is not allowed or did not succeed. The text never contains connection data."""


def path_allowed(path: str) -> bool:
    return any(p.fullmatch(path) for p in ALLOWED_PATHS)


class ReadOnlyClient:
    def __init__(self, http: httpx.Client, username: str, password: str) -> None:
        self._http = http
        self._username = username
        self._password = password
        self._logged_in = False

    def _login(self) -> None:
        page = self._http.get("/login", follow_redirects=False)
        if page.status_code in (302, 303) and not page.headers.get("location", "").startswith("/login"):
            self._logged_in = True  # already logged in, or login is off for this network
            return
        m = _CSRF.search(page.text)
        if page.status_code != 200 or m is None:
            raise ReadOnlyError(f"innloggingssiden svarte {page.status_code}")
        # The only POST the client sends.
        r = self._http.post("/login", data={"username": self._username, "password": self._password,
                                            "csrf": m.group(1)}, follow_redirects=False)
        if r.status_code != 303:
            raise ReadOnlyError(f"innloggingen ble avvist ({r.status_code})")
        self._logged_in = True

    def get(self, path: str, params: Optional[dict] = None) -> httpx.Response:
        if not path_allowed(path):
            raise ReadOnlyError(f"the path is not on the read allowlist: {path}")
        if not self._logged_in and path != "/healthz":
            self._login()
        r = self._http.get(path, params=params, follow_redirects=False)
        if path != "/healthz" and _needs_login(r):
            self._logged_in = False
            self._login()
            r = self._http.get(path, params=params, follow_redirects=False)
            if _needs_login(r):
                raise ReadOnlyError("appen krever fortsatt innlogging")
        return r

    def get_json(self, path: str, params: Optional[dict] = None) -> Tuple[int, Any]:
        r = self.get(path, params)
        try:
            return r.status_code, r.json()
        except ValueError:
            raise ReadOnlyError(f"the answer from {path} was not JSON ({r.status_code})")

    def close(self) -> None:
        self._http.close()


def _needs_login(r: httpx.Response) -> bool:
    return r.status_code == 401 or (r.status_code in (302, 303)
                                    and r.headers.get("location", "").startswith("/login"))
