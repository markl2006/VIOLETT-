import { useEffect, useState } from 'react'
import { ChevronRight, Monitor } from 'lucide-react'
import { running, standardized, suites, type Agent, type Health, type Run } from './agent'
import './workstation.css'

type Connection = Pick<Agent, 'health' | 'observedAt' | 'checked' | 'warning' | 'progress'>
type Props = { agent: Connection; manage: () => void; monitor: () => void }

// Expire a frozen response after three normal health intervals, without polling the agent.
const maxAge = 12_000
export function useFreshHealth({
  health,
  observedAt,
  warning,
}: Pick<Agent, 'health' | 'observedAt' | 'warning'>) {
  const [expired, expire] = useState<number | null>(null)
  useEffect(() => {
    if (observedAt === null) return
    const delay = observedAt + maxAge - Date.now()
    if (delay > maxAge) return
    const timer = window.setTimeout(() => expire(observedAt), Math.max(0, delay))
    return () => window.clearTimeout(timer)
  }, [observedAt])
  const age = observedAt === null ? Infinity : Date.now() - observedAt
  return !warning && expired !== observedAt && age >= 0 && age < maxAge ? health : null
}

export function ObservationTime({ at, live }: { at: number | null; live: boolean }) {
  if (at === null || !Number.isFinite(at)) return null
  const observed = new Date(at)
  return (
    <time
      dateTime={observed.toISOString()}
      title={'Health received on this Mac · ' + observed.toLocaleString()}
    >
      {live
        ? 'Observed ' + observed.toLocaleTimeString([], { hourCycle: 'h23' })
        : 'Last seen ' + observed.toLocaleString()}
    </time>
  )
}

function readiness(ollama: Health['ollama']) {
  if (ollama?.residency === 'cold') return 'Not loaded'
  if (ollama?.residency === 'other_context') return 'Loaded at a different context'
  if (ollama?.residency === 'warm') {
    if (ollama.placement === 'gpu') return 'Loaded on GPU'
    if (ollama.placement === 'mixed') return 'Loaded on GPU and CPU'
    if (ollama.placement === 'cpu') return 'Loaded on CPU'
  }
  return 'Readiness unavailable'
}

function activity(run: Run | null, progress: Agent['progress']) {
  if (!run || !running(run)) return 'No active Lab run'
  if (run.status === 'cancelling') return 'Cancelling run'
  const suite = run.settings.suite
  if (suite === 'compatibility') return 'Compatibility test · no inference'
  // A partial event page can end in the middle of a generation that already finished.
  if (progress && progress.events.length === run.last_seq) {
    const event = progress.events.findLast((e) => e.kind !== 'system_sample')
    if (event?.kind === 'generation_started') return 'Inference in progress'
  }
  return suites[suite] + (standardized(suite) ? ' smoke test running' : ' running')
}

function memory(total: number, free: number, unit: number) {
  if (!(total > 0 && free >= 0 && free <= total)) return null
  return { used: (total - free) / unit, total: total / unit }
}

type Reading = number | { used: number; total: number } | null | undefined
function Metric({ label, reading }: { label: string; reading: Reading }) {
  const memory = typeof reading === 'object' && reading
  const value = memory ? memory.used : reading
  const max = memory ? memory.total : 100
  return (
    <div>
      <dt>{label}</dt>
      <dd>
        {typeof value === 'number' && value >= 0 && value <= max ? (
          <>
            {memory ? (
              <>
                {value.toFixed(1)} <small>/ {max.toFixed(1)} GiB</small>
              </>
            ) : (
              value + '%'
            )}
            <meter aria-label={label + ' usage'} value={value} max={max} />
          </>
        ) : (
          <span>Unavailable</span>
        )}
      </dd>
    </div>
  )
}

export function Workstation({ agent, manage, monitor }: Props) {
  const { health, observedAt, checked, warning, progress } = agent
  const live = useFreshHealth(agent)
  const status = live
    ? 'Connected'
    : health
      ? 'Stale readings'
      : !checked
        ? 'Checking connection…'
        : warning
          ? 'Disconnected'
          : 'Not paired'
  const latest = live?.latest
  const current =
    progress && progress.run.id === latest?.id && progress.run.last_seq >= latest.last_seq ? progress : null
  const run = latest?.status === 'running' && current ? current.run : (latest ?? null)
  const active = running(run)
  const gpu = live?.gpu
  const ram = live?.system
  return (
    <section className="panel workstation" aria-label="Windows workstation">
      <div className="station-heading">
        <h2>
          <Monitor size={18} />
          {gpu?.name || 'Windows workstation'}
        </h2>
        <span role="status" className={live ? 'good' : checked ? 'warn' : 'muted'}>
          <i className="dot" />
          {status}
        </span>
        <ObservationTime at={observedAt} live={!!live} />
      </div>
      {live && (
        <dl>
          <Metric label="GPU" reading={gpu?.utilization_pct} />
          <Metric label="VRAM" reading={gpu && memory(gpu.total_mib, gpu.free_mib, 1024)} />
          <Metric label="CPU" reading={live.cpu_pct} />
          <Metric label="RAM" reading={ram && memory(ram.total_bytes, ram.available_bytes, 2 ** 30)} />
        </dl>
      )}
      {live ? (
        <div className="station-info">
          <span>
            <b>{live.model}</b> · {readiness(live.ollama)}
          </span>
          <span>{activity(run, current)}</span>
          <button className="link" onClick={active ? monitor : manage}>
            {active ? 'Monitor run' : 'Workstation details'}
            <ChevronRight size={15} />
          </button>
        </div>
      ) : (
        checked && (
          <div className="station-info">
            {warning || health
              ? 'Live readings unavailable. Check the Windows agent and Tailscale.'
              : 'Pair your Windows agent to see live readings.'}
            <button className="link" onClick={manage}>
              {warning || health ? 'Check connection' : 'Pair workstation'}
              <ChevronRight size={15} />
            </button>
          </div>
        )
      )}
    </section>
  )
}
