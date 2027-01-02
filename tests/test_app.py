"""app.py, auth.py and meili.py. The app is imported against throwaway vaults; no Meilisearch needed
(indexing is stubbed, lifespan isn't run)."""
import base64
import json
import os
import stat
import subprocess
import threading

import pytest

PW = "correct horse battery"


@pytest.fixture(scope="module")
def app(tmp_path_factory):
    d = tmp_path_factory.mktemp("app")
    env = {"OWNER_PASSWORD": PW, "MCP_TOKEN": "", "MEILI_URL": "http://127.0.0.1:1", "FILES_DIR": str(d / "files"),
           "SHARED_VAULT": str(d / "shared"), "PRIVATE_VAULT": str(d / "private"), "INDEX_PREFIX": "audit-test-",
           "CHAT_BASE_URL": ""}
    old = {k: os.environ.get(k) for k in env}
    os.environ.update(env)
    try:
        from hjernefnutt import app as a
    finally:
        for k, v in old.items():
            os.environ.pop(k) if v is None else os.environ.__setitem__(k, v)
    for v in a.vaults.values():
        v.index_text = v.unindex = lambda *x, **k: None
    return a


@pytest.fixture
def client(app):
    from fastapi.testclient import TestClient
    c = TestClient(app.app, headers={"X-Hjernefnutt": "1"})
    assert c.post("/login", data={"username": "owner", "password": PW}, follow_redirects=False).status_code == 303
    return c


def test_login_attempts_are_counted_before_the_check():
    from hjernefnutt.auth import Sessions
    s = Sessions("me", PW)
    assert s.attempt("me", PW) is True and s.fails == {}  # a right password gives its slot back
    res, start = [], threading.Barrier(20)

    def guess():
        start.wait()
        res.append(s.attempt("me", "wrong guess"))
    ts = [threading.Thread(target=guess) for _ in range(20)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert res.count(False) == 8 and res.count(None) == 12  # parallel guesses can't slip past the limit
    assert s.attempt("me", PW) is None  # locked, even for the right password
    assert s.attempt("me", PW, "10.0.0.9") is True  # but only for that client: someone else's guesses don't lock the owner out
    assert [s.attempt("me", "wrong", f"2001:db8:0:1::{n}") for n in range(9)] == [False] * 8 + [None]  # one IPv6 network is one visitor
    assert s.attempt("me", PW, "2001:db8:0:2::1") is True and s.attempt("me", PW, "::ffff:10.0.0.9") is True


def test_overlong_password_is_refused_without_scrypt(monkeypatch):
    from hjernefnutt import auth
    s = auth.Sessions("me", PW)
    monkeypatch.setattr(auth, "_scrypt", lambda *a: pytest.fail("scrypt ran"))
    s.stored = {"salt": "00", "hash": "00"}
    assert s.attempt("me", "x" * 5000) is False
    with pytest.raises(ValueError):
        s.stored = None
        s.change_password(PW, "y" * 5000)


def test_key_lookup_returns_name_and_readonly_together(tmp_path):
    from hjernefnutt.auth import ApiKeys
    ks = ApiKeys(tmp_path / "k.json", "")
    k = ks.create("reader", readonly=True)
    assert ks.lookup(k["key"]) == ("reader", True, False) and ks.lookup("nope") is None and ks.lookup("") is None
    ks.set_readonly(k["id"], False)
    assert ks.lookup(k["key"]) == ("reader", False, False)
    assert ApiKeys(tmp_path / "k2.json", "t" * 24).lookup("t" * 24) == ("MCP_TOKEN", False, False)


def test_meili_key_not_in_argv_and_app_secrets_not_inherited(tmp_path, monkeypatch):
    from hjernefnutt import meili
    seen = {}
    monkeypatch.setattr(meili.subprocess, "Popen", lambda cmd, env, **kw: seen.update(cmd=cmd, env=env))
    monkeypatch.setenv("OWNER_PASSWORD", "secret-password")
    monkeypatch.setenv("MCP_TOKEN", "secret-token")
    meili._launch("meilisearch", tmp_path, "the-key", "127.0.0.1:1")
    assert "the-key" not in seen["cmd"] and "--master-key" not in seen["cmd"]
    assert seen["env"]["MEILI_MASTER_KEY"] == "the-key"
    assert "OWNER_PASSWORD" not in seen["env"] and "MCP_TOKEN" not in seen["env"]


def test_meili_stop_kills_when_terminate_times_out():
    from hjernefnutt import meili
    calls = []

    class Proc:
        def poll(self): return None
        def terminate(self): calls.append("term")
        def kill(self): calls.append("kill")

        def wait(self, timeout=None):
            if timeout:
                raise subprocess.TimeoutExpired("meilisearch", timeout)
            calls.append("reaped")
    meili._stop(Proc())
    assert calls == ["term", "kill", "reaped"]


def test_keys_listing_counts_writes(app, client):
    app.shared.write("a.md", "x", "scout")
    app.shared.git_sync()
    app.shared.write("b.md", "y", "scout")  # not yet committed
    app.keys.create("scout")
    assert next(k for k in client.get("/api/keys").json() if k["name"] == "scout")["writes_7d"] == 2


def test_mcp_needs_a_key(app, client):
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                                  "params": {"name": "write_note", "arguments": {"path": "x.md", "content": "x"}}})
    assert r.status_code == 401 and not app.shared.safe_path("x.md").exists()


def test_rejected_mcp_auth_logs_client_address_not_the_key(app, client, caplog):
    import logging
    key = "revoked-key-0123456789abcdef"
    with caplog.at_level(logging.WARNING, logger="hjernefnutt"):
        r = client.post("/mcp", headers={"Authorization": f"Bearer {key}"},
                        json={"jsonrpc": "2.0", "id": 1, "method": "tools/call",
                              "params": {"name": "search", "arguments": {"query": "x"}}})
    assert r.status_code == 401
    recs = [x for x in caplog.records if "rejected MCP auth" in x.getMessage()]
    assert len(recs) == 1  # one line per rejected call
    assert "testclient" in recs[0].getMessage()  # TestClient's client address
    assert key not in caplog.text  # the key is never logged, not even part of it


def test_share_target_survives_login(app):
    from fastapi.testclient import TestClient
    c = TestClient(app.app)
    m = c.get("/pwa/manifest.webmanifest").json()["share_target"]
    assert m["action"] == "/share" and m["method"] == "GET" and set(m["params"]) == {"title", "text", "url"}
    r = c.get("/share?title=A%20b&text=see%20https%3A%2F%2Fx.test", follow_redirects=False)  # no session: still just a redirect
    assert r.status_code == 303 and r.headers["location"] == "/#/share?title=A%20b&text=see%20https%3A%2F%2Fx.test"
    assert c.get("/", follow_redirects=False).headers["location"] == "/login"  # no fragment, so the browser keeps #/share?…


