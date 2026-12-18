import { useState } from 'react'
import type { Observation } from './agent'
import { median, armLabels, type Arm } from './report'
import { duration, fmt, pct, Select } from './shared'
import { number, text } from './Trace'

type Measurement = Observation['data']

// Require enough observations for at least one sample in the upper tail.
// Use nearest rank for tails and retain the reader's midpoint median convention.
export function percentile(values: number[], p: 95 | 99) {
  if (values.length < (p === 95 ? 20 : 100)) return null
  const ordered = [...values].sort((a, b) => a - b)
  return ordered[Math.ceil((values.length * p) / 100) - 1]
}

export function summarize(rows: Measurement[]) {
  const total = (field: string) => {
    let value = 0
    for (const row of rows) {
      const sample = number(row[field])
      if (sample == null) return null
      value += sample
    }
    return rows.length ? value : null
  }
  const scored = rows.filter((r) => typeof r.correct === 'boolean').length
  const successes = rows.filter((row) => row.correct === true).length
  const verified = (field: string) => {
    const value = total(field)
    return !successes || value == null ? null : value / successes
  }
  const mean = (field: string) => {
    const value = total(field)
    return value == null ? null : value / rows.length
  }
  const calls = total('tool_calls')
  const unnecessary = total('unnecessary_calls')
  const tokens = total('total_tokens')
  const completed = rows.filter((r) => r.status === 'succeeded')
  const elapsed = completed.map((r) => number(r.elapsed_ns)).filter((n): n is number => n != null)
  return {
    'Scored passes': scored ? successes + ' / ' + scored : '—',
    'Captured tasks': fmt(rows.length),
    'Input tokens / task': fmt(mean('input_tokens')),
    'Output tokens / task': fmt(mean('output_tokens')),
    'Intermediate / task': fmt(mean('intermediate_tokens')),
    'Repair tokens / task': fmt(mean('repair_tokens')),
    'Tokens / pass': fmt(verified('total_tokens')),
    'Elapsed / pass': duration(verified('elapsed_ns')),
    'Tool calls / pass': fmt(verified('tool_calls')),
    'Passes / 1k tokens': tokens && scored ? fmt((successes * 1000) / tokens) : '—',
    'Unnecessary calls': pct(calls && unnecessary != null ? unnecessary / calls : null),
    'Latency samples': fmt(elapsed.length),
    'Latency p50': duration(median(elapsed)),
    'Latency p95': duration(percentile(elapsed, 95)),
    'Latency p99': duration(percentile(elapsed, 99)),
  }
}

export function Efficiency({ events, arms, task }: { events: Observation[]; arms: Arm[]; task: string }) {
  const [residency, select] = useState('')
  const observations = events.filter(
    (e) => e.kind === 'task_completed' && e.data.scored === true && (!task || task === e.data.task),
  )
  const states = [...new Set(observations.map((e) => text(e.data.residency) || 'unknown'))]
  const sample = states.includes(residency) ? residency : ''
  const results = arms.map((arm) =>
    summarize(
      observations
        .filter((e) => e.data.arm === arm && (!sample || (text(e.data.residency) || 'unknown') === sample))
        .map((e) => e.data),
    ),
  )
  if (!observations.length) return null
  return (
    <section className="panel comparison">
      <div className="bar">
        <h2>Measured efficiency</h2>
        <Select label="Initial residency" value={sample} onChange={select}>
          <option value="">All initial states</option>
          {states.map((s) => (
            <option key={s}>{s}</option>
          ))}
        </Select>
      </div>
      <table>
        <thead>
          <tr>
            <th>Metric</th>
            {arms.map((a) => (
              <th key={a}>{armLabels[a]}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {(Object.keys(results[0]) as (keyof (typeof results)[number])[]).map((name) => (
            <tr key={name}>
              <th>{name}</th>
              {results.map((r, i) => (
                <td key={arms[i]}>{r[name]}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
      <small>
        Per-pass cost divides all main-trial work, including failed and review turns, by automated passes.
        Passes require all applicable checks. Tool access and evidence differ by configuration. Unnecessary
        calls count dispatches on no-tool turns. Intermediate and repair tokens can overlap.
      </small>
      <small>
        Latency uses completed turns. Tail estimates require 20 samples for p95 and 100 for p99. A dash
        indicates missing data or no denominator. Device samples cannot establish GPU seconds per task.
      </small>
    </section>
  )
}
