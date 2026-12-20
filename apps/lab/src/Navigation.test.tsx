// @vitest-environment jsdom
import { clearMocks, mockIPC } from '@tauri-apps/api/mocks'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { App } from './App'
import { modeKey } from './Navigation'
import { emptyMetadata, example, type Entry } from './library'

afterEach(() => {
  cleanup()
  clearMocks()
  vi.restoreAllMocks()
  localStorage.removeItem(modeKey)
})

HTMLDialogElement.prototype.showModal = function () {
  this.open = true
}
HTMLDialogElement.prototype.close = function () {
  this.open = false
}

const entry: Entry = {
  id: 'a'.repeat(64),
  scope: 'injected',
  model: 'Qwen',
  utc: example.report.utc,
  complete: true,
  attempts: 49,
  importedAt: 1,
  metadata: { ...emptyMetadata, name: 'Experiment 24' },
}
function start(entries: Entry[] = []) {
  const read = vi.fn(async (cmd: string, args) => {
    if (cmd === 'list_reports') return entries
    if (cmd === 'load_report') return { ...example, id: args.id }
    if (cmd === 'agent_health') return null
    if (cmd === 'export_report') return true
    throw Error(cmd)
  })
  mockIPC(read)
  render(<App />)
  return read
}

function click(name: string | RegExp) {
  fireEvent.click(screen.getByRole('button', { name }))
}

it('starts in Simple, remembers both locations, saves the preference and scopes shortcuts to each mode', async () => {
  const read = start()
  await screen.findByText('Disconnected')
  expect(
    within(screen.getByRole('navigation'))
      .getAllByRole('button')
      .map((b) => b.textContent),
  ).toEqual(['Dashboard', 'Results', 'Development'])
  expect(screen.queryByText('Recent reports')).toBeNull()
  expect(screen.queryByText('Example report')).toBeNull()
  expect(screen.queryByRole('table')).toBeNull()
  fireEvent.keyDown(document, { key: 'k', metaKey: true })
  expect(screen.queryByRole('dialog')).toBeNull()
  fireEvent.keyDown(document, { key: '2', metaKey: true })
  expect(screen.getByText('No saved results')).toBeTruthy()
  click('Advanced')
  click('History')
  expect(screen.getByText('Local history')).toBeTruthy()
  click('Simple')
  expect(screen.getByText('No saved results')).toBeTruthy()
  click('Advanced')
  expect(screen.getByText('Local history')).toBeTruthy()
  expect(read.mock.calls.map(([command]) => command)).toEqual(['list_reports', 'agent_health'])
  cleanup()
  start()
  await screen.findByText('Disconnected')
  expect(screen.getByRole('button', { name: 'Advanced', pressed: true })).toBeTruthy()
  click('Simple')
  expect(localStorage.getItem(modeKey)).toBe('simple')
})

it('switches for the session when preference storage is blocked', async () => {
  vi.spyOn(Storage.prototype, 'getItem').mockImplementation(() => {
    throw Error('restricted')
  })
  vi.spyOn(Storage.prototype, 'setItem').mockImplementation(() => {
    throw Error('restricted')
  })
  start()
  await screen.findByText('Disconnected')
  click('Advanced')
  expect(screen.getByRole('button', { name: 'Advanced', pressed: true })).toBeTruthy()
  click('Simple')
  expect(screen.getByRole('button', { name: 'Simple', pressed: true })).toBeTruthy()
})

it('keeps recorded and synthetic evidence separate offline, exports and opens the chosen run', async () => {
  const read = start([entry, { ...entry, id: 'b'.repeat(64), scope: 'live' }])
  await screen.findByText(/No completed live qualification/)
  expect(read.mock.calls.some(([name]) => name === 'load_report')).toBe(false)
  click('All results')
  expect(screen.getByText(/Offline simulation · Injected/)).toBeTruthy()
  expect(screen.getByText(/Imported · Recorded inference/)).toBeTruthy()
  click(/Export aaaaaaaaaa/)
  await waitFor(() => expect(read).toHaveBeenCalledWith('export_report', { id: entry.id }))
  await waitFor(() =>
    expect(
      screen.getByRole('button', { name: /Experiment 24.*Offline simulation/ }).hasAttribute('disabled'),
    ).toBe(false),
  )
  click(/Experiment 24.*Offline simulation/)
  await screen.findByTitle('View run details')
  expect(screen.getByTitle('View run details').textContent).toBe('Experiment 24')
  expect(read).toHaveBeenCalledWith('load_report', { id: entry.id })
  expect(localStorage.getItem(modeKey)).toBeNull()
  click('History')
  expect(screen.getByRole('button', { name: /Edit aaaaaaaaaa/ })).toBeTruthy()
})

it('opens the selected task from a second report in the command palette', async () => {
  localStorage.setItem(modeKey, 'advanced')
  const second = { ...entry, id: 'c'.repeat(64), metadata: { ...emptyMetadata, name: 'Second run' } }
  start([entry, second])
  await screen.findByText('Experiment 24')
  fireEvent.keyDown(document, { key: 'k', metaKey: true })
  const field = screen.getByRole('combobox', { name: 'Search Lab' })
  fireEvent.change(field, { target: { value: 'full/multistep/1' } })
  click('Search 1 more report')
  const result = await screen.findByRole('option', { name: /Multistep.*cccccccc/ })
  fireEvent.click(result)
  await screen.findByRole('heading', { name: 'Multistep' })
  expect(screen.getByTitle('View run details').textContent).toBe('Second run')
  expect(screen.getByText(/^#\d+ · Full · Trial 1/)).toBeTruthy()
})
