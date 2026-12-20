// @vitest-environment jsdom
import { StrictMode, useState } from 'react'
import { clearMocks, mockIPC } from '@tauri-apps/api/mocks'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import examples from '../fixtures/smoke-injected.json'
import { useAgent, type Health, type Run, type Settings } from './agent'
import { example, library, type Entry, type Selection } from './library'
import { HistoryView } from './HistoryView'
import { ReportProgress, TestReport, useTestReport } from './TestReport'
import { ReportSummary, summarizeRun } from './ReportSummary'
import { App } from './App'
import { modeKey } from './Navigation'

const commit = 'c'.repeat(40)
const { digest, tag: model } = examples.ifeval.checks.model
const health: Health = {
  v: 1, report_v: 1, device: 'pc.example.ts.net', commit, digest, model, synced: true, latest: null,
  platform: 'Windows', python: '3.11', cpu_pct: 0, gpu: example.report.checks.gpu_before!, system: null,
  ollama: { version: '1', residency: 'cold', placement: null, context_length: null, size_vram: null },
  error: null, contexts: [8192], suites: ['compatibility', 'diagnostic', 'qualification', 'ifeval', 'mmlu_pro'],
  landscape: { v: 1, ready: false },
}
const settings: Settings = { suite: 'compatibility', configuration: 'baseline', model, seed: 313, context: 8192, repeats: 1 }
const run: Run = {
  id: 'a'.repeat(32), utc: '2026-01-01T00:00:00Z', commit, status: 'succeeded', settings, last_seq: 2, error: null,
}
afterEach(() => {
  cleanup()
  clearMocks()
  localStorage.removeItem(modeKey)
})

function Harness() {
  const [entries, setEntries] = useState<Entry[]>([])
  const agent = useAgent(true, async () => setEntries(await library.list()))
  const batch = useTestReport(agent, entries)
  return (
    <>
      <TestReport batch={batch} disabled={false} />
      <ReportProgress batch={batch} open={vi.fn()} />
      <button onClick={agent.cancel}>Cancel in inspector</button>
      <button onClick={agent.reconnect}>Reconnect</button>
    </>
  )
}

type Scenario = 'complete' | 'failed diagnostic' | 'changed commit' | 'lost POST' | 'stalled' | 'group failed'
  | 'changed digest' | 'wrong digest' | 'wrong settings' | 'wrong schedule' | 'disconnect'
  | 'between stages' | 'cancel race' | 'cancel lost' | 'missing history' | 'legacy' | 'null digest'
function mockAgent(mode: Scenario) {
  const archive: Entry[] = []
  const selections = new Map<string, Selection>()
  let latest: Run | null = null
  let disconnected = false
  const calls = vi.fn(async (cmd, args) => {
    if (cmd === 'agent_health' && mode === 'between stages' && archive.length && !disconnected) {
      disconnected = true
      throw 'Connection dropped'
    }
    if (cmd === 'agent_health') return {
      ...health, latest, synced: latest?.status !== 'running',
      report_v: mode === 'legacy' ? undefined : 1,
      commit: mode === 'changed commit' && archive.length ? 'f'.repeat(40) : commit,
      digest: mode === 'changed digest' && archive.length ? 'e'.repeat(64) : digest,
      landscape: { v: 1, ready: archive.length >= 2 },
    }
    if (cmd === 'start_run') {
      const id = String(archive.length + 1).repeat(32)
      latest = { ...run, id, status: 'running', settings: args.settings }
      if (mode === 'lost POST') throw 'Response lost'
      if (mode === 'wrong settings') return { ...latest, settings: { ...args.settings, seed: 0 } }
      return latest
    }
    if (cmd === 'cancel_run') {
      if (!latest) throw Error()
      latest = { ...latest, status: mode === 'stalled' ? 'cancelled' : 'succeeded' }
      if (mode === 'cancel lost') throw 'Response lost'
      return latest
    }
    if (cmd === 'sync_run' && latest) {
      if ((mode === 'stalled' || mode.startsWith('cancel')) && latest.status === 'running') {
        return { run: { ...latest, last_seq: 0 }, archived: null, events: [] }
      }
      const id = latest.id.repeat(2)
      const s = latest.settings
      const offline = s.suite === 'compatibility'
      const missing = offline && (mode === 'legacy' || mode === 'null digest')
      const first = { seq: 1, utc: run.utc, kind: 'run_started', data: {
        suite: s.suite, commit, digest: missing ? null : mode === 'wrong digest' ? 'b'.repeat(64) : digest,
      } }
      if (mode === 'disconnect' && !disconnected) {
        if (!args.after) return { run: latest, archived: null, events: [first] }
        disconnected = true
        throw 'Connection dropped'
      }
      const failed = mode === 'failed diagnostic' && s.suite === 'diagnostic'
      latest = {
        ...latest, status: latest.status === 'cancelled' ? 'cancelled' : failed ? 'failed' : 'succeeded',
        error: failed ? 'probe_failed' : null,
      }
      if (mode === 'wrong schedule' && s.configuration === 'heldout') {
        latest = { ...latest, settings: { ...s, configuration: 'baseline' } }
      }
      const bench = ['qualification', 'ifeval', 'mmlu_pro'].includes(s.suite)
      archive.unshift({
        id, scope: offline ? 'offline' : 'live', utc: run.utc, importedAt: 1,
        commit, model: missing ? null : model, digest: first.data.digest, repeats: 1, attempts: 1,
        suite: s.suite === 'qualification' ? s.configuration : s.suite,
        remoteId: latest.id, complete: latest.status === 'succeeded', status: bench ? 'completed' : latest.status,
      })
      const events = [first, { seq: 2, utc: run.utc, kind: 'run_completed', data: { status: latest.status } }]
      const report = s.suite === 'compatibility' ? { outcome: 'OK', tests: 400 } : null
      selections.set(id, { id, report: null, remote: { run: latest, events, report } })
      return { run: latest, archived: id, events: events.slice(args.after) }
    }
    if (cmd === 'group_run') {
      if (mode === 'group failed') throw 'Storage error'
      archive[0].batch = args.batch
      return
    }
    if (cmd === 'list_reports') return mode === 'missing history' ? [] : archive.slice()
    if (cmd === 'load_report') return selections.get(args.id)
    throw Error('Unexpected command ' + cmd)
  })
  mockIPC(calls)
  return { archive, calls, starts: () => calls.mock.calls.filter(([c]) => c === 'start_run').map(([, args]) => args) }
}

