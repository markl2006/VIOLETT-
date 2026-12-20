// @vitest-environment jsdom
import { clearMocks, mockIPC } from '@tauri-apps/api/mocks'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import type { Health, Observation, Run } from './agent'
import { App } from './App'
import { emptyMetadata, example, type Entry, type Selection } from './library'
import { modeKey } from './Navigation'
import { Palette } from './Palette'

HTMLDialogElement.prototype.showModal = function () {
  this.open = true
}
HTMLDialogElement.prototype.close = function () {
  this.open = false
}

const { report } = example
const entry: Entry = {
  id: 'a'.repeat(64),
  utc: report.utc,
  importedAt: 2,
  model: 'qwen3.5:9b',
  complete: true,
  attempts: 1,
  scope: 'live',
  suite: 'baseline',
  digest: 'd'.repeat(64),
  commit: '123bcdef'.repeat(5),
  metadata: {
    ...emptyMetadata,
    name: 'Control run',
    engine: 'Genesis v3',
    label: 'treatment',
    category: 'ablation',
    notes: 'Durable working memory',
    hypothesis: 'Retain context',
    summary: 'Fewer misses',
  },
}
const run: Run = {
  id: 'b'.repeat(32),
  commit: entry.commit!,
  last_seq: 2,
  error: null,
  status: 'running',
  utc: report.utc,
  settings: {
    suite: 'ifeval',
    model: entry.model!,
    configuration: 'baseline',
    context: 8192,
    repeats: 1,
    seed: 313,
  },
}
const coord = { task: 'ifeval_123', arm: 'bare', repeat: 2 }
const events: Observation[] = [
  { seq: 1, utc: run.utc, kind: 'task_started', data: { ...coord, prompt: 'unindexed-prompt' } },
  {
    seq: 2,
    utc: run.utc,
    kind: 'evaluation',
    data: { ...coord, failure_category: 'context_integrity', correct: false },
  },
]
const health: Health = {
  v: 1,
  device: 'workstation',
  synced: true,
  gpu: report.checks.gpu_before!,
  platform: 'Windows',
  python: '3.11',
  cpu_pct: null,
  system: null,
  ollama: null,
  error: null,
  commit: run.commit,
  model: entry.model!,
  digest: entry.digest!,
  contexts: [8192],
  suites: ['ifeval'],
  latest: run,
}
const close = vi.fn()
const select = vi.fn()
const load = vi.fn()
const props = { selection: example, entries: [entry], agent: { health: null, progress: null }, close, select }
const input = () => screen.getByRole('combobox', { name: 'Search Lab' })
const type = (value: string) => fireEvent.change(input(), { target: { value } })
const key = (key: string) => fireEvent.keyDown(input(), { key })
const active = () => screen.getByRole('option', { selected: true })

beforeEach(() => {
  vi.resetAllMocks()
  mockIPC((cmd, args) => load(cmd, args))
})

afterEach(() => {
  cleanup()
  clearMocks()
  localStorage.removeItem(modeKey)
})

it('focuses local search, wraps arrow navigation, selects with Enter and restores focus', () => {
  const trigger = document.createElement('button')
  document.body.append(trigger)
  trigger.focus()
  const { unmount } = render(<Palette {...props} />)
  expect(document.activeElement).toBe(input())
  expect(active().textContent).toContain('Dashboard')
  key('ArrowUp')
  expect(active().textContent).toContain('Control run')
  key('ArrowDown')
  key('ArrowDown')
  expect(input().getAttribute('aria-activedescendant')).toBe(active().id)
  key('Enter')
  expect(select).toHaveBeenCalledWith({ view: 'Intelligence Landscape' })
  expect(close).toHaveBeenCalledOnce()
  unmount()
  expect(document.activeElement).toBe(trigger)
  trigger.remove()
  expect(load).not.toHaveBeenCalled()
})

