"""Read access for Claude via MCP (docs/features/statistics.md): read only, an allowlist of fields, unknown
for missing data, and the camera tool exists only when it is turned on.
"""
from __future__ import annotations

import io
import json

import httpx
import pytest

from app.domain.status import StatusDelta
from tests.conftest import FakeClock, Services
from tests.test_web import build
from tests.test_web_jobs import upload, web  # noqa: F401  (fikstur)
from tools.mcp_printfarm import filters as F
from tools.mcp_printfarm.client import ReadOnlyClient, ReadOnlyError, path_allowed
from tools.mcp_printfarm.server import Server, Target, Tools

SECRETS = ("10.0.0.", "192.168.", "hemmelig-kode", "01P00A123456789", "rtsps://")


def _record(client):
    sent = []
    client.event_hooks["request"].append(lambda req: sent.append((req.method, req.url.path)))
    return sent


def _server(http, user="admin", pw=None, camera=False):
    from tests.conftest import ADMIN_PW
    t = Target("local", ReadOnlyClient(http, user, pw or ADMIN_PW), camera=camera)
    return Server(Tools({"local": t}))


def _call(server, name, **args):
    r = server.handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": name, "arguments": args}})
    return r["result"]


def _json(result):
    assert not result["isError"], result
    return json.loads(result["content"][0]["text"])


def test_protocol_initialize_list_and_unknown_method():
    s = Server(Tools({}))
    init = s.handle({"jsonrpc": "2.0", "id": 1, "method": "initialize",
                     "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "x"}}})
    assert init["result"]["protocolVersion"] == "2025-06-18" and "tools" in init["result"]["capabilities"]
    assert s.handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None
    names = [t["name"] for t in s.handle({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})["result"]["tools"]]
    assert "printer_camera" not in names and "list_printers" in names
    assert s.handle({"jsonrpc": "2.0", "id": 3, "method": "resources/list"})["error"]["code"] == -32601
    out = io.StringIO()
    s.serve(io.StringIO('{"jsonrpc":"2.0","id":9,"method":"ping"}\nikke json\n'), out)
    lines = [json.loads(x) for x in out.getvalue().splitlines()]
    assert lines[0] == {"jsonrpc": "2.0", "id": 9, "result": {}} and lines[1]["error"]["code"] == -32700


def test_every_tool_is_marked_read_only():
    tools = Tools({"local": Target("local", None, camera=True)}).definitions()
    assert tools and all(t["annotations"]["readOnlyHint"] and not t["annotations"]["destructiveHint"] for t in tools)
    assert "printer_camera" in [t["name"] for t in tools]


def test_client_has_no_write_methods_and_refuses_paths_off_the_list():
    for m in ("post", "put", "patch", "delete", "request"):
        assert not hasattr(ReadOnlyClient, m)
    for bad in ("/api/printers/p1s/control", "/api/printers/p1s/files/fetch", "/admin/printers", "/logout",
                "/api/printers/../admin", "/api/jobs/1/start"):
        assert not path_allowed(bad), bad
    c = ReadOnlyClient(httpx.Client(transport=httpx.MockTransport(lambda r: httpx.Response(500))), "u", "p")
    with pytest.raises(ReadOnlyError):
        c.get("/api/printers/p1s/control")


def test_printers_only_whitelisted_fields_and_unknowns(clock):
    m, f, app = build(clock, Services())
    from starlette.testclient import TestClient
    with TestClient(app) as http:
        sent = _record(http)
        s = _server(http)
        listed = _json(_call(s, "list_printers"))
        detail = _json(_call(s, "get_printer", printer_id="core"))
        temps = _json(_call(s, "printer_temps", printer_id="p1s"))
        assert _json(_call(s, "health"))["target"] == "local"
        missing = _call(s, "get_printer", printer_id="finnes-ikke")
    assert missing["isError"]
    by_id = {p["id"]: p for p in listed["printers"]}
    assert by_id["p1s"]["state_code"] == "PRINTING" and by_id["p1s"]["errors"][0]["code"] == "E1"
    core = detail["printer"]
    assert core["fields"]["state"] == F.UNKNOWN and core["progress_value"] == F.UNKNOWN
    assert "camera_lan" not in core["fields"] and "photo" not in core and "control" not in core
    assert set(core) <= set(F.DETAIL_KEYS) | {"eta", "since", "errors", "display", "fields", "connection",
                                              "freshness"}
    assert all(p["at"][4] == "-" or p["at"] == F.UNKNOWN for p in temps["points"])
    # Only one POST (the login), the rest GET.
    assert [x for x in sent if x[0] != "GET"] == [("POST", "/login")]


def test_secret_values_in_app_output_never_pass_the_filter():
    p = {"id": "p1s", "name": "P1S", "host": "10.0.0.17", "serial": "01P00A123456789", "access_code": "hemmelig-kode",
         "d": {"state": "Printing", "address": "192.168.1.9"}, "camera_url": "rtsps://10.0.0.17/x",
         "fields": {"camera_lan": {"known": True, "value": "rtsps://10.0.0.17"}, "state": {"known": True,
                                                                                         "value": "PRINTING"}},
         "errors": [{"code": "E1", "text": "x", "host": "10.0.0.17"}]}
    text = json.dumps([F.printer_summary(p), F.printer_detail(p)])
    assert not any(s in text for s in SECRETS)
    assert F.printer_detail(p)["fields"]["state"] == "PRINTING"


def test_camera_tool_only_when_enabled(clock):
    m, f, app = build(clock, Services())
    from starlette.testclient import TestClient
    with TestClient(app) as http:
        off = _server(http, camera=False)
        assert _call(off, "printer_camera", printer_id="p1s")["isError"]
        on = _server(http, camera=True)
        r = _call(on, "printer_camera", printer_id="p1s")
    if r["isError"]:  # no camera on this printer
        assert "kamerabilde" in r["content"][0]["text"]
    else:
        assert [x["type"] for x in r["content"]] == ["text", "image"] and r["content"][1]["data"]


def test_job_activity_and_requests_with_operator_login(web):  # noqa: F811
    svc, factory, jobs, c, tmp = web
    with c:
        sent = _record(c)
        s = _server(c, "ola", "operatør-passord-1")
        act = _json(_call(s, "queue_activity"))
        assert isinstance(act["seq"], int) and act["events"] == []
        assert _json(_call(s, "open_requests"))["requests"] == []
        assert _call(s, "get_job", job_id=999999)["isError"]
        assert _call(s, "get_job", job_id="x")["isError"]
    assert [x for x in sent if x[0] != "GET"] == [("POST", "/login")]


def test_wrong_password_gives_error_without_values(clock):
    m, f, app = build(clock, Services())
    from starlette.testclient import TestClient
    with TestClient(app) as http:
        s = _server(http, "admin", "feil-passord-xyz")
        r = _call(s, "list_printers")
    assert r["isError"] and "feil-passord-xyz" not in r["content"][0]["text"]
