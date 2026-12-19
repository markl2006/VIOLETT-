// @vitest-environment jsdom
import { clearMocks, mockIPC } from '@tauri-apps/api/mocks'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { App } from './App'
import type { AgentRelease, Health, Run, Supervisor } from './agent'

const local = { version: '1.2.3', configured: true, channel: 'developer_id' }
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

const windows: AgentRelease = {
  id: 'e'.repeat(64),
  version: '1.2.0',
  commit: 'c'.repeat(40),
  signer: 'f'.repeat(64),
  protocol: 1,
  notes: '<script>alert("example")</script> [example](https://example.invalid/)',
  min_mac: '1.2.0',
}
const supervisor: Supervisor = {
  protocol: 1,
  version: '1.1.0',
  supervisor_version: '1.0.0',
  phase: 'available',
  offer: windows,
  reason: null,
}
const managed = { ...health, supervisor }
const idle = { ...supervisor, offer: null, phase: 'idle' as const }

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
const combined = vi.fn()
const progress = vi.fn()
const dismiss = vi.fn()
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
  install.mockReset().mockResolvedValue('cancelled')
  combined.mockReset().mockResolvedValue('cancelled')
  progress.mockReset().mockResolvedValue(null)
  dismiss.mockReset().mockResolvedValue(undefined)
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
    if (cmd === 'update_everything') return combined(args)
    if (cmd === 'update_progress') return progress()
    if (cmd === 'dismiss_recovery') return dismiss()
    throw new Error('Unexpected command ' + cmd)
  })
  mockIPC(ipc)
})
afterEach(() => {
  cleanup()
  clearMocks()
  vi.useRealTimers()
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
  expect(button('Update Everything').hasAttribute('disabled')).toBe(true)
  expect(check).not.toHaveBeenCalled()
})

it('shows notes as inert text, warns when unpaired and sends only the token after a second click', async () => {
  const confirmation = pending<string>()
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
  await act(async () => confirmation.resolve('cancelled'))
  expect(await screen.findByText(/Update canceled/)).toBeTruthy()
  expect(screen.queryByText('Update & Restart')).toBeNull()
  expect(install.mock.calls).toEqual([[{ token: release.token }]])
  expect(ipc.mock.calls.map(([cmd]) => cmd).sort()).toEqual(
    ['agent_health', 'agent_health', 'check_update', 'install_update', 'list_reports', 'update_status', 'update_status'],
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
  expect(update.hasAttribute('disabled')).toBe(protocol !== 1 || !landscape)
  expect(button('Update Everything').hasAttribute('disabled')).toBe(true)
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
    expect(button('Update Everything').hasAttribute('disabled')).toBe(true)
    fireEvent.click(update)
    expect(install).not.toHaveBeenCalled()
  },
)

async function timedOpen() {
  vi.useFakeTimers()
  await act(async () => {
    render(<App />)
  })
  fireEvent.click(screen.getByRole('button', { name: 'Updates' }))
}
async function advance(milliseconds: number) {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(milliseconds)
  })
}

