"""#72: move old log entries from a large note to one next to it."""
import asyncio
import json

import pytest
from meilisearch import Client

from hjernefnutt import mcp_server
from hjernefnutt.vault import LARGE_NOTE, PathError, Vault, _log_entries

HEAD = "---\ntags: [net]\n---\n# P\n\nIntro 2026-01-01.\n\n## Log\n\n"
TAIL = "\n## Next steps\n\n- 2026-01-01: not in the log\n"
OLD = "- **2026-10-02:** one\n  more, on 2026-12-24\n\n  ```\n- 2026-10-03: in a fence\n  ```\n- 2026-10-05: two\n"
NEW = "- 2026-12-01: three\n- [ ] an open task\n"


@pytest.fixture
def vault(tmp_path):
    v = Vault("s", tmp_path / "s", Client("http://unused"), tmp_path / "files")
    v.index_text = v.unindex = lambda *a, **kw: None
    return v


def test_oldest_first_moves_whole_entries_and_links_both_ways(vault):
    vault.write("projects/p.md", HEAD + OLD + NEW + TAIL, "o")
    r = vault.roll_over("projects/p.md", "2026-12-01", "o")
    assert (r["moved"], r["to"]) == (2, "projects/p-log-2026-10.md")
    assert vault.read("projects/p.md") == HEAD + "- Older entries: [[p-log-2026-10]]\n" + NEW + TAIL
    log = vault.read(r["to"])
    assert "tags: [net]" in log and "from [[p]]" in log and log.endswith("## Log\n\n" + OLD)
    # later: more entries join the same note, and a new month adds its link to the same line
    vault.append_under("projects/p.md", "## Log", "- 2026-10-20: late", "o")
    vault.roll_over("projects/p.md", "2026-12-01", "o")
    assert vault.read(r["to"]) == log + "- 2026-10-20: late\n"
    vault.roll_over("projects/p.md", "2027-01-01", "o")
    assert vault.read("projects/p.md") == HEAD + "- Older entries: [[p-log-2026-10]], [[p-log-2026-12]]\n- [ ] an open task\n" + TAIL
    with pytest.raises(PathError, match="no entries dated before"):
        vault.roll_over("projects/p.md", "2027-01-01", "o")


def test_newest_first_with_dated_headings(vault):
    e = [f"### 2026-{m}-01\n\n- did x\n- 1868-02-25: a date in the text\n\n#### Details\n\ntext\n" for m in ("12", "11", "10", "09")]
    vault.write("p.md", "# P\n\n## Log\n\n" + "\n".join(e) + TAIL, "o")
    vault.roll_over("p.md", "2026-10-15", "o")
    link = "\n- Older entries: [[p-log-2026-10]]\n"
    assert vault.read("p.md") == "# P\n\n## Log\n\n" + "\n".join(e[:2]) + link + TAIL
    assert vault.read("p-log-2026-10.md").endswith("## Log\n\n" + "\n".join(e[2:]))
    vault.append_under("p.md", "Log", "### 2026-10-09\n\nlate\n", "o", "start")
    vault.roll_over("p.md", "2026-10-15", "o")
    assert vault.read("p.md") == "# P\n\n## Log\n\n" + "\n".join(e[:2]) + link + TAIL
    assert vault.read("p-log-2026-10.md").endswith("## Log\n\n### 2026-10-09\n\nlate\n\n" + "\n".join(e[2:]))


@pytest.mark.parametrize("text,dates", [
    ("- 2026-01-01: a\n- 2026-01-02: b", ["2026-01-01", "2026-01-02"]),
    ("2026-01-02 a\n\nmore\n\n2026-01-01 b", ["2026-01-02", "2026-01-01"]),
    ("2026-01-01 a\n2026-01-05 b", ["2026-01-05"]),  # one paragraph: kept together under its newest date
    ("- 2026-01-03: wrapped\n2026-01-01 text", ["2026-01-03"]),
    ("### 2026-01-01\n- x\n- 2026-01-04: later", ["2026-01-01", "2026-01-04"]),
    ("### Topic\n- 2026-01-01: stays under its heading\n### 2026-01-02\nx", ["", "2026-01-02"]),
    ("- 2026-01-01: a\n- undated\n\nparagraph", ["2026-01-01", "", ""]),
    ("```\n\n2026-01-01 output\n```", [""]),
])
def test_entry_boundaries(text, dates):
    entries = _log_entries(text.split("\n"))
    assert [d for d, x in entries if x] == dates
    assert "\n".join(line for _, x in entries for line in x) == text


