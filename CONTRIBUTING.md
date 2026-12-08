# Contributing

## Set up

1. Install [uv](https://docs.astral.sh/uv/) and Node.js 22 or later.
2. Clone the repository.
3. Run `uv sync` to install the Python tools.
4. Run `npm ci` to install Claude Code for the mod checks.

## Project layout

| Path | Contents |
| --- | --- |
| `hooks/register.ts` | The mod. It registers the tools, the prompt section and `/log-sync`. |
| `src/log_memory/` | The Python helper that the mod runs through `uv run log-memory`. |
| `tests/unit/` | Python tests (pytest). |
| `tests/mod/` | Mod tests (`claude plugin test`). |
| `scripts/release.py` | Release helper. Read [docs/releasing.md](docs/releasing.md). |

## Checks

Run all checks before you open a pull request. CI runs the same checks.

```bash
uv run ruff check .
uv run ruff format --check .
uv run ty check
uv run pytest
npm run validate
npm run test:mod
```

To type-check `hooks/register.ts`, load the mod once in Claude Code. Claude Code then writes the API types to `.claude-plugin/types/`. Then run `npx -p typescript tsc -p .`.

## Tests

Write the test first, and make sure that it fails. Then write the code. Test behaviour that a user or the mod depends on. Do not mock SQLite. Use a real database in `tmp_path`.

## Pull requests

1. Make a branch from `main`.
2. Add an entry under `[Unreleased]` in [CHANGELOG.md](CHANGELOG.md), in the [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) format.
3. Open a pull request to `main`.

If a change has no effect on users (for example, a CI change or a typo fix), add the `skip-changelog` label instead of a changelog entry. A pull request merges only when all required checks pass.
