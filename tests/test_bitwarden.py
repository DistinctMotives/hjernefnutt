import asyncio
import json
from types import SimpleNamespace
from uuid import uuid4

import pytest
from meilisearch import Client

from hjernefnutt import bitwarden, mcp_server
from hjernefnutt.auth import ApiKeys
from hjernefnutt.vault import Vault


class Fake:
    def __init__(self):
        self.sid = str(uuid4())
        self.value = "fake-value-123"
        self.name = "Testing"

    def catalog(self):
        return {self.sid: self.name}

    def perform(self, action, sid, value, name):
        if action == "create":
            return {"id": str(uuid4())}
        assert sid == self.sid
        if action == "read":
            return {"value": self.value}
        self.value = value
        return {"updated": True}


@pytest.fixture
def setup(tmp_path):
    keys = ApiKeys(tmp_path / "keys.json", "")
    kid = keys.create("writer")["id"]
    provider = Fake()
    return bitwarden.Access(provider, tmp_path / "acl.json", keys), kid, provider.sid


def test_acl(setup, monkeypatch):
    access, kid, sid = setup
    now = 1000
    monkeypatch.setattr(bitwarden.time, "time", lambda: now)
    assert not access.catalog(kid)
    with pytest.raises(PermissionError):
        access.call(kid, "request", sid, mode="read")
    access.set_access(sid, "", "show", 0)
    assert access.catalog(kid)[0]["mode"] == "request"
    access.call(kid, "request", sid, mode="write")
    assert access.catalog(kid)[0]["pending"] == "write"
    with pytest.raises(PermissionError):
        access.call(kid, "read", sid)
    access.set_access(sid, kid, "read", 1)
    access.keys.rename(kid, "renamed")
    access.provider.name = "renamed"
    assert access.call(kid, "read", sid)["value"] == access.provider.value
    with pytest.raises(PermissionError):
        access.call(kid, "update", sid, value="forbidden")
    now += 60
    with pytest.raises(PermissionError):
        access.call(kid, "read", sid)
    access.set_access(sid, kid, "write", 0)
    now += 1000000
    access.call(kid, "update", sid, value="fresh")
    access.set_access(sid, "", "hide", 0)
    assert access.call(kid, "read", sid) == {"value": "fresh"}
    assert "fresh" not in access.path.read_text()
    access.keys.revoke(kid)
    new = access.keys.create("renamed")["id"]
    assert not access.catalog(new)
    for key in [kid, new, ""]:
        with pytest.raises(PermissionError):
            access.call(key, "read", sid)


@pytest.mark.parametrize("flag", ["readonly", "review"])
def test_write_caps(setup, flag):
    a, k, sid = setup
    with pytest.raises(PermissionError):
        a.call(k, "create", "create", name="first", value="fake")
    a.set_access("create", k, "write", 60)
    assert a.call(k, "create", "create", name="first", value="fake")["id"]
    a.set_access(sid, k, "write", 60)
    a.keys.set_access(k, **{flag: True})
    with pytest.raises(PermissionError):
        a.call(k, "update", sid, value="forbidden")
    with pytest.raises(PermissionError):
        a.call(k, "create", "create", name="second", value="fake")


def test_mcp(setup, tmp_path):
    a, k, sid = setup
    v = Vault("s", tmp_path / "v", Client("http://unused"), tmp_path / "files")
    log = tmp_path / "audit.jsonl"
    m = mcp_server.build(v, require_key=True, secrets_access=a, audit=log)
    state = SimpleNamespace(key="writer", kid=k, readonly=False, review=False)
    ctx = SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(state=state, headers={})))
    def call(tool, **args):
        return asyncio.run(m.call_tool(tool, args, ctx))

    call("request_create_secret")
    assert a.catalog()[0]["requests"][k] == "create"
    a.set_access("create", k, "once", 60)
    call("create_secret", name="Test", value="fake-value-2")
    with pytest.raises(mcp_server.ToolError):
        call("create_secret", name="Test", value="fake-value-3")
    a.set_access(sid, "", "show", 0)
    assert sid in str(call("list_secrets"))
    call("request_secret", secret_id=sid, mode="write")
    a.set_access(sid, k, "write", 60)
    assert a.provider.value in str(call("read_secret", secret_id=sid))
    call("update_secret", secret_id=sid, value="new-fake-value")
    assert a.provider.value == "new-fake-value"
    a.set_access(sid, k, "deny", 0)
    with pytest.raises(mcp_server.ToolError):
        call("read_secret", secret_id=sid)
    assert "fake-value" not in log.read_text()
    assert json.loads(log.read_text().splitlines()[-1])["secret_id"] == sid


def test_eu_provider_with_sdk_wire_format(tmp_path, monkeypatch):
    sdk = pytest.importorskip("bitwarden_sdk")
    project, org, sid = (str(uuid4()) for _ in range(3))
    secret = dict(organizationId=org, id=sid, key="Test", value="example", note="keep me", projectId=project,
                  creationDate="2026-01-01T00:00:00Z", revisionDate="2026-01-01T00:00:00Z")
    config = tmp_path / "config.json"
    config.write_text(json.dumps(dict(organization=org, project=project, token="fixture")))
    class Transport:
        def __init__(self, settings):
            s = json.loads(settings)
            assert s["apiUrl"] == "https://api.bitwarden.eu"
            assert s["identityUrl"] == "https://identity.bitwarden.eu"

        def run_command(self, cmd):
            req = json.loads(cmd)
            if req.get("loginAccessToken"):
                result = dict(authenticated=True, forcePasswordReset=False, resetMasterPassword=False)
            else:
                op = req["secrets"]
                if op.get("list"):
                    result = {"data": [dict(organizationId=org, id=sid, key="Test", projectIds=[project]),
                                       dict(organizationId=org, id=str(uuid4()), key="Other", projectIds=[str(uuid4())])]}
                else:
                    if op.get("update"):
                        assert op["update"]["note"] == "keep me" and op["update"]["projectIds"] == [project]
                    result = secret
            return json.dumps(dict(success=True, data=result))

    monkeypatch.setattr(sdk.bitwarden_client.bitwarden_py, "BitwardenClient", Transport)
    eu = bitwarden.EU(config)
    assert eu.catalog() == {sid: "Test"}
    assert eu.perform("read", sid, "", "") == {"value": "example"}
    assert eu.perform("update", sid, "fresh", "") == {"updated": True}
    assert eu.perform("create", "create", "test", "Test") == {"id": sid}
    secret["projectId"] = str(uuid4())
    with pytest.raises(bitwarden.Unavailable):
        eu.perform("read", sid, "", "")


def test_request_one_creation(setup):
    a, k, sid = setup
    assert a.call(k, "request_create", "create") == {"pending": True}
    assert a.catalog()[0]["requests"] == {k: "create"}
    a.set_access("create", k, "once", 0)
    assert a.call(k, "request_create", "create")["once"]
    new = a.call(k, "create", "create", value="dummy", name="test")
    with pytest.raises(PermissionError):
        a.call(k, "read", new["id"])
    with pytest.raises(PermissionError):
        a.call(k, "create", "create", value="dummy", name="test2")
    assert "dummy" not in a.path.read_text()
    a.keys.set_access(k, review=True)
    with pytest.raises(PermissionError):
        a.call(k, "request_create", "create")
