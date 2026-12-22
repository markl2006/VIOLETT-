import { useEffect, useRef, useState } from 'react'
import { Activity, ArrowRight, Cpu, Link2, Monitor, Play, RefreshCw, ShieldCheck, Square } from 'lucide-react'
import {
  approvedCandidate,
  discover,
  message,
  pilot,
  running,
  standardized,
  suites,
  type Agent,
  type Device,
  type FixtureSet,
  type Health,
  type Settings,
} from './agent'
import { date, ExecutionStatus, Facts, fmt, Modal, Select } from './shared'
import type { Entry } from './library'
import { eventName } from './Trace'
import { PhaseFControls, PhaseFDescription } from './phaseF/Controls'
import { defaultProfile, encodeProfile, presets } from './phaseF/profile'
import { TrialProgress } from './phaseF/Progress'
import { stages } from './ReportSummary'
import { ObservationTime, useFreshHealth } from './Workstation'

function Pair({ agent }: { agent: Agent }) {
  const [devices, setDevices] = useState<Device[]>([])
  const [error, setError] = useState('')
  const [searching, setSearching] = useState(true)
  const [version, refresh] = useState(0)
  const [id, choose] = useState('')
  const [code, setCode] = useState('')
  useEffect(() => {
    let closed = false
    setSearching(true)
    setError('')
    choose('')
    setCode('')
    discover()
      .then((list) => {
        if (closed) return
        setDevices(list)
        if (list.length === 1 && list[0].online) choose(list[0].id)
      })
      .catch((e) => {
        if (!closed) setError(message(e))
      })
      .finally(() => {
        if (!closed) setSearching(false)
      })
    return () => {
      closed = true
    }
  }, [version])
  const selected = devices.find((d) => d.id === id)
  const normalized = code.replace(/[ -]/g, '').toLowerCase()
  return (
    <section className="panel pair">
      <div className="bar">
        <h2>
          <Link2 size={18} />
          Pair a Windows agent
        </h2>
        <button
          className="secondary"
          disabled={searching || agent.busy}
          onClick={() => refresh((n) => n + 1)}
        >
          <RefreshCw size={14} />
          Refresh devices
        </button>
      </div>
      <p>
        Sign in to the same private Tailscale network on both computers. Start the Lab agent in a reviewed
        Windows checkout, then check the device name before entering its one-time code.
      </p>
      <form
        className="pair-form"
        onSubmit={(e) => {
          e.preventDefault()
          if (!selected?.online || !/^[0-9a-f]{12}$/.test(normalized)) return
          setCode('')
          void agent.pair(id, normalized)
        }}
      >
        <div className="field">
          Windows device
          <Select
            label="Windows device"
            value={id}
            onChange={(choice) => {
              choose(choice)
              setCode('')
            }}
          >
            <option value="">{searching ? 'Finding devices…' : 'Select a device'}</option>
            {devices.map((d) => (
              <option value={d.id} key={d.id} disabled={!d.online}>
                {d.name}
                {!d.online ? ' · offline' : ''}
              </option>
            ))}
          </Select>
        </div>
        <label className="field">
          Pairing code
          <input
            type="password"
            autoCapitalize="none"
            autoCorrect="off"
            autoComplete="off"
            placeholder="12 characters"
            maxLength={20}
            value={code}
            onChange={(e) => setCode(e.target.value)}
            spellCheck={false}
          />
        </label>
        <button
          className="primary"
          disabled={agent.busy || searching || !selected?.online || !/^[0-9a-f]{12}$/.test(normalized)}
        >
          Pair device
        </button>
      </form>
      {error ? (
        <div className="notice" role="alert">
          {error}
        </div>
      ) : (
        !searching &&
        !devices.length && (
          <div className="notice">No Windows devices found. Check Tailscale and refresh.</div>
        )
      )}
      <div className="subtitle">
        <span>
          <ShieldCheck />
          Private HTTPS
        </span>
        <span>Saved in macOS Keychain</span>
      </div>
    </section>
  )
}

