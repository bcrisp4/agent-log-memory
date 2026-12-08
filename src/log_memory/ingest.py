"""Incremental ingestion of Claude Code JSONL transcripts into the event log.

Each transcript file has a saved byte offset. A sync reads only bytes past the
offset, stores each complete line verbatim, and moves the offset in the same
transaction, so a crash never stores a line twice or skips one.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, cast

from log_memory.render import render
from log_memory.store import open_writer

if TYPE_CHECKING:
    import sqlite3
    from collections.abc import Generator
    from pathlib import Path

# Client bookkeeping rows: request payloads that repeat the conversation, and
# UI or billing state. They are about 40% of transcript bytes and hold nothing
# a memory question needs.
EXCLUDED_TYPES = frozenset(
    {
        "api-request",
        "api-request-blob",
        "api-request-route",
        "api-request-shape",
        "atis-latch",
        "cost-state",
        "data-flow-incomplete",
        "data-flow-records",
        "denial-counts",
        "file-history-delta",
        "file-history-snapshot",
    }
)

MAX_TEXT_CHARS = 100_000
BATCH_LINES = 2000
# Each batch commits well inside the 5 s busy timeout of other writers.
BATCH_BYTES = 8 * 1024 * 1024


@dataclass(frozen=True)
class SyncResult:
    """What one sync did.

    Attributes:
        files: Transcript files seen.
        events: Events stored by this sync.
        malformed: Lines that were not a JSON object, skipped.
        complete: False when the time budget stopped the sync early.
        skipped: Why the sync did nothing, or None.
        errors: Files that could not be read, with the reason.
    """

    files: int = 0
    events: int = 0
    malformed: int = 0
    complete: bool = True
    skipped: str | None = None
    errors: tuple[str, ...] = ()


def lock_path(db: Path) -> Path:
    """Return the lock file that serialises syncs for ``db``."""
    return db.with_name(db.name + ".sync-lock")


@contextlib.contextmanager
def _sync_lock(db: Path) -> Generator[bool]:
    db.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with lock_path(db).open("w") as handle:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True


def _identity(path: Path) -> tuple[str, str | None]:
    # Main transcript: <project>/<session>.jsonl
    # Subagent:        <project>/<session>/subagents/agent-<id>.jsonl
    if path.parent.name == "subagents":
        return path.parents[1].name, path.stem.removeprefix("agent-")
    return path.stem, None


@dataclass
class _Source:
    id: int
    offset: int
    next_seq: int
    project: str | None


def _source(conn: sqlite3.Connection, path: Path) -> _Source:
    row = conn.execute(
        "SELECT id, offset, next_seq, project FROM sources WHERE path = ?",
        (str(path),),
    ).fetchone()
    if row is not None:
        return _Source(*row)
    session_id, agent_id = _identity(path)
    cursor = conn.execute(
        "INSERT INTO sources (path, session_id, agent_id) VALUES (?, ?, ?)",
        (str(path), session_id, agent_id),
    )
    return _Source(cast("int", cursor.lastrowid), 0, 0, None)


def _tool_names(record: dict[str, Any]) -> str | None:
    message = record.get("message")
    if not isinstance(message, dict):
        return None
    content = cast("dict[str, object]", message).get("content")
    if not isinstance(content, list):
        return None
    names = [
        str(cast("dict[str, object]", b).get("name"))
        for b in cast("list[object]", content)
        if isinstance(b, dict)
        and cast("dict[str, object]", b).get("type") == "tool_use"
    ]
    return ",".join(names) or None


def _role(record: dict[str, Any]) -> str | None:
    message = record.get("message")
    if isinstance(message, dict):
        role = cast("dict[str, object]", message).get("role")
        return role if isinstance(role, str) else None
    return None


def _ingest_batch(
    conn: sqlite3.Connection, path: Path, size: int
) -> tuple[int, int, bool]:
    """Store up to one batch of new lines from ``path``.

    Returns:
        Events stored, malformed lines, and whether the file is fully read.
    """
    conn.execute("BEGIN IMMEDIATE")
    try:
        source = _source(conn, path)
        if size < source.offset:
            conn.execute(
                "UPDATE sources SET status = 'shrank; not re-read' WHERE id = ?",
                (source.id,),
            )
            conn.execute("COMMIT")
            return 0, 0, True
        session_id, agent_id = _identity(path)
        stored = malformed = lines = 0
        offset, seq, project = source.offset, source.next_seq, source.project
        done = True
        with path.open("rb") as handle:
            handle.seek(offset)
            while True:
                if lines >= BATCH_LINES or offset - source.offset >= BATCH_BYTES:
                    done = False
                    break
                raw = handle.readline()
                if not raw.endswith(b"\n"):
                    break  # EOF, or a line the writer has not finished
                offset += len(raw)
                lines += 1
                seq += 1
                try:
                    decoded: object = json.loads(raw)
                except ValueError:
                    malformed += 1
                    continue
                if not isinstance(decoded, dict):
                    malformed += 1
                    continue
                record = cast("dict[str, Any]", decoded)
                cwd = record.get("cwd")
                if isinstance(cwd, str):
                    project = cwd
                kind = str(record.get("type", ""))
                if kind in EXCLUDED_TYPES:
                    continue
                text = render(record)
                conn.execute(
                    "INSERT INTO events (source_id, seq, session_id, agent_id,"
                    " project, ts, type, role, tool, is_sidechain, uuid,"
                    " parent_uuid, text, text_truncated, record)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        source.id,
                        seq - 1,
                        str(record.get("sessionId") or session_id),
                        agent_id,
                        project,
                        record.get("timestamp"),
                        kind,
                        _role(record),
                        _tool_names(record),
                        int(bool(record.get("isSidechain"))),
                        record.get("uuid"),
                        record.get("parentUuid"),
                        text[:MAX_TEXT_CHARS],
                        int(len(text) > MAX_TEXT_CHARS),
                        raw.decode("utf-8", errors="replace").rstrip("\n"),
                    ),
                )
                stored += 1
        conn.execute(
            "UPDATE sources SET offset = ?, next_seq = ?, project = ?, status = NULL"
            " WHERE id = ?",
            (offset, seq, project, source.id),
        )
        conn.execute("COMMIT")
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    return stored, malformed, done


def sync(db: Path, projects: Path, budget_s: float | None = None) -> SyncResult:
    """Bring the event log up to date with the transcripts under ``projects``.

    Only one sync runs at a time. A sync that finds another one running returns
    at once with ``skipped`` set, because the running one covers the same files.

    Args:
        db: Path of the SQLite database file.
        projects: Root folder of transcripts, normally ``~/.claude/projects``.
        budget_s: Seconds to spend before returning with ``complete=False``.
            None means no limit.

    Returns:
        Counts of what this sync stored.
    """
    deadline = None if budget_s is None else time.monotonic() + budget_s
    with _sync_lock(db) as acquired:
        if not acquired:
            return SyncResult(skipped="another sync is running")
        conn = open_writer(db)
        try:
            offsets = dict(conn.execute("SELECT path, offset FROM sources"))
            files = sorted(projects.rglob("*.jsonl"))
            events = malformed = 0
            errors: list[str] = []
            complete = True
            for path in files:
                try:
                    size = path.stat().st_size
                except OSError as exc:
                    errors.append(f"{path}: {exc}")
                    continue
                if offsets.get(str(path)) == size:
                    continue
                done = False
                while not done:
                    if deadline is not None and time.monotonic() >= deadline:
                        complete = False
                        break
                    try:
                        stored, bad, done = _ingest_batch(conn, path, size)
                    except OSError as exc:
                        errors.append(f"{path}: {exc}")
                        break
                    events += stored
                    malformed += bad
                if not complete:
                    break
            if events:
                conn.execute("PRAGMA optimize")
            return SyncResult(
                files=len(files),
                events=events,
                malformed=malformed,
                complete=complete,
                errors=tuple(errors),
            )
        finally:
            conn.close()
