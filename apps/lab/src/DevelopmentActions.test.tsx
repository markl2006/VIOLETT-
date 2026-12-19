// @vitest-environment jsdom
import { clearMocks, mockIPC } from '@tauri-apps/api/mocks'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { App } from './App'

afterEach(() => {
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
