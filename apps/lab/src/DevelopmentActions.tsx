import { Channel, invoke, isTauri } from '@tauri-apps/api/core'
import { ArrowUpRight, CheckCircle2, CircleAlert, GitBranch, RefreshCw, X } from 'lucide-react'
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
    message:
      typeof error === 'string'
        ? error
        : 'Could not verify the development installations. Check both launchers.',
  }
}

// Keep progress outside the page so switching views cannot dispatch another update.
export function useDevelopmentUpdate(ready: boolean) {
  const [mac, setMac] = useState<Startup | null>(null)
  const [outcome, setOutcome] = useState<Outcome | null>(null)
  const [step, setStep] = useState('')
  const [check, setCheck] = useState(0)
  const locked = useRef(false)
  const [main, setMain] = useState<{ sha: string; checked: Date }>()
  const [checking, setChecking] = useState(false)
  const [unavailable, setUnavailable] = useState(false)
  const request = useRef(0)

  // Read-only snapshot. Only the native updater may select and verify a target.
  async function checkMain() {
    if (locked.current || checking) return
    const token = ++request.current
    setChecking(true)
    setMain(undefined)
    setUnavailable(false)
    try {
      const sha = await invoke<string>('github_main')
      if (token === request.current) setMain({ sha, checked: new Date() })
    } catch {
      if (token === request.current) setUnavailable(true)
    } finally {
      if (token === request.current) setChecking(false)
    }
  }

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
      .catch((error) => {
        if (!closed) setOutcome(failure(error))
      })
      .finally(() => {
        if (!closed) {
          locked.current = false
          setStep('')
        }
      })
    return () => {
      closed = true
    }
  }, [ready, check])

  async function update() {
    if (locked.current) return
    ++request.current
    setChecking(false)
    setUnavailable(false)
    setMain(undefined)
    locked.current = true
    setStep('Checking GitHub main…')
    setOutcome(null)
    try {
      const onProgress = new Channel<string>()
      onProgress.onmessage = (message) => {
        if (locked.current) setStep(message)
      }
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

  return {
    mac,
    step,
    outcome,
    update,
    main,
    checking,
    unavailable,
    checkMain,
    recheck: () => setCheck((n) => n + 1),
    dismiss: () => setOutcome(null),
  }
}

function DeploymentResult({
  mac,
  pc,
  outcome,
  recheck,
  dismiss,
  disabled,
}: {
  mac: Startup | null
  pc: Agent['health']
  outcome: Outcome | null
  recheck: () => void
  dismiss: () => void
  disabled: boolean
}) {
  const record = outcome?.attempt
  const changed =
    mac?.managed &&
    pc &&
    (mac.commit !== pc.commit ||
      (record && outcome.status === 'success' && (pc.digest !== record.digest || pc.model !== record.model)))
  const stale = changed && (!outcome || outcome.status === 'success')
  const result = stale
    ? {
        status: 'mismatch',
        message: 'The running revisions or approved model differ. Check both hosts before updating again.',
      }
    : outcome
  if (!result) return null
  const { status, message } = result
  const problem = ['mismatch', 'failure', 'partial', 'unverified'].includes(status)
  return (
    <div
      className={'dev-feedback ' + (problem ? 'bad' : status === 'success' ? 'good' : '')}
      role={problem ? 'alert' : 'status'}
    >
      {problem && <CircleAlert size={16} />}
      {status === 'success' && <CheckCircle2 size={16} />}
      <div className="dev-evidence">
        <b>{status.toUpperCase()}</b> ·{' '}
        {status === 'success' && record ? 'Both hosts verified at ' + record.target.slice(0, 8) : message}
        {(record || changed) && (
          <details open={problem}>
            <summary>
              {record && !problem
                ? 'Verification details'
                : record
                  ? 'Deployment ' + record.id + ' · ' + record.phase
                  : 'Running versions'}
            </summary>
            {record && !problem && (
              <code>
                Deployment {record.id} · {record.phase}
              </code>
            )}
            {record && status === 'success' && <code>{message}</code>}
            {record && (
              <>
                <code>Target for both · {record.target}</code>
                <code>Previous Mac · {record.previous_mac}</code>
                <code>Previous Windows · {record.previous_windows}</code>
              </>
            )}
            <code>Running Mac · {mac?.commit || 'unverified'}</code>
            {record && <code>Windows at verification · {outcome?.windows || 'unverified'}</code>}
            <code>Windows health · {pc?.commit ?? 'offline'}</code>
            {record && (
              <code>
                Approved model · {record.model} · {record.digest}
              </code>
            )}
          </details>
        )}
        {problem && record && record.phase !== 'verified' && (
          <button className="link" onClick={recheck} disabled={disabled}>
            Recheck deployment
          </button>
        )}
      </div>
      {outcome && (
        <button className="icon" onClick={dismiss} aria-label="Dismiss update result">
          <X size={15} />
        </button>
      )}
    </div>
  )
}

type Update = ReturnType<typeof useDevelopmentUpdate>

export function RepositoryDetails({
  update,
  pc,
  browse,
}: {
  update: Update
  pc: Agent['health']
  browse: () => void
}) {
  return (
    <section className="panel repository-details" aria-label="GitHub repository">
      <div className="bar">
        <h2>markl2006/VIOLETT-</h2>
        <button className="link" onClick={browse}>
          Branches, PRs &amp; checks <ArrowUpRight size={14} />
        </button>
      </div>
      <p>
        Choose <b>Check for updates</b> to read GitHub main. Update Everything verifies the target again
        before deployment.
      </p>
      <dl>
        <dt>GitHub main</dt>
        <dd>
          <code>
            {update.main?.sha ??
              (update.checking ? 'Checking…' : update.unavailable ? 'Unavailable' : 'Unchecked')}
          </code>
        </dd>
        <dt>Mac {update.mac && !update.mac.managed ? '· manual build' : ''}</dt>
        <dd>
          <code>{update.mac?.commit || 'Unavailable'}</code>
        </dd>
        <dt>Windows</dt>
        <dd>
          <code>{pc?.commit || 'Unavailable'}</code>
        </dd>
      </dl>
    </section>
  )
}

function Revisions({ pc, update, missing }: { pc: Agent['health']; update: Update; missing: string }) {
  const { mac, main, checking, checkMain, unavailable, step } = update
  const match = mac?.commit && pc?.commit ? mac.commit === pc.commit : null
  const differs = main && ((mac?.commit && mac.commit !== main.sha) || (pc?.commit && pc.commit !== main.sha))
  return (
    <div className="dev-versions">
      <div>
        <h2>
          <GitBranch size={17} /> Development
        </h2>
        {match === null ? (
          <span className="chip muted">Sync unknown</span>
        ) : match ? (
          <span className="chip good">Revisions match</span>
        ) : (
          <span className="chip warn">Revisions differ</span>
        )}
      </div>
      <small>
        <span title={mac?.commit}>Mac {mac?.commit.slice(0, 8) || '· unverified'}</span>
        <span title={pc?.commit}>Windows {pc?.commit.slice(0, 8) || '· ' + missing}</span>
      </small>
      {!step && (
        <div className="main-status">
          <small role="status">
            {unavailable && 'GitHub unavailable'}
            {main && (
              <span title={'GitHub main · ' + main.sha + ' · ' + main.checked.toLocaleString()}>
                <span className={differs ? 'warn' : undefined}>
                  {differs ? 'Update available' : match ? 'Up to date' : 'Sync unverified'}
                </span>
                {' · '}
                {main.checked.toLocaleTimeString([], {
                  hour: '2-digit',
                  minute: '2-digit',
                  hourCycle: 'h23',
                })}
              </span>
            )}
          </small>
          <button
            className="link"
            onClick={checkMain}
            disabled={checking}
            title="Read the current revision of main from public GitHub"
          >
            {checking ? 'Checking GitHub…' : main || unavailable ? 'Check again' : 'Check for updates'}
          </button>
        </div>
      )}
    </div>
  )
}

export function DevelopmentActions({
  agent,
  pc,
  batch,
  update,
  open,
  disabled,
  viewGroup,
}: {
  agent: Agent
  pc: Agent['health']
  batch: ReturnType<typeof useTestReport>
  update: Update
  open: (id: string) => void
  disabled: boolean
  viewGroup?: (key: string) => void
}) {
  const { mac, step, outcome } = update
  const { health } = agent
  const blocked =
    batch.active ||
    agent.busy ||
    running(health?.latest) ||
    running(agent.progress?.run) ||
    !!(health?.latest && !health.synced && !agent.progress?.archived && !agent.progress?.removed)
  return (
    <section className="development-actions" aria-label="Development installations">
      <div className="panel dev-toolbar">
        <Revisions
          pc={pc}
          update={update}
          missing={health ? 'stale' : agent.checked ? 'offline' : 'checking'}
        />
        <div className="actions">
          <button
            className="secondary"
            disabled={disabled || blocked || !!step}
            onClick={update.update}
            title={
              blocked
                ? 'Finish syncing the current work first'
                : 'Review GitHub main and confirm both development copies'
            }
          >
            <RefreshCw size={15} className={step ? 'dev-spin' : ''} />
            Update Everything
          </button>
          <TestReport batch={batch} disabled={disabled || !!step} />
        </div>
        {step ? (
          <div className="dev-feedback" role="status">
            {step}
          </div>
        ) : (
          <DeploymentResult
            mac={mac}
            pc={pc}
            outcome={outcome}
            recheck={update.recheck}
            dismiss={update.dismiss}
            disabled={disabled || blocked}
          />
        )}
      </div>
      {!step && <ReportProgress batch={batch} open={open} viewGroup={viewGroup} />}
    </section>
  )
}
