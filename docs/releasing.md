# Releasing

The project uses [Semantic Versioning](https://semver.org/spec/v2.0.0.html). A release is a `vX.Y.Z` git tag on `main`. The release workflow creates the GitHub release from that tag.

## Choose the version

| Change since the last release | Increment |
| --- | --- |
| A tool, tool input or database column is removed or changes meaning | Major |
| A new tool, tool input, column or setting | Minor |
| A bug fix, or a change with no effect on the interface | Patch |

Before 1.0.0, a breaking change increments the minor version.

## Release procedure

1. Pull the latest `main`.
2. Make a branch: `git switch -c release/vX.Y.Z`.
3. Run `uv run scripts/release.py prepare X.Y.Z`.
4. Run `uv lock` to update the project version in `uv.lock`.
5. Read the diff. Edit the new CHANGELOG.md section if it needs changes.
6. Commit with the message `Release vX.Y.Z` and open a pull request.
7. Merge the pull request when the checks pass. It needs no `skip-changelog` label, because it changes CHANGELOG.md.
8. Wait for CI on `main` to pass. Then pull `main` and tag the merge commit: `git tag -a vX.Y.Z -m vX.Y.Z`.
9. Push the tag: `git push origin vX.Y.Z`.

## What the release workflow does

The workflow starts when a `v*.*.*` tag arrives.

1. It checks that the tagged commit is on `main`.
2. It checks that the `CI OK` check passed on the tagged commit.
3. It runs `scripts/release.py check`, which fails unless the tag, `pyproject.toml`, `.claude-plugin/plugin.json`, `.codex-plugin/plugin.json` and CHANGELOG.md agree.
4. It creates the GitHub release, with the CHANGELOG.md section as the release notes.

If a step fails, no release is made. Delete the tag (`git push origin :refs/tags/vX.Y.Z`), fix the cause on `main`, and tag again.

## How users get the release

Users add the marketplace in `.claude-plugin/marketplace.json` on `main`. Claude Code and Codex both read this file. Its plugin entry names a release tag in `source.ref`. The agents install the plugin from that tag, so commits on `main` that are not in a release do not reach users.

`scripts/release.py prepare` sets `source.ref` to the new tag and sets the version in both plugin manifests. The agents use that version to find updates. Claude Code users get the release when they run `/plugin update log-memory`, or when Claude Code refreshes the marketplace. Codex users get it when they run `codex plugin marketplace upgrade`.

Between step 7 and step 9, `source.ref` names a tag that does not exist yet, and new installs fail. Push the tag directly after the merge.
