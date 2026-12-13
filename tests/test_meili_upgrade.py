"""#59: the bundled Meilisearch opens the previous version's index. CI runs it (.github/meili-upgrade.sh) on a
MEILI_VERSION bump; MEILI_OLD_BIN and MEILI_NEW_BIN are the two binaries."""
import os

import pytest
from meilisearch import Client

from hjernefnutt import meili
from hjernefnutt.vault import Vault, chunk
from test_index_startup import CHEAP, _addr

OLD, NEW = os.environ.get("MEILI_OLD_BIN"), os.environ.get("MEILI_NEW_BIN")


@pytest.mark.skipif(not (OLD and NEW), reason="MEILI_OLD_BIN and MEILI_NEW_BIN not set")
def test_new_meilisearch_opens_the_old_index(tmp_path):
    docs = [d | {"_vectors": {"default": [i, 1, 0, 0]}} for i, (path, text) in enumerate([
        ("net.md", "# Network\nThe quokkafirewall lives in the rack.\n"),
        ("backup.md", "---\ntags: [ops]\n---\n# Backups\nSeven daily copies.\n"),
        ("recipe.md", "# Bread\nFlour and water.\n")]) for d in chunk(path, text)]
    for binary, upgrade in ((OLD, False), (NEW, True)):
        url, key, stop = meili.start(tmp_path, binary, addr=_addr())
        try:
            v = Vault("shared", tmp_path / "v", Client(url, key), tmp_path / "f", embedder=CHEAP)
            if not upgrade:
                v.setup()
                v._wait(v.index.add_documents(docs))
            assert v.index.get_stats().number_of_documents == len(docs)
            assert [h["path"] for h in v.index.search("quokkafirewall")["hits"]] == ["net.md"]
            vector = v.index.search("", {"vector": [2, 1, 0, 0], "hybrid": {"embedder": "default", "semanticRatio": 1}})
            assert vector["hits"][0]["path"] == "recipe.md"
        finally:
            stop()
    assert not (tmp_path / "data.ms.old").exists() and not list(tmp_path.glob("data.ms.pre-*"))
