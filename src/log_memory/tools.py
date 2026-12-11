"""Agent-facing operations over the event log: describe, search, read, query.

Every operation opens its own read-only connection. Results carry explicit
truncation flags so the agent knows when it saw only part of the answer.
"""

from __future__ import annotations

import json
import sqlite3
from typing import TYPE_CHECKING, Any, cast

from log_memory.store import open_reader

if TYPE_CHECKING:
    from pathlib import Path

DEFAULT_BUDGET_S = 10.0
MAX_SEARCH_RESULTS = 50
MAX_READ_EVENTS = 60
MAX_QUERY_ROWS = 200
MAX_CELL_CHARS = 8_000
MAX_EVENT_CHARS = 8_000
MAX_SAMPLE_CHARS = 4_000


class ToolError(Exception):
    """An error the agent can act on, such as bad SQL or an unknown id."""


def _clip(text: str, limit: int) -> tuple[str, bool]:
    return (text, False) if len(text) <= limit else (text[:limit], True)


def _connect(db: Path, budget_s: float) -> sqlite3.Connection:
    try:
        return open_reader(db, budget_s)
    except FileNotFoundError as exc:
        raise ToolError(str(exc)) from exc


def _run(
    conn: sqlite3.Connection, sql: str, params: tuple[Any, ...] = ()
) -> sqlite3.Cursor:
    try:
        return conn.execute(sql, params)
    except sqlite3.ProgrammingError as exc:
        raise ToolError(f"invalid SQL: {exc}") from exc
    except sqlite3.DatabaseError as exc:
        message = str(exc)
        if message == "interrupted":
            raise ToolError("query exceeded its time budget; narrow it") from exc
        if message.startswith("not authorized"):
            raise ToolError(
                "only one read-only SELECT or WITH statement is allowed"
            ) from exc
        raise ToolError(f"SQLite error: {message}") from exc


# Each optional filter is "? IS NULL OR ...", so the SQL text is fixed.
_SEARCH_SQL = """
SELECT e.id, e.client, e.session_id, e.agent_id, e.project, e.ts, e.type, e.role, e.seq,
       bm25(events_fts) AS score,
       snippet(events_fts, 0, '[', ']', '...', 32) AS snippet
FROM events_fts JOIN events e ON e.id = events_fts.rowid
WHERE events_fts MATCH ?
  AND (? IS NULL OR e.client = ?)
  AND (? IS NULL OR e.project LIKE '%' || ? || '%')
  AND (? IS NULL OR e.session_id = ?)
  AND (? IS NULL OR e.type = ?)
  AND (? IS NULL OR e.role = ?)
  AND (? IS NULL OR e.ts >= ?)
  AND (? IS NULL OR e.ts <= ?)
ORDER BY score
LIMIT ?
"""


def search(
    db: Path,
    *,
    query: str,
    client: str | None = None,
    project: str | None = None,
    session_id: str | None = None,
    kind: str | None = None,
    role: str | None = None,
    since: str | None = None,
    until: str | None = None,
    limit: int = 20,
    budget_s: float = DEFAULT_BUDGET_S,
) -> dict[str, Any]:
    """Run an FTS5 search over event text and return ranked snippets.

    Args:
        db: Path of the SQLite database file.
        query: FTS5 MATCH expression.
        client: Exact agent client, such as ``claude-code`` or ``codex``.
        project: Substring of the project folder.
        session_id: Exact session id.
        kind: Exact event type, such as ``user`` or ``assistant``.
        role: Exact message role.
        since: Lowest ISO-8601 timestamp, inclusive.
        until: Highest ISO-8601 timestamp, inclusive.
        limit: Most hits to return, capped at ``MAX_SEARCH_RESULTS``.
        budget_s: Seconds the search may run.

    Returns:
        ``hits`` (best first, lower score is better) and ``more``.

    Raises:
        ToolError: If the FTS5 expression is invalid.
    """
    limit = max(1, min(limit, MAX_SEARCH_RESULTS))
    params = (
        query,
        client,
        client,
        project,
        project,
        session_id,
        session_id,
        kind,
        kind,
        role,
        role,
        since,
        since,
        until,
        until,
        limit + 1,
    )
    conn = _connect(db, budget_s)
    try:
        try:
            rows = _run(conn, _SEARCH_SQL, params).fetchall()
        except ToolError as exc:
            # The SQL is fixed, so any other SQLite error comes from the MATCH
            # expression ("a-b" parses as a column filter, for example).
            if "time budget" in str(exc):
                raise
            raise ToolError(
                f"FTS5 query failed ({exc}). For literal text with punctuation,"
                ' use a double-quoted phrase, for example "loki-retention".'
            ) from exc
    finally:
        conn.close()
    columns = [
        "id",
        "client",
        "session_id",
        "agent_id",
        "project",
        "ts",
        "type",
        "role",
        "seq",
        "score",
        "snippet",
    ]
    hits = [dict(zip(columns, row, strict=True)) for row in rows[:limit]]
    return {"hits": hits, "more": len(rows) > limit}


