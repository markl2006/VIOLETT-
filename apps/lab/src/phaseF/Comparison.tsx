import { useState } from 'react'
import { Facts, pct, Select } from '../shared'
import { armName, modes } from './profile'
import {
  armRows, capability, control, delta, integrity, interval, outcome, unique, type Experiment, type Trial,
} from './model'
import '../research.css'
import './phaseF.css'

function protocolLimits(a: Experiment, b: Experiment) {
  const left = a.manifest
  const right = b.manifest
  const different = (...keys: (keyof Experiment['manifest'])[]) => keys.some((k) => left[k] !== right[k])
  const x = a.checks
  const y = b.checks
  const limits = []
  if (a.scope !== b.scope) limits.push('Injected controls and live pilots are separate.')
  if (different('mode')) limits.push('Practical and equal-budget protocols differ.')
  if (different('max_calls', 'max_output', 'total_limit', 'seconds', 'budget_policy'))
    limits.push('The inference budgets differ.')
  if (different('generator', 'scorer', 'environment', 'eligibility', 'regression', 'dataset'))
    limits.push('The benchmark, eligibility policy or task population differs.')
  if (different('instructions', 'prompt_version', 'context', 'temperature', 'top_p', 'thinking'))
    limits.push('The prompts or inference settings differ.')
  if (different('seed_rule') || a.repeats !== b.repeats || a.seed !== b.seed)
    limits.push('The seed or repetition schedules differ.')
  if (different('configuration') || left.arms.join() !== right.arms.join())
    limits.push('The selected experiment profiles differ.')
  if (x.model.digest !== y.model.digest || x.model.tag !== y.model.tag ||
      x.model.quantization !== y.model.quantization || x.model.template_sha256 !== y.model.template_sha256 ||
      x.model.parameters_sha256 !== y.model.parameters_sha256)
    limits.push('The model identities differ.')
  if (x.version !== y.version || x.gpu_before.name !== y.gpu_before.name ||
      x.gpu_before.driver !== y.gpu_before.driver)
    limits.push('The inference server, GPU or driver differs.')
  return limits
}

function byRevision(a: Trial[], b: Trial[]) {
  const identity = (r: Trial) => JSON.stringify([r.task, r.repeat, r.cluster, r.family, r.variant, r.difficulty])
  const index = new Map(a.map((r) => [identity(r), r]))
  if (!a.length || a.length !== b.length || index.size !== a.length) return
  let wins = 0
  let losses = 0
  for (const candidate of b) {
    const key = identity(candidate)
    const baseline = index.get(key)
    if (!baseline) return
    index.delete(key)
    if (baseline.success !== candidate.success) candidate.success ? wins++ : losses++
  }
  return { wins, losses, pairs: b.length, difference: (wins - losses) / b.length, uncertainty: '—' }
}

function withinArchive(report: Experiment, a: string, b: string) {
  const aa = [a,b].includes('A2') && [a,b].includes('A')
  const e = aa ? report.summary.aa : a === 'F' ? report.summary.contrasts[b]
    : b === 'F' ? report.summary.contrasts[a] : undefined
  if (!e?.valid || e.difference == null) return
  const reverse = aa ? b === 'A2' : a === 'F'
  return {
    pairs: e.pairs,
    wins: reverse ? e.losses : e.wins,
    losses: reverse ? e.wins : e.losses,
    difference: reverse ? -e.difference : e.difference,
    uncertainty: interval(reverse ? {
      ...e, low: e.high == null ? null : -e.high, high: e.low == null ? null : -e.low,
    } : e),
  }
}

type Props = { left?: Experiment; right?: Experiment; same: boolean; blockers: string[] }

export function PhaseFComparison({ left, right, same, blockers }: Props) {
  const choices = (r: Experiment) => unique(r.rows.map((row) => row.arm))
  const [a, setA] = useState(() => {
    if (!same || !left) return 'F'
    const available = choices(left)
    return available.includes('D') ? 'D' : available.find((id) => id !== 'F') ?? 'F'
  })
  const [b, setB] = useState('F')
  if (!left || !right) return (
    <div className="notice" role="alert">
      Changes withheld. Choose two completed Phase F pilots, or choose one twice to compare its
      configurations. Other suites use different protocols.
    </div>
  )
  const baseline = armRows(left, a).filter(capability)
  const candidate = armRows(right, b).filter(capability)
  const limits = [...blockers, ...protocolLimits(left, right)]
  if (same && a === b) limits.push('Choose different configurations within this archive.')
  if (!same && [...baseline, ...candidate].some((r) => r.missing || r.success == null))
    limits.push('Some selected outcomes or measurements are missing.')
  if (!baseline.length || !candidate.length) limits.push('No eligible capability trials.')
  const change = limits.length ? undefined : same
    ? withinArchive(left, a, b)
    : byRevision(baseline, candidate)
  if (!change && !limits.length) limits.push(same
    ? 'No valid prespecified estimate for this pair. Check the paired evidence in Results.'
    : 'The eligible task populations or repeat schedules differ.')

  function side(label: string, report: Experiment, arm: string, choose: (v: string) => void, rows: Trial[]) {
    const count = outcome(rows)
    const m = report.manifest
    return (
      <div className="f-evidence">
        <div className="bar">
          <h3>{label} · {modes[m.mode]}</h3>
          <Select label={label + ' configuration'} value={arm} onChange={choose}>
            {choices(report).map((id) => <option key={id} value={id}>{armName(id)}</option>)}
          </Select>
        </div>
        <Facts items={[
          ['Evidence', report.scope === 'live' ? 'Live pilot' : 'Injected control'],
          ['Revision', <code>{m.commit.slice(0,12)}</code>],
          ['Generator / scorer', m.generator + ' / ' + m.scorer],
          ['Model digest', <code>{report.checks.model.digest.slice(0,12)}</code>],
          ['Profile', <code>{m.configuration}</code>],
          ['Passes / known', count.passed + ' / ' + count.n + ' · ' + pct(count.rate)],
          ['Unknown outcomes', count.missing],
          ['Integrity', integrity(report.summary.integrity[arm])],
          ['A/A control', control(report)],
        ]} />
      </div>
    )
  }
  return (
    <section className="phase-f panel research-panel">
      <h2>{same ? 'Configurations within one pilot' : 'Phase F development pilots'}</h2>
      <div className="f-peers">
        {side('Baseline', left, a, setA, baseline)}
        {side('Candidate', right, b, setB, candidate)}
      </div>
      <small>Each side shows all eligible capability trials. Robustness checks remain separate.</small>
      {change ? (
        <>
          <div className="research-numbers">
            <div>Candidate minus baseline<b>{delta(change.difference)}</b></div>
            <div>Matched pairs<b>{change.pairs}</b></div>
            <div>Wins / ties / losses<b>{change.wins} / {change.pairs - change.wins - change.losses} / {change.losses}</b></div>
            <div>95% cluster interval<b>{change.uncertainty}</b></div>
          </div>
          <small>{same
            ? 'Prespecified paired difference on shared tasks. Intervals require enough independent clusters.'
            : 'Descriptive trial pairs only. Cross-run uncertainty is unavailable. Revision and run conditions can both affect outcomes.'}</small>
        </>
      ) : <div className="notice" role="alert">Changes withheld. {limits.join(' ')}</div>}
    </section>
  )
}
