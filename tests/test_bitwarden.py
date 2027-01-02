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
        self.user = ""

    def catalog(self):
        return {self.sid: self.name}

    def review(self, sid, expected=None, changes=None):
        assert sid == self.sid
        rev = bitwarden.Access.revision([self.name, self.value, self.user])
        if expected and rev != expected:
            return None
        if changes:
            self.name = changes.get("name", self.name)
            self.value = changes.get("value", self.value)
            self.user = changes.get("username", self.user)
        return rev, self.name, self.user

    def perform(self, action, sid, value, name, username=None):
        if action == "create":
            self.created = username
            return {"id": str(uuid4())}
        assert sid == self.sid
        if action == "read":
            return {"value": self.value, **({"username": self.user} if self.user else {})}
        self.value = self.value if value is None else value
        self.user = self.user if username is None else username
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
    with pytest.raises(bitwarden.Refused, match="expired. Call request_secret"):
        access.call(kid, "read", sid)
    access.set_access(sid, kid, "write", 0)
    now += 1000000
    access.call(kid, "update", sid, value="fresh")
    access.set_access(sid, "", "hide", 0)
    assert access.call(kid, "read", sid) == {"value": "fresh", "expires_in_minutes": None}
    assert "fresh" not in access.path.read_text()
    access.keys.revoke(kid)
    new = access.keys.create("renamed")["id"]
    assert not access.catalog(new)
    for key in [kid, new, ""]:
        with pytest.raises(PermissionError):
            access.call(key, "read", sid)


def test_agents_learn_how_long_access_lasts(setup, monkeypatch):
    a, k, sid = setup
    now, asked = 1000, []
    monkeypatch.setattr(bitwarden.time, "time", lambda: now)
    monkeypatch.setattr(a, "on_request", lambda: asked.append(1), raising=False)
    a.set_access(sid, "", "show", 0)
    assert "expires_in_minutes" not in a.catalog(k)[0]  # nothing granted yet
    a.set_access(sid, k, "read", 60)
    now += 13 * 60
    assert a.catalog(k)[0]["expires_in_minutes"] == a.call(k, "read", sid)["expires_in_minutes"] == 47
    again = a.call(k, "request", sid, mode="read")
    assert again["granted"] and again["expires_in_minutes"] == 47 and "already" in again["message"]
    assert not asked and not a.pending()
    assert a.call(k, "request", sid, mode="write") == {"pending": True} and asked  # more than it has: that is a request
    a.set_access(sid, k, "write", 60)
    assert a.call(k, "request", sid, mode="read")["mode"] == a.call(k, "request", sid, mode="write")["mode"] == "write"
    a.set_access(sid, "", "hide", 0)
    now += 3600
    with pytest.raises(bitwarden.Refused, match="Ask the owner"):
        a.call(k, "read", sid)
    a.set_access(sid, k, "deny", 0)
    with pytest.raises(PermissionError):  # revoked, not expired
        a.call(k, "read", sid)
    a.set_access("create", k, "write", 15)
    assert a.call(k, "request_create", "create")["expires_in_minutes"] == 15
    now += 900
    with pytest.raises(bitwarden.Refused, match="request_create_secret"):
        a.call(k, "create", "create", name="n", value="v")
    fid = a.folder("new", name="Media", revision=a.catalog()[0]["revision"])
    a.folder("move", fid=fid, ids=[sid], revision=a.catalog()[0]["revision"])
    a.set_access(fid, k, "read", 15)
    assert a.call(k, "request", sid, mode="read")["expires_in_minutes"] == a.folders(k)[0]["expires_in_minutes"] == 15
    now += 900
    with pytest.raises(bitwarden.Refused):
        a.call(k, "read", sid)
    a.set_access(sid, k, "block", 0)
    with pytest.raises(PermissionError):
        a.call(k, "read", sid)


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

    call("request_create_secret", wait=0)
    assert a.catalog()[0]["requests"][k] == "create"
    a.set_access("create", k, "once", 60)
    call("create_secret", name="Test", value="fake-value-2", purpose="Deploy builds")
    assert any(row.get("purpose") == "Deploy builds" for row in a._state().values())
    with pytest.raises(mcp_server.ToolError):
        call("create_secret", name="Test", value="fake-value-3")
    with pytest.raises(mcp_server.ToolError, match="request_create_secret"):  # says what to do, not just "failed"
        a.set_access("create", k, "once", 60)
        call("create_secret", name="Test", value="fake-value-4", folder="Media")
    call("request_create_secret", folder="Media", wait=0)
    a.set_access("create", k, "once", 60, "Media")
    call("create_secret", name="Test", value="fake-value-5")
    assert "Media" in str(call("list_secrets"))
    a.set_access(sid, "", "show", 0)
    ref = "secret:" + sid[:8]
    listing = str(call("list_secrets"))
    assert sid in listing and ref in listing
    with pytest.raises(mcp_server.ToolError):
        call("set_secret_purpose", secret_id=ref, purpose="Not allowed")
    call("request_secret", secret_id=ref, mode="write", wait=0)
    assert a.waiting(k, sid)
    with pytest.raises(mcp_server.ToolError):
        call("read_secret", secret_id=ref)
    a.set_access(sid, k, "write", 60)
    assert a.provider.value in str(call("read_secret", secret_id=sid))
    assert a.provider.value in str(call("read_secret", secret_id=ref.upper()))
    call("set_secret_purpose", secret_id=ref, purpose="Deploy builds")
    assert "Deploy builds" in str(call("list_secrets")) and "Deploy builds" not in log.read_text()
    assert sid in str(call("list_secrets", query="BUILDS testing"))
    assert sid in str(call("list_secrets", query=ref))
    assert sid not in str(call("list_secrets", query="builds production"))
    assert sid not in str(call("list_secrets", query=a.provider.value))
    assert "BUILDS" not in log.read_text()
    assert a.provider.value == "fake-value-123"
    with pytest.raises(mcp_server.ToolError, match="credential"):
        call("set_secret_purpose", secret_id=sid, purpose="password=Sample123")
    call("set_secret_purpose", secret_id=sid, purpose="")
    assert "purpose" not in a.catalog(k)[0]
    call("update_secret", secret_id=ref, value="new-fake-value")
    assert json.loads(log.read_text().splitlines()[-1])["secret_id"] == sid
    assert a.provider.value == "new-fake-value" and "username" not in str(call("read_secret", secret_id=sid))
    call("update_secret", secret_id=sid, value="new-fake-value", username="svc-demo")
    call("update_secret", secret_id=sid, value="new-fake-value")  # leaving it out keeps it
    assert "svc-demo" in str(call("read_secret", secret_id=sid)) and "svc-demo" not in str(call("list_secrets"))
    with pytest.raises(mcp_server.ToolError, match="username of up to 256"):
        call("update_secret", secret_id=sid, value="x", username="two\nlines")
    a.set_access("create", k, "once", 60)
    call("create_secret", name="Test", value="fake-value-6", username="svc-demo")
    assert a.provider.created == "svc-demo"
    a.set_access(sid, k, "deny", 0)
    with pytest.raises(mcp_server.ToolError):
        call("read_secret", secret_id=sid)
    assert "fake-value" not in log.read_text() and "svc-demo" not in log.read_text()
    assert json.loads(log.read_text().splitlines()[-1])["secret_id"] == sid


