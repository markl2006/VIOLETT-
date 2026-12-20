import { useState } from 'react'
import { Select, Facts, duration, fmt, pct } from '../shared'
import { armName, familyName, modes, presets, type Profile } from './profile'
import { control, delta, integrity, interval, traceEnabled, type Estimate, type Experiment } from './model'
import { Capability, Efficiency } from './Charts'
import { FailureInspector } from './Inspector'
import '../research.css'
import './phaseF.css'

function Contrast({ name, estimate: e }: { name: string; estimate: Estimate }) {
  return (
    <tr>
      <th>{name}</th>
      <td>{e.valid ? pct(e.left) : '—'}</td>
      <td>{e.valid ? pct(e.right) : '—'}</td>
      <td>
        {e.valid ? delta(e.difference) : e.excluded || e.pairs ? 'Withheld' : 'N/A'}
        {e.valid && e.difference != null && (
          <div aria-hidden="true" className="f-delta">
            <i style={{
              left: (50 + 50 * Math.min(e.difference, 0)) + '%',
              width: Math.abs(e.difference) * 50 + '%',
            }} />
          </div>
        )}
      </td>
      <td>{interval(e)}</td>
      <td>{e.pairs} / {e.pairs + e.excluded}<small>{e.tasks} tasks · {e.clusters} clusters</small></td>
      <td>{e.wins} / {e.ties} / {e.losses}</td>
      <td>{e.adjusted_p == null || !e.valid ? '—' : e.adjusted_p.toPrecision(3)}</td>
    </tr>
  )
}

function Paired({ report }: { report: Experiment }) {
  const s = report.summary
  const order = (key: keyof typeof s.order) => {
    const cell = s.order[key]
    return s.comparable ? delta(cell.difference) + ' · ' + cell.pairs + ' pairs' : '—'
  }
  return (
    <section className="panel research-panel">
      <h2>Paired outcomes</h2>
      <div className="research-table">
        <table aria-label="Phase F paired estimates">
          <thead>
            <tr><th>Left − right</th><th>Left</th><th>Right</th><th>Difference</th>
              <th>95% interval</th><th>Observed pairs</th><th>Win / tie / loss</th><th>Holm p</th></tr>
          </thead>
          <tbody>
            {Object.entries(s.contrasts).map(([arm, e]) => (
              <Contrast key={arm} name={'Full − ' + armName(arm)} estimate={e} />
            ))}
            <Contrast name="Bare − repeat · A/A" estimate={s.aa} />
            {s.matched.pairs > 0 && <Contrast name="Full − Verification · Matched usage" estimate={s.matched} />}
          </tbody>
        </table>
      </div>
      <small>
        Task-weighted differences in percentage points. Bars span −100 to +100, centred on zero.
        Intervals preserve scenario clusters. Repeats are averaged within task. Excluded pairs
        or incomplete telemetry block that comparison. Robustness stays separate.
        Matching within 10% token use selects a potentially biased subset.
      </small>
      <div className="bar">
        <strong>A/A control · {control(report)}</strong>
        <small>Required margin ±{pct(s.aa_margin)} · At least {s.aa_min_clusters} clusters</small>
      </div>
      {s.aa.pairs > 0 && (
        <small>Bare minus repeat · {s.aa.clusters} clusters · {s.aa.wins + s.aa.losses} of {s.aa.pairs} pairs disagree</small>
      )}
      {Object.keys(s.by_family).length > 0 && (
        <details>
          <summary>Full minus Verification · Capabilities and execution order</summary>
          <div className="research-table">
            <table aria-label="Full minus Verification by capability">
              <thead>
                <tr><th>Capability</th><th>Full</th><th>Verification</th><th>Difference</th>
                  <th>95% interval</th><th>Observed pairs</th><th>Win / tie / loss</th><th>Holm p</th></tr>
              </thead>
              <tbody>
                {Object.entries(s.by_family).map(([id, e]) => (
                  <Contrast key={id} name={familyName(id.replace(/^family_/, ''))} estimate={e} />
                ))}
              </tbody>
            </table>
          </div>
          <Facts items={[['Full ran first', order('full_first')], ['Full ran last', order('full_last')]]} />
          <small>Family and order breakdowns are exploratory. No family-level hypothesis tests.</small>
        </details>
      )}
    </section>
  )
}

