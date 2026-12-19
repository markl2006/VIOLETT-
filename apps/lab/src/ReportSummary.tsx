import { useEffect, useState } from 'react'
import { ArrowUpRight } from 'lucide-react'
import { standardized } from './agent'
import { compare } from './comparison'
import { archived, arms, changes, metricName, metrics, modes, paired, summarize } from './landscape/analysis'
import { library, type Entry, type Selection } from './library'
import { median, outcome, type Report } from './report'
import { duration, fmt } from './shared'
import { number, object, text } from './Trace'
import './test-report.css'

export const stages = [
  { suite: 'compatibility', key: 'compatibility', label: 'Windows compatibility' },
  { suite: 'diagnostic', key: 'diagnostic', label: 'Qwen diagnostic' },
  { suite: 'qualification', key: 'baseline', label: 'Baseline qualification' },
  { suite: 'qualification', key: 'heldout', label: 'Held-out qualification' },
  { suite: 'ifeval', key: 'ifeval', label: 'IFEval smoke' },
  { suite: 'mmlu_pro', key: 'mmlu_pro', label: 'MMLU-Pro smoke' },
] as const

type Measurement = {
  arm: string
  passes: string
  failed: number
  latency: number | null
  decode: number | null
  gpu: number | null
  vram: number | null
}
type Summary = {
  detail: string
  simulations?: string
  measurements?: Measurement[]
  provenance?: string
  comparison?: string
  priorId?: string
}
const ratio = (hits: number, count: number) => count ? hits + ' / ' + count : '—'

function offlineScores(value: unknown) {
  const simulations = object(value)
  const methods: string[] = []
  const scores = [
    ['cognitive', 'Cognitive Full'],
    ['reasoning_candidate', 'Reasoning candidate'],
    ['longitudinal', 'Longitudinal objective'],
  ].map(([key, label]) => {
    const row = object(simulations[key])
    const hits = number(row.passed)
    const tasks = number(row.tasks)
    const revision = text(row.revision)
    if (row.error === 'failed') return label + ' failed · score unavailable'
    if (row.error || !revision || (key === 'longitudinal' ? revision !== 'synthetic-v1' : !/^[0-9a-f]{64}$/.test(revision)) ||
        hits === null || tasks === null ||
        !Number.isSafeInteger(hits) || !Number.isSafeInteger(tasks) || tasks <= 0 || hits < 0 || hits > tasks)
      return label + ' unavailable'
    methods.push(label + (key === 'longitudinal' ? '' : ' · seed 313') + ' · ' + revision)
    return label + ' ' + ratio(hits, tasks)
  })
  return { simulations: scores.join(' · '), provenance: methods.join(' · ') }
}

function qualification(report: Report): Measurement[] {
  return modes.map((arm) => {
    const rows = report.rows.filter((row) => row.arm === arm)
    const outcomes = rows.map(outcome)
    const passed = outcomes.filter((o) => o === 'pass').length
    const graded = outcomes.filter((o) => ['pass', 'miss', 'unsupported'].includes(o)).length
    const good = rows.filter((r) => r.status === 'succeeded')
    const gpu = rows.flatMap((r) => [r.before.gpu, r.after.gpu])
    return {
      arm: arms[arm],
      passes: ratio(passed, graded),
      failed: rows.length - good.length,
      latency: median(good.map((r) => r.elapsed_ns)),
      decode: median(good.map((r) => r.decode_tokens_per_second)),
      gpu: median(gpu.map((g) => g.utilization_pct)),
      vram: gpu.length ? Math.max(...gpu.map((g) => g.total_mib - g.free_mib)) : null,
    }
  })
}

function verdicts(warnings: string[], results: { verdict: string }[]) {
  if (warnings.length) return 'Inconclusive · ' + warnings.join(' ')
  return ['regressed', 'improved', 'unchanged', 'inconclusive']
    .map((v) => results.filter((row) => row.verdict === v).length + ' ' + v)
    .join(' · ')
}

