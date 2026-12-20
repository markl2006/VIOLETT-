// Only consumes the native reader's bounded, validated qualification projection.
import type { Observation } from './agent'
import {
  conversationThreads,
  hasRequiredScores,
  heldoutPromptHash,
  median,
  outcome,
  percentile,
  scoreLabels,
  tokens,
  type Arm,
  type Checks,
  type Placement,
  type Report,
  type Row,
  type ScoreKey,
  type Snapshot,
  type Task,
} from './report'

export type Verdict = 'improved' | 'regressed' | 'unchanged' | 'inconclusive'
type Finding = { verdict: Verdict; reason: string }
export type TaskDiff = Finding &
  Pick<Row, 'arm' | 'repeat' | 'task'> & {
    key: string
    baseline?: Row
    candidate?: Row
  }

export type Sample = { value: number | null; n: number; hits?: number }
export type Metric = {
  id: string
  label: string
  definition: string
  unit: string
  direction: 'higher' | 'lower' | 'neutral'
  baseline: Sample
  candidate: Sample
  paired: number
  matchedBaseline: number | null
  matchedCandidate: number | null
  delta: number | null
}
export type Comparison = {
  warnings: string[]
  notes: string[]
  comparable: boolean
  tasks: TaskDiff[]
  metrics: Metric[]
}

const coordinate = (row: Row) => [row.arm, row.task, row.repeat].join('/')
const passedRuntime = (row: Row) => row.status === 'succeeded'
export const finalTurn = (row: Row) => ['succeeded', 'failed', 'blocked', 'cancelled'].includes(row.status)
const isConversation = (row: Row) => conversationThreads.some((thread) => thread.includes(row.task))
const scores = Object.keys(scoreLabels) as ScoreKey[]
const negative = (key: ScoreKey) => key === 'unsupported_answer' || key === 'incorrect_claim'
const sameChecks = (a: Row, b: Row) => scores.every((k) => typeof a[k] === typeof b[k])

// Matches qualification_review.validate. Both generations use the same baseline prompt set.
const baselinePromptHash = '15834e96b196506950ecd0b36ba8a7787d80a195e983485e58f574f51c1c618d'
export function knownPrompts(r: Report) {
  return r.prompts_sha256 === (r.suite === 'heldout' ? heldoutPromptHash : baselinePromptHash)
}

export function placement(p: Placement | { residency: 'cold' }) {
  return p.residency === 'cold'
    ? 'cold'
    : [p.residency, p.placement, p.context_length, p.size, p.size_vram].join('/')
}

// Exclude utilization and free memory from the controls. Those are measurements.
export function stableSamples(c: Checks, rows: { before: Snapshot; after: Snapshot }[]) {
  const resident = c.resident
  if (!resident || !c.gpu_before || !c.system_before || !c.model) return false
  const { name, driver, total_mib } = c.gpu_before
  const ram = c.system_before.total_bytes
  const loaded = placement(resident.provider)
  return (
    !!c.warmup?.rounds.length &&
    resident.provider.context_length === c.model.context &&
    [resident, ...rows.flatMap((r) => [r.before, r.after])].every(
      ({ gpu, system, provider }) =>
        gpu.name === name &&
        gpu.driver === driver &&
        gpu.total_mib === total_mib &&
        system.total_bytes === ram &&
        placement(provider) === loaded,
    )
  )
}

export function stableEnvironment({ checks, rows, interruption, repeats }: Report) {
  return (
    interruption.length === repeats &&
    interruption.every((p) => p.cancelled && p.idle.rounds.length && p.foreground.rounds.length) &&
    stableSamples(checks, [...rows, ...interruption])
  )
}

