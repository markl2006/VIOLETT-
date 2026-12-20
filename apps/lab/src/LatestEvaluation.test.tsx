// @vitest-environment jsdom
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { LatestEvaluation } from './LatestEvaluation'
import { example, library, type Entry, type Selection } from './library'
import { date } from './shared'

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

function saved(hex = 'b') {
  const report = structuredClone(example.report)
  report.scope = 'live'
  report.platform = 'win32'
  const model = report.checks.model!
  model.template_sha256 = 'c'.repeat(64)
  model.parameters_sha256 = 'd'.repeat(64)
  const commit = hex.repeat(40)
  const id = hex.repeat(64)
  const remoteId = hex.repeat(32)
  const entry: Entry = {
    id,
    remoteId,
    commit,
    digest: model.digest,
    model: model.tag,
    utc: report.utc,
    status: 'completed',
    scope: 'live',
    complete: true,
    repeats: 1,
    suite: 'baseline',
    attempts: report.rows.length,
    importedAt: 1,
  }
  const selection: Selection = {
    id,
    report,
    remote: {
      run: {
        id: remoteId,
        commit,
        status: 'succeeded',
        utc: report.utc,
        last_seq: 1,
        error: null,
        settings: {
          suite: 'qualification',
          configuration: 'baseline',
          model: model.tag,
          seed: report.seed,
          repeats: report.repeats,
          context: model.context,
        },
      },
      events: [{ kind: 'run_started', data: { commit, digest: model.digest }, seq: 1, utc: report.utc }],
      report: { ...report },
    },
  }
  return { entry, report, selection }
}

function show(...archives: ReturnType<typeof saved>[]) {
  const props = { entries: archives.map((a) => a.entry), open: vi.fn(), results: vi.fn(), ready: true }
  const load = vi.spyOn(library, 'load').mockImplementation(async (id) => {
    const archive = archives.find((a) => a.entry.id === id)
    if (!archive) throw Error('Unexpected archive')
    return archive.selection
  })
  const ui = render(<LatestEvaluation {...props} />)
  return { props, load, ...ui }
}

it('excludes imports, examples, interrupted schedules, diagnostics, simulations and smoke tests before reading', () => {
  const { entry } = saved()
  const entries: Entry[] = [
    { ...entry, remoteId: null },
    { ...entry, scope: 'injected' },
    { ...entry, complete: false },
    { ...entry, status: 'interrupted' },
    { ...entry, suite: 'diagnostic' },
    { ...entry, scope: 'offline' },
    { ...entry, suite: 'compatibility' },
    { ...entry, suite: 'ifeval' },
    { ...entry, suite: 'mmlu_pro' },
  ]
  const load = vi.spyOn(library, 'load')
  const results = vi.fn()
  render(<LatestEvaluation entries={entries} ready open={vi.fn()} results={results} />)
  expect(screen.getByText(/No completed live qualification yet/)).toBeTruthy()
  expect(screen.queryByRole('table')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'All results' }))
  expect(results).toHaveBeenCalledOnce()
  expect(load).not.toHaveBeenCalled()
})

it('separates grades from runtime success, excludes failed timings and preserves absent and zero rates', async () => {
  const archive = saved()
  const { report, entry } = archive
  const full = report.rows.filter((r) => r.arm === 'full')
  for (const [i, row] of full.entries()) {
    row.elapsed_ns = (i + 1) * 1e9
    row.decode_tokens_per_second = null
  }
  full.at(-1)!.status = 'failed'
  full.at(-1)!.decode_tokens_per_second = 90
  report.rows
    .filter((r) => r.arm === 'bare')
    .forEach((row) => {
      row.decode_tokens_per_second = 0
    })
  const { props, load, rerender } = show(archive)
  const fullRow = within(await screen.findByRole('row', { name: /VIOLETT Full/ }))
  expect(fullRow.getByText('4 / 4')).toBeTruthy()
  expect(fullRow.getByText('6 / 7')).toBeTruthy()
  expect(fullRow.getByText('3.5 s')).toBeTruthy()
  expect(fullRow.getByText('—')).toBeTruthy()
  const bare = within(screen.getByRole('row', { name: /Bare Qwen/ }))
  expect(bare.getByText('5 / 5')).toBeTruthy()
  expect(bare.getByText('0 tok/s')).toBeTruthy()
  expect(screen.getByText(/1 of 49 turns failed at runtime/)).toBeTruthy()
  expect(screen.getByText(/Baseline qualification · Live inference/)).toBeTruthy()
  expect(screen.getByText(date(entry.utc))).toBeTruthy()
  fireEvent.click(screen.getByText('Method & provenance'))
  expect(screen.getByText(new RegExp(entry.commit!))).toBeTruthy()
  expect(screen.getByText(new RegExp(entry.digest!))).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Open run' }))
  expect(props.open).toHaveBeenCalledWith(entry.id)
  rerender(<LatestEvaluation {...props} />)
  rerender(<LatestEvaluation {...props} entries={[{ ...entry, suite: 'ifeval' }, { ...entry }]} />)
  expect(load).toHaveBeenCalledOnce()
})