def test_agent_waits_for_the_answer(setup, tmp_path, monkeypatch):
    """The request holds until the owner answers, so nobody has to tell the agent. A no is heard once and not asked again."""
    a, k, sid = setup
    asked = []
    monkeypatch.setattr(a, "on_request", lambda: asked.append(1))
    m = mcp_server.build(Vault("s", tmp_path / "v", Client("http://unused"), tmp_path / "files"), require_key=True, secrets_access=a)
    ctx = SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(
        state=SimpleNamespace(key="writer", kid=k, readonly=False, review=False), headers={})))
    a.set_access(sid, "", "show", 0)

    def request(answer=None, tool="request_secret", wait=20, **args):
        async def run():
            waiting = asyncio.create_task(m.call_tool(tool, {"wait": wait, **args}, ctx))
            if answer:
                while not a.waiting(k, args.get("secret_id", "create")):
                    await asyncio.sleep(.01)
                a.set_access(*answer)
            return json.loads((await waiting).content[0].text)
        return asyncio.run(run())

    yes = request((sid, k, "read", 5), secret_id=sid)
    assert yes["expires_in_minutes"] in (4, 5) and yes["message"] == "The owner said yes."
    assert "already have" in request(secret_id=sid)["message"] and len(asked) == 1
    no = request((sid, k, "dismiss", 0), secret_id=sid, mode="write")
    assert no["granted"] is False and no["mode"] == "read" and "Don't ask again" in no["message"] and len(asked) == 2
    assert request(secret_id=sid, mode="write", wait=0)["pending"] and len(asked) == 3  # told to ask again: that works
    a.set_access(sid, k, "dismiss", 0)  # answered between two calls: also heard, not asked again
    assert request(secret_id=sid, mode="write", wait=0)["granted"] is False and len(asked) == 3
    assert request(("create", k, "once", 60, "Media"), "request_create_secret", folder="Media")["granted"]
    a.set_access(sid, k, "deny", 0)
    now = [1000.0]
    monkeypatch.setattr(mcp_server, "time", SimpleNamespace(monotonic=lambda: now[0]))
    for minute in range(12):
        message = request(secret_id=sid, wait=0)["message"]
        assert ("Call this again now" in message) == (minute < 10), minute
        now[0] += 60
    now[0] += 3600
    assert "Call this again now" in request(secret_id=sid, wait=0)["message"] and len(asked) == 5


