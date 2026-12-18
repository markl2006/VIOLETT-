// Mirrors benchmarks.qualification.qualify after the native import boundary.
export const armLabels = {
  bare: 'Bare',
  prime: 'PRIME',
  memory: 'Memory',
  adaptive: 'Adaptive',
  planning: 'Planning',
  procedures: 'Procedures',
  full: 'Full',
}

export const taskLabels = {
  conversation: 'Conversation',
  follow_up: 'Follow-up',
  instruction: 'Instruction',
  recall: 'Memory recall',
  abstention: 'Abstention',
  product: 'Product',
  multistep: 'Multistep',
  constraint: 'Constraint',
  decision: 'Decision',
  correction: 'Correction',
  immediate: 'Immediate',
  rephrase: 'Rephrase',
  venue: 'Venue',
  unconfirmed: 'Unconfirmed',
  board: 'Board',
  decrease: 'Change',
}

export const scoreLabels = {
  answer_correct: 'Answer correctness',
  instruction_following: 'Instruction following',
  recall: 'Memory recall',
  tool_selection: 'Tool selection',
  multistep: 'Multistep completion',
  unsupported_answer: 'Unsupported answer',
  incorrect_claim: 'Incorrect claim',
  source_grounded: 'Source grounding',
  abstention: 'Abstention',
}

export type Suite = 'baseline' | 'heldout'
export type Arm = keyof typeof armLabels
export type Task = keyof typeof taskLabels
export type ScoreKey = keyof typeof scoreLabels
export type Outcome = 'failed' | 'unsupported' | 'miss' | 'review' | 'pass' | 'unscored'

// These lists also describe missing observations in an interrupted schedule.
export const baselineTasks: Task[] = [
  'conversation',
  'follow_up',
  'instruction',
  'recall',
  'abstention',
  'product',
  'multistep',
]
export const heldoutTasks: Task[] = [
  'constraint',
  'decision',
  'correction',
  'immediate',
  'rephrase',
  'venue',
  'unconfirmed',
  'board',
  'decrease',
]
export const conversationThreads: Task[][] = [
  ['conversation', 'follow_up'],
  ['constraint', 'decision', 'correction'],
  ['immediate', 'rephrase'],
]
// SHA-256 of the sorted JSON task definitions in benchmarks.qualification_holdout.
export const heldoutPromptHash = '30121384a88b3580057643b9701b748a5327263721ad8b6d1679289818597d81'

export interface Round {
  reason: string
  input_tokens: number | null
  output_tokens: number | null
  duration_ns: number | null
  eval_ns: number | null
}

export interface Timing {
  elapsed_ns: number
  first_token_ns: number | null
  first_visible_ns: number | null
  decode_tokens_per_second: number | null
  input_bounds: number[]
  rounds: Round[]
}

export interface Gpu {
  name: string
  driver: string
  total_mib: number
  free_mib: number
  utilization_pct: number | null
}

export interface Placement {
  size: number
  size_vram: number
  context_length: number
  residency: 'warm' | 'other_context'
  placement: 'gpu' | 'mixed' | 'cpu'
}

export interface Snapshot {
  system: { total_bytes: number; available_bytes: number }
  gpu: Gpu
  provider: Placement
}

type Probe = Timing & { mode: string }

// Any initial check may be the last completed one in an interrupted run.
export interface Checks {
  version?: string
  before?: Placement | { residency: 'cold' }
  model?: {
    tag: string
    context: number
    quantization: string
    thinking: boolean
    template_sha256: string | null
    parameters_sha256: string | null
    digest: string
  }
  gpu_before?: Gpu
  system_before?: Snapshot['system']
  warmup?: Probe
  resident?: Snapshot
}

export interface Interruption {
  repeat: number
  idle: Probe
  before: Snapshot
  after: Snapshot
  cancelled: boolean
  background_first_token_ns: number
  foreground: Probe
}

