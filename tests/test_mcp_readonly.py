"""#31: hide write tools and write-only rules from read-only keys; add ToolAnnotations everywhere."""
import asyncio
import json

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from meilisearch import Client

from hjernefnutt import mcp_server
from hjernefnutt.auth import ApiKeys
from hjernefnutt.vault import Vault

WRITES = {"write_note", "edit_note", "append_note", "update_properties", "move_note"}


def _sse_json(resp) -> dict:
    if resp.headers.get("content-type", "").startswith("application/json"):
        return resp.json()
    for line in resp.text.splitlines():
        if line.startswith("data: "):
            return json.loads(line[6:])
    raise AssertionError(f"no JSON payload in {resp.text!r}")


def _mcp_app(tmp_path):
    v = Vault("s", tmp_path / "v", Client("http://unused"), tmp_path / "f")
    v.index_text = v.unindex = lambda *a, **k: None
    v.root.mkdir(parents=True, exist_ok=True)
    keys = ApiKeys(tmp_path / "keys.json", "")
    ro = keys.create("reader", readonly=True)["key"]
    rw = keys.create("writer", readonly=False)["key"]
    mcp = mcp_server.build(v, require_key=True)
    mcp_app = mcp.streamable_http_app(streamable_http_path="/mcp", host="0.0.0.0")
    app = FastAPI(lifespan=lambda _: mcp.session_manager.run())
    app.router.routes.extend(mcp_app.routes)

    @app.middleware("http")
    async def auth(request: Request, call_next):
        h = request.headers.get("authorization", "")
        who = keys.lookup(h.removeprefix("Bearer ")) if h.startswith("Bearer ") else None
        if not who:
            return JSONResponse({"error": "unauthorized"}, 401)
        request.state.key, request.state.readonly, request.state.review = who
        return await call_next(request)

    return mcp, app, ro, rw


def test_tool_annotations_on_every_tool(tmp_path):
    v = Vault("s", tmp_path / "v", Client("http://unused"), tmp_path / "f")
    tools = {t.name: t for t in asyncio.run(mcp_server.build(v).list_tools())}
    assert WRITES < set(tools)
    for name, tool in tools.items():
        ann = tool.annotations
        assert ann is not None and ann.open_world_hint is False, name
        if name in ("append_note", "update_properties"):
            assert ann.destructive_hint is False and ann.read_only_hint is not True, name
        elif name in WRITES:
            assert ann.read_only_hint is not True and ann.destructive_hint is not False, name
        else:
            assert ann.read_only_hint is True, name


def test_readonly_key_hides_write_tools_and_rules_over_mcp(tmp_path):
    _, app, ro, rw = _mcp_app(tmp_path)

    def session(client: TestClient, key: str) -> tuple[str, list[dict], dict]:
        hdrs = {"Authorization": f"Bearer {key}", "Accept": "application/json, text/event-stream"}
        r = client.post("/mcp", headers=hdrs, json={
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}},
        })
        assert r.status_code == 200
        sid = r.headers["mcp-session-id"]
        hdrs["Mcp-Session-Id"] = sid
        instructions = _sse_json(r)["result"]["instructions"]
        assert client.post("/mcp", headers=hdrs, json={"jsonrpc": "2.0", "method": "notifications/initialized"}).status_code == 202
        tools = _sse_json(client.post("/mcp", headers=hdrs, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"})).get("result", {})["tools"]
        return instructions, tools, hdrs

    with TestClient(app) as client:
        ro_inst, ro_tools, ro_hdrs = session(client, ro)
        rw_inst, rw_tools, _ = session(client, rw)
        blocked = _sse_json(client.post("/mcp", headers=ro_hdrs, json={
            "jsonrpc": "2.0", "id": 3, "method": "tools/call",
            "params": {"name": "write_note", "arguments": {"path": "x.md", "content": "hi"}},
        }))
        assert blocked["result"]["isError"] is True and "read-only" in blocked["result"]["content"][0]["text"]

    ro_names = {t["name"] for t in ro_tools}
    rw_names = {t["name"] for t in rw_tools}
    assert WRITES.isdisjoint(ro_names) and WRITES < rw_names and ro_names == rw_names - WRITES
    assert ro_inst == mcp_server.READONLY_RULES and rw_inst == mcp_server.RULES
    for word in (*WRITES, "verified:", "proposal", "first write"):
        assert word not in ro_inst

    by_name = {t["name"]: t["annotations"] for t in rw_tools}
    assert all(a["openWorldHint"] is False for a in by_name.values())
    assert by_name["append_note"]["destructiveHint"] is False
    assert by_name["update_properties"]["destructiveHint"] is False
    assert by_name["search"]["readOnlyHint"] is True
