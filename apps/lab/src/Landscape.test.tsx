// @vitest-environment jsdom
import { clearMocks, mockIPC } from '@tauri-apps/api/mocks'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import examples from '../fixtures/smoke-injected.json'
import { App } from './App'
import { modeKey } from './Navigation'
import type { Benchmark, Health, Observation, Run } from './agent'
import type { Report } from './landscape/analysis'
import { emptyMetadata, type Entry } from './library'

const health: Health = {
  v: 1,
  device: 'example.test.ts.net',
  synced: false,
  platform: 'Windows',
  python: '3.11',
  cpu_pct: 10,
  system: null,
  gpu: examples.ifeval.checks.gpu_before,
  ollama: { version: '0.40.22', residency: 'cold', placement: null, context_length: null, size_vram: null },
  error: null,
  commit: 'c'.repeat(40),
  model: examples.ifeval.checks.model.tag,
  digest: examples.ifeval.checks.model.digest,
  contexts: [8192],
  suites: ['compatibility', 'diagnostic', 'qualification', 'ifeval', 'mmlu_pro'],
  landscape: { v: 1, ready: true },
  latest: null,
}

// Simulate the native archive projection in memory. Keep the shipped fixtures unchanged.
function archive(suite: Benchmark, hex: string, day: number) {
  const report = structuredClone(examples[suite]) as unknown as Report
  report.scope = 'live'
  report.platform = 'win32'
  report.utc = `2026-12-${day}T12:34:56.000Z`
  report.manifest.commit = hex.repeat(40)
  report.checks.model!.template_sha256 = 'e'.repeat(64)
  report.checks.model!.parameters_sha256 = 'f'.repeat(64)
  const run: Run = {
    id: hex.repeat(32),
    utc: report.utc,
    commit: report.manifest.commit,
    status: 'succeeded',
    settings: { suite, model: health.model, configuration: 'baseline', context: 8192, seed: 313, repeats: 1 },
    last_seq: 0,
    error: null,
  }
  const entry: Entry = {
    id: hex.repeat(64),
    remoteId: run.id,
    commit: run.commit,
    utc: run.utc,
    suite,
    model: health.model,
    digest: health.digest,
    scope: 'live',
    attempts: report.rows.length,
    repeats: 1,
    importedAt: day,
    status: 'completed',
    complete: true,
  }
  const events: Observation[] = []
  return { entry, saved: { id: entry.id, report: null, remote: { report, run, events } } }
}

const invoke = vi.fn()
beforeEach(() => {
  localStorage.setItem(modeKey, 'advanced')
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true
  }
  HTMLDialogElement.prototype.close = function () {
    this.open = false
  }
  invoke.mockReset()
  mockIPC(invoke)
})
afterEach(() => {
  localStorage.removeItem(modeKey)
  cleanup()
  clearMocks()
})
function click(name: string | RegExp) {
  fireEvent.click(screen.getByRole('button', { name }))
}
function change(label: string, value: string) {
  fireEvent.change(screen.getByLabelText(label), { target: { value } })
}
async function browse(status: Health | null) {
  invoke.mockImplementation(async (cmd) => {
    if (cmd === 'agent_health') return status
    if (cmd === 'list_reports' || cmd === 'read_references') return []
    throw new Error('Unexpected command ' + cmd)
  })
  render(<App />)
  await waitFor(() => expect(invoke.mock.calls.some(([cmd]) => cmd === 'agent_health')).toBe(true))
  fireEvent.keyDown(document, { metaKey: true, key: '9' })
  await screen.findByText('No IFEval measurements')
}

