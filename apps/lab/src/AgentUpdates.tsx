import { ArrowDownToLine, Monitor, RefreshCw, ShieldCheck } from 'lucide-react'
import { running, type Agent, type AgentRelease, type Supervisor } from './agent'
import './agent-updates.css'

export function updateSignal({ health, agentUpdate, updating }: Agent) {
  if (!health) return updating ? 'Reconnecting' : ''
  if (agentUpdate?.state === 'confirming') return 'Confirm update'
  if (agentUpdate?.state === 'waiting') return 'Checking update'
  if (agentUpdate?.state === 'installed') return 'Agent updated'
  if (agentUpdate?.state === 'failed') return 'Update error'
  switch (health.supervisor?.phase) {
    case 'available':
      return 'Update available'
    case 'installing':
      return 'Installing update'
    case 'verifying':
      return 'Verifying update'
    case 'rolled_back':
      return 'Update rolled back'
    case 'incompatible':
      return 'Update incompatible'
    case 'error':
      return 'Update error'
    default:
      return ''
  }
}

export const stable = /^(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)$/

export function meetsMinimum(version: string | undefined, minimum: string) {
  if (!version || !stable.test(version) || !stable.test(minimum)) return false
  const here = version.split('.').map(BigInt)
  const need = minimum.split('.').map(BigInt)
  for (const i of [0, 1, 2]) {
    if (here[i] !== need[i]) return here[i] > need[i]
  }
  return true
}

function reviewBlock(agent: Agent, offer: AgentRelease, mac: string | undefined, busy: boolean) {
  const { health, progress } = agent
  if (!health || !agent.checked || busy || agent.busy) return 'Wait for Lab to finish the current operation.'
  if (running(progress?.run) || running(health.latest)) return 'Wait for the active run to finish.'
  if ((health.latest && !health.synced) || (progress && !progress.archived && !progress.removed)) {
    return 'Wait for the run to sync. Check its progress in Live inspector.'
  }
  if (offer.protocol !== health.v || offer.protocol !== health.supervisor?.protocol) {
    return 'Protocol mismatch. Check the supervisor on Windows.'
  }
  if (!mac) return 'Open Updates to verify the installed Mac version.'
  if (!meetsMinimum(mac, offer.min_mac)) return 'Update the Mac app first in Updates.'
  if (health.supervisor.phase !== 'available') return 'Check compatibility before updating.'
  return ''
}

const statusText: Record<Supervisor['phase'], string> = {
  idle: 'No update offered.',
  available: 'A Windows agent update is available.',
  installing: 'Installing the approved release. Keep Lab open while the agent restarts.',
  verifying: 'Checking the new agent before resuming tests. Keep Lab open to finish verification.',
  rolled_back: 'Windows restored the previous agent. Check the supervisor on the PC before trying again.',
  error: 'Windows reported an update error. Check the supervisor on the PC.',
  disabled: 'Managed updates are disabled. Check the supervisor configuration on the PC.',
  incompatible: 'This release is incompatible. Check the Mac version and Windows supervisor.',
}

export function statusDescription({ health, agentUpdate, updating }: Agent) {
  if (updating && !health)
    return 'Waiting for the Windows agent to reconnect. Keep Lab open for automatic verification.'
  if (agentUpdate?.state === 'confirming') return 'Review the release in the confirmation dialog on this Mac.'
  if (agentUpdate?.state === 'waiting') return 'Waiting for Windows to report installation progress.'
  if (agentUpdate?.state === 'installed') return 'Update confirmed. Run a hardware diagnostic before benchmarking.'
  if (agentUpdate?.state === 'cancelled') return 'Windows agent update cancelled.'
  if (agentUpdate?.state === 'failed') return agentUpdate.error
  const s = health?.supervisor
  if (s?.phase === 'available' && !s.offer) return 'No reviewable release. Check the Windows supervisor.'
  return s && statusText[s.phase]
}

export function AgentReleaseDetails({ offer }: { offer: AgentRelease }) {
  return (
    <>
      <pre tabIndex={0} aria-label="Windows release notes">
        {offer.notes || 'No release notes supplied.'}
      </pre>
      <dl>
        <div>
          <dt>Commit</dt>
          <dd><code>{offer.commit}</code></dd>
        </div>
        <div>
          <dt>Signer</dt>
          <dd><code>{offer.signer}</code></dd>
        </div>
        <div>
          <dt>Release ID</dt>
          <dd><code>{offer.id}</code></dd>
        </div>
      </dl>
    </>
  )
}

export function AgentUpdates({ agent, mac, busy }: { agent: Agent; mac?: string; busy: boolean }) {
  const { health, updating, agentUpdate } = agent
  const s = health?.supervisor
  if (!s && !updating) return null
  const issue =
    s?.phase === 'rolled_back' || s?.phase === 'error' || s?.phase === 'incompatible' || !!agentUpdate?.error
  const offer = !updating && (s?.phase === 'available' || s?.phase === 'incompatible') ? s.offer : null
  const blocked = offer && reviewBlock(agent, offer, mac, busy)
  const Icon = updating ? RefreshCw : Monitor
  return (
    <section className="panel supervisor" aria-label="Windows agent updates">
      <div className="bar">
        <h2>
          <Icon size={17} aria-hidden className={updating ? 'supervisor-spin' : undefined} />
          Windows agent{s && ' v' + s.version}
        </h2>
        {s && (
          <small>
            Protocol v{s.protocol} · Supervisor v{s.supervisor_version}
          </small>
        )}
      </div>
      <div className="supervisor-status" role={issue ? 'alert' : 'status'} aria-atomic="true">
        <span className={issue ? 'warn' : agentUpdate?.state === 'installed' ? 'good' : ''}>
          {statusDescription(agent)}
        </span>
        {s?.reason && <code>{s.reason.replaceAll('_', ' ')}</code>}
      </div>
      {offer && (
        <div className="agent-offer" key={offer.id}>
          <div className="bar">
            <h3>
              <ShieldCheck size={16} aria-hidden /> Release v{offer.version}
            </h3>
            <small>
              Requires Mac app v{offer.min_mac} or later · Protocol v{offer.protocol}
            </small>
          </div>
          <AgentReleaseDetails offer={offer} />
          <div className="bar">
            <p className={blocked ? 'warn' : ''}>
              {blocked || 'Review the changes before confirming. The agent on ' + health?.device + ' will restart.'}
            </p>
            <button
              className="primary"
              disabled={!!blocked}
              onClick={() => {
                if (!blocked) agent.approveUpdate(offer.id)
              }}
            >
              <ArrowDownToLine size={15} aria-hidden /> Update Windows Agent
            </button>
          </div>
        </div>
      )}
    </section>
  )
}