@pytest.mark.parametrize("region,domain", [("eu", "eu"), ("us", "com")])
def test_provider_with_sdk_wire_format(tmp_path, monkeypatch, region, domain):
    sdk = pytest.importorskip("bitwarden_sdk")
    project, org, sid = (str(uuid4()) for _ in range(3))
    secret = dict(organizationId=org, id=sid, key="Test", value="example", note="keep me", projectId=project,
                  creationDate="2026-01-01T00:00:00Z", revisionDate="2026-01-01T00:00:00Z")
    config = tmp_path / "config.json"
    config.write_text(json.dumps(dict(organization=org, project=project, token="fixture", region=region)))
    refuse, note, values = False, "keep me", []
    class Transport:
        def __init__(self, settings):
            s = json.loads(settings)
            assert s["apiUrl"] == f"https://api.bitwarden.{domain}"
            assert s["identityUrl"] == f"https://identity.bitwarden.{domain}"

        def run_command(self, cmd):
            req = json.loads(cmd)
            if req.get("loginAccessToken"):
                result = dict(authenticated=True, forcePasswordReset=False, resetMasterPassword=False)
            else:
                op = req["secrets"]
                if op.get("list"):
                    result = {"data": [dict(organizationId=org, id=sid, key="Test", projectIds=[project]),
                                       dict(organizationId=org, id=str(uuid4()), key="Other", projectIds=[str(uuid4())])]}
                elif op.get("delete"):
                    result = {"data": [{"id": i, "error": "no access" if refuse else None} for i in op["delete"]["ids"]]}
                else:
                    if op.get("update"):
                        values.append(op["update"]["value"])
                        assert op["update"]["note"] == note and op["update"]["projectIds"] == [project]
                        if op["update"]["key"] == "Group/Test":
                            assert op["update"]["value"] == "example"
                        return json.dumps(dict(success=True, data={**secret, **op["update"]}))
                    result = secret
            return json.dumps(dict(success=True, data=result))

    monkeypatch.setattr(sdk.bitwarden_client.bitwarden_py, "BitwardenClient", Transport)
    eu = bitwarden.Bitwarden(config)
    assert eu.catalog() == {sid: "Test"}
    assert eu.perform("read", sid, "", "") == {"value": "example"}
    assert eu.perform("update", sid, "fresh", "") == {"updated": True}
    assert eu.perform("create", "create", "test", "Test") == {"id": sid}
    for old, username, new in [("keep me", "bob", "username: bob\nkeep me"), ("keep me\nUsername:  al \r\nand me", "bob", "keep me\nusername: bob\nand me"),
                               ("username: al\nkeep me", "", "keep me"), ("", r"dom\1", "username: dom\\1\n"), ("no username: here", "", "no username: here")]:
        secret["note"], note = old, new
        assert eu.perform("update", sid, None, "", username) == {"updated": True}
    assert values == ["fresh"] + ["example"] * 5  # setting only the username sends the value back as it was
    note = "username: al"
    secret["note"] = note
    assert eu.perform("read", sid, "", "") == {"value": "example", "username": "al"}
    note = secret["note"] = "keep me"
    rev, raw, _ = eu.review(sid)
    assert raw == "Test"
    assert eu.review(sid, "stale", {"value": "ignored"}) is None
    note = "username: svc\nkeep me"
    assert eu.review(sid, rev, {"username": "svc", "value": "replacement"})
    assert values[-1] == "replacement"
    note = "keep me"
    eu.rename({sid: ("Test", "Group/Test")})
    with pytest.raises(bitwarden.Unavailable):
        eu.rename({sid: ("Stale", "Group/Test")})
    assert eu.delete([sid]) == [sid]
    refuse = True
    assert eu.delete([sid]) == []
    with pytest.raises(bitwarden.Unavailable):
        eu.delete([str(uuid4())])  # not in this project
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


def test_agent_adds_to_folders(setup):
    a, k, _ = setup
    other = a.keys.create("other")["id"]
    rows = lambda: {r["name"]: r for r in a.catalog()}  # noqa: E731
    create = lambda name, folder="", kid=k: a.call(kid, "create", "create", value="dummy", name=name, folder=folder)  # noqa: E731
    # one approved secret in a new folder: made with the secret, with the access the owner picked
    assert a.call(k, "request_create", "create", folder="Media") == {"pending": True}
    assert a.catalog()[0]["requests"] == {k: {"folder": "Media"}} and "Media" not in rows()
    a.set_access("create", k, "once", 0, "Media", "read")
    assert a.call(k, "request_create", "create", folder="media")["granted"]
    with pytest.raises(bitwarden.Refused):
        create("elsewhere", "Other")  # the approval names the folder; a refusal doesn't spend it
    assert create("one")["folder"] == "Media"  # no folder given: where the owner approved it
    assert a.folders(k) == [{"folder": "Media", "mode": "read", "until": None, "expires_in_minutes": None}] and not a.folders(other)
    # standing permission: new folders are its own, others' folders need the owner
    a.set_access("create", other, "write", 0)
    assert create("two", "Other", other)["folder"] == "Other" and a.folders(other)[0]["mode"] == "write"
    with pytest.raises(bitwarden.Refused):
        create("three", "MEDIA", other)
    # approval to add to an existing folder gives no access to what's in it
    assert a.call(other, "request_create", "create", folder="Media") == {"pending": True}
    a.set_access("create", other, "once", 0, "Media", "write")
    new = create("three", "MEDIA", other)
    assert new["folder"] == "Media" and [f["folder"] for f in a.folders(other)] == ["Other"]
    with pytest.raises(PermissionError):
        a.call(other, "read", new["id"])
    # the owner can approve the secret and keep the folder closed; a failed create leaves no folder behind
    a.set_access("create", k, "once", 0, "Closed", "none")
    a.provider.perform, perform = (lambda *_: 1 / 0), a.provider.perform
    with pytest.raises(bitwarden.Unavailable):
        create("four")
    assert "Closed" not in rows()
    a.provider.perform = perform
    a.set_access("create", k, "once", 0, "Closed", "none")
    create("four")
    assert "Closed" in rows() and "Closed" not in str(a.folders(k))
    for bad in ("x" * 81, "a\nb"):
        with pytest.raises(bitwarden.Refused):
            a.call(k, "request_create", "create", folder=bad)


