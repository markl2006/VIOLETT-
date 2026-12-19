import { invoke } from '@tauri-apps/api/core'
import { useRef, useState } from 'react'
import { ArrowDownToLine, ArrowUpRight, Laptop, Monitor, RefreshCw, ShieldCheck, TriangleAlert } from 'lucide-react'
import { AgentReleaseDetails, statusDescription } from './AgentUpdates'
import type { Agent, AgentRelease } from './agent'
import { date, Modal } from './shared'
import { updatePlan, useUpdateProgress, useUpdateStatus, validRelease, type Release } from './updatePlan'
import './updates.css'

type State =
  | { phase: 'idle' | 'checking' | 'current' | 'declined' | 'updated' | 'restarting' }
  | { phase: 'available'; release: Release }
  | { phase: 'installing'; release: Release | null; summary: string }
  | { phase: 'failed'; message: string }

function summary(mac: Release | null, windows: AgentRelease | null) {
  if (mac && windows) {
    return (
      'Update the Windows agent to v' + windows.version + ' first. Lab will reconnect and verify the agent, ' +
      'then update and restart the Mac app at v' + mac.version + '.'
    )
  }
  if (windows) {
    return 'Update the Windows agent to v' + windows.version + ' and verify reconnection. The Mac app is current.'
  }
  if (mac) return 'Verify the current Windows agent, then update and restart the Mac app at v' + mac.version + '.'
  return ''
}

