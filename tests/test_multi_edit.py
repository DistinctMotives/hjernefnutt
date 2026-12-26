"""#78: edit_note takes several changes to a note in one call: one write, all or nothing."""
import asyncio
import json

import pytest
from test_client_label import agent, body, vault  # noqa: F401 (fixture)

from hjernefnutt import mcp_server

NOTE = "---\nstatus: active\n---\n# Box\n\n| a | 1 |\nruns vyos\n"


@pytest.fixture
def call(vault, tmp_path):  # noqa: F811
    vault.write("n.md", NOTE, "owner (web UI)")
    vault.commit_now()
    m = mcp_server.build(vault, audit=tmp_path / "audit.jsonl")
    return lambda **args: asyncio.run(m.call_tool("edit_note", {"path": "n.md", **args}, agent())).content[0].text


def test_edits_apply_in_order_as_one_commit(vault, call):  # noqa: F811
    before = len(vault.history("n.md"))
    out = call(edits=[{"old": "status: active", "new": "status: done"}, {"old": "| a | 1 |", "new": "| a | 2 |\n| b | 3 |"},
                      {"old": "| b | 3 |", "new": "| b | 4 |"}])  # the last one changes what the second wrote
    text = vault.read("n.md")
    assert text == "---\nstatus: done\n---\n# Box\n\n| a | 2 |\n| b | 4 |\nruns vyos\n"
    assert out.startswith(f"edited n.md (revision {vault.revision(text)})")
    assert len(vault.history("n.md")) == before + 1 and "Changed-by: n.md\tshared" in body(vault)


@pytest.mark.parametrize("bad, error", [
    ({"old": "nope", "new": "x"}, "edit 2 of 3: old text not found.*Nothing was changed"),
    ({"old": "s", "new": "x"}, "edit 2 of 3: old text occurs .* times"),
    ({"old": "| a | 1 |", "new": "AKIAABCDEFGHIJKLMNOP"}, "new in edit 2 of 3 looks like a credential"),
    ({"old": "status: done", "new": "generated: true"}, "only the owner can mark"),
])
def test_one_bad_edit_changes_nothing(vault, call, tmp_path, bad, error):  # noqa: F811
    head = vault._git("rev-parse", "HEAD")
    with pytest.raises(mcp_server.ToolError, match=error):
        call(edits=[{"old": "status: active", "new": "status: done"}, bad, {"old": "vyos", "new": "VyOS"}])
    assert vault.read("n.md") == NOTE and vault._git("rev-parse", "HEAD") == head
    assert "AKIA" not in (tmp_path / "audit.jsonl").read_text()


def test_arguments(vault, call, tmp_path):  # noqa: F811
    one = {"old": "vyos", "new": "VyOS"}
    for args, error in [({}, "give old and new"), ({"old": "vyos"}, "give old and new"), ({"edits": []}, "give old and new"),
                        ({**one, "edits": [one]}, "not both"), ({"edits": [one], "base_revision": "stale"}, "changed since you read")]:
        with pytest.raises(mcp_server.ToolError, match=error):
            call(**args)
    assert vault.read("n.md") == NOTE
    call(edits=[{"old_string": "vyos", "new_string": "VyOS"}, {"old": "| a | 1 |\n", "new": ""}])
    assert vault.read("n.md") == NOTE.replace("vyos", "VyOS").replace("| a | 1 |\n", "")
    assert json.loads((tmp_path / "audit.jsonl").read_text().splitlines()[-1])["args"] == {"path": "n.md"}  # never note text


def test_review_mode_makes_one_proposal(vault, call, monkeypatch):  # noqa: F811
    made = []
    monkeypatch.setattr(mcp_server, "_who", lambda ctx, require_key=False: ("scout", True))
    m = mcp_server.build(vault, propose=lambda *a: made.append(a) or "p1")
    asyncio.run(m.call_tool("edit_note", {"path": "n.md", "edits": [
        {"old": "active", "new": "done"}, {"old": "vyos", "new": "VyOS"}]}))
    assert [p[1] for p in made] == [NOTE.replace("active", "done").replace("vyos", "VyOS")] and vault.read("n.md") == NOTE
