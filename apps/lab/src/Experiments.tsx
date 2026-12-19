import { useState } from 'react'
import type { Observation } from './agent'
import { Efficiency } from './Efficiency'
import { TaskMatrix } from './Dashboard'
import {
  armLabels,
  baselineTasks,
  heldoutTasks,
  scoreLabels,
  taskLabels,
  type Arm,
  type Task,
  type Report,
  type ScoreKey,
  type Summary,
} from './report'
import { duration, fmt, Notice, pct, Select } from './shared'

const measures = {
  elapsed_ns: 'Turn latency',
  first_visible_ns: 'First visible output',
  decode_tokens_per_second: 'Decode rate',
  max_prompt_fraction: 'Prompt usage',
  max_context_fraction: 'Context usage',
}

type Measure = keyof Summary['medians']
function formatMeasure(key: Measure, n: number | null) {
  if (n === null) return '—'
  if (key === 'decode_tokens_per_second') return fmt(n) + ' tok/s'
  return key.endsWith('_ns') ? duration(n) : pct(n)
}

export function Experiments({
  report,
  inspect,
  events,
}: {
  report: Report
  events?: Observation[]
  inspect: (index: number) => void
}) {
  const [measure, setMeasure] = useState<Measure>('elapsed_ns')
  const [task, setTask] = useState<Task | ''>('')
  const { arms, by_task } = report
  const tasks = report.suite === 'heldout' ? heldoutTasks : baselineTasks
  // The native validator requires every task summary for all seven arms, including empty groups.
  const summary = (arm: Arm) => (task && by_task ? by_task[arm][task]! : report.summary[arm])
  const max = Math.max(...arms.map((a) => summary(a).medians[measure] ?? 0))
  const keys = (Object.keys(scoreLabels) as ScoreKey[]).filter((k) => arms.some((a) => summary(a).scores[k]))
  const failures = new Set(arms.flatMap((a) => Object.keys(summary(a).failure_categories ?? {})))
  const metrics: [string, (s: Summary) => number | null | undefined][] = [
    ['Proposed calls', (s) => s.tools?.proposed],
    ['Executed calls', (s) => s.tools?.executed],
    ['Execution failures', (s) => s.tools?.execution_failed],
    ['Verified receipts', (s) => s.tools?.verified],
    ['Invalid calls', (s) => s.tools?.invalid],
    ['Reviewable turns', (s) => s.reviewable_turns],
    ['Max VRAM used (MiB)', (s) => s.sampled_resources?.max_device_used_mib],
    [
      'Min free RAM (GiB)',
      (s) => {
        const bytes = s.sampled_resources?.min_available_ram_bytes
        return bytes == null ? null : bytes / 2 ** 30
      },
    ],
  ]
  for (const code of failures)
    metrics.push([code.replaceAll('_', ' '), (s) => s.failure_categories?.[code] ?? 0])
  return (
    <div className="page">
      <div className="bar">
        <h1>Configuration comparison</h1>
        {by_task && (
          <Select label="Compare task" value={task} onChange={(v) => setTask(v as Task | '')}>
            <option value="">All tasks</option>
            {tasks.map((t) => (
              <option key={t} value={t}>
                {taskLabels[t]}
              </option>
            ))}
          </Select>
        )}
      </div>
      <p>
        {report.suite === 'heldout' ? 'Held-out' : 'Baseline'} ·{' '}
        {report.checks.model?.tag ?? 'Model unavailable'} · {report.repeats}{' '}
        {report.repeats === 1 ? 'trial' : 'trials'} · Schedule seed {report.seed}
      </p>
      <Notice report={report} />
      <section className="panel comparison">
        <div className="bar">
          <h2>Score breakdown</h2>
          <small>True / scored · All trials</small>
        </div>
        <table>
          <thead>
            <tr>
              <th>Metric</th>
              {arms.map((a) => (
                <th key={a}>{armLabels[a]}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            <tr>
              <th>Runtime success</th>
              {arms.map((a) => {
                const { succeeded, attempts } = summary(a)
                return (
                  <td key={a} className={succeeded < attempts ? 'bad' : ''}>
                    {attempts ? succeeded + ' / ' + attempts : '—'}
                  </td>
                )
              })}
            </tr>
            {keys.map((k) => (
              <tr key={k}>
                <th>{scoreLabels[k]}</th>
                {arms.map((a) => {
                  const { true: count, scored } = summary(a).scores[k] ?? { true: 0, scored: 0 }
                  const bad =
                    k === 'unsupported_answer' || k === 'incorrect_claim' ? count > 0 : count < scored
                  return (
                    <td
                      key={a}
                      className={!scored ? 'muted' : bad ? 'bad' : ''}
                      title={scored ? pct(count / scored) : 'Unscored'}
                    >
                      {scored ? count + ' / ' + scored : '—'}
                    </td>
                  )
                })}
              </tr>
            ))}
          </tbody>
        </table>
        <small>
          Only applicable scores count. Lower is better for unsupported answers and incorrect claims. A dash
          means unscored.
        </small>
      </section>
      <section className="panel bars">
        <div className="bar">
          <h2>Successful turn medians</h2>
          <Select value={measure} label="Performance measure" onChange={(v) => setMeasure(v as Measure)}>
            {Object.entries(measures).map(([k, label]) => (
              <option key={k} value={k}>
                {label}
              </option>
            ))}
          </Select>
        </div>
        {arms.map((a) => {
          const sample = summary(a).medians[measure]
          return (
            <div className="arm-bar" key={a}>
              <span>{armLabels[a]}</span>
              <div>
                <i style={{ width: (max && sample ? (100 * sample) / max : 0) + '%' }} />
              </div>
              <b>{formatMeasure(measure, sample)}</b>
            </div>
          )
        })}
      </section>
      {by_task && (
        <section className="panel comparison">
          <div className="bar">
            <h2>Tool activity and resources</h2>
            <small>{task ? taskLabels[task] : 'All tasks'} · All trials</small>
          </div>
          <table>
            <thead>
              <tr>
                <th>Metric</th>
                {arms.map((a) => (
                  <th key={a}>{armLabels[a]}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {metrics.map(([label, read]) => (
                <tr key={label}>
                  <th>{label}</th>
                  {arms.map((a) => (
                    <td key={a}>{fmt(read(summary(a)))}</td>
                  ))}
                </tr>
              ))}
            </tbody>
          </table>
          <small>Resource extrema come from before and after snapshots. The sampler can miss peaks.</small>
        </section>
      )}
      {events && <Efficiency events={events} arms={arms} task={task} />}
      {!task && <TaskMatrix report={report} inspect={inspect} />}
    </div>
  )
}