it('reviews both releases and holds all other actions while native checks Windows and prepares the private Mac build', async () => {
  const native = pending<string>()
  combined.mockReturnValueOnce(native.promise)
  status.mockResolvedValue({ ...local, channel: 'private' })
  agent
    .mockResolvedValueOnce({ ...managed, supervisor: { ...supervisor, version: '1.0.9' } })
    .mockRejectedValueOnce('Reconnecting to the PC.')
    .mockResolvedValue({ ...health, supervisor: { ...idle, version: windows.version }, commit: windows.commit })
  progress
    .mockResolvedValueOnce('Waiting for authenticated Windows health.')
    .mockRejectedValueOnce(new Error('private details'))
    .mockResolvedValue('Building Lab locally…')
  await timedOpen()
  expect(dialog().textContent).toContain('Private · Local build')
  expect(dialog().textContent).toContain('cached dependencies')
  expect(dialog().textContent).toContain('macOS may ask')
  expect(dialog().textContent).toContain('Windows agent · v1.0.9')
  expect(dialog().textContent).toContain(windows.notes)
  expect(dialog().textContent).toContain(windows.signer)
  expect(dialog().textContent).toContain(windows.commit)
  expect(button('Update Everything').hasAttribute('disabled')).toBe(true)
  expect(check).not.toHaveBeenCalled()
  expect(progress).not.toHaveBeenCalled()
  await act(async () => fireEvent.click(button('Check for Updates')))
  expect(dialog().querySelector('a, img, script')).toBeNull()
  expect(dialog().textContent).toContain('Windows agent to v1.2.0 first')
  expect(dialog().textContent).toContain('restart the Mac app at v1.3.0')
  expect(dialog().textContent).not.toContain(release.token)
  expect(combined).not.toHaveBeenCalled()
  fireEvent.click(button('Update Everything'))
  fireEvent.click(button('Update Everything'))
  fireEvent.click(button('Update & Restart'))
  expect(combined.mock.calls).toEqual([[{ token: release.token, id: windows.id }]])
  expect(install).not.toHaveBeenCalled()
  expect(button('Manage in Tests').hasAttribute('disabled')).toBe(true)
  expect(button('Close').hasAttribute('disabled')).toBe(true)
  expect(button('Check for Updates').hasAttribute('disabled')).toBe(true)
  expect(screen.getByRole('button', { name: /Import JSON/ }).hasAttribute('disabled')).toBe(true)
  expect(fireEvent(dialog(), new Event('cancel', { cancelable: true }))).toBe(false)
  await advance(500)
  expect(dialog().textContent).toContain('Waiting for authenticated Windows health.')
  await advance(1000)
  expect(dialog().textContent).toContain('Could not read progress')
  expect(dialog().textContent).not.toContain('private details')
  await advance(2500)
  expect(dialog().textContent).toContain('Building Lab locally')
  expect(dialog().textContent).not.toContain('Reconnecting automatically')
  expect(agent).toHaveBeenCalledTimes(1)
  await advance(4000)
  expect(dialog().textContent).toContain('Windows agent · v1.0.9')
  expect(agent).toHaveBeenCalledTimes(1)
  expect(button('Update Everything').hasAttribute('disabled')).toBe(true)
  expect(screen.queryByText('Run Diagnostic')).toBeNull()
  await act(async () => native.resolve('cancelled'))
  expect(agent).toHaveBeenCalledTimes(2)
  expect(dialog().textContent).toContain('Reconnecting automatically')
  expect(dialog().textContent).toContain('Update canceled')
  expect(button('Update Everything').hasAttribute('disabled')).toBe(true)
  expect(button('Close').hasAttribute('disabled')).toBe(false)
  const reads = progress.mock.calls.length
  await advance(4000)
  expect(dialog().textContent).toContain('Windows agent · v1.2.0')
  expect(progress).toHaveBeenCalledTimes(reads)
  expect(combined).toHaveBeenCalledTimes(1)
  expect(ipc.mock.calls.map(([cmd]) => cmd)).not.toContain('approve_agent_update')
})

it('passes no Windows ID when the supervised agent is current', async () => {
  agent.mockResolvedValue({ ...health, supervisor: idle })
  await open()
  await offer()
  expect(dialog().textContent).toContain('Developer ID')
  expect(dialog().textContent).toContain('Verify the current Windows agent')
  await act(async () => fireEvent.click(button('Update Everything')))
  expect(combined.mock.calls).toEqual([[{ token: release.token, id: null }]])
  expect(install).not.toHaveBeenCalled()
})

it('drops a replaced Windows offer and never interprets a returned joint result as a Mac restart', async () => {
  const fresh = { ...windows, id: '9'.repeat(64), version: '1.3.2' }
  agent.mockResolvedValueOnce(managed).mockResolvedValue({
    ...health,
    supervisor: { ...supervisor, offer: fresh },
  })
  combined.mockResolvedValue('updated')
  await timedOpen()
  await act(async () => fireEvent.click(button('Check for Updates')))
  const oldButton = button('Update Everything')
  await advance(4000)
  expect(dialog().textContent).toContain('Windows agent to v1.3.2 first')
  expect(dialog().textContent).not.toContain(windows.id)
  fireEvent.click(oldButton)
  expect(combined).not.toHaveBeenCalled()
  await act(async () => fireEvent.click(button('Update Everything')))
  expect(combined.mock.calls).toEqual([[{ token: release.token, id: fresh.id }]])
  expect(screen.getByRole('alert').textContent).toContain('Update status unknown')
  expect(button('Update Everything').hasAttribute('disabled')).toBe(true)
})