@pytest.mark.parametrize("existing", [None, "# Mine\n\nkeep\n"])
def test_failed_second_write_leaves_both_notes_as_they_were(vault, monkeypatch, existing):
    vault.write("p.md", HEAD + OLD + NEW, "o")
    if existing:
        vault.write("p-log-2026-10.md", existing, "o")
    write = vault.write

    def full_disk(rel, *a, **kw):
        if rel == "p.md":
            raise OSError("disk full")
        return write(rel, *a, **kw)
    monkeypatch.setattr(vault, "write", full_disk)
    with pytest.raises(OSError):
        vault.roll_over("p.md", "2026-12-01", "o")
    assert vault.read("p.md") == HEAD + OLD + NEW
    assert (vault.read("p-log-2026-10.md") if existing else vault.safe_path("p-log-2026-10.md").exists()) == (existing or False)
    monkeypatch.undo()
    vault.index_text = vault.unindex = lambda *a, **kw: None
    vault.roll_over("p.md", "2026-12-01", "o")
    assert vault.read("p-log-2026-10.md").startswith(existing or "---\n") and vault.read("p-log-2026-10.md").endswith("## Log\n\n" + OLD)


def test_mcp_tool_respects_protections(vault, monkeypatch):
    review = [False]
    monkeypatch.setattr(mcp_server, "_who", lambda ctx, require_key=False: ("scout", review[0]))
    m = mcp_server.build(vault)
    call = lambda path, before="2026-12-01": asyncio.run(m.call_tool("roll_over_log", {"path": path, "before": before}))  # noqa: E731
    for p in ("p.md", "archive/p.md"):
        vault.write(p, HEAD + OLD + NEW, "o")
    vault.write("gen.md", "---\ngenerated: true\n---\n## Log\n" + OLD, "o")
    for path, before, error in [("archive/p.md", "2026-12-01", "agents can't change"), ("gen.md", "2026-12-01", "generated"),
                                ("p.md", "soon", "ISO date")]:
        with pytest.raises(mcp_server.ToolError, match=error):
            call(path, before)
    vault.write("p-log-2026-10.md", "---\ngenerated: true\n---\n", "o")
    with pytest.raises(mcp_server.ToolError, match="generated"):
        call("p.md")
    vault.delete("p-log-2026-10.md", "o")
    review[0] = True
    with pytest.raises(mcp_server.ToolError, match="needs the owner"):
        call("p.md")
    assert vault.read("p.md") == HEAD + OLD + NEW
    review[0] = False
    assert json.loads(call("p.md").content[0].text)["moved"] == 2


def test_health_lists_large_notes(vault, monkeypatch):
    monkeypatch.setattr(vault, "duplicates", lambda *a: [])  # needs Meilisearch
    log = "- 2026-10-01: x\n" * (LARGE_NOTE // 10)
    vault.write("projects/big.md", "# Big\n\n## Why\n\nshort\n\n## Log\n\n" + log, "o")
    vault.write("projects/kept.md", "---\nreviewed: 2026-12-01\n---\n## Log\n" + log, "o")
    vault.write("projects/small.md", "# Small\n", "o")
    [x] = vault.health(set())["large"]
    assert (x["path"], x["section"]) == ("projects/big.md", "## Log") and x["size"] > x["section_size"] >= len(log)
    vault.roll_over("projects/big.md", "2026-12-01", "o", x["section"])
    assert vault.health(set())["large"] == []  # nor the note it made


@pytest.mark.parametrize("fence", ["~~~", "````"])
def test_rollover_preserves_fenced_dates_headings_and_example_links(vault, fence):
    example = f"{fence}md\n```\n- 2020-02-01: example\n- Older entries: [[fake]]\n## Next steps\n{fence}\n"
    vault.write("p.md", HEAD + example + "\n- 2026-01-01: real\n" + TAIL, "o")
    result = vault.roll_over("p.md", "2026-02-01", "o")
    assert example in vault.read("p.md")
    assert result["moved"] == 1 and "real" in vault.read(result["to"])
    assert "fake" not in vault.read(result["to"])


def test_rollover_keeps_impossible_dates_and_undated_tasks(vault):
    vault.write("p.md", HEAD + "2026-01-01: old\n\n- [ ] still open\n- 2025-12-31: older\n- 2026-02-31: invalid\n", "o")
    result = vault.roll_over("p.md", "2026-03-01", "o")
    assert result["moved"] == 2
    assert "still open" in vault.read("p.md") and "invalid" in vault.read("p.md")
