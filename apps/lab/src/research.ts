import { pilot, type Pilot, type Remote } from './agent'

export const armNames = {
  A: 'Bare Qwen',
  A2: 'Bare repeat',
  B: 'Prompted Qwen',
  C: 'Tools + retrieval',
  D: 'Verification pass',
  E: 'VIOLETT Core',
  F: 'VIOLETT Full',
}
export type Arm = keyof typeof armNames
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
}
export type Attempt = {
  task: string
  cluster: string
  family: string
  arm: Arm
  repeat: number
  success: boolean
  failure: string | null
  elapsed_ns: number
  calls: { input_tokens: Reading; output_tokens: Reading }[]
  gpu_pct: Reading
  vram_mib: Reading
  metrics: Record<string, number | boolean>
  features: Record<string, number>
  operations: string[]
}
export type PilotReport = {
  suite: Pilot
  scope: 'live' | 'injected'
  complete: boolean
  seed: number
  repeats: number
  checks: {
    model: {
      tag: string
      digest: string
      quantization: string
      parameters_sha256?: string | null
      template_sha256?: string | null
    }
    gpu_before: { name: string; driver: string }
    version: string
  }
  manifest: {
    v: 1
    stage: string
    split: string
    claims: boolean
    mode: string
    context: number
    commit: string
    instructions: string
    dataset: string
    generator: string
    scorer: string
    temperature: number
    top_p: number
  }
  rows: Attempt[]
  summary: {
    baseline: 'C' | 'D'
    locked: boolean
    contrasts: Record<'A' | 'C' | 'D', Estimate>
    aa: Estimate
    aa_ok: boolean
    matched: { estimate: Estimate; planned: number; measured: number; coverage: Reading }
    integrity: Record<Arm, boolean>
    abstention: Record<Arm, { precision: Reading; recall: Reading }>
    power: { clusters: number; batches: number } | null
  }
}

// Native code validates the archive and schedule. Never fall back to an imported
// qualification or a previous selection when an identity check fails here.
export function researchReport(remote?: Remote): PilotReport | undefined {
  const r = remote?.report as PilotReport | undefined
  const settings = remote?.run.settings
  if (
    !r ||
    !settings ||
    !pilot(settings.suite) ||
    !r.complete ||
    r.suite !== settings.suite ||
    remote?.run.status !== 'succeeded' ||
    (r.scope !== 'live' && r.scope !== 'injected') ||
    r.checks?.model?.tag !== settings.model ||
    r.seed !== settings.seed ||
    r.repeats !== settings.repeats ||
    r.manifest?.v !== 1 ||
    r.manifest.context !== settings.context ||
    r.manifest.commit !== remote.run.commit ||
    r.manifest.claims !== false ||
    r.manifest.stage !== 'pilot' ||
    r.manifest.split !== 'development' ||
    r.manifest.mode !== (r.suite === 'assistant_pilot' ? 'practical' : 'equal_budget') ||
    r.rows?.length !== 902 ||
    !r.summary?.contrasts?.[r.summary.baseline]
  )
    return
  return r
}

export function costs(rows: Attempt[]) {
  const calls = rows.flatMap((r) => r.calls)
  const tokens = (key: 'input_tokens' | 'output_tokens') =>
    !calls.length || rows.some((r) => !r.calls.length) || calls.some((c) => c[key] == null)
      ? null
      : calls.reduce((n, c) => n + c[key]!, 0)
  const gpu = rows.flatMap((r) => (r.gpu_pct == null ? [] : [r.gpu_pct]))
  const vram = rows.flatMap((r) => (r.vram_mib == null ? [] : [r.vram_mib]))
  return {
    success: rows.length ? rows.filter((r) => r.success).length / rows.length : null,
    calls: calls.length,
    input: tokens('input_tokens'),
    output: tokens('output_tokens'),
    latency: rows.length ? rows.reduce((n, r) => n + r.elapsed_ns, 0) / rows.length : null,
    gpu: gpu.length ? gpu.reduce((a, b) => a + b) / gpu.length : null,
    vram: vram.length ? Math.max(...vram) : null,
  }
}
