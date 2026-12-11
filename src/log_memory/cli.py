"""Command-line entry point: the MCP server and a manual sync.

Usage: ``log-memory [--db PATH] [--claude-dir PATH] [--codex-dir PATH] COMMAND``.

- ``mcp`` serves the log tools over stdio. It starts a full sync in the
  background, so the first session after an install backfills the log.
- ``sync`` indexes new transcript lines and writes the counts as JSON.
"""

from __future__ import annotations

import argparse
import dataclasses
import json
import os
import sys
import threading
from importlib.metadata import version
from pathlib import Path
from typing import TYPE_CHECKING, TextIO, cast

import anyio
from mcp.server.stdio import stdio_server

from log_memory.clients import Client, claude_code, codex
from log_memory.ingest import sync
from log_memory.server import build_server

if TYPE_CHECKING:
    from collections.abc import Sequence

DATA_DIR = Path.home() / ".local/share/agent-log-memory"
# Releases before 0.2.0 kept the log here. The first run moves it.
OLD_DATA_DIR = Path.home() / ".local/share/claude-log-memory"
DB_NAME = "log.sqlite"


def default_db(data_dir: Path = DATA_DIR, old_data_dir: Path = OLD_DATA_DIR) -> Path:
    """Return the default database path, after moving a pre-0.2.0 log there.

    Args:
        data_dir: The data folder.
        old_data_dir: The data folder of releases before 0.2.0.

    Returns:
        ``<data_dir>/log.sqlite``.
    """
    if not data_dir.exists() and old_data_dir.exists():
        data_dir.parent.mkdir(parents=True, exist_ok=True)
        old_data_dir.rename(data_dir)
    return data_dir / DB_NAME


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="log-memory",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    db = os.environ.get("LOG_MEMORY_DB") or None
    parser.add_argument(
        "--db",
        type=Path,
        default=None if db is None else Path(db),
        help="log database (default: $LOG_MEMORY_DB, else"
        " ~/.local/share/agent-log-memory/log.sqlite)",
    )
    parser.add_argument(
        "--claude-dir",
        type=Path,
        default=Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude"),
        help="Claude Code folder (default: $CLAUDE_CONFIG_DIR, else ~/.claude)",
    )
    parser.add_argument(
        "--codex-dir",
        type=Path,
        default=Path(os.environ.get("CODEX_HOME") or Path.home() / ".codex"),
        help="Codex folder (default: $CODEX_HOME, else ~/.codex)",
    )
    parser.add_argument("command", choices=["mcp", "sync"])
    parser.add_argument(
        "--budget", type=float, default=None, help="sync: seconds before stopping"
    )
    return parser


async def _serve(db: Path, clients: Sequence[Client]) -> None:
    server = build_server(db, clients, version("log-memory"))
    async with stdio_server() as (read_stream, write_stream):
        await server.run(
            read_stream, write_stream, server.create_initialization_options()
        )


def main(argv: Sequence[str] | None = None, stdout: TextIO = sys.stdout) -> int:
    """Run one command.

    Args:
        argv: Arguments without the program name. None reads ``sys.argv``.
        stdout: Destination of the ``sync`` reply.

    Returns:
        The process exit code.
    """
    args = _parser().parse_args(argv)
    db = cast("Path | None", args.db) or default_db()
    clients = (claude_code(args.claude_dir), codex(args.codex_dir))
    if args.command == "sync":
        result = sync(db, clients, budget_s=args.budget)
        json.dump(dataclasses.asdict(result), stdout)
        stdout.write("\n")
        return 0
    # Catch up after time away, and backfill on first run, without holding up
    # the agent. A daemon thread dies with the server; each batch is its own
    # transaction, so a sync cut short loses nothing.
    threading.Thread(target=sync, args=(db, clients), daemon=True).start()
    anyio.run(_serve, db, clients)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
