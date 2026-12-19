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
    last = json.loads(log.read_text().splitlines()[-1])
    assert last["error"] == "FileNotFoundError" and last["message"] == "missing.md"
    try:  # a bad argument: pydantic's message would include the input, which can be note text
        asyncio.run(m.call_tool("append_note", {"path": "plan.md", "text": {"x": SECRET}}, ctx("scout")))
    except Exception:
        pass
    text = log.read_text()
    last = json.loads(text.splitlines()[-1])
    assert SECRET not in text and last["error"] == "ValidationError" and "text" in last["message"]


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
    mcp_server.audit_write(app.AUDIT, {"time": "2999-01-01T00:00:00+00:00", "key": "reader-bot", "tool": "read_note", "error": "FileNotFoundError"})
    mcp_server.audit_write(app.AUDIT, {"time": "2000-01-01T00:00:00+00:00", "key": "reader-bot", "tool": "search"})
    k = next(k for k in client.get("/api/keys").json() if k["name"] == "reader-bot")
    assert (k["reads_7d"], k["searches_7d"], k["errors_7d"]) == (4, 2, 1)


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


def test_owner_cannot_interleave_with_mcp_or_approval(app, monkeypatch):  # noqa: F811
    from concurrent.futures import ThreadPoolExecutor

    v = app.shared
    path = "commit-boundaries.md"
    pid = app.chat.propose(app.private, path, "approved", "test", v, kind="append")
    commit = v.commit_now
    probes = []

    def competing_writer():
        if not v.lock.acquire(blocking=False):
            return False
        v.lock.release()
        return True

    with ThreadPoolExecutor(max_workers=1) as pool:
        def checked_commit():
            # Probe outside commit_now's own lock, at both edges of the mutation.
            probes.append(pool.submit(competing_writer).result(timeout=5))
            return commit()

        monkeypatch.setattr(v, "commit_now", checked_commit)
        asyncio.run(mcp_server.build(v).call_tool("append_note", {"path": path, "text": "direct"}))
        app.approve(pid)
    assert probes == [False, False, False, False]
    assert v.read(path).splitlines() == ["direct", "approved"]


def test_activity_counts_from_the_audit_log(app, client):  # noqa: F811
    from datetime import datetime, timezone
    for p in (app.AUDIT, app.AUDIT.with_name(app.AUDIT.name + ".1")):  # only this test's records: other tests call the app's MCP
        p.unlink(missing_ok=True)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    for rec in ({"tool": "search", "args": {"query": "vpn"}, "results": 0, "ms": 40},
                {"tool": "search", "args": {"query": "vpn"}, "results": 2, "ms": 60},
                {"tool": "grep_notes", "args": {"query": "fortigate"}, "results": 0, "ms": 5},
                {"tool": "read_note", "args": {"path": "net.md"}, "chars": 10, "ms": 1},
                {"tool": "append_note", "args": {"path": "journal/x.md"}, "ms": 9},
                {"tool": "edit_note", "args": {"path": "net.md"}, "error": "ConflictError", "ms": 3},
                {"tool": "wait_for_change", "ms": 600000}):
        mcp_server.audit_write(app.AUDIT, {"time": now, "key": "scout"} | rec)
    mcp_server.audit_write(app.AUDIT, {"time": "2000-01-01T00:00:00+00:00", "key": "old", "tool": "search"})
    r = client.get("/api/activity").json()
    assert r["totals"]["today"] == {"search": 3, "read": 1, "write": 2, "other": 1, "errors": 1}
    assert r["per_day"][-1]["search"] == 3 and len(r["per_day"]) == 14
    scout = next(k for k in r["keys"] if k["name"] == "scout")
    assert (scout["search"], scout["errors"]) == (3, 1) and "old" not in {k["name"] for k in r["keys"]}
    assert r["searches"][0] == {"name": "vpn", "count": 2} and r["no_results_total"] == 2
    assert {x["name"] for x in r["no_results"]} == {"vpn", "fortigate"}
    assert r["writes"] == [{"name": "journal/x.md", "count": 1}]  # the failed edit isn't a write
    assert r["ms"]["p95"] < 600000  # the long poll stays out of the timings
    assert any(e["tool"] == "edit_note" and e["error"] == "ConflictError" and e["target"] == "net.md" for e in r["errors"])


def test_grep_text_is_audited_as_its_query(tmp_path):
    (tmp_path / "v").mkdir()
    v = Vault("x", tmp_path / "v", Client("http://127.0.0.1:1"), tmp_path / "f")
    log = tmp_path / "a.jsonl"
    m = mcp_server.build(v, audit=log)
    m._tool_manager.get_tool("grep_notes").fn = lambda **kw: []
    asyncio.run(m.call_tool("grep_notes", {"text": "fortigate"}, ctx("scout")))
    r = json.loads(log.read_text())
    assert r["args"] == {"query": "fortigate"} and r["results"] == 0


