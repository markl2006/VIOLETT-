// @vitest-environment jsdom
import { clearMocks, mockIPC } from '@tauri-apps/api/mocks'
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { App } from './App'
import { type AgentRelease, type Health, type Run, type Supervisor } from './agent'
import { example } from './library'

const offer: AgentRelease = {
  id: 'a'.repeat(64),
  version: '1.1.0',
  min_mac: '0.3.2',
  commit: 'c'.repeat(40),
  protocol: 1,
  notes: '<img src=x onerror="unsafe()"> [Link](https://example.invalid/)',
  signer: 'e'.repeat(64),
}
const supervisor: Supervisor = {
  protocol: 1,
  supervisor_version: '1.0.1',
  version: '1.0.0',
  phase: 'available',
  reason: null,
  offer,
}
const health: Health = {
  v: 1,
  device: 'example.test.ts.net',
  synced: true,
  platform: 'Windows',
  python: '3.11',
  cpu_pct: null,
  system: null,
  gpu: example.report.checks.gpu_before!,
  ollama: { version: '0.40.22', residency: 'cold', placement: null, context_length: null, size_vram: null },
  error: null,
  commit: 'a'.repeat(40),
  model: 'qwen3.5:9b',
  digest: 'b'.repeat(64),
  contexts: [8192],
  suites: ['diagnostic', 'compatibility', 'qualification', 'ifeval', 'mmlu_pro'],
  landscape: { v: 1, ready: true },
  latest: null,
  supervisor,
}

function phase(state: Supervisor['phase'], reason: string | null = null): Health {
  return { ...health, supervisor: { ...supervisor, offer: null, phase: state, reason } }
}
const installed = {
  ...health,
  commit: offer.commit,
  supervisor: { ...supervisor, version: offer.version, phase: 'idle' as const, offer: null },
}
const ipc = vi.fn()
const read = vi.fn()
const approve = vi.fn()
beforeEach(() => {
  HTMLDialogElement.prototype.showModal = function () {
    this.open = true
  }
  HTMLDialogElement.prototype.close = function () {
    this.open = false
  }
  read.mockReset().mockResolvedValue(health)
  approve.mockReset().mockResolvedValue(undefined)
  ipc.mockReset().mockImplementation(async (cmd, args) => {
    if (cmd === 'list_reports' || cmd === 'read_references') return []
    if (cmd === 'update_status') return { version: '0.3.10', configured: true, channel: 'developer_id' }
    if (cmd === 'check_update') {
      return { version: '0.4.0', agent_protocol: 1, landscape: 1, published: '', notes: 'Mac', token: 'fake' }
    }
    if (cmd === 'agent_health') return read()
    if (cmd === 'approve_agent_update') return approve(args)
    if (cmd === 'sync_run') return new Promise(() => {})
    throw new Error('Unexpected command ' + cmd)
  })
  mockIPC(ipc)
})
afterEach(() => {
  cleanup()
  clearMocks()
  vi.useRealTimers()
})

function button(name: string | RegExp) {
  return screen.getByRole('button', { name })
}
function click(name: string | RegExp) {
  fireEvent.click(button(name))
}
async function tests() {
  await act(async () => {
    render(<App />)
  })
  click('Tests')
}
async function poll() {
  await act(async () => {
    await vi.advanceTimersByTimeAsync(4000)
  })
}
const update = 'Update Windows Agent'

