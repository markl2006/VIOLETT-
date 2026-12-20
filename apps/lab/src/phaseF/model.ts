import type { Remote } from '../agent'
import type { PilotReport } from '../research'
import { fmt } from '../shared'
import { modes, type Profile } from './profile'

type Reading = number | null
export type Estimate = {
  tasks: number
  pairs: number
  clusters: number
  left: Reading
  right: Reading
  difference: Reading
  low: Reading
  high: Reading
  adjusted_p: Reading
  target_clusters: Reading
  wins: number
  losses: number
  ties: number
  excluded: number
  valid: boolean
}

type Attempt = {
  input_tokens: Reading
  output_tokens: Reading
  duration_ns: Reading
  eval_ns: Reading
  prompt_eval_ns: Reading
  load_ns: Reading
  elapsed_ns: number
  output_bytes: number
  output_cap: number
  input_bound: number
  completed: boolean
  error: string | null
}

export type Trial = {
  task: string
  cluster: string
  arm: string
  repeat: number
  family: string
  variant: string
  difficulty: Profile['level']
  parameters: Record<string, number>
  success: boolean | null
  failure: string | null
  integrity: boolean
  missing: boolean
  elapsed_ns: number
  gpu_pct: Reading
  vram_mib: Reading
  strategy: string
  modules: string[]
  metrics: Record<string, number | boolean>
  operations: { op: string; ok: boolean; error: string | null }[]
  calls: Attempt[]
}

export type Experiment = Pick<PilotReport, 'checks' | 'scope' | 'repeats' | 'seed' | 'complete'> & {
  suite: 'phase_f'
  manifest: {
    v: 2
    stage: 'pilot'
    split: 'development'
    claims: false
    context: number
    commit: string
    generator: string
    scorer: string
    prompt_version: string
    eligibility: string
    instructions: string
    environment: string
    regression: string
    thinking: boolean
    temperature: number
    top_p: number
    seed_rule: string
    budget_policy: string
    dataset: string
    mode: Profile['mode']
    configuration: string
    arms: string[]
    max_calls: number
    max_output: number
    seconds: number
    total_limit: Reading
  }
  rows: Trial[]
  summary: {
    contrasts: Record<string, Estimate>
    aa: Estimate
    aa_ok: boolean
    aa_margin: number
    aa_min_clusters: number
    integrity: Record<string, boolean | null>
    by_family: Record<string, Estimate>
    by_arm: Record<string, {
      successes_per_second: Reading
      successes_per_1k_tokens: Reading
      measured: number
      outcomes: number
    }>
    order: Record<'full_first' | 'full_last', { pairs: number; difference: Reading }>
    matched: Estimate
    missing: number
    unknown_outcomes: number
    comparable: boolean
  }
}

// Rust checks the complete artifact on ingest and reopen. Bind this view to its
// run again before rendering, including the selected profile and diagnostic pin.
export function phaseFReport(remote?: Remote): Experiment | undefined {
  const r = remote?.report as Experiment | undefined
  const s = remote?.run.settings
  const m = r?.manifest
  if (!r || !remote || s?.suite !== 'phase_f' || r.suite !== s.suite || !r.complete ||
      remote.run.status !== 'succeeded' || !['live', 'injected'].includes(r.scope) ||
      r.checks?.model?.tag !== s.model || r.checks.model.digest !== remote.events[0]?.data.digest ||
      r.seed !== s.seed || r.repeats !== s.repeats || !m || m.v !== 2 ||
      m.stage !== 'pilot' || m.split !== 'development' || m.claims !== false ||
      m.commit !== remote.run.commit || m.context !== s.context || m.configuration !== s.configuration ||
      m.mode !== s.configuration.split(':')[4] || !Object.hasOwn(modes, m.mode) ||
      !Array.isArray(r.rows) || !r.rows.length || !m.arms?.includes('F') ||
      !r.summary?.contrasts || !r.summary.aa || !r.summary.integrity) return
  return r
}

export const delta = (fraction: Reading) =>
  fraction == null ? '—' : fraction === 0 ? '0 pp' : (fraction > 0 ? '+' : '') + fmt(fraction * 100) + ' pp'
export const interval = (e: Estimate) =>
  !e.valid || e.low == null || e.high == null ? '—' : delta(e.low) + ' to ' + delta(e.high)
export const pretty = (s: string) => s.charAt(0).toUpperCase() + s.slice(1).replaceAll('_', ' ')
export const traceEnabled = (r: Experiment) => r.manifest.configuration.endsWith(':trace')
export function tokens(r: Trial) {
  if (!r.calls.length || r.calls.some((c) => c.input_tokens == null || c.output_tokens == null)) return null
  return r.calls.reduce((n, c) => n + c.input_tokens! + c.output_tokens!, 0)
}
export function outcome(rows: Trial[]) {
  const known = rows.filter((r) => r.success != null)
  const passed = known.filter((r) => r.success === true).length
  return {
    rate: known.length ? passed / known.length : null,
    n: known.length,
    passed,
    missing: rows.length - known.length,
  }
}
export const capability = (r: Trial) => r.family !== 'robustness'
export const unique = (values: string[]) => [...new Set(values)].sort()
export const trialId = (r: Trial) => [r.arm, r.task, r.repeat].join('/')
export const armRows = (r: Experiment, arm: string) => r.rows.filter((trial) => trial.arm === arm)
export const integrity = (ok: boolean | null) => ok == null ? 'Untested' : ok ? 'Passed' : 'Blocked'
export function control(r: Experiment) {
  const s = r.summary
  if (!s.aa.pairs && !s.aa.excluded) return 'No A/A pairs'
  if (!s.aa.valid) return 'Incomplete evidence'
  if (s.aa.clusters < s.aa_min_clusters) return 'Too few clusters'
  if (s.aa.low == null || s.aa.low === s.aa.high) return 'Insufficient variation'
  return s.aa_ok ? 'Within margin' : 'Equivalence unresolved'
}
