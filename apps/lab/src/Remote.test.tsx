// @vitest-environment jsdom
import { clearMocks, mockIPC } from '@tauri-apps/api/mocks'
import { cleanup, fireEvent, render, renderHook, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { App } from './App'
import { modeKey } from './Navigation'
import { useAgent, type Health, type Run, type Observation } from './agent'
import { RemoteResults } from './RemoteResults'
import { Tests } from './Tests'
import { Timeline, TraceInspector } from './Trace'
import { emptyMetadata, example, type Entry } from './library'
import { summarize } from './Efficiency'
import { percentile } from './report'

const utc = '2026-04-02T09:20:04.002Z'
const id = 'b'.repeat(64)
const settings = {
  suite: 'diagnostic',
  model: 'qwen3.5:9b',
  configuration: 'baseline',
  context: 8192,
  seed: 313,
  repeats: 1,
} as const
const run: Run = {
  settings,
  utc,
  id: 'a'.repeat(32),
  status: 'running',
  commit: 'c'.repeat(40),
  last_seq: 1,
  error: null,
}
const health: Health = {
  v: 1,
  device: 'example.test.ts.net',
  synced: false,
  platform: 'Windows',
  python: '3.11',
  cpu_pct: 10,
  system: null,
  gpu: example.report.checks.gpu_before!,
  ollama: { version: '0.0.1', residency: 'cold', placement: null, context_length: null, size_vram: null },
  error: null,
  commit: run.commit,
  model: settings.model,
  digest: '2'.repeat(64),
  contexts: [8192],
  suites: ['compatibility', 'diagnostic', 'qualification'],
  latest: null,
}
const entry: Entry = {
  id,
  remoteId: run.id,
  utc,
  scope: 'live',
  suite: 'diagnostic',
  status: 'succeeded',
  complete: true,
  model: settings.model,
  attempts: 1,
  importedAt: 1,
  commit: run.commit,
}
const coords = { arm: 'prime', task: 'tools', repeat: 1, scored: true }
const events: Observation[] = [
  { seq: 1, kind: 'run_started', utc, data: { suite: 'diagnostic' } },
  { seq: 2, kind: 'task_started', utc, data: { ...coords, prompt: 'Check the rate.' } },
  {
    seq: 3,
    kind: 'tool_executed',
    utc,
    data: { ...coords, name: 'calculate', execution: true, arguments: { left: 80, right: 100 } },
  },
  {
    seq: 4,
    kind: 'tool_verified',
    utc,
    data: { ...coords, name: 'calculate', verified: true, result: '{"result":25}' },
  },
  { seq: 5, kind: 'response', utc, data: { ...coords, response: '<b>Visible answer</b>' } },
  {
    seq: 6,
    kind: 'task_completed',
    utc,
    data: { ...coords, status: 'succeeded', correct: true, total_tokens: 41 },
  },
  { seq: 7, kind: 'run_completed', utc, data: { status: 'succeeded' } },
]
const done = { ...run, last_seq: 7, status: 'succeeded' }
const remote = {
  run: done,
  events,
  report: {
    ok: true,
    checks: { model: { tag: settings.model } },
    tool_diagnostics: { proposals: [], steps: [] },
  },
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

it('waits for the saved pairing before offering to discover another device', async () => {
  let connected!: (status: Health) => void
  const pending = new Promise<Health>((resolve) => {
    connected = resolve
  })
  invoke.mockImplementation((cmd) => (cmd === 'agent_health' ? pending : []))
  render(<App />)
  click('Tests')
  await waitFor(() => expect(invoke.mock.calls.some(([cmd]) => cmd === 'agent_health')).toBe(true))
  expect(screen.getByText('Checking pairing…')).toBeTruthy()
  expect(screen.queryByText('Not paired')).toBeNull()
  expect(screen.queryByLabelText('Pairing code')).toBeNull()
  connected(health)
  await screen.findByText('Connected via Tailscale')
  expect(screen.getByText(health.device)).toBeTruthy()
  expect(invoke.mock.calls.some(([cmd]) => cmd === 'discover_agents')).toBe(false)
})

it('pairs only a selected device with a valid code, surfaces rejection and can forget it', async () => {
  let paired = false
  invoke.mockImplementation(async (cmd, { code } = {}) => {
    if (cmd === 'agent_health') return paired ? health : null
    if (cmd === 'discover_agents') return [{ id: 'pc', name: 'Workstation', online: true }]
    if (cmd === 'pair_agent') {
      if (code !== 'badf00dacafe') throw 'Pairing rejected'
      paired = true
    }
    if (cmd === 'forget_agent') paired = false
    return []
  })
  render(<App />)
  click('Tests')
  await screen.findByText('Workstation')
  change('Pairing code', 'invalid')
  expect(screen.getByRole('button', { name: 'Pair device' }).hasAttribute('disabled')).toBe(true)
  change('Pairing code', '000000000000')
  click('Pair device')
  expect((await screen.findByRole('alert')).textContent).toContain('Pairing rejected')
  await screen.findByText('Workstation')
  change('Pairing code', 'BAD-F00-DAC-AFE')
  click('Pair device')
  await screen.findByText('Connected via Tailscale')
  expect(invoke).toHaveBeenCalledWith('pair_agent', { id: 'pc', code: 'badf00dacafe' })
  click('Forget device')
  fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Forget device' }))
  await screen.findByText('Workstation')
  expect(paired).toBe(false)
})

it('runs a diagnostic, drains event pages, reopens the result, and persists independent annotations', async () => {
  let archived = false
  let current = entry
  invoke.mockImplementation(async (cmd, args) => {
    if (cmd === 'agent_health') return health
    if (cmd === 'list_reports') return archived ? [current] : []
    if (cmd === 'start_run') return run
    if (cmd === 'sync_run') {
      if (!args.after) return { run: done, events: events.slice(0, 4), archived: null }
      archived = true
      return { run: done, events: events.slice(4), archived: id }
    }
    if (cmd === 'load_report') return { id, report: null, remote }
    if (cmd === 'save_metadata') current = { ...current, metadata: args.metadata }
    if (cmd === 'export_report') return true
  })
  render(<App />)
  await screen.findByText('Run Diagnostic')
  click('Run Diagnostic')
  await screen.findByText('View results')
  expect(invoke).toHaveBeenCalledWith('start_run', { settings })
  expect(invoke).toHaveBeenCalledWith('sync_run', { id: run.id, after: 4 })
  expect(screen.getByText('Check the rate.')).toBeTruthy()
  expect(screen.getByText('<b>Visible answer</b>').tagName).toBe('BLOCKQUOTE')
  expect(screen.getByText('Result · 25')).toBeTruthy()
  click('View results')
  await screen.findByText('Recorded environment')
  click('Inspect tool chain')
  change('Filter events', 'tools')
  expect(screen.getByText('Validated arguments')).toBeTruthy()
  expect(screen.queryByText('Check the rate.')).toBeNull()
  click('History')
  click(/Edit bbbbbbbbbb/)
  const dialog = within(screen.getByRole('dialog'))
  expect(dialog.getByText(run.commit)).toBeTruthy()
  change('Experiment name', 'Diagnostic control')
  change('Category', 'Reliability')
  change('Manual label', 'Unverified note')
  click('Save changes')
  await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  expect(invoke).toHaveBeenCalledWith('save_metadata', {
    id,
    metadata: {
      ...emptyMetadata,
      name: 'Diagnostic control',
      category: 'Reliability',
      label: 'Unverified note',
    },
  })
  change('Search experiments', 'Does not match')
  expect(screen.getByText(/No matching experiments/)).toBeTruthy()
  click('Clear filters')
  change('categories', 'Reliability')
  click(/Export bbbbbbbbbb/)
  expect(invoke).toHaveBeenCalledWith('export_report', { id })
})

it('only lists the adapter when the paired agent advertises it', async () => {
  invoke.mockImplementation(async (cmd) => (cmd === 'agent_health' ? health : []))
  render(<App />)
  await screen.findByText('Connected')
  click('Tests')
  expect(screen.queryByRole('option', { name: 'Phase 1 adapter' })).toBeNull()
})

it.each([
  ['baseline', 'benchmarks/phase_1_adapter/fixtures', 10],
  ['heldout', 'benchmarks/phase_1_adapter/fixtures_heldout', 10],
  ['heldout_ext', 'benchmarks/phase_1_adapter/fixtures_heldout_ext', 30],
  ['train', 'benchmarks/phase_1_adapter/fixtures_train', 10],
  ['train_v2', 'benchmarks/phase_1_adapter/fixtures_train_v2', 30],
  ['train_v4', 'benchmarks/phase_1_adapter/fixtures_train_v4', 40],
  ['train_v5', 'benchmarks/phase_1_adapter/fixtures_train_v5', 60],
])('shows the approved adapter inputs and submits %s settings', async (configuration, directory, count) => {
  const adapter = { ...settings, suite: 'phase_1_adapter', configuration }
  const active = { ...run, settings: adapter }
  invoke.mockImplementation(async (cmd) => {
    if (cmd === 'agent_health') return { ...health, suites: [...health.suites, adapter.suite] }
    if (cmd === 'start_run') return active
    if (cmd === 'sync_run') return { run: active, events: [], archived: null }
    return []
  })
  render(<App />)
  await screen.findByText('Connected')
  click('Tests')
  change('Test suite', 'qualification')
  expect(screen.queryByRole('option', { name: /Training data check/ })).toBeNull()
  expect(screen.queryByRole('option', { name: 'Extended held-out' })).toBeNull()
  change('Configuration', 'heldout')
  change('Repetitions', '3')
  change('Schedule seed', '72')
  change('Test suite', adapter.suite)
  expect(screen.getByRole('option', { name: 'Phase 1 adapter' })).toBeTruthy()
  expect(screen.getByLabelText<HTMLSelectElement>('Fixture set').value).toBe('baseline')
  if (configuration !== 'baseline') change('Fixture set', configuration)
  expect(!!screen.queryByText(/Model weights stay unchanged/)).toBe(configuration.startsWith('train'))
  const candidate = screen.getByRole<HTMLSelectElement>('combobox', { name: 'Candidate model' })
  expect(candidate.name).toBe('candidate_model')
  expect([...candidate.options].map((option) => option.value)).toEqual([health.model])
  expect(screen.getByText(/A\/A control/).textContent).toContain(`Two batches of ${count} fixtures`)
  expect(screen.getAllByText(health.digest)).toHaveLength(2)
  for (const [label, name, value] of [
    ['Baseline model', 'baseline_model', 'qwen3.5:9b'],
    ['Fixtures directory', 'fixtures_dir', directory],
  ]) {
    const field = screen.getByLabelText<HTMLInputElement>(label)
    expect(field.name).toBe(name)
    expect(field.value).toBe(value)
    expect(field.readOnly).toBe(true)
  }
  expect(screen.queryByLabelText('Schedule seed')).toBeNull()
  click('Run Phase 1 adapter')
  await screen.findByText('Cancel')
  expect(invoke.mock.calls.filter(([cmd]) => cmd === 'start_run')).toEqual([
    ['start_run', { settings: adapter }],
  ])
})

const candidate = { candidate_model: 'violett-adapter-1', candidate_digest: '3'.repeat(64) }

it('labels adapter outcomes by the recorded arm and leaves inference errors unscored', () => {
  const adapter: Run = {
    ...run, status: 'failed', settings: { ...settings, suite: 'phase_1_adapter', ...candidate },
  }
  const results = [
    { task: 'heldout-planning-1', arm: 'candidate', status: 'succeeded', error: null },
    { task: 'heldout-planning-1', arm: 'baseline', status: 'failed', error: 'incorrect_reasoning' },
    { task: 'heldout-memory-1', arm: 'baseline', status: 'failed', error: 'inference_failure' },
  ]
  const completed = results.map((data, seq) => ({
    seq, utc, kind: 'task_completed', data: { ...coords, ...data },
  }))
  const inspect = vi.fn()
  const remote = { run: adapter, report: null, events: completed }
  render(<RemoteResults remote={remote} inspect={inspect} details={vi.fn()} exportReport={vi.fn()} explore={vi.fn()} />)
  expect(screen.getByRole('row', { name: /Heldout-planning-1 · candidate .* Pass/ })).toBeTruthy()
  expect(screen.getByRole('row', { name: /Heldout-planning-1 · baseline .* Miss/ })).toBeTruthy()
  expect(screen.getByRole('row', { name: /Heldout-memory-1 · baseline .* Unknown/ })).toBeTruthy()
  click('Heldout-planning-1 · candidate')
  expect(inspect).toHaveBeenCalledWith('candidate/heldout-planning-1/1')
})

it('distinguishes the Ollama default from the requested mode in model identity', () => {
  render(<Timeline events={[{
    seq: 1, kind: 'model_identity', utc,
    data: { thinking_capable: true, thinking_default: true, thinking: false },
  }]} />)
  expect(screen.getByText('Thinking supported').nextElementSibling?.textContent).toBe('Yes')
  expect(screen.getByText('Thinking default').nextElementSibling?.textContent).toBe('Yes')
  expect(screen.getByText('Thinking requested').nextElementSibling?.textContent).toBe('No')
})

it('opens the worker error after the last completed adapter task', () => {
  const failed: Run = {
    ...run, settings: { ...settings, suite: 'phase_1_adapter', ...candidate },
    status: 'failed', error: 'digest_mismatch',
  }
  const failure = {
    exception_type: 'ModelError', reason: 'execution', error: 'digest_mismatch',
    message: 'The worker could not complete the benchmark.', failure_source: 'runtime',
  }
  render(<TraceInspector run={failed} events={[
    { seq: 1, utc, kind: 'task_completed', data: { ...coords, arm: 'baseline', total: 20 } },
    { seq: 2, utc, kind: 'error', data: failure },
    { seq: 3, utc, kind: 'run_completed', data: { status: 'failed' } },
  ]} />)
  for (const detail of ['ModelError', 'execution', 'digest_mismatch', failure.message]) {
    expect(screen.getByText(detail)).toBeTruthy()
  }
})
const paired: Health = {
  ...health,
  report_v: 1,
  ...candidate,
  suites: [...health.suites, 'phase_1_adapter'],
}

it.each([
  ['heldout', 10],
  ['heldout_ext', 30],
  ['train_v4', 40],
  ['train_v5', 60],
])('pins both digests for an approved %s comparison', async (configuration, count) => {
  const adapter = { ...settings, suite: 'phase_1_adapter', configuration, ...candidate }
  const active = { ...run, settings: adapter }
  invoke.mockImplementation(async (cmd) => {
    if (cmd === 'agent_health') return paired
    if (cmd === 'start_run') return active
    if (cmd === 'sync_run') return { run: active, events: [], archived: null }
    return []
  })
  render(<App />)
  await screen.findByText('Connected')
  click('Tests')
  change('Test suite', adapter.suite)
  const field = screen.getByLabelText<HTMLSelectElement>('Candidate model')
  expect(field.value).toBe(health.model)
  expect([...field.options].map((option) => option.value)).toEqual([health.model, candidate.candidate_model])
  expect(screen.getAllByText(health.digest)).toHaveLength(2)
  change('Candidate model', candidate.candidate_model)
  change('Fixture set', configuration)
  expect(screen.getByText(/A\/B comparison/).textContent).toContain(`All ${count} fixtures`)
  expect(screen.getByText('Baseline digest')).toBeTruthy()
  expect(screen.getByText('Candidate digest')).toBeTruthy()
  expect(screen.getByText(health.digest)).toBeTruthy()
  expect(screen.getByText(candidate.candidate_digest)).toBeTruthy()
  click('Run Phase 1 adapter')
  await screen.findByText('Cancel')
  expect(invoke).toHaveBeenCalledWith('start_run', {
    settings: adapter,
    expected: { commit: health.commit, digest: health.digest },
  })
})

it('requires a fresh selection when the candidate approval changes', () => {
  const { result } = renderHook(() => useAgent(false, async () => {}))
  const start = vi.fn()
  const view = (h: Health) => (
    <Tests
      agent={{ ...result.current, health: h, checked: true, start }}
      monitor={vi.fn()}
      open={vi.fn()}
    />
  )
  const { rerender } = render(view(paired))
  change('Test suite', 'phase_1_adapter')
  change('Candidate model', candidate.candidate_model)
  const launch = screen.getByRole<HTMLButtonElement>('button', { name: 'Run Phase 1 adapter' })
  rerender(view({ ...paired, candidate_digest: '4'.repeat(64) }))
  expect(screen.getByRole('alert').textContent).toContain('Approval changed')
  expect(launch.disabled).toBe(true)
  change('Candidate model', candidate.candidate_model)
  expect(launch.disabled).toBe(false)
  expect(screen.getByText('4'.repeat(64))).toBeTruthy()
  rerender(view({ ...paired, candidate_digest: undefined }))
  expect(screen.queryByRole('option', { name: candidate.candidate_model })).toBeNull()
  expect(launch.disabled).toBe(true)
  change('Candidate model', health.model)
  expect(launch.disabled).toBe(false)
  expect(screen.getByText(/A\/A control/)).toBeTruthy()
  expect(start).not.toHaveBeenCalled()
})

it('refuses an adapter receipt with a different candidate digest', async () => {
  invoke.mockImplementation(async (cmd, args) => {
    if (cmd === 'agent_health') return paired
    if (cmd === 'start_run') {
      return { ...run, settings: { ...args.settings, candidate_digest: '4'.repeat(64) } }
    }
    return []
  })
  render(<App />)
  await screen.findByText('Connected')
  click('Tests')
  change('Test suite', 'phase_1_adapter')
  change('Candidate model', candidate.candidate_model)
  click('Run Phase 1 adapter')
  await screen.findByText(/receipt does not match the approved settings/)
  expect(invoke.mock.calls.some(([cmd]) => cmd === 'sync_run')).toBe(false)
})

it('validates qualification settings and cancels only the running ID', async () => {
  let latest: Run | null = null
  invoke.mockImplementation(async (cmd, args) => {
    if (cmd === 'list_reports') return []
    if (cmd === 'agent_health') return { ...health, latest }
    if (cmd === 'start_run') latest = { ...run, settings: args.settings }
    if (cmd === 'cancel_run') latest = { ...run, status: 'cancelling' }
    if (cmd === 'sync_run') return { run: latest, events: events.slice(args.after, 1), archived: null }
    return latest
  })
  render(<App />)
  await screen.findByText('Connected')
  click('Tests')
  change('Test suite', 'qualification')
  change('Configuration', 'heldout')
  change('Repetitions', '3')
  change('Schedule seed', '2147483648')
  expect(screen.getByRole('button', { name: 'Run Qualification' }).hasAttribute('disabled')).toBe(true)
  change('Schedule seed', '72')
  click('Run Qualification')
  await screen.findByText('Cancel')
  expect(invoke).toHaveBeenCalledWith('start_run', {
    settings: { ...settings, suite: 'qualification', configuration: 'heldout', repeats: 3, seed: 72 },
  })
  click('Cancel')
  await screen.findByText('cancelling')
  expect(invoke).toHaveBeenCalledWith('cancel_run', { id: run.id })
  expect(screen.getByRole('button', { name: 'Cancel' }).hasAttribute('disabled')).toBe(true)
})

it('preserves the cursor across invalid pages and loss of connectivity, never resubmitting a job', async () => {
  let requests = 0
  invoke.mockImplementation(async (cmd, args) => {
    if (cmd === 'agent_health') return { ...health, latest: run }
    if (cmd === 'list_reports') return []
    if (cmd === 'sync_run') {
      requests++
      if (requests === 1) return { run: done, events: events.slice(0, 2), archived: null }
      if (requests === 2) return { run: done, events: events.slice(4, 5), archived: null }
      if (requests === 3) throw 'Connection lost'
      return { run: { ...run, last_seq: 4 }, events: events.slice(args.after, 4), archived: null }
    }
  })
  render(<App />)
  click('Live inspector')
  await screen.findByText(/Invalid event sequence/)
  expect(screen.queryByText('<b>Visible answer</b>')).toBeNull()
  click('Retry now')
  await screen.findByText(/Connection lost/)
  click('Retry now')
  await screen.findByText('Result · 25')
  expect(
    invoke.mock.calls
      .filter(([cmd]) => cmd === 'sync_run')
      .slice(0, 4)
      .map(([, arg]) => arg.after),
  ).toEqual([0, 2, 2, 2])
  expect(invoke.mock.calls.some(([cmd]) => cmd === 'start_run')).toBe(false)
})

it('leaves a previously synced or deleted run alone when restarting', async () => {
  invoke.mockImplementation(async (cmd) =>
    cmd === 'agent_health' ? { ...health, latest: done, synced: true } : [],
  )
  render(<App />)
  await screen.findByText('Connected')
  click('Tests')
  expect(screen.queryByText('View results')).toBeNull()
  expect(invoke.mock.calls.some(([cmd]) => cmd === 'sync_run')).toBe(false)
  change('Test suite', 'compatibility')
  expect(screen.queryByLabelText('Approved model')).toBeNull()
  expect(screen.getByText('Run Compatibility')).toBeTruthy()
})

it('keeps archived qualification traces attached to the exact task and trial', async () => {
  const traced = events.map((e) => ({ ...e, data: { ...e.data, task: 'multistep', arm: 'full' } }))
  invoke.mockImplementation(async (cmd) => {
    if (cmd === 'agent_health') return null
    if (cmd === 'list_reports') return [{ ...entry, suite: 'baseline' }]
    if (cmd === 'load_report') return { id, report: example.report, remote: { ...remote, events: traced } }
  })
  render(<App />)
  await screen.findByText(/Injected · /)
  click('Full · Multistep · Passed')
  expect(await screen.findByText('Check the rate.')).toBeTruthy()
  click('Timeline')
  expect(screen.getByText('Tool verified · calculate')).toBeTruthy()
  click('Previous task')
  expect(screen.queryByText('Check the rate.')).toBeNull()
  click('Full event log')
  expect(screen.getByText('Execution order')).toBeTruthy()
  click('Experiments')
  expect(await screen.findByText('Measured efficiency')).toBeTruthy()
})

it('uses all attempts for per-pass costs and withholds missing usage and unsupported tails', () => {
  const values = Array.from({ length: 100 }, (_, i) => i + 1)
  expect(percentile(values.slice(0, 19), 95)).toBeNull()
  expect(percentile(values.slice(0, 20), 95)).toBe(19)
  expect(percentile(values.slice(0, 99), 99)).toBeNull()
  expect(percentile(values, 99)).toBe(99)
  const row = {
    total_tokens: 10,
    elapsed_ns: 500000,
    correct: true,
    status: 'succeeded',
    tool_calls: 2,
    unnecessary_calls: 1,
  }
  const stats = summarize([row, { ...row, correct: false }])
  expect(stats['Tokens / pass']).toBe('20')
  expect(stats['Unnecessary calls']).toBe('50%')
  expect(stats['Elapsed / pass']).toBe('1 ms')
  expect(summarize([row, { ...row, total_tokens: null }])['Tokens / pass']).toBe('—')
  expect(summarize([{ ...row, correct: null }])['Passes / 1k tokens']).toBe('—')
})

it('reopens a mixed Phase B schedule with separate execution, runtime and evaluation results', async () => {
  const metadata = { ...emptyMetadata, name: 'Baseline 49', engine: 'V1.1', notes: 'Review all exceptions' }
  const archived = { ...entry, suite: 'baseline', status: 'completed', attempts: 49, metadata }
  const original = {
    ...run,
    settings: { ...settings, suite: 'qualification' },
    status: 'failed',
    error: 'benchmark_failed',
  }
  const report = {
    ...example.report,
    rows: example.report.rows.map((row, index) =>
      index < 4
        ? { ...row, status: 'failed', error: 'output_limit' }
        : index < 8
          ? { ...row, tool_selection: false }
          : row,
    ),
  }
  const terminal = {
    seq: 2,
    utc,
    kind: 'run_completed',
    data: { status: original.status, error: original.error },
  }
  invoke.mockImplementation(async (cmd) => {
    if (cmd === 'agent_health') return { ...health, latest: original, synced: true }
    if (cmd === 'list_reports') return [archived]
    if (cmd === 'load_report')
      return { id, report, remote: { run: original, report, events: [events[0], terminal] } }
  })
  render(<App />)
  await screen.findByText('Completed')
  expect(screen.getByText('49 / 49 tasks captured')).toBeTruthy()
  expect(screen.getByText('4 runtime failures')).toBeTruthy()
  expect(screen.getByText('4 evaluation misses')).toBeTruthy()
  expect(screen.getByText('45').textContent).toContain('45 / 49')
  click('Run details')
  const modal = within(screen.getByRole('dialog'))
  for (const value of [metadata.name, metadata.notes, metadata.engine, run.commit, run.id])
    expect(modal.getByText(value)).toBeTruthy()
  fireEvent.click(modal.getByRole('button', { name: 'Close' }))
  click('History')
  change('statuses', 'completed')
  change('Search experiments', metadata.notes)
  expect(screen.getByText('Completed')).toBeTruthy()
  click('Tests')
  // The dashboard can finish reading local history before the asynchronous
  // health probe identifies the corresponding agent run.
  expect(await screen.findByText('Completed')).toBeTruthy()
  expect(screen.queryByText(/benchmark_failed/)).toBeNull()
  click(/Task inspector/)
  click('Full event log')
  expect(screen.getByText(/Execution completed/)).toBeTruthy()
  expect(screen.getByText('benchmark_failed')).toBeTruthy()
  expect(invoke.mock.calls.some(([cmd]) => cmd === 'start_run' || cmd === 'save_metadata')).toBe(false)
})
