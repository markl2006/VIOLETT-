import { useEffect, useRef, useState } from 'react'
import { ClipboardCheck, Square, X } from 'lucide-react'
import { running, standardized, type Agent, type Health, type Settings } from './agent'
import type { Entry } from './library'
import { ReportSummary, stages } from './ReportSummary'

type Target = Pick<Health, 'commit' | 'digest' | 'model' | 'device'>
type Session = {
  target: Target
  step: number
  current?: string
  previous?: string
  group?: string
  issues: string[]
}
type Batch = ReturnType<typeof useTestReport>

function sessionFor({ device, commit, digest, model }: Health): Session {
  return { target: { device, commit, digest, model }, step: 0, issues: [] }
}

// The normal Agent poller owns the HTTP cursor and archiving. Only a receipt
// for our exact run can advance this queue. Never retry an ambiguous POST.
export function useTestReport(agent: Agent, entries: Entry[]) {
  const [session, setSession] = useState<Session | null>(null)
  const [notice, setNotice] = useState('')
  const dispatching = useRef(false)

  function begin() {
    if (agent.busy || agent.reporting || agent.updating || dispatching.current) return
    setNotice('')
    setSession(agent.health ? sessionFor(agent.health) : null)
    agent.setReporting(true)
    agent.reconnect()
  }

  function stop(reason: string) {
    agent.setReporting(false)
    setNotice(reason)
  }

  function cancel() {
    if (dispatching.current || agent.busy) return
    const run = agent.progress?.run
    const active = run && run.id === session?.current && running(run)
    if (active && agent.health && run.status === 'running') void agent.cancel()
    stop(active && !agent.health
      ? 'Queue stopped while disconnected. Windows may still be running the job. Check the Live inspector.'
      : active
        ? 'Queue stopped. Check the Live inspector for the final Windows job status.'
        : 'Queue stopped. Saved runs remain in History.')
  }

  useEffect(() => {
    if (!agent.reporting || dispatching.current || agent.busy) return
    if (!session) {
      if (!agent.checked) return
      if (agent.health) setSession(sessionFor(agent.health))
      else stop(agent.warning || 'Pair the Windows workstation in Tests, then run the report.')
      return
    }
    const { step, target, current, group, previous, issues } = session
    const stage = stages[step]
    if (current) {
      const p = agent.progress
      if (agent.cancelledReportRun === current) {
        stop('Queue stopped. Check the Live inspector for the final Windows job status.')
        return
      }
      if (!p || p.run.id !== current || p.removed) {
        stop('The active run changed or was removed. No more tests were submitted.')
        return
      }
      if (!p.archived) return
      if (p.batch !== (group ?? p.archived) || p.groupError) {
        stop(p.groupError || 'The run was saved separately. Check History before continuing.')
        return
      }
      const saved = entries.find((entry) => entry.id === p.archived)
      const digest = p.events[0]?.data.digest
      if (!saved || saved.batch !== p.batch || saved.remoteId !== current || saved.suite !== stage.key ||
          saved.commit !== target.commit || saved.digest !== digest || saved.model !== (digest ? target.model : null)) {
        stop('History could not confirm this report stage. Check the saved run before continuing.')
        return
      }
      const { run } = p
      const failed = run.status !== 'succeeded'
      const next = {
        ...session,
        step: step + 1,
        current: undefined,
        previous: current,
        group: p.batch,
        issues: failed ? [...issues, stage.label + ' · ' + (run.error || run.status)] : issues,
      }
      setSession(next)
      if (run.status === 'cancelled' || run.status === 'interrupted') {
        stop('Report interrupted. Remaining tests were not started.')
      } else if (failed && stage.suite === 'diagnostic') {
        stop('Qualification and Phase D require a passing hardware diagnostic.')
      } else if (next.step === stages.length) {
        agent.setReporting(false)
      } else {
        // Refresh after the receipt is durable. In particular the diagnostic
        // must unlock Landscape on this exact revision and model.
        agent.reconnect()
      }
      return
    }

    if (!agent.checked) return
    const h = agent.health
    if (!h) {
      // A connection error after an archive is recoverable. Wait for the
      // poller to recheck the same device and previous run before proceeding.
      if (previous && agent.warning) return
      stop(agent.warning || 'Reconnect the Windows workstation in Tests.')
      return
    }
    if (h.commit !== target.commit || h.digest !== target.digest || h.device !== target.device || h.model !== target.model) {
      stop('The workstation, checkout or approved model changed. Start a new report.')
      return
    }
    if ((h.latest && (!h.synced || running(h.latest))) || (previous && h.latest?.id !== previous) ||
        (agent.progress && !agent.progress.archived && !agent.progress.removed)) {
      stop('Another run is active, still syncing or has replaced the last report stage.')
      return
    }
    if (!h.contexts.includes(8192) || !h.suites.includes(stage.suite)) {
      stop(stage.label + ' is unavailable on this Agent. Later stages were not started.')
      return
    }
    if (stage.suite !== 'compatibility' && (!h.gpu || !h.ollama || h.error)) {
      stop('Check GPU and Ollama readiness in Tests. ' + (h.error ?? 'Device readings unavailable.'))
      return
    }
    if (standardized(stage.suite) && !(h.landscape?.v === 1 && h.landscape.ready)) {
      stop('Phase D is unavailable or the diagnostic no longer qualifies this checkout.')
      return
    }

    const settings: Settings = {
      suite: stage.suite,
      configuration: stage.key === 'heldout' ? 'heldout' : 'baseline',
      context: 8192,
      model: target.model,
      repeats: 1,
      seed: 313,
    }
    dispatching.current = true
    void agent.startReportRun(settings, { commit: target.commit, digest: target.digest }, group).then((run) => {
      dispatching.current = false
      if (!run) {
        stop(stage.label + ' could not be confirmed. Check the Live inspector before trying again.')
        return
      }
      setSession({ ...session, current: run.id })
    })
  }, [agent, entries, session])

  return {
    active: agent.reporting, agent, session, notice, entries, begin, cancel,
    dismiss: () => { setSession(null); setNotice('') },
  }
}

