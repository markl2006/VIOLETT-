import { useState } from 'react'
import { ArrowUpRight, BookOpen, CircleHelp, FlaskConical, Play, ShieldCheck } from 'lucide-react'
import { PhaseFResults } from './phaseF/Results'
import { phaseFReport } from './phaseF/model'
import { ResearchResults } from './ResearchResults'
import { researchReport } from './research'
import { pilot, running, standardized, suites, type Agent, type Benchmark } from './agent'
import { canStart, ConnectionNotice } from './Tests'
import { date, Facts, fmt, Modal, RecordView, Select } from './shared'
import { type Entry } from './library'
import { useSource } from './sources'
import catalog from '../fixtures/smoke-catalog.json'
import examples from '../fixtures/smoke-injected.json'
import apache from '../../../benchmarks/standardized/Apache-2.0.txt?raw'
import mit from '../../../benchmarks/standardized/MIT.txt?raw'
import { archived, arms, metrics, metricName, type Report } from './landscape/analysis'
import { References, useRegistry } from './landscape/References'
import { Comparison, Evolution, Overview } from './landscape/Results'
import { Efficiency } from './landscape/Efficiency'
import './landscape.css'

const tabs = [
  'Overview',
  'Benchmarks',
  'Comparison',
  'Efficiency',
  'Evolution',
  'Models',
  'References',
] as const
type Props = {
  entries: Entry[]
  selected?: Entry
  focusSuite?: string
  agent: Agent
  monitor: () => void
  tests: () => void
  compare: () => void
  open: (id: string) => void
}
const benchmarks: Benchmark[] = ['ifeval', 'mmlu_pro']

function launchBlock(agent: Agent, suite: Benchmark, active: boolean) {
  const h = agent.health
  if (!h) return 'Pair or reconnect the Windows agent in Tests.'
  if (h.landscape?.v !== 1 || !h.suites.includes(suite)) return 'This agent has no approved Landscape preset.'
  if (active) return 'Another run is active.'
  if (!h.landscape.ready) return 'Pass a diagnostic for this revision and model in Tests.'
  if (!h.gpu || !h.ollama || h.error) return 'Check GPU and Ollama readiness in Tests.'
  if (!canStart(agent, suite)) return 'Waiting for the approved context and archive sync.'
  return ''
}

function Launch({
  suite,
  agent,
  monitor,
  tests,
}: { suite: Benchmark } & Pick<Props, 'agent' | 'monitor' | 'tests'>) {
  const [repeats, change] = useState('1')
  const h = agent.health
  const active = running(agent.progress?.run) || running(h?.latest)
  const reason = launchBlock(agent, suite, active)
  return (
    <section className="panel land-card">
      <div className="bar">
        <h2>
          <ShieldCheck size={16} /> Reviewed preset
        </h2>
        <span className={'chip ' + (reason ? 'muted' : 'good')}>
          {!h ? 'Offline' : reason ? 'Unavailable' : 'Ready'}
        </span>
      </div>
      <ConnectionNotice agent={agent} />
      <Facts
        items={[
          ['Model', h?.model ?? 'Requires pairing'],
          ['Local context', '8,192 tokens'],
          ['Arms', 'Bare Qwen + VIOLETT Full'],
          ['Schedule', '4 prompts · alternating order · seed 313'],
          ['Evidence', 'Closed book · tools off'],
          ['Revision', h?.commit ?? 'Unknown'],
        ]}
      />
      <div className="bar">
        <Select label="Smoke repetitions" value={repeats} onChange={change}>
          {[1, 2, 3].map((n) => (
            <option value={n} key={n}>
              {n} × 8 trials
            </option>
          ))}
        </Select>
        <button
          className="primary"
          disabled={!!reason}
          onClick={async () => {
            if (
              !reason &&
              h &&
              (await agent.start({
                suite,
                model: h.model,
                configuration: 'baseline',
                seed: 313,
                repeats: Number(repeats),
                context: 8192,
              }))
            )
              monitor()
          }}
        >
          <Play size={14} /> Run {suites[suite]}
        </button>
      </div>
      {reason && (
        <p>
          {reason}{' '}
          <button className="link" onClick={active ? monitor : tests}>
            {active ? 'Inspect run' : 'Open Tests'} <ArrowUpRight size={12} />
          </button>
        </p>
      )}
      <small>
        Runs the entire preset on Windows, even when viewing a fixture. Both arms share a total output cap.
        Full may use a second call.
      </small>
    </section>
  )
}

