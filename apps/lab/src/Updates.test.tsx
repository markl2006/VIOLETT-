// @vitest-environment jsdom
import { clearMocks, mockIPC } from '@tauri-apps/api/mocks'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { App } from './App'
import type { Health, Run } from './agent'

const local = { version: '1.2.3', configured: true }
const release = {
  version: '1.3.0',
  notes: '<img src=x onerror="bad()"> [Preview](https://example.invalid/)\nImprovements',
  published: '2026-01-01T12:00:00Z',
  agent_protocol: 1,
  landscape: 1,
  token: 'opaque-native-offer',
}
const health: Health = {
  v: 1,
  device: 'example.test.ts.net',
  synced: true,
  platform: 'Windows',
  python: '3.11',
  cpu_pct: null,
  system: null,
  gpu: null,
  ollama: null,
  error: null,
  commit: 'a'.repeat(40),
  model: 'qwen3.5:9b',
  digest: 'b'.repeat(64),
  contexts: [8192],
  suites: ['diagnostic', 'compatibility', 'qualification', 'ifeval', 'mmlu_pro'],
  landscape: { v: 1, ready: false },
  latest: null,
}

function pending<T>() {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((done) => {
    resolve = done
  })
  return { promise, resolve }
}
const status = vi.fn()
const agent = vi.fn()
const check = vi.fn()
const install = vi.fn()
const pick = vi.fn()
const sync = vi.fn()
const ipc = vi.fn()

beforeEach(() => {
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true
  }
  HTMLDialogElement.prototype.close = function () {
    this.open = false
  }
  status.mockReset().mockResolvedValue(local)
  agent.mockReset().mockResolvedValue(null)
  check.mockReset().mockResolvedValue(release)
  install.mockReset().mockResolvedValue(undefined)
  pick.mockReset().mockResolvedValue(null)
  sync.mockReset()
  ipc.mockReset().mockImplementation(async (cmd, args) => {
    if (cmd === 'list_reports') return []
    if (cmd === 'agent_health') return agent()
    if (cmd === 'sync_run') return sync()
    if (cmd === 'import_report') return pick()
    if (cmd === 'update_status') return status()
    if (cmd === 'check_update') return check()
    if (cmd === 'install_update') return install(args)
    throw new Error('Unexpected command ' + cmd)
  })
  mockIPC(ipc)
})
afterEach(() => {
  cleanup()
  clearMocks()
})

function dialog() {
  return screen.getByRole('dialog', { name: 'Software Updates' })
}
function button(name: string) {
  return within(dialog()).getByRole('button', { name })
}
async function open() {
  render(<App />)
  fireEvent.click(await screen.findByRole('button', { name: 'Updates', description: 'v1.2.3' }))
}
async function offer() {
  fireEvent.click(button('Check for Updates'))
  return within(dialog()).findByRole('button', { name: 'Update & Restart' })
}

it('reads the local version only, then checks once on request and reports a current build', async () => {
  const response = pending<null>()
  check.mockReturnValueOnce(response.promise)
  await open()
  expect(status).toHaveBeenCalledTimes(1)
  expect(check).not.toHaveBeenCalled()
  expect(dialog().textContent).toContain('VIOLETT Lab · v1.2.3')
  fireEvent.keyDown(document, { metaKey: true, key: 'o' })
  expect(pick).not.toHaveBeenCalled()
  fireEvent.click(button('Check for Updates'))
  expect(button('Check for Updates').hasAttribute('disabled')).toBe(true)
  expect(within(dialog()).getByRole('status').textContent).toContain('Checking for updates')
  fireEvent.click(button('Check for Updates'))
  await act(async () => response.resolve(null))
  expect(await screen.findByText(/Lab is up to date/)).toBeTruthy()
  expect(check).toHaveBeenCalledTimes(1)
  expect(install).not.toHaveBeenCalled()
  fireEvent.click(button('Close'))
  expect(screen.queryByRole('dialog')).toBeNull()
})

it('ignores a late reply after the dialog closes and requires a fresh manual check', async () => {
  const late = pending<typeof release>()
  check.mockReturnValueOnce(late.promise)
  await open()
  fireEvent.click(button('Check for Updates'))
  fireEvent.click(button('Close'))
  fireEvent.click(screen.getByRole('button', { name: 'Updates' }))
  await act(async () => late.resolve(release))
  expect(check).toHaveBeenCalledTimes(1)
  expect(screen.queryByText('Update & Restart')).toBeNull()
  expect(install).not.toHaveBeenCalled()
})

