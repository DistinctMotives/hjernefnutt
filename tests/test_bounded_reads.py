"""#13: bounded reads (head/tail, output cap) and append_note position (no Meilisearch)."""
import asyncio
import json
from datetime import date, timedelta

from meilisearch import Client

from hjernefnutt import mcp_server
from hjernefnutt.vault import Vault, appended_under


def _setup(tmp_path):
    v = Vault("s", tmp_path / "s", Client("http://unused"), tmp_path / "s-files")
    v.index_text = v.unindex = lambda *a, **k: None
    v.root.mkdir(parents=True, exist_ok=True)
    props = []
    m = mcp_server.build(v, propose=lambda *a: props.append(a) or "p1")

    def res(name, args):
        r = asyncio.run(m.call_tool(name, args))
        sc = r.structured_content
        return json.loads(r.content[0].text) if sc is None else sc.get("result", sc)
    return v, res, props


def _days(n, newest_first=False):
    d = [f"- **{date(2025, 1, 1) + timedelta(days=i)}:** entry {i}" for i in range(n)]
    return d[::-1] if newest_first else d


def test_tail_head_and_cap(tmp_path):
    v, res, _ = _setup(tmp_path)
    note = "# Box\nintro\n## Log\n" + "\n".join(_days(300)) + "\n## Notes\nx\n"
    v.write("projects/box.md", note, "owner")
    r = res("read_note", {"path": "projects/box.md", "section": "Log", "tail": 20})
    got = r["content"].split("\n")
    assert len(got) == 20 and got[-1].endswith("entry 299") and r["lines"] == "284-303"
    assert r["revision"] == v.revision(note)
    assert res("read_note", {"path": "projects/box.md", "head": 2})["content"] == "# Box\nintro"
    assert res("read_note", {"path": "projects/box.md", "lines": "4-10", "head": 1})["content"].endswith("entry 0")

    big = "---\ntags: [x]\n---\n# Big\n## Log\n" + "\n".join(_days(1500)) + "\n"
    v.write("projects/big.md", big, "owner")
    r = res("read_note", {"path": "projects/big.md"})
    assert r["truncated"] is True and "content" not in r and r["revision"] == v.revision(big)
    assert [h["heading"] for h in r["outline"]] == ["Big", "Log"] and "tail=" in r["hint"]
    assert len(res("read_note", {"path": "projects/big.md", "tail": 5})["content"].split("\n")) == 5
    [b, s] = res("read_notes", {"paths": ["projects/big.md", "projects/box.md"]})
    assert b["truncated"] and "content" not in b and s["content"] == note
    # a capped read still lets the agent write: base_revision from the truncated result
    res("edit_note", {"path": "projects/big.md", "old": "entry 1499", "new": "entry last"})
    rev = res("read_note", {"path": "projects/big.md"})["revision"]
    assert "saved" in res("write_note", {"path": "projects/big.md", "content": "# Big\nshort\n", "base_revision": rev})


def test_append_position(tmp_path):
    v, res, _ = _setup(tmp_path)
    newest_first = "# Box\n## Log\n\n" + "\n".join(_days(3, newest_first=True)) + "\n\n## Notes\nx\n"
    v.write("projects/box.md", newest_first, "owner")
    res("append_note", {"path": "projects/box.md", "heading": "Log", "text": "- **2026-01-01:** new", "position": "auto"})
    assert v.read("projects/box.md").startswith("# Box\n## Log\n\n- **2026-01-01:** new\n- **2025-01-03:**")
    res("append_note", {"path": "projects/box.md", "heading": "Notes", "text": "y", "position": "start"})
    assert v.read("projects/box.md").endswith("## Notes\ny\nx\n")

    # oldest-first (and undated) sections fall back to the end
    assert appended_under("## Log\n- 2025-01-01 a\n- 2025-01-02 b\n", "Log", "- c", "auto") == \
        "## Log\n- 2025-01-01 a\n- 2025-01-02 b\n- c\n"
    assert appended_under("## Log\n- a\n", "Log", "- c", "auto") == "## Log\n- a\n- c\n"
    # whole note: start goes below the frontmatter and the H1
    assert appended_under("---\ntags: []\n---\n# T\n\nold\n", "", "new", "start") == "---\ntags: []\n---\n# T\n\nnew\nold\n"
    res("append_note", {"path": "inbox/n.md", "text": "first", "position": "start"})
    assert v.read("inbox/n.md") == "first\n"


