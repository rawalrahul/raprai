import { expect, mock, test } from 'claude-code/testing'
import type { On } from 'claude-code'

import { pace, windowSeconds } from './register.js'

const NOW = Date.UTC(2026, 10, 1, 12, 0, 0)
const day = (ms: number) => {
  const d = new Date(ms)
  const two = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${two(d.getMonth() + 1)}-${two(d.getDate())}`
}
const IN_2H = NOW / 1000 + 2 * 3600

const usage = (dayText: string) => JSON.stringify({
  version: 1, day: dayText, updated: 1,
  today: { calls: 3, failed: 1, seconds: 250, tokens: 12_400, estimated: 0, cost_usd: 0.31, agents: {
    codex: { name: 'Codex', calls: 2, failed: 0, seconds: 200, tokens: 10_000 },
    claude: { name: 'Claude Code', calls: 1, failed: 1, seconds: 50, tokens: 2_400, cost_usd: 0.31 },
  } },
  total: { calls: 9, failed: 1, seconds: 900, tokens: 50_000, agents: {} },
  last: { agent: 'codex', name: 'Codex', seconds: 42, tokens: 100, ok: true, at: 1 },
  limits: { codex: { name: 'Codex', source: 'codex session file', at: 1, windows: [
    { key: 'primary', label: '5h', pct: 12, resets_at: IN_2H },
    { key: 'secondary', label: 'week', pct: 40.4, resets_at: 1 },     // long past: started over
  ] } },
})

const BAND = {
  plugin: 'rapr-usage',
  component: 'AbovePrompt',
  props: { hasSurvey: false, isWorking: false, maxRows: 6, bodyColumns: 160, scroll: { offset: 0, bodyRows: 6 }, view: {} },
} as const

function engine(on: On, file: string | null, rateLimits: { kind: string; percentUsed: number; resetsAt?: string }[] = [],
                env: Record<string, string> = {}) {
  mock.env(on, { HOME: '/home/me', ...env })
  mock.clock(on, { now: NOW })
  mock.store(on)
  on('command.register', () => ({ value: { command: 'rapr-usage' } }))
  on('session.start', (_, e) => ({ cwd: e.cwd }))
  on('session.usage', () => ({ value: {
    startedAt: NOW, rateLimits, cost: { usd: 1.234 },
    context: { used: 0, total: 1, percent: 0 },
  } as never }))
  on('fs.read', (_, e) => {
    if (file === null || e.path !== '/home/me/.config/rapr/mcp-usage.json') throw new Error('ENOENT')
    return { value: file }
  })
}

test("Claude's plan usage comes from Claude Code itself, the others' from RAPR's file", async ($, on) => {
  engine(on, usage(day(NOW)), [
    { kind: 'five_hour', percentUsed: 61, resetsAt: new Date(NOW + 3_600_000).toISOString() },
    { kind: 'seven_day', percentUsed: 88 },
  ])
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  for (const surface of ['terminal', 'desktop'] as const) {
    const ui = await $.ui.mount({ ...BAND, surface })
    expect((await ui.find({ type: 'Text', text: /^5h 61%/ }))?.text).toBe('5h 61%')
    expect((await ui.find({ type: 'Text', text: /^week 88%/ }))?.text).toBe('week 88%')
    expect((await ui.find({ type: 'Text', text: /^5h 12%/ }))?.text).toBe('5h 12%')
    expect((await ui.find({ type: 'Text', text: /^week 0%/ }))?.text).toBe('week 0%')
    // On a plan the session's cost is a list price nobody pays: not shown.
    expect(await ui.find({ type: 'Text', text: /\$1\.23/ })).toBeUndefined()
    expect((await ui.find({ type: 'Text', text: /RAPR today/ }))?.text).toBe('RAPR today 3 calls · 4m 10s')
    await ui.unmount()
  }
})

test('details show resets and each AI RAPR ran', async ($, on) => {
  engine(on, usage(day(NOW)), [{ kind: 'five_hour', percentUsed: 61, resetsAt: new Date(NOW + 3_600_000).toISOString() }])
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })
  await ui.press({ key: 'details' })
  expect((await ui.find({ type: 'Text', text: /^5h 61%/ }))?.text).toBe('5h 61% (resets in 1h 0m)')
  expect((await ui.find({ type: 'Text', text: /^RAPR today/ }))?.text).toBe('RAPR today 3 calls · 4m 10s · 12.4k tok · $0.31, 1 failed')
  await ui.unmount()
})

test('nothing shows before any AI has reported usage', async ($, on) => {
  engine(on, null)
  on('ui.render', ($, e) => {
    const { Text } = $.ui.resolve(e)
    return <Text>engine</Text>
  })
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })
  expect((await ui.find({ type: 'Text' }))?.text).toBe('engine')
  await ui.unmount()
})

const apiFile = () => {
  const u = JSON.parse(usage(day(NOW)))
  u.today.agents.codex.cost_usd = 0.5
  u.limits.claude = { name: 'Claude', source: 'old', at: 1, windows: [{ key: 'five_hour', label: '5h', pct: 77, resets_at: IN_2H }] }
  u.billing = { codex: { name: 'Codex', mode: 'api', source: 'codex auth.json', at: 1 } }
  return JSON.stringify(u)
}

test('an API key shows money spent, never 5-hour or weekly windows', async ($, on) => {
  engine(on, apiFile(), [], { ANTHROPIC_API_KEY: 'sk-test' })
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  for (const surface of ['terminal', 'desktop'] as const) {
    const ui = await $.ui.mount({ ...BAND, surface })
    expect(await ui.find({ type: 'Text', text: /^5h/ })).toBeUndefined()      // neither Claude's old window nor Codex's
    expect(await ui.find({ type: 'Text', text: /^week/ })).toBeUndefined()
    expect((await ui.find({ type: 'Text', text: /Claude API key/ }))?.text).toBe('Claude API key · session $1.23')
    expect((await ui.find({ type: 'Text', text: /Codex API key/ }))?.text).toBe('Codex API key · $0.50 today')
    await ui.unmount()
  }
})

const PANE = {
  plugin: 'rapr-usage',
  component: 'Pane',
  requestId: 'rapr-usage',
  props: { title: 'RAPR usage', isFocused: false, bodyColumns: 80, placement: 'dock', scroll: { offset: 0, bodyRows: 30 }, view: {} },
} as const

test('/rapr-usage asks RAPR live, prints it and opens a pane', async ($, on) => {
  engine(on, apiFile(), [{ kind: 'five_hour', percentUsed: 40, resetsAt: new Date(NOW + 3_600_000).toISOString() }])
  const opened: string[] = []
  on('ui.open', (_, e) => { opened.push(e.id); return { value: { isPlaced: true } } })
  on('mcp.call', (_, e) => {
    if (e.server !== 'rapr') throw new Error('no such server')
    return { value: { content: [{ type: 'text', text: 'Plan usage (subscriptions), as each AI reports it:\n- Claude (Max): 5h 40%' }], isError: false } }
  })
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const ran = await $.command.run({ command: 'rapr-usage', args: '', origin: { kind: 'composer' }, presentation: { isFullscreen: false, columns: 100 } })
  expect(ran.text).toContain('- Claude (Max): 5h 40%')
  expect(opened).toEqual(['rapr-usage'])

  const ui = await $.ui.mount({ ...PANE, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /^Claude/ }))?.text).toBe('Claude')
  expect((await ui.find({ type: 'Text', text: /^  5h 40% used/ }))?.text).toBe('  5h 40% used, resets in 1h 0m')
  expect((await ui.find({ type: 'Text', text: /Codex: \$0\.50/ }))?.text).toBe('  Codex: $0.50 today through RAPR')
  await ui.unmount()
})

test('without RAPR connected, /rapr-usage says how to add it and shows the last usage', async ($, on) => {
  engine(on, usage(day(NOW)), [{ kind: 'five_hour', percentUsed: 40 }])
  on('ui.open', () => ({ value: { isPlaced: true } }))
  on('mcp.call', () => { throw new Error('no such server') })
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const ran = await $.command.run({ command: 'rapr-usage', args: '', origin: { kind: 'composer' }, presentation: { isFullscreen: false, columns: 100 } })
  expect(ran.text).toContain('claude mcp add --scope user rapr -- rapr mcp')
  expect(ran.text).toContain('  5h 40% used')
})

test('a window that runs out before it resets says when, at this pace', async ($, on) => {
  // 60% of the 5-hour window used 2 hours in: 30% an hour, so the 40% left lasts 1h 20m; the reset is 3 hours away.
  engine(on, usage(day(NOW)), [
    { kind: 'five_hour', percentUsed: 60, resetsAt: new Date(NOW + 3 * 3_600_000).toISOString() },
    { kind: 'seven_day', percentUsed: 20, resetsAt: new Date(NOW + 3 * 86_400_000).toISOString() },
  ])
  await $.session.start({ cwd: '/', surface: 'terminal', isInteractive: true })
  const ui = await $.ui.mount({ ...BAND, surface: 'terminal' })
  expect((await ui.find({ type: 'Text', text: /^5h 60%/ }))?.text).toBe('5h 60% → full in 1h 20m')
  expect((await ui.find({ type: 'Text', text: /^week 20%/ }))?.text).toBe('week 20%')     // 4 days in, 20%: plenty left
  await ui.unmount()
})

test('pace() matches helm/usage_forecast.py', async () => {
  const now = 1_000_000
  expect(windowSeconds({ key: 'x', label: 'GPT-5 5h', pct: 0 })).toBe(5 * 3600)
  expect(windowSeconds({ key: 'seven_day_opus', label: 'week Opus', pct: 0 })).toBe(7 * 86400)
  expect(windowSeconds({ key: 'gemini-2.5-pro', label: 'Pro today', pct: 0 })).toBe(86400)
  expect(windowSeconds({ key: 'x', label: 'x', pct: 0, window_seconds: 600 })).toBe(600)
  expect(pace({ key: 'five_hour', label: '5h', pct: 60, resets_at: now + 3 * 3600 }, now)).toBe('full in 1h 20m')
  expect(pace({ key: 'five_hour', label: '5h', pct: 100, resets_at: now + 3600 }, now)).toBe('limit reached')
  expect(pace({ key: 'five_hour', label: '5h', pct: 30, resets_at: now + 3 * 3600 }, now)).toBeNull()
  expect(pace({ key: 'five_hour', label: '5h', pct: 50, resets_at: now + 5 * 3600 - 60 }, now)).toBeNull()   // too early to tell
  expect(pace({ key: 'five_hour', label: '5h', pct: 50 }, now)).toBeNull()
})
