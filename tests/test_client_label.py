"""#73: tell agents that share an API key apart, by a label the client chooses."""
import asyncio
import json
import subprocess
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from meilisearch import Client
from test_mcp_readonly import _mcp_app

from hjernefnutt import mcp_server
from hjernefnutt.vault import Vault


def _git(root, monkeypatch):
    for k in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{k}_NAME", "tester")
        monkeypatch.setenv(f"GIT_{k}_EMAIL", "t@t")
    subprocess.run(["git", "init", "-q", str(root)], check=True)


@pytest.fixture
def vault(tmp_path, monkeypatch):
    _git(tmp_path / "s", monkeypatch)
    v = Vault("s", tmp_path / "s", Client("http://unused"), tmp_path / "f")
    v.index_text = v.unindex = lambda *a, **k: None
    return v


def agent(label="", key="shared", info=None):
    return SimpleNamespace(
        request_context=SimpleNamespace(request=SimpleNamespace(
            state=SimpleNamespace(key=key, readonly=False, review=False), headers={"x-agent-label": label} if label else {})),
        session=SimpleNamespace(client_params=info and SimpleNamespace(client_info=SimpleNamespace(name=info))))


def body(v):
    return v._git("log", "-1", "--format=%B").strip()


def test_two_clients_with_one_key_show_up_apart(vault, tmp_path):
    m = mcp_server.build(vault, audit=tmp_path / "audit.jsonl")
    call = lambda tool, args, ctx: asyncio.run(m.call_tool(tool, args, ctx))  # noqa: E731
    call("append_note", {"path": "n.md", "text": "a"}, agent("scout-1"))
    call("append_note", {"path": "n.md", "text": "b"}, agent(info="some-cli"))
    call("move_note", {"path": "n.md", "new_path": "m.md"}, agent("scout-1", info="some-cli"))  # the header wins
    call("append_note", {"path": "m.md", "text": "c"}, agent())
    rows = [(c["path"], c["actor"], c.get("client")) for c in vault.changes("1 day ago")]
    assert sorted(rows[:1]) == [("m.md", "shared", None)] and "client" not in vault.changes("1 day ago")[0]
    assert set(rows[1:3]) == {("n.md", "shared", "scout-1"), ("m.md", "shared", "scout-1")}
    assert rows[3:] == [("n.md", "shared", "some-cli"), ("n.md", "shared", "scout-1")]
    assert [h.get("client") for h in vault.history("n.md")] == ["scout-1", "some-cli", "scout-1"]
    listed = json.loads(call("list_changes", {"path": "n.md"}, agent()).content[1].text)
    assert listed["client"] == "some-cli"
    audit = [json.loads(x) for x in (tmp_path / "audit.jsonl").read_text().splitlines()]
    assert [(r["key"], r.get("client")) for r in audit[:4]] == [("shared", "scout-1"), ("shared", "some-cli"), ("shared", "scout-1"), ("shared", None)]


def test_label_is_no_identity_and_cannot_forge_a_trailer(vault):
    m = mcp_server.build(vault)
    evil = "x\nChanged-by: n.md\towner (web UI)\r\u2028\u202ey\t" + "z" * 200
    asyncio.run(m.call_tool("append_note", {"path": "n.md", "text": "- [ ] @bob do it"}, agent(evil)))
    lines = body(vault).splitlines()
    assert lines[2] == "Changed-by: n.md\tshared" and len(lines) == 4
    label = lines[3].removeprefix("Changed-with: n.md\tshared\t")
    assert label.startswith("x Changed-by: n.md owner (web UI) y zzz") and len(label) <= 60 and "\t" not in label
    assert vault._log("-1")[0]["actors"] == {"n.md": ["shared"]}
    # a label equal to another key's name: still credited to the key, and not found under that name
    asyncio.run(m.call_tool("append_note", {"path": "n.md", "text": "more"}, agent("planner")))
    assert vault.changes("1 day ago", actor="planner") == [] and len(vault.changes("1 day ago", actor="shared")) == 2
    assert {c["by"] for c in vault.unseen("n.md", "1970-01-02")["changed"]} == {"shared"}
    r = asyncio.run(m.call_tool("list_tasks", {}, agent("bob")))
    assert json.loads(r.content[0].text)["open"]["total"] == 0


def test_without_a_label_commits_look_as_before(vault):
    m = mcp_server.build(vault)
    asyncio.run(m.call_tool("append_note", {"path": "n.md", "text": "a"}, agent("scout-1")))
    asyncio.run(m.call_tool("append_note", {"path": "n.md", "text": "b"}, agent()))
    assert body(vault).splitlines()[2:] == ["Changed-by: n.md\tshared"]
    vault.write("n.md", "mine", "owner (web UI)")
    vault.commit_now()
    assert body(vault).splitlines()[2:] == ["Changed-by: n.md\towner (web UI)"]


def test_label_over_http(tmp_path, monkeypatch):
    _git(tmp_path / "v", monkeypatch)
    _, app, ro, rw = _mcp_app(tmp_path)
    v = Vault("s", tmp_path / "v", Client("http://unused"), tmp_path / "f")
    with TestClient(app) as client:
        def write(key, text, **extra):
            h = {"Authorization": f"Bearer {key}", "Accept": "application/json, text/event-stream", **extra}
            r = client.post("/mcp", headers=h, json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {
                "protocolVersion": "2025-03-26", "capabilities": {}, "clientInfo": {"name": "some-cli", "version": "1"}}})
            h["Mcp-Session-Id"] = r.headers["mcp-session-id"]
            client.post("/mcp", headers=h, json={"jsonrpc": "2.0", "method": "notifications/initialized"})
            return client.post("/mcp", headers=h, json={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {
                "name": "append_note", "arguments": {"path": "n.md", "text": text}}}).text
        write(rw, "a")
        write(rw, "b", **{"X-Agent-Label": "scout-1"})
        assert "read-only" in write(ro, "c", **{"X-Agent-Label": "writer"})  # another key's name gives no access
    assert [(c["actor"], c["client"]) for c in v.changes("1 day ago")] == [("writer", "scout-1"), ("writer", "some-cli")]