def test_review_mode_proposes_positioned_append(tmp_path, monkeypatch):
    v, _, props = _setup(tmp_path)
    monkeypatch.setattr(mcp_server, "_who", lambda ctx, require_key=False: ("scout", True))
    m = mcp_server.build(v, propose=lambda *a: props.append(a) or "p1")
    v.write("projects/box.md", "## Log\n\n- 2025-01-02 b\n- 2025-01-01 a\n", "owner")
    asyncio.run(m.call_tool("append_note", {"path": "projects/box.md", "heading": "Log", "text": "- 2025-01-03 c",
                                            "position": "auto"}))
    path, content, *_ = props[-1]
    assert path == "projects/box.md" and content == "## Log\n\n- 2025-01-03 c\n- 2025-01-02 b\n- 2025-01-01 a\n"
    assert v.read("projects/box.md").startswith("## Log\n\n- 2025-01-02")  # unchanged until approved


def test_open_line_range_and_comma_names(tmp_path):  # 2026-12-12 audit
    import pytest
    import asyncio, json
    from hjernefnutt import mcp_server
    from hjernefnutt.vault import Vault
    from meilisearch import Client
    v = Vault("x", tmp_path / "v", Client("http://unused"), tmp_path / "f")
    v.index_text = v.unindex = lambda *a, **k: None
    v.write("n.md", "a\nb\nc\nd\n", "o")
    v.write("meetings/q1, q2 review.md", "hi\n", "o")
    m = mcp_server.build(v)
    call = lambda t, a: json.loads(asyncio.run(m.call_tool(t, a)).content[0].text)
    assert call("read_note", {"path": "n.md", "lines": "2-"})["content"] == "b\nc\nd"
    assert asyncio.run(m.call_tool("read_notes", {"paths": "meetings/q1, q2 review.md"})).structured_content["result"][0]["content"] == "hi\n"
    with pytest.raises(Exception, match="generated"):
        call("update_properties", {"path": "n.md", "set": {"generated": True}})
    big = "\n".join(f"## {i}\nx" for i in range(1000))
    assert len(mcp_server._short_outline(big)) == 401


def test_read_notes_section_head_tail_outline(tmp_path):  # #33
    v, res, _ = _setup(tmp_path)
    for name, n in (("a.md", 8), ("projects/b.md", 5)):
        v.write(name, f"# {name}\nintro\n## Log\n" + "\n".join(_days(n)) + "\n## Other\nx\n", "owner")
    [a, b] = res("read_notes", {"paths": ["a.md", "projects/b.md"], "section": "Log", "tail": 5})
    assert a["content"].split("\n") == _days(8)[-5:] and a["lines"] == "7-11"
    assert b["content"].split("\n") == _days(5) and b["lines"] == "4-8"
    assert res("read_notes", {"paths": ["a.md"], "head": 2})[0]["content"] == "# a.md\nintro"
    [o] = res("read_notes", {"paths": ["a.md"], "outline": True})
    assert [h["heading"] for h in o["outline"]] == ["a.md", "Log", "Other"]


def test_auto_uses_only_line_starting_dates(tmp_path):  # #33
    v, res, _ = _setup(tmp_path)
    last = "- **2025-01-01:** old 📅 2027-01-15"  # a future due date inside the last entry must not flip the order
    v.write("projects/box.md", "# Box\n## Log\n\n" + "\n".join(_days(3, newest_first=True)[:-1] + [last]) + "\n", "owner")
    res("append_note", {"path": "projects/box.md", "heading": "Log", "text": "- **2026-01-01:** new", "position": "auto"})
    assert v.read("projects/box.md").startswith("# Box\n## Log\n\n- **2026-01-01:** new\n- **2025-01-03:**")
    # fewer than two dates that start a line or list item: fall back to the end
    assert appended_under("## Log\n- 2025-01-01 a (due 2027-01-15)\n", "Log", "- c", "auto") == \
        "## Log\n- 2025-01-01 a (due 2027-01-15)\n- c\n"
