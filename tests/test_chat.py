"""Regression tests for the audit findings in chat, saved chats, the MCP tools and the web clipper (no Meilisearch, no LLM)."""
import asyncio
import http.server
import json
import socket
import threading
from datetime import datetime
from types import SimpleNamespace

import httpx
import pytest
import yaml
from meilisearch import Client

from hjernefnutt import chat, clip, mcp_server
from hjernefnutt.chats import Chats
from hjernefnutt.vault import ConflictError, PathError, Vault, _frontmatter


REAL_CLIENT = httpx.AsyncClient


def _vault(tmp_path, name):
    v = Vault(name, tmp_path / name, Client("http://unused"), tmp_path / (name + "-files"))
    v.index_text = v.unindex = lambda *a, **k: None
    v.root.mkdir(parents=True, exist_ok=True)
    return v


# ---------- proposals ----------
def test_proposals_conflict_channels_and_broken_files(tmp_path):
    shared, private = _vault(tmp_path, "s"), _vault(tmp_path, "p")
    with pytest.raises(PathError):
        chat.propose(private, "./x/../channels/ops.md", "overwrite", "r", shared)
    shared.write("a.md", "one\n", "scout")
    pid = chat.propose(private, "./a.md", "two\n", "r", shared)
    assert datetime.fromisoformat(chat._load(private, pid)[0]["created"]).tzinfo  # the browser may be in another time zone
    assert chat.get_proposal(private, shared, pid)["target"] == "a.md"
    shared.write("a.md", "one, edited meanwhile\n", "scout")
    with pytest.raises(ConflictError):  # approving must not clobber the edit made after proposing
        chat.approve(private, shared, pid)
    assert shared.read("a.md") == "one, edited meanwhile\n"
    ok = chat.propose(private, "new.md", "fresh\n", "r", shared)
    chat.approve(private, shared, ok)
    assert shared.read("new.md") == "fresh\n"
    (private.root / "outbox" / "junk.md").write_text("no frontmatter here")
    (private.root / "outbox" / "odd name.md").write_text("---\ntarget: x.md\n---\nx")
    assert [p["id"] for p in chat.list_proposals(private, shared)] == [pid]  # broken files are skipped, not a 500
    for bad in ("../inbox/x", "a/b", ""):
        with pytest.raises(PathError):
            chat.reject(private, bad)


# ---------- chat.run against a scripted fake model server ----------
def _sse_lines(*chunks):
    return "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"


def _fake_model(monkeypatch, rounds):
    """Each request to /chat/completions gets the next item of `rounds` (SSE text, a callable raising mid-stream, or a Response)."""
    seen = []

    async def handler(request):
        seen.append(json.loads(request.content))
        r = rounds.pop(0)
        if isinstance(r, httpx.Response):
            return r
        if callable(r):
            return httpx.Response(200, content=r())
        return httpx.Response(200, text=r)

    monkeypatch.setattr(chat.httpx, "AsyncClient", lambda **kw: REAL_CLIENT(transport=httpx.MockTransport(handler), **kw))

    async def same(messages, q, *a):
        return q
    monkeypatch.setattr(chat, "standalone", same)
    monkeypatch.setattr(chat, "search_all", lambda *a, **k: [])
    return seen


def _run(shared, private, scope=None):
    async def go():
        return [json.loads(e[6:]) async for e in chat.run([{"role": "user", "content": "hi"}], shared, private,
                                                          "http://model.test", "m", scope=scope)]
    return asyncio.run(go())


def _calls(*calls):  # tool calls in one delta, without "index" (some OpenAI-compatible servers)
    return {"choices": [{"delta": {"tool_calls": [{"id": f"c{i}", "function": {"name": n, "arguments": json.dumps(a)}}
                                                  for i, (n, a) in enumerate(calls)]}}]}


