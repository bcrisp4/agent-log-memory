"""MCP server that gives an agent the log tools over stdio.

Every tool call first syncs new transcript lines within a short budget, then
answers from the database. The server instructions tell the agent when to use
the log.
"""

from __future__ import annotations

import json
from functools import partial
from typing import TYPE_CHECKING, Any

import anyio.to_thread
from mcp import types
from mcp.server.lowlevel.server import Server

from log_memory import tools
from log_memory.ingest import SyncResult, sync

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence
    from pathlib import Path

    from mcp.server.context import ServerRequestContext

    from log_memory.clients import Client

NAME = "log-memory"
# A tool call must answer quickly. During the first backfill this sync stops
# early; the background sync at server start finishes the work.
TOOL_SYNC_BUDGET_S = 3.0

INSTRUCTIONS = """# Memory of past sessions

Every agent session on this machine (Claude Code and Codex, in every project, \
subagents included) is kept verbatim in a SQLite event log. Nothing in it is \
summarised. The current session is in it too. The log-memory tools (describe, \
search, read, query) read it.

- Before you answer about earlier work, decisions, preferences, commands, files \
or anything the user says was done or discussed before, search the log. Do not \
guess from this conversation alone.
- Start with search, or with query for counts, dates and ordering. Then use read \
around the hits to see the context.
- Later events can supersede earlier ones. Compare timestamps, and look for the \
latest statement.
- When an answer depends on the log, name the date and session it came from."""


def _str(description: str) -> dict[str, Any]:
    return {"type": "string", "description": description}


def _int(description: str, minimum: int, maximum: int) -> dict[str, Any]:
    return {
        "type": "integer",
        "description": description,
        "minimum": minimum,
        "maximum": maximum,
    }


def _schema(properties: dict[str, Any], required: Sequence[str] = ()) -> dict[str, Any]:
    schema: dict[str, Any] = {
        "type": "object",
        "properties": properties,
        "additionalProperties": False,
    }
    if required:
        schema["required"] = list(required)
    return schema


# Every tool only reads the local log, so clients can run them without asking.
_READ_ONLY = types.ToolAnnotations(
    read_only_hint=True,
    destructive_hint=False,
    idempotent_hint=True,
    open_world_hint=False,
)

TOOLS = (
    types.Tool(
        annotations=_READ_ONLY,
        name="describe",
        description=(
            "Describe the event log of past agent sessions: tables and their"
            " columns, event types with counts, the date range. Pass type to see"
            " one event type's observed fields and recent sample records before"
            " writing json_extract queries."
        ),
        input_schema=_schema(
            {
                "type": _str(
                    'An event type, such as "user" (Claude Code) or'
                    ' "response_item.message" (Codex).'
                )
            }
        ),
    ),
    types.Tool(
        annotations=_READ_ONLY,
        name="search",
        description=(
            "Full-text search (SQLite FTS5 MATCH, porter stemming) over every"
            " past Claude Code and Codex session on this machine, all projects"
            ' and subagents included. Supports "quoted phrases", AND, OR, NOT,'
            " prefix*. Quote any term with punctuation, for example"
            ' "loki-retention". Returns ranked hits (lower score is better) with'
            " event id, client, session, project, timestamp and a snippet with"
            " [matches] marked. Use read with a hit's event id to see the"
            " surrounding turns."
        ),
        input_schema=_schema(
            {
                "query": _str("The FTS5 MATCH expression."),
                "client": _str('Only this agent client: "claude-code" or "codex".'),
                "project": _str("Only events whose project folder contains this text."),
                "session_id": _str("Only this session."),
                "type": _str('Only this event type, such as "user" or "assistant".'),
                "role": _str('Only this message role: "user" or "assistant".'),
                "since": _str(
                    "Only events at or after this ISO-8601 time, for example"
                    " 2026-11-01."
                ),
                "until": _str("Only events at or before this ISO-8601 time."),
                "limit": _int("Most hits to return.", 1, tools.MAX_SEARCH_RESULTS),
            },
            required=["query"],
        ),
    ),
    types.Tool(
        annotations=_READ_ONLY,
        name="read",
        description=(
            "Read the turns around one event, verbatim, in order, from the same"
            " transcript file. Use it after search or query to see the context of"
            " a hit."
        ),
        input_schema=_schema(
            {
                "event_id": _int(
                    "The event id from a search hit or an events.id value.",
                    1,
                    2**53 - 1,
                ),
                "before": _int(
                    "Events to show before it (default 5).", 0, tools.MAX_READ_EVENTS
                ),
                "after": _int(
                    "Events to show after it (default 10).", 0, tools.MAX_READ_EVENTS
                ),
            },
            required=["event_id"],
        ),
    ),
    types.Tool(
        annotations=_READ_ONLY,
        name="query",
        description=(
            "Run one read-only SQLite SELECT or WITH statement over the event log."
            " Tables: events(id, source_id, seq, client, session_id, agent_id,"
            " project, ts, type, role, tool, is_sidechain, uuid, parent_uuid, text,"
            " text_truncated, record), events_fts (FTS5 over events.text, rowid ="
            " events.id), sessions view (session_id, client, project, title,"
            " first_ts, last_ts, events, subagents), sources (one row per"
            " transcript file). client is claude-code or codex. record is the"
            " verbatim JSON line: use json_extract(record, '$.message.content')"
            " for Claude Code and json_extract(record, '$.payload') for Codex. ts"
            " is ISO-8601 UTC text. Use single quotes for strings. Max 200 rows;"
            " 10 s time limit."
        ),
        input_schema=_schema(
            {
                "sql": _str("One SELECT or WITH statement."),
                "max_rows": _int(
                    "Most rows to return (default 200).", 1, tools.MAX_QUERY_ROWS
                ),
            },
            required=["sql"],
        ),
    ),
)