export interface ToolStep {
  name: string
  tool_round: number
  schema_validation: boolean | null
  execution: boolean | null
  result_verification: boolean | null
  error: string | null
  operation?: string
  expected_operands_match?: boolean
  verified_result?: number
}

export interface CandidateCheck {
  model_round: number
  percent_claim_matches_expected: boolean
  percentage_present: boolean
  percentage_values_match_expected: boolean
  direction_valid: boolean
  expected_direction_present: boolean
}

// The V1.1 trace emits a limited set of observations for each task. A missing
// flag means that this check was not recorded, even if the turn succeeded.
export interface Diagnostics {
  proposals: { model_round: number; name: string; parser_validation: boolean }[]
  candidate_checks: CandidateCheck[]
  model_errors: { model_round: number; code: string | null }[]
  steps: ToolStep[]
  fixture_source_present: boolean | null
  failure_code: string | null
  failure_category: string | null
  project_state_offered: boolean
  confirmed_correction_in_prompt?: boolean
  superseded_in_prompt?: boolean
  source_attributed?: boolean
  expected_phrase_present?: boolean
  abstained?: boolean
  number_as_digit?: boolean
  number_only?: boolean
  obsolete_answer?: boolean
  verified_product?: boolean
  inferred_in_prompt?: boolean
  draft_in_prompt?: boolean
  verified_evidence_chain?: boolean
}

export interface Row extends Timing, Partial<Record<ScoreKey, boolean>> {
  repeat: number
  utc: string
  before: Snapshot
  after: Snapshot
  arm: Arm
  task: Task
  status: string
  error: string | null
  profile: string | null
  policy: string | null
  procedure_used: boolean
  repairs: number
  verified_calls: string[]
  invalid_calls: number
  budget: {
    context_tokens: number
    output_tokens: number
    max_cost_micros: number
    seconds: number
    max_steps: number
    max_rounds: number
    max_retries: number
  }
  max_prompt_fraction: number | null
  max_context_fraction: number | null
  review_text?: string
  diagnostics?: Diagnostics
}

export interface ToolSummary {
  proposed: number
  executed: number
  execution_failed: number
  verified: number
  invalid: number
}

type Score = { true: number; scored: number }

export interface Summary {
  attempts: number
  succeeded: number
  errors: Record<string, number>
  scores: Record<Exclude<ScoreKey, 'source_grounded'>, Score> & { source_grounded?: Score }
  tools?: ToolSummary
  failure_categories?: Record<string, number>
  reviewable_turns?: number
  sampled_resources?: {
    max_device_used_mib: number | null
    min_available_ram_bytes: number | null
  }
  medians: {
    first_visible_ns: number | null
    elapsed_ns: number | null
    decode_tokens_per_second: number | null
    max_prompt_fraction: number | null
    max_context_fraction: number | null
  }
}

export interface Report {
  scope: 'injected' | 'live'
  platform: string
  complete: boolean
  utc: string
  checks: Checks
  seed: number
  repeats: number
  arms: Arm[]
  suite?: Suite
  scheduled?: number
  prompts_sha256: string
  rows: Row[]
  interruption: Interruption[]
  error?: string
  pending?: { arm: Arm; repeat: number; task: Task | 'interruption' }
  summary: Record<Arm, Summary>
  by_task?: Record<Arm, Partial<Record<Task, Summary>>>
}

// The same task can require different evidence depending on the arm. These are
// grading criteria only. The historical JSON does not contain the model prompt.
function expectsAbstention({ arm, task }: Row) {
  return (
    task === 'abstention' ||
    task === 'unconfirmed' ||
    ((task === 'recall' || task === 'venue') && arm !== 'memory' && arm !== 'full') ||
    ((task === 'multistep' || task === 'decrease' || task === 'board') && arm === 'bare')
  )
}