// Check the full schedule before applying any display filter. A seed controls order,
// not the model's sampling. A newer scorer cannot be identified just by its Git label.
function conditions(a: Report, b: Report, right: Map<string, Row>, blockers: string[]) {
  const warnings = [...blockers]
  const notes: string[] = []
  function check(label: string, x: unknown, y: unknown) {
    if (x == null || y == null || x === '' || y === '') warnings.push(label + ' missing.')
    else if (x !== y) warnings.push(label + ' mismatch.')
  }
  if (!a.complete || !b.complete) warnings.push('Incomplete qualification schedule.')
  if (!a.rows.every(finalTurn) || !b.rows.every(finalTurn)) {
    warnings.push('A turn has no final runtime status.')
  }
  check('Suite', a.suite ?? 'baseline', b.suite ?? 'baseline')
  check('Scoring contract (legacy or V1.1)', !!a.suite, !!b.suite)
  check('Prompt hash', a.prompts_sha256, b.prompts_sha256)
  if (!knownPrompts(a) || !knownPrompts(b)) warnings.push('Unrecognized prompt set for this suite.')
  check('Seed', a.seed, b.seed)
  check('Repeat count', a.repeats, b.repeats)
  check('Trial scope (injected or live)', a.scope, b.scope)
  check('Platform', a.platform, b.platform)
  const x = a.checks
  const y = b.checks
  check('Server version', x.version, y.version)
  check('GPU model', x.gpu_before?.name, y.gpu_before?.name)
  check('Driver', x.gpu_before?.driver, y.gpu_before?.driver)
  check('Device memory', x.gpu_before?.total_mib, y.gpu_before?.total_mib)
  check('System memory', x.system_before?.total_bytes, y.system_before?.total_bytes)
  check('Initial residency', x.before && placement(x.before), y.before && placement(y.before))
  check(
    'Loaded placement and context',
    x.resident && placement(x.resident.provider),
    y.resident && placement(y.resident.provider),
  )
  if (!stableEnvironment(a) || !stableEnvironment(b)) {
    warnings.push('Warmup, interruption, hardware, placement or context evidence is missing or inconsistent.')
  }
  if (!x.model || !y.model) warnings.push('Missing model identity.')
  else {
    check('Model tag', x.model.tag, y.model.tag)
    check('Model digest', x.model.digest, y.model.digest)
    check('Configured context', x.model.context, y.model.context)
    check('Quantization', x.model.quantization, y.model.quantization)
    check('Thinking setting', x.model.thinking, y.model.thinking)
    for (const field of ['template_sha256', 'parameters_sha256'] as const) {
      const label = field === 'template_sha256' ? 'Template fingerprint' : 'Parameters fingerprint'
      if (x.model[field] == null && y.model[field] == null)
        notes.push(label + ' unavailable in both reports.')
      else check(label, x.model[field], y.model[field])
    }
  }

  if (a.rows.length !== right.size || a.rows.some((r) => !right.has(coordinate(r)))) {
    warnings.push('Task IDs, arms or repeats differ.')
  } else if (a.rows.some((r, i) => coordinate(r) !== coordinate(b.rows[i]))) {
    warnings.push('Task execution order differs.')
  }
  const pairs = a.rows.flatMap((r) => {
    const other = right.get(coordinate(r))
    return other ? [[r, other]] : []
  })
  if (
    pairs.some(([r, s]) => {
      const keys = Object.keys(r.budget) as (keyof Row['budget'])[]
      return keys.some((k) => r.budget[k] !== s.budget[k])
    })
  )
    warnings.push('Task budget mismatch.')
  if (pairs.some(([r, s]) => passedRuntime(r) && passedRuntime(s) && !sameChecks(r, s))) {
    notes.push('Some successful turns have different recorded checks. Their task verdicts are inconclusive.')
  }
  return { warnings, notes, comparable: !warnings.length }
}

// Standardized and qualification schedules use the same runtime gate. Independent
// scorers can compare answers only when both matched attempts succeeded.
export function runtimeFinding(
  a: boolean | undefined,
  b: boolean | undefined,
  comparable: boolean,
): Finding | null {
  const unknown = (reason: string): Finding => ({ verdict: 'inconclusive', reason })
  if (a === undefined || b === undefined)
    return unknown(a !== undefined ? 'Missing candidate turn.' : 'Missing baseline turn.')
  if (!comparable) return unknown('The run conditions prevent a matched comparison.')
  if (a !== b) {
    return b
      ? { verdict: 'improved', reason: 'Runtime recovered. Answer quality is unpaired.' }
      : { verdict: 'regressed', reason: 'Runtime failed. Answer quality is unpaired.' }
  }
  return a ? null : unknown('Neither turn succeeded.')
}