it('retries a failed local read without contacting a feed for an unconfigured build', async () => {
  status.mockRejectedValueOnce(new Error('internal')).mockResolvedValueOnce({ ...local, configured: false })
  render(<App />)
  fireEvent.click(screen.getByRole('button', { name: 'Updates' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Retry' }))
  expect(await screen.findByText(/Signed updates are disabled/)).toBeTruthy()
  expect(button('Check for Updates').hasAttribute('disabled')).toBe(true)
  expect(check).not.toHaveBeenCalled()
})

it('shows notes as inert text, warns when unpaired and sends only the token after a second click', async () => {
  const confirmation = pending<void>()
  install.mockReturnValueOnce(confirmation.promise)
  await open()
  const update = await offer()
  expect(dialog().textContent).toContain(release.notes)
  expect(dialog().querySelector('a, img, script')).toBeNull()
  expect(dialog().querySelector('time')?.dateTime).toBe(release.published)
  expect(dialog().textContent).not.toContain(release.token)
  expect(screen.getByText(/Compatibility unknown/)).toBeTruthy()
  expect(screen.getByText(/only the Mac app/)).toBeTruthy()
  expect(install).not.toHaveBeenCalled()
  fireEvent.click(update)
  expect(button('Close').hasAttribute('disabled')).toBe(true)
  expect(button('Check for Updates').hasAttribute('disabled')).toBe(true)
  expect(fireEvent(dialog(), new Event('cancel', { cancelable: true }))).toBe(false)
  fireEvent.click(dialog())
  expect(dialog().textContent).toContain('Confirm in the system dialog')
  await act(async () => confirmation.resolve())
  expect(await screen.findByText(/Update canceled/)).toBeTruthy()
  expect(screen.queryByText('Update & Restart')).toBeNull()
  expect(install.mock.calls).toEqual([[{ token: release.token }]])
  expect(ipc.mock.calls.map(([cmd]) => cmd).sort()).toEqual(
    ['agent_health', 'check_update', 'install_update', 'list_reports', 'update_status'],
  )
})

it.each([
  { protocol: 2, landscape: health.landscape, notice: /Protocol mismatch/ },
  { protocol: 1, landscape: undefined, notice: /Landscape support differs/ },
  { protocol: 1, landscape: health.landscape, notice: /supports these protocol versions/ },
])('checks compatibility separately from diagnostic readiness · $notice', async ({ protocol, landscape, notice }) => {
  agent.mockResolvedValue({ ...health, landscape })
  check.mockResolvedValue({ ...release, agent_protocol: protocol })
  await open()
  const update = await offer()
  expect(screen.getByText(notice)).toBeTruthy()
  expect(update.hasAttribute('disabled')).toBe(false)
  expect(install).not.toHaveBeenCalled()
})

it('discards offers after a failed refresh, missing token or rejected installation', async () => {
  check
    .mockResolvedValueOnce(release)
    .mockRejectedValueOnce('The update signature is invalid.')
    .mockResolvedValueOnce({ ...release, token: '' })
    .mockResolvedValueOnce({ ...release, token: 'fresh' })
  install.mockRejectedValueOnce(new Error('internal diagnostic'))
  await open()
  await offer()
  fireEvent.click(button('Check for Updates'))
  expect((await screen.findByRole('alert')).textContent).toContain('signature is invalid')
  expect(screen.queryByText('Update & Restart')).toBeNull()
  fireEvent.click(button('Check for Updates'))
  await screen.findByText(/Incomplete update details/)
  expect(screen.queryByText('Update & Restart')).toBeNull()
  fireEvent.click(await offer())
  expect(await screen.findByText(/Installation failed/)).toBeTruthy()
  expect(dialog().textContent).not.toContain('internal diagnostic')
  expect(screen.queryByText('Update & Restart')).toBeNull()
  expect(install.mock.calls).toEqual([[{ token: 'fresh' }]])
})

it('holds installation during a local import and initial agent discovery', async () => {
  const reading = pending<null>()
  const initial = pending<Health>()
  agent.mockReturnValueOnce(initial.promise)
  pick.mockReturnValueOnce(reading.promise)
  render(<App />)
  const updates = await screen.findByRole('button', { name: 'Updates', description: 'v1.2.3' })
  fireEvent.click(screen.getByRole('button', { name: /Import JSON/ }))
  fireEvent.click(updates)
  const update = await offer()
  expect(update.hasAttribute('disabled')).toBe(true)
  expect(screen.getByText(/finish the current operation/)).toBeTruthy()
  await act(async () => reading.resolve(null))
  expect(screen.getByText(/Checking for active work/)).toBeTruthy()
  expect(update.hasAttribute('disabled')).toBe(true)
  await act(async () => initial.resolve(health))
  await waitFor(() => expect(update.hasAttribute('disabled')).toBe(false))
  expect(install).not.toHaveBeenCalled()
})

it.each(['running', 'cancelling', 'succeeded'] as const)(
  'prevents restart during a run or unfinished sync · %s',
  async (status) => {
    const run: Run = {
      id: 'a'.repeat(32),
      utc: '2026-01-01T12:00:00Z',
      status,
      settings: {
        suite: 'diagnostic',
        model: health.model,
        configuration: 'baseline',
        context: 8192,
        seed: 313,
        repeats: 1,
      },
      commit: health.commit,
      error: null,
      last_seq: 1,
    }
    agent.mockResolvedValue({ ...health, synced: false, latest: run })
    sync.mockRejectedValue('Disconnected during sync.')
    await open()
    const update = await offer()
    const reason = status === 'succeeded' ? /let the latest run sync/ : /Wait for the Windows run/
    expect(await screen.findByText(reason)).toBeTruthy()
    expect(update.hasAttribute('disabled')).toBe(true)
    fireEvent.click(update)
    expect(install).not.toHaveBeenCalled()
  },
)
