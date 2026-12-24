import { ArrowRight, CalendarDays, Download, FileJson, GitCommitHorizontal, Monitor } from 'lucide-react'
import { lazy, Suspense } from 'react'
import { phaseFReport } from './phaseF/model'
import { researchReport } from './research'
import { pilot, standardized, suites, type Remote } from './agent'
import { date, duration, Facts, fmt, Modal, RecordView } from './shared'
import { number, object, taskKey, taskName, text } from './Trace'
import { modelErrorScore, Phase1Results } from './Phase1'

const PhaseFResults = lazy(async () => ({ default: (await import('./phaseF/Results')).PhaseFResults }))
const ResearchResults = lazy(async () => ({ default: (await import('./ResearchResults')).ResearchResults }))

function evaluation(d: Record<string, unknown>, adapter: boolean) {
  if (adapter) {
    if (d.status === 'succeeded' && d.error == null) return <td className="good">Pass</td>
    if (d.status === 'failed' && d.error === 'incorrect_reasoning') return <td className="bad">Miss</td>
    const error = modelErrorScore(d.error)
    if (d.status === 'failed' && error) return <td>{error}</td>
    return <td className="muted">Unknown</td>
  }
  return (
    <td className={d.correct === true ? 'good' : d.correct === false || d.error ? 'bad' : 'muted'}>
      {d.correct === true ? 'Pass' : text(d.failure_source) || (d.correct === false ? 'Miss' : '—')}
    </td>
  )
}

export function RemoteDetails({ remote, close }: { remote: Remote; close: () => void }) {
  const { run, report } = remote
  return (
    <Modal title="Run details" close={close}>
      <Facts
        items={[
          ['Run ID', <code>{run.id}</code>],
          ['Agent-verified commit', <code>{run.commit}</code>],
          ['Approved model digest', <code>{text(remote.events[0]?.data.digest) || '—'}</code>],
          ['Started (UTC)', run.utc],
          ['Status', run.status],
          ['Events saved', remote.events.length],
          ['Suite', suites[run.settings.suite] + (standardized(run.settings.suite) ? ' smoke' : '')],
        ]}
      />
      {run.settings.suite !== 'compatibility' && <RecordView data={run.settings} />}
      <h3>Benchmark report</h3>
      {report ? (
        <RecordView data={report} />
      ) : (
        <p>
          No final benchmark report. The event timeline contains the observations retained before the run
          stopped.
        </p>
      )}
    </Modal>
  )
}

