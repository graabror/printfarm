"""The page a form's answer belongs to. The answer to a form that shows a message has the form's own address (such as
/files/bulk), which cannot be opened again, and browsers send no Referer here (security_headers in app.py), so the page
is worked out from the address: the nearest page above it. The menu marks it, and the language switch goes to it."""
from __future__ import annotations

import inspect
import re
from typing import Any, Iterable

from fastapi.responses import HTMLResponse
from fastapi.routing import APIRoute

# Forms whose address does not stand under the page that shows the answer
ELSEWHERE = {
    "/admin/setup": "/admin/backup", "/admin/rows": "/admin/racks", "/admin/racks-colour": "/admin/racks",
    "/admin/login-mode": "/admin/remote", "/admin/notify": "/settings/notify", "/slice-jobs": "/files", "/requests": "/files",
    "/folders": "/files",
}
# A printer's own settings, which operators may open; the list above them is for administrators
PRINTER = re.compile(r"/admin/printers/([^/]+)(?:/accept-cert)?")


def _opens(route: Any, path: str) -> bool:
    """True when the address opens a page: /files/{file_id} also fits /files/bulk, but that is no number."""
    if not isinstance(route, APIRoute) or "GET" not in route.methods or route.response_class is not HTMLResponse:
        return False
    m = route.path_regex.match(path)
    if m is None:
        return False
    params = inspect.signature(route.endpoint).parameters
    return all(v.isdecimal() for k, v in m.groupdict().items() if k in params and params[k].annotation in (int, "int"))


def page_of(routes: Iterable[Any], path: str) -> str:
    """The page to mark and go back to for a form sent to `path`, or the start page when there is none."""
    routes = list(routes)
    m = PRINTER.fullmatch(path)
    if m and not any(getattr(r, "path", "") == path for r in routes):  # /admin/printers/export is no printer
        return f"/admin/printers/{m.group(1)}/edit"
    while path.strip("/"):
        if path in ELSEWHERE:
            return ELSEWHERE[path]
        if any(_opens(r, path) for r in routes):
            return path
        path = path.rpartition("/")[0]
    return "/"
