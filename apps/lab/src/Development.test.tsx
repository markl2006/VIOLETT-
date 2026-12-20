// @vitest-environment jsdom
import { mockIPC, clearMocks } from '@tauri-apps/api/mocks'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { App } from './App'
import { modeKey } from './Navigation'
import { Development } from './Development'
import { preparePlan } from './CandidatePlan'
import { example } from './library'

// Illustrative GitHub metadata only. Never use a developer's credentials in tests.
const sha = 'e'.repeat(40)
const pull = { number: 9, baseSha: 'a'.repeat(40) }
const repo = {
  pulls: [{ ...pull, branch: 'example:patch', base: 'main', sha, title: '<img src=x>', draft: true }],
  branches: [{ name: 'main', sha }],
  branchesLimited: true,
}
const details = {
  sha,
  files: [{ name: 'example.py', status: 'modified', additions: 3, deletions: 1 }],
  filesLimited: true,
  checks: [{ name: 'Offline tests', status: 'completed', conclusion: 'failure' }],
  statuses: null,
}

afterEach(() => {
  localStorage.removeItem(modeKey)
  clearMocks()
  cleanup()
})

function click(name: string | RegExp) {
  fireEvent.click(screen.getByRole('button', { name }))
}

it('opens disconnected, loads only on demand and pins inert PR text and CI to the selected SHA', async () => {
  const read = vi.fn().mockResolvedValueOnce(repo).mockResolvedValueOnce(details)
  mockIPC((cmd, args) => {
    if (cmd === 'list_reports') return []
    if (cmd === 'agent_health') return null
    return read(cmd, args)
  })
  localStorage.setItem(modeKey, 'advanced')
  render(<App />)
  click('Development')
  expect(await screen.findByText('GitHub disconnected')).toBeTruthy()
  expect(read).not.toHaveBeenCalled()
  click('Load from GitHub')
  expect((await screen.findByText('<img src=x>')).tagName).toBe('BDI')
  click(/#9/)
  expect(await screen.findByText('example.py')).toBeTruthy()
  expect(screen.getByText('failure')).toBeTruthy()
  expect(screen.getByText('Unavailable')).toBeTruthy()
  expect(screen.getByText(/Partial list/)).toBeTruthy()
  expect(screen.getByText(sha)).toBeTruthy()
  expect(read.mock.calls.map(([cmd]) => cmd)).toEqual(['github_repository', 'github_revision'])
  expect(read).toHaveBeenLastCalledWith('github_revision', { sha, pull })
})

it('rejects a changed head and clears stale evidence on a failed refresh', async () => {
  const read = vi
    .fn()
    .mockResolvedValueOnce(repo)
    .mockResolvedValueOnce({ ...details, sha: 'b'.repeat(40) })
    .mockResolvedValueOnce({ ...details, checks: [], statuses: [{ name: 'build', state: 'pending' }] })
    .mockRejectedValueOnce(new Error('sensitive network detail'))
  mockIPC((cmd, args) => read(cmd, args))
  render(<Development />)
  click('Load from GitHub')
  await screen.findByText(/Branches 1/)
  click(/Branches 1/)
  click(/main/)
  expect((await screen.findByRole('alert')).textContent).toMatch(/Revision changed/)
  expect(screen.queryByText('example.py')).toBeNull()
  click(/main/)
  expect(await screen.findByText('pending')).toBeTruthy()
  expect(screen.getByText('None reported')).toBeTruthy()
  expect(read).toHaveBeenLastCalledWith('github_revision', { sha, pull: null })
  click('Refresh GitHub')
  expect(await screen.findByText('GitHub disconnected')).toBeTruthy()
  expect(screen.queryByText('example.py')).toBeNull()
  expect(screen.queryByText(/sensitive/)).toBeNull()
})

it('requires review of both exact identifiers and the supported qualification contract', () => {
  const source = { ...example, id: 'd'.repeat(64), report: structuredClone(example.report) }
  const review = { candidate: sha, baseline: source.id }
  expect(preparePlan(sha, source)).toBeNull()
  expect(preparePlan(sha, source, { ...review, baseline: 'changed' })).toBeNull()
  expect(preparePlan('a'.repeat(40), source, review)).toBeNull()
  expect(preparePlan('main', source, { ...review, candidate: 'main' })).toBeNull()
  expect(preparePlan(sha, source, review)?.baseline.archiveSha256).toBe(source.id)
  source.report.rows[0].status = 'running'
  expect(preparePlan(sha, source, review)).toBeNull()
  source.report = structuredClone(example.report)
  source.report.checks.model!.quantization = 'unsupported'
  expect(preparePlan(sha, source, review)).toBeNull()
  source.report = structuredClone(example.report)
  source.report.checks.model!.digest = 'unknown'
  expect(preparePlan(sha, source, review)).toBeNull()
  source.report = structuredClone(example.report)
  const { rows, interruption, checks } = source.report
  for (const snapshot of [
    checks.resident!,
    ...[...rows, ...interruption].flatMap((t) => [t.before, t.after]),
  ]) {
    snapshot.provider.placement = 'cpu'
    snapshot.provider.size_vram = 0
  }
  expect(preparePlan(sha, source, review)).toBeNull()
  source.report = { ...example.report, complete: false }
  expect(preparePlan(sha, source, review)).toBeNull()
})

it('binds local planning review to one selected SHA and never submits a job', async () => {
  const read = vi.fn().mockResolvedValueOnce(repo).mockResolvedValueOnce(details)
  mockIPC((cmd, args) => read(cmd, args))
  render(<Development />)
  click('Load from GitHub')
  await screen.findByText(/Branches 1/)
  click(/#9/)
  fireEvent.click(await screen.findByText('Plan a qualification'))
  fireEvent.change(screen.getByLabelText('Planning baseline'), { target: { value: 'example' } })
  const button = await screen.findByRole('button', { name: 'Prepare local plan' })
  expect(button.hasAttribute('disabled')).toBe(true)
  fireEvent.click(screen.getByRole('checkbox'))
  fireEvent.click(button)
  const json = screen.getByText(/qualification-proposal/).textContent!
  expect(JSON.parse(json)).toMatchObject({
    version: 1,
    execution: 'blocked',
    candidate: { sha, provenance: 'public-unverified' },
    baseline: { archiveSha256: null, scope: 'injected', engineSha: null },
    qualification: { suite: 'baseline', context: 8192, scheduled: 49, seed: 313 },
  })
  expect(json).not.toMatch(/<img|review_text|prompt_submitted|example.py/)
  fireEvent.click(screen.getByRole('checkbox'))
  expect(screen.queryByText(/qualification-proposal/)).toBeNull()
  click(/Branches 1/)
  expect(screen.queryByText('Plan a qualification')).toBeNull()
  expect(read.mock.calls.map(([cmd]) => cmd)).toEqual(['github_repository', 'github_revision'])
})
