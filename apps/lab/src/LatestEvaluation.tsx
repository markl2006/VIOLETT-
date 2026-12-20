import { useEffect, useMemo, useState } from 'react'
import { ArrowRight, ArrowUpRight, ChartNoAxesColumn, ChevronDown } from 'lucide-react'
import { compare } from './comparison'
import { library, type Entry } from './library'
import { hasRequiredScores, median, outcome, type Report, type Row } from './report'
import { date, duration, fmt } from './shared'
import './latest-evaluation.css'

type Props = {
  entries: Entry[]
  selectedId?: string
  ready: boolean
  open: (id: string) => void
  results: () => void
}

export function isLiveQualification(e: Entry) {
  return (
    !!e.remoteId &&
    e.scope === 'live' &&
    e.complete &&
    e.status === 'completed' &&
    (e.suite === 'baseline' || e.suite === 'heldout')
  )
}

function candidates(entries: Entry[], selectedId?: string) {
  // History sorts by time of import. A late sync can bring back an older job.
  const jobs = entries.filter(isLiveQualification).sort((a, b) => Date.parse(b.utc) - Date.parse(a.utc))
  const index = selectedId === undefined ? 0 : jobs.findIndex((e) => e.id === selectedId)
  const current = jobs[index]
  const prior =
    current &&
    jobs.find(
      (e, i) =>
        i > index &&
        e.remoteId !== current.remoteId &&
        e.suite === current.suite &&
        e.repeats === current.repeats &&
        e.model === current.model &&
        e.digest === current.digest,
    )
  return { current, prior }
}

// Native load validates the artifact, including legacy completed schedules with
// failed turns. Bind that evidence to the index and discard the event timeline.
async function read(entry: Entry) {
  const { id, report, remote } = await library.load(entry.id)
  if (
    id !== entry.id ||
    !remote ||
    !report?.complete ||
    report.scope !== 'live' ||
    !report.rows.length ||
    report.rows.length !== entry.attempts
  )
    return
  const { run, events } = remote
  const s = run.settings
  const model = report.checks.model
  if (
    run.id !== entry.remoteId ||
    run.commit !== entry.commit ||
    run.utc !== entry.utc ||
    (run.status !== 'succeeded' && !(run.status === 'failed' && run.error === 'benchmark_failed')) ||
    s.suite !== 'qualification' ||
    s.configuration !== entry.suite ||
    s.configuration !== report.suite ||
    s.seed !== report.seed ||
    s.repeats !== report.repeats ||
    s.repeats !== entry.repeats ||
    !model ||
    s.model !== model.tag ||
    s.model !== entry.model ||
    s.context !== model.context ||
    !entry.digest ||
    model.digest !== entry.digest ||
    events[0]?.data.digest !== entry.digest
  )
    return
  return report
}

function measure(report: Report, arm: 'full' | 'bare') {
  const rows = report.rows.filter((r) => r.arm === arm)
  const successful = rows.filter((r) => r.status === 'succeeded')
  const grades = successful.map(outcome).filter((v) => v === 'pass' || v === 'miss' || v === 'unsupported')
  return {
    arm,
    passed: grades.filter((v) => v === 'pass').length,
    graded: grades.length,
    succeeded: successful.length,
    attempts: rows.length,
    latency: median(successful.map((r) => r.elapsed_ns)),
    decode: median(successful.map((r) => r.decode_tokens_per_second)),
  }
}

