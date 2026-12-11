"""Transcript formats of the agent clients whose sessions the log stores.

Each client has its own JSONL layout. A ``Client`` tells the indexer where the
transcripts are, which session a file holds, and how to turn one line into the
indexed columns. The stored ``record`` is always the verbatim line.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, cast

from log_memory.render import render, strings

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

CLAUDE_CODE = "claude-code"
CODEX = "codex"


@dataclass(frozen=True)
class Parsed:
    """The indexed columns of one transcript line.

    Attributes:
        type: Event type. Lines of an excluded type are not stored.
        text: Rendered searchable text. Empty for lines with nothing to search.
        session_id: Session id from the line, or None to use the file's.
        role: Message role, or None.
        tool: Comma-separated tool names the line calls, or None.
        ts: ISO-8601 timestamp, or None.
        is_sidechain: True for Claude Code sidechain lines.
        uuid: The line's own id, or None.
        parent_uuid: The id of the line it follows, or None.
    """

    type: str
    text: str
    session_id: str | None = None
    role: str | None = None
    tool: str | None = None
    ts: str | None = None
    is_sidechain: bool = False
    uuid: str | None = None
    parent_uuid: str | None = None


@dataclass(frozen=True)
class Client:
    """One agent client's transcript layout.

    Attributes:
        name: Value of the ``client`` column, such as ``codex``.
        roots: Folders to search for transcripts. Missing folders are skipped.
        pattern: Glob for transcript files under each root.
        excluded: Event types that are client bookkeeping and are not stored.
        identity: Maps a transcript path to (session id, subagent id).
        cwd: Returns the working folder a line names, or None.
        parse: Maps one decoded line to its indexed columns.
        relink_moved: If True, a new path with the file name of a known
            transcript that no longer exists is the same transcript, moved.
            Its offset carries over, so the lines are not stored twice.
    """

    name: str
    roots: tuple[Path, ...]
    pattern: str
    excluded: frozenset[str]
    identity: Callable[[Path], tuple[str, str | None]]
    cwd: Callable[[dict[str, Any]], str | None]
    parse: Callable[[dict[str, Any]], Parsed]
    relink_moved: bool = False


def _str(value: object) -> str | None:
    return value if isinstance(value, str) else None


# Claude Code ---------------------------------------------------------------

# Client bookkeeping rows: request payloads that repeat the conversation, and
# UI or billing state. They are about 40% of transcript bytes and hold nothing
# a memory question needs.
CLAUDE_EXCLUDED = frozenset(
    {
        "api-request",
        "api-request-blob",
        "api-request-route",
        "api-request-shape",
        "atis-latch",
        "cost-state",
        "data-flow-incomplete",
        "data-flow-records",
        "denial-counts",
        "file-history-delta",
        "file-history-snapshot",
    }
)


def _claude_identity(path: Path) -> tuple[str, str | None]:
    # Main transcript: <project>/<session>.jsonl
    # Subagent:        <project>/<session>/subagents/agent-<id>.jsonl
    if path.parent.name == "subagents":
        return path.parents[1].name, path.stem.removeprefix("agent-")
    return path.stem, None


def _claude_tool_names(record: dict[str, Any]) -> str | None:
    message = record.get("message")
    if not isinstance(message, dict):
        return None
    content = cast("dict[str, object]", message).get("content")
    if not isinstance(content, list):
        return None
    names = [
        str(cast("dict[str, object]", b).get("name"))
        for b in cast("list[object]", content)
        if isinstance(b, dict)
        and cast("dict[str, object]", b).get("type") == "tool_use"
    ]
    return ",".join(names) or None


def _claude_parse(record: dict[str, Any]) -> Parsed:
    message = record.get("message")
    role = (
        _str(cast("dict[str, object]", message).get("role"))
        if isinstance(message, dict)
        else None
    )
    session_id = record.get("sessionId")
    return Parsed(
        type=str(record.get("type", "")),
        text=render(record),
        session_id=str(session_id) if session_id else None,
        role=role,
        tool=_claude_tool_names(record),
        ts=_str(record.get("timestamp")),
        is_sidechain=bool(record.get("isSidechain")),
        uuid=_str(record.get("uuid")),
        parent_uuid=_str(record.get("parentUuid")),
    )


def claude_code(config_dir: Path) -> Client:
    """Return the Claude Code client.

    Args:
        config_dir: The Claude Code folder, normally ``~/.claude``.

    Returns:
        A client that reads ``<config_dir>/projects/**/*.jsonl``.
    """
    return Client(
        name=CLAUDE_CODE,
        roots=(config_dir / "projects",),
        pattern="*.jsonl",
        excluded=CLAUDE_EXCLUDED,
        identity=_claude_identity,
        cwd=lambda record: _str(record.get("cwd")),
        parse=_claude_parse,
    )


# Codex ---------------------------------------------------------------------

# Each Codex line is {"timestamp", "type", "payload"}. For response_item and
# event_msg lines the event type is "<type>.<payload.type>".
CODEX_EXCLUDED = frozenset(
    {
        # The tool definitions sent with each turn, about 27 KB each.
        "response_item.additional_tools",
        # Token counts, rate limits and the client state of each turn.
        "event_msg.token_count",
        "event_msg.thread_settings_applied",
        "token_usage_record",
        "world_state",
        # UI events that repeat the response_item messages and tool calls.
        "event_msg.item_completed",
        "event_msg.user_message",
        "event_msg.agent_message",
        "event_msg.agent_reasoning",
    }
)

# Keys that hold encrypted or bulky client data, not conversation text.
_CODEX_SKIP = frozenset(
    {
        "base_instructions",
        "encrypted_content",
        "internal_chat_message_metadata_passthrough",
        "metadata",
        "call_id",
    }
)

_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def _codex_identity(path: Path) -> tuple[str, str | None]:
    # rollout-<local time>-<session uuid>.jsonl
    found = _UUID.search(path.stem)
    return (found.group(0) if found else path.stem), None


def _codex_payload(record: dict[str, Any]) -> dict[str, Any]:
    payload = record.get("payload")
    return cast("dict[str, Any]", payload) if isinstance(payload, dict) else {}


def _codex_cwd(record: dict[str, Any]) -> str | None:
    if record.get("type") in {"session_meta", "turn_context"}:
        return _str(_codex_payload(record).get("cwd"))
    return None


def _codex_text(value: object) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        value = {
            k: v
            for k, v in cast("dict[str, object]", value).items()
            if k not in _CODEX_SKIP
        }
    return "\n".join(strings(value))


def _codex_message_text(content: object) -> str:
    if not isinstance(content, list):
        return _codex_text(content)
    parts: list[str] = []
    for block in cast("list[object]", content):
        if isinstance(block, dict):
            item = cast("dict[str, object]", block)
            kind = item.get("type")
            if kind in {"input_text", "output_text", "text"}:
                parts.append(str(item.get("text", "")))
            elif kind in {"input_image", "image"}:
                parts.append("[image]")
            else:
                parts.append(_codex_text(item))
        else:
            parts.append(_codex_text(block))
    return "\n".join(p for p in parts if p)


def _codex_item_text(kind: str, payload: dict[str, Any]) -> str:
    if kind == "message":
        # Developer messages are the client's system prompt and skill lists.
        # They repeat in every session and would match most searches.
        if payload.get("role") == "developer":
            return ""
        return _codex_message_text(payload.get("content"))
    if kind == "function_call":
        return f"[tool_use {payload.get('name')}] {payload.get('arguments', '')}"
    if kind == "custom_tool_call":
        return f"[tool_use {payload.get('name')}] {payload.get('input', '')}"
    if kind == "local_shell_call":
        action = json.dumps(payload.get("action", {}), ensure_ascii=False)
        return f"[tool_use local_shell] {action}"
    if kind.endswith("_output"):
        return "[tool_result] " + _codex_message_text(payload.get("output"))
    if kind == "reasoning":
        return _codex_text(payload.get("summary", []))
    return _codex_text(payload)


def _codex_parse(record: dict[str, Any]) -> Parsed:
    top = str(record.get("type", ""))
    payload = _codex_payload(record)
    ts = _str(record.get("timestamp"))
    if top not in {"response_item", "event_msg"}:
        # session_meta and turn_context hold settings; their cwd sets project.
        text = "" if top in {"session_meta", "turn_context"} else _codex_text(payload)
        return Parsed(type=top, text=text, ts=ts)
    kind = str(payload.get("type", ""))
    event_type = f"{top}.{kind}"
    if top == "event_msg":
        return Parsed(type=event_type, text=_codex_text(payload), ts=ts)
    tool = None
    if kind in {"function_call", "custom_tool_call"}:
        tool = _str(payload.get("name"))
    elif kind == "local_shell_call":
        tool = "local_shell"
    return Parsed(
        type=event_type,
        text=_codex_item_text(kind, payload),
        role=_str(payload.get("role")),
        tool=tool,
        ts=ts,
        uuid=_str(payload.get("id")),
    )


def codex(codex_home: Path) -> Client:
    """Return the Codex client.

    Args:
        codex_home: The Codex folder, normally ``~/.codex`` (``CODEX_HOME``).

    Returns:
        A client that reads the rollout files in ``sessions`` and
        ``archived_sessions``. Codex moves a rollout file when it archives the
        session, so the client relinks moved files.
    """
    return Client(
        name=CODEX,
        roots=(codex_home / "sessions", codex_home / "archived_sessions"),
        pattern="rollout-*.jsonl",
        excluded=CODEX_EXCLUDED,
        identity=_codex_identity,
        cwd=_codex_cwd,
        parse=_codex_parse,
        relink_moved=True,
    )
