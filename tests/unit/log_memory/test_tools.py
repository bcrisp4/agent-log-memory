"""Tests for the agent-facing describe, search, read and query tools."""

from __future__ import annotations

from typing import TYPE_CHECKING

import pytest

from log_memory.ingest import sync
from log_memory.tools import ToolError, describe, query, read, search

from .conftest import assistant_blocks, codex_message, tool_result, user_text

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path

    from log_memory.clients import Client


@pytest.fixture
def indexed(
    db: Path, clients: tuple[Client, ...], write_transcript: Callable[..., Path]
) -> Path:
    """Index two sessions in two projects and return the database path."""
    write_transcript(
        [
            user_text("set up loki retention for thirty days"),
            assistant_blocks({"type": "text", "text": "Loki retention is set."}),
            tool_result("retention_period: 720h"),
        ],
        session="s1",
    )
    write_transcript(
        [
            user_text("rotate the tailscale auth key", cwd="/Users/ben/src/cloud"),
            assistant_blocks(
                {"type": "text", "text": "Rotated the key."},
                cwd="/Users/ben/src/cloud",
            ),
        ],
        session="s2",
        project="-Users-ben-src-cloud",
    )
    sync(db, clients)
    return db


class TestSearch:
    def test_returns_ranked_hits_with_marked_snippets(self, indexed: Path) -> None:
        result = search(indexed, query="retention")

        assert [h["session_id"] for h in result["hits"]] == ["s1", "s1", "s1"]
        assert any("[retention]" in h["snippet"].lower() for h in result["hits"])
        assert result["more"] is False

    def test_filters_by_project_substring(self, indexed: Path) -> None:
        result = search(indexed, query="key OR retention", project="cloud")

        assert {h["session_id"] for h in result["hits"]} == {"s2"}

    def test_filters_by_role(self, indexed: Path) -> None:
        result = search(indexed, query="retention", role="assistant")

        assert [h["role"] for h in result["hits"]] == ["assistant"]

    def test_reports_more_when_limit_cuts_hits(self, indexed: Path) -> None:
        result = search(indexed, query="retention", limit=1)

        assert len(result["hits"]) == 1
        assert result["more"] is True

    def test_explains_invalid_fts_syntax(self, indexed: Path) -> None:
        with pytest.raises(ToolError, match="double-quoted phrase"):
            search(indexed, query="loki-retention AND (")


class TestQuery:
    def test_runs_a_select(self, indexed: Path) -> None:
        result = query(
            indexed,
            sql="SELECT session_id, count(*) AS n FROM events"
            " GROUP BY session_id ORDER BY session_id",
        )

        assert result["columns"] == ["session_id", "n"]
        assert result["rows"] == [["s1", 3], ["s2", 2]]
        assert result["more_rows"] is False

    def test_can_join_the_fts_index(self, indexed: Path) -> None:
        result = query(
            indexed,
            sql="SELECT e.session_id FROM events_fts f JOIN events e"
            " ON e.id = f.rowid WHERE events_fts MATCH 'tailscale'",
        )

        assert result["rows"] == [["s2"]]

    @pytest.mark.parametrize(
        "sql",
        [
            "DELETE FROM events",
            "INSERT INTO events(type, record) VALUES ('x', '{}')",
            "CREATE TABLE t(x)",
            "ATTACH DATABASE '/tmp/x.db' AS x",
            "PRAGMA writable_schema = 1",
            "SELECT 1; DELETE FROM events",
        ],
        ids=["delete", "insert", "create", "attach", "pragma", "two-statements"],
    )
    def test_rejects_anything_but_one_read(self, indexed: Path, sql: str) -> None:
        with pytest.raises(ToolError):
            query(indexed, sql=sql)

        assert query(indexed, sql="SELECT count(*) FROM events")["rows"] == [[5]]

    def test_caps_rows_and_flags_more(self, indexed: Path) -> None:
        result = query(indexed, sql="SELECT id FROM events", max_rows=2)

        assert len(result["rows"]) == 2
        assert result["more_rows"] is True

    def test_fails_a_query_over_the_time_budget(self, indexed: Path) -> None:
        runaway = (
            "WITH RECURSIVE n(i) AS (SELECT 1 UNION ALL SELECT i + 1 FROM n)"
            " SELECT count(*) FROM n"
        )

        with pytest.raises(ToolError, match="time budget"):
            query(indexed, sql=runaway, budget_s=0.2)


class TestRead:
    def test_returns_neighbouring_events_from_the_same_transcript(
        self, indexed: Path
    ) -> None:
        [middle] = query(
            indexed, sql="SELECT id FROM events WHERE session_id='s1' AND seq=1"
        )["rows"]

        result = read(indexed, event_id=middle[0], before=1, after=5)

        assert [e["seq"] for e in result["events"]] == [0, 1, 2]
        anchor = middle[0]
        assert [e["id"] for e in result["events"]] == [anchor - 1, anchor, anchor + 1]
        assert result["events"][1]["text"] == "Loki retention is set."

    def test_unknown_id_is_an_error(self, indexed: Path) -> None:
        with pytest.raises(ToolError, match="no event"):
            read(indexed, event_id=9999)


class TestDescribe:
    def test_lists_tables_and_event_types(self, indexed: Path) -> None:
        result = describe(indexed)

        assert "events" in result["tables"]
        assert {t["type"]: t["count"] for t in result["types"]} == {
            "user": 3,
            "assistant": 2,
        }
        assert result["sessions"] == 2

    def test_shows_fields_and_a_sample_for_one_type(self, indexed: Path) -> None:
        result = describe(indexed, kind="assistant")

        assert "message" in result["fields"]
        assert result["samples"][0]["type"] == "assistant"


class TestClientFilter:
    def test_search_filters_by_client(
        self,
        db: Path,
        clients: tuple[Client, ...],
        write_transcript: Callable[..., Path],
        write_rollout: Callable[..., Path],
    ) -> None:
        write_transcript([user_text("grafana dashboards in claude")])
        write_rollout([codex_message("user", "grafana dashboards in codex")])
        sync(db, clients)

        result = search(db, query="grafana", client="codex")

        assert [h["snippet"] for h in result["hits"]] == [
            "[grafana] dashboards in codex"
        ]