def test_owner_creates_secrets(setup):
    a, k, _ = setup
    fid = a.folder("new", name="Media", revision=a.revision(a._state()))
    a.set_access(fid, k, "read", 0)
    sent = []
    first, second = str(uuid4()), str(uuid4())
    a.provider.perform = lambda *args: sent.append(args) or {"id": [first, second][len(sent) - 1]}
    assert a.create(" one ", "two\nlines\n", fid) == first and sent == [("create", "", "two\nlines\n", "one", "")]
    a.provider.catalog = lambda: {first: "one", second: "two"}
    assert [r["name"] for r in a.catalog(k)] == ["one"]  # the folder's agents can use it
    a.create("two", "dummy")
    assert [r["name"] for r in a.catalog(k)] == ["one"] and second not in a._state()  # outside folders: nobody
    for bad in (("", "x"), ("x" * 129, "x"), ("x", ""), ("x", "y" * 16385), ("x", "y", "folder:gone"), ("x", "y", "create")):
        with pytest.raises(ValueError):
            a.create(*bad)
    assert len(sent) == 2
    a.provider.perform = lambda *_: 1 / 0
    before = a._state()
    with pytest.raises(bitwarden.Unavailable):
        a.create("three", "dummy", fid)
    assert a._state() == before


def test_owner_deletes_secrets(setup):
    a, k, sid = setup
    kept = str(uuid4())
    a.set_access(sid, k, "read", 0)
    state = a._state() | {kept: {"visible": True}}
    a.path.write_text(json.dumps(state))
    a.provider.delete = lambda ids: [i for i in ids if i != kept]  # Bitwarden refuses one of them
    assert a.delete([sid, kept]) == [sid]
    assert a._state() == {kept: {"visible": True}}  # restored in Bitwarden later: back with no agents
    a.provider.delete = lambda ids: 1 / 0
    with pytest.raises(bitwarden.Unavailable):
        a.delete([kept])
    assert kept in a._state()


def test_requestable_folder_and_everything(setup):
    a, k, sid = setup
    fid = a.folder("new", name="Media", revision=a.catalog()[0]["revision"])
    a.folder("move", fid=fid, ids=[sid], revision=a.catalog()[0]["revision"])
    ask = lambda s=sid: a.call(k, "request", s, mode="read")  # noqa: E731
    a.call(k, "request_create", "create")
    for where in (fid, "all"):
        with pytest.raises(PermissionError):
            ask()
        a.set_access(where, "", "show", 0)
        assert [r["mode"] for r in a.catalog(k)] == ["request"] and "folder" not in a.catalog(k)[0]
        with pytest.raises(PermissionError):
            a.call(k, "read", sid)  # the name, not the value
        with pytest.raises(PermissionError):
            ask(str(uuid4()))  # not a secret: leaves nothing in the Inbox
        ask()
        assert a.pending() == 2
        a.set_access(where, "", "hide", 0)
        assert a.pending() == 1 and not a.catalog(k)  # the request to add a secret stays
    a.set_access("all", "", "show", 0)
    a.set_access(sid, "", "show", 0)
    ask()
    assert "visible" not in a._state()[sid]  # it already was, through "all": nothing to store
    a.set_access(sid, "", "hide", 0)
    assert a.pending() == 1 and not a.catalog(k)  # an exception
    a.set_access(sid, "", "show", 0)
    a.set_access(fid, "", "hide", 0)
    assert not a.catalog(k)  # the folder is closer than "all"
    a.set_access(sid, "", "show", 0)
    assert a.catalog(k)  # and the secret closer than the folder
    with pytest.raises(ValueError):
        a.set_access("all", k, "read", 0)


def test_pending_counts_without_calling_bitwarden(setup, monkeypatch):
    a, k, sid = setup
    a.set_access(sid, "", "show", 0)
    a.call(k, "request", sid, mode="read")
    a.call(k, "request_create", "create")
    names = a.provider.catalog
    monkeypatch.setattr(a.provider, "catalog", lambda: pytest.fail("the count is polled: it must stay local"))
    assert a.pending() == 2
    monkeypatch.setattr(a.provider, "catalog", dict)  # the secret was deleted in Bitwarden
    a.catalog(k)
    assert a.pending() == 2  # an agent's call never clears requests
    a.catalog()
    assert a.pending() == 1 and a.catalog()[0]["requests"] == {k: "create"}
    monkeypatch.setattr(a.provider, "catalog", names)
    a.keys.revoke(k)
    assert a.pending() == 0


def test_folder_grants_and_overrides(setup, monkeypatch):
    access, kid, sid = setup
    def change(action, **kw):
        return access.folder(action, revision=access.catalog()[0]["revision"], **kw)
    folder = change("new", name="Services")
    stale = access.catalog()[0]["revision"]
    access.set_access(folder, kid, "write", 0)
    assert not access.catalog(kid)
    with pytest.raises(ValueError, match="changed"):
        access.folder("move", folder, ids=[sid], revision=stale)
    change("move", fid=folder, ids=[sid])
    assert access.catalog(kid)[0]["mode"] == "write"
    access.call(kid, "update", sid, value="new")
    access.set_access(sid, kid, "read", 1)
    with pytest.raises(PermissionError):
        access.call(kid, "update", sid, value="denied")
    now = bitwarden.time.time()
    monkeypatch.setattr(bitwarden.time, "time", lambda: now + 62)
    assert access.catalog(kid)[0]["mode"] == "write"
    access.set_access(sid, kid, "deny", 0)
    assert not access.catalog(kid)
    with pytest.raises(PermissionError):
        access.call(kid, "read", sid)
    access.set_access(sid, kid, "inherit", 0)
    change("rename", fid=folder, name="Production")
    assert access.call(kid, "read", sid)["value"] == "new"
    access.set_access(folder, kid, "deny", 0)
    assert not access.catalog(kid)
    access.set_access(folder, kid, "read", 0)
    change("move", ids=[sid])
    assert not access.catalog(kid)
    change("move", fid=folder, ids=[sid])
    change("delete", fid=folder)
    assert not access.catalog(kid)
    assert sid in access.provider.catalog()


