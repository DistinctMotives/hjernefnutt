"""Issue 11: an audit line per MCP tool call (key, tool, compact args, never note text), counted in /api/keys."""
import asyncio
import json
import stat
from types import SimpleNamespace

from meilisearch import Client

from hjernefnutt import mcp_server
from hjernefnutt.vault import Vault
from test_app import app, client  # noqa: F401  (fixtures)

SECRET = "zebracorn savings plan"


def ctx(key):
    return SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(state=SimpleNamespace(key=key))))


def test_tool_calls_are_audited_without_note_text(tmp_path):
    (tmp_path / "v").mkdir()
    (tmp_path / "v" / "plan.md").write_text(f"# Plan\n{SECRET}\n")
    v = Vault("x", tmp_path / "v", Client("http://127.0.0.1:1"), tmp_path / "f")
    log = tmp_path / "files" / "mcp-audit.jsonl"
    m = mcp_server.build(v, audit=log)
    m._tool_manager.get_tool("search").fn = lambda **kw: [{"path": "plan.md"}]  # no Meilisearch needed
    asyncio.run(m.call_tool("search", {"query": "plan " * 100, "limit": 5}, ctx("scout")))
    asyncio.run(m.call_tool("read_note", {"path": "plan.md"}, ctx("scout")))
    text = log.read_text()
    recs = [json.loads(line) for line in text.splitlines()]
    assert [(r["key"], r["tool"]) for r in recs] == [("scout", "search"), ("scout", "read_note")]
    assert SECRET not in text and recs[0]["results"] == 1 and recs[1]["chars"] > len(SECRET)
    assert len(recs[0]["args"]["query"]) <= 201 and recs[0]["args"]["limit"] == "5" and recs[1]["args"] == {"path": "plan.md"}
    assert stat.S_IMODE(log.stat().st_mode) == 0o600
    try:
        asyncio.run(m.call_tool("read_note", {"path": "missing.md"}, ctx("scout")))
    except Exception:
        pass
    assert json.loads(log.read_text().splitlines()[-1])["error"] == "FileNotFoundError"


def test_audit_failure_does_not_fail_the_call(tmp_path):
    (tmp_path / "a.md").write_text("x")
    (tmp_path / "blocker").write_text("")  # a file where the log's folder should be
    m = mcp_server.build(Vault("x", tmp_path, Client("http://127.0.0.1:1"), tmp_path / "f"), audit=tmp_path / "blocker" / "a.jsonl")
    assert not asyncio.run(m.call_tool("read_note", {"path": "a.md"})).is_error


def test_audit_rotates(tmp_path):
    p = tmp_path / "a.jsonl"
    for i in range(30):
        mcp_server.audit_write(p, {"i": i}, max_bytes=100)
    old = p.with_name("a.jsonl.1")
    assert p.stat().st_size <= 100 and old.exists() and not p.with_name("a.jsonl.2").exists()
    assert json.loads(p.read_text().splitlines()[-1]) == {"i": 29}


def test_keys_listing_counts_reads_and_searches(app, client):  # noqa: F811
    app.keys.create("reader-bot")
    for tool in ("search", "grep_notes", "read_note", "read_notes", "read_note", "write_note"):
        mcp_server.audit_write(app.AUDIT, {"time": "2999-01-01T00:00:00+00:00", "key": "reader-bot", "tool": tool})
    mcp_server.audit_write(app.AUDIT, {"time": "2000-01-01T00:00:00+00:00", "key": "reader-bot", "tool": "search"})
    k = next(k for k in client.get("/api/keys").json() if k["name"] == "reader-bot")
    assert (k["reads_7d"], k["searches_7d"]) == (3, 2)


def test_each_agent_write_is_its_own_commit(tmp_path, monkeypatch):
    """Two agents editing within the same minute stay apart in git, so the change marks can credit each line."""
    import subprocess
    for k in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{k}_NAME", "tester")
        monkeypatch.setenv(f"GIT_{k}_EMAIL", "t@t")
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    v = Vault("x", tmp_path, Client("http://127.0.0.1:1"), tmp_path / "f")
    v.index_text = v.unindex = lambda *a, **k: None
    v.write("n.md", "one\ntwo\n", "owner (web UI)"); v.git_sync()
    m = mcp_server.build(v)
    agent = lambda k: SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(
        state=SimpleNamespace(key=k, readonly=False, review=False))))
    asyncio.run(m.call_tool("edit_note", {"path": "n.md", "old": "one", "new": "ONE"}, agent("scout")))
    asyncio.run(m.call_tool("append_note", {"path": "n.md", "text": "three"}, agent("planner")))
    assert [c["actors"] for c in v._log("-n2")] == [{"n.md": ["planner"]}, {"n.md": ["scout"]}]
    u = v.unseen("n.md", "1 day ago")
    assert u["edits"] == 2 and {c["line"]: c["by"] for c in u["changed"]} == {1: "scout", 3: "planner"}
