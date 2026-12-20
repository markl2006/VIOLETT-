import { expect, it } from 'vitest'
import examples from '../../fixtures/smoke-injected.json'
import preset from '../../fixtures/smoke-catalog.json'
import { paired, accuracy, changes, gaps, summarize, underBudget, type Report } from './analysis'

const report = () => structuredClone(examples.ifeval) as unknown as Report
const trial = () => report().rows[1]
it('keeps the two injected runs and catalog aligned without treating them as measurements', () => {
  for (const suite of ['ifeval', 'mmlu_pro'] as const) {
    const r = examples[suite] as unknown as Report
    expect(r.manifest.adapter).toEqual(preset.suites[suite].adapter)
    expect(r.scope).toBe('injected')
    expect(r.rows).toHaveLength(8)
    expect(new Set(r.rows.map((t) => t.task))).toEqual(new Set(preset.suites[suite].tasks.map((t) => t.task)))
  }
  expect(accuracy(report().rows, 'strict')).toEqual({ hits: 0, n: 8, missing: 0, rate: 0 })
  expect(accuracy(report().rows, 'loose').hits).toBe(4)
  expect(accuracy(report().rows, 'correct').rate).toBeNull()
  expect(accuracy((examples.mmlu_pro as unknown as Report).rows, 'correct').hits).toBe(2)
})
it('sums all calls once, keeping peak context, repair tokens and replay separate', () => {
  const t = trial()
  t.calls.push({ ...t.calls[0], input_tokens: 60, output_tokens: 2 })
  const e = {
    kind: 'task_completed',
    seq: 1,
    utc: '',
    data: {
      scored: true,
      task: t.task,
      arm: t.arm,
      repeat: t.repeat,
      repair_tokens: 62,
      verification_ns: 31,
    },
  }
  const a = summarize([t], 'loose', [e, e])
  expect(a).toMatchObject({
    perTask: 172,
    peak: 110,
    input: 160,
    output: 12,
    repairTokens: 62,
    extraCalls: 1,
    perPass: 172,
  })
  expect(a.timings.find((s) => s.name === 'Verification')).toEqual({
    name: 'Verification',
    n: 1,
    median: 31,
    p95: null,
    p99: null,
  })
  expect(a.timings.find((s) => s.name === 'Decode')?.median).toBe(200000000)
})
it('withholds incomplete costs and tail latency without changing runtime denominators', () => {
  const t = trial(),
    fail = trial()
  fail.status = 'failed'
  fail.calls[0].completed = false
  fail.scores.loose = null
  const a = summarize([fail, t], 'strict')
  expect(a).toMatchObject({
    tokens: null,
    peak: null,
    input: null,
    output: null,
    perPass: null,
    n: 1,
    success: 1,
    missing: 1,
    p50: t.elapsed_ns,
  })
  expect(a.timings[0].p95).toBeNull()
  expect(underBudget([fail, t], 'strict', 'tokens', 1000)).toBeNull()
  expect(summarize([], 'strict')).toMatchObject({ tokens: null, rate: null, elapsed: null, p50: null })
})
it('retains partial counters and real zero usage, without imputing visible time or utilization', () => {
  const t = trial()
  t.first_visible_ns = null
  t.calls[0].input_tokens = null
  t.calls[0].output_tokens = 0
  t.before.gpu.utilization_pct = null
  t.after.gpu.utilization_pct = 0
  const a = summarize([t], 'strict')
  expect(a).toMatchObject({
    input: null,
    output: 0,
    tokens: null,
    peak: null,
    utilization: [0],
    loaded: 8192,
  })
  expect(a.timings.find((v) => v.name === 'First visible')?.n).toBe(0)
  expect(a.timings.find((v) => v.name === 'First text token')?.n).toBe(1)
  expect(a.samples.length).toBe(2)
})
it('pools decode durations, samples both GPU boundaries and times only successful turns', () => {
  const a = trial(), b = trial(), failed = trial()
  a.elapsed_ns = 10
  b.elapsed_ns = 40
  failed.elapsed_ns = 200
  failed.status = 'failed'
  failed.before.gpu.free_mib = 1000
  a.after.gpu.utilization_pct = null
  b.before.gpu.utilization_pct = 0
  b.calls[0].eval_ns = 400_000_000
  const result = summarize([a, b, failed], 'strict')
  expect(result.p50).toBe(25)
  expect(result.vram).toBe(failed.before.gpu.total_mib - 1000)
  expect(result.utilization).toEqual([17, 0, 17, 17, 17])
  expect(result.decodeRate).toBe(50)
  a.calls[0].eval_ns = 0
  expect(summarize([a, b], 'strict').decodeRate).toBeNull()
})
it('applies the same per-task threshold without dropping over-budget failures', () => {
  const t = trial(),
    bad = trial()
  bad.status = 'failed'
  t.elapsed_ns = 2000000000
  expect(underBudget([t, bad], 'loose', 'tokens', 110)).toBe(0.5)
  expect(underBudget([t, bad], 'loose', 'tokens', 109)).toBe(0)
  expect(underBudget([t, bad], 'loose', 'seconds', 1)).toBe(0)
  expect(underBudget([t, bad], 'loose', 'seconds', 2)).toBe(0.5)
  expect(underBudget([t, bad], 'loose', 'seconds', 0)).toBeNull()
})
it('gates verdicts on complete method, weights, prompt and runtime fingerprints', () => {
  const a = report()
  expect(gaps(a, report())).toHaveLength(1)
  a.checks.model!.template_sha256 = 'a'.repeat(64)
  a.checks.model!.parameters_sha256 = 'b'.repeat(64)
  const b = structuredClone(a)
  b.manifest.commit = 'd'.repeat(40)
  b.rows[0].scores.strict = true
  b.rows[1].status = 'failed'
  expect(
    changes(a, b, 'strict')
      .rows.map((r) => r.verdict)
      .slice(0, 3),
  ).toEqual(['improved', 'regressed', 'unchanged'])
  for (const mismatch of [
    (r: Report) => (r.manifest.adapter.scorer_sha256 = '1'.repeat(64)),
    (r: Report) => (r.manifest.adapter.prompt_sha256 = '2'.repeat(64)),
    (r: Report) => (r.checks.model!.digest = '3'.repeat(64)),
    (r: Report) => (r.checks.gpu_before!.driver = 'changed'),
    (r: Report) => (r.checks.before = r.checks.resident!.provider),
    (r: Report) => (r.checks.model!.thinking = true),
    (r: Report) => (r.rows[0].before.provider.placement = 'cpu'),
    (r: Report) => (r.rows[1].after.provider.context_length = 4096),
    (r: Report) => (r.scope = 'live'),
    (r: Report) => r.rows.reverse(),
    (r: Report) => (r.manifest.seconds = 120),
  ]) {
    const c = structuredClone(b)
    mismatch(c)
    expect(changes(a, c, 'strict').rows.every((r) => r.verdict === 'inconclusive')).toBe(true)
  }
})

it('restricts differences to jointly graded coordinates', () => {
  const rows = report().rows
  rows[0].scores.strict = true
  rows[1].status = 'failed'
  rows[2].scores.strict = true
  expect(paired(rows, 'strict')).toEqual({ n: 3, bareOnly: 0, fullOnly: 1, delta: 100 / 3 })
  expect(paired(rows.slice(0, 2), 'strict').delta).toBeNull()
})
it('accounts for serial adapter time without double counting replays or substituting server time', () => {
  const t = trial()
  t.calls.push({ ...t.calls[0] })
  t.elapsed_ns = 100
  const generation = (n: number, elapsed: number) => ({
    kind: 'generation_completed',
    utc: '',
    seq: n,
    data: { task: t.task, arm: t.arm, repeat: t.repeat, scored: true, model_round: n, elapsed_ns: elapsed },
  })
  const first = generation(1, 10),
    second = generation(2, 30)
  const outside = (events: ReturnType<typeof generation>[]) =>
    summarize([t], 'strict', events).timings.find((v) => v.name === 'Outside adapter')?.median
  expect(outside([first, first, second])).toBe(60)
  expect(outside([second])).toBeNull()
  expect(outside([first, generation(2, 99)])).toBeNull()
})
