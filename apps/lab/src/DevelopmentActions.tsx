import { Channel, invoke, isTauri } from '@tauri-apps/api/core'
import { ArrowUpRight, CheckCircle2, CircleAlert, GitBranch, RefreshCw, X } from 'lucide-react'
import { useCallback, useEffect, useRef, useState } from 'react'
import type { Agent } from './agent'
import { running } from './agent'
import { Facts } from './shared'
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
type Checkout = { head: string; newer: boolean; main: string | null; behind_main: boolean | null }
type Snapshot = { sha?: string; checkout?: Checkout | null; checked: Date }

export function revisionState(mac?: string, windows?: string, main?: string, checkout?: Checkout | null) {
  if (!mac || !main) return 'Offline / unknown'
  if (checkout?.newer) return 'Mac app out of date — rebuild'
  if (!windows) return 'Offline / unknown'
  if (mac === main) return windows === main ? 'Up to date' : 'Windows behind main'
  // A manual build can be ahead of main or on another branch. A cached ref
  // is evidence only if it matches the freshly read GitHub revision.
  if (checkout?.main === main && checkout.behind_main === false) return 'Offline / unknown'
  return windows === main ? 'Mac app out of date — rebuild' : 'Both hosts behind origin/main'
}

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
  // Undefined while startup is pending, null if the native check failed.
  const [mac, setMac] = useState<Startup | null>()
  const [outcome, setOutcome] = useState<Outcome | null>(null)
  const [step, setStep] = useState('')
  const [check, setCheck] = useState(0)
  const locked = useRef(false)
  const [main, setMain] = useState<Snapshot>()
  const [checking, setChecking] = useState(false)
  const request = useRef(0)

  // Read-only snapshot. Only the native updater may select and verify a target.
  const checkMain = useCallback(async () => {
    if (locked.current) return
    const token = ++request.current
    setChecking(true)
    setMain(undefined)
    const [sha, checkout] = await Promise.all([
      invoke<string>('github_main').catch(() => undefined),
      invoke<Checkout | null>('development_checkout').catch(() => null),
    ])
    if (token !== request.current) return
    setMain({ sha, checkout, checked: new Date() })
    setChecking(false)
  }, [])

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
        if (!closed) {
          setMac(null)
          setOutcome(failure(error))
        }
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

  async function update(refreshWindows: () => void) {
    if (locked.current) return
    ++request.current
    setChecking(false)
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
    refreshWindows()
    void checkMain()
  }

  return {
    mac,
    step,
    outcome,
    update,
    main,
    checking,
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
      <p>Update Everything rechecks main before deployment.</p>
      <Facts items={[
        ['GitHub main', <code>{update.main?.sha ?? (update.checking ? 'Checking…' : update.main ? 'Unavailable' : 'Unchecked')}</code>],
        [update.mac?.managed === false ? 'Mac · manual build' : 'Mac', <code>{update.mac?.commit || 'Unavailable'}</code>],
        ['Windows', <code>{pc?.commit || 'Unavailable'}</code>],
      ]} />
    </section>
  )
}

function Revisions({
  pc, update, missing, refreshWindows,
}: {
  pc: Agent['health']
  update: Update
  missing: string
  refreshWindows: () => void
}) {
  const { mac, main, checking, checkMain, step } = update
  useEffect(() => {
    // Check on first startup and whenever the dashboard card mounts again.
    if (mac !== undefined) void checkMain()
  }, [mac, checkMain])
  return (
    <div className="dev-versions">
      <div>
        <h2>
          <GitBranch size={17} /> Development
        </h2>
        {!step && (
          <button
            className="link"
            disabled={checking}
            onClick={() => {
              refreshWindows()
              void checkMain()
            }}
            title="Refresh the running revisions and GitHub main"
          >
            {checking ? 'Checking…' : main ? 'Check again' : 'Check for updates'}
          </button>
        )}
      </div>
      <details>
        <summary title="Show full revisions and last check">
          <span>Mac {mac?.commit.slice(0, 8) || '· unverified'}</span>
          <span>Windows {pc?.commit.slice(0, 8) || '· ' + missing}</span>
          <span>origin/main {main?.sha?.slice(0, 8) || (checking ? '…' : '—')}</span>
        </summary>
        <div className="dev-evidence">
          <code>Running Mac · {mac?.commit || 'unverified'}</code>
          {main?.checkout && <code>Mac checkout HEAD · {main.checkout.head}</code>}
          <code>Windows Agent · {pc?.commit || missing}</code>
          <code>origin/main · {main?.sha || (checking ? 'checking' : 'unavailable')}</code>
          {main && (
            <time dateTime={main.checked.toISOString()}>
              Last check · {main.checked.toLocaleString()}
            </time>
          )}
        </div>
      </details>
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
  // Reuse the health poller. Never interrupt an active run or a pending sync.
  const refreshWindows = () => {
    if (!blocked) agent.reconnect()
  }
  const windows = agent.checked ? pc : null
  const state = step || update.checking || !agent.checked
    ? 'Checking…'
    : revisionState(mac?.commit, windows?.commit, update.main?.sha, update.main?.checkout)
  const tone = state === 'Up to date' ? 'good'
    : state === 'Offline / unknown' || state === 'Checking…' ? 'muted' : 'warn'
  return (
    <section className="development-actions" aria-label="Development installations">
      <div className="panel dev-toolbar">
        <Revisions
          pc={windows}
          update={update}
          missing={!agent.checked ? 'checking' : health ? 'stale' : 'offline'}
          refreshWindows={refreshWindows}
        />
        <div className="actions">
          <span className={'chip ' + tone} role="status">
            <span className="dot" />{state}
          </span>
          <button
            className="secondary"
            disabled={disabled || blocked || !!step}
            onClick={() => update.update(refreshWindows)}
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
            mac={mac ?? null}
            pc={windows}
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
