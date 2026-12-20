import { useState } from 'react'
import { duration, fmt, pct, Select } from '../shared'
import { armName, familyName, levels } from './profile'
import { armRows, capability, outcome, pretty, tokens, traceEnabled, unique, type Experiment, type Trial } from './model'

function Rate({ label, rows }: { label: string; rows: Trial[] }) {
  const { rate, n, passed, missing } = outcome(rows)
  return (
    <div className="f-rate">
      <span>{label}</span>
      <span className="f-track" aria-hidden="true">
        {rate != null && <i style={{ width: rate * 100 + '%' }} />}
      </span>
      <small>{passed} / {n}{missing > 0 && ' · ' + missing + ' unknown'}</small>
      <strong>{pct(rate)}</strong>
    </div>
  )
}

function Rates({ title, rows, label }: { title: string; rows: Trial[]; label: (row: Trial) => string }) {
  return (
    <section className="f-bars" aria-label={title}>
      <h3>{title}</h3>
      {unique(rows.map(label)).map((key) => (
        <Rate key={key} label={key} rows={rows.filter((r) => label(r) === key)} />
      ))}
      {!rows.length && <small>No eligible trials in this selection.</small>}
    </section>
  )
}

function Frequencies({ title, values, total }: { title: string; values: string[]; total: number }) {
  const counts = new Map<string, number>()
  for (const v of values) counts.set(v, (counts.get(v) ?? 0) + 1)
  return (
    <section className="f-bars" aria-label={title}>
      <h3>{title}</h3>
      {[...counts].sort((a, b) => b[1] - a[1]).map(([key, n]) => (
        <div className="f-rate" key={key}>
          <span>{pretty(key)}</span>
          <span className="f-track" aria-hidden="true"><i style={{ width: (n / total) * 100 + '%' }} /></span>
          <small>{n} / {total}</small>
          <strong>{pct(n / total)}</strong>
        </div>
      ))}
      {!counts.size && <small>No recorded events in this selection.</small>}
    </section>
  )
}

function measuredRatio(n: number, total: number) {
  return fmt(n) + ' / ' + fmt(total) + (total ? ' · ' + pct(n / total) : '')
}

// Pool only corresponding numerator and denominator readings. Missing counters
// are not zero. A supplied history can have graded answers and no store access.
function memoryMeasures(rows: Trial[]) {
  const samples = rows.map((r) => r.metrics)
  const coverage = (n: number) => <small>{n} / {rows.length} trials measured</small>
  function pooled(top: string, bottom: string, percentage = true) {
    let hits = 0, total = 0, measured = 0
    for (const m of samples) {
      const n = m[top]
      const d = m[bottom]
      if (typeof n !== 'number' || typeof d !== 'number') continue
      hits += n
      total += d
      measured++
    }
    const value = percentage ? measuredRatio(hits, total) : fmt(hits) + ' / ' + fmt(total)
    return <>{measured ? value : '—'}{coverage(measured)}</>
  }
  const opens = samples.flatMap((m) => typeof m.persistence_reopens === 'number' ? [m.persistence_reopens] : [])
  const grounded = samples.filter((m) => typeof m.grounded === 'boolean')
  const completed = outcome(rows)
  return [
    pooled('approved', 'candidates', false),
    <>{opens.length ? fmt(opens.reduce((n, x) => n + x, 0)) : '—'}{coverage(opens.length)}</>,
    pooled('retrieval_hits', 'selected'),
    pooled('retrieval_hits', 'relevant'),
    <>{measuredRatio(grounded.filter((m) => m.grounded).length, grounded.length)}{coverage(grounded.length)}</>,
    <>{measuredRatio(completed.passed, completed.n)}<small>{completed.missing} unknown outcomes</small></>,
  ]
}