async function start(scenario: Scenario) {
  const data = mockAgent(scenario)
  render(<Harness />)
  const button = screen.getByRole('button', { name: 'Run Tests & Report' })
  await waitFor(() => expect(button.hasAttribute('disabled')).toBe(false))
  fireEvent.click(button)
  return data
}

it('retains the active Windows job and cancellation across mode and view changes', async () => {
  const { calls, starts } = mockAgent('stalled')
  const button = (name: string) => screen.getByRole('button', { name }) as HTMLButtonElement
  render(<App />)
  await waitFor(() => expect(button('Run Tests & Report').disabled).toBe(false))
  fireEvent.click(button('Run Tests & Report'))
  await waitFor(() => expect(calls.mock.calls.some(([cmd]) => cmd === 'sync_run')).toBe(true))
  fireEvent.click(button('Results'))
  fireEvent.click(button('Advanced'))
  expect(button('Run Tests & Report').disabled).toBe(true)
  expect(button('Update Everything').disabled).toBe(true)
  fireEvent.click(button('History'))
  fireEvent.click(button('Simple'))
  fireEvent.click(screen.getByRole('button', { name: /Dashboard/ }))
  fireEvent.click(button('Stop report'))
  await screen.findByText(/Queue stopped/)
  expect(calls).toHaveBeenCalledWith('cancel_run', { id: '1'.repeat(32) })
  expect(starts()).toHaveLength(1)
})

it('keeps the completed six-stage breakdown in Results and outside the Simple dashboard', async () => {
  const { starts } = mockAgent('complete')
  render(<App />)
  const run = screen.getByRole('button', { name: 'Run Tests & Report' })
  await waitFor(() => expect(run.hasAttribute('disabled')).toBe(false))
  fireEvent.click(run)
  await screen.findByText('Test report saved')
  expect(screen.queryByText(/6 \/ 6 stages saved/)).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'View report' }))
  await screen.findByText(/6 \/ 6 stages saved/)
  await screen.findByText(/400 tests/)
  expect(starts()).toHaveLength(6)
})

