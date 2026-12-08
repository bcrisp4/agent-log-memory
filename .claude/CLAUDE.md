# log-memory

A Claude Code mod (`hooks/register.ts`) that runs a Python helper (`src/log_memory/`) through uv. Read [CONTRIBUTING.md](../CONTRIBUTING.md) first.

## Before you change

| Change | Read first | Reason |
| --- | --- | --- |
| SQL access in `store.py` or `tools.py` | `_authorize` in `src/log_memory/store.py`, [SECURITY.md](../SECURITY.md) | The authorizer is the security boundary for agent SQL. |
| Schema in `store.py` | `SCHEMA` and `ingest.py` | Users keep the database across upgrades. A schema change needs a migration, and the change is breaking for SQL that agents write. |
| Tool names or inputs | `TOOLS` in `hooks/register.ts`, `_TOOLS` in `cli.py` | The two lists must agree. A change is breaking (see [docs/releasing.md](../docs/releasing.md)). |
| Workflows or rulesets | [docs/repository-setup.md](../docs/repository-setup.md) | Required check names in `scripts/setup-github.sh` must match the job names. |

## After you change

| Change | Run |
| --- | --- |
| Python | `uv run ruff check . && uv run ruff format --check . && uv run ty check && uv run pytest` |
| `hooks/register.ts` or `tests/mod/` | `npm run validate && npm run test:mod`, then a headless run: `claude -p --plugin-dir . "..."` |
| Workflows | `uvx zizmor .github/workflows` and `uvx --from actionlint-py actionlint` |
| Anything users see | Add an entry under `[Unreleased]` in CHANGELOG.md |

Do not add `# noqa`, `# type: ignore` or `# ty: ignore`. Fix the cause. `npm run validate` runs `--strict`, because the validator reports TypeScript errors in the module and its tests as warnings. The plugin test kit does not check tool result shapes, so test a tool change in a real session too.
