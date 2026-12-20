// @vitest-environment jsdom
import { clearMocks, mockIPC } from '@tauri-apps/api/mocks'
import { act, cleanup, fireEvent, render, renderHook, screen } from '@testing-library/react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { useAgent, type Agent, type Health, type Run } from './agent'
import { RunBar, Tests } from './Tests'
import { Workstation } from './Workstation'

const utc = '2026-04-02T09:20:04.002Z'
const observedAt = Date.parse(utc)
const model = 'qwen3.5:9b'
const commit = 'a'.repeat(40)
const health: Health = {
  v: 1,
  device: 'pc.test.ts.net',
  synced: false,
  platform: 'Windows',
  python: '3.11',
  cpu_pct: 12.5,
  system: { total_bytes: 32 * 2 ** 30, available_bytes: 20 * 2 ** 30 },
  gpu: { name: 'NVIDIA GeForce RTX 5080', driver: '1', total_mib: 16384, free_mib: 6656, utilization_pct: 0 },
  ollama: { version: '0.1.0', residency: 'warm', placement: 'gpu', context_length: 8192, size_vram: 2 ** 33 },
  error: null,
  commit,
  model,
  digest: 'b'.repeat(64),
  contexts: [8192],
  suites: ['qualification'],
  latest: null,
}
const run: Run = {
  settings: {
    suite: 'qualification',
    model,
    configuration: 'baseline',
    context: 8192,
    seed: 313,
    repeats: 1,
  },
  utc,
  id: 'c'.repeat(32),
  status: 'running',
  commit,
  last_seq: 2,
  error: null,
}
const progress = {
  run,
  archived: null,
  events: [
    { seq: 1, utc, kind: 'generation_started', data: {} },
    { seq: 2, utc, kind: 'system_sample', data: {} },
  ],
}
const manage = vi.fn()
const monitor = vi.fn()
function card(overrides: Partial<Agent> = {}) {
  const agent = { health, observedAt, checked: true, warning: '', progress: null, ...overrides }
  return <Workstation agent={agent} manage={manage} monitor={monitor} />
}

beforeEach(() => {
  vi.useFakeTimers()
  vi.setSystemTime(observedAt)
})
afterEach(() => {
  cleanup()
  clearMocks()
  vi.clearAllMocks()
  vi.useRealTimers()
})

