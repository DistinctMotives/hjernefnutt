"""#16 NOTIFY_URL (git trouble, proposals) and #17 whoami health fields."""
import asyncio
import json
import queue
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from meilisearch import Client

from hjernefnutt import chat, mcp_server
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
