import { useState } from 'react'
import type { Observation } from '../agent'
import { duration, fmt, pct, Select } from '../shared'
import { median } from '../report'
import {
  arms,
  callTokens,
  key,
  known,
  metricName,
  modes,
  summarize,
  underBudget,
  workload,
  type Trial,
  type Report,
  type Metric,
} from './analysis'
import { dollars } from './References'
import { energy } from './registry'

type Block = ReturnType<typeof summarize>
type Sample = { mode: keyof typeof arms; block: Block }
function Distribution({ samples, source, metric }: { samples: Sample[]; source: string; metric: Metric }) {
  const points = samples.filter(({ block: b }) => b.perTask !== null && b.rate !== null)
  const max = Math.max(1, ...points.map(({ block: b }) => Math.ceil(b.perTask! * 1.1)))
  return (
    <section className="panel land-card">
      <div className="bar">
        <h2>{metricName[metric]} × tokens per logical task</h2>
        <small>{source}</small>
      </div>
      {!points.length ? (
        <p>Not measured. Each plotted arm needs graded turns and complete token usage.</p>
      ) : (
        <div role="group" aria-label="Accuracy versus mean tokens" className="land-plot">
          {[0, 0.5, 1].map((v) => (
            <div className="gridline" key={v} style={{ bottom: 100 * v + '%' }}>
              <span>{pct(v)}</span>
            </div>
          ))}
          {[0, 0.25, 0.5, 0.75, 1].map((v) => (
            <span className="tick" key={v} style={{ left: 100 * v + '%', top: '100%' }}>
              {fmt(max * v)}
            </span>
          ))}
          {points.map(({ mode, block: b }) => {
            const description = [
              arms[mode],
              pct(b.rate),
              fmt(b.perTask) + ' tokens',
              duration(b.p50) + ' median',
              source,
            ].join(' · ')
            return (
              <span
                key={mode}
                aria-label={description}
                role="img"
                tabIndex={0}
                title={description}
                className={'land-point ' + mode}
                style={{ left: (100 * b.perTask!) / max + '%', bottom: 100 * b.rate! + '%' }}
              />
            )
          })}
        </div>
      )}
      <div className="land-controls">
        {samples.map(({ mode, block: b }) => (
          <span key={mode} className={mode}>
            <i className="dot" /> {arms[mode]} · {pct(b.rate)} ({b.hits}/{b.n}) · {fmt(b.perTask)} tokens ·{' '}
            {duration(b.p50)} median
          </span>
        ))}
      </div>
      <small>
        Coincident points share a centre. Server tokens are a workload proxy. External citations lack matched
        per-call data.
      </small>
    </section>
  )
}

