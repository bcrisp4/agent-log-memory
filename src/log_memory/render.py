"""Turn a transcript record into the plain text that search indexes."""

from __future__ import annotations

import json
from typing import Any, cast

# Keys whose values are identifiers, timestamps or binary payloads. Indexing
# them adds noise tokens (base64 signatures, UUIDs) and no meaning.
SKIP_KEYS = frozenset(
    {
        "data",
        "hash",
        "id",
        "messageId",
        "parentUuid",
        "promptId",
        "requestId",
        "sessionId",
        "signature",
        "timestamp",
        "tool_use_id",
        "uuid",
    }
)

# Record fields that duplicate the message content or describe the client.
_RECORD_META = SKIP_KEYS | {
    "cwd",
    "entrypoint",
    "gitBranch",
    "isSidechain",
    "toolUseResult",
    "type",
    "userType",
    "version",
}


def strings(value: object) -> list[str]:
    """Collect the string values under ``value``, skipping ``SKIP_KEYS``.

    Args:
        value: Any decoded JSON value.

    Returns:
        Non-empty strings in document order.
    """
    found: list[str] = []
    stack: list[object] = [value]
    while stack:
        item = stack.pop()
        if isinstance(item, str):
            if item:
                found.append(item)
        elif isinstance(item, dict):
            mapping = cast("dict[str, object]", item)
            stack.extend(
                reversed([v for k, v in mapping.items() if k not in SKIP_KEYS])
            )
        elif isinstance(item, list):
            stack.extend(reversed(cast("list[object]", item)))
    return found


def _render_block(block: dict[str, Any]) -> list[str]:
    kind = block.get("type")
    if kind == "text":
        return [str(block.get("text", ""))]
    if kind == "thinking":
        return [str(block["thinking"])] if block.get("thinking") else []
    if kind == "tool_use":
        payload = json.dumps(block.get("input", {}), ensure_ascii=False)
        return [f"[tool_use {block.get('name')}] {payload}"]
    if kind == "tool_result":
        return ["[tool_result] " + render_content(block.get("content"))]
    if kind in {"image", "document"}:
        return [f"[{kind}]"]
    return strings(block)


def render_content(content: object) -> str:
    """Render Messages API content (a string or a list of blocks) as text.

    Args:
        content: The ``message.content`` value.

    Returns:
        One line group per block. Tool calls show their name and JSON input.
    """
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return "\n".join(strings(content))
    parts: list[str] = []
    for block in cast("list[object]", content):
        if isinstance(block, dict):
            parts.extend(_render_block(cast("dict[str, Any]", block)))
        else:
            parts.extend(strings(block))
    return "\n".join(p for p in parts if p)


def render(record: dict[str, Any]) -> str:
    """Render one transcript record as searchable text.

    Args:
        record: One decoded JSONL line.

    Returns:
        The message text for conversation rows, else the record's strings.
    """
    message = record.get("message")
    if isinstance(message, dict) and "content" in message:
        return render_content(cast("dict[str, object]", message)["content"])
    rest = {k: v for k, v in record.items() if k not in _RECORD_META}
    return "\n".join(strings(rest))
