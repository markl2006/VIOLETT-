import { invoke } from '@tauri-apps/api/core'
import { useEffect, useEffectEvent, useRef, useState } from 'react'
import type { ProfileSlug } from './phaseF/profile'
import type { Gpu, Snapshot } from './report'

// Matches docs/lab/protocol.md plus the local archive fields returned by Tauri.
export const suites = {
  diagnostic: 'Hardware diagnostic',
  qualification: 'Cognitive qualification',
  phase_1_adapter: 'Phase 1 adapter',
  phase_1_adapter_full: 'Phase 1 adapter · All sets',
  compatibility: 'Windows compatibility',
  ifeval: 'IFEval',
  mmlu_pro: 'MMLU-Pro',
  assistant_pilot: 'Assistant pilot · Practical',
  assistant_matched: 'Assistant pilot · Equal budget',
  phase_f: 'Intelligence · Phase F',
}
export type Pilot = 'assistant_pilot' | 'assistant_matched'
export const pilot = (suite?: string | null): suite is Pilot =>
  suite === 'assistant_pilot' || suite === 'assistant_matched'
export type Benchmark = 'ifeval' | 'mmlu_pro'
export const standardized = (suite?: string | null): suite is Benchmark =>
  suite === 'ifeval' || suite === 'mmlu_pro'
export const adapterFixtureSets = {
  baseline: { label: 'Original (smoke check)', count: 10 },
  heldout: { label: 'Held-out', count: 10 },
  heldout_ext: { label: 'Extended held-out', count: 30 },
  train: { label: 'Training data check', count: 10 },
  train_v2: { label: 'Training data check v2', count: 30 },
  train_v3: { label: 'Training data check v3', count: 40 },
  train_v4: { label: 'Training data check v4', count: 40 },
  train_v5: { label: 'Training data check v5', count: 60 },
  train_v6: { label: 'Training data check v6', count: 50 },
}
export type FixtureSet = keyof typeof adapterFixtureSets
export const adapterContext = 32768
export const adapterFamilies = ['memory', 'planning', 'reasoning', 'robustness', 'tools'] as const
export type FamilyApproval = { family: string; tag: string; digest: string }

export function validFamilyApprovals(models?: FamilyApproval[]) {
  return models === undefined || (Array.isArray(models) && models.length === adapterFamilies.length &&
    adapterFamilies.every((family, i) => models[i]?.family === family && !!models[i].tag &&
      /^[a-f0-9]{64}$/.test(models[i].digest)))
}

// The agent sends approvals in canonical family order. Bind the whole list to the receipt.
export function sameFamilyApprovals(a?: FamilyApproval[], b?: FamilyApproval[]) {
  if (!a || !b) return a === b
  return a.length === b.length && a.every(({ family, tag, digest }, i) =>
    family === b[i]?.family && tag === b[i].tag && digest === b[i].digest)
}