it('keeps missing evidence blank offline until the user explicitly chooses a scripted fixture', async () => {
  await browse(null)
  expect(screen.getByText(/Pair or reconnect the Windows agent/)).toBeTruthy()
  expect(screen.getByRole('button', { name: 'Run IFEval' }).hasAttribute('disabled')).toBe(true)
  const external = screen.getByRole('row', { name: /OpenAI · GPT/ })
  expect(within(external).getByText('Not measured')).toBeTruthy()
  expect((screen.getByLabelText('Experiment') as HTMLSelectElement).value).toBe('')

  click('Explore fixture')
  expect(screen.getByText(/Scripted fixture · simulated model and GPU/)).toBeTruthy()
  const punctuation = screen.getByRole('row', { name: /punctuation/ })
  expect(within(punctuation).getAllByText(/0\/1/)).toHaveLength(2)
  change('Scoring rule', 'loose')
  expect(within(punctuation).getAllByText(/1\/1/)).toHaveLength(2)
  click('Methodology')
  const dialog = within(screen.getByRole('dialog', { name: 'Methodology and provenance' }))
  expect(dialog.getByText(/Offline fixture with synthetic hardware/)).toBeTruthy()
  expect(dialog.getByText(examples.ifeval.manifest.adapter.scorer_sha256)).toBeTruthy()
  click('Close')

  change('Benchmark', 'mmlu_pro')
  expect(screen.queryByLabelText('Scoring rule')).toBeNull()
  expect(screen.getByRole('heading', { name: 'Answer accuracy' })).toBeTruthy()
  change('Category', 'physics')
  expect(screen.queryByRole('row', { name: /math/ })).toBeNull()
  click('Inspect efficiency')
  const plot = within(screen.getByRole('group', { name: 'Accuracy versus mean tokens' }))
  for (const name of [/Bare Qwen/, /VIOLETT · Full/]) {
    expect(plot.getByRole('img', { name }).tabIndex).toBe(0)
  }
  click('Evolution')
  expect(screen.getByText(/Fixtures cannot establish an engine change/)).toBeTruthy()
  expect(invoke.mock.calls.map(([cmd]) => cmd)).not.toContain('start_run')
  expect(invoke.mock.calls.map(([cmd]) => cmd)).not.toContain('load_report')
})

it.each([
  { reason: /no approved Landscape preset/, landscape: undefined },
  { reason: /Pass a diagnostic/, landscape: { v: 1 as const, ready: false } },
])('blocks launch and offers Tests when the agent reports $reason', async ({ reason, landscape }) => {
  await browse({ ...health, landscape, suites: landscape ? health.suites : health.suites.slice(0, 3) })
  expect(await screen.findByText(reason)).toBeTruthy()
  click('Benchmarks')
  change('Benchmark', 'mmlu_pro')
  expect(screen.getByRole('button', { name: 'Run MMLU-Pro' }).hasAttribute('disabled')).toBe(true)
  click('Open Tests')
  const options = within(screen.getByLabelText('Test suite'))
  expect(options.queryByRole('option', { name: /IFEval|MMLU-Pro/ })).toBeNull()
  expect(invoke.mock.calls.map(([cmd]) => cmd)).not.toContain('start_run')
})

