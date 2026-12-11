"""Tests for the MCP server, through an in-process MCP client."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest
from mcp import Client as McpClient
from mcp import types

from log_memory.server import build_server

from .conftest import codex_message, user_text

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from log_memory.clients import Client

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def call(
    db: Path, clients: tuple[Client, ...], name: str, arguments: dict[str, Any]
) -> types.CallToolResult:
    async with McpClient(build_server(db, clients, "0.0.0")) as client:
        return await client.call_tool(name, arguments)


def text(result: types.CallToolResult) -> str:
    block = result.content[0]
    assert isinstance(block, types.TextContent)
    return block.text


class TestServer:
    async def test_lists_the_four_tools_and_gives_instructions(
        self, db: Path, clients: tuple[Client, ...]
    ) -> None:
        async with McpClient(build_server(db, clients, "0.0.0")) as client:
            listed = await client.list_tools()
            instructions = client.instructions

        assert [t.name for t in listed.tools] == ["describe", "search", "read", "query"]
        assert instructions is not None
        assert "search the log" in instructions

    async def test_a_search_syncs_both_clients_before_it_answers(
        self,
        db: Path,
        clients: tuple[Client, ...],
        write_transcript: Callable[..., Path],
        write_rollout: Callable[..., Path],
    ) -> None:
        write_transcript([user_text("vault token rotation")])
        write_rollout([codex_message("user", "vault policy for ci")])

        result = await call(db, clients, "search", {"query": "vault"})

        assert not result.is_error
        hits = json.loads(text(result))["hits"]
        assert sorted(h["client"] for h in hits) == ["claude-code", "codex"]

    async def test_a_tool_error_is_an_error_result(
        self,
        db: Path,
        clients: tuple[Client, ...],
        write_transcript: Callable[..., Path],
    ) -> None:
        write_transcript([user_text("hello")])

        result = await call(db, clients, "query", {"sql": "DELETE FROM events"})

        assert result.is_error
        assert "read-only" in text(result)

    async def test_unknown_input_fields_are_rejected(
        self,
        db: Path,
        clients: tuple[Client, ...],
        write_transcript: Callable[..., Path],
    ) -> None:
        write_transcript([user_text("hello")])

        result = await call(db, clients, "read", {"event_id": 1, "bogus": 2})

        assert result.is_error
        assert "bogus" in text(result)
