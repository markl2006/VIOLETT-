import { invoke } from '@tauri-apps/api/core'
import { useEffect, useRef, useState } from 'react'
import { running, type Agent } from './agent'
import { meetsMinimum, stable } from './AgentUpdates'

type Local = {
  version: string
  configured: boolean
  channel: 'private' | 'developer_id'
  recovery?: string | null
}
export type Release = {
  version: string
  notes: string
  published: string
  agent_protocol: number
  landscape: number
  token: string
}

export function validRelease(next: Release) {
  return (
    typeof next?.token === 'string' &&
    !!next.token.trim() &&
    typeof next.version === 'string' &&
    stable.test(next.version) &&
    typeof next.notes === 'string' &&
    typeof next.published === 'string' &&
    Number.isSafeInteger(next.agent_protocol) &&
    next.agent_protocol > 0 &&
    Number.isSafeInteger(next.landscape) &&
    next.landscape > 0
  )
}

// Read only local data at startup. Recovery is advisory and rechecking it
// never contacts an update feed, approves a release or retries an install.
export function useUpdateStatus(ready: boolean) {
  const [info, setInfo] = useState<Local | null>()
  const [attempt, retry] = useState(0)
  const [installing, setLocked] = useState(false)
  const [dismissing, setDismissing] = useState(false)
  const [dismissError, setDismissError] = useState(false)
  const generation = useRef(0)
  useEffect(() => {
    if (!ready || installing) return
    const current = ++generation.current
    let timer: ReturnType<typeof setTimeout>
    async function read(initial = false) {
      if (current !== generation.current) return
      try {
        const value = await invoke<Local>('update_status')
        if (current !== generation.current) return
        const valid =
          typeof value?.version === 'string' &&
          stable.test(value.version) &&
          typeof value.configured === 'boolean' &&
          (value.channel === 'private' || value.channel === 'developer_id') &&
          (value.recovery == null || typeof value.recovery === 'string')
        setInfo(valid ? value : null)
        if (!valid || !value.recovery) return
      } catch {
        if (initial) {
          if (current === generation.current) setInfo(null)
          return
        }
      }
      if (current === generation.current) timer = setTimeout(read, 4000)
    }
    void read(true)
    return () => {
      generation.current++
      clearTimeout(timer)
    }
  }, [ready, attempt, installing])
  return {
    info,
    installing,
    setInstalling(active: boolean) {
      // A checkpoint describes an interruption only after the operation ends.
      // Invalidate outstanding reads before native can write a new checkpoint.
      generation.current++
      setLocked(active)
      if (active) {
        setDismissError(false)
        setInfo((previous) => (previous?.recovery ? { ...previous, recovery: null } : previous))
      } else {
        // Refresh even if an immediate IPC reply batched both lock transitions.
        retry((n) => n + 1)
      }
    },
    dismissing,
    dismissError,
    retry: () => {
      setInfo(undefined)
      retry((n) => n + 1)
    },
    dismiss: async () => {
      if (!info?.recovery || installing || dismissing) return
      setDismissing(true)
      setDismissError(false)
      try {
        await invoke<void>('dismiss_recovery')
        generation.current++
        setInfo((previous) => (previous ? { ...previous, recovery: null } : previous))
      } catch {
        setDismissError(true)
      } finally {
        setDismissing(false)
      }
    },
  }
}

export function useUpdateProgress(installing: boolean) {
  const [progress, setProgress] = useState('')
  useEffect(() => {
    if (!installing) return
    let active = true
    let timer: ReturnType<typeof setTimeout>
    async function read() {
      try {
        const detail = await invoke<string | null>('update_progress')
        if (active && typeof detail === 'string' && detail) setProgress(detail)
      } catch {
        if (active) setProgress('Could not read progress. Keep Lab open while it checks again.')
      }
      if (active) timer = setTimeout(read, 1000)
    }
    setProgress('')
    timer = setTimeout(read, 500)
    return () => {
      active = false
      clearTimeout(timer)
    }
  }, [installing])
  return installing ? progress : ''
}

function hold(agent: Agent, busy: boolean, release: Release | null, mac: string | undefined) {
  const { health, progress } = agent
  if (agent.updating) return 'Wait for the Windows agent update to finish before restarting Lab.'
  if (busy || agent.busy) return 'Wait for Lab to finish the current operation.'
  if (!agent.checked) return 'Checking for active work on Windows…'
  if (running(progress?.run) || running(health?.latest)) {
    return 'Wait for the Windows run to finish and sync before restarting.'
  }
  if ((progress && !progress.archived && !progress.removed) || (health?.latest && !health.synced)) {
    return 'Open Live inspector and let the latest run sync before restarting.'
  }
  if (!health) {
    return agent.warning ? 'Reconnect the paired PC before updating. Lab will retry automatically.' : ''
  }
  const s = health.supervisor
  if (health.v !== 1 || (release && release.agent_protocol !== 1) || (s && s.protocol !== 1)) {
    return 'Protocol mismatch. Use compatible v1 releases for both devices.'
  }
  if (health.landscape?.v !== 1 || (release && release.landscape !== 1)) {
    return 'Landscape support differs. Both releases need Landscape v1.'
  }
  if (
    !health.suites.includes('diagnostic') ||
    !health.suites.includes('compatibility') ||
    !health.suites.includes('qualification')
  ) {
    return 'The Windows agent lacks the required test suites. Check its setup in Tests.'
  }
  const macFirst =
    s?.phase === 'incompatible' &&
    s.reason === 'mac_update_required' &&
    s.offer?.protocol === 1 &&
    stable.test(s.offer.min_mac) &&
    !!mac &&
    !meetsMinimum(mac, s.offer.min_mac)
  if (s && !macFirst && (s.reason !== null || (s.phase !== 'idle' && s.phase !== 'available'))) {
    return 'Resolve the Windows supervisor status in Tests before updating.'
  }
  if (s && (
    !stable.test(s.version) ||
    !stable.test(s.supervisor_version) ||
    (s.phase === 'available' || macFirst) !== !!s.offer
  )) {
    return 'Incomplete agent status. Check the supervisor on Windows.'
  }
  return ''
}

export function updatePlan(
  agent: Agent,
  busy: boolean,
  info: Local | null | undefined,
  checked: boolean,
  release: Release | null,
) {
  const { health } = agent
  const s = health?.supervisor
  const offer = s?.offer
  const block = hold(agent, busy, release, info?.version)
  if (block) return { macBlocked: true, blocked: block }

  function coordinatedBlock() {
    if (!info?.configured) return 'A configured Mac update channel is required.'
    if (!health) return 'Compatibility unknown. Pair a supervised Windows agent in Tests to update both devices.'
    if (!s) return 'Update the Windows agent manually or set up its supervisor to update both devices.'
    if (offer && (!/^[0-9a-f]{64}$/.test(offer.id) || !stable.test(offer.version))) {
      return 'Incomplete Windows release details. Check the supervisor on the PC.'
    }
    if (offer && offer.protocol !== 1) return 'This Windows release needs a different protocol.'
    if (offer && !meetsMinimum(info.version, offer.min_mac)) {
      return 'The Windows release requires Mac app v' + offer.min_mac +
        ' or later. Update the Mac separately first, then check again.'
    }
    if (!checked) return 'Check for Updates to review both devices before confirming.'
    if (!release && !offer) return 'Both devices are current.'
    if (!meetsMinimum(offer?.version ?? s.version, '1.1.0')) {
      return 'Update the Windows agent separately in Tests. Coordinated updates require agent v1.1.0 or later.'
    }
    return ''
  }
  return { macBlocked: false, blocked: coordinatedBlock() }
}
