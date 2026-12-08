"""Tests for the JSON command-line interface the mod calls."""

from __future__ import annotations

import io
import json
from typing import TYPE_CHECKING, Any

from log_memory.cli import main

from .conftest import user_text

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


def run(db: Path, projects: Path, *argv: str, stdin: str = "{}") -> dict[str, Any]:
    out = io.StringIO()
    main(
        ["--db", str(db), "--projects", str(projects), *argv],
        stdin=io.StringIO(stdin),
        stdout=out,
    )
    return json.loads(out.getvalue())


class TestCli:
    def test_tool_command_syncs_new_lines_before_answering(
        self, db: Path, projects: Path, write_transcript: Callable[..., Path]
    ) -> None:
        write_transcript([user_text("the vault token expired")])

        reply = run(db, projects, "search", stdin='{"query": "vault"}')

        assert reply["ok"] is True
        assert [h["session_id"] for h in reply["result"]["hits"]] == ["s1"]
        assert reply["sync"]["events"] == 1

    def test_tool_errors_are_returned_as_json(
        self, db: Path, projects: Path, write_transcript: Callable[..., Path]
    ) -> None:
        write_transcript([user_text("hello")])

        reply = run(db, projects, "query", stdin='{"sql": "DELETE FROM events"}')

        assert reply["ok"] is False
        assert "read-only" in reply["error"]

    def test_unknown_input_fields_are_rejected(
        self, db: Path, projects: Path, write_transcript: Callable[..., Path]
    ) -> None:
        write_transcript([user_text("hello")])

        reply = run(db, projects, "read", stdin='{"event_id": 1, "bogus": 2}')

        assert reply["ok"] is False
        assert "bogus" in reply["error"]

    def test_sync_command_reports_what_it_stored(
        self, db: Path, projects: Path, write_transcript: Callable[..., Path]
    ) -> None:
        write_transcript([user_text("a"), user_text("b")])

        reply = run(db, projects, "sync")

        assert reply == {
            "ok": True,
            "result": {
                "files": 1,
                "events": 2,
                "malformed": 0,
                "complete": True,
                "skipped": None,
                "errors": [],
            },
        }

    def test_input_that_is_not_an_object_is_rejected(
        self, db: Path, projects: Path, write_transcript: Callable[..., Path]
    ) -> None:
        write_transcript([user_text("a")])

        reply = run(db, projects, "search", stdin="[1, 2]")

        assert reply["ok"] is False
        assert "JSON object" in reply["error"]