it('filters grouped results across local annotations, suites, model versions, digests and exact or partial commits', () => {
  render(<Palette {...props} />)
  type('tests')
  expect(active().textContent).toBe('Tests')
  type('compare')
  expect(active().textContent).toBe('Compare')
  for (const value of [
    'DURABLE memory',
    'genesis v3',
    'treatment',
    'ablation',
    'retain context',
    'fewer misses',
    'qwen3.5:9b',
    entry.commit!,
    '123bcd',
    entry.digest!,
    entry.id,
  ]) {
    type(value)
    expect(active().textContent).toContain('Control run')
  }
  fireEvent.click(active())
  expect(select).toHaveBeenCalledWith({ view: 'Report', id: entry.id })
  type('mmlu_pro')
  expect(screen.getByRole('group', { name: 'Benchmark suites' }).textContent).toContain('MMLU-Pro smoke')
  key('Enter')
  expect(select).toHaveBeenLastCalledWith({ view: 'Intelligence Landscape', suite: 'mmlu_pro' })
  type('heldout')
  expect(active().textContent).toContain('Held-out qualification')
  key('Enter')
  expect(select).toHaveBeenLastCalledWith({ view: 'Tests', suite: 'heldout' })
  expect(load).not.toHaveBeenCalled()
})

it('opens a qualification row in the selected report and separates example hardware from the agent', () => {
  const { rerender } = render(<Palette {...props} agent={{ health, progress: null }} />)
  type('5080')
  const hardware = screen.getAllByRole('option')
  expect(hardware).toHaveLength(2)
  expect(hardware[1].textContent).toContain('Example')
  fireEvent.click(hardware[0])
  expect(select).toHaveBeenCalledWith({ view: 'Tests' })
  const index = report.rows.findIndex((row) => row.arm === 'full' && row.task === 'multistep')
  const row = report.rows[index]
  rerender(<Palette {...props} selection={{ id: entry.id, report }} />)
  type([row.arm, row.task, row.repeat].join('/'))
  key('Enter')
  expect(select).toHaveBeenLastCalledWith({ view: 'Task inspector', id: entry.id, task: index })
  expect(load).not.toHaveBeenCalled()
})

it('navigates to an active or archived trace by ID or failure category without indexing prompt text', () => {
  const { rerender } = render(
    <Palette {...props} agent={{ health, progress: { run, events, archived: null } }} />,
  )
  type('unindexed-prompt')
  expect(screen.getByText('No local matches')).toBeTruthy()
  key('Enter')
  expect(select).not.toHaveBeenCalled()
  type('context integrity')
  expect(screen.getByRole('group', { name: 'Event traces' })).toBeTruthy()
  key('Enter')
  expect(select).toHaveBeenLastCalledWith({ view: 'Live inspector', trace: 'bare/ifeval_123/2' })
  rerender(
    <Palette {...props} selection={{ id: entry.id, report: null, remote: { run, events, report: null } }} />,
  )
  type('ifeval_123')
  key('Enter')
  expect(select).toHaveBeenLastCalledWith({
    view: 'Task inspector',
    id: entry.id,
    trace: 'bare/ifeval_123/2',
  })
  expect(load).not.toHaveBeenCalled()
})

it('reads extra local reports only on request, three at a time, skipping bad archives and the open report', async () => {
  const entries = ['a', 'b', 'c', 'd', 'e'].map((c) => ({ ...entry, id: c.repeat(64) }))
  render(<Palette {...props} entries={entries} selection={{ id: entry.id, report }} />)
  load
    .mockRejectedValueOnce('Invalid archive')
    .mockResolvedValueOnce({ id: entries[2].id, report: null, remote: { run, events, report: null } })
    .mockResolvedValueOnce({ id: entries[3].id, report })
  type('context_integrity')
  expect(load).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('button', { name: 'Search 3 more reports' }))
  await screen.findByRole('button', { name: 'Search 1 more report' })
  expect(screen.getByText('1 report unavailable')).toBeTruthy()
  expect(load.mock.calls).toEqual(entries.slice(1, 4).map(({ id }) => ['load_report', { id }]))
  key('Enter')
  expect(select).toHaveBeenLastCalledWith({
    view: 'Task inspector',
    id: entries[2].id,
    trace: 'bare/ifeval_123/2',
  })
  type('unindexed-prompt')
  expect(screen.getByText('No local matches')).toBeTruthy()
  expect(load).toHaveBeenCalledTimes(3)
})