function Provenance({ report }: { report: Experiment }) {
  const m = report.manifest
  const { model, version, gpu_before } = report.checks
  return (
    <details className="panel research-panel">
      <summary>Protocol and reproducibility</summary>
      <Facts items={[
        ['Evaluation', 'Development pilot · ' + modes[m.mode]],
        ['Source revision', <code>{m.commit}</code>],
        ['Profile', <code>{m.configuration}</code>],
        ['Schedule', report.repeats + ' repeat(s) · seed ' + report.seed + ' · ' + m.seed_rule],
        ['Generator / scorer', m.generator + ' / ' + m.scorer],
        ['Environment / regressions', m.environment + ' / ' + m.regression],
        ['Prompt / eligibility / budget', [m.prompt_version, m.eligibility, m.budget_policy].join(' / ')],
        ['Dataset', <code>{m.dataset}</code>],
        ['Instructions', <code>{m.instructions}</code>],
        ['Model', model.tag + ' · ' + model.quantization],
        ['Digest', <code>{model.digest}</code>],
        ['Context / temperature / top-p', [m.context, m.temperature, m.top_p].join(' / ')],
        ['Trial limits', m.max_calls + ' calls · ' + fmt(m.max_output) + ' output tokens · ' + m.seconds + ' s' +
          (m.total_limit ? ' · ' + fmt(m.total_limit) + ' combined tokens' : '')],
        ['Provider / GPU / driver', [version, gpu_before.name, gpu_before.driver].join(' / ')],
        ['Diagnostics', traceEnabled(report) ? 'Operation traces' : 'Summary only'],
      ]} />
    </details>
  )
}

const tabs = ['Capabilities', 'Paired estimates', 'Cost', 'Failure inspector'] as const
type Props = { report: Experiment; inspect?: (key: string) => void }
export function PhaseFResults({ report, inspect }: Props) {
  const [tab, choose] = useState<(typeof tabs)[number]>('Capabilities')
  const [candidate, setCandidate] = useState('D')
  const { summary: s, manifest: m, rows } = report
  const regression = m.configuration.startsWith('regression:')
  const full = rows.filter((r) => r.arm === 'F')
  const options = Object.keys(s.contrasts)
  const baseline = options.includes(candidate) ? candidate : options[0]
  const e = s.contrasts[baseline]
  const attempts = rows.flatMap((r) => r.calls)
  const label = presets[m.configuration.split(':')[0] as Profile['preset']]
  return (
    <div className="phase-f">
      <section className="panel research-panel">
        <div className="bar">
          <h2>{label} · {modes[m.mode]}</h2>
          <span className="chip review">{report.scope === 'live' ? 'Live Windows pilot' : 'Injected software control'}</span>
        </div>
        <small>
          Git {m.commit.slice(0, 12)} · {report.checks.model.tag} · {report.checks.model.digest.slice(0, 12)} ·
          {' '}{m.generator} / {m.scorer}
        </small>
        <div className="bar">
          <strong>PRIME Full · Matched tasks</strong>
          {options.length > 0 && (
            <Select label="Paired baseline" value={baseline} onChange={setCandidate}>
              {options.map((id) => <option value={id} key={id}>{armName(id)}</option>)}
            </Select>
          )}
        </div>
        {e?.valid ? (
          <>
            <div className="research-numbers">
              <div>PRIME Full<b>{pct(e.left)}</b></div>
              <div>{armName(baseline)}<b>{pct(e.right)}</b></div>
              <div>Full minus baseline<b>{delta(e.difference)}</b></div>
              <div>95% cluster interval<b>{interval(e)}</b></div>
            </div>
            <small>{e.pairs} pairs · {e.clusters} clusters · {e.wins} wins · {e.losses} losses · {e.ties} ties</small>
            {e.target_clusters != null && report.scope === 'live' && (
              <small>Exploratory study size for a five-point effect · {fmt(e.target_clusters)} clusters</small>
            )}
          </>
        ) : <p>{e?.pairs || e?.excluded ? 'Comparison withheld because matched evidence is incomplete.' :
          'No shared capability trials for this comparison.'}</p>}
        <div className="bar">
          <span className={'chip ' + (s.integrity.F ? 'good' : 'warn')}>Full integrity · {integrity(s.integrity.F)}</span>
          <span className="chip review">A/A · {control(report)}</span>
          <span className={'chip ' + (s.missing || s.unknown_outcomes ? 'warn' : 'good')}>
            {rows.length - s.missing} / {rows.length} complete · {s.unknown_outcomes} unknown outcomes
          </span>
        </div>
        <small>
          {regression
            ? 'Regression test · PRIME Full · ' + full.filter((r) => r.success === false).length +
              ' failures · ' + full.filter((r) => r.success == null).length + ' unknown / ' + full.length + ' trials, including safety.'
            : 'Regression test separate. Use Compare to check matching runs across revisions.'}
        </small>
        <small>
          {attempts.filter((c) => c.completed).length} / {attempts.length} calls completed ·
          {' '}{duration(rows.reduce((n, row) => n + row.elapsed_ns, 0))} across trials.
          Development evidence only. Validation and held-out runs remain separate. This pilot cannot establish improvement.
        </small>
      </section>
      <div className="tabs" role="group" aria-label="Phase F analysis">
        {tabs.map((name) => (
          <button key={name} aria-pressed={tab === name} onClick={() => choose(name)}>{name}</button>
        ))}
      </div>
      {tab === 'Capabilities' && <Capability report={report} />}
      {tab === 'Paired estimates' && <Paired report={report} />}
      {tab === 'Cost' && <Efficiency report={report} />}
      {tab === 'Failure inspector' && <FailureInspector report={report} inspect={inspect} />}
      <Provenance report={report} />
    </div>
  )
}
