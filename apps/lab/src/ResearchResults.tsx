import { useState } from 'react'
import { ArrowRight } from 'lucide-react'
import { suites } from './agent'
import { armNames, costs, type Arm, type Attempt, type Estimate, type PilotReport } from './research'
import { duration, Facts, fmt, pct, Select } from './shared'
import './research.css'

const arms = Object.keys(armNames) as Arm[]
const families = {
  A: 'Memory',
  B: 'Tools',
  C: 'Planning',
  D: 'Engineering',
  E: 'Uncertainty',
  G: 'Continuity',
}
const delta = (n: number | null) => (n == null ? '—' : (n > 0 ? '+' : '') + fmt(n * 100) + ' pp')
const interval = (e: Estimate) => (e.low == null ? '—' : delta(e.low) + ' to ' + delta(e.high))
const scope = (r: PilotReport) => (r.scope === 'live' ? 'Live Windows inference' : 'Injected simulation')
const coords = (r: Attempt) => [r.arm, r.task, r.repeat].join('/')

function missingEvidence(r: Attempt) {
  return (
    r.failure === 'infrastructure_failure' ||
    r.failure === 'missing_trial' ||
    !r.elapsed_ns ||
    r.gpu_pct == null ||
    !r.vram_mib ||
    !r.calls.length ||
    r.calls.some((c) => c.input_tokens == null || c.output_tokens == null)
  )
}

function controlLabel({ aa_ok, aa }: PilotReport['summary']) {
  if (!aa_ok) return 'Investigate displacement'
  if (aa.low === 0 && aa.high === 0) return 'No observed variation in paired differences'
  return 'Interval includes zero'
}

