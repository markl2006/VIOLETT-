import { useState } from 'react'
import { ArrowLeftRight, CircleAlert } from 'lucide-react'
import { entryName, suiteName } from './HistoryView'
import { TaskChanges } from './TaskChanges'
import { compare, unnecessaryCalls, type Metric, type Sample } from './comparison'
import { type Entry, type Selection } from './library'
import { armLabels, type Arm } from './report'
import { date, Facts, fmt, platform, Select } from './shared'
import { fixtures, qualification, useSource } from './sources'
import { pilot } from './agent'
import { researchReport } from './research'
import { ResearchComparison } from './ResearchResults'
import { PhaseFComparison } from './phaseF/Comparison'
import { phaseFReport } from './phaseF/model'
import './compare.css'

function Provenance({ source, entry }: { source: Selection; entry?: Entry }) {
  const { remote, report } = source
  const pilotReport = phaseFReport(remote) ?? researchReport(remote)
  const archive = report ?? pilotReport
  const { model, gpu_before: gpu } = archive?.checks ?? {}
  return (
    <Facts
      items={[
        ['Source', remote ? 'Paired agent' : entry ? 'Local import · unverified' : 'Illustrative fixture'],
        ['Archive SHA-256', entry && <code>{source.id}</code>],
        ['Agent run', remote && <code>{remote.run.id}</code>],
        ['Agent-recorded Git SHA', <code>{remote?.run.commit ?? 'Unavailable'}</code>],
        ['Original status', remote?.run.status],
        ['Manual engine label', entry?.metadata?.engine || '—'],
        ['Manual label', entry?.metadata?.label || '—'],
        ['Report UTC', report?.utc ?? entry?.utc],
        [
          'Suite',
          report ? (report.suite ?? 'baseline') + (report.suite ? ' · V1.1' : ' · legacy') : entry?.suite,
        ],
        ['Seed / repeats', archive && archive.seed + ' / ' + archive.repeats],
        ['Prompt SHA-256', report && <code>{report.prompts_sha256}</code>],
        ['Model / context', model && model.tag + ' · ' + fmt(report?.checks.model?.context ?? pilotReport?.manifest.context)],
        ['Model digest', model && <code>{model.digest}</code>],
        ['Platform / server', report && platform(report.platform) + ' · ' + (report.checks.version ?? '—')],
        ['GPU / driver', gpu && gpu.name + ' · ' + gpu.driver],
      ]}
    />
  )
}

function amount(value: number | null, unit: string) {
  if (value == null) return '—'
  const number = value !== 0 && Math.abs(value) < 0.01 ? value.toPrecision(2) : fmt(value)
  return number + (unit === '%' ? '%' : ' ' + unit)
}

function change({ delta, unit, direction }: Metric) {
  if (delta == null) return '—'
  const improved = direction === 'higher' ? delta > 0 : delta < 0
  const tone = !delta || direction === 'neutral' ? '' : improved ? 'good' : 'bad'
  return (
    <strong className={tone}>
      {delta > 0 ? '+' : ''}
      {amount(delta, unit === '%' ? 'pp' : unit)}
    </strong>
  )
}

function SampleValue({ sample, unit }: { sample: Sample; unit: string }) {
  return (
    <td>
      {amount(sample.value, unit)}
      <small>{sample.hits == null ? 'n = ' + sample.n : sample.hits + ' / ' + sample.n}</small>
    </td>
  )
}

function PairedChart({ metrics }: { metrics: Metric[] }) {
  const highlights = ['runtime', 'answer_correct', 'p50', 'input', 'output', 'gpu']
  return (
    <section className="panel paired-chart" aria-label="Paired changes">
      <div className="bar">
        <h2>Paired changes</h2>
        <div className="legend">
          <span>
            <i className="dot" />
            Baseline
          </span>
          <span>
            <i className="dot" />
            Candidate
          </span>
        </div>
      </div>
      <div className="mini-charts">
        {metrics
          .filter((m) => highlights.includes(m.id))
          .map((m) => {
            const a = m.matchedBaseline
            const b = m.matchedCandidate
            const max = m.unit === '%' ? 100 : Math.max(a ?? 0, b ?? 0, 1)
            return (
              <div key={m.id} title={m.definition}>
                <h3>{m.label}</h3>
                {a == null || b == null ? (
                  <p>Not measured</p>
                ) : (
                  <>
                    {change(m)}
                    <div className="paired-bars" aria-hidden="true">
                      <i style={{ width: (a / max) * 100 + '%' }} />
                      <i style={{ width: (b / max) * 100 + '%' }} />
                    </div>
                    <small>
                      {fmt(a)} → {amount(b, m.unit)}
                    </small>
                    <small>{m.paired} pairs</small>
                  </>
                )}
              </div>
            )
          })}
      </div>
      <p>
        Scales start at zero for each metric. Only graded answers count toward correctness. GPU samples
        measure utilization. Compute time was not recorded.
      </p>
    </section>
  )
}

