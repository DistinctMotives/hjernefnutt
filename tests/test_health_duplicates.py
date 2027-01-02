"""Similar records can share a layout without being copies of each other."""
import pytest
from meilisearch import Client

from hjernefnutt.vault import Vault


def _snapshot(device, style):
    chunks = []
    for kind in ("storage", "network", "power", "temperature"):
        common = " ".join(f"{kind}_field{i}" for i in range(30))
        readings = " ".join(f"{device}_{kind}_{i}" for i in range(16))
        chunks.append(f"{common}\n{readings}")
    body = "\n".join(chunks)
    if style == "sections":
        return "\n".join(f"## Section {i}\n{chunk}" for i, chunk in enumerate(chunks))
    if style == "output":
        return f"~~~text\n{body}\n~~~"
    return body


@pytest.mark.parametrize("style", ["sections", "output", "plain"])
def test_distinct_records_and_near_copies(tmp_path, style):
    v = Vault("shared", tmp_path / "notes", Client("http://unused"), tmp_path / "files")
    v.index_text = lambda *a: None
    notes = {f"records/{name}.md": _snapshot(name, style) for name in ("alpha", "beta", "gamma", "delta")}
    notes["records/copy.md"] = notes["records/alpha.md"].replace("alpha_storage_2", "corrected")
    for path, text in notes.items():
        v.write(path, text, "owner")
    v.related = lambda path, n, **kw: [{"path": other} for other in notes if other != path]

    matches = v.health(set())["duplicates"]
    assert (matches[0]["path"], matches[0]["other"]) == ("records/alpha.md", "records/copy.md")
    assert matches[0]["overlap"] > 0.9
    # Removing just the layout leaves the exact same words at ordinary duplicate strength.
    if style == "plain":
        assert len(matches) == 10 and all(0.5 <= x["overlap"] < 0.6 for x in matches[1:])
    else:
        assert len(matches) == 1


def test_failed_neighbor_lookup_is_retried_on_next_check(tmp_path):
    from meilisearch.errors import MeilisearchCommunicationError
    v = Vault("shared", tmp_path / "notes", Client("http://unused"), tmp_path / "files")
    words = {path: ["same"] * 50 for path in ("guide/a.md", "guide/b.md")}

    def offline(*args, **kwargs):
        raise MeilisearchCommunicationError("offline")

    v.related = offline
    assert v.duplicates(words) == [] and not v._near
    v.related = lambda path, *a, **kw: [{"path": other} for other in words if other != path]
    assert len(v.duplicates(words)) == 1
