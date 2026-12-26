"""#29: grep_notes regex, context lines, files_only, max_per_note, case_sensitive and enclosing heading."""
import asyncio
import json
import subprocess
import sys

import pytest
from meilisearch import Client

from hjernefnutt import grep, mcp_server, vault
from hjernefnutt.vault import PathError, Vault


def _setup(tmp_path):
    v = Vault("s", tmp_path / "s", Client("http://unused"), tmp_path / "s-files")
    v.index_text = v.unindex = lambda *a, **k: None
    v.root.mkdir(parents=True, exist_ok=True)
    m = mcp_server.build(v)

    def res(args):
        r = asyncio.run(m.call_tool("grep_notes", args))
        sc = r.structured_content
        return json.loads(r.content[0].text) if sc is None else sc.get("result", sc)
    return v, res


def test_grep_regex_and_case_sensitive(tmp_path):
    v, res = _setup(tmp_path)
    v.write("releases.md", "# Releases\n\n## App\nDeployed v0.0.66 today\nPrevious v0.0.7\nCaseTag vs casetag\n", "owner")

    hits = res({"text": r"v0\.0\.\d+", "regex": True})
    assert [(h["line"], h["heading"]) for h in hits] == [(4, "App"), (5, "App")]
    assert "v0.0.66" in hits[0]["text"]

    # regex=True must not fall back to unescaped plain-text matching
    v.write("dots.md", "# Dots\n\nfooXbar\n", "owner")
    assert res({"text": r"foo\.bar", "regex": True}) == []

    # case_sensitive=False by default, True matches exact case (both plain and regex)
    assert len(res({"text": "CaseTag"})) == 1  # both words on line 6
    assert res({"text": "CASETAG", "case_sensitive": True}) == []
    assert len(res({"text": "CaseTag", "case_sensitive": True})) == 1
    assert len(res({"text": r"CaseTag", "regex": True, "case_sensitive": True})) == 1
    assert res({"text": r"CASETAG", "regex": True, "case_sensitive": True}) == []


def test_grep_context_merged_and_clamped(tmp_path):
    v, res = _setup(tmp_path)
    lines = ["intro", "two", "three", "TARGET one", "five", "six", "seven",
             "TARGET two", "nine", "ten", "eleven", "twelve", "thirteen",
             "fourteen", "TARGET three", "sixteen", "seventeen", "eighteen"]
    v.write("ctx.md", "# Top\n\n" + "\n".join(lines) + "\n", "owner")

    # Single match with context=2 -> 2 lines before, match, 2 lines after
    one = res({"text": "TARGET three", "context": 2})
    assert len(one) == 1
    assert one[0]["line"] == 15 and one[0]["end"] == 19 and one[0]["heading"] == "Top"
    assert one[0]["text"].splitlines() == ["thirteen", "fourteen", "TARGET three", "sixteen", "seventeen"]

    # Overlapping windows (lines 4-8 and 8-12 with context=2) merge into one block
    merged = res({"text": "TARGET", "context": 2})
    assert len(merged) == 2
    assert (merged[0]["line"], merged[0]["end"]) == (4, 12)
    assert merged[0]["text"].splitlines() == ["two", "three", "TARGET one", "five", "six", "seven", "TARGET two", "nine", "ten"]

    # context is clamped to at most 5
    clamped = res({"text": "TARGET three", "context": 99})
    assert (clamped[0]["line"], clamped[0]["end"]) == (12, 20)


def test_grep_max_per_note_files_only_and_headings(tmp_path):
    v, res = _setup(tmp_path)
    v.write("a-long.md", "pre-heading needle\n# H1\n```md\n# Fake\n```\n" + "\n".join(f"needle {i}" for i in range(40)) + "\n## Sub\nneedle sub\n", "owner")
    v.write("b-next.md", "# Second\nneedle later\n", "owner")

    hits = res({"text": "needle", "max_per_note": 3, "limit": 10})
    assert [(h["path"], h["line"], h["heading"]) for h in hits] == [
        ("a-long.md", 1, ""),
        ("a-long.md", 6, "H1"),
        ("a-long.md", 7, "H1"),
        ("b-next.md", 2, "Second"),
    ]

    # Enclosing heading tracks subsections too
    sub = res({"text": "needle sub"})
    assert sub == [{"path": "a-long.md", "line": 47, "text": "needle sub", "heading": "Sub"}]

    # files_only returns one entry per matching note with total match count
    assert res({"text": "needle", "files_only": True}) == [
        {"path": "a-long.md", "matches": 42},
        {"path": "b-next.md", "matches": 1},
    ]


def test_grep_bad_regex_length_limit_and_timeout(tmp_path, monkeypatch):
    import time
    v, res = _setup(tmp_path)
    # A single line of 30 'a's + 'b' hangs in-process Python re for ~80s; the spawned worker is killed on timeout
    v.write("slow.md", "# Slow\n" + "a" * 30 + "b\n", "owner")

    with pytest.raises(Exception, match="invalid regex"):
        res({"text": "[unclosed", "regex": True})

    with pytest.raises(Exception, match="1-200"):
        res({"text": "x" * 201, "regex": True})

    monkeypatch.setattr(vault, "GREP_TIMEOUT", 0.5)
    t0 = time.monotonic()
    with pytest.raises(PathError, match="timed out"):
        v.grep(r"(a+)+$", regex=True)
    assert time.monotonic() - t0 < 3.0
    t0 = time.monotonic()
    with pytest.raises(Exception, match="timed out"):
        res({"text": r"(a+)+$", "regex": True})
    assert time.monotonic() - t0 < 3.0


def test_grep_timeout_counts_matching_not_worker_startup(tmp_path, monkeypatch):
    v, _ = _setup(tmp_path)
    v.write("r.md", "# R\nDeployed v0.0.66 today\n", "owner")
    monkeypatch.setattr(vault, "GREP_TIMEOUT", 0.05)  # shorter than starting a fresh interpreter takes
    assert [h["line"] for h in v.grep(r"v0\.0\.\d+", regex=True)] == [2]


def test_regex_worker_starts_light():
    """#79: each regex search starts a process, so the script it runs must not load the server's packages."""
    code = f"import runpy, sys; before = set(sys.modules); runpy.run_path({grep.__file__!r}); print(*sys.modules.keys() - before)"
    loaded = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, check=True).stdout.split()
    assert "json" in loaded and {m.split(".")[0] for m in loaded} <= sys.stdlib_module_names


def test_regex_and_plain_search_agree(tmp_path):
    v, _ = _setup(tmp_path)
    v.write("bøker/å.md", "# Bøker\n\nblåbær 🫐\n\n## Nå\nmer blåbær\n", "owner")
    for args in ({}, {"context": 1}, {"files_only": True}, {"max_per_note": 1}, {"limit": 1}, {"folder": "bøker"}):
        assert v.grep("blåbær", regex=True, **args) == v.grep("blåbær", **args) != []
    assert v.grep("BLÅBÆR", regex=True) == v.grep("BLÅBÆR") != [] == v.grep("BLÅBÆR", regex=True, case_sensitive=True)


def test_grep_line_separator_matches_outline_numbering(tmp_path):
    v, res = _setup(tmp_path)
    v.write("sep.md", "before\u2028same line\n# Section\nhit line\n", "owner")
    assert res({"text": "hit line"}) == [{"path": "sep.md", "line": 3, "text": "hit line", "heading": "Section"}]