def test_service_worker_is_public_and_versioned(app):
    from fastapi.testclient import TestClient
    r = TestClient(app.app).get("/sw.js")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/javascript")
    assert f"hjernefnutt-{app.VERSION}" in r.text and "__VERSION__" not in r.text
    assert "api\\/keys" not in r.text and "api\\/note\\/" in r.text  # only note and tree reads are kept, never keys


def test_secure_cookie_from_first_forwarded_proto(app):
    from fastapi.testclient import TestClient
    r = TestClient(app.app).post("/login", data={"username": "owner", "password": PW}, follow_redirects=False,
                                 headers={"X-Forwarded-Proto": "https, http"})
    assert "secure" in r.headers["set-cookie"].lower()


def test_popup_minutes(app, client):
    for v, want in ({"popupMinutes": "240"}, 240), ({"popupMinutes": "0"}, 60), ({"popupMinutes": "99999"}, 60), ({}, 60), ([], 60):  # 0 would be permanent
        client.patch("/api/prefs", json={"settings": json.dumps(v)})
        assert app.popup_minutes() == want


def test_prefs_private_and_survive_corruption(app, client):
    assert client.patch("/api/prefs", json={"a": "1"}).status_code == 200
    assert stat.S_IMODE(app.PREFS.stat().st_mode) == 0o600
    app.PREFS.write_text("{broken")
    assert client.get("/").status_code == 200 and client.get("/login").status_code == 200
    assert client.patch("/api/prefs", json={"b": "2"}).status_code == 200 and json.loads(app.PREFS.read_text()) == {"b": "2"}


def test_query_params_are_clamped(app, client):
    assert app._clamp(float("nan"), 0.0, 1.0) == 0.0 and app._clamp(-5, 1, 100) == 1 and app._clamp(7.0, 0.0, 1.0) == 1.0
    for i in range(3):
        app.private.write(f"r{i}.md", "x", "t")
    assert len(client.get("/api/recent?n=-1").json()) == 1


def test_document_mtime_uses_its_own_name(app, client):
    fd = app.private.files_dir
    fd.mkdir(parents=True, exist_ok=True)
    (fd / "doc.pdf").write_bytes(b"%PDF")
    (fd / "doc.pdf.txt").write_text("extracted")
    r = client.get("/api/note/private/files/nowhere/../doc.pdf").json()
    assert r["content"] == "extracted" and r["mtime"] == int((fd / "doc.pdf").stat().st_mtime)


def test_document_cannot_be_moved_across_vaults(app, client):
    fd = app.private.files_dir
    fd.mkdir(parents=True, exist_ok=True)
    (fd / "report.md").write_bytes(b"doc")
    (fd / "report.md.txt").write_text("extracted")
    r = client.post("/api/move", json={"side": "private", "path": "files/report.md", "new_side": "mcp", "new_path": "files/report.md"})
    assert r.status_code == 404 and not app.shared.safe_path("files/report.md").exists() and (fd / "report.md").exists()


@pytest.mark.parametrize("destination", ["unchanged", "edited", "deleted"])
def test_cross_vault_move_rolls_back_only_its_own_copy(app, client, monkeypatch, destination):
    path = f"move-{destination}.md"
    app.private.write(path, "original", "owner")
    write = app.shared.write

    def copy_then_edit(*args, **kwargs):
        write(*args, **kwargs)
        app.private.write(path, "new source", "owner")
        if destination == "edited":
            write(path, "new destination", "agent")
        elif destination == "deleted":
            app.shared.delete(path, "owner")

    monkeypatch.setattr(app.shared, "write", copy_then_edit)
    r = client.post("/api/move", json={"side": "private", "path": path, "new_side": "mcp", "new_path": path})
    assert r.status_code == 409
    assert app.private.read(path) == "new source"
    if destination == "edited":
        assert app.shared.read(path) == "new destination"
    else:
        assert not app.shared.safe_path(path).exists()


def test_proposal_actions_validate_the_id(client):
    for act in ("approve", "reject"):
        assert client.post(f"/api/proposals/a.b/{act}").status_code == 400


def test_chat_payload_is_validated(client):
    for body in ({"messages": [{"content": "hi"}]}, {"messages": [{"role": "system", "content": "x"}]},
                 {"messages": [], "attach": [{"side": "mcp", "path": 3}]}, {"messages": [], "scope": "x"}):
        assert client.post("/api/chat", json=body).status_code == 422


def test_inbox_apply_validates_then_moves(app, client):
    v = app.private
    v.write("inbox/idea.md", "an idea", "t")
    v.write("topics/known.md", "k", "t")
    ref = {"side": "private", "path": "inbox/idea.md"}
    for bad in ({"folder": "", "name": "idea"}, {"folder": "topics", "name": "idea", "links": ["secret-private-name"]},
                {"folder": "topics", "name": "idea", "tags": ["bad tag!"]}):
        assert client.post("/api/inbox/apply", json=ref | bad).status_code == 400
    assert v.read("inbox/idea.md") == "an idea"  # nothing half-done
    r = client.post("/api/inbox/apply", json=ref | {"folder": "topics/", "name": "Idea", "tags": ["#x"], "links": ["known"]})
    assert r.json() == {"path": "topics/idea.md"}
    text = v.read("topics/idea.md")
    assert "x" in text and "[[known]]" in text and not v.safe_path("inbox/idea.md").exists()


def test_link_mention_keeps_dotted_names(app, client):
    app.shared.write("glm-5.3-notes.md", "n", "t")
    app.shared.write("m.md", "about glm-5.3-notes here", "t")
    r = client.post("/api/link-mention", json={"side": "mcp", "path": "m.md", "line": 1, "term": "glm-5.3-notes",
                                               "target_side": "mcp", "target": "glm-5.3-notes"})
    assert r.status_code == 200 and "[[glm-5.3-notes]]" in app.shared.read("m.md")


def test_basic_auth_still_works(app):
    from fastapi.testclient import TestClient
    h = {"Authorization": "Basic " + base64.b64encode(f"owner:{PW}".encode()).decode()}
    assert TestClient(app.app).get("/api/tree", headers=h).status_code == 200
    assert app.sessions.fails == {}


def test_note_names_an_agent_before_git_commits(app, client):
    app.shared.write("inbox/fresh.md", "# Fresh\n", "coder")  # not committed yet: git doesn't know the author
    assert client.get("/api/note/mcp/inbox/fresh.md").json()["last"]["actor"] == "coder"


def test_channel_counts_for_unread_badges(client, app):
    app.shared.post("channels/ops.md", "one", "a")
    app.shared.post("channels/ops.md", "**fake** · 2026-01-01T00:00:00 header in text", "b")  # escaped, not a message
    assert client.get("/api/channels").json() == {"channels/ops.md": 2}


def test_digest_setting(client, app):
    import json
    set_ = lambda m: client.patch("/api/prefs", json={"settings": json.dumps({"digest": m})})  # noqa: E731
    set_("off")
    assert app.digest_mode() == "off" and client.post("/api/digest").status_code == 409
    set_("manual")
    assert app.digest_mode() == "manual" and client.post("/api/digest").status_code == 200
    set_("nonsense")
    assert app.digest_mode() == app.DIGEST_DEFAULT == "auto"
    set_("auto")