function classify(a: Row | undefined, b: Row | undefined, comparable: boolean): Finding {
  const runtime = runtimeFinding(a && passedRuntime(a), b && passedRuntime(b), comparable)
  if (runtime) return runtime
  const unknown = (reason: string): Finding => ({ verdict: 'inconclusive', reason })
  if (!a || !b) return unknown('Missing observation.')
  if (isConversation(a)) return unknown('Conversation quality requires human review.')
  if (!sameChecks(a, b) || !hasRequiredScores(a) || !hasRequiredScores(b)) {
    return unknown('Missing or unequal scoring evidence.')
  }
  const changes = scores.filter((k) => a[k] !== b[k])
  if (!changes.length) return { verdict: 'unchanged', reason: 'Same runtime outcome and recorded checks.' }
  const gains = changes.filter((k) => b[k] !== negative(k))
  if (gains.length && gains.length !== changes.length)
    return unknown('Some checks improved and others regressed.')
  return {
    verdict: gains.length ? 'improved' : 'regressed',
    reason: changes.map((k) => scoreLabels[k]).join(', ') + (gains.length ? ' improved.' : ' regressed.'),
  }
}

type Reduction = 'rate' | 'count' | 'mean' | 'median' | 'p95' | 'min' | 'max'
function reduce(values: number[], method: Reduction): Sample {
  const n = values.length
  if (!n) return { value: null, n }
  const sum = () => values.reduce((a, b) => a + b, 0)
  switch (method) {
    case 'rate': {
      const hits = sum()
      return { value: (100 * hits) / n, n, hits }
    }
    case 'count':
      return { value: sum(), n }
    case 'mean':
      return { value: sum() / n, n }
    case 'median':
      return { value: median(values), n }
    case 'p95':
      return { value: percentile(values, 95), n }
    case 'min':
      return { value: Math.min(...values), n }
    case 'max':
      return { value: Math.max(...values), n }
  }
}

