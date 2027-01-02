"""The model scan distinguishes a successful negative answer from an unavailable or unusable answer."""
import json
from collections import Counter
from pathlib import Path

import httpx
import pytest
from meilisearch.errors import MeilisearchCommunicationError

from test_app import app, client  # noqa: F401 (fixtures)


@pytest.fixture
def scan(app, client, monkeypatch, tmp_path):
    monkeypatch.setattr(app, "COMBINED", tmp_path / "scan.json")
    monkeypatch.setattr(app, "combined", app._load_scan())
    monkeypatch.setattr(app, "CHAT_BASE_URL", "http://127.0.0.1:1")
    for side, v in app.vaults.items():
        (tmp_path / side).mkdir()
        monkeypatch.setattr(v, "root", tmp_path / side)
        monkeypatch.setattr(v, "semantic", True)
        monkeypatch.setattr(v, "combine_candidates", lambda: [])
    monkeypatch.setattr(app, "_aside", set)

    def run():
        r = client.post("/api/health/combine-scan")
        assert r.is_success
        return [json.loads(line) for line in r.text.splitlines()]

    return run


def test_partial_scan_keeps_only_unchecked_findings(app, client, monkeypatch, scan):
    for name in ("alpha", "beta", "gamma"):
        app.shared.write(f"kit/{name}.md", f"# Guide\nThe address is {name}.\n", "t")
    pairs = [("kit/alpha.md", "kit/beta.md"), ("kit/alpha.md", "kit/gamma.md")]
    monkeypatch.setattr(app.shared, "combine_candidates", lambda: pairs)
    first = True

    async def compare(a, ta, b, *_):
        if first:
            return {"merge": True, "into": "A", "reason": "same", "conflict":
                    {"a": "The address is alpha", "b": "The address is " + b[4:-3]}}
        if b == "kit/beta.md":
            raise httpx.ReadTimeout("not for the report")
        return {"merge": False, "conflict": None}

    async def worth(p, *_):
        if not first and p == "kit/beta.md":
            return {"keep": "false"}  # malformed replies are failures, too
        return {"keep": not first, "reason": "example"}

    monkeypatch.setattr(app.chat, "combine", compare)
    monkeypatch.setattr(app.chat, "worth", worth)
    assert scan()[-1]["checked"] == 5
    assert len(app.combined["archive"]) == 3 and len(app.combined["pairs"]) == 2
    first = False
    events = scan()
    assert events[-1] == {"done": True, "checked": 3, "failed": 2, "total": 5, "incomplete": True, "skipped_pairs": []}
    assert "not for the report" not in json.dumps(events)
    assert app._load_scan() == app.combined
    report = client.get("/api/health").json()["combine"]
    assert report["incomplete"] and report["failed"] == 2
    for kind, path in (("archive", "path"), ("pairs", "path"), ("conflicts", "other")):
        (result,) = report[kind]
        assert result[path] == "kit/beta.md" and result["previous"]

    async def resolved(*_):
        return {"merge": False, "conflict": None, "keep": True}

    monkeypatch.setattr(app.chat, "combine", resolved)
    monkeypatch.setattr(app.chat, "worth", resolved)
    assert not scan()[-1]["incomplete"]
    assert not any(app.combined[kind] for kind in ("archive", "pairs", "conflicts"))


def test_missing_conflict_decision_is_not_an_all_clear(app, client, monkeypatch, scan):
    a, b = "kit/a.md", "kit/b.md"
    app.private.write(a, "Capacity is 10 GB", "t")
    app.private.write(b, "Capacity is 20 GB", "t")
    monkeypatch.setattr(app.private, "combine_candidates", lambda: [(a, b)])
    verdict = {"merge": False, "conflict": {"a": "Capacity is 10 GB", "b": "Capacity is 20 GB"}}

    async def compare(*_):
        return verdict

    monkeypatch.setattr(app.chat, "combine", compare)
    assert scan()[-1]["checked"] == 1
    (old,) = app._load_scan()["conflicts"]
    del verdict["conflict"]
    stats = scan()[-1]
    assert stats["incomplete"] and stats["failed"] == 1 and stats["checked"] == 0
    assert client.get("/api/health").json()["combine"]["conflicts"] == [dict(old, previous=True)]
    verdict["conflict"] = None
    assert not scan()[-1]["incomplete"]
    assert app._load_scan()["conflicts"] == []


def test_model_outage_preserves_saved_archive_finding(app, monkeypatch, scan):
    path = "kit/idea.md"
    app.shared.write(path, "An old note", "t")
    entry = {"side": "mcp", "path": path, "reason": "old verdict"}
    app.combined["archive"] = [entry]

    async def empty(*args, **kwargs):
        return httpx.Response(200, json={"choices": []}, request=httpx.Request("POST", "http://test/"))

    monkeypatch.setattr(httpx.AsyncClient, "post", empty)
    stats = scan()[-1]
    assert stats["checked"] == 0 and stats["failed"] == stats["total"] == 1 and stats["incomplete"]
    assert app._load_scan()["archive"] == [dict(entry, previous=True)]