function MemoryPerformance({ rows }: { rows: Trial[] }) {
  const labels = [
    'Formation · Approved / candidates',
    'Persistence · Store reopens',
    'Precision · Hits / selected',
    'Recall · Hits / relevant',
    'Grounding · Grounded / graded',
    'Completion · Passed / known',
  ]
  const groups = ['memory', 'longitudinal'].flatMap((family) => {
    const trials = rows.filter((r) => r.family === family)
    return trials.length ? [{ family, values: memoryMeasures(trials) }] : []
  })
  if (!groups.length) return null
  return (
    <section className="f-bars">
      <h3>Memory formation, retrieval and completion</h3>
      <div className="research-table">
        <table aria-label="Memory and longitudinal evidence">
          <thead>
            <tr><th>Measure</th>{groups.map(({ family }) => <th key={family}>{familyName(family)}</th>)}</tr>
          </thead>
          <tbody>
            {labels.map((label, i) => (
              <tr key={label}>
                <th scope="row">{label}</th>
                {groups.map(({ family, values }) => <td key={family}>{values[i]}</td>)}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <small>
        Retrieval rates pool recorded counts across trials. Store reopens count persistence checks.
        Completion includes supplied-history tasks and cannot establish persistent recall on its own.
      </small>
    </section>
  )
}

export function Capability({ report }: { report: Experiment }) {
  const [arm, setArm] = useState('F')
  const all = armRows(report, arm)
  const rows = all.filter(capability)
  const safety = all.filter((r) => !capability(r))
  const longitudinal = rows.filter((r) => r.family === 'longitudinal')
  const failures = all.filter((r) => r.success === false || !r.integrity)
  const unknown = all.filter((r) => r.success == null)
  return (
    <section className="panel research-panel">
      <div className="bar">
        <h2>Completion by workload</h2>
        <Select label="Chart configuration" value={arm} onChange={setArm}>
          {unique(report.rows.map((r) => r.arm)).map((key) => (
            <option key={key} value={key}>{armName(key)}</option>
          ))}
        </Select>
      </div>
      <small>
        Passes / known outcomes · Unknown outcomes shown separately. Each chart uses the selected
        configuration’s eligible tasks. Use paired estimates to compare configurations.
      </small>
      <Rates title="Capability" rows={rows} label={(r) => familyName(r.family)} />
      <Rates title="Difficulty" rows={rows} label={(r) => levels[r.difficulty]} />
      <MemoryPerformance rows={rows} />
      <Rates title="Longitudinal scenarios" rows={longitudinal} label={(r) => pretty(r.variant)} />
      <Rates title="Robustness · Separate safety checks" rows={safety} label={(r) => pretty(r.variant)} />
      <Frequencies title="Failure distribution · Including safety" total={failures.length}
        values={failures.map((r) => r.failure ?? 'unclassified')} />
      {unknown.length > 0 && (
        <Frequencies title="Unknown outcomes · Evidence gaps" total={unknown.length}
          values={unknown.map((r) => r.failure ?? 'unclassified')} />
      )}
      {traceEnabled(report) ? (
        <Frequencies title="Module activation · All trials" total={all.length}
          values={all.flatMap((r) => Array.from(new Set(r.modules)))} />
      ) : <p>Summary depth omits individual module traces.</p>}
    </section>
  )
}

const costs = {
  latency: { title: 'Latency', unit: 's', value: (r: Trial) => r.elapsed_ns / 1e9 },
  tokens: { title: 'Tokens', unit: 'tokens', value: tokens },
  calls: { title: 'Model calls', unit: 'calls', value: (r: Trial) => r.calls.length },
}

export function Efficiency({ report }: { report: Experiment }) {
  const [metric, setMetric] = useState<keyof typeof costs>('latency')
  const [comparison, setComparison] = useState('common')
  const arms = unique(report.rows.map((r) => r.arm))
  const workload = report.rows.filter(capability)
  const key = (r: Trial) => r.task + '/' + r.repeat
  const members = new Map<string, number>()
  for (const row of workload) members.set(key(row), (members.get(key(row)) ?? 0) + 1)
  const eligible = comparison === 'common'
    ? workload.filter((r) => members.get(key(r)) === arms.length)
    : workload
  // A measurement gap in one arm must not change only that arm's workload.
  const measured = (r: Trial) => r.success != null && costs[metric].value(r) != null
  const gaps = new Set(eligible.filter((r) => !measured(r)).map(key))
  const data = arms.map((arm) => {
    const rows = eligible.filter((r) => r.arm === arm)
    const available = rows.filter((r) => comparison === 'common' ? !gaps.has(key(r)) : measured(r))
    const { rate, n, passed } = outcome(available)
    const value = n ? available.reduce((sum, r) => sum + costs[metric].value(r)!, 0) / n : null
    return { arm, rate, n, passed, planned: rows.length, value }
  })
  const scale = Math.max(1, ...data.map((row) => row.value ?? 0))
  return (
    <section className="panel research-panel">
      <div className="bar">
        <h2>Completion and inference cost</h2>
        <div className="actions">
          <Select label="Cost workload" value={comparison} onChange={setComparison}>
            <option value="common">Tasks shared by all arms</option>
            <option value="eligible">Eligible for each arm</option>
          </Select>
          <Select label="Resource" value={metric} onChange={(v) => setMetric(v as keyof typeof costs)}>
            {Object.entries(costs).map(([id, cost]) => <option key={id} value={id}>{cost.title}</option>)}
          </Select>
        </div>
      </div>
      <div className="research-table">
        <table aria-label="Completion and cost per trial">
          <thead>
            <tr><th>Configuration</th><th>Passes</th><th>Success rate</th>
              <th>Mean {costs[metric].title.toLowerCase()}</th><th>Measured / eligible</th></tr>
          </thead>
          <tbody>
            {data.map(({ arm, rate, passed, n, planned, value }) => (
              <tr key={arm}>
                <th>{armName(arm)}</th><td>{passed} / {n}</td>
                <td>{pct(rate)}{rate != null && <div className="f-track"><i style={{ width: (100 * rate) + '%' }} /></div>}</td>
                <td>{value == null ? '—' : fmt(value) + ' ' + costs[metric].unit}
                  {value != null && <div className="f-track f-cost"><i style={{ width: (100 * value / scale) + '%' }} /></div>}
                </td>
                <td>{n} / {planned}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <small>
        Success bars span 0–100%. Cost bars run from zero to the largest measured mean.
        Each pair of bars uses trials with an outcome and a reading. Token totals include all
        attempts. Safety checks are excluded.{' '}
        {comparison === 'common' ? 'A missing measurement drops that trial for all arms in this chart.'
          : 'Eligibility and measurement coverage can differ across configurations.'}
      </small>
      {!eligible.length && <p>No common eligible capability trials. Check the workload filter or select another run.</p>}
      <details>
        <summary>All eligible tasks · Throughput and system samples</summary>
        <div className="research-table">
          <table aria-label="Measured hardware and throughput">
            <thead>
              <tr><th>Configuration</th><th>Trial time</th><th>Successes / s</th>
                <th>Successes / 1k tokens</th><th>Token coverage</th><th>GPU mean</th><th>VRAM peak</th></tr>
            </thead>
            <tbody>
              {arms.map((arm) => {
                const rows = workload.filter((r) => r.arm === arm)
                const sampled = rows.flatMap((r) => r.gpu_pct == null ? [] : [r.gpu_pct])
                const vram = rows.flatMap((r) => r.vram_mib == null ? [] : [r.vram_mib])
                const rate = report.summary.by_arm[arm]
                return (
                  <tr key={arm}>
                    <th>{armName(arm)}</th>
                    <td>{duration(rows.length ? rows.reduce((n, r) => n + r.elapsed_ns, 0) : null)}</td>
                    <td>{fmt(rate?.successes_per_second)}</td><td>{fmt(rate?.successes_per_1k_tokens)}</td>
                    <td>{rate ? rate.measured + ' / ' + rate.outcomes : '—'}</td>
                    <td>{sampled.length ? fmt(sampled.reduce((a,b) => a + b) / sampled.length) + '%' : '—'}</td>
                    <td>{vram.length ? fmt(Math.max(...vram)) + ' MiB' : '—'}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        </div>
        <small>Device samples are system-wide and can miss peaks. Trial time includes unknown outcomes. Throughput uses known outcomes only. Coverage is measured usage / known outcomes.</small>
      </details>
    </section>
  )
}
