"""Factories that write Claude Code and Codex JSONL transcripts for tests."""

from __future__ import annotations

import json
from typing import TYPE_CHECKING, Any

import pytest

from log_memory.clients import Client, claude_code, codex

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

Record = dict[str, Any]


def user_text(text: str, **overrides: Any) -> Record:
    """Build a user prompt record."""
    record: Record = {
        "type": "user",
        "uuid": "u-" + text[:8],
        "timestamp": "2026-11-20T10:00:00.000Z",
        "cwd": "/Users/ben/src/demo",
        "isSidechain": False,
        "message": {"role": "user", "content": text},
    }
    record.update(overrides)
    return record


def assistant_blocks(*blocks: Record, **overrides: Any) -> Record:
    """Build an assistant record from content blocks."""
    record: Record = {
        "type": "assistant",
        "uuid": "a-1",
        "timestamp": "2026-11-20T10:00:05.000Z",
        "cwd": "/Users/ben/src/demo",
        "isSidechain": False,
        "message": {"role": "assistant", "content": list(blocks)},
    }
    record.update(overrides)
    return record


def tool_result(text: str, **overrides: Any) -> Record:
    """Build a user record that carries a tool result."""
    record: Record = {
        "type": "user",
        "uuid": "r-1",
        "timestamp": "2026-11-20T10:00:06.000Z",
        "cwd": "/Users/ben/src/demo",
        "isSidechain": False,
        "message": {
            "role": "user",
            "content": [{"type": "tool_result", "tool_use_id": "t1", "content": text}],
        },
        "toolUseResult": {"stdout": text},
    }
    record.update(overrides)
    return record


@pytest.fixture
def projects(tmp_path: Path) -> Path:
    """Return an empty projects root like ~/.claude/projects."""
    root = tmp_path / "claude" / "projects"
    root.mkdir(parents=True)
    return root


@pytest.fixture
def codex_home(tmp_path: Path) -> Path:
    """Return an empty Codex folder like ~/.codex."""
    root = tmp_path / "codex"
    root.mkdir()
    return root


@pytest.fixture
def clients(projects: Path, codex_home: Path) -> tuple[Client, ...]:
    """Return the Claude Code and Codex clients over the test folders."""
    return (claude_code(projects.parent), codex(codex_home))


@pytest.fixture
def write_transcript(projects: Path) -> Callable[..., Path]:
    """Return a function that appends records to a session transcript."""

    def write(
        records: list[Record],
        *,
        session: str = "s1",
        project: str = "-Users-ben-src-demo",
        agent: str | None = None,
        tail: str = "",
    ) -> Path:
        directory = projects / project
        if agent is None:
            path = directory / f"{session}.jsonl"
        else:
            path = directory / session / "subagents" / f"agent-{agent}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            for record in records:
                record.setdefault("sessionId", session)
                handle.write(json.dumps(record) + "\n")
            handle.write(tail)
        return path

    return write


@pytest.fixture
def db(tmp_path: Path) -> Path:
    """Return a path for a new log database."""
    return tmp_path / "log.sqlite"


CODEX_SESSION = "01a264cf-4646-7683-a57d-6122116950ac"


def codex_line(
    kind: str, payload: Record, ts: str = "2026-12-11T11:14:00.000Z"
) -> Record:
    """Build one Codex rollout line."""
    return {"timestamp": ts, "type": kind, "payload": payload}


def codex_message(role: str, text: str) -> Record:
    """Build a Codex response_item message line."""
    block = "output_text" if role == "assistant" else "input_text"
    return codex_line(
        "response_item",
        {
            "type": "message",
            "id": "msg_1",
            "role": role,
            "content": [{"type": block, "text": text}],
        },
    )


@pytest.fixture
def write_rollout(codex_home: Path) -> Callable[..., Path]:
    """Return a function that appends lines to a Codex rollout file."""

    def write(
        records: list[Record],
        *,
        session: str = CODEX_SESSION,
        folder: str = "sessions/2026/12/11",
    ) -> Path:
        path = codex_home / folder / f"rollout-2026-12-11T11-13-56-{session}.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            for record in records:
                handle.write(json.dumps(record) + "\n")
        return path

    return write