function Explorer({ suite }: { suite: Benchmark }) {
  const { adapter, tasks } = catalog.suites[suite]
  return (
    <>
      <section className="panel land-card">
        <div className="bar">
          <h2>Benchmark explorer</h2>
          <span className="chip review">
            {adapter.split} · {adapter.version}
          </span>
        </div>
        <p>{adapter.policy}</p>
        {tasks.map((t) => (
          <details key={t.task}>
            <summary>
              {t.task} · {t.category.replaceAll('_', ' ')}
            </summary>
            <blockquote>{t.prompt}</blockquote>
          </details>
        ))}
        <p>
          Public preset prompts only. Archived trace text stays restricted. Full evaluation is unavailable
          pending separate dataset and scorer review.
        </p>
        <details>
          <summary>Catalog provenance and scorer</summary>
          <RecordView data={adapter} />
        </details>
      </section>
      <section className="panel land-card">
        <h2>Planned adapters · disabled</h2>
        {catalog.planned.map((p) => (
          <details key={p.name}>
            <summary>{p.name}</summary>
            <p>
              {p.target} · {p.scoring}
            </p>
            <p>{p.blocker}</p>
          </details>
        ))}
      </section>
    </>
  )
}

function PilotArchive({ entries, selected, tests, compare, open, phaseF }: Props & { phaseF: boolean }) {
  const runs = entries.filter((e) => (phaseF ? e.suite === 'phase_f' : pilot(e.suite)) && e.complete && e.remoteId)
  const [requested, select] = useState(selected?.id ?? '')
  const entry = runs.find((e) => e.id === requested) ?? runs[0]
  const source = useSource(entry?.id ?? '')
  const study = researchReport(source.source?.remote)
  const development = phaseFReport(source.source?.remote)
  return (
    <>
      <section className="panel research-panel">
        <div className="bar">
          <h2>{phaseF ? 'Development experiments' : 'Tier 2 · Assistant research'}</h2>
          <div className="actions">
            <button className="secondary" onClick={compare}>
              Compare runs
            </button>
            <button className="primary" onClick={tests}>
              Open Tests <ArrowUpRight size={13} />
            </button>
          </div>
        </div>
        <p>
          {phaseF
            ? 'In Tests, run a diagnostic and choose Intelligence · Phase F. Start with Quick Check. All presets use isolated development tasks.'
            : 'In Tests, choose Assistant pilot after the Windows diagnostic. Practical and equal-budget runs share a synthetic workload. Both are exploratory and separate from Phase D smoke checks.'}
        </p>
        {entry ? (
          <div className="bar">
            <Select label="Assistant experiment" value={entry.id} onChange={select}>
              {runs.map((e) => (
                <option key={e.id} value={e.id}>
                  {phaseF ? e.metadata?.name || e.commit?.slice(0, 10) : pilot(e.suite) && suites[e.suite]} · {date(e.utc)} · {e.id.slice(0, 8)}
                </option>
              ))}
            </Select>
            <button className="link" onClick={() => open(entry.id)}>
              Open archive <ArrowUpRight size={13} />
            </button>
          </div>
        ) : (
          <small>No completed assistant pilots in History.</small>
        )}
      </section>
      {source.error && <p role="alert">{source.error}</p>}
      {entry && !source.source && !source.error && <p role="status">Opening pilot…</p>}
      {development && development.suite === entry?.suite ? (
        <PhaseFResults key={entry.id} report={development} />
      ) : source.source && (!study || study.suite !== entry?.suite) ? (
        <div className="notice">This archive has no matching completed pilot.</div>
      ) : (
        study && <ResearchResults key={entry.id} report={study} />
      )}
    </>
  )
}