function Hardware({ health: h }: { health: Health }) {
  const { gpu, system, ollama } = h
  const used = gpu ? gpu.total_mib - gpu.free_mib : 0
  const percent = (n: number | null | undefined) => (n == null ? '—' : fmt(n) + '%')
  return (
    <section className="panel hardware">
      <div className="bar">
        <h2>
          <Cpu size={17} />
          {gpu?.name || 'GPU unavailable'}
        </h2>
        <small>
          {gpu && 'Driver ' + gpu.driver + ' · '}
          {h.platform} · Python {h.python}
        </small>
      </div>
      <div className="usage">
        <span>Device VRAM in use</span>
        {gpu ? fmt(used) + ' / ' + fmt(gpu.total_mib) + ' MiB' : '—'}
      </div>
      {gpu && <meter aria-label="Live VRAM in use" min={0} max={gpu.total_mib} value={used} />}
      <div className="env-grid">
        <span>
          GPU usage<b>{percent(gpu?.utilization_pct)}</b>
        </span>
        <span>
          CPU usage<b>{percent(h.cpu_pct)}</b>
        </span>
        <span>
          RAM used
          <b>
            {system
              ? fmt((system.total_bytes - system.available_bytes) / 2 ** 30) +
                ' / ' +
                fmt(system.total_bytes / 2 ** 30) +
                ' GiB'
              : '—'}
          </b>
        </span>
        <span>
          Ollama<b>{ollama?.version ?? '—'}</b>
        </span>
        <span>
          Residency<b>{ollama?.residency.replaceAll('_', ' ') ?? '—'}</b>
        </span>
        <span>
          Placement<b>{ollama?.placement?.toUpperCase() ?? '—'}</b>
        </span>
        <span>
          Loaded context<b>{fmt(ollama?.context_length)}</b>
        </span>
      </div>
      <small>
        System-wide samples can miss peaks.
        {ollama?.size_vram != null &&
          ' Ollama estimates ' + fmt(ollama.size_vram / 2 ** 30) + ' GiB in VRAM.'}
      </small>
      {h.error && <div className="notice">Agent check · {h.error.replaceAll('_', ' ')}</div>}
    </section>
  )
}

export function canStart(agent: Agent, suite: Settings['suite']) {
  const h = agent.health
  const needsDiagnostic = standardized(suite) || pilot(suite) || suite === 'phase_f'
  return (
    !!h &&
    agent.checked &&
    !agent.busy &&
    !agent.reporting &&
    !agent.updating &&
    h.suites.includes(suite) &&
    (!pilot(suite) || h.research === true) &&
    (suite !== 'phase_f' || (h.phase_f === true && h.research === true && h.report_v === 1)) &&
    (!needsDiagnostic || (h.landscape?.v === 1 && h.landscape.ready === true)) &&
    (!needsDiagnostic || h.synced || !h.latest) &&
    !running(h.latest) &&
    (!agent.progress || !!agent.progress.archived || !!agent.progress.removed) &&
    h.contexts.includes(8192) &&
    (suite === 'compatibility' || (!!h.gpu && !!h.ollama && !h.error))
  )
}

export function QuickStart({ agent, show }: { agent: Agent; show: (live: boolean) => void }) {
  const h = agent.health
  if (!h || !canStart(agent, 'diagnostic')) return null
  return (
    <button
      className="secondary"
      title={'Run on ' + h.device + ' · ' + h.model + ' · 8192'}
      onClick={async () => {
        show(
          await agent.start({
            suite: 'diagnostic',
            model: h.model,
            context: 8192,
            configuration: 'baseline',
            seed: 313,
            repeats: 1,
          }),
        )
      }}
    >
      <Play size={14} />
      Run Diagnostic
    </button>
  )
}