it('archives each acknowledged stage before submitting the next and reopens the group offline', async () => {
  const { archive, starts, calls } = await start('complete')
  await screen.findByText('Test report saved')
  await screen.findByText(/6 \/ 6 stages saved/)
  expect(starts().map((a) => [a.settings.suite, a.settings.configuration])).toEqual([
    ['compatibility', 'baseline'], ['diagnostic', 'baseline'], ['qualification', 'baseline'],
    ['qualification', 'heldout'], ['ifeval', 'baseline'], ['mmlu_pro', 'baseline'],
  ])
  for (const a of starts()) {
    expect(a.expected).toEqual({ commit, digest })
    expect(a.settings).toMatchObject({ model, seed: 313, repeats: 1, context: 8192 })
  }
  expect(calls.mock.calls.map(([c]) => c).filter((c) => ['start_run', 'group_run'].includes(c)))
    .toEqual(Array(6).fill(['start_run', 'group_run']).flat())
  expect(new Set(archive.map((e) => e.batch))).toEqual(new Set(['1'.repeat(64)]))
  cleanup()
  const open = vi.fn()
  render(<HistoryView entries={archive} busy={false} open={open} edit={vi.fn()} pick={vi.fn()}
    example={vi.fn()} remove={vi.fn()} exportReport={vi.fn()} />)
  fireEvent.change(screen.getByLabelText('Saved test report'), { target: { value: '1'.repeat(64) } })
  await screen.findByText(/6 \/ 6 stages saved/)
  await screen.findByText(/400 tests/)
  fireEvent.click(screen.getAllByRole('button', { name: 'Open run' })[0])
  expect(open).toHaveBeenCalledWith('1'.repeat(64))
  expect(starts()).toHaveLength(6)
})

it.each([
  ['failed diagnostic', 2, /require a passing hardware diagnostic/],
  ['changed commit', 1, /approved model changed/],
  ['changed digest', 1, /approved model changed/],
  ['wrong settings', 1, /Unexpected start receipt/],
  ['wrong digest', 1, /does not match the requested settings/],
  ['null digest', 1, /does not match the requested settings/],
  ['wrong schedule', 4, /does not match the requested settings/],
  ['missing history', 1, /History could not confirm/],
  ['lost POST', 1, /could not be confirmed/],
  ['group failed', 1, /Storage error/],
] as const)('stops without replay on %s', async (scenario, count, reason) => {
  const { starts, archive } = await start(scenario)
  await screen.findByText(reason)
  expect(starts()).toHaveLength(count)
  if (scenario === 'wrong schedule' || scenario === 'wrong digest') expect(archive[0].batch).toBeUndefined()
  if (scenario === 'failed diagnostic') expect(archive.map((e) => e.batch)).toEqual(Array(2).fill('1'.repeat(64)))
})

it('accepts an older Agent’s offline stage without a digest while pinning every live benchmark', async () => {
  const { archive } = await start('legacy')
  await screen.findByText(/Older Agent, no offline model record/)
  expect(archive.map((e) => e.digest)).toEqual([...Array(5).fill(digest), null])
})

it.each(['disconnect', 'between stages'] as const)('resumes %s without repeating a submission', async (mode) => {
  const { calls, starts } = await start(mode)
  await screen.findByText('Connection dropped')
  fireEvent.click(screen.getByRole('button', { name: 'Run Tests & Report' }))
  expect(starts()).toHaveLength(1)
  fireEvent.click(screen.getByRole('button', { name: 'Reconnect' }))
  await screen.findByText('Test report saved')
  expect(starts()).toHaveLength(6)
  if (mode === 'disconnect') {
    expect(calls.mock.calls.filter(([cmd, a]) => cmd === 'sync_run' && a.id === '1'.repeat(32))
      .map(([, a]) => a.after)).toEqual([0, 1, 1])
  }
})

it.each(['cancel race', 'cancel lost'] as const)('stops after inspector cancellation on %s', async (mode) => {
  const { calls, starts, archive } = await start(mode)
  await waitFor(() => expect(calls.mock.calls.some(([cmd]) => cmd === 'sync_run')).toBe(true))
  fireEvent.click(screen.getByRole('button', { name: 'Cancel in inspector' }))
  await screen.findByText(/Queue stopped/)
  await waitFor(() => expect(archive[0]?.status).toBe('succeeded'))
  expect(starts()).toHaveLength(1)
})

it('cancels the exact in-flight run and stops the queue', async () => {
  const { calls, starts } = await start('stalled')
  await waitFor(() => expect(calls.mock.calls.some(([cmd]) => cmd === 'sync_run')).toBe(true))
  fireEvent.click(screen.getByRole('button', { name: 'Stop report' }))
  await screen.findByText(/Queue stopped/)
  await waitFor(() => expect(calls).toHaveBeenCalledWith('cancel_run', { id: '1'.repeat(32) }))
  expect(starts()).toHaveLength(1)
})

