"""MCP server over stdio (JSON-RPC 2.0, one message per line) with read tools for the printfarm app.

The protocol is written by hand from the MCP specification, because the official package requires Python 3.10
and the development environment uses 3.9. Only stdout is used for the protocol; errors go to stderr without
connection data.
"""
from __future__ import annotations

import base64
import json
import sys
from pathlib import Path
from typing import Any, Callable, Dict, IO, List, Optional

import httpx

from tools.mcp_printfarm import filters as F
from tools.mcp_printfarm.client import ReadOnlyClient, ReadOnlyError

ROOT = Path(__file__).resolve().parents[2]
CONFIG = ROOT / "secrets" / "mcp.local.json"
PROTOCOLS = ("2025-06-18", "2025-03-26", "2024-11-05")
VERSION = "0.1.0"


# --- oppsett ------------------------------------------------------------------------------------
class Target:
    def __init__(self, name: str, client: ReadOnlyClient, camera: bool = False) -> None:
        self.name = name
        self.client = client
        self.camera = camera


def _credentials(path: str) -> tuple:
    """Line 1 is the user name, line 2 the password (the same form as secrets/claude-test.local.txt)."""
    p = Path(path)
    if not p.is_absolute():
        p = ROOT / p
    lines = p.read_text(encoding="utf-8").splitlines()
    if len(lines) < 2:
        raise ValueError(f"the login file is missing lines: {p.name}")
    return lines[0].strip(), lines[1].rstrip("\n")


def load_targets(path: Path = CONFIG) -> Dict[str, Target]:
    cfg = json.loads(path.read_text(encoding="utf-8"))
    out: Dict[str, Target] = {}
    for name, t in cfg.get("targets", {}).items():
        user, pw = _credentials(t["credentials"])
        http = httpx.Client(base_url=t["url"].rstrip("/"), timeout=10.0, verify=t.get("verify_tls", True))
        out[name] = Target(name, ReadOnlyClient(http, user, pw), camera=bool(t.get("camera", False)))
    default = cfg.get("default")
    if default in out:  # the default target first
        out = {default: out[default], **{k: v for k, v in out.items() if k != default}}
    return out


# --- tools ------------------------------------------------------------------------------------
class ToolError(Exception):
    pass


def _target_prop(targets: Dict[str, Target]) -> Dict[str, Any]:
    names = list(targets)
    return {"type": "string", "enum": names,
            "description": f"Which app is read. Default: {names[0] if names else 'none'}."}


def _ok(status: int, data: Any, what: str) -> Any:
    if status == 404:
        raise ToolError(f"{what} does not exist")
    if status >= 400:
        raise ToolError(f"{what}: the app answered {status}")
    return data


