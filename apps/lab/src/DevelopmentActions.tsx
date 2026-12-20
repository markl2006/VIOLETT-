import { Channel, invoke, isTauri } from '@tauri-apps/api/core'
import { CheckCircle2, CircleAlert, RefreshCw, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import type { Agent } from './agent'
import { running } from './agent'
import { TestReport, ReportProgress, type useTestReport } from './TestReport'
import './development-actions.css'

type Attempt = {
  id: string
  previous_mac: string
  previous_windows: string
  target: string
  model: string
  digest: string
  phase: 'preparing' | 'windows' | 'mac' | 'verified'
}
type Outcome = {
  status: 'success' | 'failure' | 'cancelled' | 'restarting' | 'partial' | 'unverified'
  message: string
  attempt?: Attempt | null
  windows?: string | null
}
type Startup = { managed: boolean; commit: string; outcome: Outcome | null }

function failure(error: unknown): Outcome {
  return {
    status: 'failure',
    message: typeof error === 'string' ? error : 'Could not verify the development installations. Check both launchers.',
  }
}

// Keep progress outside the page so switching views cannot dispatch another update.
export function useDevelopmentUpdate(ready: boolean) {
  const [mac, setMac] = useState<Startup | null>(null)
  const [outcome, setOutcome] = useState<Outcome | null>(null)
  const [step, setStep] = useState('')
  const [check, setCheck] = useState(0)
  const locked = useRef(false)

  useEffect(() => {
    if (!ready || !isTauri()) return
    let closed = false
    locked.current = true
    setStep('Checking the local installation…')
    void invoke<Startup>('development_startup')
      .then((startup) => {
        if (!closed) {
          setMac(startup)
          setOutcome(startup.outcome)
        }
      })
      .catch((error) => { if (!closed) setOutcome(failure(error)) })
      .finally(() => {
        if (!closed) {
          locked.current = false
          setStep('')
        }
      })
    return () => { closed = true }
  }, [ready, check])

  async function update() {
    if (locked.current) return
    locked.current = true
    setStep('Checking GitHub main…')
    setOutcome(null)
    try {
      const onProgress = new Channel<string>()
      onProgress.onmessage = (message) => { if (locked.current) setStep(message) }
      // The native command obtains the target, prompts for consent and rechecks
      // the exact SHA. No repository, credentials or command cross from the UI.
      const result = await invoke<Outcome>('update_everything', { onProgress })
      setOutcome(result)
      if (result.status === 'restarting') {
        setStep(result.message)
        return
      }
    } catch (error) {
      setOutcome(failure(error))
    }
    locked.current = false
    setStep('')
  }

  return { mac, step, outcome, update, recheck: () => setCheck((n) => n + 1), dismiss: () => setOutcome(null) }
}

function DeploymentResult({ mac, pc, outcome, recheck, dismiss, disabled }: {
  mac: Startup | null
  pc: Agent['health']
  outcome: Outcome | null
  recheck: () => void
  dismiss: () => void
  disabled: boolean
}) {
  const record = outcome?.attempt
  const changed = mac?.managed && pc && (mac.commit !== pc.commit ||
    (record && outcome.status === 'success' && (pc.digest !== record.digest || pc.model !== record.model)))
  const stale = changed && (!outcome || outcome.status === 'success')
  const result = stale
    ? { status: 'mismatch', message: 'The running revisions or approved model differ. Check both hosts before updating again.' }
    : outcome
  if (!result) return null
  const { status, message } = result
  const problem = ['mismatch', 'failure', 'partial', 'unverified'].includes(status)
  return (
    <div className={'dev-feedback ' + (problem ? 'bad' : status === 'success' ? 'good' : '')}
      role={problem ? 'alert' : 'status'}>
      {problem && <CircleAlert size={16} />}
      {status === 'success' && <CheckCircle2 size={16} />}
      <div className="dev-evidence">
        <b>{status.toUpperCase()}</b> · {message}
        {(record || changed) && (
          <details open={problem}>
            <summary>{record ? 'Deployment ' + record.id + ' · ' + record.phase : 'Running versions'}</summary>
            {record && <>
              <code>Target for both · {record.target}</code>
              <code>Previous Mac · {record.previous_mac}</code>
              <code>Previous Windows · {record.previous_windows}</code>
            </>}
            <code>Running Mac · {mac?.commit || 'unverified'}</code>
            {record && <code>Windows at verification · {outcome?.windows || 'unverified'}</code>}
            <code>Windows health · {pc?.commit ?? 'offline'}</code>
            {record && <code>Approved model · {record.model} · {record.digest}</code>}
          </details>
        )}
        {problem && record && record.phase !== 'verified' && (
          <button className="link" onClick={recheck} disabled={disabled}>Recheck deployment</button>
        )}
      </div>
      {outcome && <button className="icon" onClick={dismiss} aria-label="Dismiss update result"><X size={15} /></button>}
    </div>
  )
}

export function DevelopmentActions({ agent, batch, update, open, disabled }: {
  agent: Agent
  batch: ReturnType<typeof useTestReport>
  update: ReturnType<typeof useDevelopmentUpdate>
  open: (id: string) => void
  disabled: boolean
}) {
  const { mac, step, outcome } = update
  const pc = agent.health
  const blocked = batch.active || agent.busy || running(pc?.latest) || running(agent.progress?.run) ||
    !!(pc?.latest && !pc.synced && !agent.progress?.archived && !agent.progress?.removed)
  return (
    <section className="development-actions" aria-label="Development installations">
      <div className="panel dev-toolbar">
        <div className="dev-versions">
          <strong>Development</strong>
          <small>
            <span title={mac?.commit}>Mac {mac?.commit.slice(0, 8) || '· local'}</span>
            <span title={pc?.commit}>Windows {pc?.commit.slice(0, 8) || '· offline'}</span>
          </small>
        </div>
        <div className="actions">
          <button className="secondary" disabled={disabled || blocked || !!step}
            onClick={update.update}
            title={blocked ? 'Finish syncing the current work first' : 'Review GitHub main and confirm both development copies'}>
            <RefreshCw size={15} className={step ? 'dev-spin' : ''} />
            Update Everything
          </button>
          <TestReport batch={batch} disabled={disabled || !!step} />
        </div>
        {step ? (
          <div className="dev-feedback" role="status">{step}</div>
        ) : (
          <DeploymentResult mac={mac} pc={pc} outcome={outcome} recheck={update.recheck}
            dismiss={update.dismiss} disabled={disabled || blocked} />
        )}
      </div>
      {!step && <ReportProgress batch={batch} open={open} />}
    </section>
  )
}
