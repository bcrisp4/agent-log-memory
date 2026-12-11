"""Tests for incremental transcript ingestion."""

from __future__ import annotations

import contextlib
import fcntl
import json
import sqlite3
from typing import TYPE_CHECKING, Any

from log_memory.ingest import lock_path, sync

from .conftest import (
    CODEX_SESSION,
    assistant_blocks,
    codex_line,
    codex_message,
    tool_result,
    user_text,
)

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from log_memory.clients import Client


def rows(db: Path, sql: str) -> list[tuple[Any, ...]]:
    with contextlib.closing(sqlite3.connect(db)) as conn:
        return conn.execute(sql).fetchall()


class TestSync:
    def test_indexes_prompts_replies_and_tool_results(
        self,
        db: Path,
        clients: tuple[Client, ...],
        write_transcript: Callable[..., Path],
    ) -> None:
        write_transcript(
            [
                user_text("deploy the grafana stack"),
                assistant_blocks(
                    {"type": "text", "text": "Running the deploy."},
                    {
                        "type": "tool_use",
                        "id": "t1",
                        "name": "Bash",
                        "input": {"command": "make deploy"},
                    },
                ),
                tool_result("deploy finished OK"),
            ]
        )

        result = sync(db, clients)

        assert result.events == 3
        assert result.complete
        assert rows(
            db,
            "SELECT session_id, project, type, role, tool, seq FROM events"
            " ORDER BY seq",
        ) == [
            ("s1", "/Users/ben/src/demo", "user", "user", None, 0),
            ("s1", "/Users/ben/src/demo", "assistant", "assistant", "Bash", 1),
            ("s1", "/Users/ben/src/demo", "user", "user", None, 2),
        ]
        texts = [r[0] for r in rows(db, "SELECT text FROM events ORDER BY seq")]
        assert texts[0] == "deploy the grafana stack"
        assert "make deploy" in texts[1]
        assert "[tool_use Bash]" in texts[1]
        assert "deploy finished OK" in texts[2]

    def test_skips_bulky_internal_record_types(
        self,
        db: Path,
        clients: tuple[Client, ...],
        write_transcript: Callable[..., Path],
    ) -> None:
        write_transcript(
            [
                {"type": "api-request-blob", "message": {"content": "x" * 50}},
                user_text("hello"),
            ]
        )

        sync(db, clients)

        assert rows(db, "SELECT type FROM events") == [("user",)]

    def test_waits_for_a_partial_trailing_line(
        self,
        db: Path,
        clients: tuple[Client, ...],
        write_transcript: Callable[..., Path],
    ) -> None:
        path = write_transcript([user_text("first")], tail='{"type": "user", "mes')

        sync(db, clients)
        assert rows(db, "SELECT count(*) FROM events") == [(1,)]

        with path.open("a", encoding="utf-8") as handle:
            handle.write('sage": {"role": "user", "content": "second"}}\n')
        sync(db, clients)

        assert rows(db, "SELECT text FROM events ORDER BY seq") == [
            ("first",),
            ("second",),
        ]

    def test_second_sync_adds_only_new_lines(
        self,
        db: Path,
        clients: tuple[Client, ...],
        write_transcript: Callable[..., Path],
    ) -> None:
        write_transcript([user_text("one"), user_text("two")])
        sync(db, clients)

        again = sync(db, clients)
        write_transcript([user_text("three")])
        third = sync(db, clients)

        assert again.events == 0
        assert third.events == 1
        assert rows(db, "SELECT seq, text FROM events ORDER BY seq") == [
            (0, "one"),
            (1, "two"),
            (2, "three"),
        ]

    def test_records_subagent_transcripts_with_agent_id(
        self,
        db: Path,
        clients: tuple[Client, ...],
        write_transcript: Callable[..., Path],
    ) -> None:
        write_transcript(
            [user_text("explore the repo", isSidechain=True)], agent="abc123"
        )

        sync(db, clients)

        assert rows(db, "SELECT session_id, agent_id, is_sidechain FROM events") == [
            ("s1", "abc123", 1)
        ]

    def test_keeps_events_after_the_transcript_is_deleted(
        self,
        db: Path,
        clients: tuple[Client, ...],
        write_transcript: Callable[..., Path],
    ) -> None:
        path = write_transcript([user_text("remember this")])
        sync(db, clients)

        path.unlink()
        sync(db, clients)

        assert rows(db, "SELECT text FROM events") == [("remember this",)]

    def test_does_not_index_signatures_or_image_data(
        self,
        db: Path,
        clients: tuple[Client, ...],
        write_transcript: Callable[..., Path],
    ) -> None:
        write_transcript(
            [
                assistant_blocks(
                    {"type": "thinking", "thinking": "", "signature": "SIGNATUREBLOB"},
                    {
                        "type": "image",
                        "source": {"type": "base64", "data": "IMAGEBLOB"},
                    },
                    {"type": "text", "text": "visible"},
                )
            ]
        )

        sync(db, clients)

        [(text,)] = rows(db, "SELECT text FROM events")
        assert "SIGNATUREBLOB" not in text
        assert "IMAGEBLOB" not in text
        assert "visible" in text

    def test_counts_and_skips_malformed_lines(
        self,
        db: Path,
        clients: tuple[Client, ...],
        write_transcript: Callable[..., Path],
    ) -> None:
        write_transcript([user_text("good")], tail="not json\n")

        result = sync(db, clients)

        assert result.malformed == 1
        assert rows(db, "SELECT text FROM events") == [("good",)]

    def test_stops_at_the_time_budget_and_resumes_later(
        self,
        db: Path,
        clients: tuple[Client, ...],
        write_transcript: Callable[..., Path],
    ) -> None:
        write_transcript([user_text("a")], session="s1")
        write_transcript([user_text("b")], session="s2")

        partial = sync(db, clients, budget_s=0)
        full = sync(db, clients)

        assert not partial.complete
        assert full.complete
        assert rows(db, "SELECT count(*) FROM events") == [(2,)]

    def test_skips_when_another_sync_holds_the_lock(
        self,
        db: Path,
        clients: tuple[Client, ...],
        write_transcript: Callable[..., Path],
    ) -> None:
        write_transcript([user_text("a")])
        sync(db, clients)
        write_transcript([user_text("b")])

        with lock_path(db).open("w") as held:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result = sync(db, clients)

        assert result.skipped == "another sync is running"
        assert rows(db, "SELECT count(*) FROM events") == [(1,)]

    def test_indexes_attachments_and_titles_and_names_the_session(
        self,
        db: Path,
        clients: tuple[Client, ...],
        write_transcript: Callable[..., Path],
    ) -> None:
        write_transcript(
            [
                user_text("start"),
                {
                    "type": "attachment",
                    "uuid": "x1",
                    "attachment": {
                        "type": "hook_context",
                        "content": ["remember the staging bucket"],
                    },
                },
                {"type": "custom-title", "customTitle": "Fix staging bucket"},
            ]
        )

        sync(db, clients)

        texts = rows(db, "SELECT type, text FROM events ORDER BY seq")
        assert texts[1] == ("attachment", "hook_context\nremember the staging bucket")
        assert texts[2] == ("custom-title", "Fix staging bucket")
        assert rows(db, "SELECT title, events FROM sessions") == [
            ("Fix staging bucket", 3)
        ]

    def test_renders_tool_results_that_hold_content_blocks(
        self,
        db: Path,
        clients: tuple[Client, ...],
        write_transcript: Callable[..., Path],
    ) -> None:
        record = tool_result("")
        record["message"]["content"][0]["content"] = [
            {"type": "text", "text": "file saved"},
            {"type": "image", "source": {"data": "AAAA"}},
        ]
        write_transcript([record])

        sync(db, clients)

        assert rows(db, "SELECT text FROM events") == [
            ("[tool_result] file saved\n[image]",)
        ]

    def test_flags_a_transcript_that_shrank_and_does_not_reread_it(
        self,
        db: Path,
        clients: tuple[Client, ...],
        write_transcript: Callable[..., Path],
    ) -> None:
        path = write_transcript([user_text("one"), user_text("two")])
        sync(db, clients)

        path.write_text("")
        write_transcript([user_text("new")])
        sync(db, clients)

        assert rows(db, "SELECT text FROM events ORDER BY seq") == [
            ("one",),
            ("two",),
        ]
        assert rows(db, "SELECT status FROM sources") == [("shrank; not re-read",)]


