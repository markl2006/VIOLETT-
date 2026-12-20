// @vitest-environment jsdom
import { clearMocks, mockIPC } from '@tauri-apps/api/mocks'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { App } from './App'
import { modeKey } from './Navigation'
import { example, type Entry } from './library'
import historicalReport from '../fixtures/qualification.json'

// jsdom does not implement native modal presentation.
HTMLDialogElement.prototype.showModal = function () {
  this.open = true
}
HTMLDialogElement.prototype.close = function () {
  this.open = false
}

const id = '0123456789abcdef'.repeat(4)
const report = example.report
const entry: Entry = {
  id,
  scope: report.scope,
  utc: report.utc,
  complete: true,
  model: report.checks.model!.tag,
  attempts: report.rows.length,
  importedAt: Date.parse(report.utc) / 1000,
}
const invoke = vi.fn()

beforeEach(() => {
  localStorage.setItem(modeKey, 'advanced')
  invoke.mockReset().mockResolvedValue([])
  mockIPC((cmd, args) => (cmd === 'agent_health' ? null : invoke(cmd, args)))
})

afterEach(() => {
  localStorage.removeItem(modeKey)
  cleanup()
  clearMocks()
})

function click(name: string | RegExp) {
  fireEvent.click(screen.getByRole('button', { name }))
}

async function ready() {
  const button = screen.getByRole('button', { name: /Import JSON/ })
  await waitFor(() => expect(button.hasAttribute('disabled')).toBe(false))
}