def test_region_mismatch_rejected_before_login(tmp_path, monkeypatch):
    org, project = uuid4(), uuid4()
    path = tmp_path / "settings"
    url = f"https://vault.bitwarden.com/#/sm/{org}/projects/{project}/secrets"
    monkeypatch.setattr(bitwarden.Bitwarden, "verify", lambda settings: pytest.fail("unexpected login"))
    with pytest.raises(ValueError, match="region"):
        bitwarden.configure(path, None, url, "dummy", "eu")
    monkeypatch.setattr(bitwarden.Bitwarden, "verify", lambda settings: settings["region"])
    name, access = bitwarden.configure(path, None, url, "dummy", "us")
    assert name == "us" and access.provider.region == "us"
    _, eu = bitwarden.configure(path, None, url.replace(".com/", ".eu/"), "dummy")
    assert eu.path != access.path and eu.provider.scope == f"{org}-{project}"


class NamedSecrets:
    def __init__(self):
        self.names = {str(uuid4()): n for n in ("Token", "Old/Token", "a/b", "Loose")}
        self.fail = False

    def catalog(self):
        return self.names.copy()

    def rename(self, changes):
        for sid, (old, new) in changes.items():
            assert self.names[sid] == old
            self.names[sid] = new
            if self.fail:
                raise RuntimeError("provider error with sensitive details")

    def perform(self, action, sid, value, name, username=None):
        assert action == "create"
        sid = str(uuid4())
        self.names[sid] = name
        return {"id": sid}


def test_prefix_migration_and_recovery(setup, tmp_path):
    a, kid, _ = setup
    a.provider = p = NamedSecrets()
    original = p.catalog()
    one, two, loose, plain = original

    def change(action, **kw):
        return a.folder(action, revision=a.catalog()[0]["revision"], **kw)

    def sync(action, **kw):
        return a.naming(action, a.catalog()[0]["revision"], **kw)

    fid = change("new", name="Old")
    change("move", fid=fid, ids=[one, two])
    a.set_access(fid, kid, "read", 0)
    a.set_access(two, kid, "block", 0)
    grants = a._state()
    assert p.names == original and sync("enable", preview=True) == 3 and a._state() == grants
    assert sync("enable") == 3 and sync("enable") == 0
    assert list(p.names.values()) == ["Old/Token", "Old/Old/Token", "/a/b", "Loose"]
    assert a._state() == {**grants, "naming": {"enabled": True}}
    assert [r["name"] for r in a.catalog(kid)] == ["Token"]
    assert [r["name"] for r in a.catalog() if r["id"] in original] == list(original.values())
    change("rename", fid=fid, name="100%/Media")
    assert p.names[one] == "100%25%2FMedia/Token"
    change("move", ids=[two])
    assert p.names[two] == "/Old/Token"
    owner = a.create("new", "dummy", fid)
    a.set_access("create", kid, "once", 0, "100%/Media")
    agent = a.call(kid, "create", "create", name="agent", value="dummy", folder="100%/media")["id"]
    assert p.names[agent] == "100%25%2FMedia/agent" and p.names[owner] == "100%25%2FMedia/new"
    restored = bitwarden.Access(p, tmp_path / "fresh.json", a.keys)
    assert restored.catalog()[0]["can_restore"]
    assert restored.naming("restore", restored.revision({})) == 3
    assert not restored.folders(kid) and not restored.catalog(kid)
    rows = {r["id"]: r for r in restored.catalog()}
    assert rows[rows[agent]["folder"]]["name"] == "100%/Media"
    assert rows[two]["name"] == "Old/Token" and rows[loose]["name"] == "a/b"
    with pytest.raises(ValueError):
        sync("restore")
    change("delete", fid=fid)
    assert p.names[agent] == "agent" and p.names[one] == "Token"
    assert sync("disable") == 2
    assert all(p.names[sid] == name for sid, name in original.items())


def test_interrupted_rename_does_not_change_access(setup):
    a, kid, _ = setup
    a.provider = p = NamedSecrets()
    ids = list(p.names)
    rev = lambda: a.catalog()[0]["revision"]
    fid = a.folder("new", name="Private", revision=rev())
    a.set_access(fid, kid, "read", 0)
    a.naming("enable", rev())
    before = p.catalog()
    p.fail = True
    with pytest.raises(bitwarden.Unavailable, match="Bitwarden unavailable"):
        a.folder("move", fid=fid, ids=ids, revision=rev())
    assert a.catalog()[0]["unfinished"] and not a.catalog(kid)
    assert "sensitive" not in a.path.read_text() and "Token" not in a.path.read_text()
    with pytest.raises(ValueError, match="Finish syncing"):
        a.folder("rename", fid=fid, name="Other", revision=rev())
    p.fail = False
    assert a.naming("enable", rev()) == 1 and p.names == before
    a.folder("move", fid=fid, ids=ids, revision=rev())
    p.fail = True
    with pytest.raises(bitwarden.Unavailable):
        a.naming("disable", rev())
    p.fail = False
    assert a.naming("disable", rev()) == len(ids) - 1
    assert [r["name"] for r in a.catalog(kid)] == ["Token", "Old/Token", "a/b", "Loose"]


def test_prefix_failed_enable_retry_and_stale_revision(setup):
    a, kid, _ = setup
    a.provider = p = NamedSecrets()
    fid = a.folder("new", name="Old", revision=a.revision({}))
    a.folder("move", fid=fid, ids=list(p.names), revision=a.revision(a._state()))
    stale = a.revision(a._state())
    p.fail = True
    with pytest.raises(bitwarden.Unavailable):
        a.naming("enable", stale)
    with pytest.raises(ValueError, match="Permissions changed"):
        a.naming("enable", stale)
    p.fail = False
    assert a.naming("enable", a.revision(a._state())) == 3
    assert list(p.names.values()) == ["Old/Token", "Old/Old/Token", "Old/a/b", "Old/Loose"]
    assert not a.catalog()[0]["unfinished"]