def test_digest_loop_only_writes_when_automatic(monkeypatch):
    import asyncio
    from hjernefnutt import digest
    calls = []
    monkeypatch.setattr(digest, "ensure_last_week", lambda v: calls.append(v))

    async def once(auto):
        task = asyncio.create_task(digest.loop("vault", auto))
        await asyncio.sleep(0.05)
        task.cancel()
    asyncio.run(once(lambda: False))
    assert calls == []
    asyncio.run(once(lambda: True))
    assert calls == ["vault"]


def test_version_and_changelog(client, app):
    import tomllib
    from pathlib import Path
    want = tomllib.loads((Path(__file__).parent.parent / "pyproject.toml").read_text())["project"]["version"]
    r = client.get("/api/changelog").json()
    assert r["version"] == app.VERSION == want and f"## {want} (" in r["markdown"]  # this release has its entry
    assert f'"version": "{want}"' in client.get("/").text


def test_chat_to_note_and_auto_archive(app, client, monkeypatch):
    import time as _t
    msgs = [{"role": "user", "content": "Which glue for the shed?"},
            {"role": "assistant", "content": "PU glue [1], within budget [2]", "sources": [{"n": 1, "side": "mcp", "path": "projects/shed.md"},
                                                                       {"n": 2, "side": "private", "path": "money.md"},
                                                                       {"n": 3, "side": "mcp", "path": "uncited.md"}]}]
    app.shared.write("projects/shed.md", "# Shed\n", "t")
    for cid in ("chat-note0001", "chat-note0002", "chat-note0003"):
        client.put(f"/api/chats/{cid}", json={"messages": msgs})
    # private, new note: written at once, chat archived, transcript linked, private source listed
    r = client.post("/api/chats/chat-note0001/note", json={"title": "Shed glue", "text": "Use PU glue.", "side": "private"}).json()
    text = app.private.read(r["path"])
    assert r["path"] == "inbox/shed-glue.md" and "Use PU glue." in text and "[[money]]" in text and "[[projects/shed]]" in text and "uncited" not in text
    assert f"Full chat: [[{r['transcript'].removesuffix('.md')}]]" in text and app.private.safe_path(r["transcript"]).exists()
    # mcp, add to a note: a proposal, never naming private notes or the private transcript
    r = client.post("/api/chats/chat-note0002/note", json={"title": "Glue", "text": "PU.", "side": "mcp", "path": "projects/shed.md"}).json()
    assert r["proposal"] and app.shared.read("projects/shed.md") == "# Shed\n"
    body = app.private.read(f"outbox/{r['proposal']}.md")
    assert "PU." in body and "money" not in body and "chats/" not in body
    # a missing target is refused before the chat is archived
    assert client.post("/api/chats/chat-note0003/note", json={"title": "x", "text": "y", "side": "private", "path": "nope.md"}).status_code == 404
    assert client.get("/api/chats/chat-note0003").status_code == 200
    # untouched for 14 days and not pinned: archived when the list loads
    p = app.chats_store._p("chat-note0003"); c = app.json.loads(p.read_text()); c["updated"] = int(_t.time()) - 15 * 86400
    p.write_text(app.json.dumps(c))
    assert "chat-note0003" not in [x["id"] for x in client.get("/api/chats").json()]
    # archived transcripts are a log: never "nothing links here" or stale in Brain health
    assert not [o for o in app.private.health(set())["orphans"] if o.startswith("chats/")]


def test_chat_title_keeps_a_rename(tmp_path):
    from hjernefnutt.chats import Chats
    c = Chats(tmp_path)
    c.save("chat-title001", {"messages": [{"role": "user", "content": "how  do I glue   wood?"}]})
    assert c.autotitle("chat-title001", "Gluing wood")["title"] == "Gluing wood"
    c.save("chat-title002", {"messages": [{"role": "user", "content": "q"}], "title": "Mine"})
    assert c.autotitle("chat-title002", "Model title") is None and c.get("chat-title002")["title"] == "Mine"


def test_chat_note_without_a_working_model(app, client, monkeypatch):
    msgs = [{"role": "user", "content": "q?"}, {"role": "assistant", "content": "a"}]
    client.put("/api/chats/chat-down0001", json={"messages": msgs})
    monkeypatch.setattr(app, "CHAT_BASE_URL", "http://127.0.0.1:1")  # nothing listens: connection refused
    r = client.post("/api/chats/chat-down0001/summary")
    assert r.status_code == 502 and "unavailable" in r.text
    assert client.post("/api/chats/chat-down0001/title").json()["title"] == "q?"  # title just stays the question

    async def nonsense(*a, **k):
        raise ValueError("the model gave no usable suggestion; try again")
    monkeypatch.setattr(app.chat, "ask_json", nonsense)
    assert client.post("/api/chats/chat-down0001/summary").status_code == 400
    assert client.post("/api/chats/chat-down0001/title").json()["title"] == "q?"
    # saving what you wrote yourself needs no model
    r = client.post("/api/chats/chat-down0001/note", json={"title": "Mine", "text": "typed by hand", "side": "private", "archive": False})
    assert "typed by hand" in app.private.read(r.json()["path"]) and client.get("/api/chats/chat-down0001").status_code == 200


def test_private_notes_need_no_incoming_links(app, client, monkeypatch):
    loose, old = "ideas/scratch.md", "ideas/old.md"
    app.private.write(loose, "# Scratch\n\nTry [[missing-idea]].\n", "t")
    app.private.write(old, "# Older note\n", "t")
    app.shared.write("kit/standalone.md", "# Standalone\n", "t")
    monkeypatch.setattr(app.private, "last_commit_dates", lambda: {old: "2000-01-01T00:00:00+00:00"})
    # Simulate an archive recommendation saved by a previous version.
    monkeypatch.setattr(app, "combined", {"scanned": 1, "pairs": [], "conflicts": [], "archive": [
        {"side": "private", "path": p, "reason": "old scan"} for p in (loose, old)]})
    report = client.get("/api/health").json()
    assert report["private"]["orphans"] == []
    assert "kit/standalone.md" in report["mcp"]["orphans"]
    assert {"path": loose, "target": "missing-idea"} in report["private"]["broken"]
    assert [x["path"] for x in report["combine"]["archive"]] == [old]

    asked = []

    async def worth(path, *_):
        asked.append(path)
        return {"keep": True}

    for v in app.vaults.values():
        monkeypatch.setattr(v, "combine_candidates", lambda: [])
    monkeypatch.setattr(app, "CHAT_BASE_URL", "http://127.0.0.1:1")
    monkeypatch.setattr(app.chat, "worth", worth)
    assert client.post("/api/health/combine-scan").is_success
    assert loose not in asked and old in asked and "kit/standalone.md" in asked


