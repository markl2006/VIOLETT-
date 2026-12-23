import { useEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { ArrowDownToLine, Clock, Radio } from 'lucide-react'
import { type Observation, type Run, pilot, running, standardized } from './agent'
import { armName as developmentArm } from './phaseF/profile'
import { armLabels, taskLabels } from './report'
import { duration, Facts, fmt, Select } from './shared'

export const text = (value: unknown) => (typeof value === 'string' ? value : '')
export const number = (value: unknown) => (typeof value === 'number' && Number.isFinite(value) ? value : null)
export function object(value: unknown): Record<string, unknown> {
  return value && typeof value === 'object' && !Array.isArray(value) ? (value as Record<string, unknown>) : {}
}
const label = (s: string) => s.charAt(0).toUpperCase() + s.slice(1).replaceAll('_', ' ')
export function taskName(name: string) {
  return Object.hasOwn(taskLabels, name) ? taskLabels[name as keyof typeof taskLabels] : label(name)
}
function armName(name: string) {
  return Object.hasOwn(armLabels, name) ? armLabels[name as keyof typeof armLabels] : label(name)
}
export function eventName({ kind, data }: Observation) {
  const title = kind === 'response' ? 'Final response' : kind === 'task_started' ? 'Task input' : label(kind)
  return [
    title,
    text(data.name),
    text(data.when),
    text(data.profile),
    (number(data.model_round) ?? 0) > 0 ? 'Round ' + data.model_round : '',
    data.lane === 'background' ? 'Background' : '',
  ]
    .filter(Boolean)
    .join(' · ')
}
export function taskKey(row: Record<string, unknown>) {
  if (!text(row.task)) return 'run'
  const key = [text(row.arm), text(row.task), number(row.repeat)].join('/')
  return text(row.mol_suite) ? text(row.mol_suite) + '/' + key : key
}
function display(key: string, value: unknown): ReactNode {
  if (value == null) return '—'
  if (typeof value === 'boolean') return value ? 'Yes' : 'No'
  if (typeof value === 'number') {
    if (key.endsWith('_ns')) return duration(value)
    if (key.endsWith('_pct')) return fmt(value) + '%'
    if (key.endsWith('_mib')) return fmt(value) + ' MiB'
    if (key.endsWith('_bytes')) return value >= 2 ** 20 ? fmt(value / 2 ** 30) + ' GiB' : fmt(value) + ' B'
    return fmt(value)
  }
  if (Array.isArray(value)) return value.map(text).join(', ') || 'None'
  return text(value) || '—'
}

const metricNames: Record<string, string> = {
  missing: 'Missing evidence',
  gpu_pct: 'GPU use',
  vram_mib: 'VRAM in use',
  input_bound_bytes: 'Input byte bound',
  background_bytes: 'Background size',
  tool_result_bytes: 'Tool result size',
  context_budget: 'Host context budget',
  context: 'Configured context',
  advertised_context: 'Advertised limit',
  thinking_capable: 'Thinking supported',
  thinking: 'Thinking requested',
  load_ns: 'Model load',
  prompt_eval_ns: 'Prompt processing',
  eval_ns: 'Decode',
  total_ns: 'Generation time',
  background_first_token_ns: 'Background first token',
  workflow_ns: 'Full workflow',
  planning_stages: 'Planning checks',
  evicted_blocks: 'Dropped context blocks',
  elapsed_ns: 'Elapsed',
  first_token_ns: 'First token',
  first_visible_ns: 'First visible token',
  tool_ns: 'Tools',
  retrieval_ns: 'Retrieval',
  verification_ns: 'Verification',
  cpu_pct: 'CPU',
  utilization_pct: 'GPU use',
  size_vram: 'Model VRAM (bytes)',
}
function fields(record: Record<string, unknown>, keys: string[]): [string, ReactNode][] {
  return keys
    .filter((k) => Object.hasOwn(record, k))
    .map((k) => [Object.hasOwn(metricNames, k) ? metricNames[k] : label(k), display(k, record[k])])
}
function ToolResult({ value }: { value: unknown }) {
  if (!text(value)) return null
  let result: Record<string, unknown>
  try {
    result = object(JSON.parse(text(value)))
  } catch {
    return <blockquote>{text(value)}</blockquote>
  }
  if (Array.isArray(result.notes))
    return (
      <>
        {result.notes.map((item, i) => {
          const record = object(item)
          return (
            <blockquote key={i}>
              {text(record.text)}
              <small>
                {text(record.source)}
                {record.truncated === true ? ' · truncated' : ''}
              </small>
            </blockquote>
          )
        })}
        {!result.notes.length && <p>No matching notes.</p>}
        {result.more === true && <p>Additional matches available.</p>}
      </>
    )
  if (number(result.result) != null) return <blockquote>Result · {fmt(number(result.result))}</blockquote>
  return <blockquote>{text(value)}</blockquote>
}
function EventBody({ event: { kind, data: d } }: { event: Observation }) {
  const gpu = object(d.gpu)
  const system = object(d.system)
  const provider = object(d.provider ?? d.ollama ?? d.before)
  const values = fields(d, [
    'suite',
    'commit',
    'tag',
    'digest',
    'version',
    'advertised_context',
    'quantization',
    'residency',
    kind === 'run_completed' && d.execution_status ? 'execution_status' : 'status',
    'failure_source',
    'failure_category',
    'family',
    'difficulty',
    'missing',
    'gpu_pct',
    'vram_mib',
    'error',
    'policy',
    'repairs',
    'repair',
    'planning_stages',
    'evicted_blocks',
    'execution',
    'verified',
    'review_required',
    'correct',
    'tests',
    'completed',
    'failures',
    'errors',
    'skipped',
    'outcome',
    'cpu_pct',
    'first_token_ns',
    'first_visible_ns',
    'elapsed_ns',
    'workflow_ns',
    'background_first_token_ns',
    'total_ns',
    'load_ns',
    'prompt_eval_ns',
    'eval_ns',
    'input_tokens',
    'output_tokens',
    'total_tokens',
    'intermediate_tokens',
    'repair_tokens',
    'peak_context_tokens',
    'tool_calls',
    'unnecessary_calls',
    'tool_ns',
    'retrieval_ns',
    'verification_ns',
  ]).filter(([, v]) => v !== '—')
  if (kind === 'run_completed') {
    values.push(
      ...fields(object(d.outcomes), [
        'scheduled',
        'captured',
        'runtime_successes',
        'runtime_failures',
        'evaluation_misses',
      ]),
    )
  }
  if (d.background_first_token_ns != null) {
    for (const field of values) if (field[0] === 'Elapsed') field[0] = 'Foreground elapsed'
  } else if (d.workflow_ns === d.elapsed_ns) {
    const duplicate = values.findIndex(([key]) => key === 'Full workflow')
    if (duplicate !== -1) values.splice(duplicate, 1)
  }
  if (kind === 'generation_completed')
    for (const field of values) {
      if (field[0] === 'Elapsed') field[0] = 'Adapter elapsed'
      if (field[0] === 'Generation time') field[0] = 'Provider duration'
    }
  if (kind === 'error' && d.exception_type) values.push(...fields(d, ['exception_type', 'reason', 'message']))
  if (kind === 'model_identity') {
    values.push(...fields(d, ['context', 'thinking_capable', 'thinking_default', 'thinking']))
  }
  if (Object.keys(gpu).length)
    values.push(...fields(gpu, ['name', 'driver', 'utilization_pct', 'total_mib', 'free_mib']))
  if (Object.keys(system).length) values.push(...fields(system, ['total_bytes', 'available_bytes']))
  if (Object.keys(provider).length)
    values.push(...fields(provider, ['placement', 'residency', 'context_length', 'size_vram']))
  const scores = object(d.scores)
  const args = object(d.arguments)
  const context = Array.isArray(d.context) ? d.context.map(text).filter(Boolean) : []
  return (
    <>
      {d.restricted === true && <p>Text withheld by the benchmark.</p>}
      {text(d.prompt) && <blockquote>{text(d.prompt)}</blockquote>}
      {text(d.response) && <blockquote>{text(d.response)}</blockquote>}
      {kind === 'prompt_submitted' && (
        <details>
          <summary>Authorized context and tool access</summary>
          {context.map((s, i) => (
            <blockquote key={i}>{s}</blockquote>
          ))}
          {!context.length && <p>No additional context released.</p>}
          <Facts
            items={fields(d, [
              'tools',
              'context_budget',
              'input_bound_bytes',
              'background_bytes',
              'tool_result_bytes',
              'truncation_allowed',
            ])}
          />
        </details>
      )}
      {Object.keys(args).length > 0 && (
        <>
          <h4>Validated arguments</h4>
          <Facts items={fields(args, Object.keys(args))} />
        </>
      )}
      {Object.keys(scores).length > 0 && (
        <>
          <h4>Evaluation criteria</h4>
          <Facts items={fields(scores, Object.keys(scores))} />
        </>
      )}
      {kind === 'tool_executed' && d.arguments == null && <p>Arguments unavailable or withheld.</p>}
      {kind === 'tool_verified' &&
        (d.result != null ? <ToolResult value={d.result} /> : <p>Result text unavailable or withheld.</p>)}
      {!!values.length && <Facts items={values} />}
    </>
  )
}

function tone(event: Observation) {
  const { kind, data: d } = event
  if (
    kind === 'error' ||
    d.correct === false ||
    d.verified === false ||
    d.execution === false ||
    d.status === 'failed'
  )
    return 'bad'
  if (d.correct === true || d.verified === true || d.status === 'succeeded') return 'good'
  return ''
}

// Bound the number of DOM nodes even for a long compatibility log or sample stream.
export function Timeline({ events, follow = false }: { events: Observation[]; follow?: boolean }) {
  const [more, setMore] = useState(0)
  const last = useRef<HTMLLIElement>(null)
  const limit = 60 + more
  const hidden = Math.max(0, events.length - limit)
  useEffect(() => {
    if (follow) last.current?.scrollIntoView?.({ block: 'nearest' })
  }, [follow, events.at(-1)?.seq])
  if (!events.length) return <div className="empty">No events recorded.</div>
  return (
    <ol className="event-list">
      {hidden > 0 && (
        <li>
          <button className="link" onClick={() => setMore((n) => n + 60)}>
            Show earlier events · {hidden} hidden
          </button>
        </li>
      )}
      {events.slice(hidden).map((event) => (
        <li key={event.seq} ref={event === events.at(-1) ? last : null}>
          <div className="bar">
            <h3 className={tone(event)}>{eventName(event)}</h3>
            <time title={event.utc}>
              #{event.seq} · {event.utc.slice(11, 23)} UTC
            </time>
          </div>
          <EventBody event={event} />
        </li>
      ))}
    </ol>
  )
}

type Group = { name: string; subtitle: string; events: Observation[] }
function grouped(events: Observation[], phaseF: boolean) {
  const groups = new Map<string, Group>()
  for (const event of events) {
    const d = event.data
    const key = event.kind === 'system_sample' ? 'samples' : text(d.task) ? taskKey(d) : 'run'
    const arm = d.mol_suite === 'phase_1_adapter_mol_oracle' ? 'MoL oracle' :
      d.mol_suite === 'phase_1_adapter_mol_router' ? 'MoL router' : (phaseF ? developmentArm : armName)(text(d.arm))
    if (!groups.has(key))
      groups.set(key, {
        name: key === 'samples' ? 'System samples' : key === 'run' ? 'Run events' : taskName(text(d.task)),
        subtitle: text(d.task) ? arm + ' · Trial ' + number(d.repeat) : 'Workstation',
        events: [],
      })
    groups.get(key)!.events.push(event)
  }
  return groups
}

export function TraceInspector({
  run,
  events,
  initial,
  connected = false,
  execution,
}: {
  run: Run
  events: Observation[]
  initial?: string
  connected?: boolean
  execution?: string
}) {
  const phaseF = run.settings.suite === 'phase_f'
  const groups = useMemo(() => grouped(events, phaseF), [events, phaseF])
  const [choice, choose] = useState(initial ?? '')
  const [filter, select] = useState('')
  // A terminal worker error belongs to the run, even after a completed task.
  const latest = events.findLast((e) => text(e.data.task) || (e.kind === 'error' && text(e.data.exception_type)))
  const recent = latest ? taskKey(latest.data) : 'run'
  const key = groups.has(choice) ? choice : recent
  const current = groups.get(key)
  const following = running(run) && !choice
  const active = useRef<HTMLButtonElement>(null)
  useEffect(() => {
    active.current?.scrollIntoView?.({ block: 'nearest' })
  }, [key])
  const rows =
    current?.events.filter((e) => {
      if (filter === 'tools') return e.kind.startsWith('tool_')
      if (filter === 'model')
        return [
          'task_started',
          'profile_selected',
          'prompt_submitted',
          'generation_started',
          'generation_completed',
          'response',
        ].includes(e.kind)
      if (filter === 'evaluation') return ['error', 'evaluation', 'task_completed'].includes(e.kind)
      return true
    }) ?? []
  const finished = events.filter((e) => e.kind === 'task_completed' && e.data.scored === true).length
  const settings = run.settings
  const adapter = settings.suite === 'phase_1_adapter' || settings.suite === 'phase_1_adapter_full'
  const paired = phaseF || adapter
  const count = paired
    ? (number(events.findLast((e) => e.data.scored === true)?.data.total) ?? '—')
    : pilot(settings.suite)
      ? 902
      : settings.suite === 'diagnostic'
        ? 6
        : (standardized(settings.suite) ? 8 : settings.configuration === 'baseline' ? 49 : 63) *
          settings.repeats
  const progress = events.findLast((e) => e.kind === 'compatibility_progress')?.data
  return (
    <div className="split trace">
      <div className="timeline">
        <div className="bar">
          <h4>Execution order</h4>
          <small>
            {settings.suite === 'compatibility'
              ? fmt(number(progress?.tests ?? progress?.completed)) + ' tests'
              : finished + ' / ' + count + (pilot(settings.suite) || phaseF ? ' trials' : ' tasks')}
          </small>
        </div>
        <div className="attempts">
          {[...groups].map(([k, g]) => {
            const result = g.events.findLast((e) => e.kind === 'task_completed' || e.kind === 'error')
            const unknown = paired && ['inference_failure', 'missing_telemetry', 'infrastructure_interruption']
              .includes(text(result?.data.error))
            return (
              <button
                key={k}
                aria-current={k === key}
                ref={k === key ? active : null}
                onClick={() => {
                  choose(k)
                  select('')
                }}
              >
                <i className={'dot ' + (result ? tone(result) : 'muted')} />
                <span>
                  {g.name}
                  <small>{g.subtitle}</small>
                </span>
                <small>
                  {unknown ? 'Unknown' : result?.data.correct === true ||
                  ((paired || pilot(settings.suite)) && result?.data.status === 'succeeded')
                    ? 'Pass'
                    : result?.data.correct === false ||
                        ((paired || pilot(settings.suite)) && result?.data.status === 'failed')
                      ? 'Miss'
                      : g.events.length + ' events'}
                </small>
              </button>
            )
          })}
        </div>
      </div>
      <section className="detail">
        <div className="bar trace-head">
          <div>
            <h2>{current?.name ?? 'Waiting for events'}</h2>
            <small>
              {current?.subtitle} · {events.length} events in run
            </small>
          </div>
          <div className="actions">
            {running(run) && (
              <button className="link" aria-pressed={following} onClick={() => choose(following ? key : '')}>
                {following ? <Radio size={14} /> : <ArrowDownToLine size={14} />}
                {following ? (connected ? 'Following' : 'Paused') : 'Follow live'}
              </button>
            )}
            <Select label="Filter events" value={filter} onChange={select}>
              <option value="">All events</option>
              <option value="model">Model</option>
              <option value="tools">Tools</option>
              <option value="evaluation">Evaluation</option>
            </Select>
          </div>
        </div>
        <div className="detail-body" key={key + filter}>
          {key === 'run' && execution === 'completed' && run.status === 'failed' && (
            <p>
              Execution completed. The original Phase B event below counted unsuccessful turns as a benchmark
              failure.
            </p>
          )}
          {running(run) && !current ? (
            <div className="empty">
              <Clock size={18} />
              Waiting for the agent…
            </div>
          ) : (
            <Timeline events={rows} follow={following} />
          )}
        </div>
      </section>
    </div>
  )
}