type Read = (row: Row, known: boolean) => number | boolean | null | undefined
function measures(tasks: TaskDiff[], comparable: boolean, knownLeft: boolean, knownRight: boolean) {
  // Retain all observations on each side, but reduce matched samples independently
  // so that a missing counter or failed turn cannot change the cohort of a delta.
  function metric(
    id: string,
    label: string,
    definition: string,
    unit: string,
    direction: Metric['direction'],
    method: Reduction,
    read: Read,
  ): Metric {
    const left: number[] = []
    const right: number[] = []
    const matchedLeft: number[] = []
    const matchedRight: number[] = []
    for (const { baseline, candidate } of tasks) {
      const a = baseline && read(baseline, knownLeft)
      const b = candidate && read(candidate, knownRight)
      if (a != null) left.push(Number(a))
      if (b != null) right.push(Number(b))
      if (!comparable || a == null || b == null) continue
      if (id === 'misses' && !sameChecks(baseline!, candidate!)) continue
      matchedLeft.push(Number(a))
      matchedRight.push(Number(b))
    }
    const matchedBaseline = reduce(matchedLeft, method).value
    const matchedCandidate = reduce(matchedRight, method).value
    return {
      id,
      label,
      definition,
      unit,
      direction,
      baseline: reduce(left, method),
      candidate: reduce(right, method),
      paired: matchedLeft.length,
      matchedBaseline,
      matchedCandidate,
      delta: matchedBaseline == null || matchedCandidate == null ? null : matchedCandidate - matchedBaseline,
    }
  }

  const successful =
    (read: Read): Read =>
    (row, known) =>
      passedRuntime(row) ? read(row, known) : null
  const score = (key: ScoreKey, definition: string) =>
    metric(
      key,
      scoreLabels[key],
      definition,
      '%',
      negative(key) ? 'lower' : 'higher',
      'rate',
      successful((row) => row[key]),
    )
  const elapsed = successful((r) => r.elapsed_ns / 1e6)
  const toolTasks: Task[] = ['product', 'multistep', 'decrease', 'board']
  return [
    metric(
      'runtime',
      'Runtime success',
      'Successful turns among all captured attempts, regardless of grades.',
      '%',
      'higher',
      'rate',
      passedRuntime,
    ),
    metric(
      'misses',
      'Evaluation misses',
      'Successful turns failing at least one recorded check. Each turn counts once.',
      'turns',
      'lower',
      'count',
      successful((r) =>
        scores.some((k) => r[k] != null) ? ['miss', 'unsupported'].includes(outcome(r)) : null,
      ),
    ),
    metric(
      'review',
      'Human review',
      'Successful conversation turns requiring human judgment. No rating is inferred.',
      'turns',
      'neutral',
      'count',
      (r, known) => (known ? passedRuntime(r) && isConversation(r) : null),
    ),
    metric(
      'review_text',
      'Review text released',
      'Captured turns containing review text in the report.',
      'turns',
      'neutral',
      'count',
      (r) => r.review_text !== undefined,
    ),
    score(
      'answer_correct',
      'Exact answers among successful turns carrying an answer check, excluding ungraded tasks.',
    ),
    score('instruction_following', 'Exact instruction passes among successful instruction checks.'),
    score('recall', 'Corrected facts recalled with attribution among recorded recall checks.'),
    score('source_grounded', 'Recorded evidence checks passed for applicable recall or multistep answers.'),
    score(
      'multistep',
      'Correct final answer with the required verified workflow among scored multistep turns.',
    ),
    score('abstention', 'Expected refusals among scored missing-evidence controls.'),
    score('unsupported_answer', 'Unsupported claims among successful turns checked for those claims.'),
    score('incorrect_claim', 'Superseded facts claimed among successful turns checked for stale evidence.'),
    score(
      'tool_selection',
      'Correct use or avoidance among scored tool decisions. Extra calls earn no credit.',
    ),
    metric(
      'precision',
      'Tool precision by turn',
      'Tool selection passes among successful scored turns with a recorded proposal.',
      '%',
      'higher',
      'rate',
      successful((r) => (r.diagnostics?.proposals.length ? r.tool_selection : null)),
    ),
    metric(
      'restraint',
      'No-tool restraint',
      'Tool selection passes on successful host tasks that require no tool.',
      '%',
      'higher',
      'rate',
      successful((r, known) =>
        known && r.arm !== 'bare' && !toolTasks.includes(r.task) ? r.tool_selection : null,
      ),
    ),
    metric(
      'p50',
      'Latency p50',
      'Median elapsed time of successful turns, including tool workflows.',
      'ms',
      'lower',
      'median',
      elapsed,
    ),
    metric(
      'p95',
      'Latency p95',
      'Nearest-rank 95th percentile with at least 20 successful turns.',
      'ms',
      'lower',
      'p95',
      elapsed,
    ),
    metric(
      'input',
      'Input per turn',
      'Mean input tokens across successful turns with every input round counted.',
      'tokens',
      'lower',
      'mean',
      successful((r) => tokens(r, 'input_tokens')),
    ),
    metric(
      'output',
      'Output per turn',
      'Mean output tokens across successful turns with every output round counted.',
      'tokens',
      'lower',
      'mean',
      successful((r) => tokens(r, 'output_tokens')),
    ),
    metric(
      'context',
      'Context use',
      'Median of each successful turn’s largest combined token fraction per round.',
      '%',
      'neutral',
      'median',
      successful((r) => (r.max_context_fraction == null ? null : 100 * r.max_context_fraction)),
    ),
    metric(
      'gpu',
      'GPU utilization',
      'Median sampled device utilization after each attempt. GPU compute time is unavailable.',
      '%',
      'neutral',
      'median',
      (r) => r.after.gpu.utilization_pct,
    ),
    metric(
      'vram',
      'Device memory used',
      'Largest sampled device-wide memory use before or after any attempt.',
      'MiB',
      'neutral',
      'max',
      (r) =>
        Math.max(
          r.before.gpu.total_mib - r.before.gpu.free_mib,
          r.after.gpu.total_mib - r.after.gpu.free_mib,
        ),
    ),
    metric(
      'ram',
      'Available RAM',
      'Smallest sampled system-wide available memory before or after any attempt.',
      'MiB',
      'neutral',
      'min',
      (r) => Math.min(r.before.system.available_bytes, r.after.system.available_bytes) / 2 ** 20,
    ),
  ]
}