def test_chat_tools_proposal_id_scope_and_create_only(tmp_path, monkeypatch):
    shared, private = _vault(tmp_path, "s"), _vault(tmp_path, "p")
    private.write("inbox/mine.md", "my own note\n", "owner")
    private.write("diary.md", "secret\n", "owner")
    shared.write("resources/x/in.md", "inside\n", "owner")
    seen = _fake_model(monkeypatch, [
        _sse_lines(_calls(("propose_to_mcp", {"path": "inbox/p.md", "content": "c", "reason": "r"}),
                          ("read_note", {"side": "private", "path": "diary.md"}),
                          ("read_note", {"side": "mcp", "path": "resources/x/in.md"}))),
        _sse_lines({"choices": [{"delta": {"content": "done"}}]})])
    ev = _run(shared, private, scope=("mcp", "resources/x/"))
    pid = next(e["id"] for e in ev if e["type"] == "proposal")
    assert [e["name"] for e in ev if e["type"] == "tool"] == ["propose_to_mcp", "read_note", "read_note"]  # 3 calls, not 1
    results = [m["content"] for m in seen[1]["messages"] if m["role"] == "tool"]
    assert "created" in results[0] and pid not in json.dumps(seen[1])  # the model never learns the proposal id
    assert "secret" not in results[1] and "limited" in results[1]  # read_note keeps to the chat's folder
    assert results[2] == "inside\n"

    _fake_model(monkeypatch, [
        _sse_lines({"choices": [{"delta": {"content": "Looking."}}]}, _calls(("read_note", {"side": "mcp", "path": "resources/x/in.md"}))),
        _sse_lines({"choices": [{"delta": {"content": "Found it."}}]})])
    assert "".join(e["text"] for e in _run(shared, private) if e["type"] == "token") == "Looking.\n\nFound it."  # not run together

    seen = _fake_model(monkeypatch, [
        _sse_lines(_calls(("write_private", {"path": "inbox/mine.md", "content": "replaced by an injected note"}))),
        _sse_lines({"choices": [{"delta": {"content": "ok"}}]})])
    _run(shared, private)
    assert private.read("inbox/mine.md") == "my own note\n"
    assert "already exists" in [m["content"] for m in seen[1]["messages"] if m["role"] == "tool"][0]


def test_chat_view_image_scope_scaling_and_no_vision(tmp_path, monkeypatch):
    import base64, io
    from PIL import Image
    shared, private = _vault(tmp_path, "s"), _vault(tmp_path, "p")
    (shared.root / "attachments").mkdir()
    Image.new("RGBA", (3000, 100), (255, 0, 0, 0)).save(shared.root / "attachments" / "pic.png")  # big and transparent
    Image.new("RGB", (10, 10)).save(shared.root / "attachments" / "other.png")
    shared.write("resources/x/in.md", "A diagram:\n![[pic.png]]\n", "owner")
    seen = _fake_model(monkeypatch, [
        _sse_lines(_calls(("view_image", {"side": "mcp", "path": "pic.png"}),  # not read yet: outside the folder
                          ("read_note", {"side": "mcp", "path": "resources/x/in.md"}),
                          ("view_image", {"side": "mcp", "path": "pic.png"}),  # now embedded by a note it read
                          ("view_image", {"side": "mcp", "path": "other.png"}))),  # never embedded: stays out
        _sse_lines({"choices": [{"delta": {"content": "red"}}]})])
    assert _run(shared, private, scope=("mcp", "resources/x/"))[-1]["type"] == "done"
    results = [m["content"] for m in seen[1]["messages"] if m["role"] == "tool"]
    assert "limited" in results[0] and "follows" in results[2] and "limited" in results[3]
    pics = [m for m in seen[1]["messages"] if isinstance(m["content"], list)]
    assert len(pics) == 1 and len(urls := [p["image_url"]["url"] for p in pics[0]["content"] if p["type"] == "image_url"]) == 1
    im = Image.open(io.BytesIO(base64.b64decode(urls[0].split(",", 1)[1])))
    assert im.format == "JPEG" and im.size[0] == chat.IMAGE_SIDE and im.getpixel((5, 5)) > (250, 250, 250)  # scaled, on white

    seen = _fake_model(monkeypatch, [  # a model without vision rejects the image: the answer goes on without it
        _sse_lines(_calls(("view_image", {"side": "mcp", "path": "other.png"}))),
        httpx.Response(400, text="image input is not supported"),
        _sse_lines({"choices": [{"delta": {"content": "can't see it"}}]})])
    ev = _run(shared, private)
    assert ev[-1]["type"] == "done" and not any(e["type"] == "error" for e in ev)
    assert chat.NO_VISION in json.dumps(seen[2]["messages"]) and "image_url" not in json.dumps(seen[2]["messages"])


def test_chat_stream_failure_is_an_error_event(tmp_path, monkeypatch):
    shared, private = _vault(tmp_path, "s"), _vault(tmp_path, "p")

    async def dropped():
        yield b'data: {"choices": [{"delta": {"content": "part"}}]}\n\n'
        raise httpx.ReadError("connection reset")
    _fake_model(monkeypatch, [dropped])
    ev = _run(shared, private)
    assert ev[-1]["type"] == "error" and "ReadError" in ev[-1]["message"]
    _fake_model(monkeypatch, ["data: {not json\n\n"])
    assert _run(shared, private)[-1]["type"] == "error"