it('passes no Mac token when the manual Mac check is current and refreshes Windows health on success', async () => {
  agent.mockResolvedValueOnce(managed).mockResolvedValue({
    ...health,
    supervisor: { ...idle, version: windows.version },
    commit: windows.commit,
  })
  check.mockResolvedValue(null)
  combined.mockResolvedValue('updated')
  await open()
  await act(async () => fireEvent.click(button('Check for Updates')))
  expect(dialog().textContent).toContain('The Mac app is current')
  await act(async () => fireEvent.click(button('Update Everything')))
  expect(combined.mock.calls).toEqual([[{ token: null, id: windows.id }]])
  expect(dialog().textContent).toContain('Windows updated and reconnected')
  expect(dialog().textContent).toContain('Windows agent · v1.2.0')
  expect(button('Update Everything').hasAttribute('disabled')).toBe(true)
  await act(async () => fireEvent.click(button('Check for Updates')))
  expect(dialog().textContent).toContain('Both devices are current')
  expect(button('Update Everything').hasAttribute('disabled')).toBe(true)
  expect(install).not.toHaveBeenCalled()
})

it('prevents Mac-only and coordinated restarts when the paired PC cannot be checked', async () => {
  agent.mockRejectedValue('Cannot reach the paired PC.')
  await open()
  expect((await offer()).hasAttribute('disabled')).toBe(true)
  expect(button('Update Everything').hasAttribute('disabled')).toBe(true)
  expect(dialog().textContent).toContain('Reconnect the paired PC')
  expect(combined).not.toHaveBeenCalled()
  expect(install).not.toHaveBeenCalled()
})

it.each([
  { s: { ...idle, version: '1.0.9' }, mac: true, hint: 'agent v1.1.0' },
  { s: { ...idle, reason: 'restart_reserved' }, mac: false, hint: 'restart reserved' },
  { s: { ...idle, phase: 'rolled_back' }, mac: false, hint: 'restored the previous' },
  { s: { ...idle, phase: 'disabled' }, mac: false, hint: 'Managed updates are disabled' },
  { s: { ...supervisor, offer: null }, mac: false, hint: 'Incomplete agent status' },
  { s: { ...supervisor, offer: { ...windows, min_mac: '1.3.0' } }, mac: true, hint: 'Update the Mac separately' },
  { s: { ...supervisor, phase: 'incompatible' }, mac: false, hint: 'release is incompatible' },
  { s: { ...supervisor, phase: 'incompatible', reason: 'mac_update_required' }, mac: false, hint: 'mac update required' },
  {
    s: { ...supervisor, phase: 'incompatible', reason: 'other', offer: { ...windows, min_mac: '1.3.0' } },
    mac: false,
    hint: 'Resolve the Windows supervisor status',
  },
])('gates joint installation for $hint', async ({ s, mac, hint }) => {
  agent.mockResolvedValue({ ...health, supervisor: s })
  await open()
  expect((await offer()).hasAttribute('disabled')).toBe(!mac)
  expect(button('Update Everything').hasAttribute('disabled')).toBe(true)
  expect(dialog().textContent).toContain(hint)
  expect(combined).not.toHaveBeenCalled()
})

it('allows a separate Mac update when the offered agent explicitly requires a higher Mac version', async () => {
  agent.mockResolvedValue({
    ...health,
    supervisor: {
      ...supervisor,
      offer: { ...windows, min_mac: '1.3.0' },
      phase: 'incompatible',
      reason: 'mac_update_required',
    },
  })
  await open()
  const mac = await offer()
  expect(dialog().textContent).toContain('requires Mac app v1.3.0 or later')
  expect(button('Update Everything').hasAttribute('disabled')).toBe(true)
  await act(async () => fireEvent.click(mac))
  expect(install.mock.calls).toEqual([[{ token: release.token }]])
  expect(combined).not.toHaveBeenCalled()
})