function Metrics({ metrics }: { metrics: Metric[] }) {
  return (
    <section className="panel metric-list">
      <div className="bar">
        <h2>Outcomes and efficiency</h2>
        <small>Expand a metric for its definition</small>
      </div>
      <p>
        Each side includes all eligible observations. Changes use only pairs with both readings. A dash
        indicates unavailable evidence or too few samples. Rate changes use percentage points (pp).
      </p>
      <table>
        <thead>
          <tr>
            <th>Metric</th>
            <th>Baseline</th>
            <th>Candidate</th>
            <th>Pairs</th>
            <th>Paired change</th>
          </tr>
        </thead>
        <tbody>
          {metrics.map((m) => (
            <tr key={m.id}>
              <th scope="row">
                <details>
                  <summary>{m.label}</summary>
                  <p>{m.definition}</p>
                  {m.delta != null && (
                    <p>
                      Paired values · {amount(m.matchedBaseline, m.unit)} →{' '}
                      {amount(m.matchedCandidate, m.unit)}
                    </p>
                  )}
                </details>
              </th>
              <SampleValue sample={m.baseline} unit={m.unit} />
              <SampleValue sample={m.candidate} unit={m.unit} />
              <td>{m.paired}</td>
              <td>{change(m)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  )
}

function Analysis({
  baseline,
  candidate,
  blockers,
}: {
  baseline: Selection
  candidate: Selection
  blockers: string[]
}) {
  const [arm, setArm] = useState<Arm | ''>('')
  const [showTasks, setShowTasks] = useState(false)
  if (baseline.remote?.run.settings.suite === 'phase_f' || candidate.remote?.run.settings.suite === 'phase_f')
    return (
      <PhaseFComparison
        left={phaseFReport(baseline.remote)}
        right={phaseFReport(candidate.remote)}
        same={baseline.id === candidate.id}
        blockers={blockers}
      />
    )
  if (pilot(baseline.remote?.run.settings.suite) || pilot(candidate.remote?.run.settings.suite))
    return (
      <ResearchComparison left={researchReport(baseline.remote)} right={researchReport(candidate.remote)} />
    )
  if (!baseline.report || !candidate.report)
    return (
      <div className="notice" role="status">
        Choose two cognitive qualification reports for matched tasks. Diagnostics, compatibility runs and
        experiments without a report have no qualification scores to compare.
      </div>
    )
  const result = compare(baseline.report, candidate.report, arm || undefined, blockers)
  return (
    <>
      {!result.comparable && (
        <div className="notice" role="alert">
          <CircleAlert size={18} />
          <div>
            <strong>Not directly comparable · Changes withheld</strong>
            <div>{result.warnings.join(' ')}</div>
          </div>
        </div>
      )}
      <div className="bar analysis-options">
        <details>
          <summary>
            {result.comparable ? 'Recorded conditions match' : 'Comparison limits'} · Method and limitations
          </summary>
          <p>
            {result.notes.join(' ')} Scoring generation follows the report format. An independent scorer hash
            and sampling controls are unavailable. Check release changes before attributing a difference to
            the engine.
          </p>
        </details>
        <Select label="Compare configuration" value={arm} onChange={(s) => setArm(s as Arm | '')}>
          <option value="">All configurations</option>
          {baseline.report.arms.map((a) => (
            <option key={a} value={a}>
              {armLabels[a]}
            </option>
          ))}
        </Select>
      </div>
      <div className="tabs">
        <button aria-pressed={!showTasks} onClick={() => setShowTasks(false)}>
          Metrics
        </button>
        <button aria-pressed={showTasks} onClick={() => setShowTasks(true)}>
          Task changes
        </button>
      </div>
      {showTasks ? (
        <TaskChanges key={arm} result={result} baseline={baseline} candidate={candidate} />
      ) : (
        <>
          {result.comparable && <PairedChart metrics={result.metrics} />}
          <Metrics
            metrics={[
              ...result.metrics,
              unnecessaryCalls(result, baseline.remote?.events, candidate.remote?.events),
            ]}
          />
        </>
      )}
    </>
  )
}

export function Compare({ entries }: { entries: Entry[] }) {
  const reports = entries.filter(qualification)
  const pilots = entries.filter((e) => pilot(e.suite) && e.complete)
  const phaseF = entries.filter((e) => e.suite === 'phase_f' && e.complete)
  const defaults = phaseF.length ? [phaseF[0], phaseF[1] ?? phaseF[0]] : reports.length >= 2 ? reports : pilots
  const [pair, setPair] = useState(() =>
    defaults.length >= 2 ? [defaults[1].id, defaults[0].id] : fixtures.map((f) => f.id),
  )
  const left = useSource(pair[0])
  const right = useSource(pair[1])
  const blockers = [left, right].flatMap(({ id, source }, i) =>
    source?.remote && entries.find((e) => e.id === id)?.status !== 'completed'
      ? [(i ? 'Candidate' : 'Baseline') + ' execution was not completed.']
      : [],
  )
  function side(label: string, index: number, { id, source, error }: ReturnType<typeof useSource>) {
    const entry = entries.find((e) => e.id === id)
    const report = source?.report
    return (
      <div className="source-picker">
        <h4>{label}</h4>
        <Select
          label={label + ' experiment'}
          value={id}
          onChange={(next) => setPair(pair.map((old, i) => (i === index ? next : old)))}
        >
          {entries.length > 0 && (
            <optgroup label="Local history">
              {entries.map((e) => (
                <option key={e.id} value={e.id} disabled={e.suite !== 'phase_f' && e.id === pair[1 - index]}>
                  {entryName(e)} · {suiteName(e)} · {date(e.utc)} · {e.id.slice(0, 8)}
                </option>
              ))}
            </optgroup>
          )}
          <optgroup label="Illustrative fixtures">
            {fixtures.map((f) => (
              <option key={f.id} value={f.id} disabled={f.id === pair[1 - index]}>
                Example · {f.name}
              </option>
            ))}
          </optgroup>
        </Select>
        {error ? (
          <p role="alert" className="bad">
            {error}
          </p>
        ) : !source ? (
          <p>Reading archive…</p>
        ) : (
          <p>
            {source.remote ? entry?.status : report?.complete ? 'Complete schedule' : 'Incomplete schedule'}
            {report && (
              <>
                {' '}
                · {report.rows.length} turns · {report.repeats} {report.repeats === 1 ? 'trial' : 'trials'}
              </>
            )}
            {source.remote && (
              <>
                {' '}
                · Git <code>{source.remote.run.commit.slice(0, 10)}</code>
              </>
            )}
          </p>
        )}
      </div>
    )
  }
  return (
    <div className="page compare-page">
      <h1>Compare experiments</h1>
      <p>
        Candidate minus baseline · Small samples are descriptive. Differences do not establish statistical
        significance. {phaseF.length > 0 && 'Select the same Phase F pilot on both sides to compare its configurations.'}
      </p>
      <section className="panel pair">
        <div className="pair-controls">
          {side('Baseline', 0, left)}
          <button
            className="icon"
            aria-label="Swap experiments"
            title="Swap experiments"
            onClick={() => setPair([pair[1], pair[0]])}
          >
            <ArrowLeftRight size={17} />
          </button>
          {side('Candidate', 1, right)}
        </div>
        {left.source && right.source && (
          <details className="provenance">
            <summary>Sources and provenance</summary>
            <div className="pair-columns">
              <Provenance source={left.source} entry={entries.find((e) => e.id === pair[0])} />
              <Provenance source={right.source} entry={entries.find((e) => e.id === pair[1])} />
            </div>
          </details>
        )}
      </section>
      {[left, right].some((item) => item.source?.report?.scope === 'injected') && (
        <div className="notice neutral">
          Illustrative fixture data · Injected responses and simulated hardware. Timings reflect the test
          harness.
        </div>
      )}
      {left.source && right.source && (
        <Analysis key={pair.join('/')} baseline={left.source} candidate={right.source} blockers={blockers} />
      )}
    </div>
  )
}