def test_scan_flags_lone_notes_not_worth_keeping(app, client, monkeypatch):
    app.shared.write("kit/howto.md", "# CPU hotplug\n\nGeneric steps from the docs.\n", "t")
    app.shared.write("kit/mine.md", "# My rack\n\nWhy I chose these switches.\n", "t")
    for v in app.vaults.values():
        monkeypatch.setattr(v, "combine_candidates", lambda: [])
    monkeypatch.setattr(app, "CHAT_BASE_URL", "http://127.0.0.1:1")
    asked = []

    async def worth(path, text, *_):
        asked.append(path)
        return {"keep": path != "kit/howto.md", "reason": "generic docs"}
    monkeypatch.setattr(app.chat, "worth", worth)
    lines = [json.loads(x) for x in client.post("/api/health/combine-scan").text.splitlines()]
    assert {"kit/howto.md", "kit/mine.md"} <= set(asked) and [x["archive"]["path"] for x in lines if "archive" in x] == ["kit/howto.md"]
    assert [(x["side"], x["path"]) for x in client.get("/api/health").json()["combine"]["archive"]] == [("mcp", "kit/howto.md")]
    assert app._load_scan()["archive"] == app.combined["archive"]  # kept across restarts
    # Keep dismisses only this archive recommendation, including on the next scan
    r = client.post("/api/health/apply", json={"side": "mcp", "path": "kit/howto.md", "kind": "archivable", "choice": "keep"})
    assert r.is_success and client.get("/api/health").json()["combine"]["archive"] == []
    assert "reviewed" not in app.shared.read("kit/howto.md")
    asked.clear(); client.post("/api/health/combine-scan")
    assert "kit/howto.md" not in asked and "kit/mine.md" in asked
    r = client.post("/api/health/apply", json={"side": "mcp", "path": "kit/mine.md", "kind": "archivable", "choice": "archive"})
    assert r.json()["done"] == "archived as archive/kit/mine.md"


def test_combine_scan_keeps_only_conflicts_quoted_from_the_notes(app, client, monkeypatch):
    import asyncio
    app.shared.write("hosts/web.md", "# Web\n\nThe web server runs on **host alpha**.\n", "t")
    app.shared.write("hosts/db.md", "# DB\n\nThe web server runs on host beta now.\n", "t")
    app.shared.write("hosts/dns.md", "# DNS\n\nNothing about the web server.\n", "t")
    app.private.write("own/x.md", "# X\n\nBackups run at 02:00 nightly.\n", "t")
    app.private.write("own/y.md", "# Y\n\nBackups run at 04:00 nightly.\n", "t")
    pairs = {"mcp": [("hosts/db.md", "hosts/web.md"), ("hosts/dns.md", "hosts/web.md")], "private": [("own/x.md", "own/y.md")]}
    for side, v in app.vaults.items():
        monkeypatch.setattr(v, "combine_candidates", lambda side=side: pairs[side])
    monkeypatch.setattr(app, "CHAT_BASE_URL", "http://127.0.0.1:1")

    async def model(a, ta, b, tb, *_):
        return {"merge": False, "conflict": {
            "hosts/db.md": {"a": "the web server runs on host alpha.", "b": "runs on host beta now"},  # swapped, case and ** differ: kept
            "hosts/dns.md": {"a": "the web server runs on host gamma", "b": "runs on host alpha"},  # made up: dropped
            "own/x.md": {"a": "Backups run at 02:00", "b": "Backups run at 04:00"}}[a]}
    monkeypatch.setattr(app.chat, "combine", model)
    lines = [json.loads(x) for x in client.post("/api/health/combine-scan").text.splitlines()]
    assert len([x for x in lines if "conflict" in x]) == 2 and lines[-1]["done"]
    # kept across restarts, owner-only: it quotes lines from private notes
    assert app.COMBINED.stat().st_mode & 0o777 == 0o600 and app._load_scan() == app.combined
    c = client.get("/api/health").json()["combine"]["conflicts"]
    assert [(x["side"], x["path"], x["says"], x["other"], x["other_says"]) for x in c] == [
        ("mcp", "hosts/db.md", "runs on host beta now", "hosts/web.md", "the web server runs on host alpha"),
        ("private", "own/x.md", "Backups run at 02:00", "own/y.md", "Backups run at 04:00")]
    # agents see the shared one only: a private conflict never reaches MCP
    from types import SimpleNamespace
    state = SimpleNamespace(key="reader", readonly=True, review=False)
    ctx = SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(state=state)))
    response = asyncio.run(app.mcp.call_tool("brain_health", {}, ctx)).content[0].text
    r = json.loads(response)["conflicts"]
    assert r == {"total": 1, "items": [{"path": "hosts/db.md", "says": "runs on host beta now", "other": "hosts/web.md",
                                        "other_says": "the web server runs on host alpha"}]}
    assert "02:00" not in response
    # fixing one of the quoted lines clears it
    app.shared.write("hosts/web.md", "# Web\n\nThe web server runs on host beta.\n", "t")
    assert [x["side"] for x in client.get("/api/health").json()["combine"]["conflicts"]] == ["private"]


def test_fix_it_on_notes_that_disagree(app, client, monkeypatch):
    app.private.write("own/x.md", "# X\n\n- Backups run at 02:00 nightly.\n- Kept 30 days.\n", "t")
    app.private.write("own/y.md", "# Y\n\nBackups run at 04:00 nightly.\n", "t")
    app.private.write("own/z.md", "# Z\n\nThe NAS is in the\nbasement closet.\n", "t")
    app.private.write("own/w.md", "# W\n\nThe NAS is in the attic.\n", "t")
    app.combined["conflicts"] = [
        {"side": "private", "path": "own/x.md", "says": "Backups run at 02:00", "other": "own/y.md", "other_says": "Backups run at 04:00"},
        {"side": "private", "path": "own/z.md", "says": "NAS is in the basement closet", "other": "own/w.md", "other_says": "NAS is in the attic"}]
    x, z = client.get("/api/health").json()["combine"]["conflicts"]
    monkeypatch.setattr(app, "CHAT_BASE_URL", "http://127.0.0.1:1")
    seen = {}

    async def model(system, prompt, *a, **k):
        seen["prompt"] = prompt
        return {"right": "b", "reason": "Y is newer.", "fix_a": "- Backups run at 04:00 nightly.", "fix_b": "Backups run at 04:00 nightly."}
    monkeypatch.setattr(app.chat, "ask_json", model)
    r = client.post("/api/health/conflict-fix", json=x).json()
    assert "A's line: - Backups run at 02:00 nightly." in seen["prompt"]
    # B's rewrite is its own line unchanged: nothing to offer there
    assert r == {"line_a": "- Backups run at 02:00 nightly.", "line_b": "Backups run at 04:00 nightly.",
                 "fix_a": "- Backups run at 04:00 nightly.", "fix_b": "", "right": "B", "reason": "Y is newer."}
    # only a conflict the scan found, and one line only
    assert client.post("/api/health/conflict-fix", json=x | {"says": "Kept 30 days"}).status_code == 409
    assert client.post("/api/health/conflict-apply", json=x | {"choice": "a", "line": "two\nlines"}).status_code == 400
    assert client.post("/api/health/conflict-apply", json=z | {"choice": "a", "line": "x"}).status_code == 409  # quote spans two lines
    assert client.post("/api/health/conflict-apply", json=x | {"choice": "a", "line": r["fix_a"]}).json()["done"] == "changed x"
    assert app.private.read("own/x.md") == "# X\n\n- Backups run at 04:00 nightly.\n- Kept 30 days.\n"
    assert client.post("/api/health/conflict-apply", json=x | {"choice": "a", "line": "again"}).status_code == 409  # settled
    # both can be true: set aside without touching either note
    assert client.post("/api/health/conflict-apply", json=z | {"choice": "dismiss"}).json()["done"] == "set aside"
    assert client.get("/api/health").json()["combine"]["conflicts"] == [] and "basement" in app.private.read("own/z.md")


