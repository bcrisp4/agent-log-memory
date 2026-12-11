"""Incremental ingestion of agent JSONL transcripts into the event log.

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
from pathlib import Path
from typing import TYPE_CHECKING, Any, cast

from log_memory.store import open_writer

if TYPE_CHECKING:
    import sqlite3
    from collections.abc import Generator, Sequence

    from log_memory.clients import Client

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


@dataclass
class _Source:
    id: int
    offset: int
    next_seq: int
    project: str | None


def _source(conn: sqlite3.Connection, client: Client, path: Path) -> _Source:
    row = conn.execute(
        "SELECT id, offset, next_seq, project FROM sources WHERE path = ?",
        (str(path),),
    ).fetchone()
    if row is not None:
        return _Source(*row)
    if client.relink_moved:
        for source_id, old_path in conn.execute(
            "SELECT id, path FROM sources WHERE client = ? AND path LIKE ?",
            (client.name, "%/" + path.name),
        ).fetchall():
            if Path(old_path).name == path.name and not Path(old_path).exists():
                conn.execute(
                    "UPDATE sources SET path = ? WHERE id = ?", (str(path), source_id)
                )
                return _Source(
                    *conn.execute(
                        "SELECT id, offset, next_seq, project FROM sources"
                        " WHERE id = ?",
                        (source_id,),
                    ).fetchone()
                )
    session_id, agent_id = client.identity(path)
    cursor = conn.execute(
        "INSERT INTO sources (client, path, session_id, agent_id) VALUES (?, ?, ?, ?)",
        (client.name, str(path), session_id, agent_id),
    )
    return _Source(cast("int", cursor.lastrowid), 0, 0, None)


def _ingest_batch(
    conn: sqlite3.Connection, client: Client, path: Path, size: int
) -> tuple[int, int, bool]:
    """Store up to one batch of new lines from ``path``.

    Returns:
        Events stored, malformed lines, and whether the file is fully read.
    """
    conn.execute("BEGIN IMMEDIATE")
    try:
        source = _source(conn, client, path)
        if size < source.offset:
            conn.execute(
                "UPDATE sources SET status = 'shrank; not re-read' WHERE id = ?",
                (source.id,),
            )
            conn.execute("COMMIT")
            return 0, 0, True
        session_id, agent_id = client.identity(path)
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
                cwd = client.cwd(record)
                if cwd is not None:
                    project = cwd
                parsed = client.parse(record)
                if parsed.type in client.excluded:
                    continue
                text = parsed.text
                conn.execute(
                    "INSERT INTO events (source_id, seq, client, session_id,"
                    " agent_id, project, ts, type, role, tool, is_sidechain, uuid,"
                    " parent_uuid, text, text_truncated, record)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (
                        source.id,
                        seq - 1,
                        client.name,
                        parsed.session_id or session_id,
                        agent_id,
                        project,
                        parsed.ts,
                        parsed.type,
                        parsed.role,
                        parsed.tool,
                        int(parsed.is_sidechain),
                        parsed.uuid,
                        parsed.parent_uuid,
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


def sync(
    db: Path, clients: Sequence[Client], budget_s: float | None = None
) -> SyncResult:
    """Bring the event log up to date with the transcripts of ``clients``.

    Only one sync runs at a time. A sync that finds another one running returns
    at once with ``skipped`` set, because the running one covers the same files.

    Args:
        db: Path of the SQLite database file.
        clients: The agent clients whose transcripts to read.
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
            files = [
                (client, path)
                for client in clients
                for root in client.roots
                for path in sorted(root.rglob(client.pattern))
            ]
            events = malformed = 0
            errors: list[str] = []
            complete = True
            for client, path in files:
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
                        stored, bad, done = _ingest_batch(conn, client, path, size)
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