type Candidate = {
  candidate_model: string
  candidate_digest: string
}
export type Settings = Partial<Candidate> & {
  family_approvals?: FamilyApproval[]
  suite: keyof typeof suites
  model: string
  context: number
  configuration: FixtureSet | ProfileSlug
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
export type Health = Partial<Candidate> & {
  v: 1
  report_v?: 1
  adapter_context?: number
  family_approvals?: FamilyApproval[]
  adapter_identity?: 'verified' | 'model_identity_mismatch' | 'unapproved_candidate' | 'busy'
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
  research?: boolean
  phase_f?: boolean
  landscape?: { v: 1; ready: boolean } | null
  latest: Run | null
}
type Progress = {
  run: Run
  events: Observation[]
  archived: string | null
  removed?: boolean
  batch?: string
  groupError?: string
}
export type Device = { id: string; name: string; online: boolean }
export const discover = () => invoke<Device[]>('discover_agents')
export const running = (run?: Run | null) => run?.status === 'running' || run?.status === 'cancelling'
export const message = (e: unknown) => (typeof e === 'string' ? e : 'Unable to reach the Windows agent.')

export function approvedCandidate(health: Health): Candidate | undefined {
  const { candidate_model, candidate_digest } = health
  if (health.report_v === 1 && candidate_model && candidate_model !== health.model &&
      candidate_digest && /^[a-f0-9]{64}$/.test(candidate_digest)) {
    return { candidate_model, candidate_digest }
  }
}

type ReportTarget = Pick<Health, 'commit' | 'digest'>
type PendingReport = {
  id: string
  batch?: string
  settings: Settings
  target: ReportTarget
  legacyOffline: boolean
}
function matchesRequest(run: Run, settings: Settings, target: ReportTarget) {
  const s = run.settings
  return run.commit === target.commit && s.model === settings.model && s.suite === settings.suite &&
    s.candidate_model === settings.candidate_model && s.candidate_digest === settings.candidate_digest &&
    sameFamilyApprovals(s.family_approvals, settings.family_approvals) &&
    s.configuration === settings.configuration && s.context === settings.context &&
    s.repeats === settings.repeats && s.seed === settings.seed
}

export function useAgent(ready: boolean, archived: (id: string) => Promise<void>, updating = false) {
  const [health, setHealth] = useState<Health | null>(null)
  const [observedAt, setObservedAt] = useState<number | null>(null)
  const [progress, setProgress] = useState<Progress | null>(null)
  const [warning, setWarning] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [reporting, setReporting] = useState(false)
  const [cancelledReportRun, setCancelledReportRun] = useState<string | null>(null)
  const reportRun = useRef<PendingReport | null>(null)
  // Require fresh health before launching after an operation or reconnect.
  const [checked, setChecked] = useState(false)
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
    if (!ready || busy) return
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
            setObservedAt(null)
            setWarning('')
            update(null)
            return // Pairing restarts the poller.
          }
          setHealth(status)
          // Receipt on this Mac. The agent does not timestamp its individual sensors.
          const received = Date.now()
          setObservedAt(received)
          setWarning('')
          nextHealth = received + 4000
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
          // Only group a job whose start was acknowledged for this report. An
          // unrelated latest run, even with identical settings, stays separate.
          const pending = reportRun.current
          if (page.archived && pending?.id === id) {
            const batch = pending.batch ?? page.archived
            try {
              const digest = events[0]?.data.digest
              if (!matchesRequest(page.run, pending.settings, pending.target) ||
                  (digest !== pending.target.digest && !(pending.legacyOffline && digest === null))) {
                throw 'The saved run does not match the requested settings or model. Check History.'
              }
              await invoke('group_run', { id: page.archived, batch })
              page.batch = batch
            } catch (e) {
              page.groupError = typeof e === 'string' ? e : 'Could not group this run in History.'
            }
            if (stale()) return
          }
          if (page.archived) {
            // Refresh History before publishing the receipt to the queue.
            // Otherwise later stages can overtake an earlier list response.
            await onArchive(page.archived)
            if (stale()) return
            if (pending?.id === id) reportRun.current = null
          } else if (!page.removed) {
            delay = events.length < page.run.last_seq ? 0 : 1000
          }
          update({ ...page, events })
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
  }, [ready, busy, revision])

  async function act(operation: () => Promise<void>) {
    if (acting.current) return false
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
    observedAt,
    checked,
    progress,
    busy,
    reporting,
    setReporting,
    cancelledReportRun,
    updating,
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
        setObservedAt(null)
        setWarning('')
        update(null)
      }),
    start: (settings: Settings) => {
      if (!health || !checked || reporting || updating) return Promise.resolve(false)
      return act(async () => {
        // A/B pins the baseline here and the candidate in the submitted settings.
        const compare = settings.candidate_model !== undefined || settings.candidate_digest !== undefined
        const full = settings.suite === 'phase_1_adapter_full'
        if ((full || settings.suite === 'phase_1_adapter') &&
            (settings.context !== adapterContext || health.adapter_context !== adapterContext)) {
          throw 'Phase 1 needs a Windows agent with the 32,768-token thinking profile.'
        }
        if (!validFamilyApprovals(settings.family_approvals) ||
            !sameFamilyApprovals(settings.family_approvals, full ? health.family_approvals : undefined)) {
          throw 'Family adapter approvals changed. Review the model list before starting.'
        }
        if (full && (health.adapter_identity !== 'verified' || !health.suites.includes(settings.suite))) {
          throw 'The Windows agent must verify both model identities before Run All.'
        }
        if (compare || full) {
          const candidate = approvedCandidate(health)
          if ((!full && settings.suite !== 'phase_1_adapter') || !candidate || settings.model !== health.model ||
              settings.candidate_model !== candidate.candidate_model ||
              settings.candidate_digest !== candidate.candidate_digest) {
            throw 'Model approval changed. Check both models before starting.'
          }
        }
        const expected = pilot(settings.suite) || settings.suite === 'phase_f' || compare
          ? { commit: health.commit, digest: health.digest }
          : null
        const run = await invoke<Run>('start_run', expected ? { settings, expected } : { settings })
        if ((expected || settings.suite === 'phase_1_adapter') && !matchesRequest(run, settings, health)) {
          throw 'The run receipt does not match the approved settings. Check the live run.'
        }
        update({ run, events: [], archived: null })
      })
    },
    startReportRun: async (settings: Settings, expected: ReportTarget, batch?: string) => {
      if (!health || !checked || !reporting || updating) return null
      const accepted = await act(async () => {
        const run = await invoke<Run>('start_run', { settings, expected })
        if (run.id === health.latest?.id || !matchesRequest(run, settings, expected)) {
          throw 'Unexpected start receipt. The run will remain separate in History.'
        }
        const legacyOffline = !health.report_v && settings.suite === 'compatibility'
        reportRun.current = { id: run.id, batch, settings, target: expected, legacyOffline }
        update({ run, events: [], archived: null })
      })
      return accepted ? cursor.current?.run ?? null : null
    },
    cancel: () => {
      const current = cursor.current
      // Stop the queue even if the job finishes before Windows handles Cancel
      // or the response is lost. Other views share this same action.
      if (reporting && progress?.run.status === 'running') setCancelledReportRun(progress.run.id)
      if (!current || current.run.id !== progress?.run.id || current.run.status !== 'running') {
        return Promise.resolve(false)
      }
      return act(async () => {
        const run = await invoke<Run>('cancel_run', { id: current.run.id })
        if (run.id !== current.run.id) throw 'Unexpected cancellation receipt. Check the Live inspector.'
        update({ ...current, run })
      })
    },
  }
}
export type Agent = ReturnType<typeof useAgent>
