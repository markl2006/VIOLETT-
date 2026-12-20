// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, renderHook, screen, waitFor, within } from '@testing-library/react'
import { clearMocks, mockIPC } from '@tauri-apps/api/mocks'
import { afterEach, expect, it, vi } from 'vitest'
import { useAgent, type Agent, type Remote, type Settings } from '../agent'
import { Compare } from '../Compare'
import { HistoryView } from '../HistoryView'
import { Landscape } from '../Landscape'
import { example, type Entry } from '../library'
import { RemoteResults } from '../RemoteResults'
import { Tests, canStart } from '../Tests'
import { TraceInspector } from '../Trace'
import { PhaseFComparison } from './Comparison'
import { TrialProgress } from './Progress'
import { PhaseFResults } from './Results'
import { defaultProfile, encodeProfile, type Profile } from './profile'
import { phaseFReport, type Estimate, type Experiment, type Trial } from './model'

afterEach(() => {
  cleanup()
  clearMocks()
})
const model = 'qwen3.5:9b'
const digest = 'd'.repeat(64)
const utc = '2026-12-19T10:00:00Z'
const noop = () => {}
const select = (label: string, value: string) =>
  fireEvent.change(screen.getByLabelText(label), { target: { value } })
const click = (name: string) => fireEvent.click(screen.getByRole('button', { name }))

function fixture(id = 'a', options: Partial<Profile> = {}) {
  const commit = id.repeat(40)
  const p = { ...defaultProfile, ...options }
  const configuration = encodeProfile(p)
  const settings: Settings = { suite: 'phase_f', model, context: 8192, configuration, repeats: p.repeats, seed: 313 }
  const arms = p.preset === 'ablation' ? ['F', 'without_' + p.ablation] : ['A','A2','B','C','D','E','F']
  const rows: Trial[] = arms.flatMap((arm) => ['reasoning','planning'].map((family) => {
    const success = family === 'reasoning' || arm === 'F'
    return {
      arm, family, repeat: 1, task: family + '01', cluster: family + '-1', parameters: { steps: 4 },
      difficulty: 1, variant: 'minimal', success, failure: success ? null : 'incorrect_reasoning',
      strategy: 'direct', integrity: true, missing: false, elapsed_ns: 2e9, gpu_pct: 80, vram_mib: 2000,
      metrics: { verified: success }, modules: p.detail === 'trace' ? ['verification'] : [],
      operations: p.detail === 'trace' ? [{ op: 'read', ok: true, error: null }] : [],
      calls: [{ input_tokens: 120, output_tokens: 100, duration_ns: 2e9, eval_ns: 1e9, load_ns: 1e8,
        prompt_eval_ns: 9e8, elapsed_ns: 2e9, output_bytes: 202, input_bound: 300, output_cap: 1024,
        completed: true, error: null }],
    }
  }))
  const estimate: Estimate = {
    tasks: 2, pairs: 2, clusters: 2, valid: true, excluded: 0, left: 1, right: 0.5, difference: 0.5,
    low: 0, high: 1, wins: 1, losses: 0, ties: 1, adjusted_p: null, target_clusters: null,
  }
  const order = { pairs: 1, difference: 0 }
  const report: Experiment = {
    suite: 'phase_f', scope: 'injected', complete: true, seed: 313, repeats: settings.repeats,
    checks: {
      model: { tag: model, digest, quantization: 'Q4' }, version: 'mock-v1',
      gpu_before: { name: 'simulated', driver: 'mock' },
    },
    manifest: {
      v: 2, stage: 'pilot', split: 'development', claims: false, context: 8192, commit,
      generator: 'tasks-v2', scorer: 'checks-v2', prompt_version: 'prompts-v2', eligibility: 'v2',
      instructions: 'f'.repeat(64), environment: 'env-v2', regression: 'regression-v2',
      thinking: false, temperature: 0.2, top_p: 0.9, seed_rule: 'test_seeds', budget_policy: 'v2',
      dataset: 'e'.repeat(64), mode: p.mode, configuration, arms, max_calls: 6, max_output: 2048,
      seconds: 120, total_limit: p.mode === 'practical' ? null : 8192,
    },
    rows,
    summary: {
      contrasts: Object.fromEntries(arms.filter((a) => a !== 'A2' && a !== 'F').map((a) => [a, estimate])),
      aa: { ...estimate, left: 0.5, difference: 0, low: 0, high: 0, wins: 0, ties: 2 },
      aa_ok: false, aa_margin: 0.05, aa_min_clusters: 30, integrity: Object.fromEntries(arms.map((a) => [a, null])),
      by_family: { family_planning: estimate }, by_arm: {}, order: { full_first: order, full_last: order },
      matched: estimate, missing: 0, unknown_outcomes: 0, comparable: true,
    },
  }
  const remote: Remote = {
    run: { settings, id, commit, status: 'succeeded', utc, last_seq: 0, error: null },
    events: [{ seq: 0, utc, kind: 'run_started', data: { digest } }], report,
  }
  const entry: Entry = {
    id, model, suite: 'phase_f', digest, utc, complete: true, importedAt: 1, scope: report.scope, remoteId: id,
    commit, attempts: rows.length, status: 'completed',
  }
  return { report, remote, entry }
}