export function summarizeRun(selection: Selection, prior?: Selection): Summary {
  const { remote, report } = selection
  if (!remote) return { detail: 'No verified run.' }
  const { run, report: raw } = remote
  const suite = run.settings.suite
  const failure = run.error || text(raw?.error)
  if (suite === 'compatibility') {
    return {
      ...offlineScores(raw?.simulations),
      detail: raw ? [
        text(raw.outcome), fmt(number(raw.tests)) + ' tests', fmt(number(raw.skipped)) + ' skipped',
        fmt(number(raw.failures)) + ' failures', fmt(number(raw.errors)) + ' errors', failure,
      ].filter(Boolean).join(' · ') : failure || 'No compatibility result.',
    }
  }
  if (!raw) return { detail: failure || 'No final result. Open the timeline for partial evidence.' }
  if (suite === 'diagnostic') {
    const checks = object(raw.checks)
    const gpu = object(checks.gpu_before)
    const tools = object(raw.tool_diagnostics)
    return { detail: [
      raw.ok === true ? 'Passed' : 'Unqualified', failure, text(gpu.name),
      gpu.driver && 'Driver ' + text(gpu.driver), checks.version && 'Ollama ' + text(checks.version),
      Array.isArray(tools.steps) && tools.steps.length + ' tool steps', text(tools.failure_category),
    ].filter(Boolean).join(' · ') }
  }
  if (run.status !== 'succeeded') return { detail: failure || run.status }
  if (standardized(suite)) {
    const r = archived(remote, suite)
    if (!r) return { detail: 'No validated live smoke result.' }
    const metric = metrics(suite)[0]
    const pair = paired(r.rows, metric)
    const before = archived(prior?.remote, suite)
    const delta = before && changes(before, r, metric)
    const adapter = r.manifest.adapter
    return {
      detail: metricName[metric] + (pair.delta === null ? ' · No jointly graded pairs'
        : ' · Full − Bare ' + fmt(pair.delta) + ' pp across ' + pair.n + ' jointly graded pairs'),
      measurements: modes.map((arm) => {
        const a = summarize(r.rows.filter((row) => row.arm === arm), metric, remote.events)
        return {
          arm: arms[arm], passes: ratio(a.hits, a.n), failed: a.rows.length - a.success,
          latency: a.p50, decode: a.decodeRate, gpu: median(a.utilization), vram: a.vram,
        }
      }),
      provenance: [adapter.version, adapter.split, adapter.revision,
        'Context ' + fmt(r.manifest.context), 'Seed ' + r.seed, 'Repeats ' + r.repeats,
        'Prompts ' + adapter.prompt_sha256, 'Scorer ' + adapter.scorer_sha256].join(' · '),
      comparison: delta && verdicts(delta.warnings, delta.rows),
      priorId: before && prior?.id,
    }
  }
  if (!report || report.scope !== 'live') return { detail: 'No validated live qualification.' }
  const old = prior?.report
  const delta = old && prior?.remote && old.scope === 'live' ? compare(old, report) : null
  const outcomes = report.rows.map(outcome)
  const scores = report.summary.full.scores
  const full = (['recall', 'tool_selection', 'multistep'] as const)
    .map((key) => key.replace('_', ' ') + ' ' + ratio(scores[key].true, scores[key].scored))
  return {
    detail: [
      report.rows.length + ' turns across seven configurations',
      outcomes.filter((v) => v === 'failed').length + ' runtime failures',
      outcomes.filter((v) => v === 'miss' || v === 'unsupported').length + ' evaluation misses',
      'Full · ' + full.join(' · '),
    ].join(' · '),
    measurements: qualification(report),
    provenance: ['Prompts ' + report.prompts_sha256, 'Context ' + fmt(report.checks.model?.context),
      'Seed ' + report.seed, 'Repeats ' + report.repeats].join(' · '),
    comparison: delta ? verdicts(delta.warnings, delta.tasks) : undefined,
    priorId: delta ? prior?.id : undefined,
  }
}