export function Landscape(props: Props) {
  const { entries, selected, agent, monitor, open, tests, compare, focusSuite } = props
  const initialSuite = focusSuite ?? selected?.suite
  const [research, showResearch] = useState(initialSuite === 'phase_f' ? 'phase_f' : pilot(initialSuite) ? 'assistant' : '')
  const valid = entries.filter((e) => standardized(e.suite) && e.complete && e.remoteId && e.scope === 'live')
  const initial = valid.find((e) => e.id === selected?.id) ?? valid[0]
  const [suite, choose] = useState<Benchmark>(standardized(initial?.suite) ? initial.suite : 'ifeval')
  const [tab, view] = useState<(typeof tabs)[number]>('Overview')
  const [requested, select] = useState(initial?.id ?? '')
  const [method, show] = useState(false)
  const [loose, setLoose] = useState(false)
  const [category, group] = useState('')
  const book = useRegistry()
  const runs = valid.filter((e) => e.suite === suite)
  const sample = requested === 'fixture'
  const entry = sample ? undefined : (runs.find((e) => e.id === requested) ?? runs[0])
  const source = useSource(research ? '' : (entry?.id ?? ''))
  const remote = source.source?.remote
  const report = sample ? (examples[suite] as unknown as Report) : archived(remote, suite)
  const adapter = report?.manifest.adapter ?? catalog.suites[suite].adapter
  const metric = metrics(suite)[loose && suite === 'ifeval' ? 1 : 0]
  const results = book.active.filter((r) => r.kind === 'result')
  const categories = [...new Set(report?.rows.map((r) => r.category) ?? [])]
  const slice = categories.includes(category) ? category : ''
  const rows = report?.rows.filter((r) => !slice || r.category === slice) ?? []
  const model = report?.checks.model
  const gpu = report?.checks.gpu_before
  const query = tab !== 'References' && tab !== 'Benchmarks'
  const error =
    source.error || (source.source && !report ? 'This archive has no validated completed smoke report.' : '')
  const control = <Launch agent={agent} suite={suite} monitor={monitor} tests={tests} />
  function changeSuite(value: string) {
    showResearch(value === 'assistant' || value === 'phase_f' ? value : '')
    if (standardized(value)) {
      choose(value)
      select(sample ? 'fixture' : '')
      group('')
    }
  }
  const picker = (
    <Select label="Benchmark" value={research || suite} onChange={changeSuite}>
      {benchmarks.map((s) => (
        <option key={s} value={s}>
          {suites[s]}
        </option>
      ))}
      <option value="assistant">Assistant pilots · Phase E</option>
      <option value="phase_f">{suites.phase_f}</option>
      <optgroup label="Unavailable · see Benchmarks">
        {catalog.planned.map((p) => (
          <option key={p.name} disabled>
            {p.name}
          </option>
        ))}
      </optgroup>
    </Select>
  )
  if (research)
    return (
      <div className="page landscape">
        <div className="bar">
          <div>
            <h1>{research === 'phase_f' ? 'Intelligence Landscape' : 'Assistant pilots'}</h1>
            <p>{research === 'phase_f' ? 'Phase F · Development evidence' : 'Phase E · Verified completion'}</p>
          </div>
          {picker}
        </div>
        <PilotArchive key={research} {...props} phaseF={research === 'phase_f'} />
      </div>
    )
  return (
    <div className="page landscape">
      <div className="bar">
        <div>
          <h1>{suites[suite]}</h1>
          <p>
            {suite === 'ifeval' ? 'Instruction following' : 'Knowledge and reasoning'} · {adapter.version} ·{' '}
            {adapter.split} split
          </p>
        </div>
        <div className="actions">
          {picker}
          <button className="secondary" onClick={() => show(true)}>
            <BookOpen size={15} /> Methodology
          </button>
        </div>
      </div>
      <div className="tabs" role="group" aria-label="Landscape views">
        {tabs.map((t) => (
          <button key={t} aria-pressed={t === tab} onClick={() => view(t)}>
            {t}
          </button>
        ))}
      </div>
      {standardized(focusSuite) && (
        <div className="notice neutral">
          <strong>{suites[focusSuite]} smoke</strong>
          {suite === focusSuite ? (
            <span>Selected. Open Benchmarks to review the preset and public tasks.</span>
          ) : (
            <>
              <span>Currently viewing {suites[suite]}.</span>
              <button className="link" type="button" onClick={() => changeSuite(focusSuite)}>
                Switch to {suites[focusSuite]}
              </button>
            </>
          )}
        </div>
      )}
      {book.loading && <small role="status">Checking local citations…</small>}
      {book.blocked && (
        <div role="alert" className="notice">
          Cannot validate local references. Edits disabled. Your archive is separate.
        </div>
      )}
      {query && (
        <div className="bar land-controls">
          <div className="actions">
            <Select
              label="Experiment"
              value={sample ? 'fixture' : (entry?.id ?? '')}
              onChange={(id) => {
                select(id)
                group('')
              }}
            >
              {!runs.length && <option value="">No measured runs</option>}
              {runs.map((r) => (
                <option key={r.id} value={r.id}>
                  {date(r.utc)} · {r.id.slice(0, 8)}
                </option>
              ))}
              <option value="fixture">Injected fixture</option>
            </Select>
            {suite === 'ifeval' && tab !== 'Models' && (
              <Select label="Scoring rule" value={metric} onChange={(s) => setLoose(s === 'loose')}>
                {metrics(suite).map((m) => (
                  <option key={m} value={m}>
                    {metricName[m]}
                  </option>
                ))}
              </Select>
            )}
            {report && ['Overview', 'Comparison', 'Efficiency', 'Evolution'].includes(tab) && (
              <Select label="Category" value={slice} onChange={group}>
                <option value="">All categories</option>
                {categories.map((c) => (
                  <option key={c} value={c}>
                    {c.replaceAll('_', ' ')}
                  </option>
                ))}
              </Select>
            )}
          </div>
          {entry ? (
            <button className="link" onClick={() => open(entry.id)}>
              Saved report & trace <ArrowUpRight size={14} />
            </button>
          ) : !sample ? (
            <button className="link" onClick={() => select('fixture')}>
              <FlaskConical size={14} /> Explore fixture
            </button>
          ) : null}
        </div>
      )}
      {sample && query && (
        <div className="notice">
          <FlaskConical size={15} /> Scripted fixture · simulated model and GPU · harness timings only. No
          live model evidence.
        </div>
      )}
      {query &&
        entry &&
        !report &&
        (error ? (
          <div role="alert" className="notice">
            {error}
          </div>
        ) : (
          <p role="status">Checking saved report…</p>
        ))}
      {tab === 'Overview' && (
        <>
          <div className="land-columns">
            <Overview
              suite={suite}
              metric={metric}
              rows={rows}
              inspect={() => view('Efficiency')}
              browse={() => view('Benchmarks')}
            />
            {control}
          </div>
          <Comparison
            key={suite}
            rows={rows}
            metric={metric}
            suite={suite}
            report={report}
            category={slice}
            results={results}
            condensed
            more={() => view('Comparison')}
          />
        </>
      )}
      {tab === 'Benchmarks' && (
        <div className="land-columns">
          <div>
            <Explorer suite={suite} />
          </div>
          {control}
        </div>
      )}
      {tab === 'Comparison' && (
        <Comparison
          key={suite}
          rows={rows}
          metric={metric}
          suite={suite}
          report={report}
          category={slice}
          results={results}
        />
      )}
      {tab === 'Efficiency' &&
        (report ? (
          <Efficiency
            rows={rows}
            metric={metric}
            events={remote?.events ?? []}
            report={report}
            id={entry?.id}
          />
        ) : (
          <div className="empty">
            <CircleHelp />
            <h2>No task telemetry</h2>
            <p>
              Select a completed report or open a scripted fixture. Published scores alone lack per-call
              usage.
            </p>
          </div>
        ))}
      {tab === 'Evolution' && (
        <Evolution
          key={entry?.id ?? suite}
          candidate={report}
          category={slice}
          runs={runs.filter((e) => e.id !== entry?.id)}
          compare={compare}
          metric={metric}
        />
      )}
      {tab === 'Models' && (
        <>
          <section className="panel land-card">
            <h2>Local weights · {sample ? 'simulated' : model ? 'agent verified' : 'not measured'}</h2>
            <Facts
              items={[
                ['Provider · family', 'Ollama · Qwen3.5 9B'],
                ['Modes', arms.bare + ' / ' + arms.full],
                ['Checked UTC', report?.utc],
                ['Tag · quantization', model && model.tag + ' · ' + model.quantization],
                ['Weight digest', model?.digest],
                ['Server', report?.checks.version],
                ['Runtime context', model?.context],
                ['Sampling', model && 'Thinking off · temperature and top-p unspecified'],
                ['Model parameters hash', model?.parameters_sha256],
                ['Chat template hash', model?.template_sha256],
              ]}
            />
            <p>
              Other open weights and frontier models have no execution permission. Add dated published
              evidence under References.
            </p>
          </section>
          <section className="panel land-card">
            <h2>External models · reviewed records</h2>
            {!book.active.length && (
              <p>OpenAI GPT · Anthropic Claude · Google Gemini · other open weights — Not measured</p>
            )}
            {book.active.map((r) => (
              <details key={r.id}>
                <summary>
                  {r.provider} · {r.family} · {r.model} ·{' '}
                  {r.kind === 'price' ? 'API tariff' : 'External result'} · {r.date}
                </summary>
                <RecordView data={r} />
              </details>
            ))}
          </section>
        </>
      )}
      {tab === 'References' && <References book={book} />}
      {method && (
        <Modal title="Methodology and provenance" close={() => show(false)}>
          <p>
            {report
              ? sample
                ? 'Offline fixture with synthetic hardware readings and scripted responses.'
                : 'Paired local experiment with verified archive digest.'
              : 'Current public preset. No validated experiment selected.'}{' '}
            The explorer shows the bundled catalog. Historical results use their own recorded method.
          </p>
          <h3>
            {adapter.dataset} · {adapter.split} · {adapter.version}
          </h3>
          <p>{adapter.policy}</p>
          <Facts
            items={[
              ['Source', adapter.source],
              ['Retrieved', adapter.retrieved],
              ['Revision', adapter.revision],
              ['Scorer SHA-256', adapter.scorer_sha256],
              ['Prompt SHA-256', adapter.prompt_sha256],
              ['Sample SHA-256', adapter.dataset_sha256],
              ['Archive SHA-256', entry?.id],
              ['Run ID', remote?.run.id],
              ['UTC', report?.utc],
              ['Engine commit', sample ? 'Simulated' : report?.manifest.commit],
              ['Hardware', gpu && gpu.name + ' · driver ' + gpu.driver],
              ['Model', model?.tag],
              ['Digest', model?.digest],
              ['Repetitions', report?.repeats],
              ['Seed', report?.seed],
              [
                'Response budget',
                report &&
                  fmt(report.manifest.output_tokens) +
                    ' tokens · Bare 1 call · Full up to ' +
                    report.manifest.max_calls +
                    ' calls · ' +
                    report.manifest.seconds +
                    ' s',
              ],
            ]}
          />
          <p>
            The host also limits each response to as many UTF-8 bytes as the remaining output tokens. The
            input size bound is 6,144 bytes including framing. Each successful turn has equal weight. Failures
            stay in runtime counts. No inference seed guarantee. Repeated prompts are dependent. With four
            examples, subgroup changes are descriptive only. No population intervals, rankings or
            multiple-comparison claims.
          </p>
          <p>
            Missing values appear as — or Not measured. Published and estimated figures are self-reported
            citations and never qualify as paired scores. No API calls. Prices are estimates.
          </p>
          {report && (
            <details>
              <summary>Recorded protocol</summary>
              <RecordView data={report.manifest} />
            </details>
          )}
          <details>
            <summary>{adapter.license} · dataset notice</summary>
            <p>
              Selected examples and adapted checks from Google Research and TIGER-Lab. Public prompts
              formatted for inspection.
            </p>
            <pre>{suite === 'ifeval' ? apache : mit}</pre>
          </details>
        </Modal>
      )}
    </div>
  )
}
