import { useState } from 'react'
import {
  ArrowUpRight,
  CalendarDays,
  CheckCheck,
  CircleCheck,
  Cpu,
  Layers,
  ListChecks,
  ScrollText,
  Timer,
  Wrench,
} from 'lucide-react'
import {
  armLabels,
  baselineTasks,
  heldoutTasks,
  median,
  outcome,
  taskLabels,
  type Report,
  type Row,
} from './report'
import {
  date,
  ExecutionStatus,
  duration,
  fmt,
  Mark,
  Notice,
  outcomeLabels,
  platform,
  Select,
  Status,
} from './shared'

type Props = { report: Report; inspect: (index: number) => void }
type Metric = 'elapsed_ns' | 'first_visible_ns' | 'first_token_ns'

function Latency({ rows, inspect }: { rows: Row[]; inspect: Props['inspect'] }) {
  const [metric, setMetric] = useState<Metric>('elapsed_ns')
  const [active, setActive] = useState<number | null>(null)
  const values = rows.map((r) => r[metric])
  const peak = Math.max(...values.map((v) => v ?? 0), 1)
  const unit = peak >= 1e9 ? 1e9 : peak >= 1e6 ? 1e6 : 1e3
  const step = 10 ** Math.floor(Math.log10(peak / 4))
  const max = Math.ceil(peak / (4 * step)) * step * 4
  const x = (i: number) => (rows.length === 1 ? 50 : (i * 100) / (rows.length - 1))
  const y = (n: number) => 100 - (n / max) * 100
  function nearest(target: HTMLInputElement, clientX: number) {
    const { left, width } = target.getBoundingClientRect()
    const i = Math.round(((clientX - left) / width) * (rows.length - 1))
    return Math.min(rows.length - 1, Math.max(0, i))
  }
  // Split at missing samples so the graph never interpolates over absent data.
  const segments: number[][] = []
  values.forEach((v, i) => {
    if (v == null) return
    if (values[i - 1] == null) segments.push([])
    segments[segments.length - 1].push(i)
  })
  const ticks = Math.min(6, rows.length - 1)
  const index = active ?? 0
  const row = rows[index]
  const current = values[index]
  return (
    <section className="panel chart">
      <div className="bar">
        <h2>Task latency</h2>
        <Select value={metric} label="Latency measure" onChange={(value) => setMetric(value as Metric)}>
          <option value="elapsed_ns">Total time</option>
          <option value="first_visible_ns">First visible</option>
          <option value="first_token_ns">First token</option>
        </Select>
      </div>
      {!segments.length ? (
        <div className="empty">No recorded samples</div>
      ) : (
        <div className="plot" role="group" aria-label="Latency by task in execution order">
          {[0, 1, 2, 3, 4].map((i) => (
            <div className="gridline" key={i} style={{ top: i * 25 + '%' }}>
              <span>
                {fmt((max * (4 - i)) / (4 * unit))} {unit === 1e9 ? 's' : unit === 1e6 ? 'ms' : 'µs'}
              </span>
            </div>
          ))}
          {Array.from({ length: ticks + 1 }, (_, i) => {
            const n = ticks ? Math.round((i * (rows.length - 1)) / ticks) : 0
            return (
              <span key={n} className="tick" style={{ left: x(n) + '%' }}>
                #{n + 1}
              </span>
            )
          })}
          <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
            <defs>
              <linearGradient id="shade" x1="0" x2="0" y1="0" y2="1">
                <stop stopColor="#a47aff" stopOpacity=".36" />
                <stop offset="1" stopColor="#9266ff" stopOpacity=".025" />
              </linearGradient>
            </defs>
            {segments.map((segment) => {
              const path = segment.map((i, j) => (j ? 'L' : 'M') + x(i) + ',' + y(values[i]!)).join(' ')
              return (
                <g key={segment[0]}>
                  <path d={path + ' V100 H' + x(segment[0]) + ' Z'} fill="url(#shade)" />
                  <path
                    d={path}
                    stroke="#b193ff"
                    strokeWidth="2"
                    fill="none"
                    strokeLinejoin="round"
                    vectorEffect="non-scaling-stroke"
                  />
                </g>
              )
            })}
          </svg>
          {segments
            .filter((s) => s.length === 1)
            .map(([i]) => (
              <span key={i} className="point" style={{ left: x(i) + '%', top: y(values[i]!) + '%' }} />
            ))}
          <input
            type="range"
            aria-label="Inspect task by number"
            min={1}
            max={Math.max(1, rows.length)}
            value={index + 1}
            onChange={(e) => setActive(Number(e.currentTarget.value) - 1)}
            onPointerMove={(e) => setActive(nearest(e.currentTarget, e.clientX))}
            onPointerLeave={() => setActive(null)}
            onBlur={() => setActive(null)}
            onFocus={() => setActive(index)}
            onClick={(e) => inspect(e.detail ? nearest(e.currentTarget, e.clientX) : index)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') inspect(index)
            }}
          />
          {active != null && row && (
            <div className="cursor" style={{ left: x(index) + '%' }}>
              {current != null && <span className="point" style={{ top: y(current) + '%' }} />}
              <div className={'tooltip' + (x(index) > 50 ? ' flip' : '')}>
                <strong>
                  #{index + 1} · {taskLabels[row.task]}
                </strong>
                {armLabels[row.arm]} · Trial {row.repeat}
                <b>{duration(current)}</b>
              </div>
            </div>
          )}
        </div>
      )}
    </section>
  )
}