# Tool input field names, as the agent sees them, mapped to Python arguments.
_HANDLERS: dict[str, tuple[Callable[..., dict[str, Any]], dict[str, str]]] = {
    "describe": (tools.describe, {"type": "kind"}),
    "search": (
        tools.search,
        {
            "query": "query",
            "client": "client",
            "project": "project",
            "session_id": "session_id",
            "type": "kind",
            "role": "role",
            "since": "since",
            "until": "until",
            "limit": "limit",
        },
    ),
    "read": (
        tools.read,
        {"event_id": "event_id", "before": "before", "after": "after"},
    ),
    "query": (tools.query, {"sql": "sql", "max_rows": "max_rows"}),
}


def call(name: str, db: Path, payload: dict[str, Any]) -> dict[str, Any]:
    """Run one tool with the agent's input.

    Args:
        name: Tool name.
        db: Path of the SQLite database file.
        payload: The tool input, keyed by the field names in ``TOOLS``.

    Returns:
        The tool result.

    Raises:
        ToolError: If the tool or a field is unknown, or the tool fails.
    """
    if name not in _HANDLERS:
        raise tools.ToolError(f"unknown tool {name!r}")
    function, fields = _HANDLERS[name]
    arguments: dict[str, Any] = {}
    for key, value in payload.items():
        if key not in fields:
            raise tools.ToolError(
                f"unknown input field {key!r}; expected one of {sorted(fields)}"
            )
        if value is not None:
            arguments[fields[key]] = value
    try:
        return function(db, **arguments)
    except TypeError as exc:
        raise tools.ToolError(f"invalid input: {exc}") from exc


def _sync_note(synced: SyncResult) -> str:
    if not synced.complete:
        return (
            "\n(note: the log index is still catching up; the newest events may"
            " be missing)"
        )
    if synced.skipped is not None:
        return (
            "\n(note: another sync was running; events from the last few seconds"
            " may be missing)"
        )
    return ""


def _run_tool(
    db: Path, clients: Sequence[Client], name: str, payload: dict[str, Any]
) -> types.CallToolResult:
    synced = sync(db, clients, budget_s=TOOL_SYNC_BUDGET_S)
    try:
        result = call(name, db, payload)
    except tools.ToolError as exc:
        return types.CallToolResult(
            content=[types.TextContent(type="text", text=str(exc))], is_error=True
        )
    text = json.dumps(result, ensure_ascii=False, default=str) + _sync_note(synced)
    return types.CallToolResult(content=[types.TextContent(type="text", text=text)])


def build_server(db: Path, clients: Sequence[Client], version: str) -> Server[Any]:
    """Build the MCP server for one database and set of clients.

    Args:
        db: Path of the SQLite database file.
        clients: The agent clients whose transcripts a tool call syncs first.
        version: Server version reported to the agent client.

    Returns:
        A low-level MCP server with the four log tools.
    """

    async def list_tools(
        _ctx: ServerRequestContext[Any], _params: types.PaginatedRequestParams | None
    ) -> types.ListToolsResult:
        return types.ListToolsResult(tools=list(TOOLS))

    async def call_tool(
        _ctx: ServerRequestContext[Any], params: types.CallToolRequestParams
    ) -> types.CallToolResult:
        payload = params.arguments or {}
        # SQLite work blocks, so it runs off the event loop.
        return await anyio.to_thread.run_sync(
            partial(_run_tool, db, clients, params.name, payload)
        )

    return Server(
        NAME,
        version=version,
        instructions=INSTRUCTIONS,
        on_list_tools=list_tools,
        on_call_tool=call_tool,
    )
