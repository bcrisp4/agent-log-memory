"""Tests for the schema and its migrations."""

from __future__ import annotations

import contextlib
import sqlite3
from typing import TYPE_CHECKING

from log_memory.store import open_writer
from log_memory.tools import query, search

if TYPE_CHECKING:
    from pathlib import Path

# The 0.1.0 schema, which users have on disk, with one stored event.
SCHEMA_0_1_0 = """
CREATE TABLE sources (
    id INTEGER PRIMARY KEY, path TEXT NOT NULL UNIQUE, session_id TEXT NOT NULL,
    agent_id TEXT, project TEXT, offset INTEGER NOT NULL DEFAULT 0,
    next_seq INTEGER NOT NULL DEFAULT 0, status TEXT
) STRICT;
CREATE TABLE events (
    id INTEGER PRIMARY KEY, source_id INTEGER NOT NULL REFERENCES sources(id),
    seq INTEGER NOT NULL, session_id TEXT NOT NULL, agent_id TEXT, project TEXT,
    ts TEXT, type TEXT NOT NULL, role TEXT, tool TEXT,
    is_sidechain INTEGER NOT NULL DEFAULT 0, uuid TEXT, parent_uuid TEXT,
    text TEXT NOT NULL, text_truncated INTEGER NOT NULL DEFAULT 0,
    record TEXT NOT NULL, UNIQUE (source_id, seq)
) STRICT;
CREATE VIRTUAL TABLE events_fts USING fts5(
    text, content='events', content_rowid='id', tokenize='porter unicode61'
);
CREATE TRIGGER events_fts_insert AFTER INSERT ON events BEGIN
    INSERT INTO events_fts(rowid, text) VALUES (new.id, new.text);
END;
CREATE VIEW sessions AS
SELECT e.session_id, max(e.project) AS project, NULL AS title,
    min(e.ts) AS first_ts, max(e.ts) AS last_ts, count(*) AS events,
    count(DISTINCT e.agent_id) AS subagents
FROM events e GROUP BY e.session_id;
INSERT INTO sources (path, session_id) VALUES ('/p/s1.jsonl', 's1');
INSERT INTO events (source_id, seq, session_id, type, text, record)
VALUES (1, 0, 's1', 'user', 'loki retention', '{}');
"""


class TestMigration:
    def test_a_0_1_0_log_keeps_its_events_as_claude_code(self, db: Path) -> None:
        with contextlib.closing(sqlite3.connect(db)) as conn:
            conn.executescript(SCHEMA_0_1_0)

        open_writer(db).close()

        assert [h["client"] for h in search(db, query="retention")["hits"]] == [
            "claude-code"
        ]
        assert query(db, sql="SELECT session_id, client FROM sessions")["rows"] == [
            ["s1", "claude-code"]
        ]
        assert query(db, sql="SELECT client FROM sources")["rows"] == [["claude-code"]]

    def test_opening_a_migrated_log_again_changes_nothing(self, db: Path) -> None:
        with contextlib.closing(sqlite3.connect(db)) as conn:
            conn.executescript(SCHEMA_0_1_0)
        open_writer(db).close()

        open_writer(db).close()

        assert query(db, sql="SELECT count(*) FROM events")["rows"] == [[1]]