def test_offline_migration(tmp_path, monkeypatch, capsys):
    import sys
    from hjernefnutt import secret_names

    p = NamedSecrets()
    p.scope = "test"
    monkeypatch.setattr(secret_names, "Bitwarden", lambda path: p)
    monkeypatch.setenv("FILES_DIR", str(tmp_path))
    path = tmp_path / "bitwarden-test.json"
    sid = next(iter(p.names))
    state = {"folder:1": {"name": "Media"}, sid: {"folder": "folder:1", "grants": {"k": {"mode": "read"}}}}
    path.write_text(json.dumps(state))
    monkeypatch.setattr(sys, "argv", ["secret_names", "enable"])
    secret_names.main()
    assert json.loads(path.read_text()) == state and p.names[sid] == "Token"
    sys.argv.append("--apply")
    secret_names.main()
    assert p.names[sid] == "Media/Token" and json.loads(path.read_text())[sid] == state[sid]
    secret_names.main()
    log = capsys.readouterr().out
    assert "preview: 3 affected" in log and "applied: 0 affected" in log and "Token" not in log


def test_reference_reservations_and_visibility(setup):
    a, k, _ = setup
    first = "abc12345-ffff-4000-8000-000000000001"
    other = "abc12345-0000-4000-8000-000000000002"
    names = {first: "First"}
    a.provider.catalog = lambda: names.copy()
    ref = a.catalog()[-1]["reference"]
    assert ref == "secret:abc12345"
    with pytest.raises(bitwarden.Refused, match="unavailable"):
        a.resolve_secret(k, ref)
    a.set_access(first, "", "show", 0)
    names[first] = "Renamed"
    names[other] = "Hidden"
    assert a.resolve_secret(k, ref) == first
    assert a.catalog(k)[0]["name"] == "Renamed"
    ref2 = a.catalog()[-1]["reference"]
    assert ref2 == "secret:abc1234500"
    with pytest.raises(bitwarden.Refused, match="unavailable"):
        a.resolve_secret(k, ref2)
    assert ref2 not in str(a.catalog(k))
    fid = a.folder("new", name="Testing", revision=a.catalog()[0]["revision"])
    a.folder("move", fid=fid, ids=[first], revision=a.catalog()[0]["revision"])
    assert a.resolve_secret(k, ref) == first
    del names[first]
    a = bitwarden.Access(a.provider, a.path, a.keys)
    a.set_access(other, k, "read", 0)
    assert a.resolve_secret(k, ref2) == other
    with pytest.raises(bitwarden.Refused):
        a.resolve_secret(k, ref)  # never reuse a deleted reference
    for invalid in ("secret:abc1", ref2 + "00", "secret:abc12345!", "create", "folder:" + first):
        with pytest.raises(ValueError):
            a.resolve_secret(k, invalid)
    registry = a.path.with_name("bitwarden-references.json")
    assert registry.stat().st_mode & 0o777 == 0o600
    assert "Hidden" not in registry.read_text()
    registry.write_text(json.dumps({first: ref, other: ref}))
    with pytest.raises(bitwarden.Unavailable):
        a.catalog()


def test_purpose_and_note_visibility(setup, tmp_path):
    a, k, _ = setup
    sid = a.provider.sid = "abc12345-ffff-4000-8000-000000000001"
    a.set_purpose(sid, "Deploy staging")
    assert not a.catalog(k)
    v = Vault("s", tmp_path / "v", Client("http://unused"), tmp_path / "files")
    v.index_text = lambda *a, **k: None
    m = mcp_server.build(v, require_key=True, secrets_access=a)
    state = SimpleNamespace(key="writer", kid=k, readonly=False, review=False)
    ctx = SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(state=state, headers={})))
    def find():
        return str(asyncio.run(m.call_tool("list_secrets", {"query": "staging"}, ctx)))
    assert sid not in find()
    def append(text):
        asyncio.run(m.call_tool("append_note", {"path": "n.md", "text": text}, ctx))
    with pytest.raises(mcp_server.ToolError):
        append("Use secret:abc12345.")
    a.set_access(sid, "", "show", 0)
    assert sid in find() and a.catalog(k)[0]["purpose"] == "Deploy staging"
    append("Use secret:abc12345.")
    for line in ("secret:abc12345 password=Sample123", "secret:abc12345more", "secret:abc12346"):
        with pytest.raises(mcp_server.ToolError, match="credential"):
            append(line)
    a.set_access(sid, k, "read", 0)
    with pytest.raises(PermissionError):
        a.set_purpose(sid, "Other", kid=k)
    for text in ("a\nb", "a" * 257):
        with pytest.raises(bitwarden.Refused):
            a.set_purpose(sid, text)
    a.set_access(sid, k, "deny", 0)
    fid = a.folder("new", name="Test", revision=a.catalog()[0]["revision"])
    a.folder("move", fid=fid, ids=[sid], revision=a.catalog()[0]["revision"])
    a.set_access(fid, k, "write", 0)
    a.set_purpose(sid, "Other", kid=k)
    assert a.catalog(k)[0]["purpose"] == "Other"
    a.set_access(sid, k, "block", 0)
    with pytest.raises(PermissionError):
        a.set_purpose(sid, "", kid=k)