it('shows real zero GPU use, host-wide used memory, model residency and local receipt time', () => {
  render(card())
  expect(screen.getByRole('status').textContent).toBe('Connected')
  expect(screen.getByRole('heading').textContent).toBe(health.gpu!.name)
  expect(screen.getByText(/^Observed /).getAttribute('datetime')).toBe(utc)
  expect(screen.getByText('0%')).toBeTruthy()
  expect(screen.getByText('12.5%')).toBeTruthy()
  expect(screen.getAllByRole('definition').map((el) => el.textContent)).toEqual([
    '0%',
    '9.5 / 16.0 GiB',
    '12.5%',
    '12.0 / 32.0 GiB',
  ])
  const meters = screen.getAllByRole('meter') as HTMLMeterElement[]
  expect(meters.map((el) => [el.value, el.max])).toEqual([
    [0, 100],
    [9.5, 16],
    [12.5, 100],
    [12, 32],
  ])
  expect(screen.getByText(model)).toBeTruthy()
  expect(screen.getByText(/Loaded on GPU/)).toBeTruthy()
  expect(screen.getByText('No active Lab run')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Workstation details' }))
  expect(manage).toHaveBeenCalledOnce()
})

it('expires a frozen response without another request and recovers on fresh receipt', () => {
  const { rerender } = render(card({ health: { ...health, latest: run }, progress }))
  act(() => vi.advanceTimersByTime(11_999))
  expect(screen.getAllByRole('meter')).toHaveLength(4)
  act(() => vi.advanceTimersByTime(1))
  expect(screen.getByRole('status').textContent).toBe('Stale readings')
  expect(screen.getByText(/^Last seen /).getAttribute('datetime')).toBe(utc)
  expect(screen.queryByRole('meter')).toBeNull()
  expect(screen.queryByText(model)).toBeNull()
  expect(screen.queryByText('Inference in progress')).toBeNull()
  rerender(card({ observedAt: Date.now() }))
  expect(screen.getByRole('status').textContent).toBe('Connected')
  rerender(card({ observedAt: null }))
  expect(screen.queryByRole('meter')).toBeNull()
})

it('retains valid readings when probes fail without replacing unavailable data with zeroes', () => {
  const { rerender } = render(
    card({ health: { ...health, gpu: null, ollama: null, error: 'ollama_unreachable' } }),
  )
  expect(screen.getAllByText('Unavailable')).toHaveLength(2)
  expect(screen.getByText('12.5%')).toBeTruthy()
  expect(screen.getByText(/Readiness unavailable/)).toBeTruthy()
  expect(screen.queryByText('0%')).toBeNull()
  rerender(
    card({
      health: {
        ...health,
        cpu_pct: null,
        system: null,
        gpu: { ...health.gpu!, utilization_pct: null },
        ollama: { version: '1', residency: 'cold', placement: null, context_length: null, size_vram: null },
      },
    }),
  )
  expect(screen.getAllByText('Unavailable')).toHaveLength(3)
  expect(screen.getByRole('meter').getAttribute('aria-label')).toBe('VRAM usage')
  expect(screen.getByText(/Not loaded/)).toBeTruthy()
})

it('reports generation only from caught-up live events for the current run', () => {
  const active = { ...health, latest: run }
  const { rerender } = render(card({ health: active, progress }))
  expect(screen.getByText('Inference in progress')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Monitor run' }))
  expect(monitor).toHaveBeenCalledOnce()
  rerender(card({ health: active, progress: { ...progress, events: progress.events.slice(0, 1) } }))
  expect(screen.getByText('Cognitive qualification running')).toBeTruthy()
  rerender(
    card({
      health: {
        ...health,
        latest: { ...run, id: 'd'.repeat(32), settings: { ...run.settings, suite: 'compatibility' } },
      },
      progress,
    }),
  )
  expect(screen.getByText('Compatibility test · no inference')).toBeTruthy()
  rerender(card({ health: { ...health, latest: { ...run, status: 'succeeded' } }, progress }))
  expect(screen.getByText('No active Lab run')).toBeTruthy()
  expect(screen.queryByText('Inference in progress')).toBeNull()
})

it('waits for the pairing check and offers a recovery path when unpaired or disconnected', () => {
  const { rerender } = render(card({ health: null, checked: false, observedAt: null }))
  expect(screen.getByRole('status').textContent).toBe('Checking connection…')
  expect(screen.queryByRole('button')).toBeNull()
  rerender(card({ health: null, observedAt: null }))
  fireEvent.click(screen.getByRole('button', { name: 'Pair workstation' }))
  rerender(card({ health: null, warning: 'offline', progress }))
  expect(screen.getByRole('status').textContent).toBe('Disconnected')
  expect(screen.queryByRole('meter')).toBeNull()
  expect(screen.queryByText('Inference in progress')).toBeNull()
  fireEvent.click(screen.getByRole('button', { name: 'Check connection' }))
  expect(manage).toHaveBeenCalledTimes(2)
})

it('hides expired readings in Tests and Live inspector without disabling cancellation', () => {
  const { result } = renderHook(() => useAgent(false, async () => {}))
  const cancel = vi.fn()
  const agent = {
    ...result.current,
    cancel,
    health: { ...health, latest: run },
    progress,
    observedAt,
    checked: true,
  }
  const { rerender } = render(<Tests agent={agent} monitor={monitor} open={vi.fn()} />)
  expect(screen.getByLabelText('Live VRAM in use')).toBeTruthy()
  act(() => vi.advanceTimersByTime(12_000))
  expect(screen.getByText('Stale readings')).toBeTruthy()
  expect(screen.queryByLabelText('Live VRAM in use')).toBeNull()
  expect(screen.getByLabelText('Test suite')).toBeTruthy()
  rerender(<RunBar agent={{ ...agent, observedAt: Date.now() }} open={vi.fn()} />)
  expect(screen.getByText(/Device sample · GPU 0%/)).toBeTruthy()
  act(() => vi.advanceTimersByTime(12_000))
  expect(screen.queryByText(/Device sample · GPU/)).toBeNull()
  expect(screen.getByText(/Stale readings/)).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
  expect(cancel).toHaveBeenCalledOnce()
})

it('timestamps successful health responses only and clears last seen on unpairing', async () => {
  const invoke = vi
    .fn()
    .mockResolvedValueOnce(health)
    .mockRejectedValueOnce('offline')
    .mockResolvedValueOnce(null)
  mockIPC(invoke)
  const { result } = renderHook(() => useAgent(true, async () => {}))
  await act(() => vi.advanceTimersByTimeAsync(0))
  expect(result.current.observedAt).toBe(observedAt)
  await act(() => vi.advanceTimersByTimeAsync(4000))
  expect(result.current.health).toBeNull()
  expect(result.current.observedAt).toBe(observedAt)
  await act(() => vi.advanceTimersByTimeAsync(4000))
  expect(result.current.observedAt).toBeNull()
  expect(invoke.mock.calls.map(([name]) => name)).toEqual(['agent_health', 'agent_health', 'agent_health'])
})
