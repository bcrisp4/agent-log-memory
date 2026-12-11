# Security policy

## Report a vulnerability

Do not open a public issue for a vulnerability. Use [private vulnerability reporting](https://github.com/bcrisp4/agent-log-memory/security/advisories/new) on GitHub.

Include the version, the steps to reproduce, and the effect. You will get a reply within 7 days.

## Supported versions

Only the latest release gets security fixes.

## Scope

The log database holds verbatim Claude Code and Codex transcripts, which can contain secrets. These are in scope:

- A way for the agent's SQL to write to the database, read other files, or run past its limits.
- A way for the database or its folder to become readable by other users.
- A way for the server to send transcript content anywhere other than in the agent's tool results.