function local(...pilots: ReturnType<typeof fixture>[]) {
  const invoke = vi.fn(async (cmd: string, args: unknown) => {
    if (cmd === 'read_references') return []
    const { id } = args as { id: string }
    const data = pilots.find((p) => p.entry.id === id)
    if (!data || cmd !== 'load_report') throw Error('Unexpected command')
    return { id, remote: data.remote, report: null }
  })
  mockIPC(invoke)
  return invoke
}

it('only launches approved Phase F profiles with opted-in health and a successful diagnostic', async () => {
  const start = vi.fn(async () => true)
  const monitor = vi.fn()
  const agent = {
    health: {
      commit: 'a'.repeat(40), digest, model, research: true, phase_f: true, report_v: 1,
      suites: ['diagnostic','phase_f'], contexts: [8192], landscape: { v: 1, ready: true },
      gpu: example.report.checks.gpu_before, ollama: { residency: 'cold' },
    },
    checked: true, observedAt: Date.now(), start,
  } as unknown as Agent
  expect(canStart(agent, 'phase_f')).toBe(true)
  for (const override of [{ phase_f: false }, { report_v: undefined }, { research: false },
    { landscape: { v: 1 as const, ready: false } }]) {
    expect(canStart({ ...agent, health: { ...agent.health!, ...override } }, 'phase_f')).toBe(false)
  }
  render(<Tests agent={agent} monitor={monitor} open={noop} />)
  select('Test suite', 'phase_f')
  expect(screen.queryByText(/held-out/i)).toBeNull()
  expect(screen.getByText(/UTF-8 byte ceiling/)).toBeTruthy()
  click('Run Quick Check')
  await waitFor(() => expect(monitor).toHaveBeenCalledOnce())
  expect(start).toHaveBeenCalledWith(fixture().remote.run.settings)
  select('Development preset', 'capability')
  select('Capability', 'longitudinal')
  select('Difficulty', '3')
  select('Configurations', 'core')
  select('Repetitions', '2')
  select('Inference budget', 'compact')
  select('Diagnostic depth', 'summary')
  select('Experimental mode', 'equal_budget')
  click('Run Capability Test')
  expect(start).toHaveBeenLastCalledWith(expect.objectContaining({
    configuration: 'capability:longitudinal:3:core:equal_budget:compact:summary', repeats: 2,
  }))
  select('Development preset', 'ablation')
  select('Compare Full without', 'adaptive')
  click('Run Cognitive Ablation')
  expect(start).toHaveBeenLastCalledWith(expect.objectContaining({
    configuration: 'ablation:all:3:adaptive:equal_budget:compact:summary',
  }))
  select('Development preset', 'full')
  click('Run Full Development Pilot')
  expect(start).toHaveBeenLastCalledWith(expect.objectContaining({
    configuration: 'full:all:3:core:equal_budget:compact:summary',
  }))
  select('Development preset', 'regression')
  click('Run Regression Test')
  expect(start).toHaveBeenLastCalledWith(expect.objectContaining({
    configuration: 'regression:all:3:core:equal_budget:compact:summary',
  }))
})

