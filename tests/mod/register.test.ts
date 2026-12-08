import type { On } from 'claude-code'
import { expect, test } from 'claude-code/testing'

type Run = { argv: readonly string[]; init?: { stdin?: string } }

const untruncated = { isStdoutTruncated: false, isStderrTruncated: false }

// The engine beneath the mod: a login shell that finds uv, and a helper that
// answers with the given reply. Records every helper call.
function fakeHost(on: On, reply: unknown) {
  const calls: Run[] = []
  on('process.hookEnv', () => ({ value: { SHELL: '/bin/zsh' } }))
  on('process.run', (_, e) => {
    if (e.argv[0] === '/bin/zsh') {
      return { value: { exitCode: 0, stdout: '/opt/bin/uv\n', stderr: '', ...untruncated } }
    }
    calls.push(e)
    return { value: { exitCode: 0, stdout: `${JSON.stringify(reply)}\n`, stderr: '', ...untruncated } }
  })
  on('tool.register', (_, e) => ({ value: { tool: `mcp__log-memory__${e.name}` } }))
  on('command.register', (_, e) => ({ value: { command: e.name } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  return calls
}

test('a search runs the helper with the input as JSON and returns its result', async ($, on) => {
  const result = { hits: [{ id: 7, snippet: '[vault] token' }], more: false }
  const calls = fakeHost(on, { ok: true, result, sync: { complete: true, skipped: null, events: 0 } })
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })

  const ran = await $.tool.call({ tool: 'mcp__log-memory__search', query: 'vault', limit: 3 })

  const search = calls.find(c => c.argv.includes('search'))
  expect(search?.argv[0]).toBe('/opt/bin/uv')
  expect(JSON.parse(search?.init?.stdin ?? '{}')).toEqual({ query: 'vault', limit: 3 })
  expect(typeof ran.result).toBe('string')
  expect(JSON.parse(String(ran.result))).toEqual(result)
})

test('a helper error reaches the model as the call error', async ($, on) => {
  fakeHost(on, { ok: false, error: 'only one read-only SELECT or WITH statement is allowed' })
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })

  const ran = await $.tool.call({ tool: 'mcp__log-memory__query', sql: 'DELETE FROM events' })

  expect(ran.isError).toBe(true)
  expect(String(ran.text)).toMatch(/read-only/)
})

test('the system prompt gains the memory section last', async ($, on) => {
  on('prompt.compose', () => ({ sections: [{ id: 'intro', text: 'Hi', scope: 'shared' }] }))

  const composed = await $.prompt.compose({
    model: 'claude-opus-5-5',
    promptModel: 'claude-opus-5-5',
    surfaces: [],
    tools: [],
    outputStyle: null,
    traits: [],
  })

  expect(composed.sections.at(-1)?.id).toBe('log-memory:memory')
  expect(composed.sections.at(-1)?.text).toMatch(/search the log/)
})
