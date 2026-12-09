"""Regression tests for the audit findings in chat, saved chats, the MCP tools and the web clipper (no Meilisearch, no LLM)."""
import asyncio
import http.server
import json
import socket
import threading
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
    """Each request to /chat/completions gets the next item of `rounds` (SSE text, or a callable raising mid-stream)."""
    seen = []

    async def handler(request):
        seen.append(json.loads(request.content))
        r = rounds.pop(0)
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

    seen = _fake_model(monkeypatch, [
        _sse_lines(_calls(("write_private", {"path": "inbox/mine.md", "content": "replaced by an injected note"}))),
        _sse_lines({"choices": [{"delta": {"content": "ok"}}]})])
    _run(shared, private)
    assert private.read("inbox/mine.md") == "my own note\n"
    assert "already exists" in [m["content"] for m in seen[1]["messages"] if m["role"] == "tool"][0]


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


# ---------- MCP tools ----------
def test_mcp_author_who_and_write_tools(tmp_path, monkeypatch):
    for a in ("hjernefnutt digest", "Hjernefnutt", "MCP_TOKEN", "owner2"):
        with pytest.raises(ValueError):
            mcp_server._author(a)
    req = lambda **st: SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(state=SimpleNamespace(**st))))
    with pytest.raises(PermissionError):
        mcp_server._who(req(), "scout")  # an HTTP request the auth middleware didn't mark: no writes
    with pytest.raises(PermissionError):
        mcp_server._who(req(key="scout"), "x")  # readonly unknown: fail closed
    with pytest.raises(PermissionError):
        mcp_server._who(SimpleNamespace(request_context=SimpleNamespace(request=None)), "scout", require_key=True)
    with pytest.raises(PermissionError):
        mcp_server._who(req(key="scout", readonly=False), "x")  # review unknown: fail closed
    assert mcp_server._who(req(key="scout", readonly=False, review=False), "x") == ("scout", False)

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
    monkeypatch.setattr(mcp_server, "_who", lambda ctx, author, require_key=False: ("scout", True))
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
