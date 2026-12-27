"""Folders in EXCLUDE_DIRS are left out for agents, and protected folders are protected in any spelling."""
import asyncio

import pytest
from meilisearch import Client

from hjernefnutt import mcp_server
from hjernefnutt.vault import Vault


@pytest.fixture
def brain(tmp_path, monkeypatch):
    monkeypatch.setattr(mcp_server, "EXCLUDE", ("_meta/",))
    v = Vault("x", tmp_path / "v", Client("http://unused"), tmp_path / "f", skip_dirs=("_meta",))
    v.index_text = v.unindex = lambda *a, **k: None
    for path, text in {"_meta/own.md": "owner only", "topic/a.md": "see [[own]]", "archive/old.md": "old"}.items():
        (v.root / path).parent.mkdir(parents=True, exist_ok=True)
        (v.root / path).write_text(text)
    v.commit_now()
    m = mcp_server.build(v)

    def call(tool, **args):
        res = asyncio.run(m.call_tool(tool, args))
        return " ".join(c.text for c in res.content)
    return m, v, call


@pytest.mark.parametrize("path", ["_meta/own.md", "/_meta/own.md", "topic/../_meta/own.md", "_META/own.md", "_meta/none.md"])
def test_excluded_notes_answer_as_missing(brain, path):
    m, v, call = brain
    tools = {t.name for t in asyncio.run(m.list_tools()) if t.annotations.read_only_hint and "path" in t.input_schema["properties"]}
    assert tools == {"read_note", "list_changes", "get_diff", "get_backlinks", "related_notes", "wait_for_change"}  # a new one needs visible() too
    for tool in tools:
        with pytest.raises(Exception, match="own.md|none.md") as e:
            call(tool, path=path, **({"revision": "x", "timeout": 1} if tool == "wait_for_change" else {}))
        assert "owner only" not in str(e.value), tool
    out = call("read_notes", paths=[path, "topic/a.md"])
    assert "not found" in out and "see [[own]]" in out and "owner only" not in out


def test_the_guide_stays_readable_in_an_excluded_folder(brain, monkeypatch):
    m, v, call = brain
    monkeypatch.setattr(mcp_server, "GUIDE", "_meta/own.md")
    assert "owner only" in call("read_note", path="_meta/own.md")


def test_protected_folders_in_any_case(brain, monkeypatch):  # on a Mac or Windows disk these are the same folders
    m, v, call = brain
    for path in ("Archive/old.md", "Templates/x.md", "_Meta/x.md", "Channels/x.md"):
        with pytest.raises(Exception, match="agents can't change|append-only"):
            call("write_note", path=path, content="x")
    m = mcp_server.build(v, guide_review=lambda: True, propose=lambda *a: "p1")
    for path in ("AGENT.md", "agent.md"):
        res = asyncio.run(m.call_tool("write_note", {"path": path, "content": "x"}))
        assert "proposal p1" in res.content[0].text and not (v.root / path).exists()