function Phase1AdapterControls({
  model, candidate, selected, onCandidate, fixtureSet, onChange,
}: {
  model: string
  candidate?: string
  selected: string
  onCandidate: (model: string) => void
  fixtureSet: FixtureSet
  onChange: (value: FixtureSet) => void
}) {
  // The Windows agent resolves the fixture set and approves the available models.
  const directory = fixtureSet === 'baseline' ? 'fixtures' : `fixtures_${fixtureSet}`
  return (
    <>
      <label className="field">
        Baseline model
        <input name="baseline_model" value={model} readOnly />
      </label>
      <div className="field">
        Candidate model
        <Select label="Candidate model" name="candidate_model" value={selected} onChange={onCandidate}>
          {!selected && <option value="" disabled>Select a model</option>}
          <option value={model}>{model}</option>
          {candidate && <option value={candidate}>{candidate}</option>}
        </Select>
      </div>
      <label className="field">
        Context window
        <input value="8,192 tokens" readOnly />
      </label>
      <div className="field">
        Fixture set
        <Select label="Fixture set" value={fixtureSet} onChange={(v) => onChange(v as FixtureSet)}>
          <option value="baseline">Original (smoke check)</option>
          <option value="heldout">Held-out</option>
          <option value="heldout_ext">Extended held-out</option>
          <option value="train">Training data check</option>
          <option value="train_v2">Training data check v2</option>
        </Select>
      </div>
      <label className="field adapter-fixtures">
        Fixtures directory
        <input name="fixtures_dir" value={`benchmarks/phase_1_adapter/${directory}`} readOnly />
      </label>
    </>
  )
}