def read(
    db: Path,
    *,
    event_id: int,
    before: int = 5,
    after: int = 10,
    budget_s: float = DEFAULT_BUDGET_S,
) -> dict[str, Any]:
    """Return the events around one event, from the same transcript file.

    Args:
        db: Path of the SQLite database file.
        event_id: The event id, from a search hit or a query.
        before: Events to include before it.
        after: Events to include after it.
        budget_s: Seconds the read may run.

    Returns:
        The session, project and ``events`` in file order, each with its text.

    Raises:
        ToolError: If no event has this id.
    """
    before = max(0, min(before, MAX_READ_EVENTS))
    after = max(0, min(after, MAX_READ_EVENTS - before))
    conn = _connect(db, budget_s)
    try:
        anchor = _run(
            conn,
            "SELECT source_id, seq, client, session_id, agent_id, project"
            " FROM events"
            " WHERE id = ?",
            (event_id,),
        ).fetchone()
        if anchor is None:
            raise ToolError(f"no event has id {event_id}")
        source_id, seq, client, session_id, agent_id, project = anchor
        rows = _run(
            conn,
            "SELECT id, seq, ts, type, role, tool, text FROM events"
            " WHERE source_id = ? AND seq BETWEEN ? AND ? ORDER BY seq",
            (source_id, seq - before, seq + after),
        ).fetchall()
    finally:
        conn.close()
    events: list[dict[str, Any]] = []
    for row_id, event_seq, ts, kind, role, tool, text in rows:
        clipped, truncated = _clip(text, MAX_EVENT_CHARS)
        events.append(
            {
                "id": row_id,
                "seq": event_seq,
                "ts": ts,
                "type": kind,
                "role": role,
                "tool": tool,
                "text": clipped,
                "truncated": truncated,
            }
        )
    return {
        "client": client,
        "session_id": session_id,
        "agent_id": agent_id,
        "project": project,
        "events": events,
    }


def query(
    db: Path,
    *,
    sql: str,
    max_rows: int = MAX_QUERY_ROWS,
    budget_s: float = DEFAULT_BUDGET_S,
) -> dict[str, Any]:
    """Run one read-only SELECT or WITH statement.

    Args:
        db: Path of the SQLite database file.
        sql: The statement.
        max_rows: Most rows to return, capped at ``MAX_QUERY_ROWS``.
        budget_s: Seconds the statement may run before it fails. A query over
            budget fails as a whole; it never returns a partial aggregate.

    Returns:
        ``columns``, ``rows``, ``more_rows`` and ``truncated_cells``.

    Raises:
        ToolError: If the SQL is invalid, writes, or runs over budget.
    """
    max_rows = max(1, min(max_rows, MAX_QUERY_ROWS))
    conn = _connect(db, budget_s)
    try:
        cursor = _run(conn, sql)
        try:
            fetched = cursor.fetchmany(max_rows + 1)
        except sqlite3.DatabaseError as exc:
            raise ToolError(
                "query exceeded its time budget; narrow it"
                if str(exc) == "interrupted"
                else f"SQLite error: {exc}"
            ) from exc
        columns = [d[0] for d in cursor.description or ()]
    finally:
        conn.close()
    truncated_cells = 0
    rows: list[list[Any]] = []
    for row in fetched[:max_rows]:
        out: list[Any] = []
        for value in row:
            if isinstance(value, bytes):
                value = f"<{len(value)} bytes>"
            if isinstance(value, str):
                value, cut = _clip(value, MAX_CELL_CHARS)
                truncated_cells += cut
            out.append(value)
        rows.append(out)
    return {
        "columns": columns,
        "rows": rows,
        "more_rows": len(fetched) > max_rows,
        "truncated_cells": truncated_cells,
    }


