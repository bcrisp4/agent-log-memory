"""Release helper: prepare a version bump, or check a tag before a release.

Usage:
    uv run scripts/release.py prepare X.Y.Z
    uv run scripts/release.py check vX.Y.Z   # prints the release notes

``prepare`` moves the ``[Unreleased]`` entries of CHANGELOG.md under a new
version heading, updates the link references, sets the version in
pyproject.toml and both plugin manifests, and points the marketplace entry
at the new tag. ``check`` fails unless the tag, the versions, the marketplace
ref and a CHANGELOG.md section agree.
"""

from __future__ import annotations

import json
import re
import sys
from datetime import UTC, date, datetime
from pathlib import Path

REPO_URL = "https://github.com/bcrisp4/agent-log-memory"
# Claude Code reads the first, Codex the second. Both carry the version.
PLUGIN_MANIFESTS = (".claude-plugin/plugin.json", ".codex-plugin/plugin.json")
SEMVER = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")
SECTION = re.compile(
    r"^## \[(?P<name>[^\]]+)\](?: - \d{4}-\d{2}-\d{2})?$", re.MULTILINE
)
PROJECT_VERSION = re.compile(
    r'(?ms)^(\[project\]\n(?:(?!^\[).)*?^version = ")([^"]+)(")'
)


class ReleaseError(Exception):
    """The release cannot go ahead. The message says why."""


def _parse(version: str) -> tuple[int, int, int]:
    match = SEMVER.match(version)
    if match is None:
        raise ReleaseError(f"{version!r} is not a X.Y.Z version")
    major, minor, patch = (int(part) for part in match.groups())
    return major, minor, patch


def _sections(changelog: str) -> list[tuple[str, int, int]]:
    """Return (name, body start, body end) for each ``## [name]`` section."""
    heads = list(SECTION.finditer(changelog))
    links = changelog.find("\n[unreleased]:")
    end_of_last = links + 1 if links != -1 else len(changelog)
    found: list[tuple[str, int, int]] = []
    for index, head in enumerate(heads):
        end = heads[index + 1].start() if index + 1 < len(heads) else end_of_last
        found.append((head["name"], head.end() + 1, end))
    return found


def _project_version(pyproject: str) -> str:
    match = PROJECT_VERSION.search(pyproject)
    if match is None:
        raise ReleaseError("pyproject.toml has no [project] version")
    return str(match.group(2))


def prepare(root: Path, version: str, today: date | None = None) -> None:
    """Move the unreleased changelog entries under ``version`` and bump versions.

    Args:
        root: Repository root.
        version: The new X.Y.Z version.
        today: The release date. None uses today's UTC date.

    Raises:
        ReleaseError: If the version does not increase or nothing is unreleased.
    """
    _parse(version)
    changelog_path = root / "CHANGELOG.md"
    pyproject_path = root / "pyproject.toml"
    marketplace_path = root / ".claude-plugin/marketplace.json"
    changelog = changelog_path.read_text()
    pyproject = pyproject_path.read_text()
    current = _project_version(pyproject)

    sections = _sections(changelog)
    released = [name for name, _, _ in sections if name != "Unreleased"]
    previous = released[0] if released else None
    # The first release keeps the version the project starts with.
    first_release = previous is None and version == current
    if not first_release and _parse(version) <= _parse(current):
        raise ReleaseError(f"{version} must be greater than {current}")
    unreleased = next((s for s in sections if s[0] == "Unreleased"), None)
    if unreleased is None:
        raise ReleaseError("CHANGELOG.md has no [Unreleased] section")
    _, start, end = unreleased
    body = changelog[start:end].strip("\n")
    if not body:
        raise ReleaseError("the [Unreleased] section has no entries")

    day = (today or datetime.now(tz=UTC).date()).isoformat()
    changelog = (
        changelog[:start] + f"\n## [{version}] - {day}\n\n{body}\n\n" + changelog[end:]
    )
    link = (
        f"[{version}]: {REPO_URL}/compare/v{previous}...v{version}"
        if previous is not None
        else f"[{version}]: {REPO_URL}/releases/tag/v{version}"
    )
    changelog = re.sub(
        r"^\[unreleased\]: .*$",
        f"[unreleased]: {REPO_URL}/compare/v{version}...HEAD\n{link}",
        changelog,
        count=1,
        flags=re.MULTILINE,
    )
    changelog_path.write_text(changelog)
    pyproject_path.write_text(
        PROJECT_VERSION.sub(rf"\g<1>{version}\g<3>", pyproject, count=1)
    )
    for manifest in PLUGIN_MANIFESTS:
        plugin_path = root / manifest
        plugin = json.loads(plugin_path.read_text())
        plugin["version"] = version
        plugin_path.write_text(json.dumps(plugin, indent=2) + "\n")
    # Users install from the marketplace on main. Its entry names the release
    # tag, so unreleased commits on main never reach them.
    marketplace = json.loads(marketplace_path.read_text())
    for entry in marketplace["plugins"]:
        entry["source"]["ref"] = f"v{version}"
    marketplace_path.write_text(json.dumps(marketplace, indent=2) + "\n")


def check(root: Path, tag: str) -> str:
    """Check that ``tag`` matches the versions and the changelog.

    Args:
        root: Repository root.
        tag: The git tag, ``vX.Y.Z``.

    Returns:
        The changelog section for the version, to use as release notes.

    Raises:
        ReleaseError: If the tag, the versions and the changelog disagree.
    """
    if not tag.startswith("v"):
        raise ReleaseError(f"tag {tag!r} must look like vX.Y.Z")
    version = tag[1:]
    _parse(version)
    pyproject = _project_version((root / "pyproject.toml").read_text())
    if pyproject != version:
        raise ReleaseError(f"tag {tag} does not match pyproject.toml ({pyproject})")
    for manifest in PLUGIN_MANIFESTS:
        plugin = json.loads((root / manifest).read_text())["version"]
        if plugin != version:
            raise ReleaseError(f"tag {tag} does not match {manifest} ({plugin})")
    marketplace = json.loads((root / ".claude-plugin/marketplace.json").read_text())
    refs = {entry["source"].get("ref") for entry in marketplace["plugins"]}
    if refs != {tag}:
        raise ReleaseError(
            f"marketplace.json refs {sorted(map(str, refs))} are not {tag}"
        )
    changelog = (root / "CHANGELOG.md").read_text()
    for name, start, end in _sections(changelog):
        if name == version:
            notes = changelog[start:end].strip("\n")
            if notes:
                return notes + "\n"
    raise ReleaseError(f"CHANGELOG.md has no section with entries for {version}")


def main(argv: list[str]) -> int:
    """Run ``prepare`` or ``check`` from the command line."""
    root = Path(__file__).resolve().parent.parent
    try:
        match argv:
            case ["prepare", version]:
                prepare(root, version)
                sys.stdout.write(
                    f"Prepared {version}. Run `uv lock`, then open a PR.\n"
                )
            case ["check", tag]:
                sys.stdout.write(check(root, tag))
            case _:
                sys.stderr.write(__doc__ or "")
                return 2
    except ReleaseError as exc:
        sys.stderr.write(f"release: {exc}\n")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
