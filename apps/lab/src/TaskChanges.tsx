import { useState } from 'react'
import { ChevronDown, ChevronRight } from 'lucide-react'
import { Evaluation } from './Inspector'
import type { Comparison, TaskDiff, Verdict } from './comparison'
import type { Selection } from './library'
import { armLabels, taskLabels, outcome, tokens, type Row } from './report'
import { duration, Facts, fmt, outcomeLabels, pct, Select } from './shared'

const verdicts = {
  regressed: 'Regressed',
  improved: 'Improved',
  unchanged: 'Unchanged',
  inconclusive: 'Inconclusive',
}

function Evidence({ side, source, row }: { side: string; source: Selection; row?: Row }) {
  const report = source.report!
  if (!row)
    return (
      <div>
        <h3>{side}</h3>
        <p>No corresponding turn</p>
      </div>
    )
  const restricted = report.suite === 'heldout'
  const events = source.remote?.events.filter(
    ({ data }) =>
      data.scored === true &&
      data.restricted !== true &&
      data.arm === row.arm &&
      data.task === row.task &&
      data.repeat === row.repeat,
  )
  return (
    <div>
      <h3>{side}</h3>
      <Facts
        items={[
          ['Elapsed', duration(row.elapsed_ns)],
          [
            'Input / output tokens',
            fmt(tokens(row, 'input_tokens')) + ' / ' + fmt(tokens(row, 'output_tokens')),
          ],
          ['Maximum context use', pct(row.max_context_fraction)],
          [
            'GPU use after turn',
            row.after.gpu.utilization_pct == null ? '—' : fmt(row.after.gpu.utilization_pct) + '%',
          ],
        ]}
      />
      {restricted && <p>Held-out text is withheld in Compare.</p>}
      <Evaluation
        report={report}
        row={restricted ? { ...row, review_text: undefined } : row}
        events={restricted ? [] : events}
      />
    </div>
  )
}

function TaskRow({
  item,
  baseline,
  candidate,
  comparable,
}: {
  item: TaskDiff
  baseline: Selection
  candidate: Selection
  comparable: boolean
}) {
  const [open, setOpen] = useState(false)
  const { arm, repeat, task, verdict, reason, baseline: a, candidate: b } = item
  const label = (row?: Row) => (row ? outcomeLabels[outcome(row)] : 'Missing')
  const delta =
    comparable && a?.status === 'succeeded' && b?.status === 'succeeded' ? b.elapsed_ns - a.elapsed_ns : null
  const Icon = open ? ChevronDown : ChevronRight
  return (
    <div className="task-diff">
      <button
        aria-expanded={open}
        aria-label={`${taskLabels[task]} ${armLabels[arm]} · Trial ${repeat} · ${label(a)} to ${label(b)} · ${verdicts[verdict]}`}
        onClick={() => setOpen(!open)}
      >
        <Icon size={15} />
        <span>
          {taskLabels[task]}
          <small>
            {armLabels[arm]} · Trial {repeat}
          </small>
        </span>
        <span>{label(a)}</span>
        <span>{label(b)}</span>
        <span>
          {delta == null ? '—' : (delta > 0 ? '+' : delta < 0 ? '−' : '') + duration(Math.abs(delta))}
        </span>
        <span className={'chip ' + verdict}>{verdicts[verdict]}</span>
      </button>
      {open && (
        <div className="diff-evidence">
          <h3>{reason}</h3>
          <div className="pair-columns">
            <Evidence side="Baseline" source={baseline} row={a} />
            <Evidence side="Candidate" source={candidate} row={b} />
          </div>
        </div>
      )}
    </div>
  )
}

export function TaskChanges({
  result,
  baseline,
  candidate,
}: {
  result: Comparison
  baseline: Selection
  candidate: Selection
}) {
  const [filter, setFilter] = useState('')
  const [task, setTask] = useState('')
  const { tasks, comparable } = result
  const subset = tasks.filter((t) => !task || t.task === task)
  const filtered = subset.filter((t) => !filter || t.verdict === filter)
  return (
    <section className="task-changes">
      <div className="bar">
        <div className="verdicts">
          <button aria-pressed={!filter} onClick={() => setFilter('')}>
            All {subset.length}
          </button>
          {(Object.keys(verdicts) as Verdict[]).map((v) => (
            <button key={v} className={v} aria-pressed={filter === v} onClick={() => setFilter(v)}>
              {verdicts[v]} {subset.filter((t) => t.verdict === v).length}
            </button>
          ))}
        </div>
        <Select label="Task name" value={task} onChange={setTask}>
          <option value="">All tasks</option>
          {[...new Set(tasks.map((t) => t.task))].map((t) => (
            <option key={t} value={t}>
              {taskLabels[t]}
            </option>
          ))}
        </Select>
      </div>
      <p>
        Expand a turn for both records. Runtime and applicable checks determine the verdict. Latency compares
        successful pairs only.
      </p>
      <div className="panel">
        <div className="diff-heading">
          <span />
          <span>Task</span>
          <span>Baseline</span>
          <span>Candidate</span>
          <span>Δ latency</span>
          <span>Verdict</span>
        </div>
        {filtered.length ? (
          filtered.map((item) => (
            <TaskRow
              key={item.key}
              item={item}
              baseline={baseline}
              candidate={candidate}
              comparable={comparable}
            />
          ))
        ) : (
          <p className="empty">No matching task observations</p>
        )}
      </div>
    </section>
  )
}
