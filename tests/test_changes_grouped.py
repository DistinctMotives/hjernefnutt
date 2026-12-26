"""#76: list_changes gives one row per note, agent and client, so a busy note can't fill the list."""
import asyncio

from test_client_label import agent, vault  # noqa: F401 (fixture)

from hjernefnutt import mcp_server


def _commit(v, monkeypatch, minute, write):
    when = f"2026-01-02T10:{minute:02}:00+00:00"
    monkeypatch.setenv("GIT_AUTHOR_DATE", when)
    monkeypatch.setenv("GIT_COMMITTER_DATE", when)
    write()
    return v.commit_now()


def test_repeated_edits_become_one_row(vault, monkeypatch):  # noqa: F811
    m = mcp_server.build(vault)

    def listed(**args):
        return asyncio.run(m.call_tool("list_changes", {"since": "2026-01-01", **args}, agent())).structured_content["result"]

    add = lambda path, who: lambda: vault.append(path, "x", who)  # noqa: E731
    _commit(vault, monkeypatch, 0, add("quiet.md", "bob"))
    for i in range(1, 5):
        last = _commit(vault, monkeypatch, i, add("busy.md", "ann"))
    _commit(vault, monkeypatch, 5, add("busy.md", "bob"))
    _commit(vault, monkeypatch, 6, add("gone.md", "ann"))
    _commit(vault, monkeypatch, 7, lambda: (vault.root / "gone.md").unlink() or vault._credit("gone.md", "ann"))

    rows = listed()
    assert [(r["path"], r["actor"], r["status"], r.get("changes")) for r in rows] == [
        ("gone.md", "ann", "deleted", 2), ("busy.md", "bob", "edited", None),
        ("busy.md", "ann", "created", 4), ("quiet.md", "bob", "created", None)]
    assert rows[2]["commit"] == last and "T10:04" in rows[2]["date"] and "T10:01" in rows[2]["first"]
    assert "first" not in rows[3]
    assert [r["path"] for r in listed(limit=4)][-1] == "quiet.md"  # the limit counts rows, not commits
    assert len(vault.history("busy.md")) == 5

    vault.append("busy.md", "pending", "ann")
    top = listed()[0]
    assert (top["path"], top["commit"], top.get("changes")) == ("busy.md", "", None)


def test_clients_stay_apart(vault):  # noqa: F811
    m = mcp_server.build(vault)
    for label in ("one", "two", "one"):
        asyncio.run(m.call_tool("append_note", {"path": "n.md", "text": "a"}, agent(label)))
    rows = asyncio.run(m.call_tool("list_changes", {}, agent())).structured_content["result"]
    assert sorted((r["client"], r.get("changes")) for r in rows) == [("one", 2), ("two", None)]