def test_live_feed_picks_up_where_the_page_left_off(app, client):  # noqa: F811
    live = app.Live(size=5)
    live.loaded = True  # skip loading the audit log
    for i in range(3):
        live.add({"tool": "search", "i": i})
    reset, recs = live.after("")
    assert not reset and [r["i"] for _, r in recs] == [0, 1, 2]
    last = recs[1][0]
    assert live.after(last) == (False, [recs[2]])  # a reconnect gets only what it missed
    assert live.after(f"{live.boot}.{live.n}") == (False, [])
    reset, recs = live.after("other-boot.2")  # the server restarted: start over
    assert reset and len(recs) == 3
    for i in range(3, 10):
        live.add({"tool": "search", "i": i})
    reset, recs = live.after(last)  # fell out of the buffer: start over with what's left
    assert reset and [r["i"] for _, r in recs] == [5, 6, 7, 8, 9]


def test_audit_records_reach_the_live_feed(app, client):  # noqa: F811
    app.live.load()
    mcp_server.audit_write(app.AUDIT, {"time": "2999-01-01T00:00:00+00:00", "key": "live-bot", "tool": "whoami"})
    assert app.live.recs[-1][1]["key"] == "live-bot"


def test_live_feed_shows_the_diff_of_each_agent_write(app, client, tmp_path, monkeypatch):  # noqa: F811
    """Two writes in the same second each point at their own commit, through the audit record."""
    import subprocess
    for k in ("AUTHOR", "COMMITTER"):
        monkeypatch.setenv(f"GIT_{k}_NAME", "tester")
        monkeypatch.setenv(f"GIT_{k}_EMAIL", "t@t")
    subprocess.run(["git", "init", "-q", str(tmp_path / "v")], check=True)
    v = Vault("x", tmp_path / "v", Client("http://127.0.0.1:1"), tmp_path / "f")
    v.index_text = v.unindex = lambda *a, **k: None
    v.write("n.md", "one\n", "owner (web UI)"); v.git_sync()
    monkeypatch.setattr(app, "shared", v)
    log = tmp_path / "a.jsonl"
    m = mcp_server.build(v, audit=log)
    agent = lambda k: SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(
        state=SimpleNamespace(key=k, readonly=False, review=False))))
    asyncio.run(m.call_tool("append_note", {"path": "n.md", "text": "two"}, agent("scout")))
    asyncio.run(m.call_tool("edit_note", {"path": "n.md", "old": "two", "new": "TWO"}, agent("scout")))
    asyncio.run(m.call_tool("read_note", {"path": "n.md"}, agent("scout")))
    recs = [json.loads(x) for x in log.read_text().splitlines()]
    assert recs[0]["commit"] != recs[1]["commit"] and "commit" not in recs[2]
    diffs = [client.get("/api/live/diff", params={"commit": r["commit"], "path": "n.md"}).json()["diff"] for r in recs[:2]]
    assert "+two" in diffs[0] and "-two" in diffs[1] and "+TWO" in diffs[1]


def test_common_wrong_argument_names_still_work(tmp_path):
    import pytest
    v = Vault("x", tmp_path, Client("http://unused"), tmp_path / "f")
    v.index_text = v.unindex = lambda *a, **k: None
    log = tmp_path / "audit.jsonl"
    m = mcp_server.build(v, audit=log)
    call = lambda name, args: asyncio.run(m.call_tool(name, args))
    call("write_note", {"file": "n.md", "text": "one\ntwo\n"})  # file → path, text → content
    asyncio.run(m.call_tool("read_note", {"note": "n.md"}, ctx("scout")))
    assert json.loads(log.read_text().splitlines()[-1])["args"] == {"path": "n.md"}  # logged under the real name
    call("append_note", {"path": "n.md", "content": "three"})  # the most common one: content instead of text
    call("edit_note", {"path": "n.md", "old_text": "two", "new_text": "TWO"})
    assert v.read("n.md") == "one\nTWO\nthree\n"
    assert "TWO" in str(call("read_note", {"path": "n.md", "lines": 2}))  # a number for lines
    assert "three" in str(call("read_notes", {"paths": "n.md"}))  # one path as a string
    assert "n.md" in str(call("grep_notes", {"query": "three"}))
    call("append_note", {"path": "n.md", "text": "four", "content": "ignored"})  # the real name wins
    assert v.read("n.md").endswith("four\n")
    with pytest.raises(Exception, match="text"):  # nothing usable: still the clear error
        call("append_note", {"path": "n.md"})


