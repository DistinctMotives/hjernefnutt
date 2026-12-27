"""MCP list_changes validates and normalizes dates before Git can guess at them."""
import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import Mock

import pytest
from mcp.server.mcpserver.exceptions import ToolError

from hjernefnutt import mcp_server


@pytest.fixture
def changes():
    vault = Mock(root=Path("/vault"))
    vault.changes.return_value = []
    vault.history.return_value = []
    server = mcp_server.build(vault, task_reminder=lambda: False)
    return vault, lambda **args: asyncio.run(server.call_tool("list_changes", args))


@pytest.mark.parametrize("since", [
    "not-a-date", "2026-99-99", "2025-02-29", "2026-01-01T25:00", "yesterday",
    "2026-01-01X12:00", "2026-01-01T12:00+00:99",
])
def test_invalid_since_is_an_error(changes, since):
    vault, call = changes
    with pytest.raises(ToolError, match="since must be an ISO date"):
        call(since=since)
    vault.changes.assert_not_called()


@pytest.mark.parametrize("since,expected", [
    ("2024-02-29", "2024-02-29T00:00:00"),
    ("2026-01-01T12:00:00Z", "2026-01-01T12:00:00+00:00"),
    ("2026-01-01T12:00:30.500+01:00", "2026-01-01T12:00:30+01:00"),
    ("2026-01-01 12:00", "2026-01-01T12:00:00"),
])
def test_valid_since_reaches_git_at_second_precision(changes, since, expected):
    vault, call = changes
    call(since=since, actor="bot")
    vault.changes.assert_called_once_with(expected, actor="bot")


def test_default_and_path_history(changes):
    vault, call = changes
    start = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(days=1)
    call()
    cutoff = datetime.fromisoformat(vault.changes.call_args.args[0])
    assert start <= cutoff <= datetime.now(timezone.utc) - timedelta(days=1)
    call(since="ignored", path="note.md", limit=10)
    vault.history.assert_called_once_with("note.md", 10)
    vault.changes.assert_called_once()
