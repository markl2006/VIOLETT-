import { invoke } from '@tauri-apps/api/core'
import { useEffect, useState } from 'react'
import { ArrowDownToLine, CircleCheck, Monitor, RefreshCw, ShieldCheck, TriangleAlert } from 'lucide-react'
import { running, type Agent, type Health } from './agent'
import { date, Modal } from './shared'
import { updateSignal } from './AgentUpdates'
import './updates.css'

type Local = { version: string; configured: boolean }
type Release = {
  version: string
  notes: string
  published: string
  agent_protocol: number
  landscape: number
  token: string
}
type State =
  | { phase: 'idle' | 'checking' | 'current' | 'declined' }
  | { phase: 'available' | 'installing'; release: Release }
  | { phase: 'failed'; message: string }

// Startup reads only the installed app's local version and configuration.
export function useUpdateStatus(ready: boolean) {
  const [info, setInfo] = useState<Local | null>()
  const [attempt, retry] = useState(0)
  useEffect(() => {
    if (!ready) return
    let active = true
    invoke<Local>('update_status')
      .then((value) => {
        if (!active) return
        const valid =
          typeof value?.version === 'string' && value.version && typeof value.configured === 'boolean'
        setInfo(valid ? value : null)
      })
      .catch(() => {
        if (active) setInfo(null)
      })
    return () => {
      active = false
    }
  }, [ready, attempt])
  return {
    info,
    retry: () => {
      setInfo(undefined)
      retry((n) => n + 1)
    },
  }
}

function hold(agent: Agent, busy: boolean) {
  const { progress, health } = agent
  if (agent.updating) return 'Wait for the Windows agent update to finish before restarting Lab.'
  if (busy || agent.busy) return 'Wait for Lab to finish the current operation.'
  if (!agent.checked) return 'Checking for active work on Windows…'
  if (running(progress?.run) || running(health?.latest)) {
    return 'Wait for the Windows run to finish and sync before restarting.'
  }
  if ((progress && !progress.archived && !progress.removed) || (health?.latest && !health.synced)) {
    return 'Open Live inspector and let the latest run sync before restarting.'
  }
  return ''
}

function Compatibility({ release, health }: { release: Release; health: Health | null }) {
  const protocol = release.agent_protocol
  const landscape = release.landscape
  const issue = !health
    ? 'Compatibility unknown. Pair or reconnect in Tests to check the Windows agent.'
    : health.v !== protocol
      ? 'Protocol mismatch. The agent uses v' + health.v + '. Remote tests may be unavailable.'
      : health.landscape?.v !== landscape
        ? 'Landscape support differs. Remote benchmark presets may be unavailable.'
        : ''
  return (
    <div className="update-agent" aria-live="polite">
      <div className="bar">
        <h3>
          <Monitor size={15} /> Windows agent
        </h3>
        <small>
          Update expects protocol v{protocol} · Landscape v{landscape}
        </small>
      </div>
      <p className={issue ? 'warn' : 'good'}>
        {issue || 'The connected agent supports these protocol versions.'}
      </p>
      <small>This update changes only the Mac app. Update the Windows agent separately if needed.</small>
    </div>
  )
}

