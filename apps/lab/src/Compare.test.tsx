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
  return within(within(screen.getByRole('table')).getByText(name).closest('tr')!)
}

it('marks the offline examples and shows matched denominators, mixed outcomes and reversible differences', async () => {
  render(<Compare entries={[]} />)
  await screen.findByRole('table')
  expect(screen.getByText(/Illustrative fixture data/)).toBeTruthy()
  expect(screen.getAllByText(/Complete schedule/)).toHaveLength(2)
  expect(metric('Runtime success').getByText('45 / 49')).toBeTruthy()
  expect(metric('Runtime success').getByText('-8.16 pp')).toBeTruthy()
  expect(metric('Evaluation misses').getByText('+4 turns')).toBeTruthy()
  expect(metric('Answer correctness').getAllByText('13 / 13')).toHaveLength(2)
  fireEvent.click(screen.getByLabelText('Swap experiments'))
  await screen.findByRole('table')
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

it('filters mixed task outcomes and exposes original failure evidence without a latency gain', async () => {
  render(<Compare entries={[]} />)
  await screen.findByRole('table')
  expect(screen.getByLabelText('Paired changes').textContent).toContain('Compute time was not recorded')
  fireEvent.click(screen.getByText('Task changes'))
  fireEvent.click(screen.getByRole('button', { name: 'Regressed 8' }))
  expect(screen.getAllByRole('button', { expanded: false })).toHaveLength(8)
  fireEvent.click(screen.getByRole('button', { name: /Instruction Full · Trial 1/ }))
  expect(screen.getByText(/Runtime failed. Answer quality is unpaired/)).toBeTruthy()
  expect(screen.getByText('output_limit')).toBeTruthy()
  expect(screen.getAllByText(/no prompt trace/)).toHaveLength(2)
  fireEvent.change(screen.getByLabelText('Task name'), { target: { value: 'conversation' } })
  expect(screen.getByText('No matching task observations')).toBeTruthy()
  fireEvent.click(screen.getByRole('button', { name: 'Inconclusive 7' }))
  fireEvent.click(screen.getByRole('button', { name: /Conversation Bare · Trial 1/ }))
  expect(screen.getByText(/Conversation quality requires human review/)).toBeTruthy()
  expect(screen.getAllByText('Try a short rehearsal.')).toHaveLength(2)
})

it('pairs released text by arm, task and repeat and keeps restricted or held-out text out of Compare', async () => {
  const [a, b] = ['a', 'b'].map(entry)
  a.status = b.status = 'completed'
  const sources = [a, b].map((e, i) => {
    const report = structuredClone(example.report)
    if (i) report.suite = 'heldout' // Deliberately invalid projection to exercise defense in depth.
    const source = paired(e.id, report)
    const turn = { arm: 'full', task: 'product', repeat: 1, scored: true, restricted: false }
    source.remote!.events = [
      { kind: 'task_started', seq: 1, utc: e.utc, data: { ...turn, repeat: 2, prompt: 'wrong repeat' } },
      {
        kind: 'task_started',
        seq: 2,
        utc: e.utc,
        data: { ...turn, prompt: i ? 'hidden' : '<script>test</script>' },
      },
      {
        kind: 'response',
        seq: 3,
        utc: e.utc,
        data: { ...turn, restricted: true, response: 'restricted response' },
      },
      {
        kind: 'response',
        seq: 4,
        utc: e.utc,
        data: { ...turn, response: i ? 'hidden' : 'released response' },
      },
    ]
    return source
  })
  mockIPC((_cmd, args) => sources.find((s) => s.id === (args as { id: string }).id))
  render(<Compare entries={[a, b]} />)
  await screen.findByRole('alert')
  expect(screen.queryByLabelText('Paired changes')).toBeNull()
  fireEvent.click(screen.getByText('Task changes'))
  fireEvent.click(screen.getByRole('button', { name: /Product Full · Trial 1/ }))
  expect(screen.getByText('<script>test</script>').tagName).toBe('BLOCKQUOTE')
  expect(screen.getByText('released response')).toBeTruthy()
  expect(screen.queryByText(/wrong repeat|restricted response|hidden/)).toBeNull()
  expect(screen.getByText(/Held-out text is withheld/)).toBeTruthy()
})