def test_set_aside_survives_a_new_scan(app, client, monkeypatch):
    app.shared.write("kit/a.md", "---\nreviewed: 2026-01-01\n---\n# A\n\nThe UPS lasts 20 minutes.\n", "t")
    app.shared.write("kit/b.md", "# B\n\nThe UPS lasts 40 minutes.\n", "t")
    app.shared.write("kit/c.md", "# C\n\nUPS notes.\n", "t")
    # reviewed: is about staleness: a reviewed note is still compared with its neighbours
    monkeypatch.setattr(app.shared, "related", lambda r, n, **kw: [{"path": "kit/b.md"}] if r == "kit/a.md" else [])
    assert app.shared.combine_candidates() == [("kit/a.md", "kit/b.md")]
    monkeypatch.setattr(app.shared, "combine_candidates", lambda: [("kit/a.md", "kit/b.md"), ("kit/b.md", "kit/c.md")])
    monkeypatch.setattr(app.private, "combine_candidates", lambda: [])
    monkeypatch.setattr(app, "CHAT_BASE_URL", "http://127.0.0.1:1")

    async def model(a, ta, b, tb, *_):
        if a == "kit/a.md":
            return {"merge": False, "conflict": {"a": "lasts 20 minutes", "b": "lasts 40 minutes"}}
        return {"merge": True, "into": "A", "reason": "same topic", "conflict": None}
    monkeypatch.setattr(app.chat, "combine", model)
    scan = lambda: client.post("/api/health/combine-scan").text  # noqa: E731
    combine = lambda: client.get("/api/health").json()["combine"]  # noqa: E731
    scan()
    (c,), (p,) = combine()["conflicts"], combine()["pairs"]
    assert client.post("/api/health/conflict-apply", json=c | {"choice": "dismiss"}).json()["done"] == "set aside"
    r = client.post("/api/health/apply", json={"side": "mcp", "path": p["path"], "kind": "combine", "target": p["other"], "choice": "keep"})
    assert r.json()["done"] == "kept both" and "reviewed" not in app.shared.read(p["path"])
    scan()
    assert combine()["conflicts"] == [] and combine()["pairs"] == []
    # one of the lines changes: the conflict is a new one and shows again
    app.shared.write("kit/b.md", "# B\n\nThe UPS lasts 45 minutes.\n", "t")
    monkeypatch.setattr(app.chat, "combine", lambda a, *x: model(a, *x) if a != "kit/a.md" else _async(
        {"merge": False, "conflict": {"a": "lasts 20 minutes", "b": "lasts 45 minutes"}}))
    scan()
    assert [x["other_says"] for x in combine()["conflicts"]] == ["lasts 45 minutes"] and combine()["pairs"] == []


async def _async(x):
    return x


def test_morning_summary_hour_follows_settings(app, client):
    set_ = lambda h: client.patch("/api/prefs", json={"settings": json.dumps({"remind": h})})  # noqa: E731
    assert set_("off").status_code == 200 and app.remind_hour() is None
    set_("7")
    assert app.remind_hour() == 7
    set_("25")  # not an hour: back to REMIND_HOUR (8 when unset)
    assert app.remind_hour() == app.REMIND_DEFAULT == 8
    client.patch("/api/prefs", json={"settings": "{}"})
    assert app.remind_hour() == 8


def test_agent_write_notifications_follow_settings(app, client):
    set_ = lambda m: client.patch("/api/prefs", json={"settings": json.dumps({"notifyWrites": m})})  # noqa: E731
    assert app.notify_writes() is None  # off unless chosen
    set_("15")
    assert app.notify_writes() == 15
    for bad in ("off", "0", "-5", "soon"):
        set_(bad)
        assert app.notify_writes() is None
    client.patch("/api/prefs", json={"settings": "{}"})


def test_templates_are_listed_filled_and_confined_to_the_folder(app, client):
    from datetime import datetime
    # no templates folder yet: the endpoint lists nothing, and the dialogs look as they always did
    assert client.get("/api/templates/mcp").json() == []
    app.shared.write("templates/meeting.md", "---\ncreated: {{date}} {{time}}\n---\n\n# {{title}}\n\n<% tp.date.now() %>\n", "t")
    assert client.get("/api/templates/mcp").json() == [{"path": "templates/meeting.md", "title": "meeting"}]
    before = datetime.now().astimezone()
    r = client.post("/api/template/mcp", json={"path": "templates/meeting.md", "title": "Standup"}).json()
    after = datetime.now().astimezone()
    created = r["content"].splitlines()[1]
    # {{date}} and {{time}} filled with the local time of the request (either bound if the minute turned over)
    assert any(created == f"created: {n.strftime('%Y-%m-%d')} {n.strftime('%H:%M')}" for n in (before, after))
    assert "# Standup" in r["content"] and "<% tp.date.now() %>" in r["content"]  # {{title}} filled; Templater syntax untouched
    # a template path from the client must stay inside the templates folder
    app.shared.write("secret.md", "x", "t")
    for bad in ("secret.md", "../secret.md", "templates/../secret.md", "templates/missing.md"):
        assert client.post("/api/template/mcp", json={"path": bad, "title": "x"}).status_code in (400, 404)


def test_front_end_loads_nothing_from_other_servers(app):
    """Rule: every script, style and font is served by the app itself (vendored), never a CDN: the app works without
    internet and no third party sees who uses it. The CSP makes the browser enforce it; this keeps both honest."""
    import re
    from pathlib import Path
    for directive in app.CSP.split(";"):
        for source in directive.split()[1:]:
            assert re.fullmatch(r"'self'|'none'|'unsafe-inline'|'sha256-[\w+/=]+'|data:|blob:", source), (directive, source)
    static = Path(app.__file__).parent / "static"
    remote = re.compile(r"""(\bsrc\s*=\s*|url\(\s*|@import\s+|<link\b[^>]*\bhref\s*=\s*)["']?(https?:)?//""", re.I)
    for f in [*static.glob("*.html"), *static.glob("*.js"), *static.glob("pwa/*.webmanifest")]:
        assert not remote.search(f.read_text()), f"{f.name} loads something from another server"


