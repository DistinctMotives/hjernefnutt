"""#30: search mode, where= inside Meilisearch, searchable aliases, more log headings."""
import asyncio
import os
import subprocess
import sys
import uuid

import pytest
from meilisearch import Client

from hjernefnutt import mcp_server, vault
from hjernefnutt.vault import Vault, chunk, search_all

needs_meili = pytest.mark.skipif(not os.environ.get("MEILI_URL"), reason="MEILI_URL not set")


@pytest.fixture
def brain(tmp_path):
    meili = Client(os.environ["MEILI_URL"], os.environ.get("MEILI_MASTER_KEY"))
    (tmp_path / "v").mkdir()
    v = Vault(f"t-i30-{uuid.uuid4().hex[:8]}", tmp_path / "v", meili, tmp_path / "f", side="mcp", embedder=None)
    v.setup()  # the real settings
    if v.settings_task is not None:
        meili.wait_for_task(v.settings_task)
    yield v
    meili.delete_index(v.name)


def add(v, notes: dict[str, str]):
    for path, text in notes.items():
        p = v.root / path
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    v.reindex()
    v.flush()


def paths(v, **args):
    r = asyncio.run(mcp_server.build(v).call_tool("search", args))
    return sorted(h["path"] for h in r.structured_content["result"] if "path" in h)


@needs_meili
def test_keyword_mode_returns_only_notes_with_the_words(brain):
    add(brain, {"exact.md": "# A\n\nthe quokka backup rotation runs nightly\n",
                "scattered.md": "# B\n\nrotation of the backup, then a quokka\n",
                "partial.md": "# C\n\nonly a quokka here\n"})
    assert paths(brain, query='"quokka backup rotation"', mode="keyword") == ["exact.md"]
    assert paths(brain, query="quokka backup rotation", mode="keyword") == ["exact.md", "scattered.md"]


@pytest.mark.parametrize("mode, ratio", [("hybrid", 0.5), ("keyword", 0.0), ("semantic", 1.0)])
def test_mode_sets_the_semantic_ratio(tmp_path, monkeypatch, mode, ratio):
    seen = []
    monkeypatch.setattr(mcp_server, "search_all", lambda vs, q, limit, r, *a, **k: seen.append(r) or [])
    v = Vault("x", tmp_path, Client("http://unused"), tmp_path / "f")
    asyncio.run(mcp_server.build(v).call_tool("search", {"query": "q", "mode": mode}))
    assert seen == [ratio]


@needs_meili
def test_where_status_fills_the_limit(brain):
    notes = {f"done{i:02}.md": "---\nstatus: done\n---\n# quokka\n\nquokka quokka\n" for i in range(30)}
    notes |= {f"active{i}.md": f"---\nstatus: Active\n---\n# N{i}\n\nlong text that mentions a quokka once\n" for i in range(5)}
    add(brain, notes)
    hits = paths(brain, query="quokka", limit=3, where={"status": "active"})
    assert len(hits) == 3 and all(h.startswith("active") for h in hits)


@needs_meili
@pytest.mark.parametrize("where", [
    {"status": "ACTIVE"}, {"status": ["active", "done"]}, {"status": None}, {"status": []}, {"status": ""},
    {"type": 'a "quoted" type'}, {"type": "project", "status": "active"}, {"generated": True}, {"generated": "true"},
    {"status": "active", "area": "home"}, {"area": "home"},
])
def test_where_in_meilisearch_matches_like_list_notes(brain, where):
    fms = {"a": "status: active\ntype: project\narea: home", "b": "status: [done, x]\ngenerated: true",
           "c": "status:\ntype: 'a \"quoted\" type'", "d": "", "e": "status: []\ngenerated: false", "f": "status: ''"}
    add(brain, {f"{n}.md": f"---\n{fm}\n---\n# {n}\n\nquokka\n" if fm else f"# {n}\n\nquokka\n" for n, fm in fms.items()})
    want = [n["path"] for n in brain.list_notes(where=where)["notes"]]
    pushed = search_all([brain], "quokka", 20, 0, per_note=True, where=where)
    assert paths(brain, query="quokka", where=where) == want
    if "area" not in where and where != {"status": ""}:  # filterable keys and values: Meilisearch alone agrees
        assert sorted(h["path"] for h in pushed) == want


@needs_meili
def test_where_keeps_notes_indexed_before_the_upgrade(brain):
    add(brain, {"old.md": "---\nstatus: active\n---\n# Old\n\nquokka\n"})
    old = [{k: d[k] for k in ("id", "path", "title", "heading", "body", "tags", "source", "kind")}
           for d in chunk("old.md", brain.read("old.md"))]
    brain._wait(brain.index.add_documents(old))  # as 0.0.66 wrote it, not yet reindexed
    assert paths(brain, query="quokka", where={"status": "active"}) == ["old.md"]
    assert paths(brain, query="quokka", where={"status": "done"}) == []


@needs_meili
def test_where_works_before_the_new_filters_are_set_up(brain):
    add(brain, {"a.md": "---\nstatus: active\n---\n# A\n\nquokka\n"})
    brain._wait(brain.index.update_settings({"filterableAttributes": ["path", "source", "tags", "id", "kind"]}))
    assert paths(brain, query="quokka", where={"status": "active"}) == ["a.md"]


@needs_meili
def test_aliases_are_searchable(brain):
    add(brain, {"nas.md": "---\naliases: [ratatosk]\n---\n# Storage box\n\ndisks\n",
                "one.md": "---\naliases: yggdrasil\n---\n# Tree\n\nleaves\n"})
    assert paths(brain, query="ratatosk") == ["nas.md"] and paths(brain, query="yggdrasil") == ["one.md"]


def test_norwegian_log_headings():
    docs = chunk("a.md", "## Logg\nx\n## Endringslogg\ny\n## HISTORIKK\nz\n## Loggbok\nw\n")
    assert [d["kind"] for d in docs] == ["log", "log", "log", "body"]


def test_log_headings_setting_extends_the_list():
    code = ("from hjernefnutt.vault import chunk\n"
            "print([d['kind'] for d in chunk('a.md', '## Tagebuch\\nx\\n## Dev Notes\\ny\\n## Log\\nz')])")
    out = subprocess.run([sys.executable, "-c", code], env=os.environ | {"LOG_HEADINGS": " Tagebuch, dev notes ,"},
                         capture_output=True, text=True, check=True).stdout
    assert out.strip() == "['log', 'log', 'log']"


def test_changed_log_headings_index_the_note_again(tmp_path, monkeypatch):
    v = Vault("x", tmp_path, Client("http://unused"), tmp_path / "f")
    text = "## Tagebuch\nx\n"
    assert v._chunks("a.md", text, "note") and v._chunks("a.md", text, "note") is None
    monkeypatch.setattr(vault, "LOG_HEADINGS", vault.LOG_HEADINGS | {"tagebuch"})
    assert v._chunks("a.md", text, "note")[0]["kind"] == "log"