it('opens the selected example task from the seven-configuration dashboard', async () => {
  render(<App />)
  await ready()
  expect(screen.getByTitle('View run details').textContent).toBe('Example report')
  await screen.findByText('Disconnected')
  expect(within(screen.getByRole('table')).getAllByRole('button')).toHaveLength(49)
  click('Full · Multistep · Passed')
  expect(await screen.findByRole('heading', { name: 'Multistep' })).toBeTruthy()
  expect(screen.getByText(/^#\d+ · Full · Trial 1/)).toBeTruthy()
  expect(screen.getByText(/no prompt trace/)).toBeTruthy()
  expect(screen.getByText('search_notes')).toBeTruthy()
  expect(screen.getByText('calculate')).toBeTruthy()
  click('Diagnostics')
  expect(screen.getByText('Verified result · 25')).toBeTruthy()
  expect(screen.getByText('Verified evidence chain')).toBeTruthy()
  expect(screen.getByText('Response checks')).toBeTruthy()
  click('Performance')
  expect(screen.getByText('300 / 12')).toBeTruthy()
  click('Experiments')
  await screen.findByText('Configuration comparison')
  const tools = within(screen.getByRole('row', { name: /^Tool selection/ }))
  expect(tools.getByText('—')).toBeTruthy()
  expect(tools.getAllByText('7 / 7')).toHaveLength(6)
  fireEvent.change(screen.getByLabelText('Compare task'), { target: { value: 'multistep' } })
  const grounding = within(screen.getByRole('row', { name: /^Source grounding/ }))
  expect(grounding.getAllByText('1 / 1')).toHaveLength(6)
  const verified = within(screen.getByRole('row', { name: /^Verified receipts/ }))
  expect(verified.getAllByText('2')).toHaveLength(6)
})

it('keeps the original qualification format readable without inventing diagnostic stages', async () => {
  invoke.mockResolvedValueOnce([entry]).mockResolvedValueOnce({ id, report: historicalReport })
  render(<App />)
  await ready()
  click('Full · Multistep · Passed')
  expect(await screen.findByText('calculate')).toBeTruthy()
  expect(screen.queryByText('Diagnostics')).toBeNull()
  click('Experiments')
  await screen.findByText('Configuration comparison')
  expect(screen.queryByText('Source grounding')).toBeNull()
  expect(screen.queryByLabelText('Compare task')).toBeNull()
})

it('keeps the imported report on picker cancellation and rejected imports', async () => {
  render(<App />)
  await ready()
  invoke.mockResolvedValueOnce({ id, report }).mockResolvedValueOnce([entry])
  click(/Import JSON/)
  await ready()
  expect(screen.getByTitle('View run details').textContent).toContain(id.slice(0, 8))
  invoke.mockClear()
  invoke.mockResolvedValueOnce(null).mockRejectedValueOnce('Invalid qualification JSON.')
  click(/Import JSON/)
  await ready()
  expect(screen.queryByRole('alert')).toBeNull()
  click(/Import JSON/)
  expect((await screen.findByRole('alert')).textContent).toContain('Invalid qualification JSON.')
  click('Dismiss')
  expect(screen.getByTitle('View run details').textContent).toContain(id.slice(0, 8))
  expect(invoke.mock.calls.map(([cmd]) => cmd)).toEqual(['import_report', 'import_report'])
})

it('displays a report interrupted during checks without inventing task results', async () => {
  render(<App />)
  await ready()
  const interrupted = {
    ...structuredClone(report),
    complete: false,
    error: 'digest_mismatch',
    checks: {},
    rows: [],
    interruption: [],
  }
  for (const summary of Object.values(interrupted.summary)) {
    summary.attempts = summary.succeeded = 0
    for (const score of Object.values(summary.scores)) score.true = score.scored = 0
    summary.medians = {
      elapsed_ns: null,
      first_visible_ns: null,
      decode_tokens_per_second: null,
      max_context_fraction: null,
      max_prompt_fraction: null,
    }
  }
  invoke
    .mockResolvedValueOnce({ id, report: interrupted })
    .mockResolvedValueOnce([{ ...entry, complete: false, model: null, attempts: 0 }])
  click(/Import JSON/)
  expect(await screen.findByText('No tasks recorded')).toBeTruthy()
  expect(screen.getByText(/digest_mismatch/)).toBeTruthy()
  expect(screen.queryByRole('table')).toBeNull()
  click('Run details')
  const dialog = within(screen.getByRole('dialog'))
  expect(dialog.getByText(id)).toBeTruthy()
  fireEvent.click(dialog.getByText('Interruption'))
  expect(dialog.getByText('No interruption probe recorded.')).toBeTruthy()
})

it('reopens archived results on startup and from history, and confirms removal', async () => {
  invoke.mockResolvedValueOnce([entry]).mockResolvedValueOnce({ id, report })
  render(<App />)
  await ready()
  expect(invoke).toHaveBeenCalledWith('load_report', { id })
  expect(screen.getByTitle('View run details').textContent).toContain(id.slice(0, 8))
  click('History')
  click('Open example report')
  click('History')
  invoke.mockResolvedValueOnce({ id, report })
  click(/49 tasks/)
  await ready()
  expect(screen.getByTitle('View run details').textContent).toContain(id.slice(0, 8))
  click('History')
  click(/Remove 0123456789/)
  click('Cancel')
  expect(invoke).not.toHaveBeenCalledWith('remove_report', { id })
  click(/Remove 0123456789/)
  click('Remove report')
  expect(await screen.findByText('No reports imported')).toBeTruthy()
  expect(invoke).toHaveBeenCalledWith('remove_report', { id })
  click('Dashboard')
  expect(screen.getByTitle('View run details').textContent).toBe('Example report')
})

it('keeps review text inert and avoids applying a different prompt set’s rubric', async () => {
  const historical = structuredClone(report)
  historical.prompts_sha256 = 'b'.repeat(64)
  const first = historical.rows.find((r) => r.arm === 'prime' && r.task === 'conversation')!
  first.review_text = '<b>Review this response</b>'
  invoke.mockResolvedValueOnce([entry]).mockResolvedValueOnce({ id, report: historical })
  render(<App />)
  await ready()
  click('PRIME · Conversation · Human review')
  expect(screen.getByText(first.review_text).tagName).toBe('BLOCKQUOTE')
  expect(screen.getByText(/No matching rubric/)).toBeTruthy()
  click('View paired turn')
  expect(screen.getByRole('heading', { name: 'Follow-up' })).toBeTruthy()
})

it('opens exactly the chosen trial and filters the chronological task list', async () => {
  const repeat = structuredClone(report)
  repeat.repeats = 2
  repeat.rows.push(...report.rows.map((r) => ({ ...r, repeat: 2 })))
  invoke.mockResolvedValueOnce([{ ...entry, attempts: 98 }]).mockResolvedValueOnce({ id, report: repeat })
  render(<App />)
  await ready()
  fireEvent.change(screen.getByLabelText('Trial'), { target: { value: '2' } })
  click('Memory · Product · Passed')
  expect(screen.getByText(/^#\d+ · Memory · Trial 2/)).toBeTruthy()
  fireEvent.change(screen.getByLabelText('Trial'), { target: { value: '2' } })
  fireEvent.change(screen.getByLabelText('Configuration'), { target: { value: 'memory' } })
  fireEvent.change(screen.getByLabelText('Search tasks'), { target: { value: 'calculate' } })
  expect(screen.getByText('2 of 98')).toBeTruthy()
  click('Next task')
  expect(await screen.findByRole('heading', { name: 'Multistep' })).toBeTruthy()
  click('Resources')
  expect(screen.getByText('Used VRAM (MiB)')).toBeTruthy()
  click('Reset')
  expect(screen.getByText('98 of 98')).toBeTruthy()
})