function Configure({ health, agent, monitor }: { health: Health; agent: Agent; monitor: () => void }) {
  const [suite, change] = useState<Settings['suite']>('diagnostic')
  const [config, configure] = useState<Settings['configuration']>('baseline')
  const [fixtureSet, setFixtureSet] = useState<FixtureSet>('baseline')
  const [approval, setApproval] = useState<Health | null>(null)
  const [seed, setSeed] = useState('313')
  const [repeats, repeat] = useState('1')
  const [context, setContext] = useState('8192')
  const [profile, changeProfile] = useState(defaultProfile)
  const options = health.suites.filter(
    (s) => !standardized(s) && (!pilot(s) || health.research === true) &&
      (s !== 'phase_f' || (health.phase_f && health.research && health.report_v === 1)),
  )
  const selected = !standardized(suite) && options.includes(suite) ? suite : options[0]
  if (!selected) return <div className="notice">No approved tests are currently available.</div>
  const phaseF = selected === 'phase_f'
  const research = pilot(selected)
  const adapter = selected === 'phase_1_adapter'
  const candidate = approvedCandidate(health)
  // Do not silently run A/A or accept a new digest if approvals change during selection.
  const changed = adapter && !!approval && (
    !candidate || approval.device !== health.device || approval.commit !== health.commit ||
    approval.model !== health.model ||
    approval.digest !== health.digest || approval.candidate_model !== candidate.candidate_model ||
    approval.candidate_digest !== candidate.candidate_digest
  )
  const compare = adapter && !!approval && !changed
  const qualify = selected === 'qualification'
  const compatibility = selected === 'compatibility'
  const valid = !qualify || (/^\d+$/.test(seed) && Number(seed) <= 2147483647)
  const settings: Settings = {
    suite: selected,
    model: health.model,
    ...(compare && candidate),
    context: research || phaseF || adapter ? 8192 : health.contexts.includes(+context) ? +context : health.contexts[0],
    configuration: phaseF ? encodeProfile(profile) : adapter ? fixtureSet : qualify ? config : 'baseline',
    seed: qualify ? Number(seed) : 313,
    repeats: phaseF ? profile.repeats : research ? 2 : qualify ? +repeats : 1,
  }
  const launchable = valid && !changed && canStart(agent, selected)
  const fixtureCount = fixtureSet === 'heldout_ext' || fixtureSet === 'train_v2' ? 30 : 10
  const description = phaseF
    ? <PhaseFDescription profile={profile} ready={!!health.landscape?.ready} />
    : changed
    ? 'Review the current model approvals before starting.'
    : adapter
    ? (compare
        ? `A/B comparison · All ${fixtureCount} fixtures on the baseline, then the candidate. `
        : `A/A control · Two batches of ${fixtureCount} fixtures on the same model. `) +
      (fixtureSet === 'train' || fixtureSet === 'train_v2'
        ? 'This checks training examples only. Model weights stay unchanged. '
        : '') +
      'Requires a passing diagnostic for the baseline and revision.'
    : research
    ? 'Phase E · Development only · 70 synthetic tasks · 7 arms with exclusions · 2 repeats · seed 313. ' +
      '902 trials may occupy the GPU for hours. ' +
      (selected === 'assistant_matched'
        ? 'Shared cap of 8,192 input plus output tokens per trial. '
        : 'Practical configurations. ') +
      (health.landscape?.ready
        ? 'Results are exploratory.'
        : 'Pass a diagnostic on this model and revision first.')
    : qualify
      ? 'Seven configurations · ' +
        (config === 'heldout' ? 63 : 49) * Number(repeats) +
        ' turns plus warm-up and interruption probes. Requires a passing diagnostic at this context with the same revision, model and digest.'
      : compatibility
        ? 'Runs the Windows offline test suite. No inference required.'
        : 'Checks model identity and GPU placement, then tests responses, memory, verified tools and interruption.'
  return (
    <form
      className="panel configure"
      onSubmit={async (e) => {
        e.preventDefault()
        if (launchable && (await agent.start(settings))) monitor()
      }}
    >
      <div className="bar">
        <h2>Approved test</h2>
        <code title={health.commit}>Verified checkout · {health.commit.slice(0, 10)}</code>
      </div>
      <div className="form-grid">
        <div className="field">
          Test suite
          <Select label="Test suite" value={selected} onChange={(v) => change(v as Settings['suite'])}>
            {options.map((s) => (
              <option key={s} value={s}>
                {suites[s]}
              </option>
            ))}
          </Select>
        </div>
        {adapter && (
          <Phase1AdapterControls
            model={settings.model}
            candidate={candidate?.candidate_model}
            selected={changed ? '' : settings.candidate_model ?? settings.model}
            onCandidate={(model) => {
              if (model === health.model) setApproval(null)
              else if (model === candidate?.candidate_model) setApproval(health)
            }}
            fixtureSet={fixtureSet}
            onChange={setFixtureSet}
          />
        )}
        {!compatibility && !adapter && (
          <>
            <div className="field">
              Approved model
              <Select label="Approved model" value={settings.model} onChange={() => {}}>
                <option>{health.model}</option>
              </Select>
            </div>
            <div className="field">
              Context window
              <Select label="Context window" value={settings.context} onChange={setContext}>
                {(research || phaseF ? [8192] : health.contexts).map((n) => (
                  <option key={n} value={n}>
                    {fmt(n)} tokens
                  </option>
                ))}
              </Select>
            </div>
          </>
        )}
        {phaseF && <PhaseFControls profile={profile} change={changeProfile} />}
        {qualify && (
          <>
            <div className="field">
              Configuration
              <Select
                label="Configuration"
                value={config}
                onChange={(v) => configure(v as Settings['configuration'])}
              >
                <option value="baseline">Baseline</option>
                <option value="heldout">Held-out</option>
              </Select>
            </div>
            <div className="field">
              Repetitions
              <Select label="Repetitions" value={repeats} onChange={repeat}>
                {[1, 2, 3, 4, 5].map((n) => (
                  <option key={n}>{n}</option>
                ))}
              </Select>
            </div>
            <label className="field">
              Schedule seed
              <input
                inputMode="numeric"
                value={seed}
                onChange={(e) => setSeed(e.target.value)}
                aria-invalid={!valid}
              />
            </label>
          </>
        )}
      </div>
      {!valid && <div className="notice">Use a whole number from 0 to 2,147,483,647.</div>}
      {changed && <div className="notice" role="alert">Approval changed. Select a candidate again.</div>}
      {adapter ? (
        <details className="digest" open>
          <summary>Approved SHA-256 digests</summary>
          <Facts items={[
            ['Baseline digest', <code>{health.digest}</code>],
            ['Candidate digest', changed ? null : <code>{settings.candidate_digest ?? health.digest}</code>],
          ]} />
        </details>
      ) : !compatibility && (
        <details className="digest">
          <summary>Approved SHA-256 digest</summary>
          <code>{health.digest}</code>
        </details>
      )}
      <div className="bar">
        <p>{description}</p>
        <button className="primary" type="submit" disabled={!launchable}>
          <Play size={15} />
          {phaseF ? 'Run ' + presets[profile.preset] : adapter
            ? 'Run Phase 1 adapter'
            : research
            ? 'Run pilot'
            : selected === 'diagnostic'
              ? 'Run Diagnostic'
              : qualify
                ? 'Run Qualification'
                : 'Run Compatibility'}
        </button>
      </div>
    </form>
  )
}

