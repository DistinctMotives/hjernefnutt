"""#10: settings are sent only when they differ; a slow bundled Meilisearch keeps its index."""
import os
import socket
import sys
import uuid

import pytest
from meilisearch import Client

from hjernefnutt import meili
from hjernefnutt.vault import Vault

needs_meili = pytest.mark.skipif(not os.environ.get("MEILI_URL"), reason="MEILI_URL not set")
# userProvided: no model download, no endpoint
CHEAP = {"source": "userProvided", "dimensions": 4}


def _settings_tasks(c: Client, name: str) -> int:
    return c.http.get(f"tasks?types=settingsUpdate&indexUids={name}")["total"]


@needs_meili
@pytest.mark.parametrize("embedder", [None, CHEAP])
def test_setup_sends_settings_only_when_they_differ(tmp_path, embedder):
    c = Client(os.environ["MEILI_URL"], os.environ.get("MEILI_MASTER_KEY"))
    name = f"t-i10-{uuid.uuid4().hex[:8]}"
    v = Vault(name, tmp_path / "v", c, tmp_path / "f", embedder=embedder)
    try:
        v.setup()
        c.wait_for_task(v.settings_task)
        assert _settings_tasks(c, name) == 1
        v.setup()  # unchanged: nothing enqueued
        assert v.settings_task is None and _settings_tasks(c, name) == 1
        v.check_embedder()  # copes with no task
        assert v.index_status()["embedder"] in ("off", "ready")
        v._wait(v.index.update_settings({"searchableAttributes": ["body"]}))
        v.setup()  # a changed setting: exactly one more
        c.wait_for_task(v.settings_task)
        assert _settings_tasks(c, name) == 3
        if embedder:
            v.embedder = CHEAP | {"dimensions": 8}
            v.setup()
            assert v.settings_task is not None and _settings_tasks(c, name) == 4
    finally:
        c.delete_index(name)


def _addr():  # a free port, so parallel test runs don't collide
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return f"127.0.0.1:{s.getsockname()[1]}"


def _fake(tmp_path, body: str):
    p = tmp_path / "fake-meili"
    p.write_text(f"#!{sys.executable}\nimport sys, time\n{body}\n")
    p.chmod(0o755)
    return str(p)


def test_exited_meili_moves_index_aside(tmp_path):
    (tmp_path / "data.ms").mkdir()
    (tmp_path / "data.ms" / "keep").write_text("x")
    with pytest.raises(SystemExit):  # the fresh start exits too: the index wasn't the problem, so it goes back
        meili.start(tmp_path, _fake(tmp_path, "sys.exit(1)"), timeout=0.5, addr=_addr())
    assert (tmp_path / "data.ms" / "keep").exists() and not (tmp_path / "data.ms.old").exists()
    marker = tmp_path / "started-once"  # an index this version can't open: the fresh start works, the old one is set aside
    run = f"""
import pathlib
m = pathlib.Path({str(marker)!r})
if not m.exists():
    m.write_text("1"); sys.exit(1)
from http.server import BaseHTTPRequestHandler, HTTPServer
class H(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers()
host, port = sys.argv[sys.argv.index("--http-addr") + 1].split(":")
HTTPServer((host, int(port)), H).serve_forever()"""
    stop = meili.start(tmp_path, _fake(tmp_path, run), timeout=2, addr=_addr())[2]
    stop()
    assert (tmp_path / "data.ms.old" / "keep").exists()


def test_slow_meili_keeps_index(tmp_path):
    (tmp_path / "data.ms").mkdir()
    serve = """
from http.server import BaseHTTPRequestHandler, HTTPServer
class H(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers()
time.sleep(1.5)  # longer than the timeout: still opening its index
host, port = sys.argv[sys.argv.index("--http-addr") + 1].split(":")
HTTPServer((host, int(port)), H).serve_forever()"""
    url, _, stop = meili.start(tmp_path, _fake(tmp_path, serve), timeout=0.3, addr=_addr())
    stop()
    assert (tmp_path / "data.ms").exists() and not (tmp_path / "data.ms.old").exists()