export function SoftwareUpdates({
  local,
  busy,
  agent,
  manageAgent,
  close,
}: {
  local: ReturnType<typeof useUpdateStatus>
  busy: boolean
  agent: Agent
  manageAgent: () => void
  close: () => void
}) {
  const { info } = local
  const [state, set] = useState<State>({ phase: 'idle' })
  const { phase } = state
  const release = 'release' in state ? state.release : null
  const blocked = hold(agent, busy)
  const installing = phase === 'installing'
  const pending = installing || phase === 'checking'

  async function check() {
    if (!info?.configured || pending) return
    set({ phase: 'checking' })
    try {
      const next = await invoke<Release | null>('check_update')
      if (next === null) return set({ phase: 'current' })
      if (
        typeof next?.token !== 'string' ||
        !next.token ||
        typeof next.version !== 'string' ||
        !next.version ||
        typeof next.notes !== 'string' ||
        typeof next.published !== 'string' ||
        !Number.isSafeInteger(next.agent_protocol) ||
        next.agent_protocol < 1 ||
        !Number.isSafeInteger(next.landscape) ||
        next.landscape < 1
      ) {
        set({ phase: 'failed', message: 'Incomplete update details. Check again later.' })
        return
      }
      set({ phase: 'available', release: next })
    } catch (error) {
      set({
        phase: 'failed',
        message: typeof error === 'string' ? error : 'Check your connection and try again.',
      })
    }
  }

  async function install() {
    if (!info?.configured || phase !== 'available' || !release || blocked) return
    set({ phase: 'installing', release })
    try {
      // Only the opaque token crosses back. Native code asks for confirmation
      // and restarts Lab on success. A normal return means the user declined.
      await invoke('install_update', { token: release.token })
      set({ phase: 'declined' })
    } catch (error) {
      set({
        phase: 'failed',
        message: typeof error === 'string' ? error : 'Installation failed. Check for updates again.',
      })
    }
  }

  const summary = {
    idle: 'Check manually for a signed Mac update.',
    checking: 'Checking for updates…',
    current: 'VIOLETT Lab is up to date.',
    available: 'Version ' + release?.version + ' is available.',
    installing: 'Confirm in the system dialog and keep Lab open until it restarts.',
    declined: 'Update canceled. Check again when you’re ready.',
    failed: 'Update unavailable.',
  }
  const Icon = phase === 'current' ? CircleCheck : release ? ArrowDownToLine : ShieldCheck
  return (
    <Modal title="Software Updates" close={close} locked={installing}>
      <div className="updates">
        <div className="update-summary" role="status" aria-atomic="true">
          <Icon size={24} aria-hidden />
          <div>
            <strong>VIOLETT Lab{info && ' · v' + info.version}</strong>
            <p>
              {info === undefined
                ? 'Reading the installed version…'
                : info === null
                  ? 'Could not read the installed version. Retry or reopen Lab.'
                  : !info.configured
                    ? 'Signed updates are disabled in this build. Install a trusted signed Mac release manually.'
                    : summary[phase]}
            </p>
          </div>
        </div>
        {state.phase === 'failed' && (
          <div className="notice" role="alert">
            <TriangleAlert size={16} /> {state.message}
          </div>
        )}
        {release && (
          <>
            <div className="bar">
              <h3 id="notes-title">Release notes</h3>
              {Number.isFinite(Date.parse(release.published)) && (
                <small>
                  <time dateTime={release.published}>{date(release.published)}</time>
                </small>
              )}
            </div>
            <pre aria-labelledby="notes-title" tabIndex={0}>
              {release.notes.trim() || 'No release notes supplied.'}
            </pre>
            <Compatibility release={release} health={agent.health} />
            <div role="status" aria-atomic="true" className="update-guard">
              {blocked && !installing ? (
                <span className="warn">{blocked}</span>
              ) : (
                'Save your edits first. Lab asks for confirmation and verifies the signature before installation.'
              )}
            </div>
          </>
        )}
        {(agent.health?.supervisor || agent.updating) && (
          <div className="bar supervisor-link">
            <span>
              Windows agent{agent.health?.supervisor && ' v' + agent.health.supervisor.version}
              {' · '}
              {updateSignal(agent) || 'Connected'}
            </span>
            <button className="link" onClick={manageAgent} disabled={pending}>
              Manage in Tests
            </button>
          </div>
        )}
        <div className="actions">
          {info === null ? (
            <button className="secondary" onClick={local.retry}>
              Retry
            </button>
          ) : (
            <button
              className={release ? 'secondary' : 'primary'}
              onClick={check}
              disabled={!info?.configured || pending}
            >
              <RefreshCw size={14} aria-hidden className={phase === 'checking' ? 'checking' : undefined} />
              Check for Updates
            </button>
          )}
          {release && (
            <button className="primary" onClick={install} disabled={pending || !!blocked}>
              <ArrowDownToLine size={15} aria-hidden /> {installing ? 'Updating…' : 'Update & Restart'}
            </button>
          )}
        </div>
      </div>
    </Modal>
  )
}
