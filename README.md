# log-memory

[![CI](https://github.com/bcrisp4/agent-log-memory/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/bcrisp4/agent-log-memory/actions/workflows/ci.yml)
[![codecov](https://codecov.io/gh/bcrisp4/agent-log-memory/branch/main/graph/badge.svg)](https://codecov.io/gh/bcrisp4/agent-log-memory)
[![Release](https://img.shields.io/github/v/release/bcrisp4/agent-log-memory?sort=semver)](https://github.com/bcrisp4/agent-log-memory/releases)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

log-memory gives a coding agent a memory of every past session. It is an MCP server. It stores your raw Claude Code and Codex transcripts in one SQLite event log. The agent reads the log with read-only SQL and FTS5 full-text search.

The server does not summarise or extract facts when it stores a session. It keeps each transcript line verbatim. The agent decides what is relevant when it asks a question.

## Install

Requirements:

- Claude Code 2.1.326 or later, or Codex CLI 0.177.1 or later.
- [uv](https://docs.astral.sh/uv/) on the `PATH` of the agent. uv installs Python 3.13 or later if your machine does not have it.
- macOS or Linux.

The repository is a plugin marketplace for both agents. Install the plugin in each agent that you use. Each agent then reads the log of both agents.

### Claude Code

At the prompt of a Claude Code terminal session, type:

```text
/plugin install log-memory --marketplace bcrisp4/agent-log-memory
```

Answer `y` to add the marketplace, then select the user scope.

From a shell:

```bash
claude plugin install log-memory --marketplace bcrisp4/agent-log-memory
```

### Codex

```bash
codex plugin marketplace add bcrisp4/agent-log-memory
codex plugin add log-memory@log-memory
```

### Other MCP clients

Run the server from a clone of this repository:

```bash
uv run --project /path/to/agent-log-memory log-memory mcp
```

### First run

The first session after the install copies all the transcripts on your machine into the log. On an Apple M5 Max, 240,000 Claude Code transcript lines (1.1 GB) took 12 seconds.

## Use

Ask the agent about earlier work, for example "What did we decide about the Loki retention period last month?". The server instructions tell the agent to search the log first.

The agent gets four tools:

| Tool | What it does |
| --- | --- |
| `describe` | Lists the tables, the event types with counts, and the date range. With a type, it shows the observed fields and sample records. |
| `search` | Runs an FTS5 search over all sessions. Filters: client, project, session, type, role, time range. Returns ranked snippets with event ids. |
| `read` | Returns the verbatim turns around one event, from the same transcript. |
| `query` | Runs one read-only `SELECT` over the `events`, `events_fts`, `sessions` and `sources` tables. |

All tools are read-only, and the server marks them so. Claude Code can load the tools on demand through tool search.

To index new transcript lines at once, run `uv run --project /path/to/agent-log-memory log-memory sync`. Each tool call also indexes new lines first.

## How it works

```mermaid
flowchart LR
    C["Claude Code sessions<br/>main + subagents"] -->|append| T1["~/.claude/projects/**/*.jsonl"]
    X["Codex sessions"] -->|append| T2["~/.codex/sessions/**/rollout-*.jsonl"]
    T1 -->|tail new bytes| I["Indexer<br/>server start · each call · sync"]
    T2 -->|tail new bytes| I
    I --> D[("log.sqlite<br/>events + events_fts (FTS5)")]
    D -->|read-only| L["log-memory MCP tools<br/>describe · search · read · query"]
    L --> A["Agent context"]
```

1. Claude Code writes each session to a JSONL transcript under `~/.claude/projects`. Subagents write their own transcripts.
2. Codex writes each session to a rollout file under `~/.codex/sessions`. When Codex archives a session, it moves the file to `~/.codex/archived_sessions`. The indexer reads both folders and does not store a moved file twice.
3. The indexer keeps a byte offset for each transcript. It reads only new complete lines. It stores each line verbatim in the `events` table, with columns for client, session, project, time, type, role and tool.
4. An FTS5 index covers the rendered text of each event. The indexer skips client bookkeeping records, such as API request payloads and token counts. Codex system prompts stay in the log, but the search index does not include them.
5. The tools open the database read-only. An SQLite authorizer allows only reads, so `ATTACH`, `PRAGMA` and writes fail.

The `client` column is `claude-code` or `codex`. The `type` of a Codex event is `<line type>.<payload type>`, for example `response_item.message`.

The log keeps events after an agent deletes old transcripts. Claude Code deletes transcripts after 30 days by default (the `cleanupPeriodDays` setting). The log is then the only copy of older sessions, so back it up.

### Settings

| Variable | Default | Use |
| --- | --- | --- |
| `LOG_MEMORY_DB` | `~/.local/share/agent-log-memory/log.sqlite` | The log database. |
| `CLAUDE_CONFIG_DIR` | `~/.claude` | The Claude Code folder. |
| `CODEX_HOME` | `~/.codex` | The Codex folder. |

Releases before 0.2.0 kept the log in `~/.local/share/claude-log-memory`. On the first start, the server moves that folder to the new path.

### Data and privacy

The log database has mode `0600`. The log holds everything in your transcripts, which can include secrets that tools printed. The server sends nothing over the network. The results of the agent's tool calls go to the model provider in the conversation, as all tool results do.

## Development

Read [CONTRIBUTING.md](CONTRIBUTING.md). To run the plugin from a checkout in Claude Code:

```bash
claude --plugin-dir /path/to/agent-log-memory
```

More documents:

- [CHANGELOG.md](CHANGELOG.md): the changes in each release.
- [docs/releasing.md](docs/releasing.md): the release procedure.
- [docs/repository-setup.md](docs/repository-setup.md): the GitHub settings and the checks on each pull request.
- [SECURITY.md](SECURITY.md): how to report a vulnerability.

## Credits

This project applies the design that this article describes and evaluates:

- Arjun Kumar, [The bitter lesson for agent memory](https://hatchery.build/blog/the-bitter-lesson-for-agent-memory), Hatchery, 2026. The article argues for verbatim event logs with closed-loop SQL and FTS5 retrieval over write-time extraction. It reports results on DolphinBench, LongMemEval, BEAM and Continual Learning Bench.

The tool design follows two codebases:

- [clavia-labs/tardigrade](https://github.com/clavia-labs/tardigrade) (MIT). Its `log` library defines the `describe`, `search` and `query` tools, the FTS5 snippet search and the read-only SQL limits.
- [clavia-labs/agent-memory-benchmarks](https://github.com/clavia-labs/agent-memory-benchmarks) (published without a licence). Its `sessions` library adds the multi-session index, incremental sync with watermarks, and the `read` tool.

This repository includes no files from either project. The code is new Python. Some parts follow these projects closely:

- The FTS5 search query in `src/log_memory/tools.py` uses the same snippet markers, snippet length and `limit + 1` paging as `lib/sessions.ts` in agent-memory-benchmarks.
- The FTS5 error hint, the optional filters and some tool descriptions paraphrase the tardigrade `log` library.
- The read window of 60 events and the 2 samples for each event type use the same limits as these projects.

## License

[MIT](LICENSE)