it('stops scanning when dismissed without opening anything', async () => {
  let resolve!: (value: Selection) => void
  load.mockReturnValue(
    new Promise<Selection>((done) => {
      resolve = done
    }),
  )
  const { unmount } = render(<Palette {...props} entries={[entry, { ...entry, id: 'b'.repeat(64) }]} />)
  type('no matches')
  fireEvent.click(screen.getByRole('button', { name: 'Search 2 more reports' }))
  await waitFor(() => expect(load).toHaveBeenCalledOnce())
  key('Escape')
  expect(close).toHaveBeenCalledOnce()
  expect(select).not.toHaveBeenCalled()
  unmount()
  await act(async () => resolve({ id: entry.id, report }))
  expect(load).toHaveBeenCalledOnce()
})

it('limits rendered matches while keeping older metadata searchable and closes on backdrop', () => {
  const entries = Array.from({ length: 80 }, (_, i) => ({
    ...entry,
    id: i.toString(16).padStart(64, '0'),
    metadata: { ...emptyMetadata, name: 'Trial report ' + i },
  }))
  render(<Palette {...props} entries={entries} />)
  type('Trial report')
  expect(screen.getAllByRole('option')).toHaveLength(12)
  type('Trial report 79')
  expect(active().textContent).toContain('Trial report 79')
  fireEvent.click(screen.getByRole('dialog'))
  expect(close).toHaveBeenCalledOnce()
  expect(select).not.toHaveBeenCalled()
})

it('routes suite searches to relevant controls without changing test settings or launching jobs', async () => {
  localStorage.setItem(modeKey, 'advanced')
  load.mockImplementation((cmd) =>
    cmd === 'agent_health'
      ? {
          ...health,
          latest: null,
          suites: ['diagnostic', 'qualification', 'ifeval', 'mmlu_pro'],
        }
      : [],
  )
  render(<App />)
  await waitFor(() =>
    expect(screen.getByRole('button', { name: 'Search' }).hasAttribute('disabled')).toBe(false),
  )
  function find(name: string) {
    fireEvent.keyDown(document, { key: 'k', metaKey: true })
    type(name)
    key('Enter')
  }
  const selectValue = (label: string) => (screen.getByLabelText(label) as HTMLSelectElement).value
  find('Baseline qualification')
  await screen.findByLabelText('Test suite')
  expect(selectValue('Test suite')).toBe('diagnostic')
  fireEvent.change(screen.getByLabelText('Test suite'), { target: { value: 'qualification' } })
  fireEvent.change(screen.getByLabelText('Schedule seed'), { target: { value: '456' } })
  fireEvent.click(screen.getByRole('button', { name: 'Simple' }))
  fireEvent.click(screen.getByRole('button', { name: 'Results' }))
  fireEvent.click(screen.getByRole('button', { name: 'Advanced' }))
  expect(selectValue('Test suite')).toBe('qualification')
  expect(selectValue('Schedule seed')).toBe('456')
  find('Held-out qualification')
  expect(screen.getByText(/set Configuration to Held-out/)).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Find controls' }))
  expect(document.activeElement).toBe(screen.getByLabelText('Test suite'))
  expect(selectValue('Configuration')).toBe('baseline')
  expect(selectValue('Schedule seed')).toBe('456')
  find('IFEval smoke')
  await screen.findByLabelText('Smoke repetitions')
  fireEvent.change(screen.getByLabelText('Smoke repetitions'), { target: { value: '3' } })
  fireEvent.click(screen.getByRole('button', { name: 'Simple' }))
  fireEvent.click(screen.getByRole('button', { name: 'Advanced' }))
  find('MMLU-Pro smoke')
  expect(selectValue('Benchmark')).toBe('ifeval')
  expect(selectValue('Smoke repetitions')).toBe('3')
  fireEvent.click(screen.getByRole('button', { name: 'Switch to MMLU-Pro' }))
  expect(selectValue('Benchmark')).toBe('mmlu_pro')
  expect(selectValue('Smoke repetitions')).toBe('3')
  expect(load.mock.calls.map(([cmd]) => cmd)).not.toContain('start_run')
})
