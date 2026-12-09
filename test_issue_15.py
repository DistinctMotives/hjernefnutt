"""#15: /api/changes takes the same actor filter as MCP list_changes."""
from test_audit_app import app, client  # noqa: F401 (fixtures)


def test_api_changes_filters_by_actor(app, client):
    v = app.vaults["mcp"]
    v.write("i15-a.md", "a\n", "zork-bot")
    v.write("i15-b.md", "b\n", "coder")
    assert {"zork-bot", "coder"} <= {c["actor"] for c in client.get("/api/changes").json()}
    only = client.get("/api/changes", params={"actor": "ZORK"}).json()  # part of the name, any case
    assert only and {c["actor"] for c in only} == {"zork-bot"}
    assert client.get("/api/changes", params={"actor": "nobody"}).json() == []