class Tools:
    def __init__(self, targets: Dict[str, Target]) -> None:
        self.targets = targets

    def target(self, args: Dict[str, Any]) -> Target:
        name = args.get("target") or next(iter(self.targets), None)
        if name not in self.targets:
            raise ToolError(f"unknown target: {name}")
        return self.targets[name]

    def definitions(self) -> List[Dict[str, Any]]:
        tp = _target_prop(self.targets)
        pid = {"type": "string", "description": "The printer's id, as in list_printers."}
        defs = [
            ("health", "Whether the app's monitoring of the printers is running (ok) or has stalled (stalled).", {}, []),
            ("list_printers", "All printers: state, progress, freshness, errors and whether they are simulated.", {}, []),
            ("get_printer", "One printer in detail, with display texts and raw data. Missing values are \"unknown\".",
             {"printer_id": pid}, ["printer_id"]),
            ("printer_temps", "Temperatures in the last 30 minutes (nozzle, bed, chamber).",
             {"printer_id": pid}, ["printer_id"]),
            ("get_job", "State and detail for one job.",
             {"job_id": {"type": "integer", "description": "The job's number."}}, ["job_id"]),
            ("queue_activity", "Background messages from the queue after a sequence number, and the batches in progress.",
             {"after": {"type": "integer", "description": "Sequence number from an earlier call. Without: only the current status."}},
             []),
            ("open_requests", "Open requests in the queue.", {}, []),
        ]
        if any(t.camera for t in self.targets.values()):
            defs.append(("printer_camera", "One still image from the printer's camera. Only for targets where the camera is turned on.",
                         {"printer_id": pid}, ["printer_id"]))
        return [{"name": n, "description": d,
                 "inputSchema": {"type": "object", "properties": {**props, "target": tp}, "required": req,
                                 "additionalProperties": False},
                 "annotations": {"readOnlyHint": True, "destructiveHint": False, "openWorldHint": False}}
                for n, d, props, req in defs]

    def call(self, name: str, args: Dict[str, Any]) -> List[Dict[str, Any]]:
        fn: Optional[Callable[[Target, Dict[str, Any]], Any]] = getattr(self, f"t_{name}", None)
        if fn is None or (name == "printer_camera" and not any(t.camera for t in self.targets.values())):
            raise ToolError(f"unknown tool: {name}")
        t = self.target(args)
        result = fn(t, args)
        if isinstance(result, list):  # ferdig innhold (bilde)
            return result
        return [{"type": "text", "text": json.dumps({"target": t.name, **result}, ensure_ascii=False, indent=1)}]

    @staticmethod
    def _pid(args: Dict[str, Any]) -> str:
        pid = str(args.get("printer_id") or "")
        if not pid:
            raise ToolError("printer_id is missing")
        return pid

    def t_health(self, t: Target, args: Dict[str, Any]) -> Dict[str, Any]:
        status, data = t.client.get_json("/healthz")
        return {"status": data.get("status", F.UNKNOWN), "http": status}

    def t_list_printers(self, t: Target, args: Dict[str, Any]) -> Dict[str, Any]:
        data = _ok(*t.client.get_json("/api/printers"), "the printer list")
        return {"printers": [F.printer_summary(p) for p in data if isinstance(p, dict)]}

    def t_get_printer(self, t: Target, args: Dict[str, Any]) -> Dict[str, Any]:
        pid = self._pid(args)
        p = F.find(_ok(*t.client.get_json("/api/printers"), "the printer list"), pid)
        if p is None:
            raise ToolError(f"printer {pid} does not exist")
        return {"printer": F.printer_detail(p)}

    def t_printer_temps(self, t: Target, args: Dict[str, Any]) -> Dict[str, Any]:
        pid = self._pid(args)
        data = _ok(*t.client.get_json(f"/api/printers/{pid}/temps"), f"printer {pid}")
        return {"printer_id": pid, **F.temps(data)}

    def t_get_job(self, t: Target, args: Dict[str, Any]) -> Dict[str, Any]:
        try:
            jid = int(args.get("job_id"))
        except (TypeError, ValueError):
            raise ToolError("job_id must be an integer")
        return {"job": F.job(_ok(*t.client.get_json(f"/api/jobs/{jid}"), f"job {jid}"))}

    def t_queue_activity(self, t: Target, args: Dict[str, Any]) -> Dict[str, Any]:
        params = {"after": int(args["after"])} if args.get("after") is not None else None
        return F.activity(_ok(*t.client.get_json("/api/activity", params), "the queue activity"))

    def t_open_requests(self, t: Target, args: Dict[str, Any]) -> Dict[str, Any]:
        return {"requests": F.requests(_ok(*t.client.get_json("/api/requests"), "the requests"))}

    def t_printer_camera(self, t: Target, args: Dict[str, Any]) -> List[Dict[str, Any]]:
        if not t.camera:
            raise ToolError(f"the camera is not turned on for the target {t.name}")
        pid = self._pid(args)
        r = t.client.get(f"/api/printers/{pid}/camera")
        mime = r.headers.get("content-type", "").split(";")[0]
        if r.status_code != 200 or not mime.startswith("image/"):
            raise ToolError(f"no camera image from {pid} ({r.status_code})")
        at = r.headers.get("x-captured-at", F.UNKNOWN)
        return [{"type": "text", "text": json.dumps({"target": t.name, "printer_id": pid, "captured_at": at})},
                {"type": "image", "data": base64.b64encode(r.content).decode("ascii"), "mimeType": mime}]


# --- protokoll ----------------------------------------------------------------------------------
class Server:
    def __init__(self, tools: Tools) -> None:
        self.tools = tools

    def handle(self, msg: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        mid = msg.get("id")
        method = msg.get("method")
        if mid is None:  # notification: no answer
            return None
        try:
            result = self._dispatch(method, msg.get("params") or {})
        except _RpcError as e:
            return {"jsonrpc": "2.0", "id": mid, "error": {"code": e.code, "message": e.message}}
        return {"jsonrpc": "2.0", "id": mid, "result": result}

    def _dispatch(self, method: Any, params: Dict[str, Any]) -> Dict[str, Any]:
        if method == "initialize":
            asked = params.get("protocolVersion")
            return {"protocolVersion": asked if asked in PROTOCOLS else PROTOCOLS[0],
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "printfarm", "version": VERSION},
                    "instructions": "Read-only access to the printfarm app. No tool changes anything on printers or the queue."}
        if method == "ping":
            return {}
        if method == "tools/list":
            return {"tools": self.tools.definitions()}
        if method == "tools/call":
            name = params.get("name")
            args = params.get("arguments") or {}
            if not isinstance(args, dict):
                raise _RpcError(-32602, "arguments must be an object")
            try:
                return {"content": self.tools.call(str(name), args), "isError": False}
            except (ToolError, ReadOnlyError) as e:
                return {"content": [{"type": "text", "text": str(e)}], "isError": True}
            except httpx.HTTPError as e:
                return {"content": [{"type": "text", "text": f"the app does not answer ({type(e).__name__})"}],
                        "isError": True}
        raise _RpcError(-32601, f"unknown method: {method}")

    def serve(self, inp: IO[str], out: IO[str]) -> None:
        for line in inp:
            line = line.strip()
            if not line:
                continue
            try:
                msg = json.loads(line)
            except ValueError:
                resp: Optional[Dict[str, Any]] = {"jsonrpc": "2.0", "id": None,
                                                  "error": {"code": -32700, "message": "ugyldig JSON"}}
            else:
                resp = self.handle(msg) if isinstance(msg, dict) else {
                    "jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "invalid request"}}
            if resp is not None:
                out.write(json.dumps(resp, ensure_ascii=False) + "\n")
                out.flush()


class _RpcError(Exception):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def main() -> None:
    try:
        targets = load_targets()
    except (OSError, ValueError, KeyError) as e:
        sys.stderr.write(f"printfarm-mcp: could not read {CONFIG.name}: {type(e).__name__}\n")
        targets = {}
    Server(Tools(targets)).serve(sys.stdin, sys.stdout)
