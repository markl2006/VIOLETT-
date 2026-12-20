import type { Benchmark, Observation, Remote } from '../agent'
import type { Checks, Snapshot } from '../report'
import { placement, runtimeFinding, stableSamples } from '../comparison'
import { median, percentile } from '../report'

export const arms = { bare: 'Bare Qwen', full: 'VIOLETT · Full' }
export type Mode = keyof typeof arms
export type Metric = 'strict' | 'loose' | 'correct'
export type Adapter = Record<
  | 'version'
  | 'dataset'
  | 'revision'
  | 'dataset_sha256'
  | 'license'
  | 'split'
  | 'prompt_sha256'
  | 'scorer_sha256'
  | 'policy'
  | 'source'
  | 'retrieved',
  string
>
type Count = number | null
export type Call = {
  input_tokens: Count
  output_tokens: Count
  duration_ns: Count
  eval_ns: Count
  load_ns: Count
  prompt_eval_ns: Count
  completed: boolean
}
export type Trial = {
  arm: Mode
  repeat: number
  task: string
  category: string
  status: string
  error: string | null
  elapsed_ns: number
  first_token_ns: Count
  first_visible_ns: Count
  before: Snapshot
  after: Snapshot
  scores: Record<Metric, boolean | null>
  calls: Call[]
}
export type Report = {
  suite: Benchmark
  scope: 'live' | 'injected'
  utc: string
  platform: string
  checks: Checks
  complete: boolean
  seed: number
  repeats: number
  manifest: {
    v: 1
    commit: string
    adapter: Adapter
    context: number
    output_tokens: number
    bare_max_calls: number
    input_bound_bytes: number
    output_byte_policy: string
    max_calls: number
    seconds: number
    controller: string
    order: string
    tools: false
    retrieval: false
    thinking: false
    temperature: number | null
    top_p: number | null
  }
  rows: Trial[]
}

// Only the native validator can introduce live reports. Imported qualification
// JSON and the separate citations journal never take this path.
export function archived(remote: Remote | undefined, suite: Benchmark) {
  const r = remote?.report as Report | undefined
  if (
    !r ||
    r.manifest?.v !== 1 ||
    r.scope !== 'live' ||
    !r.complete ||
    r.suite !== suite ||
    remote?.run.status !== 'succeeded' ||
    remote.run.settings.suite !== suite ||
    remote.run.commit !== r.manifest.commit ||
    remote.run.settings.seed !== r.seed ||
    remote.run.settings.repeats !== r.repeats ||
    remote.run.settings.context !== r.manifest.context ||
    remote.run.settings.model !== r.checks?.model?.tag ||
    !r.checks.model?.digest ||
    r.checks.model.context !== r.manifest.context ||
    r.checks.model.thinking !== r.manifest.thinking ||
    !r.rows?.length ||
    !stableSamples(r.checks, r.rows)
  )
    return
  return r
}

export const metrics = (s: Benchmark): Metric[] => (s === 'ifeval' ? ['strict', 'loose'] : ['correct'])
export const metricName = { strict: 'Strict prompt', loose: 'Loose prompt', correct: 'Answer accuracy' }
export const modes = Object.keys(arms) as Mode[]
export const known = (n: unknown): n is number => typeof n === 'number' && Number.isFinite(n) && n >= 0
export const sum = (values: Count[]) =>
  values.length && values.every(known) ? values.reduce((a, b) => a + b, 0) : null
const peak = (xs: Count[]) => (xs.length && xs.every(known) ? Math.max(...xs) : null)
export const callTokens = (c: Call) => (c.completed ? sum([c.input_tokens, c.output_tokens]) : null)
export const workload = (r: Trial) => sum(r.calls.map(callTokens))
export const key = (t: Trial) => [t.arm, t.task, t.repeat].join('/')
export function accuracy(rows: Trial[], metric: Metric) {
  const grades = rows.filter((r) => r.status === 'succeeded' && typeof r.scores[metric] === 'boolean')
  const hits = grades.filter((r) => r.scores[metric]).length
  return {
    hits,
    n: grades.length,
    rate: grades.length ? hits / grades.length : null,
    missing: rows.length - grades.length,
  }
}

