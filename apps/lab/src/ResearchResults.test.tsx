// @vitest-environment jsdom
import { act, cleanup, fireEvent, render, renderHook, screen, waitFor, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { clearMocks, mockIPC } from '@tauri-apps/api/mocks'
import { type Agent, type Pilot, type Remote, suites, useAgent } from './agent'
import { example, type Entry } from './library'
import { Tests, canStart } from './Tests'
import { Landscape } from './Landscape'
import { RemoteResults } from './RemoteResults'
import { suiteName } from './HistoryView'
import { Compare } from './Compare'
import { armNames, costs, researchReport, type Arm, type Attempt, type PilotReport } from './research'

afterEach(() => {
  cleanup()
  clearMocks()
})
const model = 'qwen3.5:9b'
const utc = '2026-12-19T10:00:00Z'
const commit = 'c'.repeat(40)
const noop = () => {}

function archive(suite: Pilot, id = 'a') {
  const rows: Attempt[] = []
  for (const arm of Object.keys(armNames) as Arm[]) {
    for (const family of 'ABCDEFG') {
      for (let i = 0; i < 10; i++) {
        if (['A', 'A2', 'B'].includes(arm) && (family === 'B' || (family === 'F' && i >= 3 && i <= 5)))
          continue
        for (const repeat of [1, 2]) {
          const task = family + '0' + i
          const failure = family === 'F' ? 'incorrect_tool_choice' : 'incorrect_answer'
          rows.push({
            task,
            arm,
            repeat,
            family,
            cluster: task,
            success: false,
            failure,
            calls: [{ input_tokens: 10, output_tokens: 5 }],
            elapsed_ns: 1e8,
            gpu_pct: 15,
            vram_mib: 5700,
            metrics: {},
            features: {},
            operations: [],
          })
        }
      }
    }
  }
  const estimate = { tasks: 60, pairs: 120, clusters: 52, left: 0, right: 0, difference: 0, low: 0, high: 0 }
  const settings = { suite, model, configuration: 'baseline', context: 8192, seed: 313, repeats: 2 } as const
  const report: PilotReport = {
    suite,
    complete: true,
    scope: 'injected',
    seed: 313,
    repeats: 2,
    rows,
    checks: {
      model: { tag: model, digest: 'f'.repeat(64), quantization: 'Q4_K_M' },
      version: '0.1',
      gpu_before: { name: 'mock', driver: '1' },
    },
    manifest: {
      v: 1,
      commit,
      mode: suite === 'assistant_pilot' ? 'practical' : 'equal_budget',
      stage: 'pilot',
      split: 'development',
      claims: false,
      generator: 'assistant-v1',
      scorer: 'verified-v1',
      instructions: 'd'.repeat(64),
      dataset: 'e'.repeat(64),
      context: 8192,
      temperature: 0.2,
      top_p: 0.9,
    },
    summary: {
      baseline: 'C',
      locked: false,
      contrasts: { C: estimate, D: estimate, A: estimate },
      aa: estimate,
      aa_ok: true,
      integrity: { A: false, A2: false, B: false, C: false, D: false, E: false, F: false },
      matched: { estimate, planned: 120, measured: 120, coverage: 1 },
      power: null,
      abstention: Object.fromEntries(
        Object.keys(armNames).map((a) => [a, { precision: null, recall: 0 }]),
      ) as PilotReport['summary']['abstention'],
    },
  }
  const remote: Remote = {
    run: { settings, id, commit, status: 'succeeded', utc, last_seq: 0, error: null },
    events: [],
    report,
  }
  const entry: Entry = {
    id,
    model,
    suite,
    remoteId: id,
    complete: true,
    scope: 'injected',
    attempts: 902,
    importedAt: 1,
    utc,
    status: 'completed',
    commit,
  }
  return { entry, remote, report }
}

it.each(['assistant_pilot', 'assistant_matched'] as const)(
  'launches only the opted-in fixed %s preset after diagnostic',
  async (suite) => {
    const start = vi.fn(async () => true)
    const monitor = vi.fn()
    const agent = {
      health: {
        model,
        suites: ['diagnostic', suite],
        landscape: { v: 1, ready: true },
        research: true,
        contexts: [8192, 16384],
        gpu: example.report.checks.gpu_before,
        ollama: { residency: 'cold' },
        commit,
        digest: 'd'.repeat(64),
      },
      checked: true,
      observedAt: Date.now(),
      start,
    } as unknown as Agent
    expect(canStart({ ...agent, health: { ...agent.health!, research: undefined } }, suite)).toBe(false)
    expect(
      canStart({ ...agent, health: { ...agent.health!, landscape: { v: 1, ready: false } } }, suite),
    ).toBe(false)
    expect(canStart({ ...agent, reporting: true }, suite)).toBe(false)
    render(<Tests agent={agent} monitor={monitor} open={noop} />)
    fireEvent.change(screen.getByLabelText('Test suite'), { target: { value: suite } })
    expect(screen.getByText(/902 trials/)).toBeTruthy()
    expect(screen.getByLabelText('Context window').children.length).toBe(1)
    fireEvent.click(screen.getByRole('button', { name: 'Run pilot' }))
    await waitFor(() => expect(monitor).toHaveBeenCalled())
    expect(start).toHaveBeenCalledWith(archive(suite).remote.run.settings)
  },
)

it('reopens the selected pilot through Landscape with separate integrity and trial evidence', async () => {
  const { remote, entry } = archive('assistant_pilot')
  expect(suiteName(entry)).toBe(suites.assistant_pilot)
  const invoke = vi.fn(async (cmd) => (cmd === 'load_report' ? { remote, id: entry.id, report: null } : []))
  mockIPC(invoke)
  render(
    <Landscape
      agent={{} as Agent}
      entries={[entry]}
      selected={entry}
      open={noop}
      monitor={noop}
      tests={noop}
      compare={noop}
    />,
  )
  expect(await screen.findByText('Verified assistant-task completion')).toBeTruthy()
  expect(screen.getByText('Scientific claims blocked')).toBeTruthy()
  expect(screen.getByText(/No observed variation in paired differences/)).toBeTruthy()
  expect(screen.getByText(/Injected simulation/)).toBeTruthy()
  expect(screen.getByText('Full integrity · Blocked')).toBeTruthy()
  expect(screen.getByText('assistant-v1 / verified-v1')).toBeTruthy()
  const cost = screen.getByRole('table', { name: 'Completion versus measured cost' })
  expect(within(cost).getByRole('row', { name: /F · VIOLETT Full/ }).textContent).toContain('120')
  fireEvent.change(screen.getByLabelText('Cost comparison workload'), { target: { value: 'common' } })
  expect(within(cost).getByRole('row', { name: /A · Bare Qwen/ }).textContent).toContain('100')
  expect(within(cost).getByRole('row', { name: /F · VIOLETT Full/ }).textContent).toContain('100')
  fireEvent.change(screen.getByLabelText('Trial arm'), { target: { value: 'F' } })
  fireEvent.change(screen.getByLabelText('Failure category'), { target: { value: 'incorrect_tool_choice' } })
  expect(screen.getByText('1–12 of 20')).toBeTruthy()
  expect(invoke.mock.calls.some(([cmd]) => cmd === 'start_run')).toBe(false)
})

it('opens the remote result without a generic task table and withholds inconsistent or missing values', async () => {
  const { remote, report } = archive('assistant_pilot')
  report.rows[0].calls.push({ input_tokens: null, output_tokens: 2 })
  expect(costs([report.rows[0]])).toMatchObject({ input: null, output: 7, calls: 2 })
  render(<RemoteResults remote={remote} inspect={noop} details={noop} exportReport={noop} explore={noop} />)
  expect(await screen.findByText('Verified assistant-task completion')).toBeTruthy()
  expect(screen.queryByText('Task results')).toBeNull()
  expect(screen.getByText(/Incomplete evidence on 1 of 902 trials/)).toBeTruthy()
  report.manifest.mode = 'equal_budget'
  expect(researchReport(remote)).toBeUndefined()
})

it('withholds differences across practical and equal-budget archives', async () => {
  const pilots = [archive('assistant_pilot'), archive('assistant_matched', 'b')]
  mockIPC(async (_cmd, args) => {
    const id = (args as { id: string }).id
    return { id, report: null, remote: pilots.find((a) => a.entry.id === id)?.remote }
  })
  render(<Compare entries={pilots.map((p) => p.entry)} />)
  expect(await screen.findByText(/Different experimental conditions/)).toBeTruthy()
  expect(screen.getByRole('table', { name: 'Assistant pilot comparison' })).toBeTruthy()
  expect(screen.queryByText('Paired changes')).toBeNull()
})

it('keeps estimates separate across evaluator revisions even with unchanged task IDs', async () => {
  const pilots = [archive('assistant_pilot'), archive('assistant_pilot', 'b')]
  const second = pilots[1]
  second.entry.commit = second.remote.run.commit = second.report.manifest.commit = 'e'.repeat(40)
  mockIPC(async (_cmd, args) => {
    const id = (args as { id: string }).id
    return { id, report: null, remote: pilots.find((a) => a.entry.id === id)?.remote }
  })
  render(<Compare entries={pilots.map((p) => p.entry)} />)
  expect(await screen.findByText(/Different experimental conditions or revisions/)).toBeTruthy()
  expect(screen.getByRole('table', { name: 'Assistant pilot comparison' })).toBeTruthy()
})

it('pins the displayed checkout and model and refuses a mismatched pilot receipt', async () => {
  const { remote } = archive('assistant_pilot')
  const expected = { commit, digest: 'd'.repeat(64) }
  const invoke = vi.fn(async (cmd: string, _args: unknown) => {
    if (cmd === 'agent_health') return { ...expected, research: true, latest: null }
    if (cmd === 'start_run') return { ...remote.run, commit: 'a'.repeat(40) }
    throw new Error(cmd)
  })
  mockIPC(invoke)
  const { result } = renderHook(() => useAgent(true, async () => {}))
  await waitFor(() => expect(result.current.checked).toBe(true))
  await act(async () => {
    expect(await result.current.start(remote.run.settings)).toBe(false)
  })
  expect(invoke).toHaveBeenCalledWith('start_run', { settings: remote.run.settings, expected })
  expect(result.current.progress).toBeNull()
})