function Environment({ report, details }: { report: Report; details: () => void }) {
  const { gpu_before: gpu, model, version } = report.checks
  const used = gpu ? gpu.total_mib - gpu.free_mib : null
  return (
    <section className="panel environment">
      <div className="bar">
        <h2>Environment</h2>
        <button className="link" onClick={details}>
          Run details <ArrowUpRight size={14} />
        </button>
      </div>
      <div className="gpu">
        <Cpu size={17} />
        {gpu?.name ?? 'No GPU recorded'}
      </div>
      {gpu && (
        <>
          <div className="usage">
            <span>VRAM in use</span>
            {fmt(used)} / {fmt(gpu.total_mib)} MiB
          </div>
          <meter aria-label="Initial VRAM in use" min={0} max={gpu.total_mib} value={used!} />
        </>
      )}
      <div className="env-grid">
        <span>
          GPU utilization<b>{gpu?.utilization_pct == null ? '—' : gpu.utilization_pct + '%'}</b>
        </span>
        <span>
          Context<b>{fmt(model?.context)}</b>
        </span>
        <span>
          Ollama<b>{version ?? '—'}</b>
        </span>
      </div>
      <small>
        Initial snapshot · {platform(report.platform)} ·{' '}
        {report.scope === 'injected' ? 'Simulated' : 'Recorded'}
      </small>
    </section>
  )
}

