# Contributing

## Set up

1. Install [uv](https://docs.astral.sh/uv/) and Node.js 22 or later.
2. Clone the repository.
3. Run `uv sync` to install the Python tools.
4. Run `npm ci` to install Claude Code for the plugin manifest check.

## Project layout

| Path | Contents |
| --- | --- |
| `.claude-plugin/` | The Claude Code plugin manifest and the marketplace. Codex also reads the marketplace. |
| `.codex-plugin/` | The Codex plugin manifest. |
| `src/log_memory/server.py` | The MCP server: the tools, their schemas and the server instructions. |
| `src/log_memory/clients.py` | The transcript layout of each agent client. |
| `src/log_memory/` | The indexer, the schema and the tools. |
| `tests/unit/` | Python tests (pytest). |
| `scripts/release.py` | Release helper. Read [docs/releasing.md](docs/releasing.md). |

## Checks

Run all checks before you open a pull request. CI runs the same checks.

```bash
uv run ruff check .
uv run ruff format --check .
uv run ty check
uv run pytest
npm run validate
```

The unit tests do not start an agent. If you change the server or a manifest, run one session in each agent:

1. Run `claude -p --plugin-dir . "search the log for <a word>"`.
2. Install the plugin in Codex from a local marketplace, then run `codex exec "search the log for <a word>"`.

Set `LOG_MEMORY_DB` to a test path first, so that the session does not change your own log.

## Tests

Write the test first, and make sure that it fails. Then write the code. Test behaviour that a user or an agent depends on. Do not mock SQLite. Use a real database in `tmp_path`.

## Pull requests

1. Make a branch from `main`.
2. Add an entry under `[Unreleased]` in [CHANGELOG.md](CHANGELOG.md), in the [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) format.
3. Open a pull request to `main`.

If a change has no effect on users (for example, a CI change or a typo fix), add the `skip-changelog` label instead of a changelog entry. A pull request merges only when all required checks pass.