it('binds phase F to the reviewed model and rejects an altered receipt', async () => {
  const { remote: { run } } = fixture()
  const expected = { commit: run.commit, digest }
  const invoke = vi.fn(async (cmd: string, _args: unknown) => {
    if (cmd === 'agent_health') return { ...expected, phase_f: true, latest: null }
    if (cmd === 'start_run') return { ...run, settings: { ...run.settings, configuration: 'heldout' } }
    throw new Error(cmd)
  })
  mockIPC(invoke)
  const { result } = renderHook(() => useAgent(true, async () => {}))
  await waitFor(() => expect(result.current.checked).toBe(true))
  await act(async () => { expect(await result.current.start(run.settings)).toBe(false) })
  expect(invoke).toHaveBeenCalledWith('start_run', { settings: run.settings, expected })
  expect(result.current.progress).toBeNull()
})

it('uses observed throughput only after three trials and identifies incomplete inference separately', () => {
  const { remote } = fixture()
  const run = { ...remote.run, status: 'running' as const }
  const events = [1, 2, 3, 4].map((n) => ({
    utc: utc.replace(':00Z', ':0' + n + 'Z'), seq: n, kind: n === 4 ? 'task_started' : 'task_completed',
    data: {
      family: 'planning', scored: true, total: 10, task: 'planning0' + n, arm: 'F', repeat: 1,
      ...(n === 2 ? { status: 'failed', missing: true, error: 'inference_failure' } :
        n < 4 ? { status: 'succeeded', missing: false, error: null } : {}),
    },
  }))
  const view = render(<TrialProgress run={run} events={events.slice(0,2)} />)
  expect(screen.queryByText(/min left/)).toBeNull()
  view.rerender(<TrialProgress run={run} events={events} />)
  expect(screen.getByText(/Planning · PRIME Full · 3 complete · 7 remaining/)).toBeTruthy()
  expect(screen.getByText(/60 trials\/min · About 1 min left/)).toBeTruthy()
  expect(screen.getByText(/1 failed or unscored · 1 with missing evidence/)).toBeTruthy()
  view.rerender(<TraceInspector run={run} events={events} />)
  expect(screen.getByText('3 / 10 trials')).toBeTruthy()
  expect(screen.getByText('Unknown')).toBeTruthy()
})

it('reopens a local development archive with denominators, controls, clusters and cost coverage', async () => {
  const pilot = fixture()
  const invoke = local(pilot)
  render(<Landscape entries={[pilot.entry]} selected={pilot.entry} agent={{} as Agent} tests={noop}
    open={noop} compare={noop} monitor={noop} />)
  expect(await screen.findByText('Injected software control')).toBeTruthy()
  expect(screen.getByText('A/A · Too few clusters')).toBeTruthy()
  expect(screen.getByText('Full integrity · Untested')).toBeTruthy()
  expect(screen.getByText('0 pp to +100 pp')).toBeTruthy()
  expect(screen.getByText('14 / 14 complete · 0 unknown outcomes')).toBeTruthy()
  expect(screen.getByRole('region', { name: 'Capability' }).textContent).toContain('Planning')
  click('Paired estimates')
  expect(screen.getByRole('table', { name: 'Phase F paired estimates' }).textContent).toContain('Full − PRIME Core')
  expect(screen.getByText('Planning')).toBeTruthy()
  click('Cost')
  select('Resource', 'tokens')
  const cost = screen.getByRole('table', { name: 'Completion and cost per trial' })
  expect(within(cost).getByRole('row', { name: /PRIME Full/ }).textContent).toContain('220 tokens')
  expect(invoke.mock.calls.map(([cmd]) => cmd).sort()).toEqual(['load_report', 'read_references'])
})