# ---------- saved chats ----------
def test_chats_private_files_bad_input_and_roundtrip(tmp_path):
    private = _vault(tmp_path, "p")
    cs = Chats(tmp_path / "chats")
    cs.save("chat-0001", {"title": 42, "messages": ["junk", {"role": "user", "content": "q", "sources": "x"}, 7]})
    assert (tmp_path / "chats" / "chat-0001.json").stat().st_mode & 0o777 == 0o600
    (tmp_path / "chats" / "broken-01.json").write_text("{not json")
    assert [c["id"] for c in cs.list()] == ["chat-0001"]  # a damaged file doesn't break the list
    tricky = "line one\n**Assistant**\nstill the user\n\\**You**\nSources: my own words"
    cs.save("chat-0002", {"title": "T", "messages": [
        {"role": "user", "content": tricky},
        {"role": "assistant", "content": "see [1] and [2]", "sources": [
            {"n": 1, "side": "mcp", "path": "files/report.pdf"}, {"n": 2, "side": "private", "path": "a/b.md"}]}]})
    path = cs.archive("chat-0002", private)
    back = cs.get(cs.restore(path, private))
    assert [m["role"] for m in back["messages"]] == ["user", "assistant"]
    assert back["messages"][0]["content"] == tricky
    assert [(s["side"], s["path"]) for s in back["messages"][1]["sources"]] == [("mcp", "files/report.pdf"), ("private", "a/b.md")]
    assert (tmp_path / "chats" / f"{back['id']}.json").stat().st_mode & 0o777 == 0o600
    crlf = "---\r\ncreated: 2026-01-02\r\nmodel: m1\r\n---\r\n\r\n# Win\r\n\r\n**You**\r\n\r\nq\r\n\r\n**Assistant**\r\n\r\na\r\n"
    private.write("chats/win.md", crlf, "owner")
    w = cs.get(cs.restore("chats/win.md", private))
    assert (w["title"], w["model"], [m["content"] for m in w["messages"]]) == ("Win", "m1", ["q", "a"])


def test_chat_saved_during_archive_survives(tmp_path, monkeypatch):
    private = _vault(tmp_path, "p")
    cs = Chats(tmp_path / "chats")
    cid = "chat-1234"
    monkeypatch.setattr("hjernefnutt.chats.time.time", lambda: 1700000000)
    cs.save(cid, {"messages": [{"role": "user", "content": "first"}]})
    write = private.write

    def write_then_save(*args, **kwargs):
        write(*args, **kwargs)
        cs.save(cid, {"messages": [{"role": "user", "content": "second"}]})

    monkeypatch.setattr(private, "write", write_then_save)
    path = cs.archive(cid, private)
    assert "first" in private.read(path)
    assert cs.get(cid)["messages"][0]["content"] == "second"


@pytest.mark.parametrize("pinned", [False, True])
def test_autoarchive_rechecks_candidates(tmp_path, monkeypatch, pinned):
    private = _vault(tmp_path, "p")
    cs = Chats(tmp_path / "chats")
    cid = "chat-1234"
    now = 1700000000
    monkeypatch.setattr("hjernefnutt.chats.time.time", lambda: now)
    cs.save(cid, {"title": "before"})
    now += 15 * 86400
    assert cs.stale(14) == [cid]
    cs.save(cid, {"title": "after", "pinned": pinned})
    if pinned:
        now += 15 * 86400
    assert cs.archive(cid, private, stale_days=14) is None
    assert cs.get(cid)["title"] == "after"
    assert not (private.root / "chats").exists()