function interpret(report: Report, full: ReturnType<typeof measure>, prior?: Report) {
  const comparison = prior && compare(prior, report)
  const reason = comparison?.warnings[0] || comparison?.notes[0]
  const matched = comparison && !reason
  const failures = (r: Report) => r.rows.filter((row) => row.status !== 'succeeded').length
  const count = failures(report)
  const previous = matched && prior ? failures(prior) : count
  const findings: string[] = []
  if (count !== previous)
    findings.push(
      'Runtime failures ' + (count > previous ? 'rose' : 'fell') + ' from ' + previous + ' to ' + count + '.',
    )
  else if (count) findings.push(count + ' of ' + report.rows.length + ' turns failed at runtime.')

  // Only compare Full against the previous Full on the same successful,
  // automatically graded turns. Bare has different tools, evidence and checks.
  let regressions = 0
  if (matched) {
    const graded = (row?: Row) => row?.status === 'succeeded' && hasRequiredScores(row)
    const pairs = comparison.tasks.filter(
      (p) => p.arm === 'full' && graded(p.baseline) && graded(p.candidate),
    )
    const passes = (side: 'baseline' | 'candidate') =>
      pairs.filter((p) => outcome(p[side]!) === 'pass').length
    const old = passes('baseline'),
      now = passes('candidate')
    findings.push(
      pairs.length
        ? 'Full passed ' +
            now +
            ' of ' +
            pairs.length +
            ' matched turns' +
            (old === now ? ' in both runs.' : (now > old ? ', up from ' : ', down from ') + old + '.')
        : 'Insufficient matched grades for Full.',
    )
    regressions = comparison.tasks.filter(
      (p) =>
        p.verdict === 'regressed' &&
        p.baseline?.status === 'succeeded' &&
        p.candidate?.status === 'succeeded',
    ).length
    if (regressions)
      findings.push(regressions + (regressions === 1 ? ' grading regression.' : ' grading regressions.'))
  } else {
    if (!count && !full.graded) findings.push('No graded turns for Full.')
    if (!count && full.passed < full.graded)
      findings.push('Full missed ' + (full.graded - full.passed) + ' of ' + full.graded + ' graded turns.')
    findings.push('No matched previous qualification.')
  }
  return { text: findings.join(' '), warning: !!(count || regressions), reason }
}

function summarize(report: Report, prior?: Report) {
  const full = measure(report, 'full')
  return {
    rows: [full, measure(report, 'bare')],
    finding: interpret(report, full, prior),
    seed: report.seed,
    context: report.checks.model!.context,
    prompts: report.prompts_sha256,
  }
}

type Loaded = {
  current: Entry
  prior?: Entry
  summary?: ReturnType<typeof summarize>
  priorUnavailable?: boolean
}

// A newly archived smoke run or a label edit refreshes every History object.
// Keep the projection if the indexed evidence for both qualifications is unchanged.
const identity = [
  'id',
  'remoteId',
  'commit',
  'utc',
  'suite',
  'repeats',
  'attempts',
  'model',
  'digest',
] as const
const sameRun = (a?: Entry, b?: Entry) => a === b || (a && b && identity.every((key) => a[key] === b[key]))

