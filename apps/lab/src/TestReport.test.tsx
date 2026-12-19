// @vitest-environment jsdom
import { useState } from 'react'
import { clearMocks, mockIPC } from '@tauri-apps/api/mocks'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import examples from '../fixtures/smoke-injected.json'
import { useAgent, type Health, type Run, type Settings } from './agent'
import { example, library, type Entry, type Selection } from './library'
import { HistoryView } from './HistoryView'
import { ReportProgress, TestReport, useTestReport } from './TestReport'
import { summarizeRun } from './ReportSummary'

const commit = 'c'.repeat(40)
const digest = 'd'.repeat(64)
const model = 'qwen3.5:9b'
const health: Health = {
  v: 1, device: 'pc.example.ts.net', commit, digest, model, synced: true, latest: null,
  platform: 'Windows', python: '3.11', cpu_pct: 0, gpu: example.report.checks.gpu_before!, system: null,
  ollama: { version: '1', residency: 'cold', placement: null, context_length: null, size_vram: null },
  error: null, contexts: [8192], suites: ['compatibility', 'diagnostic', 'qualification', 'ifeval', 'mmlu_pro'],
  landscape: { v: 1, ready: false },
}
const settings: Settings = { suite: 'compatibility', configuration: 'baseline', model, seed: 313, context: 8192, repeats: 1 }
const run: Run = {
  id: 'a'.repeat(32), utc: '2026-01-01T00:00:00Z', commit, status: 'succeeded', settings, last_seq: 1, error: null,
}
afterEach(() => {
  cleanup()
  clearMocks()
})

function Harness() {
  const [entries, setEntries] = useState<Entry[]>([])
  const agent = useAgent(true, async () => setEntries(await library.list()))
  const batch = useTestReport(agent, entries)
  return (
    <>
      <TestReport batch={batch} disabled={false} />
      <ReportProgress batch={batch} open={vi.fn()} />
    </>
  )
}

type Scenario = 'complete' | 'failed diagnostic' | 'changed commit' | 'lost POST' | 'stalled' | 'group failed'
function mockAgent(mode: Scenario) {
  const archive: Entry[] = []
  let latest: Run | null = null
  const calls = vi.fn(async (cmd, args) => {
    if (cmd === 'agent_health') return {
      ...health, latest, synced: latest?.status !== 'running',
      commit: mode === 'changed commit' && archive.length ? 'f'.repeat(40) : commit,
      landscape: { v: 1, ready: archive.length >= 2 },
    }
    if (cmd === 'start_run') {
      const id = String(archive.length + 1).repeat(32)
      latest = { ...run, id, status: 'running', settings: args.settings }
      if (mode === 'lost POST') throw 'Response lost'
      return latest
    }
    if (cmd === 'cancel_run') {
      if (!latest) throw Error()
      latest = { ...latest, status: 'cancelled' }
      return latest
    }
    if (cmd === 'sync_run' && latest) {
      if (mode === 'stalled' && latest.status === 'running') {
        return { run: { ...latest, last_seq: 0 }, archived: null, events: [] }
      }
      const id = latest.id.repeat(2)
      const s = latest.settings
      const failed = mode === 'failed diagnostic' && s.suite === 'diagnostic'
      latest = {
        ...latest, status: latest.status === 'cancelled' ? 'cancelled' : failed ? 'failed' : 'succeeded',
        error: failed ? 'probe_failed' : null,
      }
      archive.unshift({
        id, scope: 'live', utc: run.utc, importedAt: 1, commit, model, attempts: 1,
        suite: s.suite === 'qualification' ? s.configuration : s.suite,
        remoteId: latest.id, complete: !failed, status: latest.status,
      })
      return { run: latest, archived: id, events: [{ seq: 1, utc: run.utc, kind: 'run_completed', data: {} }] }
    }
    if (cmd === 'group_run') {
      if (mode === 'group failed') throw 'Storage error'
      archive[0].batch = args.batch
      return
    }
    if (cmd === 'list_reports') return archive.slice()
    if (cmd === 'load_report') {
      return { id: args.id, report: null, remote: { run, events: [], report: { outcome: 'OK', tests: 400 } } }
    }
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
  fireEvent.click(screen.getAllByRole('button', { name: 'Open run' })[0])
  expect(open).toHaveBeenCalledWith('1'.repeat(64))
  expect(starts()).toHaveLength(6)
})

it.each([
  ['failed diagnostic', 2, /require a passing hardware diagnostic/],
  ['changed commit', 1, /approved model changed/],
  ['lost POST', 1, /could not be confirmed/],
  ['group failed', 1, /Storage error/],
] as const)('stops without replay on %s', async (scenario, count, reason) => {
  const { starts } = await start(scenario)
  await screen.findByText(reason)
  expect(starts()).toHaveLength(count)
})

it('cancels the exact in-flight run and stops the queue', async () => {
  const { calls, starts } = await start('stalled')
  await waitFor(() => expect(calls.mock.calls.some(([cmd]) => cmd === 'sync_run')).toBe(true))
  fireEvent.click(screen.getByRole('button', { name: 'Stop report' }))
  await screen.findByText(/Queue stopped/)
  await waitFor(() => expect(calls).toHaveBeenCalledWith('cancel_run', { id: '1'.repeat(32) }))
  expect(starts()).toHaveLength(1)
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