def test_notes_read_often_but_not_updated(tmp_path, monkeypatch):
    from datetime import datetime, timedelta, timezone
    now = datetime.now(timezone.utc)
    ago = lambda d: (now - timedelta(days=d)).isoformat(timespec="seconds")
    (tmp_path / "v" / "journal").mkdir(parents=True)
    for name, text in {"old.md": "# Old\n", "busy.md": "# Busy\n", "fresh.md": "# Fresh\n", "few.md": "# Few\n",
                       "journal/j.md": "# J\n", "kept.md": f"---\nreviewed: {now.date()}\n---\n# Kept\n",
                       "rekept.md": "---\nreviewed: 2000-01-01\n---\n# Rekept\n"}.items():
        (tmp_path / "v" / name).write_text(text)
    v = Vault("x", tmp_path / "v", Client("http://127.0.0.1:1"), tmp_path / "f")
    old = {p: ago(100) for p in ("old.md", "busy.md", "few.md", "journal/j.md", "kept.md", "rekept.md", "gone.md")}
    monkeypatch.setattr(v, "last_commit_dates", lambda: old | {"fresh.md": ago(5)})
    log = tmp_path / "a.jsonl"
    reads = lambda tool, arg, n, days=1, **kw: [mcp_server.audit_write(log, {"time": ago(days), "key": "k", "tool": tool, "args": arg} | kw)
                                                for _ in range(n)]
    reads("read_note", {"path": "old.md"}, 3)
    log.rename(log.with_name("a.jsonl.1"))  # what the rotated file holds counts too
    # read_notes paths are logged as a JSON list cut at 200 characters: only whole names count
    reads("read_notes", {"paths": json.dumps(["old.md", "./busy.md"])}, 2)
    reads("read_notes", {"paths": '["busy.md", "rekept.md", "' + "x" * 180 + "…"}, 5)
    reads("read_note", {"path": "old.md"}, 9, days=40)  # outside the window
    reads("read_note", {"path": "old.md"}, 9, error="FileNotFoundError")
    for p in ("fresh.md", "few.md", "journal/j.md", "kept.md", "gone.md", "../p/money.md", "rekept.md"):
        reads("read_note", {"path": p}, 4 if p == "few.md" else 6)
    got = mcp_server.read_not_updated(v, log)
    assert [(x["path"], x["reads"]) for x in got] == [("rekept.md", 11), ("busy.md", 7), ("old.md", 5)]
    assert got[0]["last_change"] == old["rekept.md"] and mcp_server.read_not_updated(v, None) == []
    r = json.loads(asyncio.run(mcp_server.build(v, audit=log).call_tool("brain_health", {"limit": 2})).content[0].text)
    assert r["read_not_updated"]["total"] == 3 and [x["path"] for x in r["read_not_updated"]["items"]] == ["rekept.md", "busy.md"]


def test_health_page_lists_read_often_notes(app, client, monkeypatch):  # noqa: F811
    from datetime import datetime, timezone
    (app.shared.root / "relied.md").write_text("# Relied on\n")
    monkeypatch.setattr(app.shared, "last_commit_dates", lambda: {"relied.md": "2000-01-01T00:00:00+00:00"})
    for _ in range(5):
        mcp_server.audit_write(app.AUDIT, {"time": datetime.now(timezone.utc).isoformat(timespec="seconds"), "key": "k",
                                           "tool": "read_note", "args": {"path": "relied.md"}})
    r = client.get("/api/health").json()
    assert r["mcp"]["read_not_updated"] == [{"path": "relied.md", "reads": 5, "last_change": "2000-01-01T00:00:00+00:00"}]
    assert "read_not_updated" not in r["private"]
    assert client.post("/api/health/apply", json={"side": "mcp", "path": "relied.md", "kind": "readstale", "choice": "keep"}).status_code == 200
    assert client.get("/api/health").json()["mcp"]["read_not_updated"] == []  # "keep" silences it at once
    r = client.post("/api/health/apply", json={"side": "mcp", "path": "secret-plan.md", "kind": "orphan", "choice": "x-moc.md"})
    assert r.status_code == 404  # a note that isn't in this vault (e.g. a private one's name) is never linked from it
    (app.shared.root / "lonely.md").write_text("# Old plan\n")  # an orphan nobody needs: archive is a choice too
    r = client.post("/api/health/apply", json={"side": "mcp", "path": "lonely.md", "kind": "orphan", "choice": "archive"})
    assert r.json()["done"] == "archived as archive/lonely.md" and (app.shared.root / "archive/lonely.md").exists()
