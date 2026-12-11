"""Tests for the release helper that bumps versions and checks a tag."""

from __future__ import annotations

import json
import runpy
from datetime import date
from typing import TYPE_CHECKING, Any

import pytest

if TYPE_CHECKING:
    from pathlib import Path

release: dict[str, Any] = runpy.run_path("scripts/release.py")
prepare = release["prepare"]
check = release["check"]
ReleaseError = release["ReleaseError"]

URL = "https://github.com/bcrisp4/agent-log-memory"

FIRST_CHANGELOG = f"""# Changelog

Intro text.

## [Unreleased]

### Added

- First feature.

[unreleased]: {URL}/commits/main
"""


def make_repo(
    tmp_path: Path, changelog: str = FIRST_CHANGELOG, version: str = "0.1.0"
) -> Path:
    (tmp_path / "CHANGELOG.md").write_text(changelog)
    (tmp_path / "pyproject.toml").write_text(
        f'[project]\nname = "log-memory"\nversion = "{version}"\n\n'
        '[tool.x]\nversion = "9.9.9"\n'
    )
    for manifest in (".claude-plugin/plugin.json", ".codex-plugin/plugin.json"):
        (tmp_path / manifest).parent.mkdir()
        (tmp_path / manifest).write_text(
            json.dumps({"name": "log-memory", "version": version}) + "\n"
        )
    source = {"source": "url", "url": f"{URL}.git", "ref": f"v{version}"}
    (tmp_path / ".claude-plugin/marketplace.json").write_text(
        json.dumps(
            {
                "name": "log-memory",
                "plugins": [{"name": "log-memory", "source": source}],
            }
        )
    )
    return tmp_path


class TestPrepare:
    def test_moves_unreleased_entries_under_the_new_version(
        self, tmp_path: Path
    ) -> None:
        root = make_repo(tmp_path)

        prepare(root, "0.1.0", today=date(2026, 12, 8))

        assert (
            (root / "CHANGELOG.md").read_text()
            == f"""# Changelog

Intro text.

## [Unreleased]

## [0.1.0] - 2026-12-08

### Added

- First feature.

[unreleased]: {URL}/compare/v0.1.0...HEAD
[0.1.0]: {URL}/releases/tag/v0.1.0
"""
        )

    def test_links_a_later_version_to_a_compare_view_and_bumps_versions(
        self, tmp_path: Path
    ) -> None:
        changelog = f"""# Changelog

## [Unreleased]

### Fixed

- A bug.

## [0.1.0] - 2026-12-08

- First.

[unreleased]: {URL}/compare/v0.1.0...HEAD
[0.1.0]: {URL}/releases/tag/v0.1.0
"""
        root = make_repo(tmp_path, changelog)

        prepare(root, "0.2.0", today=date(2026, 12, 20))

        text = (root / "CHANGELOG.md").read_text()
        assert "## [Unreleased]\n\n## [0.2.0] - 2026-12-20\n\n### Fixed" in text
        assert f"[unreleased]: {URL}/compare/v0.2.0...HEAD\n" in text
        assert f"[0.2.0]: {URL}/compare/v0.1.0...v0.2.0\n" in text
        assert 'version = "0.2.0"' in (root / "pyproject.toml").read_text()
        assert 'version = "9.9.9"' in (root / "pyproject.toml").read_text()
        for manifest in (".claude-plugin/plugin.json", ".codex-plugin/plugin.json"):
            assert json.loads((root / manifest).read_text())["version"] == "0.2.0"
        marketplace = json.loads((root / ".claude-plugin/marketplace.json").read_text())
        assert marketplace["plugins"][0]["source"]["ref"] == "v0.2.0"

    def test_refuses_an_empty_unreleased_section(self, tmp_path: Path) -> None:
        root = make_repo(
            tmp_path, FIRST_CHANGELOG.replace("### Added\n\n- First feature.\n\n", "")
        )

        with pytest.raises(ReleaseError, match="no entries"):
            prepare(root, "0.2.0", today=date(2026, 12, 8))

    def test_refuses_a_version_that_does_not_increase(self, tmp_path: Path) -> None:
        root = make_repo(tmp_path, version="0.3.0")

        with pytest.raises(ReleaseError, match=r"greater than 0\.3\.0"):
            prepare(root, "0.2.0", today=date(2026, 12, 8))


class TestCheck:
    def test_returns_the_release_notes_for_a_matching_tag(self, tmp_path: Path) -> None:
        root = make_repo(tmp_path)
        prepare(root, "0.1.0", today=date(2026, 12, 8))

        notes = check(root, "v0.1.0")

        assert notes == "### Added\n\n- First feature.\n"

    @pytest.mark.parametrize(
        ("tag", "message"),
        [("v0.2.0", "does not match"), ("0.1.0", "vX.Y.Z")],
        ids=["wrong-version", "no-v-prefix"],
    )
    def test_rejects_a_tag_that_does_not_match(
        self, tmp_path: Path, tag: str, message: str
    ) -> None:
        root = make_repo(tmp_path)
        prepare(root, "0.1.0", today=date(2026, 12, 8))

        with pytest.raises(ReleaseError, match=message):
            check(root, tag)

    def test_rejects_a_version_with_no_changelog_section(self, tmp_path: Path) -> None:
        root = make_repo(tmp_path)

        with pytest.raises(ReleaseError, match="no section"):
            check(root, "v0.1.0")

    def test_rejects_a_codex_manifest_with_another_version(
        self, tmp_path: Path
    ) -> None:
        root = make_repo(tmp_path)
        prepare(root, "0.1.0", today=date(2026, 12, 8))
        path = root / ".codex-plugin/plugin.json"
        path.write_text(path.read_text().replace("0.1.0", "0.0.9"))

        with pytest.raises(ReleaseError, match="codex-plugin"):
            check(root, "v0.1.0")

    def test_rejects_a_marketplace_ref_that_is_not_the_tag(
        self, tmp_path: Path
    ) -> None:
        root = make_repo(tmp_path)
        prepare(root, "0.1.0", today=date(2026, 12, 8))
        path = root / ".claude-plugin/marketplace.json"
        path.write_text(path.read_text().replace("v0.1.0", "v0.0.9"))

        with pytest.raises(ReleaseError, match="marketplace"):
            check(root, "v0.1.0")