it.each(['Update & Restart', 'Update Everything'])('keeps the old private window locked through handoff · %s', async (action) => {
  agent.mockResolvedValue(managed)
  status.mockResolvedValue({ ...local, channel: 'private' })
  install.mockResolvedValue('restarted')
  combined.mockResolvedValue('restarted')
  await timedOpen()
  await act(async () => fireEvent.click(button('Check for Updates')))
  await act(async () => fireEvent.click(button(action)))
  await advance(8000)
  expect(dialog().textContent).toContain('Restarting VIOLETT Lab')
  expect(dialog().textContent).not.toContain('Update canceled')
  expect(screen.queryByRole('alert')).toBeNull()
  expect(button('Update Everything').hasAttribute('disabled')).toBe(true)
  expect(button('Close').hasAttribute('disabled')).toBe(true)
  expect(agent).toHaveBeenCalledTimes(1)
  expect(progress).not.toHaveBeenCalled()
})

it('discards an interrupted approval and requires a fresh manual check, even after automatic reconnect', async () => {
  agent.mockResolvedValueOnce(managed).mockRejectedValueOnce('Disconnected.').mockResolvedValue(managed)
  combined.mockRejectedValueOnce('The Mac update stopped. Verify Windows before retrying.')
  await timedOpen()
  await act(async () => fireEvent.click(button('Check for Updates')))
  await act(async () => fireEvent.click(button('Update Everything')))
  expect(screen.getByRole('alert').textContent).toContain('Mac update stopped')
  expect(screen.queryByText('Update & Restart')).toBeNull()
  await advance(8000)
  expect(button('Update Everything').hasAttribute('disabled')).toBe(true)
  expect(check).toHaveBeenCalledTimes(1)
  expect(combined).toHaveBeenCalledTimes(1)
})

it('suspends old receipt reads during a native update, then reads the final receipt once', async () => {
  const prior = 'Previous update confirmed.'
  const late = 'Windows approval may have been interrupted.'
  const final = 'Lab verified the new Windows version.'
  const inFlight = pending<typeof local & { recovery: string }>()
  const native = pending<string>()
  status
    .mockResolvedValueOnce({ ...local, recovery: prior })
    .mockReturnValueOnce(inFlight.promise)
    .mockResolvedValue({ ...local, recovery: final })
  agent.mockResolvedValue(managed)
  check.mockResolvedValue(null)
  combined.mockReturnValueOnce(native.promise)
  progress.mockResolvedValue('Verifying the Windows agent…')
  await timedOpen()
  expect(dialog().textContent).toContain(prior)
  await advance(4000)
  expect(status).toHaveBeenCalledTimes(2)
  await act(async () => fireEvent.click(button('Check for Updates')))
  fireEvent.click(button('Update Everything'))
  await act(async () => inFlight.resolve({ ...local, recovery: late }))
  await advance(8000)
  expect(dialog().textContent).toContain('Verifying the Windows agent')
  expect(dialog().textContent).not.toContain(prior)
  expect(dialog().textContent).not.toContain(late)
  expect(status).toHaveBeenCalledTimes(2)
  expect(dismiss).not.toHaveBeenCalled()
  await act(async () => native.resolve('updated'))
  expect(status).toHaveBeenCalledTimes(3)
  expect(dialog().textContent).toContain(final)
  expect(combined).toHaveBeenCalledTimes(1)
})

it('shows the local startup receipt, follows recovery and dismisses only on request', async () => {
  const first = 'Windows verification is pending.'
  const next = 'Windows reconnected after restart.'
  status.mockResolvedValueOnce({ ...local, recovery: first }).mockResolvedValue({ ...local, recovery: next })
  dismiss.mockRejectedValueOnce(new Error('internal'))
  vi.useFakeTimers()
  await act(async () => {
    render(<App />)
  })
  expect(screen.getByText(first)).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Review update' }))
  expect(dialog().textContent).toContain(first)
  await advance(4000)
  expect(dialog().textContent).toContain(next)
  expect(dismiss).not.toHaveBeenCalled()
  await act(async () => fireEvent.click(button('Dismiss')))
  expect(dialog().textContent).toContain('Could not dismiss')
  await act(async () => fireEvent.click(button('Dismiss')))
  await advance(4000)
  expect(dialog().textContent).not.toContain(next)
  expect(status).toHaveBeenCalledTimes(2)
  expect(check).not.toHaveBeenCalled()
  expect(combined).not.toHaveBeenCalled()
})