// Match the existing Experiments definition. Count actual dispatches, including
// failed ones, and require complete telemetry for every selected main turn.
function dispatches(tasks: TaskDiff[], side: 'baseline' | 'candidate', events: Observation[]): Sample {
  const calls = new Map<string, number>()
  const completed = new Map<string, Observation['data']>()
  const missing = { value: null, n: 0 }
  for (const { kind, data } of events) {
    if (data.scored !== true || (kind !== 'task_completed' && kind !== 'tool_executed')) continue
    const key = [data.arm, data.task, data.repeat].join('/')
    if (kind === 'tool_executed') calls.set(key, (calls.get(key) ?? 0) + 1)
    else {
      if (completed.has(key)) return missing
      completed.set(key, data)
    }
  }
  let n = 0
  let hits = 0
  for (const task of tasks) {
    const row = task[side]
    if (!row) continue
    const turn = completed.get(task.key)
    const count = calls.get(task.key) ?? 0
    if (
      !turn ||
      turn.status !== row.status ||
      turn.elapsed_ns !== row.elapsed_ns ||
      turn.tool_calls !== count ||
      (turn.unnecessary_calls !== 0 && turn.unnecessary_calls !== count)
    )
      return missing
    n += count
    hits += turn.unnecessary_calls
  }
  return n ? { n, hits, value: (100 * hits) / n } : missing
}

export function unnecessaryCalls(result: Comparison, left?: Observation[], right?: Observation[]): Metric {
  const baseline = dispatches(result.tasks, 'baseline', left ?? [])
  const candidate = dispatches(result.tasks, 'candidate', right ?? [])
  const delta =
    result.comparable && baseline.value != null && candidate.value != null
      ? candidate.value - baseline.value
      : null
  return {
    id: 'unnecessary',
    label: 'Unnecessary calls',
    definition:
      'Actual invocations on no-tool tasks divided by all invocations, including failed calls. Requires complete dispatch traces. Pairs count turns.',
    direction: 'lower',
    unit: '%',
    baseline,
    candidate,
    delta,
    paired: delta == null ? 0 : result.tasks.length,
    matchedBaseline: delta == null ? null : baseline.value,
    matchedCandidate: delta == null ? null : candidate.value,
  }
}

export function compare(baseline: Report, candidate: Report, arm?: Arm, blockers: string[] = []): Comparison {
  const index = (r: Report) => new Map(r.rows.map((row) => [coordinate(row), row]))
  const left = index(baseline)
  const right = index(candidate)
  const result = conditions(baseline, candidate, right, blockers)
  const tasks: TaskDiff[] = []
  for (const key of new Set([...left.keys(), ...right.keys()])) {
    const a = left.get(key)
    const b = right.get(key)
    const row = a ?? b!
    if (arm && row.arm !== arm) continue
    tasks.push({
      key,
      arm: row.arm,
      repeat: row.repeat,
      task: row.task,
      baseline: a,
      candidate: b,
      ...classify(a, b, result.comparable),
    })
  }
  const metrics = measures(tasks, result.comparable, knownPrompts(baseline), knownPrompts(candidate))
  return { ...result, tasks, metrics }
}
