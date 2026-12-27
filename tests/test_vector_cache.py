"""#59: vectors are kept in FILES_DIR, so a lost index is rebuilt without embedding unchanged chunks again.
Needs MEILI_BIN (a meilisearch binary): the fake embedder listens on this machine's loopback."""
import json
import os
import shutil
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from meilisearch import Client

from hjernefnutt import meili
from hjernefnutt.vault import TEMPLATE, Vault
from test_index_startup import _addr


@pytest.mark.skipif(not os.environ.get("MEILI_BIN"), reason="MEILI_BIN not set")
def test_lost_index_rebuilds_from_cached_vectors(tmp_path):
    embedded, dims = [], [4]

    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_POST(self):
            texts = json.loads(self.rfile.read(int(self.headers["Content-Length"])))["input"]
            embedded.extend(t for t in texts if t not in ("test", "warm-up"))  # Meilisearch's probe, check_embedder's search
            out = json.dumps({"data": [{"embedding": [len(t), 1] + [0] * (dims[0] - 2)} for t in texts]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    emb = {"source": "rest", "url": f"http://127.0.0.1:{srv.server_port}/e",
           "request": {"model": "a", "input": ["{{text}}", "{{..}}"]},
           "response": {"data": [{"embedding": "{{embedding}}"}, "{{..}}"]}, "documentTemplate": TEMPLATE}
    (tmp_path / "v").mkdir()
    (tmp_path / "v" / "net.md").write_text("# Network\nThe quokkafirewall lives in the rack.\n")
    (tmp_path / "v" / "bread.md").write_text("# Bread\nFlour and water.\n")
    stop = None

    def start(embedder=emb):  # as the app does it: a new process, settings, then a full sync
        nonlocal stop
        if stop:
            stop()
        url, key, stop = meili.start(tmp_path / "meili", os.environ["MEILI_BIN"], addr=_addr())
        v = Vault("shared", tmp_path / "v", Client(url, key), tmp_path / "f", embedder=embedder)
        embedded.clear()
        v.setup()
        v.check_embedder()
        v.reindex()
        v.flush()
        return v

    def vectors(v):
        docs = map(dict, v.index.get_documents({"retrieveVectors": True}).results)
        return {d["path"]: d["_vectors"]["default"] for d in docs}

    try:
        v = start()
        assert len(embedded) == 2
        v.save_vectors()
        assert len(list(v.vectors.iterdir())) == 2
        before = vectors(v)

        stop()
        shutil.rmtree(tmp_path / "meili" / "data.ms")  # the index is lost
        v = start()
        assert embedded == [] and vectors(v) == before

        v.write("bread.md", "# Bread\nFlour, water and salt.\n", "t")  # a cached vector doesn't stick to the chunk
        v.flush()
        assert len(embedded) == 1 and vectors(v)["bread.md"] != before["bread.md"]
        v.delete("net.md", "t")
        v.flush()
        v.save_vectors()
        assert len(list(v.vectors.iterdir())) == 1  # only the chunk that is left

        other = emb | {"request": emb["request"] | {"model": "b"}}
        v = start(other)  # another model: the vectors that came from the cache are embedded again
        assert len(embedded) == 1
        v.save_vectors()

        stop()
        shutil.rmtree(tmp_path / "meili" / "data.ms")
        dims[0] = 8  # the model behind the same name now has another size: the cache is dropped, not retried forever
        v = start(other)
        v.retry_failed()
        v.flush()
        assert len(vectors(v)["bread.md"]["embeddings"][0]) == 8
    finally:
        if stop:
            stop()
        srv.shutdown()
