// @vitest-environment jsdom
import { clearMocks, mockIPC } from '@tauri-apps/api/mocks'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { App } from './App'
import { modeKey } from './Navigation'

afterEach(() => {
  localStorage.removeItem(modeKey)
  cleanup()
  clearMocks()
  vi.unstubAllGlobals()
})

const commit = 'a'.repeat(40)
const button = (name: string) => screen.getByRole('button', { name }) as HTMLButtonElement

it('keeps the native confirmation as the only source of the target and blocks duplicate actions', async () => {
  let cancel!: () => void
  const consent = new Promise((resolve) => {
    cancel = () => resolve({ status: 'cancelled', message: 'Cancelled before making changes.' })
  })
  const commands = vi.fn(async (cmd, args) => {
    if (cmd === 'agent_health') return null
    if (cmd === 'list_reports') return []
    if (cmd === 'update_everything') {
      args.onProgress.onmessage('Checking Windows · ' + commit)
      return consent
    }
  })
  mockIPC(commands)
  render(<App />)
  await screen.findByText('Disconnected')
  const update = button('Update Everything')
  const run = button('Run Tests & Report')
  fireEvent.click(update)
  await screen.findByText('Checking Windows · ' + commit)
  expect(run.disabled && update.disabled).toBe(true)
  fireEvent.click(button('Advanced'))
  expect(screen.getByText('Checking Windows · ' + commit)).toBeTruthy()
  fireEvent.click(button('Simple'))
  expect(button('Update Everything').disabled).toBe(true)
  fireEvent.click(update)
  fireEvent.click(run)
  const updates = commands.mock.calls.filter(([name]) => name === 'update_everything')
  expect(updates).toHaveLength(1)
  expect(Object.keys(updates[0][1])).toEqual(['onProgress'])
  expect(commands.mock.calls.some(([name]) => name === 'start_run')).toBe(false)
  cancel()
  await screen.findByText('CANCELLED')
  expect(update.disabled).toBe(false)
})

it('checks main only on request and discards an old snapshot on error or update', async () => {
  vi.stubGlobal('isTauri', true)
  const head = vi.fn().mockResolvedValueOnce(commit).mockResolvedValueOnce('c'.repeat(40))
    .mockRejectedValueOnce('Offline').mockResolvedValueOnce(commit)
  const commands = vi.fn(async (cmd) => {
    if (cmd === 'list_reports') return []
    if (cmd === 'agent_health') return { commit, model: 'Qwen', contexts: [], suites: [], latest: null }
    if (cmd === 'development_startup') return { commit, managed: true, outcome: null }
    if (cmd === 'github_main') return head()
    if (cmd === 'update_everything') return { status: 'cancelled', message: 'Cancelled.' }
    throw Error(cmd)
  })
  mockIPC(commands)
  render(<App />)
  await screen.findByText('Revisions match')
  expect(head).not.toHaveBeenCalled()
  fireEvent.click(button('Check for updates'))
  await screen.findByText('Up to date')
  fireEvent.click(button('Development'))
  expect(screen.getByText('GitHub main')).toBeTruthy()
  fireEvent.click(button('Check again'))
  await screen.findByText('Update available')
  expect(screen.getByText('c'.repeat(40))).toBeTruthy()
  fireEvent.click(button('Check again'))
  await screen.findByText('GitHub unavailable')
  expect(screen.queryByText('Update available')).toBeNull()
  fireEvent.click(button('Check again'))
  await screen.findByText('Up to date')
  fireEvent.click(button('Update Everything'))
  await screen.findByText('CANCELLED')
  expect(screen.queryByText('Up to date')).toBeNull()
  expect(head).toHaveBeenCalledTimes(4)
})

it('surfaces the result of both native post-restart checks and a failed retry', async () => {
  vi.stubGlobal('isTauri', true)
  mockIPC(async (cmd) => {
    if (cmd === 'list_reports') return []
    if (cmd === 'agent_health') return null
    if (cmd === 'development_startup') return {
      commit, managed: true, outcome: { status: 'success', message: 'Both verified at ' + commit },
    }
    if (cmd === 'update_everything') throw 'Windows did not verify the requested commit.'
  })
  render(<App />)
  await screen.findByText('SUCCESS')
  expect(screen.getByText('Mac aaaaaaaa')).toBeTruthy()
  fireEvent.click(button('Update Everything'))
  await waitFor(() => expect(screen.getByRole('alert').textContent).toContain('Windows did not verify'))
  expect(screen.queryByText('SUCCESS')).toBeNull()
  expect(button('Update Everything').disabled).toBe(false)
})

const attempt = {
  id: 'e'.repeat(32), previous_mac: commit, previous_windows: 'b'.repeat(40),
  target: 'c'.repeat(40), digest: 'd'.repeat(64), model: 'qwen3.5:9b', phase: 'mac',
}

it('shows both prior revisions and an exact partial state, then rechecks without repeating deployment', async () => {
  vi.stubGlobal('isTauri', true)
  let connected = true
  const commands = vi.fn(async (cmd) => {
    if (cmd === 'list_reports') return []
    if (cmd === 'agent_health') return null
    if (cmd === 'development_startup') return {
      commit, managed: true,
      outcome: {
        status: connected ? 'partial' : 'unverified', message: 'Keep both installations.',
        attempt, windows: connected ? attempt.target : null,
      },
    }
    throw Error('Unexpected operation')
  })
  mockIPC(commands)
  render(<App />)
  await screen.findByText('PARTIAL')
  const alert = screen.getByRole('alert')
  for (const value of [attempt.id, attempt.target, attempt.previous_mac, attempt.previous_windows]) {
    expect(alert.textContent).toContain(value)
  }
  expect(alert.textContent).toContain('Windows at verification · ' + attempt.target)
  connected = false
  fireEvent.click(button('Recheck deployment'))
  await screen.findByText('UNVERIFIED')
  expect(screen.getByText('Windows at verification · unverified')).toBeTruthy()
  expect(commands.mock.calls.filter(([cmd]) => cmd === 'development_startup')).toHaveLength(2)
  expect(commands.mock.calls.some(([cmd]) => cmd === 'update_everything')).toBe(false)
})

it('invalidates a previous success if the active Windows checkout drifts', async () => {
  vi.stubGlobal('isTauri', true)
  mockIPC(async (cmd) => {
    if (cmd === 'list_reports') return []
    if (cmd === 'agent_health') return {
      commit, device: 'pc.example.ts.net', contexts: [], suites: [], latest: null, model: attempt.model, digest: attempt.digest,
    }
    if (cmd === 'development_startup') return {
      commit: attempt.target, managed: true,
      outcome: { status: 'success', attempt: { ...attempt, phase: 'verified' }, message: 'Previously verified.' },
    }
  })
  render(<App />)
  await screen.findByText('MISMATCH')
  expect(screen.queryByText('SUCCESS')).toBeNull()
  expect(screen.getByText('Windows health · ' + commit)).toBeTruthy()
})
