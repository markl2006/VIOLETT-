import { useEffect, useRef, useState } from 'react'
import { ArrowRight, CheckCheck, ChevronLeft, ChevronRight, Info, Search, X } from 'lucide-react'
import type { Observation } from './agent'
import { Timeline, text } from './Trace'
import { example } from './library'
import { DiagnosticsView } from './Diagnostics'
import {
  armLabels,
  conversationThreads,
  heldoutPromptHash,
  outcome,
  scoreLabels,
  taskCondition,
  taskLabels,
  tokens,
  type Report,
  type Row,
  type ScoreKey,
  type Snapshot,
} from './report'
import { duration, Facts, fmt, Mark, Notice, outcomeLabels, pct, RecordView, Select } from './shared'

const sections = ['Evaluation', 'Timeline', 'Diagnostics', 'Performance', 'Resources', 'Task JSON']
const scores = Object.keys(scoreLabels) as ScoreKey[]

export function Evaluation({
  row,
  report,
  inspect,
  events,
}: {
  events?: Observation[]
  row: Row
  report: Report
  inspect?: (index: number) => void
}) {
  const response = text(events?.find((e) => e.kind === 'response')?.data.response) || row.review_text
  const prompt = text(events?.find((e) => e.kind === 'task_started')?.data.prompt)
  const thread = conversationThreads.find((group) => group.includes(row.task))
  const related = report.rows.flatMap((r, i) =>
    r !== row && r.arm === row.arm && r.repeat === row.repeat && thread?.includes(r.task) ? [i] : [],
  )
  const knownRubric =
    report.prompts_sha256 === (report.suite === 'heldout' ? heldoutPromptHash : example.report.prompts_sha256)
  const applicable = scores.filter((s) => row[s] != null)
  return (
    <>
      <div className="notice neutral">
        <Info size={15} />
        {!events
          ? 'This report has no prompt trace, retrieved text or raw tool arguments.'
          : inspect
            ? 'See Timeline for released prompts, context, checks and timing. Restricted text is withheld.'
            : 'Only text released by the benchmark is shown.'}
      </div>
      <div className="evidence">
        {prompt && (
          <>
            <h3>Input prompt</h3>
            <blockquote>{prompt}</blockquote>
          </>
        )}
        <h3>Scoring condition</h3>
        <p>
          {knownRubric
            ? taskCondition(row)
            : 'No matching rubric for this prompt set. See the recorded scores below.'}
        </p>
        <div className="bar">
          <h3>Model response</h3>
          <div className="actions">
            {inspect &&
              related.map((other) => (
                <button key={other} className="link" onClick={() => inspect(other)}>
                  {thread?.length === 2 ? 'View paired turn' : taskLabels[report.rows[other].task]}{' '}
                  <ArrowRight size={13} />
                </button>
              ))}
          </div>
        </div>
        {response != null ? (
          <blockquote>{response}</blockquote>
        ) : (
          <p>{events ? 'Response unavailable or withheld.' : 'No response text recorded.'}</p>
        )}
      </div>
      <div className="evidence">
        <h3>Evaluation</h3>
        <Facts
          items={[
            ['Runtime', <span className={row.status === 'succeeded' ? 'good' : 'bad'}>{row.status}</span>],
            ...(row.error ? [['Error', <code>{row.error}</code>] as [string, React.ReactNode]] : []),
            ...(row.diagnostics?.failure_category
              ? [
                  ['Failure category', <code className="bad">{row.diagnostics.failure_category}</code>] as [
                    string,
                    React.ReactNode,
                  ],
                ]
              : []),
            ...(row.diagnostics?.failure_code && row.diagnostics.failure_code !== row.error
              ? [
                  ['Diagnostic code', <code>{row.diagnostics.failure_code}</code>] as [
                    string,
                    React.ReactNode,
                  ],
                ]
              : []),
            ...applicable.map((s): [string, React.ReactNode] => {
              const negative = s === 'unsupported_answer' || s === 'incorrect_claim'
              return [
                scoreLabels[s],
                <span className={row[s] !== negative ? 'good' : 'bad'}>
                  {negative ? (row[s] ? 'Detected' : 'Not detected') : row[s] ? 'Passed' : 'Missed'}
                </span>,
              ]
            }),
          ]}
        />
        {!applicable.length && <p>No automated scores recorded.</p>}
        {thread && row.review_text != null && <p>Conversational quality requires human review.</p>}
        {row.task === 'board' && row.arm !== 'bare' && (
          <p>Only tool selection is scored. The board summary has no automatic truth label.</p>
        )}
      </div>
      <div className="evidence">
        <h3>Tool verification</h3>
        {row.verified_calls.map((call, i) => (
          <div className="receipt" key={i}>
            <span>{i + 1}</span>
            <code>{call}</code>
            <CheckCheck size={16} /> Verified receipt
          </div>
        ))}
        {!row.verified_calls.length && <p>No verified tool calls recorded.</p>}
        <Facts
          items={[
            ['Invalid calls', row.invalid_calls],
            ['Policy', row.policy],
            ['Procedure hint', row.procedure_used ? 'Present' : 'Absent'],
            ['Repairs', row.repairs],
          ]}
        />
      </div>
    </>
  )
}

