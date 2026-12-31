"""#31: hide write tools and write-only rules from read-only keys; add ToolAnnotations everywhere."""
import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
from meilisearch import Client

from hjernefnutt import mcp_server
from hjernefnutt.auth import ApiKeys
from hjernefnutt.vault import Vault

WRITES = {"write_note", "edit_note", "append_note", "update_properties", "move_note", "roll_over_log"}


def _sse_json(resp) -> dict:
    if resp.headers.get("content-type", "").startswith("application/json"):
        return resp.json()
    for line in resp.text.splitlines():
        if line.startswith("data: "):
            return json.loads(line[6:])
    raise AssertionError(f"no JSON payload in {resp.text!r}")


def _mcp_app(tmp_path, secrets=None, env_token="", *, review=False):
    v = Vault("s", tmp_path / "v", Client("http://unused"), tmp_path / "f")
    v.index_text = v.unindex = lambda *a, **k: None
    v.root.mkdir(parents=True, exist_ok=True)
    keys = ApiKeys(tmp_path / "keys.json", env_token)
    ro = keys.create("reader", readonly=True)["key"]
    writer = keys.create("writer")
    if review:
        keys.set_access(writer["id"], review=True)
    rw = writer["key"]
    mcp = mcp_server.build(v, require_key=True, secrets_access=secrets)
    mcp_app = mcp.streamable_http_app(streamable_http_path="/mcp", host="0.0.0.0")
    app = FastAPI(lifespan=lambda _: mcp.session_manager.run())
    app.router.routes.extend(mcp_app.routes)

    @app.middleware("http")
    async def auth(request: Request, call_next):
        h = request.headers.get("authorization", "")
        who = keys.identity(h.removeprefix("Bearer ")) if h.startswith("Bearer ") else None
        if not who:
            return JSONResponse({"error": "unauthorized"}, 401)
        request.state.key, request.state.readonly, request.state.review, request.state.kid = who
        return await call_next(request)

    return mcp, app, ro, rw


def test_regenerated_key_replaces_the_old_one(tmp_path):
    keys = ApiKeys(tmp_path / "keys.json", "")
    old = keys.create("scout")
    keys.set_access(old["id"], review=True)
    keys.identity(old["key"])
    new = keys.regenerate(old["id"])
    assert new["key"] != old["key"] and new["last_used"] is None
    for k in (keys, ApiKeys(tmp_path / "keys.json", "")):  # also after a restart
        assert k.identity(old["key"]) is None and k.identity(new["key"]) == ("scout", False, True, old["id"])
    assert new["key"] not in (tmp_path / "keys.json").read_text()
    with pytest.raises(FileNotFoundError):
        keys.regenerate("nope")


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
        rw_inst, rw_tools, rw_hdrs = session(client, rw)
        for headers, expected in [(ro_hdrs, "read-only"), (rw_hdrs, "write")]:
            identity = _sse_json(client.post("/mcp", headers=headers, json={
                "jsonrpc": "2.0", "id": 4, "method": "tools/call",
                "params": {"name": "whoami", "arguments": {}},
            }))["result"]
            assert json.loads(identity["content"][0]["text"])["access"] == expected
        blocked = _sse_json(client.post("/mcp", headers=ro_hdrs, json={
            "jsonrpc": "2.0", "id": 3, "method": "tools/call",
            "params": {"name": "write_note", "arguments": {"path": "x.md", "content": "hi"}},
        }))
        assert blocked["result"]["isError"] is True and "read-only" in blocked["result"]["content"][0]["text"]

    # A standalone transport has no application middleware marking the request.
    _, bare_app, _, _ = _mcp_app(tmp_path / "standalone")
    bare_app.user_middleware.clear()
    with TestClient(bare_app) as client:
        _, _, headers = session(client, "")
        blocked = _sse_json(client.post("/mcp", headers=headers, json={
            "jsonrpc": "2.0", "id": 3, "method": "tools/call",
            "params": {"name": "list_notes", "arguments": {}},
        }))
        assert blocked["result"]["isError"] and "no authenticated API key" in blocked["result"]["content"][0]["text"]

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


def test_required_key_guards_reads_and_identity(tmp_path):
    v = Vault("s", tmp_path / "v", Client("http://unused"), tmp_path / "f")
    v.index_status = lambda: {"embedder": "off", "pending": 0}
    (v.root / "n.md").write_text("body")
    m = mcp_server.build(v, require_key=True)

    def ctx(**flags):
        return SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(state=SimpleNamespace(**flags))))

    for context in (None, ctx(), ctx(key="reader", readonly=True), ctx(key="reader", readonly="no", review=False)):
        for name, args in (("read_note", {"path": "n.md"}), ("whoami", {}), ("help", {})):
            with pytest.raises(mcp_server.ToolError, match="no authenticated API key"):
                asyncio.run(m.call_tool(name, args, context))

    for readonly, review, expected in [(True, False, "read-only"), (False, True, "review"), (False, False, "write")]:
        context = ctx(key="reader", readonly=readonly, review=review)
        info = json.loads(asyncio.run(m.call_tool("whoami", {}, context)).content[0].text)
        assert info["access"] == expected and info["name"] == "reader"
        assert "body" in asyncio.run(m.call_tool("read_note", {"path": "n.md"}, context)).content[0].text

    trusted = json.loads(asyncio.run(mcp_server.build(v).call_tool("whoami", {})).content[0].text)
    assert trusted["name"] == "agent" and trusted["access"] == "write"


