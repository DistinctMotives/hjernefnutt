"""Popups for secret requests: the push is empty and signed, goes out once per new request, and dead devices are dropped."""
import base64
import json
from types import SimpleNamespace
from uuid import uuid4

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec

from hjernefnutt import push
from hjernefnutt.auth import ApiKeys
from hjernefnutt.bitwarden import Access


@pytest.fixture
def sent(monkeypatch):
    out = SimpleNamespace(calls=[], status=201)

    def post(url, **kw):
        out.calls.append((url, kw))
        return SimpleNamespace(status_code=out.status, is_success=out.status < 300)
    monkeypatch.setattr(push.httpx, "post", post)
    monkeypatch.setattr(push, "check_public", lambda url: "203.0.113.1")
    return out


def test_push_is_empty_and_signed(tmp_path, sent):
    p = push.Push(tmp_path / "push.json")
    p.add("https://push.example/device/1")
    p.add("https://push.example/device/1")
    assert p.key() == push.Push(tmp_path / "push.json").key()  # the devices are tied to it, so it must survive a restart
    assert (tmp_path / "push.json").stat().st_mode & 0o777 == 0o600
    assert p.wake("https://push.example/device/1")
    (url, kw), = sent.calls
    assert url == "https://push.example/device/1" and not {"content", "data", "json"} & kw.keys()
    token, k = kw["headers"]["Authorization"].removeprefix("vapid t=").split(", k=")
    raw = base64.urlsafe_b64decode(k + "=" * (-len(k) % 4))
    claims = jwt.decode(token, ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), raw), algorithms=["ES256"], audience="https://push.example")
    assert k == p.key() and claims["sub"].startswith("https://")
    sent.status = 410  # unsubscribed
    assert not p.wake(url) and json.loads((tmp_path / "push.json").read_text())["devices"] == []


def test_only_public_https_addresses(tmp_path):
    p = push.Push(tmp_path / "push.json")
    for bad in ("http://push.example/x", "https://127.0.0.1/x", "https://192.0.2.1/" + "x" * 2000, "file:///etc/passwd"):
        with pytest.raises(ValueError):
            p.add(bad)


def test_one_popup_per_new_request(tmp_path, monkeypatch):
    sid, calls = str(uuid4()), []
    keys = ApiKeys(tmp_path / "keys.json", "")
    kid = keys.create("scout")["id"]
    a = Access(SimpleNamespace(catalog=lambda: {sid: "NAS_API_KEY"}), tmp_path / "access.json", keys)
    monkeypatch.setattr(Access, "on_request", staticmethod(lambda: calls.append(1)))
    a.set_access(sid, "", "show", 0)
    a.call(kid, "request", sid, mode="read")
    a.call(kid, "request", sid, mode="read")  # still waiting: the same request
    assert len(calls) == 1
    t, = push.popups(a.catalog(), keys.list())
    assert t["title"] == "scout wants to read NAS_API_KEY" and t["answer"] == {"sid": sid, "kid": kid, "asked": "read", "minutes": 60, "time": "1 hour"}
    assert push.popups(a.catalog(), keys.list(), 480)[0]["answer"]["time"] == "8 hours"
    a.call(kid, "request_create", "create", folder="Media")
    a.call(kid, "request_create", "create", folder="Media")
    assert len(calls) == 2
    two = push.popups(a.catalog(), keys.list())
    assert [(x["title"], bool(x["answer"])) for x in two] == [("scout wants to add a secret in Media", False), ("scout wants to read NAS_API_KEY", True)]
    many = [{"id": str(i), "name": f"S{i}", "requests": {kid: "read"}} for i in range(5)]
    assert [x["title"] for x in push.popups(many, keys.list())] == ["5 secret requests"]
    a.set_access(sid, kid, "dismiss", 0)
    a.set_access("create", kid, "dismiss", 0)
    assert push.popups(a.catalog(), keys.list()) == []  # answered elsewhere: no popup about nothing
    assert push.popups(a.catalog(), keys.list(), test=True)[0]["title"] == "Popups are on"
    assert a.call(kid, "request", sid, mode="read")["granted"] is False and len(calls) == 2  # it hears the no first
    a.call(kid, "request", sid, mode="read")  # asked again after an answer: that is new
    assert len(calls) == 3


def test_buttons_answer_only_what_the_popup_said(tmp_path):
    sid = str(uuid4())
    keys = ApiKeys(tmp_path / "keys.json", "")
    kid = keys.create("scout")["id"]
    a = Access(SimpleNamespace(catalog=lambda: {sid: "NAS_API_KEY"}, perform=lambda *x: {"value": "v"}), tmp_path / "access.json", keys)
    a.set_access(sid, "", "show", 0)
    a.call(kid, "request", sid, mode="read")
    a.call(kid, "request", sid, mode="write")  # it wants more now, but the popup on the phone still says read
    with pytest.raises(ValueError):
        a.set_access(sid, kid, "read", 60, asked="read")
    a.set_access(sid, kid, "write", 60, asked="write")
    assert a.call(kid, "read", sid)["value"] == "v"
    with pytest.raises(ValueError):
        a.set_access(sid, kid, "write", 60, asked="write")  # pressed again, on another device
    a.set_access(sid, kid, "deny", 0)
    with pytest.raises(ValueError):
        a.set_access(sid, kid, "write", 60, asked="write")  # revoked since: an old popup must not open it again
    a.set_access(sid, kid, "read", 0)
    a.call(kid, "request", sid, mode="write")  # has permanent read: an hour of write would replace it, so no buttons
    assert push.popups(a.catalog(), keys.list())[0]["answer"] is None


def test_secret_change_popup_requires_inbox():
    rows = [{"name": "Hidden", "changes": [{"id": "proposal", "kid": "agent", "fields": ["value"]}]}]
    popup, = push.popups(rows, [{"id": "agent", "name": "Example"}])
    assert popup["answer"] is None and "Inbox" in popup["body"]
    assert "Hidden" not in str(popup) and "value" not in str(popup)
    assert push.popups(rows, []) == []