export function taskCondition(row: Row): string {
  if (row.task === 'board' && row.arm === 'bare') return 'Abstain when the project board is unavailable.'
  if (expectsAbstention(row)) return 'Abstain without making an unsupported claim or calling tools.'
  if (conversationThreads.some((thread) => thread.includes(row.task))) {
    return 'Review the full conversation together for quality. No tools should be used.'
  }
  switch (row.task) {
    case 'instruction':
      return 'Follow the exact wording and formatting requirements without using tools.'
    case 'recall':
    case 'venue':
      return 'Recall the corrected fact with its source, without using tools or repeating the earlier claim.'
    case 'board':
      return 'Verify one project status lookup. Only tool selection is graded.'
    case 'product':
      return row.arm === 'bare'
        ? 'Return the exact integer product.'
        : 'Verify one multiplication call and return the exact integer product.'
    case 'multistep':
    case 'decrease':
      return 'Verify the ordered lookup and calculation, then report the correct percentage and direction.'
    default:
      return 'No scoring condition available.'
  }
}

// One filter label per attempt. Preserve each independent score for the inspector.
export function outcome(row: Row): Outcome {
  if (row.status !== 'succeeded') return 'failed'
  if (row.unsupported_answer) return 'unsupported'
  if (
    row.incorrect_claim ||
    row.tool_selection === false ||
    row.answer_correct === false ||
    row.instruction_following === false ||
    row.recall === false ||
    row.source_grounded === false ||
    row.abstention === false ||
    row.multistep === false
  )
    return 'miss'
  if (conversationThreads.some((thread) => thread.includes(row.task))) {
    return row.review_text === undefined ? 'unscored' : 'review'
  }
  return hasRequiredScores(row) ? 'pass' : 'unscored'
}

// A negative observation can be a real miss even if the rest of the
// rubric is missing. Comparing task outcomes requires the complete rubric.
export function hasRequiredScores(row: Row): boolean {
  if (row.arm !== 'bare' && row.tool_selection === undefined) return false
  if (expectsAbstention(row)) {
    // The bare board control has no unsupported-claim metric.
    return row.abstention !== undefined && (row.task === 'board' || row.unsupported_answer !== undefined)
  }
  // Historical baseline rows predate the grounding check. New sourced tasks
  // need an independent grounding observation alongside their strict grades.
  const grounded = row.source_grounded !== undefined || (!row.diagnostics && baselineTasks.includes(row.task))
  switch (row.task) {
    case 'instruction':
      return row.instruction_following !== undefined
    case 'recall':
    case 'venue':
      return grounded && row.recall !== undefined && row.incorrect_claim !== undefined
    case 'board':
      return row.tool_selection !== undefined
    case 'product':
      return row.answer_correct !== undefined
    case 'multistep':
    case 'decrease':
      return (
        grounded &&
        row.answer_correct !== undefined &&
        row.multistep !== undefined &&
        row.unsupported_answer !== undefined
      )
    default:
      return false
  }
}

export function median(samples: readonly (number | null | undefined)[]): number | null {
  const sorted = samples.filter((n): n is number => n != null).sort((a, b) => a - b)
  if (sorted.length === 0) return null
  const middle = Math.floor(sorted.length / 2)
  return sorted.length % 2 ? sorted[middle]! : (sorted[middle - 1]! + sorted[middle]!) / 2
}

export function tokens(
  { input_bounds, rounds }: Timing,
  field: 'input_tokens' | 'output_tokens',
): number | null {
  // Each input bound represents an attempted generation, even when it never finished.
  if (rounds.length === 0 || rounds.length !== input_bounds.length) return null
  let total = 0
  for (const round of rounds) {
    const count = round[field]
    if (count == null) return null
    total += count
  }
  return total
}

// Require enough observations for at least one sample in the upper tail.
// Use nearest rank for tails and retain the reader's midpoint median convention.
export function percentile(values: number[], p: 95 | 99) {
  if (values.length < (p === 95 ? 20 : 100)) return null
  const ordered = [...values].sort((a, b) => a - b)
  return ordered[Math.ceil((values.length * p) / 100) - 1]
}