it('resumes collection on launch without replaying a job or starting remaining stages', async () => {
  const { calls, starts, archive } = await start('disconnect')
  await screen.findByText('Connection dropped')
  cleanup()
  render(<Harness />)
  await waitFor(() => expect(archive).toHaveLength(1))
  expect(archive[0].batch).toBeUndefined()
  expect(calls.mock.calls.filter(([c]) => c === 'group_run')).toHaveLength(0)
  expect(starts()).toHaveLength(1)
})

it('keeps a single pending submission across repeated clicks, renders and reconnects', async () => {
  let reject!: (error: string) => void
  const pending = new Promise<Run>((_, fail) => { reject = fail })
  const calls = vi.fn(async (cmd: string) => cmd === 'start_run' ? pending : health)
  mockIPC(calls)
  const { rerender } = render(<StrictMode><Harness /></StrictMode>)
  const button = screen.getByRole('button', { name: 'Run Tests & Report' })
  await waitFor(() => expect(button.hasAttribute('disabled')).toBe(false))
  fireEvent.click(button)
  const submissions = () => calls.mock.calls.filter(([cmd]) => cmd === 'start_run')
  await waitFor(() => expect(submissions()).toHaveLength(1))
  fireEvent.click(button)
  fireEvent.click(screen.getByRole('button', { name: 'Reconnect' }))
  rerender(<StrictMode><Harness /></StrictMode>)
  reject('Response lost')
  await screen.findByText(/could not be confirmed/)
  expect(submissions()).toHaveLength(1)
})

it('keeps the queue stopped when a disconnected job is later archived', async () => {
  const { calls, starts, archive } = await start('disconnect')
  await screen.findByText('Connection dropped')
  fireEvent.click(screen.getByRole('button', { name: 'Stop report' }))
  await screen.findByText(/Windows may still be running/)
  fireEvent.click(screen.getByRole('button', { name: 'Reconnect' }))
  await waitFor(() => expect(archive[0]?.batch).toBe('1'.repeat(64)))
  expect(calls.mock.calls.filter(([c]) => c === 'cancel_run')).toHaveLength(0)
  expect(starts()).toHaveLength(1)
})

it('attributes regressions to the earlier native archive and checks the indexed evidence', async () => {
  function smoke(hex: string) {
    const data = structuredClone(examples.ifeval)
    data.scope = 'live'
    data.manifest.commit = hex.repeat(40)
    Object.assign(data.checks.model, { template_sha256: '1'.repeat(64), parameters_sha256: '2'.repeat(64) })
    const job = {
      ...run, id: hex.repeat(32), commit: data.manifest.commit, settings: { ...settings, suite: 'ifeval' as const },
    }
    const entry: Entry = {
      id: hex.repeat(64), scope: 'live', utc: run.utc, importedAt: 1, commit: job.commit, model, digest,
      repeats: 1, attempts: 8, suite: 'ifeval', remoteId: job.id, complete: true, status: 'completed',
    }
    const events = [{ seq: 1, utc: run.utc, kind: 'run_started', data: { suite: 'ifeval', digest, commit: job.commit } }]
    return { entry, saved: { id: entry.id, report: null, remote: { run: job, events, report: data } } }
  }
  const current = smoke('c')
  const previous = smoke('b')
  previous.saved.remote.report.rows[0].scores.strict = true
  const group = '1'.repeat(64)
  current.entry.batch = group
  const open = vi.fn()
  const history = [current.entry, { ...previous.entry, id: 'f'.repeat(64), remoteId: null }, previous.entry]
  mockIPC(async (_, args) => args && 'id' in args && args.id === current.entry.id ? current.saved : previous.saved)
  const view = (entries: Entry[]) => <ReportSummary group={group} entries={entries} open={open} />
  const { rerender } = render(view(history))
  await screen.findByText(/1 regressed/)
  fireEvent.click(screen.getByRole('button', { name: /Prior run bbbbbbbb · Git bbbbbbbbbb/ }))
  expect(open).toHaveBeenCalledWith(previous.entry.id)
  rerender(view([current.entry, { ...previous.entry, commit: 'd'.repeat(40) }]))
  await screen.findByText(/Earlier evidence unavailable or inconsistent/)
  expect(screen.queryByText(/1 regressed/)).toBeNull()
  rerender(view([{ ...current.entry, digest: 'd'.repeat(64) }]))
  await screen.findByText(/provenance disagree/)
  expect(screen.queryByText(/jointly graded pairs/)).toBeNull()
  rerender(view([current.entry, { ...previous.entry, batch: group }]))
  expect(screen.getByText(/Conflicting report provenance/)).toBeTruthy()
})