def test_healthz_and_readyz_need_no_session(app):
    from fastapi.testclient import TestClient
    c = TestClient(app.app)
    r = c.get("/healthz", follow_redirects=False)
    assert r.status_code == 200 and r.content == b""
    r = c.get("/readyz", follow_redirects=False)  # nothing listens on MEILI_URL, no git loops yet
    assert r.status_code == 503 and r.content == b""


def test_readyz_follows_meili_through_a_restart_and_git_loops(app, tmp_path, monkeypatch):
    import asyncio
    import time
    from fastapi.testclient import TestClient
    from hjernefnutt import meili
    from test_index_startup import _addr, _fake
    serve = """
from http.server import BaseHTTPRequestHandler, HTTPServer
class H(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers()
host, port = sys.argv[sys.argv.index("--http-addr") + 1].split(":")
HTTPServer((host, int(port)), H).serve_forever()"""
    url, _, child = meili.start(tmp_path, _fake(tmp_path, serve), timeout=5, addr=_addr())
    monkeypatch.setattr(app, "meili_child", child)
    monkeypatch.setattr(app.meili.config, "url", url)
    calls, die = [], threading.Event()

    async def forever(*_):
        await asyncio.Event().wait()

    async def git_loop(*_):
        while not die.is_set():
            await asyncio.sleep(0.05)
    monkeypatch.setattr(app.digest, "loop", forever)
    for v in app.vaults.values():
        for name in ("git_sync", "setup", "check_embedder"):
            monkeypatch.setattr(v, name, lambda v=v, name=name: calls.append((v.side, name)))
        monkeypatch.setattr(v, "reindex", lambda v=v: calls.append((v.side, "reindex")))
        monkeypatch.setattr(v, "watch", forever)
        monkeypatch.setattr(v, "git_loop", git_loop)

    def wait_for(status):
        end = time.monotonic() + 10
        while (got := c.get("/readyz").status_code) != status and time.monotonic() < end:
            time.sleep(0.05)
        assert got == status

    with TestClient(app.app) as c:
        wait_for(200)
        first = child.proc
        calls.clear()
        first.kill()
        first.wait()
        assert c.get("/readyz").status_code == 503 and c.get("/healthz").status_code == 200
        wait_for(200)
        assert child.proc is not first
        time.sleep(0.5)
        assert {(s, n) for s, n in calls if n != "git_sync"} == {
            (s, n) for s in ("mcp", "private") for n in ("setup", "reindex", "check_embedder")}
        die.set()  # a git loop that ended: not ready
        wait_for(503)
    assert child.proc.poll() is not None  # shutdown stopped it, and nothing restarted it
    for v in app.vaults.values():
        v.stopping.clear()


def _sig(secret: str, body: bytes) -> str:
    import hashlib, hmac
    return hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()


def test_git_webhook_disabled_without_secret(app, monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.setattr(app, "GIT_WEBHOOK_SECRET", "")
    c = TestClient(app.app)  # public: no session cookie or X-Hjernefnutt header
    assert c.post("/api/webhook/git", content=b"{}").status_code == 404


def test_git_webhook_verifies_signatures_and_caps_body(app, monkeypatch):
    from fastapi.testclient import TestClient
    secret = "webhook-secret"
    monkeypatch.setattr(app, "GIT_WEBHOOK_SECRET", secret)
    calls = []
    monkeypatch.setattr(app, "trigger_webhook_sync", lambda: calls.append(1))
    c = TestClient(app.app)
    body = b'{"ref":"refs/heads/main"}'
    sig = _sig(secret, body)

    for hdrs in (
        {},
        {"X-Forgejo-Signature": ""},
        {"X-Forgejo-Signature": "deadbeef"},
        {"X-Gitea-Signature": "deadbeef"},
        {"X-Hub-Signature-256": sig},  # missing sha256= prefix
        {"X-Hub-Signature-256": "sha256=deadbeef"},
        [(b"x-forgejo-signature", b"\xe9" * 10)],  # non-ASCII must not 500 in compare_digest
        {"X-Gitlab-Token": secret},
    ):
        assert c.post("/api/webhook/git", content=body, headers=hdrs).status_code == 401
    assert calls == []

    big = b"x" * (1024 * 1024 + 1)
    assert c.post("/api/webhook/git", content=big, headers={"X-Forgejo-Signature": _sig(secret, big)}).status_code == 413
    assert calls == []

    for hdrs in (
        {"X-Forgejo-Signature": sig},
        {"X-Gitea-Signature": sig.upper()},
        {"X-Hub-Signature-256": f"sha256={sig}"},
    ):
        r = c.post("/api/webhook/git", content=body, headers=hdrs)
        assert r.status_code == 202 and r.json() == {"ok": True}
    assert len(calls) == 3


def test_git_webhook_syncs_vaults_with_remote_and_coalesces(app, monkeypatch, tmp_path):
    import time
    from fastapi.testclient import TestClient
    from meilisearch import Client
    from hjernefnutt.vault import Vault

    remote = tmp_path / "remote.git"
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(remote)], check=True)
    seed = tmp_path / "seed"
    subprocess.run(["git", "clone", "-q", str(remote), str(seed)], check=True, capture_output=True)
    (seed / "first.md").write_text("# First\n")
    ident = ("-c", "user.name=t", "-c", "user.email=t@t")
    subprocess.run(["git", "-C", str(seed), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(seed), *ident, "commit", "-q", "-m", "first"], check=True)
    subprocess.run(["git", "-C", str(seed), "push", "-q", "origin", "HEAD:main"], check=True)

    cloned = tmp_path / "shared"
    subprocess.run(["git", "clone", "-q", str(remote), str(cloned)], check=True, capture_output=True)
    sv = Vault("t-s", cloned, Client("http://unused"), tmp_path / "sf")
    pv = Vault("t-p", tmp_path / "private", Client("http://unused"), tmp_path / "pf")  # no remote
    sv.index_text = sv.unindex = pv.index_text = pv.unindex = lambda *a, **k: None
    monkeypatch.setattr(app, "vaults", {"mcp": sv, "private": pv})
    secret = "webhook-secret"
    monkeypatch.setattr(app, "GIT_WEBHOOK_SECRET", secret)

    # First verify burst coalescing and non-blocking 202
    started, release, done = threading.Event(), threading.Event(), threading.Event()
    calls = []
    real_sync = sv.git_sync

    def tracked_sync():
        calls.append(1)
        if len(calls) == 1:
            started.set()
            assert release.wait(timeout=5)
        real_sync()
        if len(calls) == 2:
            done.set()

    monkeypatch.setattr(sv, "git_sync", tracked_sync)
    monkeypatch.setattr(pv, "git_sync", lambda: pytest.fail("local-only vault should not sync on webhook"))

    # Push a new note to remote before triggering
    (seed / "pushed.md").write_text("# Pushed\n")
    subprocess.run(["git", "-C", str(seed), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(seed), *ident, "commit", "-q", "-m", "pushed"], check=True)
    subprocess.run(["git", "-C", str(seed), "push", "-q", "origin", "HEAD:main"], check=True)

    c = TestClient(app.app)
    body = b"{}"
    hdr = {"X-Forgejo-Signature": _sig(secret, body)}
    assert c.post("/api/webhook/git", content=body, headers=hdr).status_code == 202
    assert started.wait(timeout=2)
    # 4 pushes during an active sync coalesce into at most 1 follow-up sync
    for _ in range(4):
        assert c.post("/api/webhook/git", content=body, headers=hdr).status_code == 202
    release.set()
    assert done.wait(timeout=5)
    # Give the worker loop a moment to clear _webhook_running
    deadline = time.monotonic() + 2
    while app._webhook_running and time.monotonic() < deadline:
        time.sleep(0.01)
    assert len(calls) == 2
    assert sv.read("pushed.md") == "# Pushed\n"