def codex_session(cwd: str = "/Users/ben/src/demo") -> list[dict[str, Any]]:
    """Return the lines of a short Codex session that runs one command."""
    return [
        codex_line("session_meta", {"id": CODEX_SESSION, "cwd": cwd}),
        codex_line(
            "response_item",
            {"type": "additional_tools", "role": "developer", "tools": []},
        ),
        codex_message("developer", "You are Codex, an agent based on GPT."),
        codex_message("user", "what is in the grafana config"),
        codex_line(
            "response_item",
            {
                "type": "custom_tool_call",
                "name": "exec",
                "call_id": "c1",
                "input": 'tools.exec_command({cmd: "cat grafana.ini"})',
            },
        ),
        codex_line(
            "response_item",
            {
                "type": "custom_tool_call_output",
                "call_id": "c1",
                "output": [{"type": "input_text", "text": "admin_user = ops"}],
            },
        ),
        codex_line("event_msg", {"type": "token_count", "info": {}}),
        codex_message("assistant", "The admin user is ops."),
    ]


class TestCodex:
    def test_indexes_codex_messages_and_tool_calls(
        self,
        db: Path,
        clients: tuple[Client, ...],
        write_rollout: Callable[..., Path],
    ) -> None:
        write_rollout(codex_session())

        result = sync(db, clients)

        assert result.events == 6
        assert rows(db, "SELECT DISTINCT client, session_id, project FROM events") == [
            ("codex", CODEX_SESSION, "/Users/ben/src/demo")
        ]
        assert rows(db, "SELECT type, role, tool FROM events ORDER BY seq") == [
            ("session_meta", None, None),
            ("response_item.message", "developer", None),
            ("response_item.message", "user", None),
            ("response_item.custom_tool_call", None, "exec"),
            ("response_item.custom_tool_call_output", None, None),
            ("response_item.message", "assistant", None),
        ]
        texts = [r[0] for r in rows(db, "SELECT text FROM events ORDER BY seq")]
        assert texts == [
            "",
            "",
            "what is in the grafana config",
            '[tool_use exec] tools.exec_command({cmd: "cat grafana.ini"})',
            "[tool_result] admin_user = ops",
            "The admin user is ops.",
        ]

    def test_an_archived_rollout_is_not_stored_twice(
        self,
        db: Path,
        clients: tuple[Client, ...],
        codex_home: Path,
        write_rollout: Callable[..., Path],
    ) -> None:
        path = write_rollout(codex_session())
        sync(db, clients)
        archived = codex_home / "archived_sessions" / path.name
        archived.parent.mkdir()
        path.rename(archived)
        with archived.open("a") as handle:
            handle.write(json.dumps(codex_message("user", "one more")) + "\n")

        again = sync(db, clients)

        assert again.events == 1
        assert rows(db, "SELECT count(*) FROM events") == [(7,)]
        assert rows(db, "SELECT path FROM sources") == [(str(archived),)]
