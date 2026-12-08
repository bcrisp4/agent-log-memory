import type { EngineInterface, Register } from 'claude-code'

// The mod has no SQLite of its own: every operation runs the Python helper in
// this plugin (src/log_memory) through uv, which reads and writes the database.

type Reply = {
  ok: boolean
  result?: unknown
  error?: string
  sync?: { complete: boolean; skipped: string | null; events: number }
}

type Tool = {
  name: 'describe' | 'search' | 'read' | 'query'
  description: string
  inputSchema: Record<string, unknown>
}

const str = (description: string) => ({ type: 'string', description })
const int = (description: string, minimum: number, maximum: number) => ({
  type: 'integer',
  description,
  minimum,
  maximum,
})

const TOOLS: readonly Tool[] = [
  {
    name: 'describe',
    description:
      'Describe the event log of past Claude Code sessions: tables and their columns, event types with counts, the date range. Pass type to see one event type\'s observed fields and recent sample records before writing json_extract queries.',
    inputSchema: {
      type: 'object',
      properties: { type: str('An event type, such as "user", "assistant" or "attachment".') },
      additionalProperties: false,
    },
  },
  {
    name: 'search',
    description:
      'Full-text search (SQLite FTS5 MATCH, porter stemming) over every past Claude Code session on this machine, all projects and subagents included. Supports "quoted phrases", AND, OR, NOT, prefix*. Quote any term with punctuation, for example "loki-retention". Returns ranked hits (lower score is better) with event id, session, project, timestamp and a snippet with [matches] marked. Use read with a hit\'s event id to see the surrounding turns.',
    inputSchema: {
      type: 'object',
      properties: {
        query: str('The FTS5 MATCH expression.'),
        project: str('Only events whose project folder contains this text.'),
        session_id: str('Only this session.'),
        type: str('Only this event type, such as "user" or "assistant".'),
        role: str('Only this message role: "user" or "assistant".'),
        since: str('Only events at or after this ISO-8601 time, for example 2026-11-01.'),
        until: str('Only events at or before this ISO-8601 time.'),
        limit: int('Most hits to return.', 1, 50),
      },
      required: ['query'],
      additionalProperties: false,
    },
  },
  {
    name: 'read',
    description:
      'Read the turns around one event, verbatim, in order, from the same transcript file. Use it after search or query to see the context of a hit.',
    inputSchema: {
      type: 'object',
      properties: {
        event_id: int('The event id from a search hit or an events.id value.', 1, Number.MAX_SAFE_INTEGER),
        before: int('Events to show before it (default 5).', 0, 60),
        after: int('Events to show after it (default 10).', 0, 60),
      },
      required: ['event_id'],
      additionalProperties: false,
    },
  },
  {
    name: 'query',
    description:
      'Run one read-only SQLite SELECT or WITH statement over the event log. Tables: events(id, source_id, seq, session_id, agent_id, project, ts, type, role, tool, is_sidechain, uuid, parent_uuid, text, text_truncated, record), events_fts (FTS5 over events.text, rowid = events.id), sessions view (session_id, project, title, first_ts, last_ts, events, subagents), sources (one row per transcript file). record is the verbatim JSON line: use json_extract(record, \'$.message.content\'). ts is ISO-8601 UTC text. Use single quotes for strings. Max 200 rows; 10 s time limit.',
    inputSchema: {
      type: 'object',
      properties: {
        sql: str('One SELECT or WITH statement.'),
        max_rows: int('Most rows to return (default 200).', 1, 200),
      },
      required: ['sql'],
      additionalProperties: false,
    },
  },
]

const PROMPT = `# Memory of past sessions

Every Claude Code session on this machine, in every project and subagent, is kept verbatim in a SQLite event log. Nothing in it is summarised. The current session is in it too. The log memory tools (describe, search, read, query) read it.

- Before you answer about earlier work, decisions, preferences, commands, files or anything the user says was done or discussed before, search the log. Do not guess from this conversation alone.
- Start with search, or with query for counts, dates and ordering. Then use read around the hits to see the context.
- Later events can supersede earlier ones. Compare timestamps, and look for the latest statement.
- When an answer depends on the log, name the date and session it came from.`

