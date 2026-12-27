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
def test_setup_sends_settings_only_when_they_differ(tmp_path, embedder, monkeypatch):
    c = Client(os.environ["MEILI_URL"], os.environ.get("MEILI_MASTER_KEY"))
    name = f"t-i10-{uuid.uuid4().hex[:8]}"
    v = Vault(name, tmp_path / "v", c, tmp_path / "f", embedder=embedder)
    try:
        v.setup()
        c.wait_for_task(v.settings_task)
        assert _settings_tasks(c, name) == 1
        v.setup()  # unchanged: nothing enqueued
        assert v.settings_task is None and _settings_tasks(c, name) == 1
        warm = []
        monkeypatch.setattr(v, "search", lambda *a: warm.append(a))
        v.check_embedder()  # copes with no task, and still warms the model up: every restart unloads it
        assert warm == ([("warm-up", 1, 1.0)] if embedder else [])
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


def _fake(tmp_path, body: str, version: str = "1.0.0"):
    p = tmp_path / "fake-meili"
    head = f'import sys, time\nif "--version" in sys.argv: print("meilisearch {version}"); sys.exit()'
    p.write_text(f"#!{sys.executable}\n{head}\n{body}\n")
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


def test_index_copy_across_a_version_change(tmp_path, monkeypatch):
    def serve(status: str, fail_on: str = "") -> str:  # fail_on: exits while the index holds this file
        return f"""
import json, pathlib
data = pathlib.Path({str(tmp_path)!r})
if (data / "data.ms" / {fail_on or "nothing"!r}).exists(): sys.exit(1)
(data / "copies").write_text(" ".join(p.name for p in data.glob("data.ms.pre-*")))
from http.server import BaseHTTPRequestHandler, HTTPServer
class H(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers()
        self.wfile.write(json.dumps({{"results": [{{"status": {status!r}}}]}}).encode())
host, port = sys.argv[sys.argv.index("--http-addr") + 1].split(":")
HTTPServer((host, int(port)), H).serve_forever()"""

    def run(version, status="succeeded", fail_on=""):
        meili.start(tmp_path, _fake(tmp_path, serve(status, fail_on), version), timeout=5, addr=_addr())[2]()
        return (tmp_path / "VERSION").read_text(), sorted(p.name for p in tmp_path.glob("data.ms.pre-*"))

    (tmp_path / "data.ms").mkdir()
    (tmp_path / "data.ms" / "VERSION").write_text("1.0.0")  # an index from before the record existed
    (tmp_path / "data.ms" / "keep").write_text("x")
    assert run("1.1.0") == ("1.1.0", [])  # healthy: copy made before the start, gone after it
    assert (tmp_path / "copies").read_text() == "data.ms.pre-1.0.0"
    assert run("1.2.0", status="failed") == ("1.1.0", ["data.ms.pre-1.1.0"])
    assert run("1.1.0") == ("1.1.0", []) and (tmp_path / "data.ms" / "keep").exists()  # rolled back to the copy
    (tmp_path / "data.ms" / "broken").write_text("x")  # the new version can't open it: starts empty, copy stays
    assert run("1.2.0", fail_on="broken") == ("1.2.0", ["data.ms.pre-1.1.0"])
    assert (tmp_path / "data.ms.pre-1.1.0" / "keep").exists()
    (tmp_path / "data.ms").mkdir(exist_ok=True)
    (tmp_path / "data.ms" / "new").write_text("x")
    assert run("1.1.0")[0] == "1.1.0" and (tmp_path / "data.ms" / "keep").exists()  # image downgrade: restored
    monkeypatch.setattr(meili, "UPGRADE_WAIT", 0.5)
    assert run("1.4.0", status="processing") == ("1.1.0", ["data.ms.pre-1.1.0"])  # still upgrading: starts anyway
    assert run("1.4.0") == ("1.4.0", [])  # a later start sees the upgrade finished and drops the copy
    monkeypatch.setattr(meili.shutil, "disk_usage", lambda _: type("U", (), {"free": 0}))
    assert run("1.3.0", status="failed") == ("1.4.0", [])  # no room: starts without a copy