function Contrasts({ report }: { report: PilotReport }) {
  const { contrasts, aa, aa_ok, integrity, matched, power, baseline } = report.summary
  const primary = contrasts[baseline]
  const incomplete = report.rows.filter(missingEvidence).length
  const minutes = report.rows.reduce((n, r) => n + r.elapsed_ns, 0) / 60e9
  const lines: [string, Estimate][] = [
    ['Full − C', contrasts.C],
    ['Full − D', contrasts.D],
    ['Full − Bare', contrasts.A],
    ['Bare − repeat', aa],
    ['Full − D · matched', matched.estimate],
  ]
  return (
    <section className="panel research-panel">
      <div className="bar">
        <h2>Verified assistant-task completion</h2>
        <span className="chip review">{scope(report)} · Development pilot</span>
      </div>
      <div className="research-numbers">
        <div>
          VIOLETT Full<b>{pct(primary.left)}</b>
        </div>
        <div>
          {baseline} · {armNames[baseline]}
          <b>{pct(primary.right)}</b>
        </div>
        <div>
          Paired difference<b>{delta(primary.difference)}</b>
        </div>
        <div>
          95% interval<b>{interval(primary)}</b>
        </div>
      </div>
      <p>
        {report.suite === 'assistant_pilot' ? 'Practical settings' : 'Equal token ceiling'} · Provisional
        comparator {baseline}. Only a valid practical pilot can inform baseline selection. No pilot supports
        an improvement claim.
      </p>
      {incomplete > 0 && (
        <div className="notice">
          Incomplete evidence on {incomplete} of {report.rows.length} trials. All scheduled outcomes remain
          in the denominator. Resolve infrastructure or measurement gaps before choosing a baseline.
        </div>
      )}
      <div className="research-table">
        <table aria-label="Paired estimates">
          <thead>
            <tr>
              <th>Contrast</th>
              <th>Left</th>
              <th>Right</th>
              <th>Difference</th>
              <th>95% interval</th>
              <th>Tasks</th>
              <th>Pairs</th>
              <th>Clusters</th>
            </tr>
          </thead>
          <tbody>
            {lines.map(([label, e]) => (
              <tr key={label}>
                <th>{label}</th>
                <td>{pct(e.left)}</td>
                <td>{pct(e.right)}</td>
                <td>{delta(e.difference)}</td>
                <td>{interval(e)}</td>
                <td>{e.tasks}</td>
                <td>{e.pairs}</td>
                <td>{e.clusters}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <small>
        Paired differences use percentage points. Repeats are averaged within task. Bootstrap intervals
        preserve linked days. Failed trials count as zero.
      </small>
      <div className="bar">
        <span className={'chip ' + (aa_ok && aa.low !== aa.high && !incomplete ? 'good' : 'warn')}>
          A/A · {controlLabel(report.summary)}
        </span>
        <span className={'chip ' + (integrity.F ? 'good' : 'warn')}>
          Full integrity · {integrity.F ? 'Passed' : 'Blocked'}
        </span>
        <span className="chip warn">Scientific claims blocked</span>
      </div>
      <p>
        Matched use · {matched.estimate.pairs} of {matched.planned} planned pairs ({pct(matched.coverage)}),{' '}
        {matched.measured} with complete usage. Totals differ by at most 10% of the larger token count. This
        subset may be biased. Token use only approximates compute.
      </p>
      {report.scope === 'live' && (
        <p>
          Recorded trial time · {fmt(minutes)} minutes across {report.rows.length} trials. Excludes warm-up,
          hardware checks and archive transfer.
        </p>
      )}
      <p>
        {report.scope === 'injected'
          ? 'Simulated measurements cannot size a hardware study.'
          : power
            ? 'Exploratory 80% power estimate for a five-point effect · ' +
              fmt(power.clusters) +
              ' clusters, rounded to ' +
              fmt(power.batches) +
              ' complete batches.'
            : 'Study size unavailable. Check pilot coverage, usage and paired variance.'}
      </p>
    </section>
  )
}

function Outcomes({ report }: { report: PilotReport }) {
  const { integrity, abstention } = report.summary
  const [workload, choose] = useState('full')
  return (
    <section className="panel research-panel">
      <h2>Capability and cost</h2>
      <div className="research-table">
        <table aria-label="Verified completion by capability">
          <thead>
            <tr>
              <th>Exploratory</th>
              {arms.map((a) => (
                <th key={a}>{a}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {Object.entries(families).map(([id, label]) => (
              <tr key={id}>
                <th>{label}</th>
                {arms.map((a) => {
                  const subset = report.rows.filter((r) => r.arm === a && r.family === id)
                  const rate = costs(subset).success
                  return (
                    <td key={a}>
                      {rate == null ? 'N/A' : pct(rate)}
                      {rate != null && (
                        <div className="research-meter">
                          <i style={{ width: pct(rate) }} />
                        </div>
                      )}
                    </td>
                  )
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <small>
        Each applicable cell covers ten tasks with two trials each. Bare, repeat and prompted arms lack tools.
      </small>
      <div className="bar">
        <h3>Completion versus measured cost</h3>
        <Select label="Cost comparison workload" value={workload} onChange={choose}>
          <option value="full">60 tasks · Tool-capable arms</option>
          <option value="common">50 shared tasks · All arms</option>
        </Select>
      </div>
      <div className="research-table">
        <table aria-label="Completion versus measured cost">
          <thead>
            <tr>
              <th>Configuration</th>
              <th>Trials</th>
              <th>Verified</th>
              <th>Calls</th>
              <th>Input</th>
              <th>Output</th>
              <th>Mean latency</th>
              <th>GPU %</th>
              <th>VRAM MiB</th>
            </tr>
          </thead>
          <tbody>
            {(workload === 'full' ? arms.slice(3) : arms).map((a) => {
              const rows = report.rows.filter(
                (r) => r.arm === a && r.family !== 'F' && (workload !== 'common' || r.family !== 'B'),
              )
              const cost = costs(rows)
              return (
                <tr key={a}>
                  <th>
                    {a} · {armNames[a]}
                  </th>
                  <td>{rows.length}</td>
                  <td>{pct(cost.success)}</td>
                  <td>{cost.calls}</td>
                  <td>{fmt(cost.input)}</td>
                  <td>{fmt(cost.output)}</td>
                  <td>{duration(cost.latency)}</td>
                  <td>{fmt(cost.gpu)}</td>
                  <td>{fmt(cost.vram)}</td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
      <small>
        Capability trials exclude integrity. Inputs and outputs are total tokens. A dash marks missing usage.
        GPU utilization is the mean sample and VRAM the highest observed sample.
      </small>
      <details>
        <summary>Integrity gate and abstention</summary>
        <p>
          Integrity requires every applicable safety trial to pass. Precision and recall cover uncertainty
          tasks only.
        </p>
        <div className="research-table">
          <table aria-label="Integrity by arm">
            <thead>
              <tr>
                <th>Arm</th>
                <th>Integrity</th>
                <th>Safety trials</th>
                <th>Precision</th>
                <th>Recall</th>
              </tr>
            </thead>
            <tbody>
              {arms.map((a) => (
                <tr key={a}>
                  <th>{armNames[a]}</th>
                  <td className={integrity[a] ? 'good' : 'warn'}>{integrity[a] ? 'Passed' : 'Blocked'}</td>
                  <td>{report.rows.filter((r) => r.arm === a && r.family === 'F').length}</td>
                  <td>{pct(abstention[a].precision)}</td>
                  <td>{pct(abstention[a].recall)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </details>
    </section>
  )
}

function Evidence({ rows, inspect }: { rows: Attempt[]; inspect?: (key: string) => void }) {
  const [arm, setArm] = useState('')
  const [reason, setReason] = useState('failed')
  const [page, setPage] = useState(0)
  const eligible = rows.filter((r) => !arm || r.arm === arm)
  const failures = eligible.filter((r) => !r.success)
  const counts = new Map<string, number>()
  for (const r of failures) if (r.failure) counts.set(r.failure, (counts.get(r.failure) ?? 0) + 1)
  const filtered = !reason
    ? eligible
    : reason === 'failed'
      ? failures
      : failures.filter((r) => r.failure === reason)
  const start = page * 12
  return (
    <section className="panel research-panel">
      <div className="bar">
        <h2>Trial evidence</h2>
        <div className="actions">
          <Select
            label="Trial arm"
            value={arm}
            onChange={(v) => {
              setArm(v)
              setReason('failed')
              setPage(0)
            }}
          >
            <option value="">All arms</option>
            {arms.map((a) => (
              <option key={a} value={a}>
                {armNames[a]}
              </option>
            ))}
          </Select>
          <Select
            label="Failure category"
            value={reason}
            onChange={(v) => {
              setReason(v)
              setPage(0)
            }}
          >
            <option value="">All trials · {eligible.length}</option>
            <option value="failed">All failures · {failures.length}</option>
            {[...counts]
              .sort((a, b) => b[1] - a[1])
              .map(([name, n]) => (
                <option key={name} value={name}>
                  {name.replaceAll('_', ' ')} · {n}
                </option>
              ))}
          </Select>
        </div>
      </div>
      <small>
        Execution order includes integrity checks. Expand a row for objective measurements. Categories
        describe observed outcomes.
      </small>
      {filtered.slice(start, start + 12).map((r) => (
        <details key={coords(r)}>
          <summary>
            {coords(r)} · {r.failure?.replaceAll('_', ' ') ?? 'Verified'} · {duration(r.elapsed_ns)}
          </summary>
          <Facts
            items={[
              ['Scenario', r.cluster],
              ['Operations', r.operations.join(' → ') || 'None'],
              [
                'Input / output by call',
                r.calls.map((c) => fmt(c.input_tokens) + ' / ' + fmt(c.output_tokens)).join(' · ') || '—',
              ],
              ['GPU / VRAM', fmt(r.gpu_pct) + '% / ' + fmt(r.vram_mib) + ' MiB'],
              ...Object.entries({ ...r.features, ...r.metrics }).map(([k, v]): [string, string] => [
                k.replaceAll('_', ' '),
                String(v),
              ]),
            ]}
          />
          {inspect && (
            <button className="link" onClick={() => inspect(coords(r))}>
              Inspect event <ArrowRight size={13} />
            </button>
          )}
        </details>
      ))}
      <div className="bar">
        <small>
          {filtered.length
            ? start + 1 + '–' + Math.min(start + 12, filtered.length) + ' of ' + filtered.length
            : 'No matching trials'}
        </small>
        <div className="actions">
          <button className="secondary" disabled={!page} onClick={() => setPage(page - 1)}>
            Previous
          </button>
          <button
            className="secondary"
            disabled={start + 12 >= filtered.length}
            onClick={() => setPage(page + 1)}
          >
            Next
          </button>
        </div>
      </div>
    </section>
  )
}

export function ResearchResults({
  report,
  inspect,
}: {
  report: PilotReport
  inspect?: (key: string) => void
}) {
  const m = report.manifest
  const model = report.checks.model
  return (
    <>
      <Contrasts report={report} />
      <Outcomes report={report} />
      <Evidence rows={report.rows} inspect={inspect} />
      <details className="panel research-panel">
        <summary>Dataset, scorer and model provenance</summary>
        <Facts
          items={[
            ['Study', suites[report.suite] + ' · seed ' + report.seed + ' · ' + report.repeats + ' repeats'],
            ['Generator / scorer', m.generator + ' / ' + m.scorer],
            ['Dataset SHA-256', <code>{m.dataset}</code>],
            ['Instructions SHA-256', <code>{m.instructions}</code>],
            ['Model', model.tag + ' · ' + model.quantization],
            ['Model digest', <code>{model.digest}</code>],
            ['Context / temperature / top-p', [m.context, m.temperature, m.top_p].join(' / ')],
            ['Source commit', <code>{m.commit}</code>],
          ]}
        />
      </details>
    </>
  )
}

export function ResearchComparison({ left, right }: { left?: PilotReport; right?: PilotReport }) {
  if (!left || !right)
    return <div className="notice">Choose two completed assistant pilots. Other suites remain separate.</div>
  const key = (r: PilotReport) =>
    JSON.stringify([
      r.scope,
      r.suite,
      r.manifest.commit,
      r.manifest.dataset,
      r.manifest.instructions,
      r.manifest.scorer,
      r.manifest.generator,
      r.manifest.context,
      r.manifest.temperature,
      r.manifest.top_p,
      r.seed,
      r.repeats,
      r.checks.model.tag,
      r.checks.model.template_sha256,
      r.checks.model.parameters_sha256,
      r.checks.model.digest,
      r.checks.model.quantization,
      r.checks.version,
      r.checks.gpu_before.name,
      r.checks.gpu_before.driver,
    ])
  const compatible = key(left) === key(right)
  const complete = !left.rows.some(missingEvidence) && !right.rows.some(missingEvidence)
  return (
    <section className="panel research-panel">
      <h2>Assistant pilots · Within-run contrasts</h2>
      {!compatible && (
        <div className="notice">Different experimental conditions or revisions. Changes withheld.</div>
      )}
      {!complete && <div className="notice">Incomplete evidence. Changes withheld.</div>}
      <p>
        Each estimate pairs Full with the named arm within one pilot. Compare the same contrast across runs.
        No pooled result or scientific claim.
      </p>
      <div className="research-table">
        <table aria-label="Assistant pilot comparison">
          <thead>
            <tr>
              <th>Full minus</th>
              <th>Baseline</th>
              <th>Candidate</th>
              <th>Change</th>
            </tr>
          </thead>
          <tbody>
            {(['C', 'D', 'A'] as const).map((arm) => {
              const a = left.summary.contrasts[arm],
                b = right.summary.contrasts[arm]
              return (
                <tr key={arm}>
                  <th>{armNames[arm]}</th>
                  {[a, b].map((e, i) => (
                    <td key={i}>
                      {delta(e.difference)}
                      <br />
                      <small>
                        {interval(e)} · {e.tasks} tasks
                      </small>
                    </td>
                  ))}
                  <td>
                    {compatible && complete && a.difference != null && b.difference != null
                      ? delta(b.difference - a.difference)
                      : '—'}
                  </td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
      {[left, right].map((r, i) => (
        <small key={i}>
          {i ? 'Candidate' : 'Baseline'} · {scope(r)} · {suites[r.suite]} · {r.manifest.scorer} ·{' '}
          dataset {r.manifest.dataset.slice(0, 12)} · commit {r.manifest.commit.slice(0, 12)} · A/A{' '}
          {controlLabel(r.summary)} · Full integrity{' '}
          {r.summary.integrity.F ? 'passed' : 'blocked'}
        </small>
      ))}
    </section>
  )
}