it('withholds invalid comparisons and separates observed gaps from investigation suggestions', async () => {
  const { report, remote } = fixture()
  report.rows[0].success = null
  report.rows[0].missing = true
  report.rows[0].failure = 'inference_failure'
  report.rows[0].calls[0].input_tokens = null
  report.summary.contrasts.A = { ...report.summary.contrasts.A, valid: false, excluded: 1, pairs: 1 }
  report.summary.missing = 1
  report.summary.unknown_outcomes = 1
  const inspect = vi.fn()
  render(<RemoteResults remote={remote} inspect={inspect} details={noop} explore={noop} exportReport={noop} />)
  expect(await screen.findByText('Quick Check · Practical')).toBeTruthy()
  select('Paired baseline', 'A')
  expect(screen.getByText(/Comparison withheld/)).toBeTruthy()
  expect(screen.queryByText('Task results')).toBeNull()
  click('Failure inspector')
  select('Observed outcome', 'missing')
  expect(screen.getByText('Bare Qwen · Unknown')).toBeTruthy()
  expect(screen.getByText('Incomplete')).toBeTruthy()
  expect(screen.getByText('Suggested investigation · Hypothesis only')).toBeTruthy()
  expect(screen.getAllByText('Read · Succeeded')).toHaveLength(2)
  click('Open timeline')
  expect(inspect).toHaveBeenCalledWith('A/reasoning01/1')
  click('Cost')
  select('Resource','tokens')
  expect(screen.getByRole('row', { name: /Bare Qwen.*220 tokens/ }).textContent).toContain('1 / 2')
  expect(screen.getByRole('row', { name: /PRIME Full.*220 tokens/ }).textContent).toContain('1 / 2')
  select('Cost workload', 'eligible')
  expect(screen.getByRole('row', { name: /PRIME Full.*220 tokens/ }).textContent).toContain('2 / 2')
})

it('does not invent module activity or operations for a summary-only report', () => {
  const { report } = fixture('a', { detail: 'summary' })
  render(<PhaseFResults report={report} />)
  expect(screen.getByText(/Summary depth/)).toBeTruthy()
  click('Failure inspector')
  expect(screen.queryByText('Operation outcomes')).toBeNull()
})

it('fails closed when completed archives disagree with settings, scope or receipt', () => {
  const { remote, report } = fixture()
  expect(phaseFReport(remote)).toBe(report)
  expect(phaseFReport({ ...remote, events: [] })).toBeUndefined()
  expect(phaseFReport({ ...remote, run: { ...remote.run, commit: 'f'.repeat(40) } })).toBeUndefined()
  for (const changed of [{ complete: false }, { seed: 21 }, { scope: 'unknown' },
    { manifest: { ...report.manifest, split: 'validation' } },
    { manifest: { ...report.manifest, mode: 'equal_budget' } }]) {
    expect(phaseFReport({ ...remote, report: { ...report, ...changed } })).toBeUndefined()
  }
})

it('compares shared task populations across revisions and refuses mismatched protocols', async () => {
  const previous = fixture()
  const updated = fixture('b')
  previous.report.rows.find((r) => r.arm === 'F')!.success = false
  const matched = fixture('c', { mode: 'equal_budget' })
  local(updated, previous, matched)
  render(<Compare entries={[updated.entry, previous.entry, matched.entry]} />)
  expect(await screen.findByText('Phase F development pilots')).toBeTruthy()
  expect(screen.getByText('+50 pp')).toBeTruthy()
  expect(screen.getByText(/Cross-run uncertainty is unavailable/)).toBeTruthy()
  select('Baseline experiment', 'c')
  expect((await screen.findByRole('alert')).textContent).toContain('Practical and equal-budget protocols differ')
  expect(screen.queryByText('+50 pp')).toBeNull()
})

it('blocks cross-run estimates on missing observations, different tasks or scorer revisions', () => {
  const left = fixture().report
  const right = fixture('b').report
  right.rows.at(-1)!.task = 'other'
  right.manifest.scorer = 'revised'
  const view = () => <PhaseFComparison left={left} right={right} same={false} blockers={[]} />
  const { rerender } = render(view())
  expect(screen.getByRole('alert').textContent).toContain('benchmark')
  right.manifest.scorer = left.manifest.scorer
  rerender(view())
  expect(screen.getByRole('alert').textContent).toContain('task populations')
  right.rows.at(-1)!.missing = true
  rerender(view())
  expect(screen.getByRole('alert').textContent).toContain('measurements are missing')
})