TABLE_DOCS = {
    "events": (
        "One row per stored transcript line. id, source_id, seq (line number in"
        " its file), client (claude-code or codex), session_id, agent_id (set"
        " for Claude Code subagent transcripts),"
        " project (working folder), ts (ISO-8601 UTC), type, role, tool"
        " (comma-separated names of the tools called), is_sidechain, uuid,"
        " parent_uuid,"
        " text (rendered searchable text, max 100000 chars), text_truncated,"
        " record (the verbatim JSON line; use json_extract)."
    ),
    "events_fts": (
        "FTS5 index over events.text (porter unicode61); rowid = events.id."
        " Use: events_fts MATCH '...', bm25(events_fts), snippet(...)."
    ),
    "sessions": (
        "View: session_id, client, project, title, first_ts, last_ts, events,"
        " subagents."
    ),
    "sources": (
        "One row per transcript file: client, path, session_id, agent_id, project,"
        " offset, next_seq, status."
    ),
}


def describe(
    db: Path,
    *,
    kind: str | None = None,
    budget_s: float = DEFAULT_BUDGET_S,
) -> dict[str, Any]:
    """Describe the tables and event types, or one event type in detail.

    Args:
        db: Path of the SQLite database file.
        kind: Event type to describe. None lists every type.
        budget_s: Seconds the description may run.

    Returns:
        With no type: ``tables``, ``types`` with counts, ``sessions``,
        ``events``, ``first_ts`` and ``last_ts``. With a type: ``count``,
        observed top-level ``fields`` with counts, and recent ``samples``.
    """
    conn = _connect(db, budget_s)
    try:
        if kind is None:
            types = _run(
                conn,
                "SELECT type, count(*) FROM events GROUP BY type ORDER BY 2 DESC",
            ).fetchall()
            sessions, total, first_ts, last_ts = _run(
                conn,
                "SELECT count(DISTINCT session_id), count(*), min(ts), max(ts)"
                " FROM events",
            ).fetchone()
            return {
                "tables": TABLE_DOCS,
                "types": [{"type": t, "count": n} for t, n in types],
                "sessions": sessions,
                "events": total,
                "first_ts": first_ts,
                "last_ts": last_ts,
            }
        count = _run(
            conn, "SELECT count(*) FROM events WHERE type = ?", (kind,)
        ).fetchone()[0]
        recent = _run(
            conn,
            "SELECT id, record FROM events WHERE type = ? ORDER BY id DESC LIMIT 200",
            (kind,),
        ).fetchall()
    finally:
        conn.close()
    fields: dict[str, int] = {}
    for _, record in recent:
        try:
            decoded = json.loads(record)
        except ValueError:
            continue
        if isinstance(decoded, dict):
            for key in cast("dict[str, object]", decoded):
                fields[key] = fields.get(key, 0) + 1
    samples: list[dict[str, Any]] = []
    for event_id, record in recent[:2]:
        clipped, truncated = _clip(record, MAX_SAMPLE_CHARS)
        samples.append(
            {"id": event_id, "type": kind, "record": clipped, "truncated": truncated}
        )
    return {"type": kind, "count": count, "fields": fields, "samples": samples}
