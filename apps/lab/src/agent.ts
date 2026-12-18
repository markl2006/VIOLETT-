import { invoke } from '@tauri-apps/api/core'
import { useEffect, useEffectEvent, useRef, useState } from 'react'
import type { Gpu, Snapshot } from './report'

// Matches docs/lab/protocol.md plus the local archive fields returned by Tauri.
export const suites = {
  diagnostic: 'Hardware diagnostic',
  qualification: 'Cognitive qualification',
  compatibility: 'Windows compatibility',
  ifeval: 'IFEval',
  mmlu_pro: 'MMLU-Pro',
}
export type Benchmark = 'ifeval' | 'mmlu_pro'
export const standardized = (suite?: string | null): suite is Benchmark =>
  suite === 'ifeval' || suite === 'mmlu_pro'
export type Settings = {
  suite: keyof typeof suites
  model: string
  context: number
  configuration: 'baseline' | 'heldout'
  repeats: number
  seed: number
}
export type Run = {
  id: string
  status: 'running' | 'cancelling' | 'succeeded' | 'failed' | 'cancelled' | 'interrupted'
  settings: Settings
  utc: string
  commit: string
  last_seq: number
  error: string | null
}
export type Observation = { seq: number; utc: string; kind: string; data: Record<string, unknown> }
export type Remote = { run: Run; events: Observation[]; report: Record<string, unknown> | null }
export type AgentRelease = {
  id: string
  version: string
  commit: string
  notes: string
  min_mac: string
  protocol: 1
  signer: string
}
export type Supervisor = {
  version: string
  protocol: 1
  supervisor_version: string
  phase: 'idle' | 'available' | 'installing' | 'verifying' | 'rolled_back' | 'error' | 'disabled' | 'incompatible'
  reason: string | null
  offer: AgentRelease | null
}
export type Health = {
  v: 1
  device: string
  synced: boolean
  platform: string
  python: string
  cpu_pct: number | null
  system: Snapshot['system'] | null
  gpu: Gpu | null
  ollama: {
    version: string
    residency: string
    placement: string | null
    context_length: number | null
    size_vram: number | null
  } | null
  error: string | null
  commit: string
  model: string
  digest: string
  contexts: number[]
  suites: Settings['suite'][]
  landscape?: { v: 1; ready: boolean } | null
  supervisor?: Supervisor | null
  latest: Run | null
}
type Progress = { run: Run; events: Observation[]; archived: string | null; removed?: boolean }
export type Device = { id: string; name: string; online: boolean }
export const discover = () => invoke<Device[]>('discover_agents')
export const running = (run?: Run | null) => run?.status === 'running' || run?.status === 'cancelling'
export const message = (e: unknown) => (typeof e === 'string' ? e : 'Unable to reach the Windows agent.')

// Preserve progress across a supervisor restart, never an approval to replay.
type AgentUpdate = {
  device: string
  target?: Pick<AgentRelease, 'id' | 'version' | 'commit'>
  state: 'confirming' | 'waiting' | 'installing' | 'verifying' | 'installed' | 'cancelled' | 'failed'
  error?: string
}
function followUpdate(previous: AgentUpdate | null, h: Health): AgentUpdate | null {
  const current = previous?.device === h.device ? previous : null
  const s = h.supervisor
  if (!s) return null
  if (s.phase === 'installing' || s.phase === 'verifying') {
    return { state: s.phase, device: h.device, target: current?.target }
  }
  if (!current?.target || (s.phase !== 'idle' && s.phase !== 'available')) return null
  const target = current.target
  if (current.state === 'cancelled') return s.offer?.id === target.id ? current : null
  if (s.version === target.version && h.commit === target.commit) {
    return s.offer ? null : { state: 'installed', device: h.device, target }
  }
  if (current.state === 'installed') return null
  if (s.offer && s.offer.id !== target.id) return null
  if (current.state === 'failed') return current
  return {
    state: 'failed',
    device: h.device,
    target,
    error: current.error || 'The update was not confirmed. Check the supervisor on Windows before trying again.',
  }
}