it('reviews the exact offer as text, confirms once and follows installation across reconnect and verification', async () => {
  vi.useFakeTimers()
  read
    .mockResolvedValueOnce(health)
    .mockResolvedValueOnce(phase('installing'))
    .mockRejectedValueOnce('Connection lost.')
    .mockResolvedValueOnce(phase('verifying'))
    .mockResolvedValue(installed)
  await tests()
  expect(button(/Windows agent Update available/)).toBeTruthy()
  const panel = screen.getByRole('region', { name: 'Windows agent updates' })
  const view = within(panel)
  expect(view.getByText('Windows agent v1.0.0')).toBeTruthy()
  expect(view.getByText('Protocol v1 · Supervisor v1.0.1')).toBeTruthy()
  expect(view.getByText('Release v1.1.0')).toBeTruthy()
  expect(view.getByLabelText('Windows release notes').textContent).toBe(offer.notes)
  expect(panel.querySelector('a, img, script')).toBeNull()
  for (const field of [offer.id, offer.commit, offer.signer]) expect(view.getByText(field)).toBeTruthy()
  expect(approve).not.toHaveBeenCalled()
  await act(async () => click(update))
  expect(approve.mock.calls).toEqual([[{ id: offer.id }]])
  expect(screen.getByText(/Installing the approved release/)).toBeTruthy()
  expect(button('Run Diagnostic').hasAttribute('disabled')).toBe(true)
  expect(button('Forget device').hasAttribute('disabled')).toBe(true)
  await poll()
  expect(screen.getByText(/Waiting for the Windows agent to reconnect/)).toBeTruthy()
  expect(screen.queryByText('Pair device')).toBeNull()
  await poll()
  expect(screen.getByText(/Checking the new agent/)).toBeTruthy()
  expect(button('Run Diagnostic').hasAttribute('disabled')).toBe(true)
  await poll()
  expect(screen.getByText(/Update confirmed/)).toBeTruthy()
  expect(screen.getByText('Windows agent v1.1.0')).toBeTruthy()
  expect(button('Run Diagnostic').hasAttribute('disabled')).toBe(false)
  expect(approve).toHaveBeenCalledTimes(1)
  expect(ipc.mock.calls.map(([cmd]) => cmd)).not.toContain('start_run')
})

it('reports native cancellation locally and never repeats it on refresh, navigation or changed offers', async () => {
  vi.useFakeTimers()
  approve.mockRejectedValueOnce('Windows agent update cancelled.')
  await tests()
  await act(async () => click(update))
  expect(screen.getByText('Windows agent update cancelled.')).toBeTruthy()
  expect(screen.getByText('Connected via Tailscale')).toBeTruthy()
  expect(button(update).hasAttribute('disabled')).toBe(false)
  click('Dashboard')
  const next = { ...offer, id: 'f'.repeat(64), version: '1.2.0' }
  read.mockResolvedValue({ ...health, supervisor: { ...supervisor, offer: next } })
  await poll()
  click('Tests')
  expect(screen.getByText(next.id)).toBeTruthy()
  expect(screen.queryByText(offer.id)).toBeNull()
  expect(screen.queryByText(/update cancelled/)).toBeNull()
  expect(approve.mock.calls).toEqual([[{ id: offer.id }]])
})

it('requires a matching version and commit before claiming success', async () => {
  read.mockResolvedValueOnce(health).mockResolvedValue({ ...installed, commit: 'd'.repeat(40) })
  await tests()
  await act(async () => click(update))
  expect(screen.getByRole('alert').textContent).toContain('not confirmed')
  expect(screen.queryByText(/Update confirmed/)).toBeNull()
})

it('allows one native confirmation at a time and never transfers it to a new release', async () => {
  vi.useFakeTimers()
  let decline!: (reason: string) => void
  approve.mockImplementationOnce(() => new Promise((_, reject) => {
    decline = reject
  }))
  await tests()
  click(update)
  await poll()
  expect(screen.getByText(/Review the release in the confirmation dialog/)).toBeTruthy()
  expect(screen.queryByText(update)).toBeNull()
  expect(button('Run Diagnostic').hasAttribute('disabled')).toBe(true)
  expect(read).toHaveBeenCalledTimes(1)
  const next = { ...offer, id: 'f'.repeat(64), version: '1.2.0' }
  read.mockResolvedValue({ ...health, supervisor: { ...supervisor, offer: next } })
  await act(async () => decline('The release changed.'))
  await poll()
  expect(screen.getByText(next.id)).toBeTruthy()
  expect(screen.queryByText(offer.id)).toBeNull()
  expect(approve.mock.calls).toEqual([[{ id: offer.id }]])
})

it('shows a failed approval only after checking the current offer and waits for another click', async () => {
  vi.useFakeTimers()
  approve.mockRejectedValueOnce('Wait for the Windows run to finish and sync before updating.')
  await tests()
  await act(async () => click(update))
  await poll()
  expect(screen.getByRole('alert').textContent).toContain('Wait for the Windows run')
  expect(button(update).hasAttribute('disabled')).toBe(false)
  expect(approve).toHaveBeenCalledTimes(1)
})