export function TestReport({ batch, disabled }: { batch: Batch; disabled: boolean }) {
  const { agent } = batch
  return (
    <button
      className="primary"
      disabled={disabled || batch.active || agent.updating || agent.busy || !agent.checked ||
        running(agent.health?.latest) || !!(agent.progress && !agent.progress.archived && !agent.progress.removed)}
      title="Windows checks, Qwen diagnostic, baseline, held-out and two Phase D smoke tests"
      onClick={batch.begin}
    >
      <ClipboardCheck size={15} />
      Run Tests &amp; Report
    </button>
  )
}

export function ReportProgress({ batch, open, viewGroup }: { batch: Batch; open: (id: string) => void; viewGroup?: (key: string) => void }) {
  const { session, notice, active, agent, entries } = batch
  if (!session && !notice && !active) return null
  const group = session?.group
  const step = session?.step ?? 0
  return (
    <section className="report-progress" aria-label="Test report">
      <div className="bar">
        <strong role="status">
          {active && !session ? 'Connecting to the Windows workstation…'
            : active ? (step + 1) + ' / ' + stages.length + ' · ' + stages[step].label
            : notice ? 'Test report stopped' : session?.issues.length ? 'Report finished with failures' : 'Test report saved'}
        </strong>
        {active ? (
          <button className="secondary danger" onClick={batch.cancel} disabled={agent.busy}>
            <Square size={13} /> Stop report
          </button>
        ) : (
          <button className="icon" aria-label="Dismiss test report" onClick={batch.dismiss}><X size={16} /></button>
        )}
      </div>
      {session && !viewGroup && <p>{session.target.model} · <code>{session.target.commit}</code> · <code>{session.target.digest}</code></p>}
      {active && <p>{agent.warning || 'Keep Lab open for the remaining stages. Follow the active job in Live inspector.'}</p>}
      {notice && <p className="warn">{notice} {agent.error}</p>}
      {session?.issues.map((issue) => <p key={issue} className="bad">{issue}</p>)}
      {group && !active && (viewGroup
        ? <button className="link" onClick={() => viewGroup(group)}>View report</button>
        : <ReportSummary group={group} entries={entries} open={(id) => { batch.dismiss(); open(id) }} />)}
    </section>
  )
}
