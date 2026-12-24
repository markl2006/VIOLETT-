import { Download } from 'lucide-react'
import { useEffect, useState } from 'react'
import {
  adapterContext, adapterFamilies, adapterFixtureSets, validFamilyApprovals, type FixtureSet, type Observation, type Remote, type Settings,
} from './agent'
import { library } from './library'
import { date, fmt } from './shared'
import { number, object, text } from './Trace'

const legacySets: FixtureSet[] = ['heldout_ext', 'heldout', 'baseline', 'train', 'train_v2', 'train_v3', 'train_v4', 'train_v5']
export const phase1Sets: FixtureSet[] = [...legacySets, 'train_v6']
export const phase1Count = phase1Sets.reduce((total, name) => total + adapterFixtureSets[name].count, 0)

const molSets = ['phase_1_adapter_mol_oracle', 'phase_1_adapter_mol_router'] as const
type SetName = FixtureSet | typeof molSets[number]
const heldoutCount = adapterFixtureSets.heldout.count + adapterFixtureSets.heldout_ext.count
const allSets = {
  ...adapterFixtureSets,
  phase_1_adapter_mol_oracle: { label: 'MoL · Oracle', count: heldoutCount },
  phase_1_adapter_mol_router: { label: 'MoL · Router', count: heldoutCount },
}

export function Phase1Progress({ events, settings }: { events: Observation[]; settings: Settings }) {
  const totals = {
    baseline: phase1Count,
    candidate: phase1Count + (settings.family_approvals ? molSets.length * heldoutCount : 0),
  }
  const counts = { baseline: 0, candidate: 0 }
  for (const { kind, data } of events) {
    if (kind === 'task_completed' && (data.arm === 'baseline' || data.arm === 'candidate')) counts[data.arm]++
  }
  return (
    <div className="adapter-progress" role="status">
      {(['baseline', 'candidate'] as const).map((arm) => (
        <label key={arm}>
          {arm === 'baseline' ? 'Baseline' : 'Candidate'} {counts[arm]}/{totals[arm]}
          <progress value={counts[arm]} max={totals[arm]} />
        </label>
      ))}
    </div>
  )
}

function rate(value: unknown) {
  const n = number(value)
  return n == null ? '—' : (n * 100).toFixed(1) + '%'
}
function delta(value: unknown) {
  const n = number(value)
  return n == null ? '—' : (n > 0 ? '+' : '') + n.toFixed(3)
}
function gateStats(result: Record<string, unknown>) {
  return `Δ ${delta(result.delta)} · p = ${number(result.p_value)?.toFixed(4) ?? '—'}`
}

export function modelErrorScore(reason: unknown) {
  const kind = text(reason).match(/^model_error:([a-zA-Z0-9_.-]{1,128})$/)?.[1]
  return kind ? <span className="bad">0 · Model error · {kind.replaceAll('_', ' ')}</span> : null
}

