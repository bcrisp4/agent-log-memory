"""Database schema and connection setup for the event log.

The settings follow the house SQLite guide: STRICT tables, WAL with a non-zero
busy timeout (every tool call opens a short-lived connection), and
double-quoted string literals turned off so a misspelt column is an error.
"""

from __future__ import annotations

import sqlite3
import time
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from pathlib import Path

BUSY_TIMEOUT_MS = 5000
# Double-quoted string literals: off, so "nmae" is an error, not a string.
DQS_ENABLED = False

SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (
    id INTEGER PRIMARY KEY,
    client TEXT NOT NULL,
    path TEXT NOT NULL UNIQUE,
    session_id TEXT NOT NULL,
    agent_id TEXT,
    project TEXT,
    offset INTEGER NOT NULL DEFAULT 0,
    next_seq INTEGER NOT NULL DEFAULT 0,
    status TEXT
) STRICT;

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    source_id INTEGER NOT NULL REFERENCES sources(id),
    seq INTEGER NOT NULL,
    client TEXT NOT NULL,
    session_id TEXT NOT NULL,
    agent_id TEXT,
    project TEXT,
    ts TEXT,
    type TEXT NOT NULL,
    role TEXT,
    tool TEXT,
    is_sidechain INTEGER NOT NULL DEFAULT 0 CHECK (is_sidechain IN (0, 1)),
    uuid TEXT,
    parent_uuid TEXT,
    text TEXT NOT NULL,
    text_truncated INTEGER NOT NULL DEFAULT 0 CHECK (text_truncated IN (0, 1)),
    record TEXT NOT NULL,
    UNIQUE (source_id, seq)
) STRICT;

CREATE INDEX IF NOT EXISTS events_session_ts ON events(session_id, ts);
CREATE INDEX IF NOT EXISTS events_ts ON events(ts);
CREATE INDEX IF NOT EXISTS events_type_session ON events(type, session_id);

-- External content keeps one copy of the text and still supports snippet().
CREATE VIRTUAL TABLE IF NOT EXISTS events_fts USING fts5(
    text, content='events', content_rowid='id', tokenize='porter unicode61'
);

CREATE TRIGGER IF NOT EXISTS events_fts_insert AFTER INSERT ON events BEGIN
    INSERT INTO events_fts(rowid, text) VALUES (new.id, new.text);
END;

CREATE VIEW IF NOT EXISTS sessions AS
SELECT
    e.session_id,
    max(e.client) AS client,
    max(e.project) AS project,
    (SELECT json_extract(t.record, '$.customTitle') FROM events t
      WHERE t.type = 'custom-title' AND t.session_id = e.session_id
      ORDER BY t.id DESC LIMIT 1) AS title,
    min(e.ts) AS first_ts,
    max(e.ts) AS last_ts,
    count(*) AS events,
    count(DISTINCT e.agent_id) AS subagents
FROM events e
GROUP BY e.session_id;
"""

# PRAGMA user_version of the schema above. Version 0 is the 0.1.0 schema, or
# an empty database.
SCHEMA_VERSION = 1

# 0.1.0 stored only Claude Code transcripts, so old rows get that client.
_MIGRATE_TO_1 = """
ALTER TABLE sources ADD COLUMN client TEXT NOT NULL DEFAULT 'claude-code';
ALTER TABLE events ADD COLUMN client TEXT NOT NULL DEFAULT 'claude-code';
DROP VIEW IF EXISTS sessions;
"""


def _create_schema(conn: sqlite3.Connection) -> None:
    # One transaction, so a crash never leaves a half-migrated database.
    conn.execute("BEGIN IMMEDIATE")
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        has_events = conn.execute(
            "SELECT 1 FROM sqlite_schema WHERE type = 'table' AND name = 'events'"
        ).fetchone()
        if version < 1 and has_events:
            for statement in _MIGRATE_TO_1.split(";"):
                if statement.strip():
                    conn.execute(statement)
        conn.executescript(SCHEMA)
        conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise


def _base_config(conn: sqlite3.Connection) -> None:
    conn.setconfig(sqlite3.SQLITE_DBCONFIG_DQS_DML, DQS_ENABLED)
    conn.setconfig(sqlite3.SQLITE_DBCONFIG_DQS_DDL, DQS_ENABLED)
    conn.execute(f"PRAGMA busy_timeout = {BUSY_TIMEOUT_MS}")


def open_writer(db: Path) -> sqlite3.Connection:
    """Open the writable connection and create the schema if missing.

    The database holds verbatim transcripts, which can contain secrets, so the
    folder and file are made private to the user.

    Args:
        db: Path of the SQLite database file.

    Returns:
        A connection in autocommit mode. Callers use ``BEGIN IMMEDIATE``.
    """
    db.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    conn = sqlite3.connect(db, autocommit=True)
    db.chmod(0o600)
    _base_config(conn)
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA synchronous = NORMAL")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA temp_store = MEMORY")
    _create_schema(conn)
    return conn


_ALLOWED_ACTIONS = frozenset(
    {
        sqlite3.SQLITE_SELECT,
        sqlite3.SQLITE_READ,
        sqlite3.SQLITE_FUNCTION,
        sqlite3.SQLITE_RECURSIVE,
    }
)


def _authorize(
    action: int,
    arg1: str | None,
    arg2: str | None,
    _db_name: str | None,
    _trigger: str | None,
) -> int:
    # Security boundary: agent SQL may only read. The URI already opens the file
    # read-only; this also blocks ATTACH (other files) and PRAGMA (settings).
    if action in _ALLOWED_ACTIONS:
        return sqlite3.SQLITE_OK
    # FTS5 reads the read-only data_version pragma inside every MATCH.
    if action == sqlite3.SQLITE_PRAGMA and arg1 == "data_version" and arg2 is None:
        return sqlite3.SQLITE_OK
    return sqlite3.SQLITE_DENY


def open_reader(db: Path, budget_s: float) -> sqlite3.Connection:
    """Open a read-only connection that also limits what SQL can do.

    Args:
        db: Path of the SQLite database file.
        budget_s: Wall-clock seconds a statement may run before it is
            interrupted.

    Returns:
        A read-only connection with the authorizer and time budget installed.

    Raises:
        FileNotFoundError: If the database does not exist yet.
    """
    if not db.exists():
        raise FileNotFoundError(f"log database {db} does not exist; run sync")
    conn = sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True)
    _base_config(conn)
    conn.execute("PRAGMA query_only = ON")
    deadline = time.monotonic() + budget_s
    conn.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
    conn.set_authorizer(_authorize)
    return conn