// Only compare earlier native experiments. Load at most two archives per stage
// and discard the traces after projecting the measurements and verdicts.
async function readSummary(entries: Entry[], item: Entry): Promise<Summary> {
  const current = await library.load(item.id)
  const prior = item.digest && item.status === 'completed' && entries.slice(entries.indexOf(item) + 1)
    .find((e) => e.remoteId && e.scope === 'live' && e.suite === item.suite && e.status === 'completed' &&
      e.digest === item.digest && e.model === item.model && e.repeats === item.repeats)
  const before = prior ? await library.load(prior.id).catch(() => undefined) : undefined
  const result = summarizeRun(current, before)
  if (prior && !before) result.comparison = 'Earlier evidence unavailable.'
  return result
}

function Measurements({ data }: { data: Measurement[] }) {
  return (
    <div className="report-table">
      <table>
        <thead>
          <tr>
            <th>Configuration</th><th>Pass / graded</th><th>Runtime failures</th><th>Latency p50</th>
            <th>Decode tok/s</th><th>GPU p50</th><th>Peak MiB</th>
          </tr>
        </thead>
        <tbody>
          {data.map((m) => (
            <tr key={m.arm}>
              <th>{m.arm}</th><td>{m.passes}</td><td>{m.failed}</td><td>{duration(m.latency)}</td>
              <td>{fmt(m.decode)}</td><td>{m.gpu == null ? '—' : fmt(m.gpu) + '%'}</td><td>{fmt(m.vram)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

export function ReportSummary({ group, entries, open }: {
  group: string
  entries: Entry[]
  open: (id: string) => void
}) {
  const [results, setResults] = useState<Record<string, Summary>>({})
  const members = entries.filter((e) => e.batch === group)
  const model = members.find((e) => e.digest && e.model)
  useEffect(() => {
    let stale = false
    async function load() {
      const summary: Record<string, Summary> = {}
      for (const member of entries.filter((e) => e.batch === group)) {
        if (stale) return
        try {
          summary[member.id] = await readSummary(entries, member)
        } catch {
          summary[member.id] = { detail: 'Cannot read this archive. No scores available.' }
        }
      }
      if (!stale) setResults(summary)
    }
    void load()
    return () => { stale = true }
  }, [entries, group])

  if (!members.length) return <p>Check History for the individual archived runs.</p>
  return (
    <div className="report-summary">
      <details>
        <summary>Test provenance · {members.length} / {stages.length} stages saved</summary>
        <code>Windows revision · {members[0].commit}</code>
        {model && <code>{model.model} · {model.digest}</code>}
      </details>
      {stages.map(({ key, label }) => {
        const entry = members.find((e) => e.suite === key)
        if (!entry) return <small key={key}>{label} · No saved result</small>
        const r = results[entry.id]
        return (
          <section key={key}>
            <div className="bar">
              <h3>{label}</h3>
              <button className="link" onClick={() => open(entry.id)}>Open run <ArrowUpRight size={14} /></button>
            </div>
            <p>
              <strong className={['completed', 'succeeded'].includes(entry.status ?? '') ? 'good' : 'bad'}>
                {entry.status}
              </strong> · {r?.detail ?? 'Reading local evidence…'}
            </p>
            {r?.simulations && <p>Offline simulations · {r.simulations}</p>}
            {r?.measurements && (
              <>
                <Measurements data={r.measurements} />
                <small>
                  {r.priorId && (
                    <button className="link" onClick={() => open(r.priorId!)}>
                      Prior run {r.priorId.slice(0, 8)}
                    </button>
                  )} {r.comparison ?? 'No matching earlier run for regression checks.'}
                </small>
              </>
            )}
            {r?.provenance && <details><summary>Method</summary><code>{r.provenance}</code></details>}
          </section>
        )
      })}
      <small>
        Qualification uses different tool and memory access by configuration. Its decode speed is the median
        per successful turn. Phase D compares closed-book smoke samples and divides generated tokens by decode
        time. GPU and VRAM are device-wide snapshots. Dashes mark missing data or no eligible grades.
      </small>
    </div>
  )
}
