import { useState } from 'react'
import { ArrowRight, Layers3 } from 'lucide-react'
import { type Benchmark, suites } from '../agent'
import type { Entry } from '../library'
import { date, duration, fmt, pct, Select, RecordView } from '../shared'
import { useSource } from '../sources'
import {
  accuracy,
  archived,
  arms,
  changes,
  key,
  metricName,
  modes,
  paired,
  summarize,
  type Trial,
  type Report,
  type Metric,
} from './analysis'
import type { Result } from './registry'

type Selection = { suite: Benchmark; rows: Trial[]; metric: Metric }
const name = (v: string) => v.replaceAll('_', ' ')
function rate(rows: Trial[], metric: Metric) {
  const { rate, hits, n, missing } = accuracy(rows, metric)
  return (
    (n ? pct(rate) + ' · ' + hits + '/' + n : 'Not measured') + (missing ? ' · ' + missing + ' ungraded' : '')
  )
}
export function Overview({
  rows,
  suite,
  metric,
  inspect,
  browse,
}: Selection & { inspect: () => void; browse: () => void }) {
  const categories = [...new Set(rows.map((r) => r.category))]
  const pair = paired(rows, metric)
  return (
    <section className="panel land-card">
      <div className="bar">
        <h2>
          <Layers3 size={16} /> {metricName[metric]}
        </h2>
        <button className="link" onClick={browse}>
          View prompts <ArrowRight size={13} />
        </button>
      </div>
      {!rows.length ? (
        <div className="land-blank">
          <h2>No {suites[suite]} measurements</h2>
          <p>
            Run the four public prompts with both configurations, or explore the scripted fixture to inspect
            the scoring path.
          </p>
          <p>
            {suite === 'ifeval'
              ? 'Strict and loose checks cover commas, placeholders, prompt repetition, title and JSON.'
              : 'Two math and two physics questions from the public validation split.'}
          </p>
        </div>
      ) : (
        <>
          {modes.map((arm) => {
            const block = rows.filter((r) => r.arm === arm)
            const a = accuracy(block, metric)
            return (
              <div key={arm} className={'land-score ' + arm}>
                <div className="bar">
                  <strong>{arms[arm]}</strong>
                  <span>{rate(block, metric)}</span>
                </div>
                {a.rate !== null && (
                  <div className="land-track">
                    <i style={{ width: a.rate * 100 + '%' }} />
                  </div>
                )}
              </div>
            )
          })}
          <div className="land-table">
            <table>
              <thead>
                <tr>
                  <th>Category</th>
                  <th>Bare</th>
                  <th>Full</th>
                </tr>
              </thead>
              <tbody>
                {categories.map((c) => (
                  <tr key={c}>
                    <th>{name(c)}</th>
                    {modes.map((arm) => (
                      <td key={arm}>
                        {rate(
                          rows.filter((r) => r.category === c && r.arm === arm),
                          metric,
                        )}
                      </td>
                    ))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <p>
            {pair.delta === null ? (
              'No jointly graded pairs.'
            ) : (
              <>
                Full minus bare · {pair.delta > 0 ? '+' : ''}
                {fmt(pair.delta)} pp across {pair.n} graded pairs · {pair.fullOnly} Full-only passes ·{' '}
                {pair.bareOnly} bare-only passes
              </>
            )}
          </p>
          <button className="link" onClick={inspect}>
            Inspect efficiency <ArrowRight size={13} />
          </button>
        </>
      )}
      <small>
        Accuracy uses graded turns only. Smoke samples are too small for population or ranking claims.
        Repetitions reuse the same examples.
      </small>
    </section>
  )
}

type CompareProps = Selection & {
  report?: Report
  category: string
  results: Result[]
  condensed?: boolean
  more?: () => void
}
export function Comparison({
  rows,
  metric,
  suite,
  report,
  results,
  condensed,
  more,
  category,
}: CompareProps) {
  const [mode, configure] = useState('')
  const [context, windowSize] = useState('')
  const [tools, allow] = useState('')
  const [from, since] = useState('')
  const [source, choose] = useState('')
  const [equal, restrict] = useState(true)
  const match = (c: number | null, t: boolean | null, d: string, e: string) =>
    (!context || String(c) === context) &&
    (!tools || String(t) === tools) &&
    (!from || d.slice(0, 10) >= from) &&
    (!source || source === e)
  const visible = !report
    ? !source && !from && !context && !tools
    : match(
        report.manifest.context,
        false,
        report.utc,
        report.scope === 'live' ? 'locally_measured' : 'fixture',
      )
  const local = visible ? modes.filter((arm) => !mode || mode === arm) : []
  const other = results.filter((r) => r.suite === suite && r.metric === metric)
  const external = other.filter((r) => match(r.context, r.tools, r.date, r.evidence) && !mode && !category)
  const names = ['Other open weights', 'OpenAI · GPT', 'Anthropic · Claude', 'Google · Gemini']
  return (
    <section className="panel land-card">
      <div className="bar">
        <h2>
          {suites[suite]} · {metricName[metric]}
        </h2>
        {condensed ? (
          <button className="link" onClick={more}>
            Compare sources <ArrowRight size={14} />
          </button>
        ) : (
          <label>
            <input type="checkbox" checked={equal} onChange={(e) => restrict(e.target.checked)} /> Equal
            conditions only
          </label>
        )}
      </div>
      {!condensed && (
        <div className="land-controls">
          <Select label="Mode" value={mode} onChange={configure}>
            <option value="">All modes</option>
            <option value="bare">Bare</option>
            <option value="full">Full</option>
          </Select>
          <Select label="Context" value={context} onChange={windowSize}>
            <option value="">All contexts</option>
            {[...new Set([8192, ...other.map((r) => r.context)])].map((c) => (
              <option key={String(c)} value={String(c)}>
                {c ? fmt(c) + ' tokens' : 'Unknown'}
              </option>
            ))}
          </Select>
          <Select label="Tools" value={tools} onChange={allow}>
            <option value="">All tools</option>
            <option value="false">Tools off</option>
            <option value="true">Tools on</option>
            <option value="null">Unknown</option>
          </Select>
          <Select label="Source type" value={source} onChange={choose}>
            <option value="">All sources</option>
            {[
              'locally_measured',
              'published_first_party',
              'independent_third_party',
              'estimated',
              'fixture',
            ].map((s) => (
              <option key={s} value={s}>
                {name(s)}
              </option>
            ))}
          </Select>
          <label>
            From <input type="date" value={from} onChange={(e) => since(e.target.value)} />
          </label>
        </div>
      )}
      <div className="land-table">
        <table>
          <thead>
            <tr>
              <th>Model</th>
              <th>Accuracy · n</th>
              <th>Runtime OK</th>
              <th>Median latency</th>
              <th>Tokens / task</th>
              <th>Evidence</th>
            </tr>
          </thead>
          <tbody>
            {local.map((arm) => {
              const subset = rows.filter((r) => r.arm === arm)
              const s = summarize(subset, metric)
              return (
                <tr key={arm}>
                  <th>{arms[arm]}</th>
                  <td>{rate(subset, metric)}</td>
                  <td>{subset.length ? s.success + ' / ' + subset.length : '—'}</td>
                  <td>{duration(s.p50)}</td>
                  <td>{fmt(s.perTask)}</td>
                  <td>{!report ? '—' : report.scope === 'live' ? 'Local' : 'Fixture'}</td>
                </tr>
              )
            })}
            {!mode &&
              !source &&
              !from &&
              !context &&
              !tools &&
              names.map((model) => (
                <tr key={model}>
                  <th>{model}</th>
                  <td>Not measured</td>
                  <td>—</td>
                  <td>—</td>
                  <td>—</td>
                  <td>Local gap</td>
                </tr>
              ))}
            {!local.length && (
              <tr>
                <td colSpan={6}>No local rows match these filters.</td>
              </tr>
            )}
          </tbody>
        </table>
      </div>
      <small>
        Same-run controls · equal task budgets · one metric at a time. No paired deltas are inferred from
        published results.
      </small>
      {!condensed &&
        (equal ? (
          <p>External results are excluded. Clear equal conditions to inspect citations separately.</p>
        ) : (
          <>
            <h3>External evidence · not directly comparable</h3>
            <p>
              Published protocols cannot be paired with this smoke sample. Category or local mode filters
              exclude whole-suite citations.
            </p>
            {!external.length && <small>No matching citations. Add dated records in References.</small>}
            {external.map((r) => (
              <details key={r.id}>
                <summary>
                  {r.provider} · {r.model} · {pct(r.value)} · n = {fmt(r.denominator)} · {name(r.evidence)} ·{' '}
                  {r.date}
                </summary>
                <p>
                  {r.citation} · {r.source}
                </p>
                <RecordView data={r} />
              </details>
            ))}
          </>
        ))}
    </section>
  )
}

export function Evolution({
  runs,
  candidate,
  compare,
  metric,
  category,
}: {
  runs: Entry[]
  candidate?: Report
  compare: () => void
  metric: Metric
  category: string
}) {
  const [selected, pick] = useState('')
  const id =
    runs.find((r) => r.id === selected)?.id ??
    runs.find((r) => candidate && r.utc < candidate.utc)?.id ??
    runs[0]?.id ??
    ''
  const source = useSource(id)
  const prior = candidate && archived(source.source?.remote, candidate.suite)
  const result = prior && candidate && changes(prior, candidate, metric)
  return (
    <section className="panel land-card">
      <div className="bar">
        <h2>Version history · {metricName[metric]}</h2>
        <button className="link" onClick={compare}>
          Compare qualifications <ArrowRight size={14} />
        </button>
      </div>
      {!candidate || candidate.scope !== 'live' || !runs.length ? (
        <p>
          Choose a local experiment with a second completed run of the same suite. Fixtures cannot establish
          an engine change.
        </p>
      ) : (
        <>
          <label>
            Baseline experiment{' '}
            <Select label="Baseline experiment" value={id} onChange={pick}>
              {runs.map((r) => (
                <option key={r.id} value={r.id}>
                  {date(r.utc)} · {r.id.slice(0, 8)}
                </option>
              ))}
            </Select>
          </label>
          <p>
            Candidate · {candidate.utc} · <code>{candidate.manifest.commit}</code>
          </p>
          {source.error ? (
            <p role="alert">{source.error}</p>
          ) : !prior ? (
            <p role="status">{source.source ? 'Invalid baseline report.' : 'Checking baseline…'}</p>
          ) : (
            <>
              <p>
                Baseline · {prior.utc} · <code>{prior.manifest.commit}</code>
              </p>
              {prior.manifest.commit === candidate.manifest.commit && (
                <p>Same commit · repeatability check only.</p>
              )}
              {result?.warnings.length ? (
                <div role="alert" className="notice">
                  Not directly comparable. {result.warnings.join(' ')}
                </div>
              ) : (
                <p>
                  Matched observations only. Four prompts cannot establish significance. No correction for
                  multiple comparisons.
                </p>
              )}
              <div className="land-table">
                <table>
                  <thead>
                    <tr>
                      <th>Arm / prompt / trial</th>
                      <th>Before</th>
                      <th>After</th>
                      <th>Signal</th>
                      <th>Reason</th>
                    </tr>
                  </thead>
                  <tbody>
                    {result?.rows
                      .filter((x) => !category || x.row.category === category)
                      .map(({ row, reason, prior, now, verdict }) => (
                        <tr key={key(row)}>
                          <th>{key(row)}</th>
                          {[prior, now].map((v, i) => (
                            <td key={i}>{v == null ? '—' : v ? 'Pass' : 'Miss'}</td>
                          ))}
                          <td
                            className={verdict === 'regressed' ? 'bad' : verdict === 'improved' ? 'good' : ''}
                          >
                            {verdict}
                          </td>
                          <td>{reason}</td>
                        </tr>
                      ))}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </>
      )}
    </section>
  )
}
