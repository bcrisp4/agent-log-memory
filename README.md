# log-memory

[![CI](https://github.com/bcrisp4/claude-log-memory/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/bcrisp4/claude-log-memory/actions/workflows/ci.yml)
[![codecov](https://codecov.io/gh/bcrisp4/claude-log-memory/branch/main/graph/badge.svg)](https://codecov.io/gh/bcrisp4/claude-log-memory)
[![Release](https://img.shields.io/github/v/release/bcrisp4/claude-log-memory?sort=semver)](https://github.com/bcrisp4/claude-log-memory/releases)
[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

log-memory is a Claude Code mod that gives the agent a memory of every past session. It stores your raw Claude Code transcripts in a SQLite event log. The agent reads the log with read-only SQL and FTS5 full-text search.

The mod does not summarise or extract facts when it stores a session. It keeps each transcript line verbatim. The agent decides what is relevant when it asks a question.

## Install

Requirements:

- Claude Code 2.1.326 or later. Earlier versions do not load the mod.
- [uv](https://docs.astral.sh/uv/). uv installs Python 3.13 or later if your machine does not have it.
- macOS or Linux.

At the prompt of a Claude Code terminal session, type:

```text
/plugin install log-memory --marketplace bcrisp4/claude-log-memory
```

Answer `y` to add the marketplace, then select the user scope.

From a shell:

```bash
claude plugin install log-memory --marketplace bcrisp4/claude-log-memory
```

In the Claude desktop app, click + next to the prompt box, then Plugins. Add the marketplace `bcrisp4/claude-log-memory`, then add the `log-memory` plugin.

The first session after the install copies all the transcripts on your machine into the log. On an Apple M5 Max, 240,000 transcript lines (1.1 GB) took 12 seconds.

## Use

Ask Claude about earlier work, for example "What did we decide about the Loki retention period last month?". The mod adds a section to the system prompt that tells the agent to search the log first.

The agent gets four tools:

| Tool | What it does |
| --- | --- |
| `describe` | Lists the tables, the event types with counts, and the date range. With a type, it shows the observed fields and sample records. |
| `search` | Runs an FTS5 search over all sessions. Filters: project, session, type, role, time range. Returns ranked snippets with event ids. |
| `read` | Returns the verbatim turns around one event, from the same transcript. |
| `query` | Runs one read-only `SELECT` over the `events`, `events_fts`, `sessions` and `sources` tables. |

The `/log-sync` command indexes new transcript lines at once.

## How it works

```mermaid
flowchart LR
    S["Claude Code sessions<br/>main + subagents"] -->|append| T["Transcripts, verbatim<br/>~/.claude/projects/**/*.jsonl"]
    T -->|tail new bytes| I["Indexer<br/>session start · each call · /log-sync"]
    I --> D[("log.sqlite<br/>events + events_fts (FTS5)")]
    D -->|read-only| L["log-memory tools<br/>describe · search · read · query"]
    L --> A["Agent context"]
    A -->|acts| S
```

1. Claude Code writes each session to a JSONL transcript under `~/.claude/projects`. Subagents write their own transcripts.
2. The indexer keeps a byte offset for each transcript. It reads only new complete lines. It stores each line verbatim in the `events` table, with columns for session, project, time, type, role and tool.
3. An FTS5 index covers the rendered text of each event. The indexer skips client bookkeeping records, such as API request payloads, which repeat the conversation.
4. The tools open the database read-only. An SQLite authorizer allows only reads, so `ATTACH`, `PRAGMA` and writes fail.

The log keeps events after Claude Code deletes old transcripts. Claude Code deletes transcripts after 30 days by default (the `cleanupPeriodDays` setting). The log is then the only copy of older sessions, so back it up.

### Data and privacy

The database is at `~/.local/share/claude-log-memory/log.sqlite`, with mode `0600`. Set `LOG_MEMORY_DB` to change the path. The log holds everything in your transcripts, which can include secrets that tools printed. The mod sends nothing over the network. The results of the agent's tool calls go to the model provider in the conversation, as all tool results do.

## Development

Read [CONTRIBUTING.md](CONTRIBUTING.md). To run the mod from a checkout:

```bash
claude --plugin-dir /path/to/claude-log-memory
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
