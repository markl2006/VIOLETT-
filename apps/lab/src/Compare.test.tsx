// @vitest-environment jsdom
import { clearMocks, mockIPC } from '@tauri-apps/api/mocks'
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { afterEach, expect, it, vi } from 'vitest'
import { Compare } from './Compare'
import { example, emptyMetadata, type Entry, type Selection } from './library'
import historical from '../fixtures/qualification.json'
import { type Report } from './report'
import { type Remote } from './agent'

afterEach(() => {
  cleanup()
  clearMocks()
})

function entry(letter: string): Entry {
  return {
    id: letter.repeat(64),
    scope: 'injected',
    model: null,
    suite: 'baseline',
    complete: true,
    utc: example.report.utc,
    attempts: 49,
    importedAt: 0,
    metadata: { ...emptyMetadata, name: 'Experiment ' + letter, engine: 'Manual ' + letter },
  }
}

function paired(id: string, report: Report, status: Remote['run']['status'] = 'succeeded'): Selection {
  return {
    id,
    report,
    remote: {
      run: {
        id: '1'.repeat(32),
        commit: 'c'.repeat(40),
        status,
        utc: report.utc,
        last_seq: 0,
        error: status === 'failed' ? 'benchmark_failed' : null,
        settings: {
          suite: 'qualification',
          model: 'qwen3.5:9b',
          configuration: 'baseline',
          repeats: 1,
          seed: 313,
          context: 8192,
        },
      },
      events: [],
      report: null,
    },
  }
}

function metric(name: string) {
  return within(screen.getByText(name).closest('tr')!)
}

it('marks the offline examples and shows matched denominators, mixed outcomes and reversible differences', () => {
  render(<Compare entries={[]} />)
  expect(screen.getByText(/Illustrative fixture data/)).toBeTruthy()
  expect(screen.getAllByText(/Complete schedule/)).toHaveLength(2)
  expect(metric('Runtime success').getByText('45 / 49')).toBeTruthy()
  expect(metric('Runtime success').getByText('-8.16 pp')).toBeTruthy()
  expect(metric('Evaluation misses').getByText('+4 turns')).toBeTruthy()
  expect(metric('Answer correctness').getAllByText('13 / 13')).toHaveLength(2)
  fireEvent.click(screen.getByLabelText('Swap experiments'))
  expect(metric('Runtime success').getByText('+8.16 pp')).toBeTruthy()
  fireEvent.change(screen.getByLabelText('Compare configuration'), { target: { value: 'bare' } })
  expect(metric('Latency p95').getAllByText('—')).toHaveLength(3)
})

it('loads arbitrary pairs, retains B.1 completion and separates original provenance from manual labels', async () => {
  const [c, b, a] = ['c', 'b', 'a'].map(entry)
  b.status = 'completed'
  b.remoteId = '1'.repeat(32)
  const sources = new Map([
    [a.id, { id: a.id, report: historical as Report }],
    [b.id, paired(b.id, example.report, 'failed')],
    [c.id, { id: c.id, report: example.report }],
  ])
  const read = vi.fn((cmd, args) => {
    expect(cmd).toBe('load_report')
    return sources.get(args.id)
  })
  mockIPC(read)
  render(<Compare entries={[c, b, a]} />)
  expect(await screen.findByText(/Recorded conditions match/)).toBeTruthy()
  fireEvent.click(screen.getByText('Sources and provenance'))
  expect(screen.getByText('failed')).toBeTruthy()
  expect(screen.getByText('c'.repeat(40))).toBeTruthy()
  expect(screen.getByText('Manual b')).toBeTruthy()
  expect(screen.getByText(b.id)).toBeTruthy()
  expect(screen.getByText('Local import · unverified')).toBeTruthy()
  fireEvent.change(screen.getByLabelText('Candidate experiment'), { target: { value: a.id } })
  expect((await screen.findByRole('alert')).textContent).toContain('Scoring contract')
  expect(metric('Runtime success').getByText('—')).toBeTruthy()
  expect(read.mock.calls.map(([, args]) => args.id)).toEqual([b.id, c.id, a.id])
})

it('clears earlier scores on missing reports, mismatched IPC identities and late reads', async () => {
  const [c, b, a] = ['c', 'b', 'a'].map(entry)
  let finish!: (s: Selection) => void
  const late = new Promise<Selection>((resolve) => {
    finish = resolve
  })
  mockIPC((_cmd, args) => {
    const { id } = args as { id: string }
    if (id === c.id) return late
    if (id === a.id) return { id, report: null }
    return { id: a.id, report: example.report }
  })
  render(<Compare entries={[c, b, a]} />)
  expect(await screen.findByRole('alert')).toBeTruthy()
  fireEvent.change(screen.getByLabelText('Baseline experiment'), { target: { value: 'example' } })
  fireEvent.change(screen.getByLabelText('Candidate experiment'), { target: { value: a.id } })
  finish({ id: c.id, report: example.report })
  expect(await screen.findByText(/Choose two cognitive/)).toBeTruthy()
  expect(screen.queryByText('Runtime success')).toBeNull()
})