it('reports matched Full changes, runtime failures and regressions across configurations', async () => {
  const current = saved()
  const previous = saved('a')
  current.report.rows.find((r) => r.arm === 'full' && r.task === 'product')!.answer_correct = false
  current.report.rows.find((r) => r.arm === 'bare')!.status = 'failed'
  const { props, load } = show(current, previous)
  await screen.findByText(/Full passed 4 of 5 matched turns, down from 5/)
  expect(screen.getByText(/Runtime failures rose from 0 to 1/)).toBeTruthy()
  expect(screen.getByText(/1 grading regression/)).toBeTruthy()
  fireEvent.click(screen.getByText('Method & provenance'))
  fireEvent.click(screen.getByRole('button', { name: 'Previous run' }))
  expect(props.open).toHaveBeenCalledWith(previous.entry.id)
  expect(load).toHaveBeenCalledTimes(2)
})

it('uses the Windows job time after a late sync and excludes recovered turns from the change in passes', async () => {
  const current = saved()
  const previous = saved('a')
  previous.entry.utc = previous.selection.remote!.run.utc = '2026-12-16T07:00:00Z'
  previous.entry.importedAt = 10
  previous.report.rows.find((r) => r.arm === 'full' && r.task === 'product')!.status = 'failed'
  previous.selection.remote!.run.status = 'failed'
  previous.selection.remote!.run.error = 'benchmark_failed'
  const { props, load } = show(previous, current)
  await screen.findByText(/Runtime failures fell from 1 to 0/)
  expect(screen.getByText(/Full passed 4 of 4 matched turns in both runs/)).toBeTruthy()
  expect(load.mock.calls).toEqual([[current.entry.id], [previous.entry.id]])
  fireEvent.click(screen.getByRole('button', { name: 'Open run' }))
  expect(props.open).toHaveBeenCalledWith(current.entry.id)
})

it('shows no percentage or invented zero when a configuration has no graded turns', async () => {
  const current = saved()
  for (const row of current.report.rows) if (row.arm === 'full') row.status = 'failed'
  show(current)
  const full = within(await screen.findByRole('row', { name: /VIOLETT Full/ }))
  expect(full.getAllByText('—')).toHaveLength(3)
  expect(full.getByText('0 / 7')).toBeTruthy()
  expect(full.queryByText('0 / 0')).toBeNull()
})

it.each(['seed', 'fingerprints', 'prior evidence'])('withholds a change for mismatched %s', async (kind) => {
  const previous = saved('a')
  if (kind === 'seed') {
    previous.report.seed++
    previous.selection.remote!.run.settings.seed++
  } else if (kind === 'fingerprints') previous.report.checks.model!.template_sha256 = null
  else previous.selection.remote!.run.commit = 'e'.repeat(40)
  show(saved(), previous)
  await screen.findByText('No matched previous qualification.')
  expect(screen.queryByText(/Full passed/)).toBeNull()
  expect(screen.getByRole('table')).toBeTruthy()
})

it('uses only the selected completed run and its preceding comparable candidate', async () => {
  const newer = saved('e'),
    selected = saved('c'),
    other = saved('b'),
    older = saved('a')
  other.entry.suite = 'heldout'
  const entries = [newer.entry, selected.entry, other.entry, older.entry]
  const load = vi
    .spyOn(library, 'load')
    .mockImplementation(async (id) => (id === selected.entry.id ? selected.selection : older.selection))
  const props = { entries, selectedId: selected.entry.id, open: vi.fn(), results: vi.fn() }
  const { rerender } = render(<LatestEvaluation {...props} ready={false} />)
  expect(load).not.toHaveBeenCalled()
  rerender(<LatestEvaluation {...props} ready />)
  await screen.findByText(/Full passed 5 of 5 matched turns in both runs/)
  expect(load.mock.calls).toEqual([[selected.entry.id], [older.entry.id]])
  rerender(<LatestEvaluation {...props} ready selectedId="deleted" />)
  expect(screen.queryByRole('table')).toBeNull()
  expect(screen.getByText(/This run has no completed live qualification/)).toBeTruthy()
})

it.each(['injected', 'model', 'archive', 'settings'])(
  'withholds %s evidence that disagrees with History',
  async (kind) => {
    const current = saved()
    if (kind === 'injected') current.report.scope = 'injected'
    if (kind === 'model') current.selection.remote!.events[0].data.digest = 'e'.repeat(64)
    if (kind === 'settings') current.selection.remote!.run.settings.configuration = 'heldout'
    if (kind === 'archive') current.selection.id = 'a'.repeat(64)
    show(current)
    await screen.findByRole('alert')
    expect(screen.queryByRole('table')).toBeNull()
  },
)

it('keeps local results accessible after a native read error', async () => {
  vi.spyOn(library, 'load').mockRejectedValue('unreadable')
  const results = vi.fn()
  render(<LatestEvaluation entries={[saved().entry]} open={vi.fn()} results={results} ready />)
  await screen.findByRole('alert')
  fireEvent.click(screen.getByRole('button', { name: 'All results' }))
  expect(results).toHaveBeenCalledOnce()
})