function Performance({ row }: { row: Row }) {
  return (
    <>
      <div className="evidence">
        <h3>Turn timing</h3>
        <Facts
          items={[
            ['Started (UTC)', row.utc],
            ['First token', duration(row.first_token_ns)],
            ['First visible output', duration(row.first_visible_ns)],
            ['Elapsed', duration(row.elapsed_ns)],
            ['Decode rate (tokens/s)', fmt(row.decode_tokens_per_second)],
            [
              'Input / output tokens',
              fmt(tokens(row, 'input_tokens')) + ' / ' + fmt(tokens(row, 'output_tokens')),
            ],
            ['Maximum prompt usage', pct(row.max_prompt_fraction)],
            ['Maximum context usage', pct(row.max_context_fraction)],
          ]}
        />
      </div>
      <div className="evidence">
        <h3>Generation rounds</h3>
        {row.input_bounds.length ? (
          <table>
            <thead>
              <tr>
                {['#', 'Bound¹', 'In', 'Out', 'Decode', 'Total', 'Stop'].map((h) => (
                  <th key={h}>{h}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {row.input_bounds.map((bound, i) => {
                const r = row.rounds[i]
                return (
                  <tr key={i}>
                    <th>{i + 1}</th>
                    <td>{fmt(bound)}</td>
                    <td>{fmt(r?.input_tokens)}</td>
                    <td>{fmt(r?.output_tokens)}</td>
                    <td>{duration(r?.eval_ns)}</td>
                    <td>{duration(r?.duration_ns)}</td>
                    <td>{r?.reason ?? '—'}</td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        ) : (
          <p>No generation rounds recorded.</p>
        )}
        <small>
          ¹ Host input bound in bytes. In and Out are server token counts. A dash indicates missing data.
        </small>
      </div>
      <div className="evidence">
        <h3>Turn budget</h3>
        <Facts items={Object.entries(row.budget).map(([k, v]) => [k.replaceAll('_', ' '), fmt(v)])} />
      </div>
    </>
  )
}

function Resources({ row }: { row: Row }) {
  const fields: [string, (s: Snapshot) => string][] = [
    ['GPU utilization', (s) => (s.gpu.utilization_pct == null ? '—' : s.gpu.utilization_pct + '%')],
    ['Used VRAM (MiB)', (s) => fmt(s.gpu.total_mib - s.gpu.free_mib)],
    ['Total VRAM (MiB)', (s) => fmt(s.gpu.total_mib)],
    ['Used RAM (GiB)', (s) => fmt((s.system.total_bytes - s.system.available_bytes) / 2 ** 30)],
    ['Total RAM (GiB)', (s) => fmt(s.system.total_bytes / 2 ** 30)],
    ['Model size (GiB)', (s) => fmt(s.provider.size / 2 ** 30)],
    ['Model VRAM (GiB)', (s) => fmt(s.provider.size_vram / 2 ** 30)],
    ['Placement', (s) => s.provider.placement.toUpperCase()],
    ['Residency', (s) => s.provider.residency],
    ['Context length', (s) => fmt(s.provider.context_length)],
  ]
  return (
    <div className="evidence">
      <h3>{row.before.gpu.name}</h3>
      <p>
        Driver {row.before.gpu.driver} · System-wide snapshots can miss peaks. Model sizes are Ollama
        estimates.
      </p>
      <table>
        <thead>
          <tr>
            <th>Measurement</th>
            <th>Before</th>
            <th>After</th>
          </tr>
        </thead>
        <tbody>
          {fields.map(([label, read]) => (
            <tr key={label}>
              <th>{label}</th>
              <td>{read(row.before)}</td>
              <td>{read(row.after)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

export function Inspector({
  report,
  initial,
  onSelect,
  events,
}: {
  events?: Observation[]
  report: Report
  initial: number
  onSelect: (index: number) => void
}) {
  const [query, search] = useState('')
  const [arm, setArm] = useState('')
  const [out, setOut] = useState('')
  const [trial, setTrial] = useState('')
  const [section, setSection] = useState(sections[0])
  const active = useRef<HTMLButtonElement>(null)
  const { rows } = report
  const filtered: number[] = []
  rows.forEach((r, i) => {
    const text = [
      taskLabels[r.task],
      armLabels[r.arm],
      r.profile,
      r.task,
      r.error,
      r.diagnostics?.failure_category,
      ...r.verified_calls,
      ...(r.diagnostics?.proposals.map((p) => p.name) ?? []),
    ].join(' ')
    if (
      (!arm || r.arm === arm) &&
      (!out || outcome(r) === out) &&
      (!trial || r.repeat === Number(trial)) &&
      text.toLowerCase().includes(query.trim().toLowerCase())
    )
      filtered.push(i)
  })
  const index = filtered.includes(initial) ? initial : filtered[0]
  const row = rows[index]
  const trace = events?.filter(
    (e) => row && e.data.arm === row.arm && e.data.repeat === row.repeat && e.data.task === row.task,
  )
  const position = filtered.indexOf(index)
  const clear = () => {
    search('')
    setArm('')
    setOut('')
    setTrial('')
  }
  useEffect(() => {
    active.current?.scrollIntoView?.({ block: 'nearest' })
  }, [index, arm, query, out, trial])

  return (
    <div className="inspector">
      <Notice report={report} />
      <div className="filters">
        <label className="search">
          <Search size={15} />
          <input
            aria-label="Search tasks"
            placeholder="Search tasks, tools, errors…"
            value={query}
            onChange={(e) => search(e.target.value)}
          />
          {query && (
            <button className="icon" onClick={() => search('')} aria-label="Clear search">
              <X size={14} />
            </button>
          )}
        </label>
        <Select value={arm} onChange={setArm} label="Configuration">
          <option value="">All configurations</option>
          {report.arms.map((a) => (
            <option value={a} key={a}>
              {armLabels[a]}
            </option>
          ))}
        </Select>
        <Select value={out} onChange={setOut} label="Outcome">
          <option value="">All outcomes</option>
          {Object.entries(outcomeLabels).map(([key, v]) => (
            <option key={key} value={key}>
              {v}
            </option>
          ))}
        </Select>
        {report.repeats > 1 && (
          <Select value={trial} onChange={setTrial} label="Trial">
            <option value="">All trials</option>
            {Array.from({ length: report.repeats }, (_, i) => (
              <option key={i} value={i + 1}>
                Trial {i + 1}
              </option>
            ))}
          </Select>
        )}
        {(query || arm || out || trial) && (
          <button className="link" onClick={clear}>
            Reset
          </button>
        )}
      </div>
      {row ? (
        <div className="split">
          <div className="timeline">
            <div className="bar">
              <h4>Execution order</h4>
              <small>
                {filtered.length} of {rows.length}
              </small>
            </div>
            <div className="attempts">
              {filtered.map((i) => {
                const item = rows[i]
                return (
                  <button
                    key={i}
                    aria-current={i === index}
                    onClick={() => onSelect(i)}
                    ref={i === index ? active : null}
                  >
                    <code>{String(i + 1).padStart(2, '0')}</code>
                    <span>
                      {taskLabels[item.task]}
                      <small>
                        {armLabels[item.arm]} · Trial {item.repeat}
                      </small>
                    </span>
                    <small>{duration(item.elapsed_ns)}</small>
                    <Mark value={outcome(item)} />
                  </button>
                )
              })}
            </div>
          </div>
          <section className="detail">
            <div className="detail-top">
              <div className="bar">
                <h1>{taskLabels[row.task]}</h1>
                <span className={'chip ' + outcome(row)}>{outcomeLabels[outcome(row)]}</span>
                <div className="spacer" />
                <button
                  className="icon"
                  aria-label="Previous task"
                  disabled={!position}
                  onClick={() => onSelect(filtered[position - 1])}
                >
                  <ChevronLeft size={17} />
                </button>
                <button
                  className="icon"
                  aria-label="Next task"
                  disabled={position === filtered.length - 1}
                  onClick={() => onSelect(filtered[position + 1])}
                >
                  <ChevronRight size={17} />
                </button>
              </div>
              <p>
                #{index + 1} · {armLabels[row.arm]} · Trial {row.repeat} · {row.profile || 'No mode recorded'}{' '}
                · {duration(row.elapsed_ns)}
              </p>
              <div className="tabs">
                {sections
                  .filter((s) => s !== 'Diagnostics' || row.diagnostics)
                  .filter((s) => s !== 'Timeline' || trace)
                  .map((s) => (
                    <button key={s} aria-pressed={s === section} onClick={() => setSection(s)}>
                      {s}
                    </button>
                  ))}
              </div>
            </div>
            <div className="detail-body" key={index + section}>
              {section === 'Evaluation' && (
                <Evaluation
                  row={row}
                  events={trace}
                  report={report}
                  inspect={(i) => {
                    if (!filtered.includes(i)) clear()
                    onSelect(i)
                  }}
                />
              )}
              {section === 'Diagnostics' && row.diagnostics && <DiagnosticsView trace={row.diagnostics} />}
              {section === 'Timeline' && trace && <Timeline events={trace} />}
              {section === 'Performance' && <Performance row={row} />}
              {section === 'Resources' && <Resources row={row} />}
              {section === 'Task JSON' && <RecordView data={row} />}
            </div>
          </section>
        </div>
      ) : (
        <div className="empty">
          {rows.length ? (
            <>
              No matching tasks
              <button className="link" onClick={clear}>
                Clear filters
              </button>
            </>
          ) : (
            'No tasks recorded.'
          )}
        </div>
      )}
    </div>
  )
}
