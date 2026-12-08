"""Tests for incremental transcript ingestion."""

from __future__ import annotations

import contextlib
import fcntl
import sqlite3
from typing import TYPE_CHECKING, Any

from log_memory.ingest import lock_path, sync

from .conftest import assistant_blocks, tool_result, user_text

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


def rows(db: Path, sql: str) -> list[tuple[Any, ...]]:
    with contextlib.closing(sqlite3.connect(db)) as conn:
        return conn.execute(sql).fetchall()


class TestSync:
    def test_indexes_prompts_replies_and_tool_results(
        self, db: Path, projects: Path, write_transcript: Callable[..., Path]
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

        result = sync(db, projects)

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
        self, db: Path, projects: Path, write_transcript: Callable[..., Path]
    ) -> None:
        write_transcript(
            [
                {"type": "api-request-blob", "message": {"content": "x" * 50}},
                user_text("hello"),
            ]
        )

        sync(db, projects)

        assert rows(db, "SELECT type FROM events") == [("user",)]

    def test_waits_for_a_partial_trailing_line(
        self, db: Path, projects: Path, write_transcript: Callable[..., Path]
    ) -> None:
        path = write_transcript([user_text("first")], tail='{"type": "user", "mes')

        sync(db, projects)
        assert rows(db, "SELECT count(*) FROM events") == [(1,)]

        with path.open("a", encoding="utf-8") as handle:
            handle.write('sage": {"role": "user", "content": "second"}}\n')
        sync(db, projects)

        assert rows(db, "SELECT text FROM events ORDER BY seq") == [
            ("first",),
            ("second",),
        ]

    def test_second_sync_adds_only_new_lines(
        self, db: Path, projects: Path, write_transcript: Callable[..., Path]
    ) -> None:
        write_transcript([user_text("one"), user_text("two")])
        sync(db, projects)

        again = sync(db, projects)
        write_transcript([user_text("three")])
        third = sync(db, projects)

        assert again.events == 0
        assert third.events == 1
        assert rows(db, "SELECT seq, text FROM events ORDER BY seq") == [
            (0, "one"),
            (1, "two"),
            (2, "three"),
        ]

    def test_records_subagent_transcripts_with_agent_id(
        self, db: Path, projects: Path, write_transcript: Callable[..., Path]
    ) -> None:
        write_transcript(
            [user_text("explore the repo", isSidechain=True)], agent="abc123"
        )

        sync(db, projects)

        assert rows(db, "SELECT session_id, agent_id, is_sidechain FROM events") == [
            ("s1", "abc123", 1)
        ]

    def test_keeps_events_after_the_transcript_is_deleted(
        self, db: Path, projects: Path, write_transcript: Callable[..., Path]
    ) -> None:
        path = write_transcript([user_text("remember this")])
        sync(db, projects)

        path.unlink()
        sync(db, projects)

        assert rows(db, "SELECT text FROM events") == [("remember this",)]

    def test_does_not_index_signatures_or_image_data(
        self, db: Path, projects: Path, write_transcript: Callable[..., Path]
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

        sync(db, projects)

        [(text,)] = rows(db, "SELECT text FROM events")
        assert "SIGNATUREBLOB" not in text
        assert "IMAGEBLOB" not in text
        assert "visible" in text

    def test_counts_and_skips_malformed_lines(
        self, db: Path, projects: Path, write_transcript: Callable[..., Path]
    ) -> None:
        write_transcript([user_text("good")], tail="not json\n")

        result = sync(db, projects)

        assert result.malformed == 1
        assert rows(db, "SELECT text FROM events") == [("good",)]

    def test_stops_at_the_time_budget_and_resumes_later(
        self, db: Path, projects: Path, write_transcript: Callable[..., Path]
    ) -> None:
        write_transcript([user_text("a")], session="s1")
        write_transcript([user_text("b")], session="s2")

        partial = sync(db, projects, budget_s=0)
        full = sync(db, projects)

        assert not partial.complete
        assert full.complete
        assert rows(db, "SELECT count(*) FROM events") == [(2,)]

    def test_skips_when_another_sync_holds_the_lock(
        self, db: Path, projects: Path, write_transcript: Callable[..., Path]
    ) -> None:
        write_transcript([user_text("a")])
        sync(db, projects)
        write_transcript([user_text("b")])

        with lock_path(db).open("w") as held:
            fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
            result = sync(db, projects)

        assert result.skipped == "another sync is running"
        assert rows(db, "SELECT count(*) FROM events") == [(1,)]

    def test_indexes_attachments_and_titles_and_names_the_session(
        self, db: Path, projects: Path, write_transcript: Callable[..., Path]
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

        sync(db, projects)

        texts = rows(db, "SELECT type, text FROM events ORDER BY seq")
        assert texts[1] == ("attachment", "hook_context\nremember the staging bucket")
        assert texts[2] == ("custom-title", "Fix staging bucket")
        assert rows(db, "SELECT title, events FROM sessions") == [
            ("Fix staging bucket", 3)
        ]

    def test_renders_tool_results_that_hold_content_blocks(
        self, db: Path, projects: Path, write_transcript: Callable[..., Path]
    ) -> None:
        record = tool_result("")
        record["message"]["content"][0]["content"] = [
            {"type": "text", "text": "file saved"},
            {"type": "image", "source": {"data": "AAAA"}},
        ]
        write_transcript([record])

        sync(db, projects)

        assert rows(db, "SELECT text FROM events") == [
            ("[tool_result] file saved\n[image]",)
        ]

    def test_flags_a_transcript_that_shrank_and_does_not_reread_it(
        self, db: Path, projects: Path, write_transcript: Callable[..., Path]
    ) -> None:
        path = write_transcript([user_text("one"), user_text("two")])
        sync(db, projects)

        path.write_text("")
        write_transcript([user_text("new")])
        sync(db, projects)

        assert rows(db, "SELECT text FROM events ORDER BY seq") == [
            ("one",),
            ("two",),
        ]
        assert rows(db, "SELECT status FROM sources") == [("shrank; not re-read",)]
