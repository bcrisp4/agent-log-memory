# Changelog

This file lists the notable changes to the project.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.2.0] - 2026-12-11

### Added

- Codex support. The log stores Codex sessions from `~/.codex/sessions` and `~/.codex/archived_sessions` (`CODEX_HOME`). An archived session is not stored twice.
- Codex plugin manifest `.codex-plugin/plugin.json`. Codex installs the plugin from the same marketplace as Claude Code.
- `client` column in `events`, `sources` and the `sessions` view, with the value `claude-code` or `codex`. The `search` tool has a `client` filter. Search hits and `read` results include the client.
- `log-memory mcp` command: an MCP server over stdio that any MCP client can run.

### Changed

- Breaking: the plugin is an MCP server, not a Claude Code mod. Claude Code names the tools `mcp__plugin_log-memory_log-memory__<tool>`, and can load them on demand through tool search.
- Breaking: the project is now `bcrisp4/agent-log-memory`. Add the marketplace again from the new name.
- The default log path is `~/.local/share/agent-log-memory/log.sqlite`. On the first start, the server moves the log from `~/.local/share/claude-log-memory`.
- The database migrates in place. Existing events get the client `claude-code`.
- The server instructions replace the system prompt section. They name both agents.
- `CLAUDE_CONFIG_DIR` sets the Claude Code folder.
- README states the minimum Claude Code version: 2.1.326.

### Removed

- Breaking: the `/log-sync` command. Run `log-memory sync`, or use any tool, which indexes new lines first.
- Breaking: the JSON tool commands of the `log-memory` CLI, and the `--projects` option and `LOG_MEMORY_PROJECTS` variable. Use `--claude-dir` or `CLAUDE_CONFIG_DIR`.

## [0.1.0] - 2026-12-08

### Added

- Claude Code mod `log-memory` with four read-only tools: `describe`, `search`, `read` and `query`.
- Incremental indexer that copies every Claude Code transcript line, subagents included, into a SQLite event log with an FTS5 index.
- Sync at session start, before each tool call (3 s budget), and on the `/log-sync` command.
- System prompt section that tells the agent to search the log before it answers about earlier work.
- Read-only SQL: a read-only connection, an authorizer that allows only reads, a 10 s time limit and row and cell limits.

[unreleased]: https://github.com/bcrisp4/agent-log-memory/compare/v0.2.0...HEAD
[0.2.0]: https://github.com/bcrisp4/agent-log-memory/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/bcrisp4/agent-log-memory/releases/tag/v0.1.0