it('launches the approved preset from Benchmarks, drains the restricted trace and reopens History', async () => {
  const { entry, saved } = archive('mmlu_pro', 'c', 18)
  const title = '<img src=x onerror="unsafe()">'
  entry.metadata = { ...emptyMetadata, name: title }
  const { run, events, report } = saved.remote
  function emit(kind: string, data: Observation['data']) {
    events.push({ kind, data, seq: events.length + 1, utc: run.utc })
  }
  emit('run_started', { suite: 'mmlu_pro' })
  for (const { arm, task, repeat, scores, status } of report.rows) {
    const coords = { arm, task, repeat, scored: true, restricted: true }
    emit('task_started', coords)
    emit('evaluation', { ...coords, scores: { correct: scores.correct } })
    emit('task_completed', { ...coords, status, correct: scores.correct })
  }
  emit('run_completed', { status: run.status, execution_status: 'completed' })
  run.last_seq = events.length
  let archived = false
  invoke.mockImplementation(async (cmd, args) => {
    if (cmd === 'agent_health') return health
    if (cmd === 'read_references') return []
    if (cmd === 'list_reports') return archived ? [entry] : []
    if (cmd === 'start_run') return { ...run, status: 'running', last_seq: 1 }
    if (cmd === 'sync_run') {
      if (!args.after) return { run, events: events.slice(0, 4), archived: null }
      archived = true
      return { run, events: events.slice(args.after), archived: entry.id }
    }
    if (cmd === 'load_report' && args.id === entry.id) return saved
    throw new Error('Unexpected command ' + cmd)
  })
  render(<App />)
  click('Intelligence Landscape')
  await screen.findByText('Ready')
  click('Benchmarks')
  change('Benchmark', 'mmlu_pro')
  expect(screen.getByText('mmlu_pro_2 · math')).toBeTruthy()
  expect(screen.getByRole('option', { name: 'GPQA Diamond' }).hasAttribute('disabled')).toBe(true)
  click('Run MMLU-Pro')
  await screen.findByText('Saved to History')
  expect(invoke.mock.calls.filter(([cmd]) => cmd === 'start_run')).toEqual([
    ['start_run', { settings: run.settings }],
  ])
  expect(invoke.mock.calls.filter(([cmd]) => cmd === 'sync_run')).toEqual([
    ['sync_run', { id: run.id, after: 0 }],
    ['sync_run', { id: run.id, after: 4 }],
  ])
  expect(screen.getByText('8 / 8 tasks')).toBeTruthy()
  expect(screen.getByText('Evaluation criteria')).toBeTruthy()
  expect(screen.getAllByText('Text withheld by the benchmark.').length).toBeGreaterThan(0)
  click('View results')
  await screen.findByText('Matched smoke run')
  click('History')
  click(/MMLU-Pro smoke.*Live inference · Small smoke sample · 8 tasks/)
  expect(await screen.findByRole('heading', { name: title })).toBeTruthy()
  expect(document.querySelector('img[onerror]')).toBeNull()
  click('Open in Intelligence Landscape')
  await screen.findByText('Inspect efficiency')
  expect(screen.queryByText(/Scripted fixture · simulated model/)).toBeNull()
  click('Comparison')
  expect(screen.getByText(/External results are excluded/)).toBeTruthy()
  change('Mode', 'bare')
  expect(screen.queryByRole('row', { name: /VIOLETT · Full/ })).toBeNull()
  expect(screen.getByRole('row', { name: /Bare Qwen .*Local/ })).toBeTruthy()
  change('Source type', 'fixture')
  expect(screen.getByText('No local rows match these filters.')).toBeTruthy()
})

it('shows a paired regression, then clears it for a fingerprint mismatch or an unreadable baseline', async () => {
  const candidate = archive('ifeval', 'c', 18)
  const prior = archive('ifeval', 'b', 17)
  const mismatch = archive('ifeval', 'a', 16)
  const broken = archive('ifeval', 'd', 15)
  prior.saved.remote.report.rows[0].scores.strict = true
  mismatch.saved.remote.report.checks.model!.template_sha256 = '9'.repeat(64)
  const archives = [candidate, prior, mismatch, broken]
  invoke.mockImplementation(async (cmd, args) => {
    if (cmd === 'agent_health') return null
    if (cmd === 'read_references') return []
    if (cmd === 'list_reports') return archives.map((a) => a.entry)
    if (cmd === 'load_report') {
      if (args.id === broken.entry.id) throw 'private archive error'
      return archives.find((a) => a.entry.id === args.id)?.saved
    }
    throw new Error('Unexpected command ' + cmd)
  })
  render(<App />)
  await screen.findByText('Matched smoke run')
  click('Open in Intelligence Landscape')
  await screen.findByText('Inspect efficiency')
  click('Evolution')
  await screen.findByText(/Four prompts cannot establish significance/)
  const row = screen.getByRole('row', { name: /bare\/ifeval_1001\/1/ })
  expect(within(row).getAllByRole('cell').map((cell) => cell.textContent).slice(0, 3)).toEqual([
    'Pass',
    'Miss',
    'regressed',
  ])
  change('Baseline experiment', mismatch.entry.id)
  expect(screen.queryByText('regressed')).toBeNull()
  expect(await screen.findByText(/Not directly comparable. Model or template fingerprints differ/)).toBeTruthy()
  expect(screen.getAllByText('inconclusive')).toHaveLength(8)
  change('Baseline experiment', broken.entry.id)
  expect(await screen.findByText(/Unable to reopen this archive/)).toBeTruthy()
  expect(screen.queryByText(/private archive error/)).toBeNull()
  expect(screen.queryByText('inconclusive')).toBeNull()
})