export function useAgent(ready: boolean, archived: (id: string) => Promise<void>, locked = false) {
  const [health, setHealth] = useState<Health | null>(null)
  const [progress, setProgress] = useState<Progress | null>(null)
  const [warning, setWarning] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  // A null health value also occurs before the first check has finished.
  const [checked, setChecked] = useState(false)
  const [agentUpdate, setAgentUpdate] = useState<AgentUpdate | null>(null)
  const updating =
    agentUpdate?.state === 'confirming' ||
    agentUpdate?.state === 'waiting' ||
    agentUpdate?.state === 'installing' ||
    agentUpdate?.state === 'verifying'
  const [revision, refresh] = useState(0)
  const epoch = useRef(0)
  const acting = useRef(false)
  const cursor = useRef<Progress | null>(null)
  const onArchive = useEffectEvent(archived)
  const update = (next: Progress | null) => {
    cursor.current = next
    setProgress(next)
  }

  // One poller spans all views. Resume by server sequence, never replay a POST on timeout.
  useEffect(() => {
    // Native owns health checks during installation. Keep the last authenticated
    // snapshot until the exclusive update ends, then refresh immediately.
    if (!ready || busy || locked) return
    const session = ++epoch.current
    const stale = () => session !== epoch.current
    let timer: ReturnType<typeof setTimeout>
    let nextHealth = 0
    async function poll() {
      let delay = 4000
      try {
        if (Date.now() >= nextHealth) {
          const status = await invoke<Health | null>('agent_health')
          if (stale()) return
          setChecked(true)
          if (!status) {
            setHealth(null)
            setAgentUpdate(null)
            setWarning('')
            update(null)
            return // Pairing restarts the poller.
          }
          setHealth(status)
          setAgentUpdate((previous) => followUpdate(previous, status))
          setWarning('')
          nextHealth = Date.now() + 4000
          const latest = status.latest
          if (latest && !status.synced && latest.id !== cursor.current?.run.id) {
            update({ run: latest, events: [], archived: null })
          }
        }
        const current = cursor.current
        if (current && !current.archived && !current.removed) {
          const id = current.run.id
          const after = current.events.length
          const page = await invoke<Progress>('sync_run', { id, after })
          if (stale()) return
          if (
            page.run.id !== id ||
            page.events.some((e, i) => e.seq !== after + i + 1) ||
            (!page.events.length && after < page.run.last_seq && !page.removed)
          ) {
            throw 'Invalid event sequence. Retrying from the last confirmed event.'
          }
          const events = current.events.concat(page.events)
          update({ ...page, events })
          if (page.archived) {
            await onArchive(page.archived)
          } else if (!page.removed) {
            delay = events.length < page.run.last_seq ? 0 : 1000
          }
        }
      } catch (e) {
        if (stale()) return
        setChecked(true)
        setWarning(message(e))
        setHealth(null)
        nextHealth = 0
      }
      if (!stale()) timer = setTimeout(poll, delay)
    }
    void poll()
    return () => {
      epoch.current++
      clearTimeout(timer)
    }
  }, [ready, busy, locked, revision])

  async function act(operation: () => Promise<void>) {
    if (locked || acting.current) return false
    acting.current = true
    epoch.current++
    setChecked(false)
    setBusy(true)
    setError('')
    try {
      await operation()
      return true
    } catch (e) {
      setError(message(e))
      setHealth(null)
      setWarning('Checking connection…')
      return false
    } finally {
      acting.current = false
      setBusy(false)
      refresh((n) => n + 1)
    }
  }
  return {
    health,
    checked,
    agentUpdate,
    updating,
    progress,
    busy: busy || locked,
    warning,
    error,
    discard: (id: string) => {
      if (cursor.current?.archived === id) update(null)
    },
    dismiss: () => setError(''),
    reconnect: () => {
      epoch.current++
      setChecked(false)
      refresh((n) => n + 1)
    },
    pair: (id: string, code: string) => act(() => invoke('pair_agent', { id, code })),
    forget: () =>
      act(async () => {
        await invoke('forget_agent')
        setHealth(null)
        setAgentUpdate(null)
        setWarning('')
        update(null)
      }),
    approveUpdate: (id: string) => {
      const s = health?.supervisor
      if (
        !health ||
        !checked ||
        busy ||
        updating ||
        s?.phase !== 'available' ||
        !s.offer ||
        s.offer.id !== id ||
        running(health.latest) ||
        (health.latest && !health.synced) ||
        (progress && !progress.archived && !progress.removed)
      )
        return
      const { version, commit } = s.offer
      const request = { device: health.device, target: { id, version, commit } }
      void act(async () => {
        setAgentUpdate({ ...request, state: 'confirming' })
        try {
          // The native dialog confirms this exact release. Only subsequent
          // authenticated health replies can establish the installed version.
          await invoke<void>('approve_agent_update', { id })
          setAgentUpdate({ ...request, state: 'waiting' })
        } catch (e) {
          setAgentUpdate(
            e === 'Windows agent update cancelled.'
              ? { ...request, state: 'cancelled' }
              : { ...request, state: 'waiting', error: message(e) },
          )
        }
      })
    },
    start: (settings: Settings) => {
      if (!health || !checked || updating) return Promise.resolve(false)
      return act(async () => {
        const run = await invoke<Run>('start_run', { settings })
        setAgentUpdate(null)
        update({ run, events: [], archived: null })
      })
    },
    cancel: () =>
      act(async () => {
        const current = cursor.current
        if (!current || current.run.status !== 'running') return
        const run = await invoke<Run>('cancel_run', { id: current.run.id })
        update({ ...current, run })
      }),
  }
}
export type Agent = ReturnType<typeof useAgent>
