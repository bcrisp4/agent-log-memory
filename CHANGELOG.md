# Changelog

This file lists the notable changes to the project.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project uses [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Changed

- README states the minimum Claude Code version: 2.1.326. Earlier versions do not load the mod.

## [0.1.0] - 2026-12-08

### Added

- Claude Code mod `log-memory` with four read-only tools: `describe`, `search`, `read` and `query`.
- Incremental indexer that copies every Claude Code transcript line, subagents included, into a SQLite event log with an FTS5 index.
- Sync at session start, before each tool call (3 s budget), and on the `/log-sync` command.
- System prompt section that tells the agent to search the log before it answers about earlier work.
- Read-only SQL: a read-only connection, an authorizer that allows only reads, a 10 s time limit and row and cell limits.

[unreleased]: https://github.com/bcrisp4/claude-log-memory/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/bcrisp4/claude-log-memory/releases/tag/v0.1.0