function LiveSample({ agent }: { agent: Agent }) {
  const live = useFreshHealth(agent)
  const gpu = live?.gpu
  return (
    <small>
      {gpu
        ? 'Device sample · GPU ' +
          (gpu.utilization_pct == null ? 'unavailable' : gpu.utilization_pct + '%') +
          ' · VRAM ' +
          fmt(gpu.total_mib - gpu.free_mib) +
          ' MiB'
        : agent.health && !live
          ? 'Stale readings'
          : 'Device sample unavailable'}
      {agent.observedAt !== null && (
        <>
          {' '}
          · <ObservationTime at={agent.observedAt} live={!!live} />
        </>
      )}
    </small>
  )
}

export function RunBar({
  agent,
  monitor,
  open,
  archived,
}: {
  agent: Agent
  monitor?: () => void
  open: (id: string) => void
  archived?: Entry
}) {
  const p = agent.progress
  const run = p?.run ?? agent.health?.latest
  if (!run || p?.removed || (!p && !archived)) return null
  const last = p?.events.at(-1)
  const qualification =
    run.settings.suite === 'qualification' || standardized(run.settings.suite) || pilot(run.settings.suite) || run.settings.suite === 'phase_f'
  const active = running(run)
  const syncing = qualification && !active && !archived && !p?.archived
  const status = syncing ? 'syncing' : (archived?.status ?? run.status)
  return (
    <section className="panel run-bar">
      <div>
        <div className="title">
          <Activity size={16} />
          <strong>{suites[run.settings.suite]}</strong>
          <ExecutionStatus status={status} />
        </div>
        <small>
          {date(run.utc)} · {last ? eventName(last) : run.id.slice(0, 10)}
          {!syncing && status !== 'completed' && run.error && ' · ' + run.error}
        </small>
        {active && run.settings.suite === 'phase_f' && p && <TrialProgress run={run} events={p.events} />}
        {active && (!monitor || run.settings.suite === 'phase_f') && <LiveSample agent={agent} />}
      </div>
      <div className="actions">
        {active && (
          <button
            className="secondary danger"
            onClick={agent.cancel}
            disabled={agent.busy || !agent.health || run.status !== 'running'}
          >
            <Square size={13} />
            Cancel
          </button>
        )}
        {monitor && p && (
          <button className="secondary" onClick={monitor}>
            View progress
          </button>
        )}
        {archived && (
          <>
            {!monitor && <small>Saved to History</small>}
            <button className="secondary" onClick={() => open(archived.id)}>
              View results
              <ArrowRight size={14} />
            </button>
          </>
        )}
      </div>
    </section>
  )
}