@pytest.mark.parametrize("discovery", ["off", "outage", "ready"])
def test_unavailable_pairs_do_not_erase_previous_results_or_stop_standalone_checks(app, monkeypatch, scan, discovery):
    v = app.shared
    a, b = "kit/a.md", "kit/b.md"
    v.write(a, "note a", "t")
    v.write(b, "note b", "t")
    app.combined["pairs"] = [{"side": "mcp", "path": a, "other": b, "reason": "old"}]
    if discovery == "off":
        monkeypatch.setattr(v, "semantic", False)
    if discovery == "outage":
        def down(*_):
            raise MeilisearchCommunicationError("unavailable")
        monkeypatch.setattr(v.index, "get_similar_documents", down)
        monkeypatch.setattr(v, "combine_candidates", type(v).combine_candidates.__get__(v))
        assert v.related(a) == []  # regular navigation can still fall back to no suggestions
    if discovery == "ready":
        monkeypatch.setattr(v, "combine_candidates", lambda: [(a, b)])

    async def worth(*_):
        return {"keep": True}

    async def malformed(*_):
        return {}

    monkeypatch.setattr(app.chat, "worth", worth)
    monkeypatch.setattr(app.chat, "combine", malformed)
    stats = scan()[-1]
    assert stats["checked"] == 2 and stats["incomplete"]
    assert stats["skipped_pairs"] == ([] if discovery == "ready" else ["mcp"])
    assert stats["failed"] == int(discovery == "ready")
    assert app._load_scan()["pairs"][0]["previous"]


def test_scan_rejects_overlap_and_publishes_only_after_saving(app, client, monkeypatch, scan):
    with app.scan_lock:
        assert client.post("/api/health/combine-scan").status_code == 409
    assert scan()[-1]["done"]
    before = app._load_scan()
    app.shared.write("kit/idea.md", "an idea", "t")

    async def down(*_):
        raise httpx.ConnectError("model down")

    def full(*_):
        raise OSError("disk full")

    monkeypatch.setattr(app.chat, "worth", down)
    monkeypatch.setattr(app, "_write_private", full)
    assert "error" in scan()[-1]
    assert app._load_scan() == app.combined == before
    assert not app.scan_lock.locked()


def test_collection_retries_rename_and_preserves_report_on_read_error(app, monkeypatch, scan):
    old = app.shared.safe_path("kit/old.md")
    new = old.with_name("new.md")
    app.shared.write("kit/old.md", "Plan", "t")
    read = Path.read_text

    def rename(p, *args, **kwargs):
        if p == old:
            old.rename(new)
        return read(p, *args, **kwargs)

    async def worth(*_):
        return {"keep": False, "reason": "Retired"}

    monkeypatch.setattr(app.chat, "worth", worth)
    monkeypatch.setattr(Path, "read_text", rename)
    assert scan()[-1]["checked"] == 1
    before = app._load_scan()
    assert [x["path"] for x in before["archive"]] == ["kit/new.md"]

    def unavailable(p, *args, **kwargs):
        if p == new:
            raise PermissionError("private error details")
        return read(p, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", unavailable)
    (failure,) = scan()
    assert "previous report is unchanged" in failure["error"] and "private" not in failure["error"]
    assert app._load_scan() == app.combined == before
    assert not app.scan_lock.locked()
    monkeypatch.setattr(Path, "read_text", read)
    assert scan()[-1]["done"]


def test_report_reuses_note_text_across_checks_and_refreshes_on_next_request(app, client, monkeypatch, scan):
    a, b = "kit/a.md", "kit/b.md"
    for v in app.vaults.values():
        v.write(a, "The address is " + v.side, "t")
        v.write(b, "The address is beta", "t")
    pair = dict(side="mcp", path=a, other=b)
    app.combined.update(pairs=[pair], archive=[dict(side="mcp", path=a, reason="retired")],
                        conflicts=[dict(pair, says="The address is mcp", other_says="The address is beta")])
    counts = Counter()
    read = Path.read_text

    def counted(p, *args, **kwargs):
        if p.suffix == ".md":
            counts[p] += 1
        return read(p, *args, **kwargs)

    monkeypatch.setattr(Path, "read_text", counted)
    report = client.get("/api/health").json()["combine"]
    assert all(report[k] for k in ("pairs", "archive", "conflicts"))
    assert counts == {v.safe_path(p): 1 for v in app.vaults.values() for p in (a, b)}
    app.shared.write(a, "---\nreviewed: 2027-01-01\n---\nThe address is beta", "t")
    changed = client.get("/api/health").json()["combine"]
    assert not changed["archive"] and not changed["conflicts"] and changed["pairs"]
