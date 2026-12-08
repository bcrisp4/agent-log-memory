"""JSON command-line interface that the Claude Code mod calls.

Usage: ``log-memory [--db PATH] [--projects PATH] COMMAND``. Tool commands read
one JSON object of arguments on stdin. Every command writes one JSON object to
stdout: ``{"ok": true, "result": ..., "sync": ...}`` or
``{"ok": false, "error": "..."}``.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import sys
from pathlib import Path
from typing import TYPE_CHECKING, Any, TextIO, cast

from log_memory import tools
from log_memory.ingest import sync

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

DEFAULT_DB = Path.home() / ".local/share/claude-log-memory/log.sqlite"
DEFAULT_PROJECTS = Path.home() / ".claude/projects"
# A tool call must answer quickly. During the first backfill this sync stops
# early; the background sync from session start finishes the work.
TOOL_SYNC_BUDGET_S = 3.0

# Tool input field names, as the agent sees them, mapped to Python arguments.
_TOOLS: dict[str, tuple[Callable[..., dict[str, Any]], dict[str, str]]] = {
    "describe": (tools.describe, {"type": "kind"}),
    "search": (
        tools.search,
        {
            "query": "query",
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


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="log-memory", description=__doc__)
    parser.add_argument(
        "--db", type=Path, default=Path(os.environ.get("LOG_MEMORY_DB", DEFAULT_DB))
    )
    parser.add_argument(
        "--projects",
        type=Path,
        default=Path(os.environ.get("LOG_MEMORY_PROJECTS", DEFAULT_PROJECTS)),
    )
    parser.add_argument("command", choices=["sync", *_TOOLS])
    parser.add_argument(
        "--budget", type=float, default=None, help="sync: seconds before stopping"
    )
    return parser


def _call(command: str, db: Path, raw: str) -> dict[str, Any]:
    function, fields = _TOOLS[command]
    payload: object = json.loads(raw or "{}")
    if not isinstance(payload, dict):
        raise tools.ToolError("input must be a JSON object")
    arguments: dict[str, Any] = {}
    for key, value in cast("dict[str, object]", payload).items():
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


def main(
    argv: Sequence[str] | None = None,
    stdin: TextIO = sys.stdin,
    stdout: TextIO = sys.stdout,
) -> int:
    """Run one command and write its JSON reply.

    Args:
        argv: Arguments without the program name. None reads ``sys.argv``.
        stdin: Source of the tool's JSON input.
        stdout: Destination of the JSON reply.

    Returns:
        The process exit code: 0 when a reply was written, even for tool errors.
    """
    args = _parser().parse_args(argv)
    reply: dict[str, Any]
    if args.command == "sync":
        result = sync(args.db, args.projects, budget_s=args.budget)
        reply = {"ok": True, "result": dataclasses.asdict(result)}
    else:
        synced = sync(args.db, args.projects, budget_s=TOOL_SYNC_BUDGET_S)
        try:
            result_data = _call(args.command, args.db, stdin.read())
            reply = {"ok": True, "result": result_data}
        except (tools.ToolError, json.JSONDecodeError) as exc:
            reply = {"ok": False, "error": str(exc)}
        reply["sync"] = dataclasses.asdict(synced)
    json.dump(reply, stdout, ensure_ascii=False, default=str)
    stdout.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
