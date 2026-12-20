import { type Observation, type Run } from '../agent'
import { duration, fmt } from '../shared'
import { armName, familyName } from './profile'

export function TrialProgress({ run, events }: { run: Run; events: Observation[] }) {
  const scored = events.filter((e) => e.kind === 'task_completed' && e.data.scored === true)
  const latest = events.findLast((e) => e.data.scored === true)
  const d = latest?.data
  const total = typeof d?.total === 'number' ? d.total : null
  const done = scored.length
  const left = total == null ? null : Math.max(0, total - done)
  const errors = scored.filter((e) => e.data.status === 'failed').length
  const missing = scored.filter((e) => e.data.missing === true).length
  // Both endpoints are server timestamps. Do not count time on a disconnected
  // Mac as fresh progress or restart the clock when this view is reopened.
  const start = Date.parse(run.utc)
  const interval = (utc?: string) => {
    const ms = Date.parse(utc ?? '') - start
    return ms >= 0 ? ms : null
  }
  const elapsed = interval(events.at(-1)?.utc)
  const measured = interval(scored.at(-1)?.utc)
  const rate = measured && done ? done * 60_000 / measured : null
  const stage = run.status === 'cancelling' ? 'Cancelling'
    : !latest ? 'Preflight and warm-up'
      : left === 0 ? 'Preparing results' : 'Evaluating'
  return (
    <div className="trial-progress">
      <small>
        <strong>{stage}</strong>
        {latest?.kind === 'task_completed' && ' · Last trial'}
        {typeof d?.family === 'string' && ' · ' + familyName(d.family)}
        {typeof d?.arm === 'string' && ' · ' + armName(d.arm)}
        {' · '}{done} complete{left != null && ' · ' + left + ' remaining'}
      </small>
      {total != null && total > 0 && (
        <meter aria-label="Phase F trials completed" min={0} max={total} value={done} />
      )}
      <small>
        {duration(elapsed == null ? null : elapsed * 1e6)} elapsed at last event
        {rate != null && ' · ' + fmt(rate) + ' trials/min'}
        {rate && left != null && left > 0 && done >= 3 && run.status === 'running'
          ? ' · About ' + Math.ceil(left / rate) + ' min left at this rate' : ''}
        {' · '}{errors} failed or unscored · {missing} with missing evidence
      </small>
    </div>
  )
}