export function TaskMatrix({ report, inspect }: Props) {
  const [trial, setTrial] = useState(1)
  const tasks = report.suite === 'heldout' ? heldoutTasks : baselineTasks
  const outcomes = report.rows.filter((r) => r.repeat === trial).map(outcome)
  return (
    <section className={'panel matrix ' + (report.suite ?? 'baseline')}>
      <div className="bar">
        <h2>Task outcomes</h2>
        <div className="legend">
          {Array.from(new Set(outcomes))
            .sort()
            .map((o) => (
              <span key={o} className={o}>
                <i className="dot" />
                {outcomes.filter((v) => v === o).length} {outcomeLabels[o]}
              </span>
            ))}
        </div>
        {report.repeats > 1 && (
          <Select label="Trial" value={trial} onChange={(v) => setTrial(Number(v))}>
            {Array.from({ length: report.repeats }, (_, i) => (
              <option key={i} value={i + 1}>
                Trial {i + 1}
              </option>
            ))}
          </Select>
        )}
      </div>
      <table>
        <thead>
          <tr>
            <th>Configuration</th>
            {tasks.map((t) => (
              <th key={t}>{t === 'recall' ? 'Recall' : taskLabels[t]}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {report.arms.map((arm) => (
            <tr key={arm}>
              <th>{armLabels[arm]}</th>
              {tasks.map((t) => {
                const i = report.rows.findIndex((r) => r.arm === arm && r.repeat === trial && r.task === t)
                if (i === -1) return <td key={t}>—</td>
                const result = outcome(report.rows[i])
                const label = [armLabels[arm], taskLabels[t], outcomeLabels[result]].join(' · ')
                return (
                  <td key={t}>
                    <button className="cell" title={label} aria-label={label} onClick={() => inspect(i)}>
                      <Mark value={result} />
                    </button>
                  </td>
                )
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  )
}

export function Dashboard({
  report,
  inspect,
  details,
  execution,
}: Props & { details: () => void; execution?: string }) {
  const { rows, checks } = report
  const success = rows.filter((row) => row.status === 'succeeded')
  const misses = rows.filter((row) => ['miss', 'unsupported'].includes(outcome(row))).length
  const graded = rows.filter((row) => row.answer_correct != null)
  const calls = rows.reduce((sum, r) => sum + r.verified_calls.length, 0)
  const stats = [
    {
      Icon: CircleCheck,
      label: 'Runtime success',
      value: success.length,
      total: rows.length,
      hint: 'Completed turns regardless of evaluation',
    },
    {
      Icon: ListChecks,
      label: 'Correct answers',
      value: graded.filter((r) => r.answer_correct).length,
      total: graded.length,
      hint: 'Only turns graded for answer correctness count here.',
    },
    { Icon: Wrench, label: 'Verified calls', value: calls, hint: 'Tool receipts recorded across all tasks' },
    {
      Icon: Timer,
      label: 'Median latency',
      value: duration(median(success.map((r) => r.elapsed_ns))),
      hint: 'Total turn time across successful attempts',
    },
  ]
  return (
    <div className="page">
      <div className="title">
        <h1>{report.suite === 'heldout' ? 'Held-out qualification' : 'Cognitive qualification'}</h1>
        <span className="chip muted">
          {report.scope === 'injected' ? 'Offline simulation' : execution ? 'Live inference' : 'Imported inference'}
        </span>
        {execution ? <ExecutionStatus status={execution} /> : <Status complete={report.complete} />}
      </div>
      <div className="subtitle">
        <span>
          <Layers />
          {checks.model?.tag ?? 'Model unavailable'}
        </span>
        <span>
          <CalendarDays />
          {date(report.utc)}
        </span>
        <span>
          <CheckCheck />
          {report.suite === 'heldout' ? 'Held-out' : 'Baseline'} · {report.arms.length} configurations ·{' '}
          {report.repeats} {report.repeats === 1 ? 'trial' : 'trials'}
        </span>
      </div>
      <Notice report={report} />
      {!rows.length ? (
        <div className="panel empty">
          <ScrollText />
          <h2>No tasks recorded</h2>
          <p>Inspect the environment checks and schedule error for this report.</p>
          <button className="secondary" onClick={details}>
            Run details
          </button>
        </div>
      ) : (
        <>
          {report.scheduled != null && (
            <div className="subtitle">
              <span>
                {rows.length} / {report.scheduled} tasks captured
              </span>
              <span>{rows.length - success.length} runtime failures</span>
              <span title="Includes unsupported answers on successful turns">{misses} evaluation misses</span>
            </div>
          )}
          <section className="stats">
            {stats.map(({ Icon, label, value, total, hint }) => (
              <div className="panel stat" key={label} title={hint}>
                <span>
                  <Icon size={16} />
                  {label}
                </span>
                <strong>
                  {total === 0 ? '—' : value}
                  {!!total && <small> / {total}</small>}
                </strong>
              </div>
            ))}
          </section>
          <div className="overview">
            <Latency rows={rows} inspect={inspect} />
            <Environment report={report} details={details} />
          </div>
          <TaskMatrix report={report} inspect={inspect} />
        </>
      )}
    </div>
  )
}