// Compare only jointly graded observations, including repeated examples.
export function paired(rows: Trial[], metric: Metric) {
  const byKey = new Map(rows.map((r) => [key(r), r]))
  let n = 0,
    fullOnly = 0,
    bareOnly = 0
  for (const row of byKey.values()) {
    if (row.arm !== 'bare' || row.status !== 'succeeded') continue
    const peer = byKey.get(key({ ...row, arm: 'full' }))
    if (peer?.status !== 'succeeded') continue
    const a = row.scores[metric],
      b = peer.scores[metric]
    if (a == null || b == null) continue
    n++
    if (a && !b) bareOnly++
    if (b && !a) fullOnly++
  }
  return { n, fullOnly, bareOnly, delta: n ? (100 * (fullOnly - bareOnly)) / n : null }
}

// A logical task owns its calls exactly once. Warmups, journal replays,
// intermediate/repair subtotals and server total times are never added again.
export function summarize(rows: Trial[], metric: Metric, events: Observation[] = []) {
  const scores = accuracy(rows, metric)
  const calls = rows.flatMap((r) => r.calls)
  const samples = rows.flatMap((r) => [r.before, r.after])
  const tokens = sum(rows.map(workload))
  const elapsed = sum(rows.map((r) => r.elapsed_ns))
  const success = rows.filter((r) => r.status === 'succeeded')
  const times = success.map((r) => r.elapsed_ns).filter(known)
  const finishes = new Map(
    events
      .filter((e) => e.kind === 'task_completed' && e.data.scored === true)
      .map((e) => [[e.data.arm, e.data.task, e.data.repeat].join('/'), e.data]),
  )
  const phases = (name: string) => success.map((r) => finishes.get(key(r))?.[name]).filter(known)
  // Only the serial closed-book protocol supports this subtraction. Match
  // monotonic adapter elapsed times. Server-reported durations can overlap.
  const attempts = new Map(
    events
      .filter((e) => e.kind === 'generation_completed' && e.data.scored === true)
      .map(({ data: d }) => [[d.arm, d.task, d.repeat, d.model_round].join('/'), d.elapsed_ns]),
  )
  const outside = success
    .map((r) => {
      const durations = r.calls.map((_, i) => attempts.get(key(r) + '/' + (i + 1)))
      const elapsed = durations.every(known) ? sum(durations) : null
      return elapsed === null || elapsed > r.elapsed_ns ? null : r.elapsed_ns - elapsed
    })
    .filter(known)
  const durationSample = (key: 'eval_ns' | 'load_ns' | 'prompt_eval_ns' | 'duration_ns') =>
    success.map((r) => sum(r.calls.map((c) => (c.completed ? c[key] : null)))).filter(known)
  const input = sum(rows.map((r) => sum(r.calls.map((c) => (c.completed ? c.input_tokens : null)))))
  const output = sum(rows.map((r) => sum(r.calls.map((c) => (c.completed ? c.output_tokens : null)))))
  const usage = calls.map(callTokens)
  const utilization = samples.map((s) => s.gpu.utilization_pct).filter(known)
  const vram = samples.map((s) => s.gpu.total_mib - s.gpu.free_mib)
  const series: Record<string, number[]> = {
    'Turn latency': times,
    'First text token': success.map((r) => r.first_token_ns).filter(known),
    'First visible': success.map((r) => r.first_visible_ns).filter(known),
    'Server load': durationSample('load_ns'),
    'Prompt processing': durationSample('prompt_eval_ns'),
    Decode: durationSample('eval_ns'),
    'Server total': durationSample('duration_ns'),
    Retrieval: phases('retrieval_ns'),
    'Tool execution': phases('tool_ns'),
    Verification: phases('verification_ns'),
    'Host planning': phases('planning_ns'),
    'Outside adapter': outside,
  }
  const repairs = rows.map((r) => finishes.get(key(r))?.repair_tokens)
  // One missing denominator invalidates the pooled rate, even if other
  // calls supply a nonzero duration.
  const decode = sum(calls.map((c) => (c.completed && c.eval_ns ? c.eval_ns : null)))
  return {
    ...scores,
    rows,
    calls,
    samples,
    tokens,
    input,
    output,
    repairTokens: repairs.every(known) ? sum(repairs) : null,
    decodeRate: output !== null && decode ? (output * 1e9) / decode : null,
    elapsed,
    success: success.length,
    extraCalls: rows.reduce((n, r) => n + Math.max(0, r.calls.length - 1), 0),
    perTask: tokens === null ? null : tokens / rows.length,
    perPass: scores.hits && tokens !== null ? tokens / scores.hits : null,
    peak: rows.every((r) => r.calls.length) ? peak(usage) : null,
    inputPeak: rows.every((r) => r.calls.length)
      ? peak(calls.map((c) => (c.completed ? c.input_tokens : null)))
      : null,
    loaded: peak(samples.map((s) => s.provider.context_length)),
    vram: peak(vram),
    utilization,
    memory: peak(samples.map((s) => (s.system.total_bytes - s.system.available_bytes) / 2 ** 30)),
    allocated: peak(samples.map((s) => s.provider.size_vram / 2 ** 20)),
    p50: median(times),
    throughput: elapsed ? (rows.length * 1e9) / elapsed : null,
    timings: Object.entries(series).map(([name, values]) => ({
      name,
      n: values.length,
      median: median(values),
      p95: percentile(values, 95),
      p99: percentile(values, 99),
    })),
  }
}