def test_health_moves_old_log_entries_out_of_a_large_note(app, client, monkeypatch):
    monkeypatch.setattr(app.shared, "duplicates", lambda *a: [])  # needs Meilisearch
    app.shared.write("projects/long.md", "# Long\n\n## Log\n\n" + "- 2026-10-01: old\n" * 6000 + "- 2026-12-20: new\n", "t")
    [x] = client.get("/api/health").json()["mcp"]["large"]
    fix = {"side": "mcp", "path": x["path"], "kind": "large", "target": x["section"]}
    assert client.post("/api/health/apply", json={**fix, "choice": "soon"}).status_code == 400
    r = client.post("/api/health/apply", json={**fix, "choice": "2026-12-01"})
    assert r.json()["done"] == "moved 6000 entries to projects/long-log-2026-10.md"
    assert app.shared.read("projects/long.md") == "# Long\n\n## Log\n\n- Older entries: [[long-log-2026-10]]\n- 2026-12-20: new\n"
    assert client.get("/api/health").json()["mcp"]["large"] == []
    for path in ("projects/long.md", "projects/long-log-2026-10.md"):  # other tests share this vault
        app.shared.delete(path, "t")


def test_bitwarden_owner_only(app, client, tmp_path, monkeypatch):
    from test_bitwarden import Fake
    from fastapi.testclient import TestClient
    from hjernefnutt.bitwarden import Access
    provider = Fake()
    access = Access(provider, tmp_path / "acl.json", app.keys)
    monkeypatch.setattr(app, "secrets_access", access)
    user = app.keys.create("bw-test")
    req = {"sid": provider.sid, "kid": user["id"], "mode": "read", "minutes": 10}
    agent = TestClient(app.app, headers={"Authorization": "Bearer " + user["key"], "X-Hjernefnutt": "1"})
    assert agent.post("/api/bitwarden/catalog").status_code == 401
    naming = {"action": "enable", "revision": access.revision({})}
    assert agent.post("/api/bitwarden/naming", json={**naming, "preview": False}).status_code == 401
    assert client.post("/api/bitwarden/naming", json=naming).json() == {"count": 0}
    assert not access.path.exists()
    assert client.post("/api/bitwarden/naming", json={**naming, "preview": False}).is_success
    assert access.catalog()[0]["prefixes"]
    assert agent.post("/api/bitwarden/access", json=req).status_code == 401
    assert client.post("/api/bitwarden/access", json=req).status_code == 200
    catalog = client.post("/api/bitwarden/catalog")
    assert provider.value not in catalog.text and provider.sid in catalog.text
    assert access.call(user["id"], "read", provider.sid)["value"] == provider.value
    edit = f"/api/bitwarden/secret/{provider.sid}/edit"
    revision = client.post(edit, json={}).json()["revision"]
    assert agent.post(edit, json={}).status_code == 401
    assert agent.post(edit, json={"revision": revision, "changes": {"name": "Denied"}}).status_code == 401
    app.keys.revoke(user["id"])


@pytest.fixture
def secret_editor(app, tmp_path, monkeypatch):
    from test_bitwarden import Fake
    from hjernefnutt.bitwarden import Access
    provider = Fake()
    provider.user = "stored-login"
    access = Access(provider, tmp_path / "acl.json", app.keys)
    access.set_purpose(provider.sid, "Stored purpose")
    monkeypatch.setattr(app, "secrets_access", access)
    monkeypatch.setattr(app, "AUDIT", tmp_path / "audit.jsonl")
    return provider, f"/api/bitwarden/secret/{provider.sid}/edit"


def test_secret_edit_in_place(app, client, secret_editor):
    provider, route = secret_editor
    original = provider.value
    read = client.post(route, json={})
    assert read.status_code == 200 and read.headers["cache-control"] == "no-store"
    assert original not in read.text
    fields = read.json()
    revision = fields.pop("revision")
    assert revision and fields == {"name": provider.name, "username": provider.user, "purpose": "Stored purpose", "folder": ""}

    saved = client.post(route, json={"revision": revision, "changes": {"name": "Renamed service"}})
    assert saved.status_code == 200 and saved.json() == {"ok": True}
    assert saved.headers["cache-control"] == "no-store"
    assert provider.name == "Renamed service" and provider.value == original and provider.user == "stored-login"
    fresh = client.post(route, json={}).json()
    assert fresh["name"] == provider.name and fresh["purpose"] == "Stored purpose" and fresh["revision"] != revision

    changes = {"username": "updated-login", "purpose": "Updated purpose", "value": "replacement-example"}
    saved = client.post(route, json={"revision": fresh["revision"], "changes": changes})
    assert saved.is_success and saved.json() == {"ok": True}
    assert provider.value == changes["value"] and provider.user == changes["username"]
    assert client.post(route, json={}).json()["purpose"] == changes["purpose"]
    log = app.AUDIT.read_text()
    assert provider.sid in log
    for private in (original, "stored-login", "Stored purpose", provider.name, *changes.values()):
        assert private not in log


def test_secret_edit_rejects_stale_revision(app, client, secret_editor):
    provider, route = secret_editor
    revision = client.post(route, json={}).json()["revision"]
    provider.value = "rotated-elsewhere"  # a value-only change is invisible in the editor
    changes = {"value": "stale-submission", "purpose": "Stale purpose"}
    r = client.post(route, json={"revision": revision, "changes": changes})
    assert r.status_code == 409 and provider.value == "rotated-elsewhere"
    assert client.post(route, json={}).json()["purpose"] == "Stored purpose"
    log = app.AUDIT.read_text() if app.AUDIT.exists() else ""
    for private in (provider.value, provider.user, *changes.values()):
        assert private not in r.text and private not in log


