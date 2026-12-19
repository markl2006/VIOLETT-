import { Channel, invoke, isTauri } from '@tauri-apps/api/core'
import { CheckCircle2, CircleAlert, RefreshCw, X } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import type { Agent } from './agent'
import { running } from './agent'
import { TestReport, ReportProgress, type useTestReport } from './TestReport'
import './development-actions.css'

type Outcome = { status: 'success' | 'failure' | 'cancelled' | 'restarting'; message: string }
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
  }, [ready])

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

  return { mac, step, outcome, update, dismiss: () => setOutcome(null) }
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
        ) : outcome && (
          <div className={'dev-feedback ' + (outcome.status === 'failure' ? 'bad' : outcome.status === 'success' ? 'good' : '')}
            role={outcome.status === 'failure' ? 'alert' : 'status'}>
            {outcome.status === 'failure' && <CircleAlert size={16} />}
            {outcome.status === 'success' && <CheckCircle2 size={16} />}
            <span><b>{outcome.status.toUpperCase()}</b> · {outcome.message}</span>
            <button className="icon" onClick={update.dismiss} aria-label="Dismiss update result"><X size={15} /></button>
          </div>
        )}
      </div>
      {!step && <ReportProgress batch={batch} open={open} />}
    </section>
  )
}
