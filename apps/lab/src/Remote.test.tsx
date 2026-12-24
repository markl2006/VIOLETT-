// @vitest-environment jsdom
import { clearMocks, mockIPC } from '@tauri-apps/api/mocks'
import { cleanup, fireEvent, render, renderHook, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { App } from './App'
import { modeKey } from './Navigation'
import { adapterFixtureSets, useAgent, type Health, type Run, type Observation } from './agent'
import { Phase1Results } from './Phase1'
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
  const adapter = { ...settings, context: 65536, suite: 'phase_1_adapter', configuration }
  const active = { ...run, settings: adapter }
  invoke.mockImplementation(async (cmd) => {
    if (cmd === 'agent_health') return { ...health, adapter_context: 65536, suites: [...health.suites, adapter.suite] }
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
  expect(screen.queryByRole('option', { name: 'Training data check v6' })).toBeNull()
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

it('labels adapter outcomes by arm and distinguishes model errors from unscored failures', () => {
  const adapter: Run = {
    ...run, status: 'failed', settings: { ...settings, suite: 'phase_1_adapter', ...candidate },
  }
  const results = [
    { task: 'heldout-planning-1', arm: 'candidate', status: 'succeeded', error: null },
    { task: 'heldout-planning-1', arm: 'baseline', status: 'failed', error: 'incorrect_reasoning' },
    { task: 'heldout-memory-1', arm: 'baseline', status: 'failed', error: 'inference_failure' },
    { task: 'heldout-memory-1', arm: 'candidate', status: 'failed', error: 'model_error:output_limit' },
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
  expect(screen.getByRole('row', { name: /Heldout-memory-1 · candidate .* 0 · Model error · output limit/ })).toBeTruthy()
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
  adapter_context: 65536,
  report_v: 1,
  ...candidate,
  suites: [...health.suites, 'phase_1_adapter'],
}

const fullHealth: Health = {
  ...paired, suites: [...paired.suites, 'phase_1_adapter_full'], adapter_identity: 'verified',
}
const fullSettings = { ...settings, context: 65536, suite: 'phase_1_adapter_full', ...candidate } as const
const familyApprovals = ['memory', 'planning', 'reasoning', 'robustness', 'tools'].map((family, i) => ({
  family, tag: `violett-adapter-v10-${family}:latest`, digest: String(5 + i).repeat(64),
}))
const molHealth = { ...fullHealth, family_approvals: familyApprovals }
const molSettings = { ...fullSettings, family_approvals: familyApprovals }

function phase1Report() {
  const result = { score_baseline: 0.3, score_candidate: 0.4, delta: 0.1, p_value: 0.125, passed: false }
  return {
    suite: fullSettings.suite, complete: true, passed: false,
    baseline_model: health.model, candidate_model: candidate.candidate_model,
    primary: { suite: 'heldout_ext', n: 30, ...result },
    suites: Object.fromEntries(Object.entries(adapterFixtureSets).map(([key, { count }]) => [key, {
      result: key === 'heldout_ext' ? result : { ...result, passed: true, p_value: 0.03 },
      traces: Array.from({ length: count }, (_, i) => ({
        id: key + '-' + i, family: 'planning', baseline_score: 0, candidate_score: 1,
        baseline_latency_ms: 201, candidate_latency_ms: 150,
      })),
    }])),
    family_summary: Object.fromEntries(['memory', 'planning', 'reasoning', 'robustness', 'tools'].map((family) =>
      [family, { baseline_rate: 0.5, candidate_rate: 0.5, wins: 5, losses: 5, ties: 46 }])),
  }
}

it('submits one approved Run All job, opens the primary gate inline and exports its single archive', async () => {
  const active = { ...run, settings: fullSettings }
  const report = phase1Report()
  let saved = false
  invoke.mockImplementation(async (cmd) => {
    if (cmd === 'agent_health') return fullHealth
    if (cmd === 'start_run') return active
    if (cmd === 'list_reports') return saved ? [{ ...entry, suite: fullSettings.suite }] : []
    const finished = { ...active, status: 'succeeded', last_seq: 0 }
    if (cmd === 'sync_run') {
      saved = true
      return { run: finished, events: [], archived: id }
    }
    if (cmd === 'load_report') return { id, report: null, remote: { run: finished, events: [], report } }
    if (cmd === 'export_report') return true
    return []
  })
  render(<App />)
  await screen.findByText('Connected')
  click('Tests')
  change('Test suite', 'phase_1_adapter')
  expect(screen.getByLabelText<HTMLSelectElement>('Candidate model').value).toBe(candidate.candidate_model)
  expect(screen.getByText(/All 9 sets · 280 fixtures per model/)).toBeTruthy()
  fireEvent.click(screen.getByText('Debug a single fixture set'))
  change('Fixture set', 'train_v6')
  expect(screen.getByLabelText<HTMLInputElement>('Fixtures directory').value).toBe('benchmarks/phase_1_adapter/fixtures_train_v6')
  expect(screen.getByText(/Adapter v8 excludes these examples from training/)).toBeTruthy()
  expect(screen.getByRole('button', { name: 'Run single set' }).classList.contains('secondary')).toBe(true)
  click('Run All')
  await screen.findByText('PRIMARY GATE')
  expect(invoke.mock.calls.filter(([cmd]) => cmd === 'start_run')).toEqual([
    ['start_run', { settings: fullSettings, expected: { commit: health.commit, digest: health.digest } }],
  ])
  expect(screen.queryByRole('button', { name: 'View results' })).toBeNull()
  expect(screen.getByText('Did not pass')).toBeTruthy()
  expect(screen.getAllByText('DIAGNOSTIC')).toHaveLength(8)
  const v6 = screen.getByText('Training data check v6 · 50')
  expect(v6.closest('summary')?.textContent).toContain('DIAGNOSTIC')
  fireEvent.click(v6)
  expect(within(screen.getByRole('table', { name: 'Training data check v6' })).getAllByRole('row')).toHaveLength(51)
  fireEvent.click(screen.getByText('PRIMARY'))
  const primary = screen.getByRole('table', { name: 'Extended held-out' })
  expect(within(primary).getAllByRole('row')).toHaveLength(31)
  expect(within(primary).getByRole('row', { name: 'heldout_ext-0 planning 0 1 201 150' })).toBeTruthy()
  expect(within(screen.getByRole('table', { name: 'Family summary' })).getAllByRole('row')).toHaveLength(6)
  click('Export')
  expect(invoke).toHaveBeenCalledWith('export_report', { id })
})

it('requires the thinking profile and all family approvals on the returned receipt', async () => {
  invoke.mockImplementation(async (cmd, args) => {
    if (cmd === 'agent_health') return molHealth
    if (cmd === 'start_run') {
      const altered = familyApprovals.map((model, i) => i ? model : { ...model, digest: 'c'.repeat(64) })
      return { ...run, settings: { ...args.settings, family_approvals: altered } }
    }
    return []
  })
  render(<App />)
  await screen.findByText('Connected')
  click('Tests')
  change('Test suite', 'phase_1_adapter')
  expect(screen.getByDisplayValue('65,536 tokens · Thinking on')).toBeTruthy()
  for (const model of familyApprovals) {
    expect(screen.getByText(model.tag)).toBeTruthy()
    expect(screen.getByText(model.digest)).toBeTruthy()
  }
  click('Run All')
  await screen.findByText(/receipt does not match the approved settings/)
  expect(invoke).toHaveBeenCalledWith('start_run', {
    settings: molSettings, expected: { commit: health.commit, digest: health.digest },
  })
  expect(invoke.mock.calls.some(([cmd]) => cmd === 'sync_run')).toBe(false)
})

it('blocks legacy adapter launch and stale family pins while keeping single-set settings separate', async () => {
  const { result } = renderHook(() => useAgent(false, async () => {}))
  const start = vi.fn().mockResolvedValue(false)
  const view = (changes: Partial<Health>) => (
    <Tests agent={{ ...result.current, health: { ...molHealth, ...changes }, checked: true, start }}
      monitor={vi.fn()} open={vi.fn()} />
  )
  const { rerender } = render(view({ adapter_context: undefined }))
  change('Test suite', 'phase_1_adapter')
  const launch = screen.getByRole<HTMLButtonElement>('button', { name: 'Run All' })
  expect(launch.disabled).toBe(true)
  expect(screen.getByRole('alert').textContent).toContain('65,536-token context')
  rerender(view({ adapter_context: 32768 }))
  expect(launch.disabled).toBe(true)
  rerender(view({}))
  expect(launch.disabled).toBe(false)
  fireEvent.click(screen.getByText('Debug a single fixture set'))
  click('Run single set')
  expect(start).toHaveBeenCalledWith({ ...fullSettings, suite: 'phase_1_adapter' })
  const altered = familyApprovals.map((model, i) => i ? model : { ...model, digest: 'c'.repeat(64) })
  rerender(view({ family_approvals: altered }))
  expect(launch.disabled).toBe(true)
  expect(screen.getByRole('alert').textContent).toContain('Approval changed')
})

it('displays MoL routing metrics and the model used on each task without changing the primary', () => {
  const single = phase1Report()
  const diagnostic = {
    result: {
      ...single.suites.heldout.result,
      family_deltas: Object.fromEntries(familyApprovals.map(({ family }) => [family, 0.25])),
    },
    traces: Array.from({ length: 40 }, (_, i) => ({
      id: 'heldout-' + i, family: 'planning', baseline_score: 0, candidate_score: 1,
      baseline_latency_ms: 10, candidate_latency_ms: 20, candidate_model: familyApprovals[1].tag,
      routing_predicted: 'planning', routing_correct: true,
    })),
  }
  const routed = {
    result: { ...diagnostic.result, routing_accuracy: 0.975 },
    traces: diagnostic.traces.map((t, i) => i ? t : {
      ...t, routing_predicted: 'base', routing_correct: false, candidate_model: health.model,
      candidate_score: 0, candidate_error: 'model_error:provider_timeout',
    }),
  }
  const suites = {
    ...single.suites, phase_1_adapter_mol_oracle: diagnostic, phase_1_adapter_mol_router: routed,
  }
  const view = (children: object) => <Phase1Results remote={{
    run: { ...run, settings: molSettings, status: 'succeeded' },
    events: [{ seq: 1, utc, kind: 'task_started', data: { total: 640 } }],
    report: { ...single, suites: children },
  }} exportReport={vi.fn()} />
  const { rerender } = render(view(suites))
  expect(screen.getByText('Did not pass')).toBeTruthy()
  expect(screen.getAllByText('DIAGNOSTIC')).toHaveLength(10)
  expect(screen.getByText('Routing accuracy · 97.5%')).toBeTruthy()
  fireEvent.click(screen.getByText('MoL · Router · 40'))
  const table = screen.getByRole('table', { name: 'MoL · Router' })
  expect(within(table).getAllByRole('row')).toHaveLength(41)
  expect(screen.getByText(/probability of at least 0.45/)).toBeTruthy()
  expect(within(table).getByRole('cell', { name: '0 · Model error · provider timeout' })).toBeTruthy()
  expect(within(table).getByRole('row', { name: /heldout-0 planning base No qwen3.5:9b/ })).toBeTruthy()
  expect(within(table).getByRole('row', { name: /heldout-1 planning planning Yes violett-adapter-v10-planning/ })).toBeTruthy()
  expect(within(screen.getByLabelText('MoL · Router family deltas')).getAllByText('Δ +0.250')).toHaveLength(5)
  rerender(view(single.suites))
  expect(screen.getByRole('alert').textContent).toContain('Scores withheld')
})

it('keeps repeated MoL candidates distinct and accounts for both 40-task diagnostics', () => {
  const { result } = renderHook(() => useAgent(false, async () => {}))
  const progress = {
    run: { ...run, settings: molSettings }, archived: null,
    events: [undefined, 'phase_1_adapter_mol_oracle', 'phase_1_adapter_mol_router'].map((mol_suite, seq) => ({
      seq, utc, kind: 'task_completed',
      data: { ...coords, mol_suite, arm: 'candidate', task: 'heldout-memory-1', total: 640 },
    })),
  }
  const { unmount } = render(<Tests agent={{ ...result.current, health: molHealth, checked: true, progress }}
    monitor={vi.fn()} open={vi.fn()} />)
  expect(screen.getByText('Baseline 0/280')).toBeTruthy()
  expect(screen.getByText('Candidate 3/360')).toBeTruthy()
  unmount()
  render(<TraceInspector run={progress.run} events={progress.events} />)
  expect(screen.getByRole('button', { name: /Heldout-memory-1\s*Candidate/ })).toBeTruthy()
  expect(screen.getByRole('button', { name: /Heldout-memory-1\s*MoL oracle/ })).toBeTruthy()
  expect(screen.getByRole('button', { name: /Heldout-memory-1\s*MoL router/ })).toBeTruthy()
})

it('shows eight-set archives but withholds incomplete nine-set reports', () => {
  const report = phase1Report()
  delete report.suites.train_v6
  const view = (total: number) => (
    <Phase1Results remote={{
      run: { ...run, settings: { ...fullSettings, context: 8192 }, status: 'succeeded' },
      events: [{ seq: 1, utc, kind: 'task_started', data: { total } }],
      report,
    }} exportReport={vi.fn()} />
  )
  const { rerender } = render(view(460))
  expect(screen.getByText('PRIMARY GATE')).toBeTruthy()
  expect(screen.getAllByText('DIAGNOSTIC')).toHaveLength(7)
  rerender(view(560))
  expect(screen.getByRole('alert').textContent).toContain('Scores withheld')
  expect(screen.queryByText('PRIMARY GATE')).toBeNull()
})

it('rejects missing, mismatched or stale approvals without silently selecting the baseline', () => {
  const { result } = renderHook(() => useAgent(false, async () => {}))
  const start = vi.fn()
  const view = (changes: Partial<Health>) => (
    <Tests agent={{ ...result.current, health: { ...fullHealth, ...changes }, checked: true, start }}
      monitor={vi.fn()} open={vi.fn()} />
  )
  const { rerender } = render(view({ adapter_identity: 'model_identity_mismatch' }))
  change('Test suite', 'phase_1_adapter')
  const launch = screen.getByRole<HTMLButtonElement>('button', { name: 'Run All' })
  expect(launch.disabled).toBe(true)
  expect(screen.getByRole('alert').textContent).toContain('model_identity_mismatch')
  const field = screen.getByLabelText<HTMLSelectElement>('Candidate model')
  expect(field.value).toBe(candidate.candidate_model)
  rerender(view({ adapter_identity: undefined }))
  expect(launch.disabled).toBe(true)
  rerender(view({ landscape: { v: 1, ready: false } }))
  expect(launch.disabled).toBe(true)
  expect(screen.getByRole('alert').textContent).toContain('Run Diagnostic')
  rerender(view({}))
  expect(launch.disabled).toBe(false)
  rerender(view({ candidate_digest: '5'.repeat(64) }))
  expect(field.value).toBe('')
  expect(launch.disabled).toBe(true)
  change('Candidate model', health.model)
  expect(launch.disabled).toBe(true)
  fireEvent.submit(launch.form!)
  expect(start).not.toHaveBeenCalled()
})

it.each(['train_v3', 'train_v6'])('keeps an unapproved candidate empty and offers %s only as an explicit single-set control', async (configuration) => {
  const { result } = renderHook(() => useAgent(false, async () => {}))
  const start = vi.fn().mockResolvedValue(true)
  const missing: Health = {
    ...fullHealth, candidate_model: undefined, candidate_digest: undefined, adapter_identity: 'unapproved_candidate',
  }
  render(<Tests agent={{ ...result.current, health: missing, checked: true, start }}
    monitor={vi.fn()} open={vi.fn()} />)
  change('Test suite', 'phase_1_adapter')
  expect(screen.getByLabelText<HTMLSelectElement>('Candidate model').value).toBe('')
  expect(screen.getByRole('alert').textContent).toContain('No approved candidate')
  expect(screen.getByRole<HTMLButtonElement>('button', { name: 'Run All' }).disabled).toBe(true)
  fireEvent.click(screen.getByText('Debug a single fixture set'))
  expect(screen.getByRole<HTMLButtonElement>('button', { name: 'Run single set' }).disabled).toBe(true)
  change('Candidate model', health.model)
  change('Fixture set', configuration)
  click('Run single set')
  expect(start).toHaveBeenCalledWith({ ...settings, context: 65536, suite: 'phase_1_adapter', configuration })
})

it('counts completed tasks separately for each arm while a full run is in progress', () => {
  const { result } = renderHook(() => useAgent(false, async () => {}))
  const progress = {
    run: { ...run, settings: fullSettings }, archived: null,
    events: ['baseline', 'baseline', 'candidate', 'candidate'].map((arm, seq) => ({
      seq, utc, kind: seq === 3 ? 'task_started' : 'task_completed', data: { ...coords, arm },
    })),
  }
  render(<Tests agent={{ ...result.current, health: fullHealth, checked: true, progress }}
    monitor={vi.fn()} open={vi.fn()} />)
  expect(screen.getByText('Baseline 2/280')).toBeTruthy()
  expect(screen.getByText('Candidate 1/280')).toBeTruthy()
  expect(screen.getByRole<HTMLButtonElement>('button', { name: 'Run All' }).disabled).toBe(true)
})

it.each([
  ['heldout', 10],
  ['heldout_ext', 30],
  ['train_v4', 40],
  ['train_v5', 60],
])('pins both digests for an approved %s comparison', async (configuration, count) => {
  const adapter = { ...settings, context: 65536, suite: 'phase_1_adapter', configuration, ...candidate }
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
