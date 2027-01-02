"""Keep applies to a single check, or to one unordered pair, within a vault."""
import asyncio
import json
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from test_app import app, client  # noqa: F401 (fixtures)


@pytest.fixture
def report(app, client, monkeypatch, tmp_path):
    monkeypatch.setattr(app, "ASIDE", tmp_path / "aside.json")
    monkeypatch.setattr(app, "combined", {"pairs": [], "conflicts": [], "archive": [], "scanned": None})
    for side, vault in app.vaults.items():
        (tmp_path / side).mkdir()
        monkeypatch.setattr(vault, "root", tmp_path / side)
        monkeypatch.setattr(vault, "_near", {})
        monkeypatch.setattr(vault, "semantic", True)
        monkeypatch.setattr(vault, "related", lambda *a, **kw: [])
    return lambda: client.get("/api/health").json()


def shared_health(app):
    state = SimpleNamespace(key="reader", readonly=True, review=False)
    ctx = SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(state=state)))
    response = asyncio.run(app.mcp.call_tool("brain_health", {}, ctx)).content[0].text
    return json.loads(response)


def test_keep_is_scoped_to_one_check(app, client, report):
    path = "ideas/example.md"
    text = "---\nstatus: done\n---\nSee [[missing]].\n"
    for v in app.vaults.values():
        v.write(path, text, "owner")
    h = report()
    assert h["private"]["thin"] == h["private"]["orphans"] == []
    assert h["private"]["archivable"] and h["private"]["broken"]
    assert h["mcp"]["thin"] and h["mcp"]["orphans"]
    keep = {"side": "mcp", "path": path, "kind": "thin", "choice": "keep"}
    assert client.post("/api/health/apply", json=keep).is_success
    h = report()["mcp"]
    assert not h["thin"] and h["orphans"] and h["archivable"] and h["broken"]
    assert shared_health(app)["thin"]["total"] == 0
    assert app.shared.read(path) == text
    assert client.post("/api/health/apply", json=keep | {"kind": "archivable"}).is_success
    h = report()
    assert not h["mcp"]["archivable"] and h["private"]["archivable"]
    assert app.ASIDE.stat().st_mode & 0o777 == 0o600


def test_keep_both_is_symmetric_and_specific_to_the_pair(app, client, report, monkeypatch):
    a, b, c = paths = ["items/a.md", "items/b.md", "items/c.md"]
    text = " ".join(f"word{i}" for i in range(60))
    for v in app.vaults.values():
        for path in paths:
            v.write(path, text, "owner")
        monkeypatch.setattr(v, "related", lambda r, *args, **kw: [{"path": p} for p in paths if p != r])
    app.combined["pairs"] = [{"side": "mcp", "path": a, "other": b, "reason": "similar"}]
    assert len(report()["mcp"]["duplicates"]) == 3
    keep = {"side": "mcp", "path": b, "kind": "duplicate", "target": a, "choice": "keep"}
    assert client.post("/api/health/apply", json=keep).is_success
    h = report()
    # Equal overlap scores can leave the pairs in filesystem order.
    assert sorted((x["path"], x["other"]) for x in h["mcp"]["duplicates"]) == [(a, c), (b, c)]
    assert len(h["private"]["duplicates"]) == 3 and not h["combine"]["pairs"]
    assert shared_health(app)["duplicates"]["total"] == 2
    assert app.shared.read(b) == text
    assert client.post("/api/health/apply", json=keep | {"target": b}).status_code == 400


def test_age_dismissals_expire_and_leave_other_checks_visible(app, client, report, monkeypatch):
    path = "ideas/old.md"
    app.shared.write(path, "tiny", "owner")
    monkeypatch.setattr(app.shared, "last_commit_dates", lambda: {path: "2000-01-01T00:00:00+00:00"})
    assert report()["mcp"]["stale"]
    keep = {"side": "mcp", "path": path, "kind": "stale", "choice": "keep"}
    assert client.post("/api/health/apply", json=keep).is_success
    assert client.post("/api/health/apply", json=keep | {"kind": "orphan"}).is_success
    assert not report()["mcp"]["stale"] and report()["mcp"]["thin"]

    class Later(date):
        @classmethod
        def today(cls):
            return date.today() + timedelta(days=180)

    monkeypatch.setattr(app, "date", Later)
    h = report()["mcp"]
    assert h["stale"] and not h["orphans"]


def test_age_and_orphan_dismissals_do_not_hide_archive_suggestions(app, client, report, monkeypatch, tmp_path):
    monkeypatch.setattr(app, "COMBINED", tmp_path / "scan.json")
    monkeypatch.setattr(app, "CHAT_BASE_URL", "http://127.0.0.1:1")
    path = "ideas/retired.md"
    for v in app.vaults.values():
        v.write(path, "Old plan", "owner")
    monkeypatch.setattr(app.private, "last_commit_dates", lambda: {path: "2000-01-01T00:00:00+00:00"})

    async def worth(*_):
        return {"keep": False, "reason": "Retired"}

    monkeypatch.setattr(app.chat, "worth", worth)
    assert client.post("/api/health/combine-scan").is_success
    before = report()["combine"]["archive"]
    assert {x["side"] for x in before} == {"private", "mcp"}
    for side, kind in (("private", "stale"), ("mcp", "orphan")):
        assert client.post("/api/health/apply", json=dict(side=side, path=path, kind=kind, choice="keep")).is_success
    h = report()
    assert not h["private"]["stale"] and not h["mcp"]["orphans"]
    assert h["combine"]["archive"] == before
    assert client.post("/api/health/combine-scan").is_success
    assert report()["combine"]["archive"] == before


def test_log_rollover_never_creates_a_project_status_warning(app, report):
    app.shared.write("projects/home.md", "# Home\n\n## Log\n- 2000-01-01: first\n", "owner")
    result = app.shared.roll_over("projects/home.md", "2001-01-01", "owner")
    assert "log_of:" in app.shared.read(result["to"])
    assert report()["mcp"]["no_status"] == ["projects/home.md"]