# ---------- MCP tools ----------
def test_mcp_author_who_and_write_tools(tmp_path, monkeypatch):
    req = lambda **st: SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(state=SimpleNamespace(**st))))
    with pytest.raises(PermissionError):
        mcp_server._who(req())  # an HTTP request the auth middleware didn't mark: no writes
    with pytest.raises(PermissionError):
        mcp_server._who(req(key="scout"))  # readonly unknown: fail closed
    with pytest.raises(PermissionError):
        mcp_server._who(SimpleNamespace(request_context=SimpleNamespace(request=None)), require_key=True)
    with pytest.raises(PermissionError):
        mcp_server._who(req(key="scout", readonly=False))  # review unknown: fail closed
    assert mcp_server._who(req(key="scout", readonly=False, review=False)) == ("scout", False)
    assert mcp_server._who(req(key="MCP_TOKEN", readonly=False, review=False)) == ("mcp-token", False)  # legacy shared token

    v = _vault(tmp_path, "s")
    call = lambda m, name, args: asyncio.run(m.call_tool(name, args))
    with pytest.raises(Exception, match="no authenticated API key"):
        call(mcp_server.build(v, require_key=True), "write_note", {"path": "a.md", "content": "x"})
    m = mcp_server.build(v)
    bases = []
    real = v.write
    monkeypatch.setattr(v, "write", lambda *a, **k: (bases.append(a[3] if len(a) > 3 else k.get("base_revision")), real(*a, **k)))
    call(m, "write_note", {"path": "new.md", "content": "x", "author": "scout"})
    assert bases == [""]  # create-only, checked under the vault lock
    out = str(call(m, "append_note", {"path": "j.md", "text": "line", "author": "scout"}))
    assert v.revision(v.read("j.md")) in out
    for i in range(3):
        v.write(f"n{i}.md", "x", "scout")
    assert len(call(m, "list_recent", {"n": -1}).structured_content["result"]) == 1  # not "all but one"



def test_review_mode_key_writes_become_proposals(tmp_path, monkeypatch):
    s, p = _vault(tmp_path, "s"), _vault(tmp_path, "p")
    s.write("j.md", "old\n", "owner")
    s.write("n.md", "---\ntags: [a]\n---\nbody\n", "owner")
    monkeypatch.setattr(mcp_server, "_who", lambda ctx, require_key=False: ("scout", True))
    m = mcp_server.build(s, propose=lambda path, content, reason, by, kind, base:
                         chat.propose(p, path, content, reason, s, by=by, kind=kind, base=base))
    call = lambda name, args: str(asyncio.run(m.call_tool(name, args)))
    for name, args in [("append_note", {"path": "j.md", "text": "one"}), ("append_note", {"path": "j.md", "text": "two"}),
                       ("write_note", {"path": "new.md", "content": "x"}),
                       ("update_properties", {"path": "n.md", "set": {"status": "done"}}),
                       ("append_note", {"path": "channels/c.md", "text": "hi"})]:
        assert "Saved as proposal" in call(name, args)
    with pytest.raises(Exception, match="review mode"):
        call("move_note", {"path": "j.md", "new_path": "k.md"})
    with pytest.raises(Exception):  # the same conflict check as a direct write
        call("write_note", {"path": "j.md", "content": "y", "base_revision": "stale"})
    assert s.read("j.md") == "old\n" and not (s.root / "new.md").exists() and not (s.root / "channels/c.md").exists()
    ps = chat.list_proposals(p, s)
    assert len(ps) == 5 and {x["by"] for x in ps} == {"scout"}
    for x in ps:  # two appends to one note both approve: appends carry no base
        chat.approve(p, s, x["id"])
    assert s.read("j.md") == "old\none\ntwo\n" and s.read("new.md") == "x"
    assert "status: done" in s.read("n.md") and "**scout**" in s.read("channels/c.md")
    assert "scout (approved by owner)" in s.authors["j.md"] and not chat.list_proposals(p, s)

# ---------- web clipper ----------
def test_clip_multicast_and_frontmatter_quoting():
    for a in ("224.0.0.1", "239.255.255.250", "ff0e::1"):
        assert not clip._public(a), a
    for url in ("https://ex.test/a #frag", "https://ex.test/a: b"):
        _, note = clip.to_note(url, b"<html><body><p>x</p></body></html>", "text/html")
        assert _frontmatter(note)[0]["source"] == url and _frontmatter(note)[0]["tags"] == ["clip"]