def test_secret_rules_only_when_usable(tmp_path):
    """The secrets tools and how to use them show for named keys, and only while Bitwarden is connected."""
    connected = []
    _, app, ro, rw = _mcp_app(tmp_path, lambda: connected, "shared-token")
    with TestClient(app) as client:
        def tools(key):
            hdrs = {"Authorization": f"Bearer {key}", "Accept": "application/json, text/event-stream"}
            r = client.post("/mcp", headers=hdrs, json={
                "jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}})
            hdrs["Mcp-Session-Id"] = r.headers["mcp-session-id"]
            client.post("/mcp", headers=hdrs, json={"jsonrpc": "2.0", "method": "notifications/initialized"})
            listed = _sse_json(client.post("/mcp", headers=hdrs, json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"}))["result"]["tools"]
            return {t["name"] for t in listed} & mcp_server.SECRET_TOOLS

        def rules(key):
            r = client.post("/mcp", headers={"Authorization": f"Bearer {key}", "Accept": "application/json, text/event-stream"}, json={
                "jsonrpc": "2.0", "id": 1, "method": "initialize",
                "params": {"protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}})
            return _sse_json(r)["result"]["instructions"]
        assert rules(rw) == mcp_server.RULES
        assert not tools(rw) and not tools(ro)
        connected.append("bitwarden")
        assert tools(rw) == mcp_server.SECRET_TOOLS and not tools("shared-token")
        assert tools(ro) == {"list_secrets", "request_secret", "read_secret", "propose_secret_change"}
        assert rules(rw) == mcp_server.RULES + mcp_server.SECRET_RULES + mcp_server.SECRET_WRITE_RULES
        assert rules(ro) == mcp_server.READONLY_RULES + mcp_server.SECRET_RULES
        assert rules("shared-token") == mcp_server.RULES


@pytest.mark.parametrize("access", ["read-only", "review", "write", "shared"])
def test_product_help_matches_live_discovery(tmp_path, access):
    from hjernefnutt.release import VERSION

    connected = [object()]  # no catalog or provider calls needed for help
    _, app, ro, rw = _mcp_app(tmp_path, lambda: connected, "shared-token", review=access == "review")
    key = {"read-only": ro, "shared": "shared-token"}.get(access, rw)
    with TestClient(app) as client:
        headers = {"Authorization": f"Bearer {key}", "Accept": "application/json, text/event-stream"}

        def rpc(method, **params):
            r = client.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
            if method == "initialize":
                headers["Mcp-Session-Id"] = r.headers["mcp-session-id"]
            return _sse_json(r)["result"]

        def call(name, **args):
            res = rpc("tools/call", name=name, arguments=args)
            assert not res.get("isError"), res
            return json.loads(res["content"][0]["text"])

        init = rpc("initialize", protocolVersion="2025-03-26", capabilities={}, clientInfo={"name": "t", "version": "1"})
        client.post("/mcp", headers=headers, json={"jsonrpc": "2.0", "method": "notifications/initialized"})
        assert "help()" in init["instructions"]
        index = call("help")
        identity = call("whoami")
        assert index["version"] == identity["version"] == VERSION != "unknown"
        assert index["access"] == identity["access"] == ("write" if access == "shared" else access)
        assert set(index["tools"]) == {t["name"] for t in rpc("tools/list")["tools"]}
        assert "help" in index["tools"] and "content" not in index
        assert {"tasks", "search", "channels", "permissions", "what's new"} <= set(index["topics"])
        docs = {k: call("help", topic=k)["content"] for k in index["topics"]}
        assert "grep_notes" in docs["search"] and "semantic" in docs["search"]
        assert "wait_for_change" in docs["channels"] and "list_tasks" in docs["tasks"]
        assert ("append_note" in docs["channels"]) == ("writing" in docs) == (access != "read-only")
        if access == "review":
            assert "proposal" in docs["writing"] and "move_note" not in index["tools"]
        if access == "shared":
            assert "secrets" not in docs
        else:
            assert "propose_secret_change" in docs["secrets"] and "overrides" in docs["permissions"]
            assert ("create_secret" in docs["secrets"]) == ("create_secret" in index["tools"]) == (access == "write")
        assert call("help", topic="  WHAT’S NEW ")["content"] == docs["what's new"]
        connected.clear()
        # Same session, different integration state. Arbitrary topics must never become file paths.
        hidden = call("help", topic="secrets")
        assert "content" not in hidden and "secrets" not in hidden["topics"]
        assert not mcp_server.SECRET_TOOLS.intersection(hidden["tools"])
        assert call("help", topic="../docs/bitwarden.md") == hidden
        assert "secret" not in call("help", topic="changelog")["content"].lower()


def test_recent_help_starts_with_installed_version_and_limits_context(monkeypatch):
    from hjernefnutt import mcp_help, release

    monkeypatch.setattr(release, "VERSION", "1.2.3")
    monkeypatch.setattr(release, "changelog", lambda: """# Releases
## 1.2.4 (future)
- Unreleased
## 1.2.3 (today)
- Current
  continuation
- Optional feature
  requiring Bitwarden
## 1.2.2 (earlier)
- Earlier
## 1.2.1 (earlier)
- Third
## 1.2.0 (old)
- Old
""")
    mcp_help._recent.cache_clear()
    try:
        news = mcp_help.lookup("what's new", "read-only", [])["content"]
        assert news.startswith("## 1.2.3") and "continuation" in news and "Third" in news
        assert "Unreleased" not in news and "Old" not in news and "Optional" not in news
        assert "Optional" in mcp_help.lookup("what's new", "read-only", ["list_secrets"])["content"]
    finally:
        mcp_help._recent.cache_clear()
