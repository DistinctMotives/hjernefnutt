"""#17 whoami shows whether the mcp vault's search is current."""
import asyncio
import json

from meilisearch import Client

from hjernefnutt import mcp_server, release
from hjernefnutt.vault import Vault


def test_whoami_health(tmp_path):
    v = Vault("s", tmp_path, Client("http://unused"), tmp_path / "files")
    m = mcp_server.build(v)

    def whoami():
        r = asyncio.run(m.call_tool("whoami", {}))
        sc = r.structured_content
        return json.loads(r.content[0].text) if sc is None else sc.get("result", sc)
    r = whoami()  # Meilisearch unreachable: still answers
    assert r["version"] == release.VERSION
    assert r["git_ok"] and "git_error" not in r and r["semantic"] == "unknown" and r["index_pending"] is None
    v.git_error, v.last_sync = "rebase conflict", "2026-12-09T10:00:00+00:00"
    v.index_status = lambda: {"embedder": "failing", "pending": 4}
    r = whoami()
    assert r == r | {"git_ok": False, "git_error": "rebase conflict", "last_sync": "2026-12-09T10:00:00+00:00",
                     "semantic": "failing", "index_pending": 4}