const fields = {
  watts: 'Incremental W',
  usd: 'USD / kWh',
  pue: 'PUE (optional)',
  hourly: 'Hardware USD / active hour (optional)',
}
function Estimate({ samples }: { samples: Sample[] }) {
  const [form, set] = useState({ watts: '', usd: '', pue: '', hourly: '' })
  const read = (s: string) => (s === '' ? null : /^\d+(?:\.\d+)?$/.test(s) ? Number(s) : NaN)
  return (
    <section className="panel land-card">
      <h2>Local cost estimate</h2>
      <p>
        No API charge for local inference. Enter average incremental system power during measured turns and a
        tariff. Optional depreciation uses your active-hour rate including utilization assumptions.
      </p>
      <div className="land-controls">
        {(Object.keys(fields) as (keyof typeof fields)[]).map((k) => (
          <label className="field" key={k}>
            {fields[k]}
            <input
              type="text"
              inputMode="decimal"
              maxLength={12}
              value={form[k]}
              onChange={(e) => set({ ...form, [k]: e.target.value })}
            />
          </label>
        ))}
      </div>
      <div className="land-table">
        <table>
          <thead>
            <tr>
              <th>Mode</th>
              <th>Turn time</th>
              <th>kWh</th>
              <th>Electricity</th>
              <th>Hardware</th>
              <th>Total USD</th>
              <th>USD / pass</th>
            </tr>
          </thead>
          <tbody>
            {samples.map(({ mode, block: b }) => {
              const e = energy(b.elapsed, read(form.watts), read(form.usd), read(form.pue), read(form.hourly))
              return (
                <tr key={mode}>
                  <th>{arms[mode]}</th>
                  <td>{duration(b.elapsed)}</td>
                  <td>{e ? e.kwh.toPrecision(4) : '—'}</td>
                  <td>{e ? dollars(e.electricity) : '—'}</td>
                  <td>{e?.depreciation == null ? '—' : dollars(e.depreciation)}</td>
                  <td>{e ? dollars(e.total) : '—'}</td>
                  <td>{e && b.hits ? dollars(e.total / b.hits) : '—'}</td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </div>
      <small>
        Estimates use all selected turns including failures. Setup, idle time and warmup excluded. Blank
        options excluded. PUE must be ≥ 1. No metered energy. Dated API estimates are in References.
      </small>
    </section>
  )
}

export function Efficiency({
  rows,
  metric,
  report,
  events,
  id,
}: {
  rows: Trial[]
  metric: Metric
  report: Report
  events: Observation[]
  id?: string
}) {
  const [unit, choose] = useState<'tokens' | 'seconds'>('tokens')
  const [budget, limit] = useState('')
  const samples = modes.map((mode) => ({
    mode,
    block: summarize(
      rows.filter((r) => r.arm === mode),
      metric,
      events,
    ),
  }))
  const advertised = events.find((e) => e.kind === 'model_identity')?.data.advertised_context
  const cpu = events
    .filter((e) => e.kind === 'system_sample')
    .map((e) => e.data.cpu_pct)
    .filter(known)
  const context = report.manifest.context
  return (
    <>
      <Distribution
        metric={metric}
        samples={samples}
        source={id ? 'Archive ' + id.slice(0, 12) : 'Injected fixture'}
      />
      <section className="panel land-card">
        <h2>Work per configuration</h2>
        <div className="land-table">
          <table>
            <thead>
              <tr>
                <th>Mode</th>
                <th>Runtime OK</th>
                <th>Ungraded</th>
                <th>Calls · extra</th>
                <th>Input</th>
                <th>Output</th>
                <th>Repair subset</th>
                <th>Decode tok/s</th>
                <th>Tokens / pass</th>
                <th>Tasks / s</th>
              </tr>
            </thead>
            <tbody>
              {samples.map(({ mode, block: b }) => (
                <tr key={mode}>
                  <th>{arms[mode]}</th>
                  <td>
                    {b.success} / {b.rows.length}
                  </td>
                  <td>{b.missing}</td>
                  <td>
                    {b.calls.length} · {b.extraCalls}
                  </td>
                  <td>{fmt(b.input)}</td>
                  <td>{fmt(b.output)}</td>
                  <td>{fmt(b.repairTokens)}</td>
                  <td>{fmt(b.decodeRate)}</td>
                  <td>{fmt(b.perPass)}</td>
                  <td>{fmt(b.throughput)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <small>
          All attempted tasks, including failures. Extra counts calls after the first. Repair tokens are
          already included. Hidden reasoning and independent planning token counts are unavailable. A missing
          call count or token reading leaves its total unknown.
        </small>
        <div className="land-controls">
          <strong>Pass within budget</strong>
          <Select
            label="Budget unit"
            value={unit}
            onChange={(s) => {
              choose(s === 'tokens' ? 'tokens' : 'seconds')
              limit('')
            }}
          >
            <option value="tokens">Tokens per task</option>
            <option value="seconds">Seconds per task</option>
          </Select>
          <input
            aria-label="Budget per task"
            placeholder="Limit"
            value={budget}
            inputMode="decimal"
            onChange={(e) => limit(e.target.value)}
          />
          {samples.map(({ mode, block: b }) => (
            <span key={mode}>
              {arms[mode]} · {pct(underBudget(b.rows, metric, unit, Number(budget)))}
            </span>
          ))}
        </div>
        <small>
          Retrospective fraction of attempts passing within the same cap. No work is rerun or truncated.
          Tokens are a workload proxy.
        </small>
        <details>
          <summary>Logical tasks and individual calls</summary>
          <div className="land-table">
            <table>
              <thead>
                <tr>
                  <th>Task / trial</th>
                  <th>Call</th>
                  <th>Input</th>
                  <th>Output</th>
                  <th>Call tokens</th>
                  <th>Task tokens</th>
                  <th>Task latency</th>
                  <th>Outcome</th>
                </tr>
              </thead>
              <tbody>
                {rows.flatMap((r) =>
                  (r.calls.length ? r.calls : [null]).map((c, i) => (
                    <tr key={key(r) + '/' + i}>
                      <th>{key(r)}</th>
                      <td>{c ? i + 1 + (c.completed ? '' : ' · partial') : 'None'}</td>
                      <td>{fmt(c?.input_tokens)}</td>
                      <td>{fmt(c?.output_tokens)}</td>
                      <td>{fmt(c && callTokens(c))}</td>
                      <td>{i === 0 ? fmt(workload(r)) : ''}</td>
                      <td>{i === 0 ? duration(r.elapsed_ns) : ''}</td>
                      <td>
                        {i === 0
                          ? (r.error ??
                            (r.scores[metric] == null ? 'Ungraded' : r.scores[metric] ? 'Pass' : 'Miss'))
                          : ''}
                      </td>
                    </tr>
                  )),
                )}
              </tbody>
            </table>
          </div>
        </details>
      </section>
      <section className="panel land-card">
        <h2>Context and placement</h2>
        <div className="land-table">
          <table>
            <thead>
              <tr>
                <th>Tokens</th>
                <th>Advertised</th>
                <th>Configured</th>
                <th>Loaded</th>
                <th>Usable limit</th>
                <th>Peak input</th>
                <th>Peak window</th>
              </tr>
            </thead>
            <tbody>
              {samples.map(({ mode, block: b }) => (
                <tr key={mode}>
                  <th>{arms[mode]}</th>
                  <td>{known(advertised) ? fmt(advertised) : '—'}</td>
                  <td>{fmt(context)}</td>
                  <td>{fmt(b.loaded)}</td>
                  <td>Not measured</td>
                  <td>
                    {fmt(b.inputPeak)} · {pct(b.inputPeak === null ? null : b.inputPeak / context)}
                  </td>
                  <td>
                    {fmt(b.peak)} · {pct(b.peak === null ? null : b.peak / context)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <small>
          Peak is the highest single call’s input plus output over the configured context. No external
          retrieval or memory reach. Truncation disabled. A loaded window does not demonstrate a usable
          maximum.
        </small>
        <div className="land-table">
          <table>
            <thead>
              <tr>
                <th>Sampling</th>
                <th>Snapshots</th>
                <th>Placement</th>
                <th>VRAM peak MiB</th>
                <th>Model MiB</th>
                <th>GPU median</th>
                <th>RAM peak GiB</th>
              </tr>
            </thead>
            <tbody>
              {samples.map(({ mode, block: b }) => (
                <tr key={mode}>
                  <th>{arms[mode]}</th>
                  <td>{b.samples.length}</td>
                  <td>
                    {[
                      ...new Set(b.samples.map((s) => s.provider.placement + ' · ' + s.provider.residency)),
                    ].join(', ')}
                  </td>
                  <td>{fmt(b.vram)}</td>
                  <td>{fmt(b.allocated)}</td>
                  <td>
                    {fmt(median(b.utilization))}% · n={b.utilization.length}
                  </td>
                  <td>{fmt(b.memory)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <small>
          Before and after each turn · sampled system and GPU usage · model allocation from Ollama. Whole-run
          system CPU median {fmt(median(cpu))}% (n={cpu.length}). Spikes may be missed. Process CPU, process
          RAM and attributed GPU time are unavailable.
        </small>
      </section>
      <div className="land-columns">
        {samples.map(({ mode, block: b }) => (
          <section key={mode} className="panel land-card">
            <h2>{arms[mode]} · successful turns</h2>
            <div className="land-table">
              <table>
                <thead>
                  <tr>
                    <th>Timing</th>
                    <th>n / OK</th>
                    <th>p50</th>
                    <th>p95</th>
                    <th>p99</th>
                  </tr>
                </thead>
                <tbody>
                  {b.timings.map((t) => (
                    <tr key={t.name}>
                      <th>{t.name}</th>
                      <td>
                        {t.n} / {b.success}
                      </td>
                      <td>{duration(t.median)}</td>
                      <td>{duration(t.p95)}</td>
                      <td>{duration(t.p99)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <small>
              Outside adapter is a host overhead estimate including instrumentation. Server durations overlap
              with task time. Nearest-rank p95 needs 20 samples and p99 needs 100.
            </small>
          </section>
        ))}
      </div>
      <Estimate samples={samples} />
    </>
  )
}
