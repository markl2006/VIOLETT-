// @vitest-environment jsdom
import { mockIPC, clearMocks } from '@tauri-apps/api/mocks'
import { cleanup, render, screen, fireEvent, waitFor } from '@testing-library/react'
import { it, expect, afterEach, vi } from 'vitest'
import { References, useRegistry } from './References'
import { Comparison } from './Results'
import { energy, estimate, validate, type Price, type Result, type Revision } from './registry'

const common = {
  id: 'fixture-1',
  provider: 'Sample',
  model: 'example-v1',
  family: 'Fixture',
  date: '2025-01-01',
  source: 'https://example.invalid/ref',
  citation: '<img src=x onerror=alert(1)>',
  conditions: 'Synthetic test only',
}
const price: Price = {
  ...common,
  kind: 'price',
  tier: 'test',
  currency: 'USD',
  input: 2,
  output: 4,
  cached: 0.25,
  reasoning: 5,
}
const result: Result = {
  ...common,
  kind: 'result',
  evidence: 'fixture',
  suite: 'ifeval',
  version: 'test-v1',
  split: 'test',
  metric: 'loose',
  value: 0.5,
  denominator: 4,
  tools: false,
  reasoning: 'unknown',
  context: null,
  compatibility: 'reported_match',
}
afterEach(() => {
  cleanup()
  clearMocks()
})

it('prices all calls in USD per million and excludes cached inputs from standard rates', () => {
  const a = { input: 1000000, cached: 200000, output: 100000, reasoning: 10000 }
  const b = { input: 500000, cached: 0, output: 250000, reasoning: 0 }
  expect(estimate([a, b], price)).toBeCloseTo(4.1)
  expect(estimate([a], { ...price, cached: 0 })).toBeCloseTo(2.05)
  expect(estimate([a], { ...price, reasoning: null })).toBeNull()
  expect(estimate([a], { ...price, cached: null })).toBeNull()
  expect(estimate([b], { ...price, cached: null, reasoning: null, input: 0, output: 0 })).toBe(0)
  expect(estimate([{ ...b, cached: 500001 }], price)).toBeNull()
  expect(estimate([{ ...b, input: -1 }], price)).toBeNull()
  expect(estimate([], price)).toBeNull()
})
it('requires explicit power and tariff and applies PUE only to energy', () => {
  expect(energy(3.6e12, 200, 0.1, 1.5, 0.4)?.total).toBeCloseTo(0.43)
  expect(energy(3.6e12, 200, 0.1, null, null)?.kwh).toBeCloseTo(0.2)
  expect(energy(3.6e12, 200, 0, null, null)?.depreciation).toBeNull()
  expect(energy(3.6e12, 200, null, null, null)).toBeNull()
  expect(energy(3.6e12, null, 1, null, null)).toBeNull()
  expect(energy(3.6e12, 200, 0.1, 0.9, null)).toBeNull()
  expect(energy(null, 200, 0.1, null, null)).toBeNull()
})
it('rejects invalid or ambiguous sources, dates, costs, and claims of local evidence', () => {
  expect(validate(price)).toEqual(price)
  expect(validate(result)).toEqual(result)
  for (const patch of [
    { value: 12 },
    { value: NaN },
    { denominator: 0 },
    { date: '2025-02-29' },
    { date: '2999-01-01' },
    { evidence: 'locally_measured' },
    { metric: 'correct' },
    { model: 'Claude' },
    { model: 'model-2-latest' },
    { source: 'javascript:alert(1)' },
    { source: 'https://user:pass@example.invalid/x' },
    { source: 'https://example.invalid/?key=1' },
    { citation: '' },
    { provider: '\u202Eremote' },
    { command: 'run' },
  ]) {
    expect(() => validate({ ...result, ...patch })).toThrow()
  }
  for (const patch of [
    { input: -1 },
    { currency: 'GBP' },
    { tier: '' },
    { output: Infinity },
    { cached: '0' },
  ])
    expect(() => validate({ ...price, ...patch })).toThrow()
})
function TestBook() {
  const book = useRegistry()
  return (
    <>
      <References book={book} />
      <Comparison
        suite="ifeval"
        metric="loose"
        rows={[]}
        category=""
        results={book.active.filter((r) => r.kind === 'result')}
      />
    </>
  )
}
it('requires review before appending and keeps external data separate from paired rows', async () => {
  const log: Revision[] = []
  const ipc = vi.fn(async (cmd, args) => {
    if (cmd === 'read_references') return log.slice()
    if (cmd !== 'append_reference' || args.expected !== log.length) throw 'Stale'
    log.push({ item: args.item, utc: '2025-03-02T12:23:45.000Z' })
    return log.slice()
  })
  mockIPC(ipc)
  const { container } = render(<TestBook />)
  const click = (name: string) => fireEvent.click(screen.getByRole('button', { name }))
  const draft = (item: Result) =>
    fireEvent.change(screen.getByLabelText('Reference JSON'), { target: { value: JSON.stringify(item) } })
  await waitFor(() =>
    expect(screen.getByRole('button', { name: 'Review JSON' }).hasAttribute('disabled')).toBe(false),
  )
  draft(result)
  click('Review JSON')
  expect(log).toHaveLength(0)
  draft({ ...result, value: 0.25 })
  expect(screen.queryByText('Confirm reviewed record')).toBeNull()
  click('Review JSON')
  click('Confirm reviewed record')
  await screen.findByText('Revision log · 1')
  expect(screen.queryByText(/Sample · example-v1 · 25%/)).toBeNull()
  fireEvent.click(screen.getByLabelText('Equal conditions only'))
  expect(screen.getByText(/Sample · example-v1 · 25%/)).toBeTruthy()
  expect(container.querySelector('img')).toBeNull()
  click('Edit as revision')
  draft(result)
  click('Review JSON')
  expect(screen.getByText('Previous revision')).toBeTruthy()
  click('Confirm reviewed record')
  await screen.findByText('Revision log · 2')
  expect(screen.getByText(/Sample · example-v1 · 50%/)).toBeTruthy()
  expect(screen.queryByText(/Sample · example-v1 · 25%/)).toBeNull()
  expect(log[0].item).toMatchObject({ value: 0.25 })
  expect(ipc.mock.calls.map((c) => c[0])).toEqual(['read_references', 'append_reference', 'append_reference'])
})
it('disables edits when the stored citation history fails validation', async () => {
  mockIPC(async () => [{ utc: '2025-03-02T12:23:45.000Z', item: { ...price, input: -1 } }])
  render(<TestBook />)
  await waitFor(() =>
    expect(screen.getByRole('button', { name: 'Review JSON' }).hasAttribute('disabled')).toBe(true),
  )
  expect(screen.getByText('Revision log · 0')).toBeTruthy()
})