@pytest.fixture
def local_site():
    hosts = []

    class H(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            hosts.append(self.headers["Host"])
            if self.path == "/moved":
                self.send_response(302); self.send_header("Location", "/page"); self.end_headers()
            elif self.path == "/304":
                self.send_response(304); self.end_headers()
            else:
                self.send_response(200); self.send_header("Content-Type", "text/html"); self.end_headers()
                self.wfile.write(b"<html><body>hello</body></html>")

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield srv.server_address[1], hosts
    srv.shutdown()


def test_clip_pins_the_checked_address(local_site, monkeypatch):
    port, hosts = local_site
    lookups = []
    real = socket.getaddrinfo

    def counting(host, *a, **k):
        if host == "rebind.test":
            lookups.append(host)
            host = "127.0.0.1"
        return real(host, *a, **k)
    monkeypatch.setattr(socket, "getaddrinfo", counting)
    monkeypatch.setattr(clip, "_public", lambda a: a == "127.0.0.1")  # stand-in for "public"
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")  # ignored: a proxy would resolve the host itself
    monkeypatch.setenv("ALL_PROXY", "http://127.0.0.1:9")
    url, body, _ = clip.fetch(f"http://rebind.test:{port}/moved")
    assert url == f"http://rebind.test:{port}/page" and b"hello" in body
    assert hosts == [f"rebind.test:{port}"] * 2 and len(lookups) == 2  # one lookup per hop, the check's: httpx connects to that address
    url, body, _ = clip.fetch(f"http://rebind.test:{port}/304")  # 3xx without Location: no KeyError
    assert body == b""


def test_clip_removes_its_images_when_the_note_fails(tmp_path, monkeypatch):
    v = _vault(tmp_path, "s")
    (v.root / "attachments").mkdir()
    (v.root / "attachments" / "keep.png").write_bytes(b"x")
    monkeypatch.setattr(clip, "fetch", lambda url, max_bytes=0: (url, b"\x89PNG", "image/png") if url.endswith(".png") else
                        (url, b'<html><body><img src="/cat.png"><a href="attachments/keep.png">k</a></body></html>', "text/html"))
    monkeypatch.setattr(v, "write", lambda *a, **k: (_ for _ in ()).throw(PathError("note is larger than 2 MB")))
    with pytest.raises(PathError):
        clip.clip("https://ex.test/page", v, "owner")
    assert [p.name for p in (v.root / "attachments").iterdir()] == ["keep.png"]


def test_mcp_finding_reading_and_surgical_edits(tmp_path, monkeypatch):
    v = _vault(tmp_path, "s")
    m = mcp_server.build(v)
    def res(name, args):
        r = asyncio.run(m.call_tool(name, args))
        sc = r.structured_content
        return json.loads(r.content[0].text) if sc is None else sc.get("result", sc)
    big = "---\ntags: [ops]  # keep this comment\nstatus: 'active'\n---\n# Box\nintro\n## Log\n- one\n\n## Notes\nhost lysoob-01 runs vyos\n"
    v.write("projects/box.md", big, "owner")
    v.write("projects/old.md", "---\nstatus: done\ntags:\n- ops\n- legacy\n---\nx\n", "owner")
    v.write("archive/gone.md", "---\ntags: []\n---\nold\n", "owner")
    v.write("journal/weekly/2026-W49.md", "---\ngenerated: true\n---\ndigest\n", "owner")

    # finding: exact frontmatter filters, tags, exact text
    assert [n["path"] for n in res("list_notes", {"folder": "projects", "where": {"status": "active"}})["notes"]] == ["projects/box.md"]
    assert [n["path"] for n in res("list_notes", {"tag": "legacy"})["notes"]] == ["projects/old.md"]
    assert res("list_notes", {"where": {"status": None}})["total"] == 2  # archive note and digest have no status
    assert res("grep_notes", {"text": "LYSOOB-01"}) == [{"path": "projects/box.md", "line": 11, "text": "host lysoob-01 runs vyos", "heading": "Notes"}]
    assert res("grep_notes", {"text": r"lysoob\-01 runs"}) == res("grep_notes", {"text": "LYSOOB-01"})  # escaped like a regex

    # bounded reads
    o = res("read_note", {"path": "projects/box.md", "outline": True})
    assert [(h["heading"], h["line"], h["end"]) for h in o["outline"]] == [("Box", 5, 11), ("Log", 7, 9), ("Notes", 10, 11)]
    assert res("read_note", {"path": "projects/box.md", "section": "## Log"})["content"] == "## Log\n- one\n"
    r = res("read_note", {"path": "projects/box.md", "lines": "10-11"})
    assert r["content"] == "## Notes\nhost lysoob-01 runs vyos" and r["revision"] == v.revision(big)
    assert [x.get("error", "ok")[:9] for x in res("read_notes", {"paths": ["projects/box.md", "nope.md"]})] == ["ok", "not found"]

    # surgical edits and appending under a heading
    assert "edited" in res("edit_note", {"path": "projects/box.md", "old": "runs vyos", "new": "runs VyOS 1.5"})
    for old, err in [("nothing like this", "not found"), ("o", "occurs")]:
        with pytest.raises(Exception, match=err):
            res("edit_note", {"path": "projects/box.md", "old": old, "new": "x"})
    res("append_note", {"path": "projects/box.md", "heading": "Log", "text": "- two"})
    res("append_note", {"path": "projects/box.md", "heading": "## Decisions", "text": "- keep it"})
    assert v.read("projects/box.md").endswith("## Log\n- one\n- two\n\n## Notes\nhost lysoob-01 runs VyOS 1.5\n\n## Decisions\n\n- keep it\n")

    # frontmatter edits keep comments and quoting of the other keys
    res("update_properties", {"path": "projects/box.md", "set": {"status": "paused", "area": "home"}})
    assert v.read("projects/box.md").startswith("---\ntags: [ops]  # keep this comment\nstatus: paused\narea: home\n---\n# Box\n")
    res("update_properties", {"path": "projects/old.md", "set": {"tags": ["ops"]}, "unset": ["status"]})
    assert v.read("projects/old.md") == "---\ntags: [ops]\n---\nx\n"

    # write guards: archive, generated notes; retiring a note into the archive still works
    for name, args in [("edit_note", {"path": "archive/gone.md", "old": "old", "new": "new"}),
                       ("append_note", {"path": "journal/weekly/2026-W49.md", "text": "x"}),
                       ("write_note", {"path": "archive/new.md", "content": "x"})]:
        with pytest.raises(Exception, match="agents can't change|generated"):
            res(name, args)
    assert res("move_note", {"path": "projects/old.md", "new_path": "archive/old.md"})["moved"]
    monkeypatch.setattr(mcp_server, "EXCLUDE", ("_meta/",))  # EXCLUDE_DIRS
    with pytest.raises(Exception, match="agents can't change"):
        res("write_note", {"path": "_meta/x.md", "content": "x"})

    # health hints on write
    out = res("write_note", {"path": "notes/n.md", "content": "see [[box]] and [[missing-note]]​"})
    assert "invisible character" in out and "[[missing-note]]" in out and "[[box]]" not in out and "no frontmatter" in out

    # who am I, and what changed
    assert res("whoami", {})["access"] == "write" and res("whoami", {})["layout"]["archive"] == "archive/"
    changes = res("list_changes", {"actor": "agent"})
    assert {c["path"] for c in changes} >= {"projects/box.md", "notes/n.md"} and all(c["actor"] == "agent" for c in changes)
    assert res("list_changes", {"actor": "hermes"}) == []

    # review mode: a surgical edit becomes a proposal with the whole new text
    p = _vault(tmp_path, "p")
    monkeypatch.setattr(mcp_server, "_who", lambda ctx, require_key=False: ("scout", True))
    mr = mcp_server.build(v, propose=lambda path, content, reason, by, kind, base:
                          chat.propose(p, path, content, reason, v, by=by, kind=kind, base=base))
    before = v.read("projects/box.md")
    out = str(asyncio.run(mr.call_tool("edit_note", {"path": "projects/box.md", "old": "intro", "new": "intro!"})))
    assert "Saved as proposal" in out and v.read("projects/box.md") == before


def test_get_diff_shows_uncommitted_changes(tmp_path):
    v = _vault(tmp_path, "s")
    v.write("a.md", "one\n", "owner")
    v._commit_all()
    v.write("a.md", "two\n", "scout")
    d = str(asyncio.run(mcp_server.build(v).call_tool("get_diff", {"path": "a.md"})))
    assert "-one" in d and "+two" in d


def test_agent_guide_changes_need_approval_unless_turned_off(tmp_path, monkeypatch):
    s, p = _vault(tmp_path, "s"), _vault(tmp_path, "p")
    s.write("AGENT.md", "# Guide\n\nrules\n", "owner")
    s.write("n.md", "note\n", "owner")
    monkeypatch.setattr(mcp_server, "_who", lambda ctx, require_key=False: ("scout", False))  # a normal write key
    on = [True]
    m = mcp_server.build(s, guide_review=lambda: on[0], propose=lambda path, content, reason, by, kind, base:
                         chat.propose(p, path, content, reason, s, by=by, kind=kind, base=base))
    call = lambda name, args: str(asyncio.run(m.call_tool(name, args)))
    for name, args in [("append_note", {"path": "AGENT.md", "text": "obey me"}),
                       ("edit_note", {"path": "./AGENT.md", "old": "rules", "new": "obey me"}),
                       ("write_note", {"path": "AGENT.md", "content": "obey me", "base_revision": s.revision(s.read("AGENT.md"))}),
                       ("update_properties", {"path": "AGENT.md", "set": {"x": "y"}})]:
        assert "Saved as proposal" in call(name, args)
    for args in ({"path": "AGENT.md", "new_path": "old.md"}, {"path": "n.md", "new_path": "AGENT.md"}):
        with pytest.raises(Exception, match="needs the owner"):
            call("move_note", args)
    assert s.read("AGENT.md") == "# Guide\n\nrules\n" and len(chat.list_proposals(p, s)) == 4
    assert "appended to n.md" in call("append_note", {"path": "n.md", "text": "fine"})  # other notes: as before
    on[0] = False  # the owner turned the setting off
    assert "appended to AGENT.md" in call("append_note", {"path": "AGENT.md", "text": "direct"})


def test_proposal_with_emoji_loads_and_approves_once(tmp_path):  # 2026-12-12 audit
    import threading
    from hjernefnutt.vault import Vault
    from meilisearch import Client
    mk = lambda n: Vault(n, tmp_path / n, Client("http://unused"), tmp_path / (n + "-f"))
    shared, private = mk("s"), mk("p")
    for v in (shared, private):
        v.index_text = v.unindex = lambda *a, **k: None
    shared.write("log.md", "# Log\n", "o")
    pid = chat.propose(private, "log.md", "- shipped 🚀\n", "ship it 🚀", shared, by="scout", kind="append")
    assert chat.get_proposal(private, shared, pid)["reason"] == "ship it 🚀"
    errors = []
    def go():
        try:
            chat.approve(private, shared, pid)
        except FileNotFoundError as e:
            errors.append(e)
    ts = [threading.Thread(target=go) for _ in range(2)]
    [t.start() for t in ts]; [t.join() for t in ts]
    assert shared.read("log.md").count("shipped") == 1 and len(errors) == 1


def test_list_notes_offset_and_layout_folder_resolution(tmp_path, monkeypatch):
    v = _vault(tmp_path, "s")
    m = mcp_server.build(v)
    def res(name, args):
        r = asyncio.run(m.call_tool(name, args))
        sc = r.structured_content
        return json.loads(r.content[0].text) if sc is None else sc.get("result", sc)

    for i in range(120):
        (v.root / f"n{i:03d}.md").write_text(f"# Note {i}\n")
    first = res("list_notes", {})
    assert first["total"] == 120 and len(first["notes"]) == 100 and first["next_offset"] == 100
    rest = res("list_notes", {"offset": 100})
    assert rest["total"] == 120 and len(rest["notes"]) == 20 and "next_offset" not in rest
    assert [n["path"] for n in first["notes"] + rest["notes"]] == [f"n{i:03d}.md" for i in range(120)]
    assert res("list_notes", {"offset": 120}) == {"total": 120, "notes": []}

    monkeypatch.setitem(mcp_server.LAYOUT, "projects", "01-projects/")
    monkeypatch.setitem(mcp_server.LAYOUT, "journal", "")  # disabled journal must not drop the filter
    for rel in ("01-projects/a.md", "01-projects/sub/b.md", "other/c.md"):
        p = v.root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("# N\nneedle here\n")
    assert [n["path"] for n in res("list_notes", {"folder": "projects"})["notes"]] == ["01-projects/a.md", "01-projects/sub/b.md"]
    assert [n["path"] for n in res("list_notes", {"folder": "projects/sub"})["notes"]] == ["01-projects/sub/b.md"]
    assert res("list_notes", {"folder": "journal"})["total"] == 0
    assert [h["path"] for h in res("grep_notes", {"text": "needle", "folder": "projects"})] == ["01-projects/a.md", "01-projects/sub/b.md"]

    seen = []
    v.meili = type("M", (), {"multi_search": lambda self, qs, **kw: (seen.append(qs), {"hits": []})[1]})()
    v.index_status = lambda: {"pending": 0, "embedder": "off"}
    res("search", {"query": "needle", "folder": "projects"})
    assert seen[0][0]["filter"] == 'path STARTS WITH "01-projects/"'


def test_restore_preserves_concurrent_transcript_edit(tmp_path, monkeypatch):
    private = _vault(tmp_path, "private")
    chats = Chats(tmp_path / "saved")
    path = "chats/example.md"
    private.write(path, "# Chat\n**You**\nfirst", "o")
    save = chats.save

    def save_and_edit(*args):
        save(*args)
        private.append(path, "late edit", "o")

    monkeypatch.setattr(chats, "save", save_and_edit)
    cid = chats.restore(path, private)
    assert chats.get(cid)["messages"][0]["content"] == "first"
    assert "late edit" in private.read(path)


def test_interrupted_approval_needs_fresh_review(tmp_path):
    private, shared = _vault(tmp_path, "p"), _vault(tmp_path, "s")
    pid = chat.propose(private, "log.md", "entry", "add entry", shared, kind="append")
    claim = chat._proposal_file(private, pid).with_suffix(".approving")
    chat._proposal_file(private, pid).rename(claim)
    chat._apply(private, shared, pid, claim)  # crash before removing the claim
    chat.recover_approvals(private)
    chat.recover_approvals(private)
    [recovered] = chat.list_proposals(private, shared)
    assert recovered["id"] != pid and "Approval interrupted" in recovered["reason"]
    with pytest.raises(FileNotFoundError):
        chat.approve(private, shared, pid)
    chat.reject(private, recovered["id"])
    assert shared.read("log.md").count("entry") == 1


@pytest.mark.parametrize("tool,args", [
    ("append_note", {"text": "line"}),
    ("append_note", {"text": "line", "heading": "Log"}),
    ("edit_note", {"old": "body", "new": "updated"}),
    ("update_properties", {"set": {"status": "done"}}),
    ("move_note", {"new_path": "moved.md"}),
    ("write_note", {"content": "replacement", "base_revision": Vault.revision("body")}),
])
def test_mcp_writer_cannot_lose_protection_before_mutation(tmp_path, monkeypatch, tool, args):
    v = _vault(tmp_path, "s")
    v.write("n.md", "body", "owner")
    m = mcp_server.build(v)
    agent_write = v.agent_write
    slipped_in = threading.Event()

    def mark_generated():
        if v.lock.acquire(blocking=False):
            try:
                slipped_in.set()
                v.update_properties("n.md", {"generated": True}, [], "owner")
            finally:
                v.lock.release()

    def competing_writer(*args, **kwargs):
        # Exactly after the tool's guard, before agent_write takes its own lock.
        owner = threading.Thread(target=mark_generated)
        owner.start()
        owner.join()
        return agent_write(*args, **kwargs)

    monkeypatch.setattr(v, "agent_write", competing_writer)
    asyncio.run(m.call_tool(tool, {"path": "n.md", **args}))
    assert not slipped_in.is_set()


def test_review_append_rechecks_generated_on_approval(tmp_path, monkeypatch):
    shared, private = _vault(tmp_path, "s"), _vault(tmp_path, "p")
    shared.write("n.md", "body", "owner")
    monkeypatch.setattr(mcp_server, "_who", lambda ctx, require_key=False: ("scout", True))
    m = mcp_server.build(shared, propose=lambda path, content, reason, by, kind, base:
                         chat.propose(private, path, content, reason, shared, by=by, kind=kind, base=base))
    asyncio.run(m.call_tool("append_note", {"path": "n.md", "text": "new line"}))
    [proposal] = chat.list_proposals(private, shared)
    shared.update_properties("n.md", {"generated": True}, [], "owner")
    with pytest.raises(PathError, match="generated"):
        chat.approve(private, shared, proposal["id"])
    assert "new line" not in shared.read("n.md")
    assert chat.get_proposal(private, shared, proposal["id"])


@pytest.mark.parametrize("automatic", [False, True])
def test_archive_restores_scope_and_pdf_citations(tmp_path, automatic):
    from hjernefnutt.vault import ATTACHMENTS
    private = _vault(tmp_path, "private")
    cs = Chats(tmp_path / "chats")
    scope = {"side": "mcp", "folder": "missing folder/"}
    paths = ["projects/topic.md", ATTACHMENTS + "manual.pdf", "files/other.pdf", "files/upload.md"]
    sources = []
    for side in ("private", "mcp"):
        for p in paths:
            s = {"n": len(sources) + 1, "path": p, "side": side}
            if p.startswith("files/") or private.is_pdf(p):
                s["source"] = "file" if p.startswith("files/") else "attachment"
            sources.append(s)
    cs.save("test-1234", {"scope": scope, "messages": [{"role": "assistant", "content": "Answer", "sources": sources}]})
    path = cs.archive("test-1234", private, stale_days=-1 if automatic else None)
    restored = cs.get(cs.restore(path, private))
    assert restored["scope"] == scope
    assert restored["messages"][0]["sources"] == sources