// Seconds a tool call waits for the helper. The helper's own SQL budget is
// 10 s and its pre-call sync stops after 3 s, so this leaves headroom.
const TOOL_TIMEOUT_MS = 60_000
// The first backfill reads every transcript; on a large history it can take a
// few minutes. Ten minutes is the most $.process.run allows.
const SYNC_TIMEOUT_MS = 600_000

let uv: string | undefined

// The engine's PATH may not hold uv (a desktop app is not started from a login
// shell), so ask the person's login shell once and fall back to plain "uv".
async function findUv($: EngineInterface): Promise<string> {
  if (uv !== undefined) return uv
  const env = await $.process.hookEnv()
  const shell = env.SHELL ?? '/bin/zsh'
  try {
    const found = await $.process.run([shell, '-lc', 'command -v uv'], { timeoutMs: 10_000 })
    const path = found.stdout.trim().split('\n').pop() ?? ''
    uv = found.exitCode === 0 && path.startsWith('/') ? path : 'uv'
  } catch {
    uv = 'uv'
  }
  return uv
}

async function helper(
  $: EngineInterface,
  args: readonly string[],
  stdin: string,
  timeoutMs: number,
): Promise<Reply> {
  const argv = [
    await findUv($),
    'run',
    '--project',
    $.plugin.root,
    '--frozen',
    '--no-dev',
    '--inexact',
    '--quiet',
    'log-memory',
    ...args,
  ]
  const ran = await $.process.run(argv, { stdin, timeoutMs })
  const line = ran.stdout.trim().split('\n').pop() ?? ''
  try {
    return JSON.parse(line) as Reply
  } catch {
    const detail = (ran.stderr || ran.stdout).trim().slice(-2000)
    return { ok: false, error: `log helper exited ${ran.exitCode}: ${detail}` }
  }
}

export const register: Register = on => {
  on('session.start', async ($, e, next) => {
    const started = await next(e)
    for (const tool of TOOLS) {
      await $.tool.register({
        ...tool,
        isDeferred: false,
        isReadOnly: true,
        isConcurrencySafe: true,
        title: `Log ${tool.name}`,
      })
    }
    await $.command.register({
      name: 'log-sync',
      description: 'Index new Claude Code transcript lines into the log memory database',
    })
    // Catch up after time away (and backfill on first run) without holding up
    // the first prompt. Tool calls also sync, within a short budget.
    void helper($, ['sync'], '', SYNC_TIMEOUT_MS)
      .then(reply => $.ui.log(`log sync: ${JSON.stringify(reply.result ?? reply.error)}`, { to: 'debug' }))
      .catch((error: unknown) => $.ui.log(`log sync failed: ${String(error)}`, { to: 'debug' }))
    return started
  })

  for (const tool of TOOLS) {
    on('tool.run', { tool: `mcp__log-memory__${tool.name}` }, async ($, e) => {
      const { tool: _name, tool_use_id: _id, ...input } = e as Record<string, unknown>
      const reply = await helper($, [tool.name], JSON.stringify(input), TOOL_TIMEOUT_MS)
      if (!reply.ok) return { deny: reply.error ?? 'log helper failed' }
      let text = JSON.stringify(reply.result)
      if (reply.sync && !reply.sync.complete) {
        text += '\n(note: the log index is still catching up; the newest events may be missing)'
      } else if (reply.sync?.skipped) {
        text += '\n(note: another sync was running; events from the last few seconds may be missing)'
      }
      // A plugin tool's result must be a string (or blocks), not an object.
      return { result: text }
    }).catch(($, _e, next) =>
      next.called ? next(_e) : { deny: `${$.plugin.name}: the ${tool.name} tool failed to run.` },
    )
  }

  on('command.run', { command: 'log-sync' }, async $ => {
    const reply = await helper($, ['sync'], '', SYNC_TIMEOUT_MS)
    return {
      text: reply.ok ? `log sync: ${JSON.stringify(reply.result)}` : `log sync failed: ${reply.error}`,
      isTextDisplayOnly: true,
    }
  })

  on('prompt.compose', async ($, e, next) => {
    const composed = await next(e)
    return {
      sections: [...composed.sections, { id: 'log-memory:memory', text: PROMPT, scope: 'session' }],
    }
  })
}
