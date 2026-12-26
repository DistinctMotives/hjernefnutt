"""MCP writes that look like credentials are refused before they reach git (#14). All tokens here are made up."""
import asyncio
from types import SimpleNamespace

import pytest
from meilisearch import Client

from hjernefnutt import mcp_server
from hjernefnutt.vault import Vault

GHP = "ghp_" + "a1B2c3D4e5" * 4  # fake, right shape


def setup(tmp_path, patterns=(), propose=None):
    v = Vault("x", tmp_path / "v", Client("http://unused"), tmp_path / "f")
    v.index_text = lambda *a, **k: None
    mcp = mcp_server.build(v, patterns=patterns, propose=propose)
    return v, lambda name, args: asyncio.run(mcp.call_tool(name, args))


def test_append_with_token_is_refused_and_file_unchanged(tmp_path):
    v, call = setup(tmp_path)
    call("write_note", {"path": "n.md", "content": "# N\nhello\n"})
    with pytest.raises(Exception, match=r"line 2 of your text looks like a credential \(GitHub token\)") as e:
        call("append_note", {"path": "n.md", "text": f"log\nkey is {GHP}"})
    assert GHP not in str(e.value)  # never echoed
    assert v.read("n.md") == "# N\nhello\n"
    with pytest.raises(Exception, match="credential"):  # channel posts too
        call("append_note", {"path": "channels/ops.md", "text": GHP})


@pytest.mark.parametrize("text", [
    "sk-" + "AbCd" * 6,
    '{"password": "Sample7"}',
    "'passwd': 'Sample7'",
    "pwd=Sample7",
    "'api_key': 'Example123'",
])
def test_letter_only_tokens_and_quoted_keys_are_refused(tmp_path, text):
    v, call = setup(tmp_path)
    with pytest.raises(Exception, match="looks like a credential"):
        call("write_note", {"path": "n.md", "content": text})
    assert not v.safe_path("n.md").exists()


@pytest.mark.parametrize("review", [False, True])
def test_heading_checked_before_write_or_proposal(tmp_path, monkeypatch, review):
    monkeypatch.setattr(mcp_server, "_who", lambda ctx, require_key=False: ("scout", review))
    proposals = []
    v, call = setup(tmp_path, propose=lambda *args: proposals.append(args) or "p1")
    with pytest.raises(Exception, match="the heading looks like a credential") as e:
        call("append_note", {"path": "n.md", "heading": f"## {GHP}", "text": "update"})
    assert GHP not in str(e.value)
    assert not proposals and not v.safe_path("n.md").exists()


def test_other_write_tools_and_review_mode(tmp_path, monkeypatch):
    v, call = setup(tmp_path)
    call("write_note", {"path": "n.md", "content": "a\n"})
    rev = v.revision(v.read("n.md"))
    for tool, args in [("write_note", {"path": "n.md", "content": "a\n-----BEGIN OPENSSH PRIVATE KEY-----\n", "base_revision": rev}),
                       ("edit_note", {"path": "n.md", "old": "a", "new": "AKIAABCDEFGHIJKLMNOP"}),
                       ("update_properties", {"path": "n.md", "set": {"api_key": "sk-ant-abc123def456ghi789jkl"}})]:
        with pytest.raises(Exception, match="credential"):
            call(tool, args)
    assert v.read("n.md") == "a\n"
    # a review-mode key gets the same refusal instead of a proposal
    ctx = SimpleNamespace(request_context=SimpleNamespace(request=SimpleNamespace(
        state=SimpleNamespace(key="k", readonly=False, review=True))))
    real = mcp_server._who
    monkeypatch.setattr(mcp_server, "_who", lambda c, require_key=False: real(ctx, require_key))
    proposals = []
    v, call = setup(tmp_path / "r", propose=lambda *a: proposals.append(a) or "p1")
    with pytest.raises(Exception, match="credential"):
        call("append_note", {"path": "n.md", "text": "Authorization: Bearer abcdef0123456789abcdef0123"})
    assert "proposal" in str(call("append_note", {"path": "n.md", "text": "fine"}))
    assert len(proposals) == 1


def test_existing_secret_does_not_block_later_edits(tmp_path):
    v, call = setup(tmp_path)
    v.write("n.md", f"old {GHP}\nstatus: draft\n", "owner (web UI)")  # the owner's writes aren't scanned
    call("edit_note", {"path": "n.md", "old": "draft", "new": "done"})
    rev = v.revision(v.read("n.md"))
    call("write_note", {"path": "n.md", "content": f"old {GHP}\nstatus: done\nmore\n", "base_revision": rev})


@pytest.mark.parametrize("text", [
    "# Normal note\nWe moved the router to 10.0.0.1 and updated [[net]].",
    "password: see .env in ~/x",
    '{"password": "<redacted>", "api_key": "${API_KEY}"}',
    '{"token": "Sample7"}',
    "token=<redacted>",
    "secret: ${API_SECRET}",
    "The OpenAI keys use the sk- prefix; GitHub uses ghp_ and hf_ is Hugging Face.",
    "tokenizer: Qwen2Tokenizer\nmax_tokens=4096",
    "Send `Authorization: Bearer <token>` with the key from Settings.",
    "pwd: /home/user1/project",
    "scikit-learn is imported as sklearn; sk-learn-compatible estimators",
])
def test_negatives_pass(tmp_path, text):
    v, call = setup(tmp_path)
    call("append_note", {"path": "n.md", "text": text})
    assert text in v.read("n.md")


def test_extra_patterns_file(tmp_path):
    f = tmp_path / "secret-patterns.txt"
    f.write_text("# internal project codenames\n\nzebracorn-\\d+\n")
    v, call = setup(tmp_path, patterns=mcp_server.load_patterns(f))
    with pytest.raises(Exception, match=r"secret-patterns.txt line 3"):
        call("append_note", {"path": "n.md", "text": "see zebracorn-42"})
    call("append_note", {"path": "n.md", "text": "zebracorn alone is fine"})
    assert mcp_server.load_patterns(tmp_path / "missing.txt") == []
