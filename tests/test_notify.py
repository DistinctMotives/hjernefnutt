"""#16 NOTIFY_URL (git trouble, proposals) and #17 whoami health fields."""
import asyncio
import json
import queue
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from types import SimpleNamespace

import pytest
from meilisearch import Client

from hjernefnutt import chat, mcp_server, reminders
from hjernefnutt.vault import Vault, notifier


def _vault(tmp_path, name):
    (tmp_path / name).mkdir()
    v = Vault(name, tmp_path / name, Client("http://unused"), tmp_path / (name + "-files"))
    v.index_text = v.unindex = lambda *a, **k: None
    return v


@pytest.fixture
def inbox():
    got = queue.Queue()

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            got.put((self.headers["Title"], self.headers["Authorization"],
                     self.rfile.read(int(self.headers["Content-Length"])).decode()))
            self.send_response(200)
            self.end_headers()

        def log_message(self, *a):
            pass
    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}/topic", got
    srv.shutdown()


def test_git_failing_three_rounds_then_clear(tmp_path, inbox):
    url, got = inbox
    v = _vault(tmp_path, "s")
    v.notify = notifier(url, "tk_x")
    v.git_error = "fatal: could not read from remote"
    for _ in range(5):  # one message at round 3, not every round after
        v._count_sync()
    title, auth, text = got.get(timeout=5)
    assert "failing" in title and auth == "Bearer tk_x" and "could not read from remote" in text
    v.git_error = ""
    v._count_sync()
    v._count_sync()
    assert "works again" in got.get(timeout=5)[0]
    v.git_error = "x"
    v._count_sync()
    v.git_error = ""
    v._count_sync()  # a blip of one round: nothing
    with pytest.raises(queue.Empty):
        got.get(timeout=0.5)


def test_git_sync_sets_last_sync(tmp_path):
    v = _vault(tmp_path, "s")
    v.git_sync()
    assert v.git_error == "" and v.last_sync.endswith("+00:00")


def test_proposal_notifies_without_content(tmp_path, inbox):
    url, got = inbox
    shared, private = _vault(tmp_path, "s"), _vault(tmp_path, "p")
    shared.notify = notifier(url)
    chat.propose(private, "inbox/idea.md", "secret body text", "r", shared, by="scout")
    title, auth, text = got.get(timeout=5)
    assert title == "hjernefnutt: new proposal" and auth is None
    assert "scout" in text and "inbox/idea.md" in text and "secret" not in text


def test_no_url_no_notify(tmp_path):
    assert notifier("") is None
    shared, private = _vault(tmp_path, "s"), _vault(tmp_path, "p")
    chat.propose(private, "inbox/idea.md", "x", "r", shared)  # shared.notify is None: just works
    shared.git_error = "boom"
    for _ in range(3):
        shared._count_sync()


def test_dead_endpoint_does_not_raise(tmp_path):
    notifier("http://127.0.0.1:9/nothing")("t", "x")  # logged in the background thread, never raised here


def _agents(tmp_path, every):
    """Both vaults wired as the app wires them, plus MCP write calls signed by a key."""
    shared, private = _vault(tmp_path, "s"), _vault(tmp_path, "p")
    state = tmp_path / "agent-writes.json"
    reminders.watch_writes({"mcp": shared, "private": private}, state, lambda: every)
    m = mcp_server.build(shared)

    def write(key, tool, **args):
        state_ = SimpleNamespace(key=key, readonly=False, review=False)
        ctx = SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(state=state_)))
        asyncio.run(m.call_tool(tool, args, ctx))
    return shared, private, state, write


def test_agent_writes_in_one_interval_are_one_message(tmp_path):
    shared, private, state, write = _agents(tmp_path, 15)
    write("scout", "write_note", path="a.md", content="one\ntwo\n")
    write("scout", "edit_note", path="a.md", old="two", new="deux")
    write("scout", "write_note", path="b.md", content="x\n")
    write("hermes", "write_note", path="c.md", content="y\n")
    private.write("secret-diary.md", "hidden\n", "scout")
    private.commit_now()
    shared.write("mine.md", "owner\n", "owner (web UI)")
    shared.write("approved.md", "ok\n", "scout (approved by owner)")
    shared.commit_now()
    sent, now = [], time.time()
    send = lambda at, ok=True: reminders.send_writes(shared, lambda *msg: sent.append(msg), state, 15, "https://brain.test", at)
    assert send(now + 14 * 60) is False and sent == []
    assert send(now + 16 * 60) is True
    assert send(now + 60 * 60) is False and len(sent) == 1
    title, text = sent[0]
    assert title == "hjernefnutt: agent writes to 3 notes"
    assert text.split("\n") == ["scout: a +3 \u22121", "scout: b +1 \u22120", "hermes: c +1 \u22120",
                                "https://brain.test/#/changes"]


def test_agent_write_message_links_one_agent_and_is_capped():
    q = [{"agent": "my bot", "path": f"n{i}.md", "add": 1, "del": 0, "at": 0} for i in range(15)]
    lines = reminders.writes_message(q, "https://brain.test")[1].split("\n")
    assert len(lines) == 14 and lines[-2] == "and 3 more" and lines[-1] == "https://brain.test/#/changes/my%20bot"
    assert "http" not in reminders.writes_message(q, "")[1]


def test_agent_writes_setting_off_sends_nothing(tmp_path):
    shared, _, state, write = _agents(tmp_path, None)
    write("scout", "write_note", path="a.md", content="one\n")
    sent = []
    assert not reminders.send_writes(shared, lambda *msg: sent.append(msg), state, None, "", time.time() + 3600)
    assert sent == [] and not state.exists()


def test_failed_agent_write_notification_is_retried(tmp_path):
    shared, _, state, write = _agents(tmp_path, 1)
    write("scout", "write_note", path="a.md", content="one\n")
    dead = notifier("http://127.0.0.1:9/nothing")
    assert not reminders.send_writes(shared, dead, state, 1, "", time.time() + 120)
    sent = []
    assert reminders.send_writes(shared, lambda *msg: sent.append(msg), state, 1, "", time.time() + 120) and sent