def test_readonly_proposal(setup, tmp_path, monkeypatch):
    a, k, sid = setup
    a.keys.set_access(k, readonly=True)
    a.set_access(sid, "", "show", 0)
    log = tmp_path / "audit.jsonl"
    m = mcp_server.build(Vault("s", tmp_path / "v", Client("http://unused"), tmp_path / "files"),
                         require_key=True, secrets_access=a, audit=log)
    state = SimpleNamespace(key="reader", kid=k, readonly=True, review=False)
    ctx = SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(state=state, headers={})))
    ref = a.catalog(k)[0]["reference"]
    def suggest():
        return asyncio.run(m.call_tool("propose_secret_change", dict(secret_id=ref, purpose="Staging", name="New",
                           value="dummy-suggestion", username="proposed-login", reason="Service moved"), ctx))
    with pytest.raises(mcp_server.ToolError):
        suggest()
    a.set_access(sid, k, "read", 0)
    result = str(suggest())
    assert "pending" in result and a.pending() == 1
    assert a.provider.value == "fake-value-123"
    with pytest.raises(mcp_server.ToolError, match="already"):
        suggest()
    pid = a.catalog()[-1]["changes"][0]["id"]
    assert not a.catalog(k)[0].get("changes")
    for text in ("dummy-suggestion", "proposed-login", "Service moved"):
        assert text not in result + log.read_text() + str(a.catalog()) + a.path.read_text()
    assert a.review_change(pid, "review")["fields"]["username"] == "proposed-login"
    a.review_change(pid, "approve", {"purpose": "Edited"})
    assert a.catalog(k)[0]["purpose"] == "Edited" and a.catalog(k)[0]["mode"] == "read"
    assert (a.provider.name, a.provider.value, a.provider.user) == ("New", "dummy-suggestion", "proposed-login")
    with pytest.raises(bitwarden.Refused):
        a.review_change(pid, "approve", {})
    suggest()
    pid = next(iter(a.proposals))
    a.provider.value = "external-edit"
    with pytest.raises(bitwarden.Refused, match="changed"):
        a.review_change(pid, "approve", {})
    a.review_change(pid, "reject")
    assert a.provider.value == "external-edit" and not a.pending()
    suggest()
    a.set_access(sid, k, "deny", 0)
    assert not a.pending()
    a.set_access(sid, k, "read", 0)
    suggest()
    now = bitwarden.time.time()
    monkeypatch.setattr(bitwarden.time, "time", lambda: now + 3601)
    assert not a.pending()


def test_proposal_uses_folder_grant_and_preserves_prefix(setup):
    a, kid, sid = setup
    fid = a.folder("new", name="Ops", revision=a.revision({}))
    a.folder("move", fid=fid, ids=[sid], revision=a.revision(a._state()))
    a.set_access(fid, kid, "read", 0)
    bitwarden._write_private(a.path, {**a._state(), "naming": {"enabled": True}})
    a.provider.name = "Ops/Old"
    a.propose_change(kid, sid, {"name": "New"}, "")
    pid = next(iter(a.proposals))
    assert a.review_change(pid, "review")["name"] == "Old"
    a.review_change(pid, "approve")
    assert a.provider.name == "Ops/New" and a.provider.value == "fake-value-123"
    a.propose_change(kid, sid, {"username": "svc"}, "")
    a.set_access(sid, kid, "block", 0)
    assert not a.proposals


def test_folder_grants_and_moves_resolve_matching_requests(setup):
    a, k, sid = setup
    a.set_access(sid, "", "show", 0)
    fid = a.folder("new", name="Test", revision=a.catalog()[0]["revision"])
    a.call(k, "request", sid, mode="read")
    initial = a.pending_status()
    a.call(k, "request", sid, mode="write")
    changed = a.pending_status()
    assert initial["count"] == changed["count"] == 1 and initial["revision"] != changed["revision"]
    a.set_access(fid, k, "read", 0)
    a.folder("move", fid=fid, ids=[sid], revision=a.catalog()[0]["revision"])
    assert a.waiting(k, sid)
    a.set_access(fid, k, "write", 0)
    assert not a.waiting(k, sid) and a.pending() == 0
    a.folder("move", ids=[sid], revision=a.catalog()[0]["revision"])
    a.call(k, "request", sid, mode="read")
    a.folder("move", fid=fid, ids=[sid], revision=a.catalog()[0]["revision"])
    assert not a.pending()
    a.set_access(sid, k, "block", 0)
    a.call(k, "request", sid, mode="read")
    a.set_access(fid, k, "write", 0)
    assert a.waiting(k, sid)


def test_change_keeps_absolute_expiry_or_refuses_stale_grant(setup, monkeypatch):
    a, k, sid = setup
    now = 1000
    monkeypatch.setattr(bitwarden.time, "time", lambda: now)
    a.set_access(sid, k, "read", 1)
    original = {"source": sid, "mode": "read", "until": 1060}
    now += 40
    a.set_access(sid, k, "write", 0, keep_expiry=original)
    assert a.catalog(k)[0]["until"] == 1060
    with pytest.raises(bitwarden.Refused):
        a.set_access(sid, k, "write", 0, keep_expiry=original)
    now += 21
    with pytest.raises(bitwarden.Refused):
        a.set_access(sid, k, "read", 0, keep_expiry={**original, "mode": "write"})


