"""Short confirmations after actions ("Moved to the trash · Undo").

The message is put in a short-lived cookie on the redirect and shown once on the next page. It contains only a
text key with parameters and possibly file numbers for "Undo". The key must begin with ``flash.`` and the undo
action is fixed (restore files from the trash), so a changed cookie cannot show arbitrary text or trigger
other actions.
"""
from __future__ import annotations

import json
from typing import Any, Dict, Iterable, Optional

from starlette.requests import Request
from starlette.responses import Response

from app.i18n import Msg

COOKIE = "pf_flash"
MAX_IDS = 200


def set_flash(resp: Response, msg: Msg, *, undo_restore: Optional[Iterable[int]] = None,
              undo_stock: Optional[int] = None) -> Response:
    data: Dict[str, Any] = {"m": json.loads(msg.to_json())}
    if undo_restore:
        data["u"] = [int(i) for i in list(undo_restore)[:MAX_IDS]]
    if undo_stock:
        data["s"] = int(undo_stock)  # a stock movement that can be undone (docs/features/stock.md)
    resp.set_cookie(COOKIE, json.dumps(data, separators=(",", ":")), max_age=30, httponly=True, samesite="strict", path="/")
    return resp


def read_flash(request: Request) -> Optional[Dict[str, Any]]:
    raw = request.cookies.get(COOKIE)
    if not raw:
        return None
    try:
        data = json.loads(raw)
        m = data["m"]
        key, params = str(m["k"]), m.get("p") or {}
        if not key.startswith("flash.") or not isinstance(params, dict):
            return None
        params = {str(k): str(v)[:200] for k, v in params.items()}
        ids = [int(i) for i in data.get("u") or []][:MAX_IDS]
        stock = int(data["s"]) if data.get("s") else None
    except (ValueError, KeyError, TypeError):
        return None
    return {"msg": Msg(key, **params), "undo_restore": ids, "undo_stock": stock}