def test_secret_edit_redacts_errors(app, client, secret_editor, monkeypatch):
    provider, route = secret_editor
    revision = client.post(route, json={}).json()["revision"]
    original, submitted = provider.value, "submitted-example"
    for body in ([submitted], {"changes": {"value": submitted}}, {"revision": revision, "changes": [submitted]},
                 {"revision": revision, "changes": {"value": [submitted]}},
                 {"revision": revision, "changes": {"name": " ", "value": submitted}},
                 {"revision": revision, "changes": {"purpose": submitted, "value": submitted}}):
        r = client.post(route, json=body)
        assert r.status_code in (400, 422) and submitted not in r.text and original not in r.text
    assert provider.value == original

    def fail(sid, expected=None, changes=None):
        raise ValueError(f"{original} {submitted} {provider.user}")
    monkeypatch.setattr(provider, "review", fail)
    r = client.post(route, json={"revision": revision, "changes": {"value": submitted}})
    assert r.is_error
    log = app.AUDIT.read_text() if app.AUDIT.exists() else ""
    for private in (original, submitted, provider.user):
        assert private not in r.text and private not in log


def test_bitwarden_setup(app, client, tmp_path, monkeypatch):
    from fastapi.testclient import TestClient
    from uuid import uuid4
    path = tmp_path / "connection.json"
    for k, v in dict(bw_path=path, bw_sdk=True, bw_managed=True, secrets_access=None).items():
        monkeypatch.setattr(app, k, v)
    org, project = str(uuid4()), str(uuid4())
    url = f"https://vault.bitwarden.eu/#/sm/{org}/projects/{project}/secrets"
    route = "/api/bitwarden/setup"
    def verify(data):
        if data["token"] != "dummy":
            raise ValueError(data["token"])
        assert data["organization"] == org and data["project"] == project
        return "demo"
    monkeypatch.setattr(app.bitwarden.Bitwarden, "verify", staticmethod(verify))
    assert TestClient(app.app).post(route, json={}).status_code == 401
    assert client.post(route, json={"url": "https://example.org", "token": "dummy"}).status_code == 400
    assert not path.exists()
    ok = client.post(route, json={"url": url, "token": "dummy"})
    assert ok.json() == {"project": "demo"} and app.secrets_access.provider.project.hex == project.replace("-", "")
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    failure = client.post(route, json={"url": url, "token": "failed-token"})
    assert failure.status_code == 400 and "failed-token" not in failure.text
    assert json.loads(path.read_text())["token"] == "dummy"
    monkeypatch.setattr(app, "bw_managed", False)
    assert client.post(route, json={}).status_code == 404


def test_secret_folder_api(app, client, tmp_path, monkeypatch):
    from test_bitwarden import Fake
    from hjernefnutt.bitwarden import Access
    provider = Fake()
    access = Access(provider, tmp_path / "folder-acl.json", app.keys)
    monkeypatch.setattr(app, "secrets_access", access)
    key = app.keys.create("folder-test")
    def revision():
        return client.post("/api/bitwarden/catalog").json()["rows"][0]["revision"]
    route = "/api/bitwarden/folder"
    fid = client.post(route, json={"action": "new", "revision": revision(), "name": "Test"}).json()["id"]
    assert client.post("/api/bitwarden/access", json={"sid":fid, "kid":key["id"], "mode":"read"}).is_success
    assert client.post(route, json={"action":"move", "revision":revision(), "ids":[provider.sid], "fid":fid}).is_success
    assert access.call(key["id"], "read", provider.sid)["value"] == provider.value
    # the owner adds a secret: the value shows up in no answer and not in the log, also when something is wrong
    route = "/api/bitwarden/secret"
    made = client.post(route, json={"name": "New", "value": "hush-hush-1", "folder": fid})
    assert made.is_success and access._state()[made.json()["id"]] == {"folder": fid}
    for bad in ({"name": 5, "value": "hush-hush-1"}, {"value": "hush-hush-1"}, ["hush-hush-1"], {"name": "x", "value": "hush-hush-1", "folder": "folder:x"}):
        r = client.post(route, json=bad)
        assert r.status_code == 400 and "hush" not in r.text
    # a username: set, read back and removed by the owner; the value isn't in the answer
    purpose = "/api/bitwarden/purpose"
    made = client.post(route, json={"name": "New", "value": "dummy", "purpose": " For staging "})
    assert access._state()[made.json()["id"]] == {"purpose": "For staging"}
    assert client.post(route, json={"name": "New", "value": "dummy", "purpose": "dummy"}).status_code == 400
    assert client.post(purpose, json={"sid": provider.sid, "purpose": "password=Sample123"}).status_code == 400
    assert client.post(purpose, json={"sid": provider.sid, "purpose": "Deploy builds"}).is_success
    assert access.catalog(key["id"])[0]["purpose"] == "Deploy builds"
    assert "Deploy builds" not in app.AUDIT.read_text()
    assert client.post(purpose, json={"sid": provider.sid, "purpose": ""}).is_success
    assert "purpose" not in access.catalog(key["id"])[0]
    route2 = "/api/bitwarden/username"
    assert client.post(route, json={"name": "New", "value": "hush-hush-1", "username": " svc-demo "}).is_success and provider.created == "svc-demo"
    assert client.post(route2, json={"sid": provider.sid}).json() == {"username": ""}
    assert client.post(route2, json={"sid": provider.sid, "username": "svc-demo"}).json() == {"username": "svc-demo"}
    assert client.post(route2, json={"sid": provider.sid}).json() == {"username": "svc-demo"} and provider.value == "fake-value-123"
    assert client.post(route2, json={"sid": provider.sid, "username": "a\nb"}).status_code == 400
    assert client.post(route2, json={"sid": provider.sid, "username": ""}).json() == {"username": ""} and provider.user == ""
    log = app.AUDIT.read_text()
    assert "secret_create" in log and "secret_username" in log and "hush" not in log and "svc-demo" not in log
    from fastapi.testclient import TestClient
    agent = TestClient(app.app, headers={"Authorization": "Bearer " + key["key"], "X-Hjernefnutt": "1"})
    assert agent.post(route, json={"name": "x", "value": "y"}).status_code == 401
    access.propose_change(key["id"], provider.sid, {"value": "pending-example"}, "Test")
    pid = next(iter(access.proposals))
    change = "/api/bitwarden/change/" + pid
    assert agent.post(change + "/review").status_code == 401
    assert agent.post(change + "/approve", json={}).status_code == 401
    review = client.post(change + "/review")
    assert review.headers["cache-control"] == "no-store" and review.json()["fields"]["value"] == "pending-example"
    assert client.post(change + "/approve", json={"name": "Extra"}).status_code == 400
    assert client.post(change + "/approve", json={"value": "owner-example"}).is_success
    assert provider.value == "owner-example" and "owner-example" not in app.AUDIT.read_text()
    assert agent.post(purpose, json={"sid": provider.sid, "purpose": "Edited"}).status_code == 401
    assert agent.post(route2, json={"sid": provider.sid}).status_code == 401
    app.keys.revoke(key["id"])