function Metrics({ rows }: { rows: ReturnType<typeof measure>[] }) {
  return (
    <div className="evaluation-table">
      <table aria-label="Live qualification measurements">
        <thead>
          <tr>
            <th scope="col">Configuration</th>
            <th scope="col">Passed / graded</th>
            <th scope="col">Runtime success</th>
            <th scope="col">Median latency</th>
            <th scope="col">Median decode</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((row) => (
            <tr key={row.arm}>
              <th scope="row">{row.arm === 'full' ? 'VIOLETT Full' : 'Bare Qwen'}</th>
              <td>
                {row.graded ? (
                  <div className={'evaluation-grade ' + row.arm}>
                    <span>
                      {row.passed} / {row.graded}
                    </span>
                    <span className="evaluation-track" aria-hidden="true">
                      <span style={{ width: (100 * row.passed) / row.graded + '%' }} />
                    </span>
                  </div>
                ) : (
                  '—'
                )}
              </td>
              <td className={row.succeeded < row.attempts ? 'warn' : undefined}>
                {row.attempts ? row.succeeded + ' / ' + row.attempts : '—'}
              </td>
              <td>{duration(row.latency)}</td>
              <td>{row.decode == null ? '—' : fmt(row.decode) + ' tok/s'}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

export function LatestEvaluation({ entries, ready, selectedId, open, results }: Props) {
  const { current, prior } = useMemo(() => candidates(entries, selectedId), [entries, selectedId])
  const [loaded, setLoaded] = useState<Loaded>()
  const result =
    ready && loaded && sameRun(current, loaded.current) && sameRun(prior, loaded.prior) ? loaded : undefined
  useEffect(() => {
    if (!ready || !current || result) return
    let stale = false
    async function load() {
      const report = await read(current)
      if (stale) return
      if (!report) {
        setLoaded({ current, prior })
        return
      }
      const previous = prior && (await read(prior).catch(() => undefined))
      if (!stale)
        setLoaded({
          current,
          prior,
          summary: summarize(report, previous),
          priorUnavailable: !!prior && !previous,
        })
    }
    void load().catch(() => {
      if (!stale) setLoaded({ current, prior })
    })
    return () => {
      stale = true
    }
  }, [current, prior, ready, result])

  const summary = result?.summary
  const title = selectedId ? 'Selected evaluation' : 'Latest evaluation'
  return (
    <section className="panel latest-evaluation" aria-label={title}>
      <div className="evaluation-top">
        <div>
          <h2>
            <ChartNoAxesColumn size={17} aria-hidden="true" />
            {title}
          </h2>
          {summary && (
            <small>
              {current.suite === 'heldout' ? 'Held-out' : 'Baseline'} qualification · Live inference ·{' '}
              <time dateTime={current.utc}>{date(current.utc)}</time>
            </small>
          )}
        </div>
        <div className="actions">
          {summary && (
            <button className="link" title="Open run in Advanced mode" onClick={() => open(current.id)}>
              Open run <ArrowUpRight size={14} />
            </button>
          )}
          <button className="link" onClick={results}>
            All results <ArrowRight size={14} />
          </button>
        </div>
      </div>
      {!ready || (current && !result) ? (
        <p role="status">Reading local history…</p>
      ) : !current ? (
        <p>
          {selectedId
            ? 'This run has no completed live qualification.'
            : 'No completed live qualification yet. Run Tests & Report to record one.'}
        </p>
      ) : !summary ? (
        <p role="alert">Unable to verify the saved qualification. Check the run in Results.</p>
      ) : (
        <>
          <Metrics rows={summary.rows} />
          <div className="evaluation-bottom">
            <p className={summary.finding.warning ? 'warn' : undefined}>{summary.finding.text}</p>
            <small>Full and Bare have different tools, memory access and grading criteria.</small>
            <details key={current.id}>
              <summary>
                Method &amp; provenance <ChevronDown size={13} aria-hidden="true" />
              </summary>
              <p>
                Graded turns exclude runtime failures and ungraded answers. Runtime success covers all
                attempts. Latency and decode speed use available measurements from successful turns. Failure
                and regression counts cover all configurations. Changes in Full passes use jointly graded
                turns.
              </p>
              <p>
                {current.model} · Context {fmt(summary.context)} · Seed {summary.seed} · Repeats{' '}
                {current.repeats}
              </p>
              <code>Windows revision · {current.commit}</code>
              <code>Model digest · {current.digest}</code>
              <code>Prompts · {summary.prompts}</code>
              {prior &&
                (result?.priorUnavailable ? (
                  <p>Previous evidence unavailable.</p>
                ) : (
                  <p>
                    <button
                      className="link"
                      title="Open previous run in Advanced mode"
                      onClick={() => open(prior.id)}
                    >
                      Previous run <ArrowUpRight size={13} />
                    </button>{' '}
                    · {date(prior.utc)} · <code>{prior.commit}</code> {summary.finding.reason}
                  </p>
                ))}
            </details>
          </div>
        </>
      )}
    </section>
  )
}