export function underBudget(rows: Trial[], metric: Metric, kind: 'tokens' | 'seconds', limit: number) {
  const costs = rows.map((r) => (kind === 'tokens' ? workload(r) : r.elapsed_ns / 1e9))
  if (!rows.length || !known(limit) || !limit || !costs.every(known)) return null
  return (
    rows.filter((r, i) => r.status === 'succeeded' && r.scores[metric] === true && costs[i] <= limit).length /
    rows.length
  )
}

export function gaps(a: Report, b: Report) {
  const m = a.checks.model,
    n = b.checks.model,
    g = a.checks.gpu_before,
    h = b.checks.gpu_before
  const warnings: string[] = []
  if (
    a.scope !== b.scope ||
    a.suite !== b.suite ||
    !a.complete ||
    !b.complete ||
    a.seed !== b.seed ||
    a.repeats !== b.repeats ||
    a.rows.map(key).join() !== b.rows.map(key).join()
  )
    warnings.push('Source, suite or schedule differs.')
  if (
    !m ||
    !n ||
    !m.digest ||
    !m.parameters_sha256 ||
    !m.template_sha256 ||
    m.digest !== n.digest ||
    m.tag !== n.tag ||
    m.context !== n.context ||
    m.thinking !== n.thinking ||
    m.parameters_sha256 !== n.parameters_sha256 ||
    m.template_sha256 !== n.template_sha256 ||
    m.quantization !== n.quantization
  )
    warnings.push('Model or template fingerprints differ or are missing.')
  if (
    !g ||
    !h ||
    g.name !== h.name ||
    g.driver !== h.driver ||
    g.total_mib !== h.total_mib ||
    !stableSamples(a.checks, a.rows) ||
    !stableSamples(b.checks, b.rows) ||
    !a.checks.before || !b.checks.before ||
    placement(a.checks.before) !== placement(b.checks.before) ||
    placement(a.checks.resident!.provider) !== placement(b.checks.resident!.provider) ||
    a.checks.system_before?.total_bytes !== b.checks.system_before?.total_bytes ||
    !a.checks.version ||
    a.checks.version !== b.checks.version ||
    a.platform !== b.platform
  )
    warnings.push('Hardware or runtime differs or is missing.')
  // Ignore commit and retrieval date only. Compare fields independently of JSON key order.
  const controls = (r: Report) => {
    const {
      commit,
      adapter: { retrieved, ...adapter },
      ...protocol
    } = r.manifest
    return JSON.stringify([Object.entries(protocol).sort(), Object.entries(adapter).sort()])
  }
  if (controls(a) !== controls(b)) warnings.push('Protocol, dataset, prompts or scorer changed.')
  return warnings
}

export function changes(a: Report, b: Report, metric: Metric) {
  const warnings = gaps(a, b)
  const before = new Map(a.rows.map((r) => [key(r), r]))
  const rows = b.rows.map((r) => {
    const old = before.get(key(r))
    const gate = runtimeFinding(old && old.status === 'succeeded', r.status === 'succeeded', !warnings.length)
    const prior = old?.scores[metric],
      now = r.scores[metric]
    const verdict =
      gate?.verdict ??
      (prior == null || now == null
        ? 'inconclusive'
        : prior === now
          ? 'unchanged'
          : now
            ? 'improved'
            : 'regressed')
    return { row: r, verdict, reason: gate?.reason ?? metricName[metric], prior, now }
  })
  return { warnings, rows }
}