it('uses validated paired measurements, distinguishes unknown counters and rejects changed controls', () => {
  function fixture(): Selection {
    const data = structuredClone(examples.ifeval)
    data.scope = 'live'
    data.manifest.commit = commit
    Object.assign(data.checks.model, { template_sha256: '1'.repeat(64), parameters_sha256: '2'.repeat(64) })
    const current = { ...run, settings: { ...settings, suite: 'ifeval' as const } }
    return { id: 'e'.repeat(64), report: null, remote: { run: current, events: [], report: data } }
  }
  const current = fixture()
  const old = fixture()
  const baseline = old.remote!.report as typeof examples.ifeval
  const data = current.remote!.report as typeof examples.ifeval
  const before = baseline.rows.find((r) => r.arm === 'full')!
  before.scores.strict = true
  const previous = summarizeRun(current, old)
  expect(previous.comparison).toContain('1 regressed')
  expect(previous.measurements![1].passes).toBe('0 / 4')
  expect(previous.detail).toContain('4 jointly graded pairs')
  expect(previous.provenance).toContain(data.manifest.adapter.revision)
  baseline.manifest.adapter.revision = 'different revision'
  for (const row of data.rows) {
    Object.assign(row.calls[0], { eval_ns: null })
    Object.assign(row.before.gpu, { utilization_pct: null })
    Object.assign(row.after.gpu, { utilization_pct: null })
  }
  const unmatched = summarizeRun(current, old)
  expect(unmatched.measurements![1].decode).toBeNull()
  expect(unmatched.measurements![1].gpu).toBeNull()
  expect(unmatched.comparison).toContain('Inconclusive')
  data.scope = 'injected'
  expect(summarizeRun(current).measurements).toBeUndefined()
})

it('refreshes an initially disconnected workstation and never starts when pairing is absent', async () => {
  const calls = vi.fn(async (_cmd: string) => null)
  mockIPC(calls)
  render(<Harness />)
  const button = screen.getByRole('button', { name: 'Run Tests & Report' })
  await waitFor(() => expect(button.hasAttribute('disabled')).toBe(false))
  fireEvent.click(button)
  await screen.findByText(/Pair the Windows workstation in Tests/)
  expect(calls.mock.calls.map(([cmd]) => cmd)).toEqual(['agent_health', 'agent_health'])
})

it('shows live qualification grades without assigning scores to review turns', () => {
  const q = structuredClone(example.report)
  q.scope = 'live'
  const remote = {
    run: { ...run, settings: { ...settings, suite: 'qualification' as const } },
    events: [],
    report: { ...q },
  }
  const result = summarizeRun({ id: 'a'.repeat(64), remote, report: q })
  expect(result.measurements?.map((m) => m.passes)).toEqual(['5 / 5', '5 / 5'])
  expect(result.detail).toContain('tool selection 7 / 7')
  expect(result.detail).toContain('49 turns')
  expect(result.provenance).toContain(q.prompts_sha256)
  remote.run.settings.configuration = 'heldout'
  expect(summarizeRun({ id: 'a'.repeat(64), remote, report: q }).measurements).toBeUndefined()
})

it('keeps offline simulation scores and revisions separate from live Qwen results', () => {
  const summarize = (simulations?: unknown) => summarizeRun({
    id: 'a'.repeat(64), report: null, remote: { run, events: [], report: { simulations } },
  })
  const result = summarize({
    cognitive: { passed: 0, tasks: 2, revision: 'a'.repeat(64) },
    reasoning_candidate: { passed: 3, tasks: 4, revision: 'b'.repeat(64) },
    longitudinal: { passed: 4, tasks: 5, revision: 'synthetic-v1' },
  })
  expect(result.simulations).toBe('Cognitive Full 0 / 2 · Reasoning candidate 3 / 4 · Longitudinal objective 4 / 5')
  expect(result.provenance).toContain('seed 313 · ' + 'b'.repeat(64))
  expect(result.provenance).toContain('synthetic-v1')
  expect(result.measurements).toBeUndefined()
  expect(summarize().simulations?.match(/unavailable/g)).toHaveLength(3)
  const partial = summarize({
    cognitive: { error: 'unavailable' }, reasoning_candidate: { error: 'failed' },
    longitudinal: { passed: 2, tasks: 1, revision: 'synthetic-v1' },
  })
  expect(partial.simulations).toContain('Reasoning candidate failed')
  expect(partial.simulations?.match(/unavailable/g)).toHaveLength(3)
  expect(partial.simulations).not.toContain('/')
})
