# log-memory

An MCP server (`src/log_memory/`) that Claude Code and Codex run as a plugin through uv. Read [CONTRIBUTING.md](CONTRIBUTING.md) first.

## Before you change

| Change | Read first | Reason |
| --- | --- | --- |
| SQL access in `store.py` or `tools.py` | `_authorize` in `src/log_memory/store.py`, [SECURITY.md](SECURITY.md) | The authorizer is the security boundary for agent SQL. |
| Schema in `store.py` | `SCHEMA`, `SCHEMA_VERSION` and `ingest.py` | Users keep the database across upgrades. A schema change needs a migration and a new `SCHEMA_VERSION`. The change is breaking for SQL that agents write. |
| Tool names or inputs | `TOOLS` and `_HANDLERS` in `src/log_memory/server.py` | The two must agree. A change is breaking (see [docs/releasing.md](docs/releasing.md)). |
| A transcript format | `src/log_memory/clients.py`, and real transcripts of the agent | The agents change their formats without notice. Fixtures copy real lines. |
| A plugin manifest | Both `.claude-plugin/plugin.json` and `.codex-plugin/plugin.json` | Codex does not expand `${CLAUDE_PLUGIN_ROOT}`. It resolves a relative `cwd` against the plugin root. |
| Workflows or rulesets | [docs/repository-setup.md](docs/repository-setup.md) | Required check names in `scripts/setup-github.sh` must match the job names. |

## After you change

| Change | Run |
| --- | --- |
| Python | `uv run ruff check . && uv run ruff format --check . && uv run ty check && uv run pytest` |
| The server or a manifest | `npm run validate`, then one session in each agent (see [CONTRIBUTING.md](CONTRIBUTING.md#checks)) with `LOG_MEMORY_DB` set to a test path |
| Workflows | `uvx zizmor .github/workflows` and `uvx --from actionlint-py actionlint` |
| Anything users see | Add an entry under `[Unreleased]` in CHANGELOG.md |

Do not add `# noqa`, `# type: ignore` or `# ty: ignore`. Fix the cause. The unit tests do not start an agent, so test a server change in a real session of each agent.