function WindowsStatus({ agent }: { agent: Agent }) {
  const { health, checked, warning } = agent
  const s = health?.supervisor
  const offer = s?.offer
  const status = statusDescription(agent)
  return (
    <>
      <h3>
        <Monitor size={17} aria-hidden /> Windows agent{s && ' · v' + s.version}
      </h3>
      <small>
        {health
          ? health.device
          : !checked
            ? 'Checking connection…'
            : warning
              ? 'Reconnecting automatically'
              : 'No paired PC'}
      </small>
      {health && (
        <small>
          Protocol v{health.v} · {health.landscape ? 'Landscape v' + health.landscape.v : 'No Landscape'}
          {s && ' · Supervisor v' + s.supervisor_version}
        </small>
      )}
      <p aria-live="polite">
        {status || warning || (health
          ? 'Agent version unavailable. Manual updates only.'
          : 'Pair in Tests to manage Windows updates.')}
        {s?.reason && <span className="warn"> · {s.reason.replaceAll('_', ' ')}</span>}
      </p>
      {offer && (
        <details key={offer.id}>
          <summary>Agent v{offer.version} · Release details</summary>
          <small>Requires Mac app v{offer.min_mac} or later · Protocol v{offer.protocol}</small>
          <AgentReleaseDetails offer={offer} />
        </details>
      )}
    </>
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
  const submitting = useRef(false)
  const { phase } = state
  const release = 'release' in state ? state.release : null
  const checked = phase === 'current' || phase === 'available'
  const installing = phase === 'installing' || phase === 'restarting'
  const pending = installing || phase === 'checking' || local.dismissing
  const progress = useUpdateProgress(phase === 'installing')
  const offer = agent.health?.supervisor?.offer ?? null
  const { blocked, macBlocked } = updatePlan(agent, busy, info, checked, release)
  const canUpdate = !pending && !!info?.configured && checked && !blocked

  async function check() {
    if (!info?.configured || pending) return
    set({ phase: 'checking' })
    try {
      const next = await invoke<Release | null>('check_update')
      if (next === null) return set({ phase: 'current' })
      if (!validRelease(next)) {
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

  async function install(all: boolean) {
    if (submitting.current || !info?.configured || pending || !checked || macBlocked) return
    if (all ? !canUpdate : !release) return
    submitting.current = true
    local.setInstalling(true)
    set({ phase: 'installing', release, summary: all ? summary(release, offer) : 'Updating only the Mac app.' })
    try {
      // Native owns the single confirmation and the Windows-first sequence.
      const result = all
        ? await invoke<string>('update_everything', { token: release?.token ?? null, id: offer?.id ?? null })
        : await invoke<string>('install_update', { token: release!.token })
      if (result === 'restarted' && release) {
        // The replacement has taken over. The old process can receive this
        // reply just before exit and must never resume work or reconnect.
        set({ phase: 'restarting' })
        return
      }
      if (result === 'cancelled') set({ phase: 'declined' })
      else if (all && result === 'updated' && !release && offer) set({ phase: 'updated' })
      else set({ phase: 'failed', message: 'Update status unknown. Check both versions before trying again.' })
    } catch (error) {
      set({
        phase: 'failed',
        message: typeof error === 'string' ? error : 'Installation failed. Check both versions before trying again.',
      })
    }
    agent.reconnect()
    local.setInstalling(false)
    submitting.current = false
  }

  const macStatus = {
    idle: 'Check manually for a signed Mac update.',
    checking: 'Checking for updates…',
    current: 'VIOLETT Lab is up to date.',
    available: 'Version ' + release?.version + ' is available.',
    installing: release ? 'Update to v' + release.version : 'VIOLETT Lab is up to date.',
    restarting: 'Restarting VIOLETT Lab…',
    declined: 'Update canceled. Check again when you’re ready.',
    updated: 'Windows updated and reconnected. VIOLETT Lab is up to date.',
    failed: 'Update unavailable.',
  }
  const message =
    phase === 'restarting'
      ? 'The updated Mac app has taken over. This window will close automatically.'
      : state.phase === 'installing'
        ? state.summary
        : phase === 'checking'
          ? 'Waiting for the Mac release check…'
          : blocked || summary(release, offer)
  const Icon = installing ? RefreshCw : macBlocked ? TriangleAlert : ShieldCheck

  return (
    <Modal title="Software Updates" close={close} locked={installing}>
      <div className="updates">
        {info?.recovery && (
          <div className="notice neutral">
            <span>{info.recovery}{local.dismissError && ' Could not dismiss. Try again.'}</span>
            <button className="link" onClick={local.dismiss} disabled={pending}>Dismiss</button>
          </div>
        )}
        <div className="update-devices">
          <section aria-label="Mac app">
            <h3>
              <Laptop size={17} aria-hidden /> VIOLETT Lab{info && ' · v' + info.version}
            </h3>
            {info && (
              <small>{info.channel === 'private' ? 'Private · Local build' : 'Developer ID · Signed app'}</small>
            )}
            <p role="status" aria-atomic="true">
              {info === undefined
                ? 'Reading the installed version…'
                : info === null
                  ? 'Could not read the installed version. Retry or reopen Lab.'
                  : !info.configured
                    ? 'Signed updates are disabled. Install a trusted build with its update key configured.'
                    : macStatus[phase]}
            </p>
            {info?.channel === 'private' && (
              <small>
                Lab rebuilds locally in about 1–5 minutes, sometimes longer. It needs the local toolchain and
                cached dependencies. macOS may ask for approval or block the rebuilt app.
              </small>
            )}
            {release && (
              <>
                <details>
                  <summary>Mac v{release.version} · Release notes</summary>
                  {Number.isFinite(Date.parse(release.published)) && (
                    <small><time dateTime={release.published}>{date(release.published)}</time></small>
                  )}
                  <small>Requires agent protocol v{release.agent_protocol} · Landscape v{release.landscape}</small>
                  <pre aria-label="Mac release notes" tabIndex={0}>
                    {release.notes.trim() || 'No release notes supplied.'}
                  </pre>
                </details>
                <div className="update-standalone">
                  <button className="secondary" onClick={() => install(false)} disabled={pending || macBlocked}>
                    Update & Restart
                  </button>
                  <small>Updates only the Mac app.</small>
                </div>
              </>
            )}
          </section>
          <section aria-label="Windows workstation">
            <WindowsStatus agent={agent} />
            <div className="update-standalone">
              <button className="link" onClick={manageAgent} disabled={pending}>
                Manage in Tests <ArrowUpRight size={14} aria-hidden />
              </button>
            </div>
          </section>
        </div>
        {agent.health && !macBlocked && !installing && (
          <p className="good">The connected agent supports these protocol versions.</p>
        )}
        {state.phase === 'failed' && (
          <div className="notice" role="alert">
            <TriangleAlert size={16} aria-hidden /> {state.message}
          </div>
        )}
        <div className="update-footer">
          <div className="update-plan" id="update-plan" aria-live="polite" aria-atomic="true">
            <Icon size={18} className={installing ? 'checking' : macBlocked ? 'warning' : ''} aria-hidden />
            <div>
              <span>{message}</span>
              {canUpdate && <small>Review and confirm the plan once in the system dialog.</small>}
              {phase === 'installing' && (
                <strong>{progress || 'Confirm in the system dialog and keep Lab open.'}</strong>
              )}
            </div>
          </div>
          <div className="actions">
            {info === null ? (
              <button className="secondary" onClick={local.retry} disabled={pending}>Retry</button>
            ) : (
              <button className="secondary" onClick={check} disabled={!info?.configured || pending}>
                <RefreshCw size={14} aria-hidden className={phase === 'checking' ? 'checking' : undefined} />
                Check for Updates
              </button>
            )}
            <button
              key={offer?.id ?? 'current'}
              className="primary"
              aria-describedby="update-plan"
              disabled={!canUpdate}
              onClick={() => install(true)}
            >
              <ArrowDownToLine size={15} aria-hidden /> Update Everything
            </button>
          </div>
        </div>
      </div>
    </Modal>
  )
}