function SuiteTable({ name, suite }: { name: SetName; suite: Record<string, unknown> }) {
  const { label } = allSets[name]
  const router = name === 'phase_1_adapter_mol_router'
  const mol = router || name === 'phase_1_adapter_mol_oracle'
  const primary = name === 'heldout_ext'
  const result = object(suite.result)
  const traces = Array.isArray(suite.traces) ? suite.traces.map(object) : []
  return (
    <details>
      <summary>
        <span className={'chip ' + (primary ? 'review' : 'muted')}>{primary ? 'PRIMARY' : 'DIAGNOSTIC'}</span>
        <strong>{label} · {traces.length}</strong>
        <span>{rate(result.score_baseline)} → {rate(result.score_candidate)}</span>
        <small>{gateStats(result)}</small>
        {router && <small>Routing accuracy · {rate(result.routing_accuracy)}</small>}
      </summary>
      {mol && <div className="env-grid" aria-label={label + ' family deltas'}>
        {adapterFamilies.map((family) => (
          <span key={family}>{family}<b>Δ {delta(object(result.family_deltas)[family])}</b></span>
        ))}
      </div>}
      <div className="adapter-table">
        <table aria-label={label}>
          <thead>
            <tr>
              <th>Fixture</th><th>Family</th>
              {mol && <><th>Routed to</th><th>Route correct</th><th>Model</th></>}
              <th>Baseline</th><th>Candidate</th><th>Baseline ms</th><th>Candidate ms</th>
            </tr>
          </thead>
          <tbody>
            {traces.map((row) => (
              <tr key={text(row.id)}>
                <th scope="row">{text(row.id)}</th>
                <td>{text(row.family)}</td>
                {mol && <>
                  <td>{text(row.routing_predicted)}</td>
                  <td>{row.routing_correct === true ? 'Yes' : row.routing_correct === false ? 'No' : '—'}</td>
                  <td>{text(row.candidate_model)}</td>
                </>}
                <td>{modelErrorScore(row.baseline_error) ?? number(row.baseline_score)}</td>
                <td>{modelErrorScore(row.candidate_error) ?? number(row.candidate_score)}</td>
                <td>{fmt(number(row.baseline_latency_ms))}</td>
                <td>{fmt(number(row.candidate_latency_ms))}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  )
}

export function Phase1Results({ remote, exportReport }: { remote: Remote; exportReport: () => void }) {
  const { report, run } = remote
  const primary = object(report?.primary)
  const suites = object(report?.suites)
  const families = object(report?.family_summary)
  const main = object(object(suites.heldout_ext).result)
  // Pre-v8 archives have 460 calls. A missing child alone cannot identify a legacy run.
  const total = remote.events.find((e) => e.kind === 'task_started')?.data.total
  const mol = !!run.settings.family_approvals
  const sets: SetName[] = mol ? [...phase1Sets, ...molSets] : total === 460 ? legacySets : phase1Sets
  // Tauri validates each nested report and its evidence on load. Bind this display to the same receipt.
  if (run.status !== 'succeeded' || run.settings.suite !== 'phase_1_adapter_full' ||
      report?.suite !== run.settings.suite || report.complete !== true ||
      report.baseline_model !== run.settings.model || report.candidate_model !== run.settings.candidate_model ||
      !validFamilyApprovals(run.settings.family_approvals) ||
      (mol && total !== 2 * phase1Count + molSets.length * heldoutCount) ||
      primary.suite !== 'heldout_ext' || typeof primary.passed !== 'boolean' ||
      primary.passed !== report.passed || primary.passed !== main.passed ||
      Object.keys(suites).length !== sets.length || sets.some((key) => {
        const traces = object(suites[key]).traces
        return !Array.isArray(traces) || traces.length !== allSets[key].count
      })) {
    return <div className="notice" role="alert">This report does not match the completed Phase 1 run. Scores withheld.</div>
  }
  return (
    <section className="adapter-results" aria-label="Phase 1 results">
      <div className="panel result-info">
        <div className="bar">
          <h2>
            <span className="chip review">PRIMARY GATE</span>
            Extended held-out · {number(primary.n)}
            <span className={primary.passed ? 'good' : 'warn'}>{primary.passed ? 'Passed' : 'Did not pass'}</span>
          </h2>
          <button type="button" className="secondary" onClick={exportReport}>
            <Download size={15} /> Export
          </button>
        </div>
        <div className="env-grid">
          <span>Baseline · {run.settings.model}<b>{rate(main.score_baseline)}</b></span>
          <span>Candidate · {run.settings.candidate_model}<b>{rate(main.score_candidate)}</b></span>
          <span>{date(run.utc)}<b>{gateStats(primary)}</b></span>
        </div>
      </div>
      <div className="panel result-info">
        <h2>Fixture sets</h2>
        {mol && <p>MoL compares the approved family adapters on the same 40 held-out tasks.
          The oracle uses each task’s family. The router uses the base model when similarity is below 0.30.
          {run.settings.context === adapterContext && ' With scikit-learn installed, the router also requires a family probability of at least 0.45.'}</p>}
        {sets.map((name) => <SuiteTable key={name} name={name} suite={object(suites[name])} />)}
      </div>
      <div className="panel result-info">
        <h2>Family summary · {mol ? 'Single adapter' : 'All sets'}</h2>
        <div className="adapter-table">
          <table aria-label="Family summary">
            <thead><tr><th>Family</th><th>Baseline</th><th>Candidate</th><th>Wins</th><th>Losses</th><th>Ties</th></tr></thead>
            <tbody>
              {Object.entries(families).map(([family, value]) => {
                const row = object(value)
                return (
                  <tr key={family}>
                    <th scope="row">{family}</th>
                    <td>{rate(row.baseline_rate)}</td>
                    <td>{rate(row.candidate_rate)}</td>
                    <td>{number(row.wins)}</td>
                    <td>{number(row.losses)}</td>
                    <td>{number(row.ties)}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
      </div>
    </section>
  )
}

// Reopen the verified archive even if the job completed while Tests was closed.
export function InlinePhase1({ id, runId }: { id: string; runId: string }) {
  const [remote, setRemote] = useState<Remote>()
  const [error, setError] = useState('')
  useEffect(() => {
    let active = true
    library.load(id).then((saved) => {
      if (!active) return
      if (saved.id === id && saved.remote?.run.id === runId) setRemote(saved.remote)
      else setError('The saved report does not match this run.')
    }).catch(() => {
      if (active) setError('Could not reopen the saved Phase 1 report.')
    })
    return () => { active = false }
  }, [id, runId])
  const save = async () => {
    setError('')
    try {
      await library.export(id)
    } catch {
      setError('Could not export the Phase 1 report.')
    }
  }
  return (
    <>
      {error && <div className="notice" role="alert">{error}</div>}
      {remote ? <Phase1Results remote={remote} exportReport={save} /> : !error && <p role="status">Opening Phase 1 results…</p>}
    </>
  )
}