it('recovers an ambiguous approval from health alone and shows an explicit rollback', async () => {
  vi.useFakeTimers()
  approve.mockRejectedValueOnce('Approval acknowledgement lost.')
  read
    .mockResolvedValueOnce(health)
    .mockRejectedValueOnce('Disconnected.')
    .mockResolvedValueOnce(phase('verifying'))
    .mockResolvedValue(phase('rolled_back', 'verification_timeout'))
  await tests()
  await act(async () => click(update))
  expect(screen.getByText(/Waiting for the Windows agent to reconnect/)).toBeTruthy()
  await poll()
  expect(screen.getByText(/Checking the new agent/)).toBeTruthy()
  await poll()
  expect(screen.getByRole('alert').textContent).toContain('restored the previous agent')
  expect(screen.getByText('verification timeout')).toBeTruthy()
  expect(screen.queryByText(update)).toBeNull()
  expect(approve).toHaveBeenCalledTimes(1)
})

it.each(['running', 'cancelling', 'succeeded'] as const)('holds approval for an unsynced run · %s', async (status) => {
  const run: Run = {
    id: '7'.repeat(32),
    settings: { suite: 'diagnostic', model: health.model, context: 8192, configuration: 'baseline', repeats: 1, seed: 313 },
    status,
    utc: '2026-12-18T12:00:00Z',
    commit: health.commit,
    last_seq: 1,
    error: null,
  }
  read.mockResolvedValue({ ...health, latest: run, synced: false })
  await tests()
  if (status !== 'succeeded') expect(button('Windows agent Running')).toBeTruthy()
  expect(button(update).hasAttribute('disabled')).toBe(true)
  expect(screen.getByText(status === 'succeeded' ? /Wait for the run to sync/ : /Wait for the active run/)).toBeTruthy()
  click(update)
  expect(approve).not.toHaveBeenCalled()
})

it.each(['available', 'incompatible'] as const)('explains a newer Mac requirement without permitting approval · %s', async (phase) => {
  read.mockResolvedValue({
    ...health,
    supervisor: { ...supervisor, phase, offer: { ...offer, min_mac: '0.3.11' } },
  })
  await tests()
  expect(screen.getByText(/Requires Mac app v0.3.11/)).toBeTruthy()
  expect(screen.getByText(/Update the Mac app first/)).toBeTruthy()
  expect(button(update).hasAttribute('disabled')).toBe(true)
  expect(approve).not.toHaveBeenCalled()
})

it('on restart prevents Dashboard, Landscape and Mac installation during a supervisor verification', async () => {
  read.mockResolvedValue(phase('verifying'))
  await tests()
  click('Dashboard')
  expect(screen.queryByText('Run Diagnostic')).toBeNull()
  click('Updates')
  await act(async () => click('Check for Updates'))
  expect(button('Update & Restart').hasAttribute('disabled')).toBe(true)
  expect(screen.getByText(/Wait for the Windows agent update/)).toBeTruthy()
  click('Manage in Tests')
  expect(screen.getByText('Windows workstation')).toBeTruthy()
  click('Intelligence Landscape')
  await screen.findByText(/Wait for the Windows agent update/)
  expect(button('Run IFEval').hasAttribute('disabled')).toBe(true)
  expect(approve).not.toHaveBeenCalled()
})

it.each([
  { s: undefined, detail: /Agent version unavailable/ },
  { s: phase('disabled').supervisor, detail: /Managed updates are disabled/ },
  { s: phase('error', 'signature_invalid').supervisor, detail: /Windows reported an update error/ },
])('retains the existing test controls when no release can be approved · $detail', async ({ s, detail }) => {
  read.mockResolvedValue({ ...health, supervisor: s })
  await tests()
  expect(screen.getByText(detail)).toBeTruthy()
  expect(button('Run Diagnostic').hasAttribute('disabled')).toBe(false)
  expect(screen.queryByText(update)).toBeNull()
  expect(approve).not.toHaveBeenCalled()
})