export function RemoteResults({
  remote,
  name,
  inspect,
  details,
  exportReport,
  explore,
}: {
  remote: Remote
  name?: string
  inspect: (key?: string) => void
  details: () => void
  exportReport: () => void
  explore: () => void
}) {
  const { run, events, report } = remote
  const suite = run.settings.suite
  const adapter = suite === 'phase_1_adapter'
  const full = suite === 'phase_1_adapter_full'
  const phaseF = phaseFReport(remote)
  const study = researchReport(remote)
  const checks = object(report?.checks)
  const model = object(checks.model)
  const gpu = object(checks.gpu_before)
  const tools = object(report?.tool_diagnostics)
  const tasks = events.filter((e) => e.kind === 'task_completed')
  return (
    <div className="page remote-result">
      <div className="bar">
        <div className="title">
          <h1>{name || suites[suite]}</h1>
          <span className={'chip ' + (run.status === 'succeeded' ? 'good' : 'warn')}>
            {(standardized(suite) || pilot(suite) || suite === 'phase_f') && run.status === 'succeeded' ? 'Completed' : run.status}
          </span>
        </div>
        {!full && <button className="secondary" onClick={exportReport}>
          <Download size={15} />
          Export report
        </button>}
      </div>
      <div className="subtitle">
        <span>
          <Monitor />
          Windows · {suites[suite]}{standardized(suite) ? ' smoke' : ''}
        </span>
        <span>
          <CalendarDays />
          {date(run.utc)}
        </span>
        <span title={run.commit}>
          <GitCommitHorizontal />
          Verified · {run.commit.slice(0, 10)}
        </span>
        <button className="link" onClick={details}>
          <FileJson />
          Run details
        </button>
      </div>
      {run.error && <div className="notice">Run stopped · {run.error.replaceAll('_', ' ')}</div>}
      {full && (
        <>
          {report && <Phase1Results remote={remote} exportReport={exportReport} />}
          <button className="link" onClick={() => inspect('run')}>Inspect {events.length} events</button>
        </>
      )}
      {suite === 'phase_f' && (
        <>
          <div className="bar">
            <button className="link" onClick={() => inspect('run')}>Inspect {events.length} events</button>
            {phaseF && <button className="secondary" onClick={explore}>Open in Intelligence Landscape <ArrowRight size={14} /></button>}
          </div>
          {phaseF ? (
            <Suspense fallback={<p role="status">Opening experiment…</p>}>
              <PhaseFResults key={run.id} report={phaseF} inspect={inspect} />
            </Suspense>
          ) : report && <div className="notice">The Phase F report does not match this run. Scores withheld.</div>}
        </>
      )}
      {study && (
        <>
          <div className="bar">
            <button className="link" onClick={() => inspect('run')}>Inspect {events.length} events</button>
            <button className="secondary" onClick={explore}>
              Open in Intelligence Landscape <ArrowRight size={14} />
            </button>
          </div>
          <Suspense fallback={<p role="status">Opening pilot…</p>}>
            <ResearchResults report={study} inspect={inspect} />
          </Suspense>
        </>
      )}
      {pilot(suite) && report && !study && <div className="notice">Pilot metadata unavailable or inconsistent. Scores withheld.</div>}
      {standardized(suite) && report && (
        <section className="panel result-info">
          <div className="bar">
            <h2>Matched smoke run</h2>
            <button className="secondary" onClick={explore}>
              Open in Intelligence Landscape <ArrowRight size={14} />
            </button>
          </div>
          <p>
            Closed book · Bare and Full ·{' '}
            {suite === 'ifeval'
              ? 'Strict scores below. Loose scores available in Landscape.'
              : 'Exact answer accuracy.'}
          </p>
        </section>
      )}
      {!report && (
        <div className="notice neutral">
          No final benchmark report. The timeline shows captured events only.
        </div>
      )}
      {suite === 'compatibility' && report && (
        <section className="panel result-info">
          <h2>Offline test results</h2>
          <Facts
            items={[
              ['Outcome', text(report.outcome)],
              ['Python', text(report.python)],
              ['Tests', number(report.tests)],
              ['Skipped', number(report.skipped)],
              ['Failures', number(report.failures)],
              ['Errors', number(report.errors)],
              ['Expected failures', number(report.expected_failures)],
              ['Unexpected successes', number(report.unexpected_successes)],
              ['Elapsed seconds', fmt(number(report.elapsed_seconds))],
              ['Exit code', number(report.exit_code)],
            ]}
          />
          <small>Detailed test logs stay on Windows.</small>
        </section>
      )}
      {suite === 'diagnostic' && report && (
        <section className="panel result-info">
          <h2>Recorded environment</h2>
          <Facts
            items={[
              ['Model', text(model.tag) || null],
              ['SHA-256 digest', <code>{text(model.digest) || '—'}</code>],
              ['Ollama', text(checks.version) || null],
              ['GPU', text(gpu.name) || null],
              ['Driver', text(gpu.driver) || null],
              ['Context requested', fmt(number(model.context))],
              ['Diagnostic qualification', run.status === 'succeeded' && report.ok === true ? 'Passed' : 'Unqualified'],
              ['Initial residency', text(object(checks.before).residency) || null],
            ]}
          />
          <small>
            GPU placement comes from Ollama after each check. Device-wide measurements include other
            workloads.
          </small>
        </section>
      )}
      {!full && !pilot(suite) && suite !== 'phase_f' && <section className="panel comparison">
        <div className="bar">
          <h2>{tasks.length ? 'Task results' : 'Execution timeline'}</h2>
          <button className="link" onClick={() => inspect('run')}>
            Inspect {events.length} events
            <ArrowRight size={14} />
          </button>
        </div>
        {!!tasks.length && (
          <table>
            <thead>
              <tr>
                <th>Task</th>
                <th>Initial state</th>
                <th>First token</th>
                <th>Latency</th>
                <th>Tokens</th>
                <th>Placement</th>
                <th>Evaluation</th>
              </tr>
            </thead>
            <tbody>
              {tasks.map(({ seq, data: d }) => {
                const key = taskKey(d)
                const reading = events.findLast(
                  (e) => e.kind === 'resources' && e.data.when === 'after' && taskKey(e.data) === key,
                )
                const placement = text(object(reading?.data.provider).placement)
                return (
                  <tr key={seq}>
                    <th>
                      <button className="link" onClick={() => inspect(key)}>
                        {taskName(text(d.task))}{' '}
                        {adapter && ' · ' + text(d.arm)}
                        {(suite === 'qualification' || standardized(suite)) &&
                          ' · ' + text(d.arm) + ' · ' + fmt(number(d.repeat))}{' '}
                        <ArrowRight size={12} />
                      </button>
                    </th>
                    <td>{text(d.residency) || '—'}</td>
                    <td>{duration(number(d.first_token_ns))}</td>
                    <td>{duration(number(d.elapsed_ns))}</td>
                    <td>{fmt(number(d.total_tokens))}</td>
                    <td>{placement?.toUpperCase() || '—'}</td>
                    {evaluation(d, adapter)}
                  </tr>
                )
              })}
            </tbody>
          </table>
        )}
      </section>}
      {pilot(suite) && !study && (
        <button className="link" onClick={() => inspect('run')}>Inspect {events.length} events</button>
      )}
      {!!Object.keys(tools).length && (
        <section className="panel result-info">
          <div className="bar">
            <h2>Tool diagnostics</h2>
            <button className="link" onClick={() => inspect('prime/tools/1')}>
              Inspect tool chain
              <ArrowRight size={14} />
            </button>
          </div>
          <Facts
            items={[
              ['Proposals', Array.isArray(tools.proposals) ? tools.proposals.length : null],
              ['Tool steps', Array.isArray(tools.steps) ? tools.steps.length : null],
              ['Failure category', text(tools.failure_category) || null],
            ]}
          />
          <details>
            <summary>Recorded checks</summary>
            <RecordView data={tools} />
          </details>
        </section>
      )}
    </div>
  )
}
