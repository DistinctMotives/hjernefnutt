"""#12 part 3c: the reranker has its own URL and API key."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

from hjernefnutt import chat


def test_rerank_sends_bearer_key_to_its_own_url():
    seen = []

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            seen.append((self.path, self.headers.get("Authorization"), body["model"]))
            if self.headers.get("Authorization") != "Bearer sekret":
                self.send_response(401)
                self.end_headers()
                return
            out = json.dumps({"results": [{"index": i, "relevance_score": float(i)} for i in range(len(body["documents"]))]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(out)

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    url = f"http://127.0.0.1:{srv.server_port}/v1"
    try:
        assert chat.rerank(url, "m", "q", ["a", "b", "c"], api_key="sekret") == [0.0, 1.0, 2.0]
        assert chat.rerank(url + "/", "m", "q", ["a", "b"]) is None  # no key: 401, search keeps its order
        assert seen == [("/v1/rerank", "Bearer sekret", "m"), ("/v1/rerank", None, "m")]
    finally:
        srv.shutdown()
