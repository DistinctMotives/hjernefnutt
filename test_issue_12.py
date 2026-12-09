import os
import uuid

import pytest
from meilisearch import Client

from hjernefnutt.vault import MAX_CHUNK, TEMPLATE, TEMPLATE_MAX_BYTES, Vault, chunk, embedder


def test_whole_chunk_is_embedded(monkeypatch):
    """No chunk is cut by the template: no word limit, and the rendered template fits documentTemplateMaxBytes."""
    assert "truncate" not in TEMPLATE
    body = ("blåbærsyltetøy " * 1000) + "\n\n" + "😀" * 3000  # 2- and 4-byte UTF-8 characters
    for d in chunk("notes/" + "æ" * 100 + ".md", f"## {'Overskrift ' * 30}\n{body}"):
        assert len(d["body"]) <= MAX_CHUNK
        rendered = f"{d['title']}. {d['heading']}. {d['body']}"
        assert len(rendered.encode()) <= TEMPLATE_MAX_BYTES
    for source in ("huggingface", "openai", "ollama"):
        monkeypatch.setenv("EMBED_SOURCE", source)
        monkeypatch.setenv("EMBED_URL", "http://10.0.0.1/v1/embeddings")
        monkeypatch.setenv("EMBED_MODEL", "m")
        assert embedder()["documentTemplateMaxBytes"] == TEMPLATE_MAX_BYTES


def test_chunk_kind():
    kinds = {d["heading"]: d["kind"] for d in chunk("a.md", "intro\n## Plan\nx\n## log\ny\n# Changelog\nz\n## History\nw\n## Logistics\nv\n")}
    assert kinds == {"": "body", "Plan": "body", "log": "log", "Changelog": "log", "History": "log", "Logistics": "body"}


@pytest.mark.skipif(not os.environ.get("MEILI_URL"), reason="MEILI_URL not set")
def test_log_ranks_below_body(tmp_path):
    meili = Client(os.environ["MEILI_URL"], os.environ.get("MEILI_MASTER_KEY"))
    (tmp_path / "a.md").write_text("# Project A\nSomething else entirely.\n\n## Log\n- 2026-01-01 tested query: quokka backup rotation\n")
    (tmp_path / "b.md").write_text("# Backups\n\n## How it works\nQuokka keeps seven daily backup copies, with a weekly rotation.\n")
    v = Vault(f"t-issue12-{uuid.uuid4().hex[:8]}", tmp_path, meili, tmp_path / ".files")
    v.semantic = False
    try:
        v._wait(meili.create_index(v.name, {"primaryKey": "id"}))
        v._wait(v.index.update_settings({"filterableAttributes": ["path", "source", "tags", "id", "kind"]}))
        v.reindex()
        v.flush()
        hits = v.search("quokka backup rotation")
        assert [h["path"] for h in hits][:2] == ["b.md", "a.md"]
    finally:
        meili.delete_index(v.name)