it('uses recorded estimates for a single ablation run and reverses interval direction', async () => {
  const pilot = fixture('a', { preset: 'ablation', ablation: 'adaptive' })
  local(pilot)
  render(<Compare entries={[pilot.entry]} />)
  expect(await screen.findByText('Configurations within one pilot')).toBeTruthy()
  expect(screen.getByText('+50 pp')).toBeTruthy()
  select('Baseline configuration', 'F')
  expect(screen.getByRole('alert').textContent).toContain('different configurations')
  select('Candidate configuration', 'without_adaptive')
  expect(screen.getByText('-50 pp')).toBeTruthy()
  expect(screen.getByText('-100 pp to 0 pp')).toBeTruthy()
})

it('reads history facets on demand and keeps unreadable and incomplete items accessible', async () => {
  const pilot = fixture()
  const invoke = local(pilot)
  const open = vi.fn()
  const entries = [pilot.entry, { ...pilot.entry, id: 'bad' },
    { ...pilot.entry, id: 'failed', complete: false, status: 'failed' }]
  render(<HistoryView entries={entries} open={open} busy={false} pick={noop} remove={noop} edit={noop}
    exportReport={noop} example={noop} />)
  expect(invoke).not.toHaveBeenCalled()
  fireEvent.click(screen.getByText(/Filter by revision/))
  expect(await screen.findByText(/Unreadable reports · 1/)).toBeTruthy()
  select('Git commit', 'AAAA')
  select('Model digest', 'dd')
  select('Benchmark version', 'tasks-v2 / checks-v2')
  select('Experimental mode', 'Practical')
  select('Configuration', 'PRIME Core')
  select('Capability', 'Planning')
  select('statuses', 'completed')
  expect(screen.getByText(/1 of 3 experiments/)).toBeTruthy()
  fireEvent.click(screen.getByTitle('Open run in Advanced'))
  expect(open).toHaveBeenCalledWith(pilot.entry.id)
  click('Reset protocol filters')
  expect(screen.getByText(/2 of 3 experiments/)).toBeTruthy()
  expect(invoke).toHaveBeenCalledTimes(2)
})

it('distinguishes measured memory formation, pooled retrieval, grounding and task outcomes', () => {
  const { report } = fixture()
  const trial = report.rows.at(-1)!
  function memory(task: string, family: string, success: boolean | null, metrics: Trial['metrics']) {
    return { ...trial, task, family, success, metrics }
  }
  report.rows = [
    memory('m1', 'memory', true, {
      approved: 1, candidates: 2, persistence_reopens: 3, retrieval_hits: 1, selected: 1, relevant: 2, grounded: true,
    }),
    memory('m2', 'memory', false, {
      approved: 1, candidates: 3, persistence_reopens: 2, retrieval_hits: 1, selected: 4, relevant: 1, grounded: false,
    }),
    memory('m3', 'memory', null, {}),
    memory('s1', 'longitudinal', true, { retrieval_hits: 0, selected: 0, relevant: 0, grounded: true }),
    memory('s2', 'longitudinal', true, {}),
  ]
  render(<PhaseFResults report={report} />)
  const table = within(screen.getByRole('table', { name: 'Memory and longitudinal evidence' }))
  const cell = (name: RegExp, column = 0) =>
    within(table.getByRole('row', { name })).getAllByRole('cell')[column]
  expect(cell(/Formation/).textContent).toContain('2 / 5')
  expect(within(cell(/Persistence/)).getByText('5')).toBeTruthy()
  expect(cell(/Precision/).textContent).toContain('2 / 5 · 40%')
  expect(cell(/Recall/).textContent).toContain('2 / 3 · 66.67%')
  expect(cell(/Recall/).textContent).toContain('2 / 3 trials measured')
  expect(cell(/Grounding/).textContent).toContain('1 / 2 · 50%')
  expect(cell(/Completion/).textContent).toContain('1 unknown')
  expect(cell(/Precision/, 1).textContent).toContain('0 / 0')
  expect(cell(/Precision/, 1).textContent).not.toContain('%')
  expect(cell(/Recall/, 1).textContent).not.toContain('%')
  expect(cell(/Formation/, 1).textContent).toContain('0 / 2 trials measured')
  expect(cell(/Grounding/, 1).textContent).toContain('1 / 1 · 100%')
  expect(cell(/Completion/, 1).textContent).toContain('2 / 2 · 100%')
})