export function ConnectionNotice({ agent }: { agent: Agent }) {
  return (
    <>
      {agent.warning && (
        <div className="notice">
          <span>{agent.warning} Retrying automatically.</span>
          <div className="spacer" />
          <button className="secondary" disabled={agent.busy} onClick={agent.reconnect}>
            Retry now
          </button>
        </div>
      )}
      {agent.error && (
        <div className="notice" role="alert">
          <span>{agent.error}</span>
          <div className="spacer" />
          <button className="secondary" onClick={agent.dismiss}>
            Dismiss
          </button>
        </div>
      )}
    </>
  )
}

export function Tests({
  agent,
  monitor,
  open,
  archived,
  focusSuite,
}: {
  agent: Agent
  monitor: () => void
  open: (id: string) => void
  archived?: Entry
  focusSuite?: string
}) {
  const [confirm, setConfirm] = useState(false)
  const page = useRef<HTMLDivElement>(null)
  const h = agent.health
  const live = useFreshHealth(agent)
  const target = stages.find((stage) => stage.key === focusSuite && !standardized(stage.suite))
  const available = target && h?.suites.includes(target.suite)
  const unpaired = !h && agent.checked && !agent.warning
  const pending = agent.warning ? 'Reconnecting' : 'Checking pairing…'
  return (
    <div className="page tests-page" ref={page}>
      <div className="bar">
        <h1>Windows workstation</h1>
        {(h || agent.warning) && (
          <button
            className="link"
            disabled={agent.busy || agent.reporting || agent.updating}
            onClick={() => setConfirm(true)}
          >
            Forget device
          </button>
        )}
      </div>
      <div className="subtitle">
        <span>
          <Monitor />
          {h?.device ?? 'Windows agent'}
        </span>
        <span className={live ? 'good' : h ? 'warn' : 'muted'}>
          <i className="dot" />
          {live ? 'Connected via Tailscale' : h ? 'Stale readings' : unpaired ? 'Not paired' : pending}
        </span>
        <ObservationTime at={agent.observedAt} live={!!live} />
        {h && <span>Protocol v{h.v}</span>}
      </div>
      <ConnectionNotice agent={agent} />
      {target && (
        <div className="notice neutral">
          <strong>{target.label}</strong>
          <span>
            {!h
              ? 'Connect the Windows agent to check availability.'
              : !available
                ? 'This agent does not offer this test.'
                : target.suite === 'qualification'
                  ? 'Choose Cognitive qualification, then set Configuration to ' +
                    (target.key === 'heldout' ? 'Held-out.' : 'Baseline.')
                  : 'Choose ' + suites[target.suite] + ' under Test suite.'}
          </span>
          {available && (
            <button
              type="button"
              className="link"
              onClick={() => page.current?.querySelector<HTMLSelectElement>('.configure select')?.focus()}
            >
              Find controls
            </button>
          )}
        </div>
      )}
      <RunBar agent={agent} monitor={monitor} open={open} archived={archived} />
      {h ? (
        <>
          {live ? (
            <Hardware health={live} />
          ) : (
            <div className="notice">
              Waiting for fresh workstation readings.
              <button className="secondary" disabled={agent.busy} onClick={agent.reconnect}>
                Retry now
              </button>
            </div>
          )}
          <Configure health={h} agent={agent} monitor={monitor} />
        </>
      ) : (
        unpaired && <Pair agent={agent} />
      )}
      {confirm && (
        <Modal title="Forget this Windows device?" close={() => setConfirm(false)}>
          <p>
            This removes the pairing from your Mac. It will not cancel work on Windows. Revoke the pairing on
            Windows before generating a new code. Archived reports stay on this Mac.
          </p>
          <div className="actions">
            <button className="secondary" onClick={() => setConfirm(false)}>
              Keep pairing
            </button>
            <button
              className="secondary danger"
              disabled={agent.busy || agent.reporting || agent.updating}
              onClick={() => {
                setConfirm(false)
                void agent.forget()
              }}
            >
              Forget device
            </button>
          </div>
        </Modal>
      )}
    </div>
  )
}
