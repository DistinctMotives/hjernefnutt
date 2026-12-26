"""MCP must distinguish a no-op from a successful mutation or a proposed change."""
import asyncio

import pytest
from meilisearch import Client

from hjernefnutt import mcp_server
from hjernefnutt.vault import Vault


NOTE = "---\nstatus: active\n---\nbody\n"


@pytest.fixture
def vault(tmp_path):
    v = Vault("s", tmp_path / "s", Client("http://unused"), tmp_path / "files")
    v.index_text = lambda *a, **kw: None
    v.write("n.md", NOTE, "owner")
    return v


@pytest.mark.parametrize("review", [False, True])
def test_unchanged_writes_skip_mutations_and_proposals(vault, monkeypatch, review):
    monkeypatch.setattr(mcp_server, "_who", lambda ctx, require_key=False: ("scout", review))
    monkeypatch.setattr(vault, "agent_write", lambda *a, **kw: pytest.fail("unexpected mutation"))
    m = mcp_server.build(vault, propose=lambda *a: pytest.fail("unexpected proposal"))
    rev = vault.revision(NOTE)
    for tool, args in [
        ("write_note", {"content": NOTE}),
        ("edit_note", {"old": "body", "new": "body"}),
        ("update_properties", {}),
        ("update_properties", {"set": {"status": "active"}}),
        ("update_properties", {"unset": ["missing"]}),
    ]:
        def call(base):
            return asyncio.run(m.call_tool(tool, {"path": "n.md", "base_revision": base, **args}))

        assert call(rev).content[0].text == f"unchanged n.md (revision {rev})"
        with pytest.raises(mcp_server.ToolError, match="changed since you read"):
            call("stale")

    with pytest.raises(mcp_server.ToolError, match="old text not found"):
        asyncio.run(m.call_tool("edit_note", {"path": "n.md", "old": "missing", "new": "missing"}))


def test_same_path_move_validates_source(vault):
    m = mcp_server.build(vault)
    for path, error in [("n.md", "same note"), ("missing.md", "not found")]:
        with pytest.raises(mcp_server.ToolError, match=error):
            asyncio.run(m.call_tool("move_note", {"path": path, "new_path": f"./{path}"}))
    assert vault.read("n.md") == NOTE


def test_creating_empty_note_is_a_write(vault):
    m = mcp_server.build(vault)
    args = {"path": "empty.md", "content": ""}
    asyncio.run(m.call_tool("write_note", args))
    assert vault.read("empty.md") == ""
    with pytest.raises(mcp_server.ToolError, match="already exists"):
        asyncio.run(m.call_tool("write_note", args))