def test_catalog_clears_old_requests_and_revision_tracks_replaced_proposals(setup):
    a, k, sid = setup
    a.set_access(sid, k, "read", 0)
    state = a._state()
    state[sid]["requests"] = {k: "read"}
    bitwarden._write_private(a.path, state)
    assert a.pending() == 1
    a.catalog()
    assert not a.pending()
    a.propose_change(k, sid, {"purpose": "Test"}, "")
    first = a.pending_status()
    a.review_change(next(iter(a.proposals)), "reject")
    a.propose_change(k, sid, {"purpose": "Test"}, "")
    second = a.pending_status()
    assert first["count"] == second["count"] == 1 and first["revision"] != second["revision"]


def test_owner_edit_keeps_reference_exceptions_and_resolves_requests(setup):
    a, k, sid = setup
    a.set_access("all", "", "show", 0)
    fid = a.folder("new", name="Ops/EU", revision=a.revision(a._state()))
    a.set_access(fid, k, "read", 0)
    blocked = a.keys.create("blocked")["id"]
    a.set_access(fid, blocked, "read", 0)
    a.set_access(sid, blocked, "block", 0)
    a.call(k, "request", sid, mode="read")
    a.naming("enable", a.revision(a._state()))
    ref = a.catalog()[-1]["reference"]
    old = a.edit(sid)
    a.edit(sid, old["revision"], dict(folder=fid, name="Deploy/API", value="new-example", username="svc", purpose="Staging"))
    assert a.provider.name == "Ops%2FEU/Deploy/API"
    assert a.edit(sid)["name"] == "Deploy/API" and not a.pending()
    assert a.resolve_secret(k, ref) == sid
    assert a.call(k, "read", sid)["value"] == "new-example"
    with pytest.raises(PermissionError):
        a.call(blocked, "read", sid)
    a.edit(sid, a.edit(sid)["revision"], dict(folder="", username="", purpose=""))
    assert a.provider.name == "/Deploy/API" and a.provider.user == ""
    assert "purpose" not in a._state()[sid] and a.catalog()[-1]["reference"] == ref
    assert "new-example" not in a.path.read_text()


def test_owner_edit_rechecks_folder_and_key_permissions(setup):
    a, k, sid = setup
    fid = a.folder("new", name="Prod", revision=a.revision({}))
    a.set_access(fid, k, "write", 0)
    a.keys.set_access(k, readonly=True)
    keys = a.key_revision(a.keys.list())
    old = a.edit(sid)
    a.keys.set_access(k, readonly=False)
    with pytest.raises(bitwarden.EditConflict):
        a.edit(sid, key_revision=keys)
    with pytest.raises(bitwarden.EditConflict):
        a.edit(sid, old["revision"], dict(folder=fid, value="unapplied"))
    current = a.edit(sid)
    a.set_access(fid, k, "deny", 0)
    with pytest.raises(bitwarden.EditConflict):
        a.edit(sid, current["revision"], dict(folder=fid, name="unapplied"))
    assert a.provider.value == "fake-value-123" and a.provider.name == "Testing"


@pytest.mark.parametrize("failure", ["lost-reply", "disk-full"])
def test_interrupted_owner_edit_pauses_until_folder_confirmed(setup, failure, monkeypatch):
    a, k, sid = setup
    other = a.keys.create("destination")["id"]
    src = a.folder("new", name="Old", revision=a.revision({}))
    dest = a.folder("new", name="Dest", revision=a.revision(a._state()))
    a.set_access(src, k, "read", 0)
    a.set_access(dest, other, "read", 0)
    a.set_access("all", "", "show", 0)
    a.folder("move", fid=src, ids=[sid], revision=a.revision(a._state()))
    bitwarden._write_private(a.path, {**a._state(), "naming": {"enabled": True}})
    a.provider.name = "Old/Testing"
    old = a.edit(sid)
    review, write = a.provider.review, bitwarden._write_private

    def lost_reply(sid, expected=None, changes=None):
        result = review(sid, expected, changes)
        if changes:
            raise TimeoutError
        return result

    def full(path, data):
        if data[sid].get("folder") == dest:
            raise OSError("full")
        write(path, data)

    with monkeypatch.context() as patch:
        if failure == "lost-reply":
            patch.setattr(a.provider, "review", lost_reply)
        else:
            patch.setattr(bitwarden, "_write_private", full)
        with pytest.raises(bitwarden.EditConflict, match="paused"):
            a.edit(sid, old["revision"], dict(name="Deploy", value="new-example", folder=dest))
    assert a.provider.name == "Dest/Deploy" and a.provider.value == "new-example"
    assert "new-example" not in a.path.read_text()
    a = bitwarden.Access(a.provider, a.path, a.keys)  # restart
    for kid in (k, other):
        assert not a.catalog(kid)
        with pytest.raises(PermissionError):
            a.call(kid, "read", sid)
        with pytest.raises(PermissionError):
            a.call(kid, "request", sid, mode="read")
    assert a.catalog()[-1]["edit_pending"] is True
    with pytest.raises(ValueError, match="interrupted"):
        a.folder("move", fid=dest, ids=[sid], revision=a.revision(a._state()))
    with pytest.raises(ValueError, match="interrupted"):
        a.naming("disable", a.revision(a._state()))
    a.set_access(sid, "", "hide", 0)
    current = a.edit(sid)
    assert current["name"] == "Deploy" and current["pending_folder"] == dest
    with pytest.raises(bitwarden.Refused):
        a.edit(sid, current["revision"], {})
    a.edit(sid, current["revision"], {"folder": dest})
    assert not a.catalog(k)
    assert a.call(other, "read", sid)["value"] == "new-example"
    assert "edit_pending" not in a._state()[sid] and a.provider.name == "Dest/Deploy"
