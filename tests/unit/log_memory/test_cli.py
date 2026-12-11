"""Tests for the command-line entry point."""

from __future__ import annotations

import io
import json
from typing import TYPE_CHECKING

from log_memory.cli import default_db, main

from .conftest import codex_message, user_text

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


class TestSync:
    def test_sync_reads_both_clients_and_reports_counts(
        self,
        db: Path,
        projects: Path,
        codex_home: Path,
        write_transcript: Callable[..., Path],
        write_rollout: Callable[..., Path],
    ) -> None:
        write_transcript([user_text("one"), user_text("two")])
        write_rollout([codex_message("user", "three")])
        out = io.StringIO()

        main(
            [
                "--db",
                str(db),
                "--claude-dir",
                str(projects.parent),
                "--codex-dir",
                str(codex_home),
                "sync",
            ],
            stdout=out,
        )

        reply = json.loads(out.getvalue())
        assert reply["files"] == 2
        assert reply["events"] == 3
        assert reply["complete"] is True


class TestDefaultDb:
    def test_moves_a_log_from_before_0_2_0(self, tmp_path: Path) -> None:
        old = tmp_path / "claude-log-memory"
        old.mkdir()
        (old / "log.sqlite").write_text("old log")
        new = tmp_path / "agent-log-memory"

        path = default_db(new, old)

        assert path == new / "log.sqlite"
        assert path.read_text() == "old log"
        assert not old.exists()

    def test_leaves_both_folders_when_the_new_one_exists(self, tmp_path: Path) -> None:
        old = tmp_path / "claude-log-memory"
        old.mkdir()
        new = tmp_path / "agent-log-memory"
        new.mkdir()

        assert default_db(new, old) == new / "log.sqlite"
        assert old.exists()
