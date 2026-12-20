import { useEffect, useState } from 'react'
import { standardized } from '../agent'
import { archived, arms } from '../landscape/analysis'
import { library, type Entry, type Selection } from '../library'
import { armLabels, taskLabels } from '../report'
import { researchReport } from '../research'
import { Select } from '../shared'
import { armName, familyName, modes } from './profile'
import { phaseFReport, unique } from './model'
import './phaseF.css'

type Index = {
  benchmarks: string[]
  configurations: string[]
  capabilities: string[]
  modes: string[]
}

const fields = ['benchmarks', 'configurations', 'capabilities', 'modes'] as const
const labels = {
  benchmarks: 'Benchmark version',
  configurations: 'Configuration',
  capabilities: 'Capability',
  modes: 'Experimental mode',
}

const pilotFamilies: Record<string, string> = {
  A: 'Memory', B: 'Tools', C: 'Planning', D: 'Engineering', E: 'Uncertainty', F: 'Integrity', G: 'Continuity',
}
function summarize({ remote, report }: Selection): Index | null {
  const f = phaseFReport(remote)
  const e = researchReport(remote)
  if (f || e) {
    const pilot = (f ?? e)!
    return {
      benchmarks: [pilot.manifest.generator + ' / ' + pilot.manifest.scorer],
      configurations: unique(pilot.rows.map((r) => armName(r.arm))),
      capabilities: unique(pilot.rows.map((r) => f ? familyName(r.family) : pilotFamilies[r.family])),
      modes: [modes[pilot.manifest.mode as keyof typeof modes]],
    }
  }
  const suite = remote?.run.settings.suite
  const smoke = standardized(suite) && archived(remote, suite)
  if (smoke) return {
    benchmarks: [smoke.manifest.adapter.version],
    configurations: unique(smoke.rows.map((r) => arms[r.arm])),
    capabilities: unique(smoke.rows.map((r) => r.category)),
    modes: ['Smoke'],
  }
  if (report) return {
    benchmarks: [report.suite ? 'Qualification v1.1' : 'Legacy qualification'],
    configurations: report.arms.map((a) => armLabels[a]),
    capabilities: unique(report.rows.map((r) => taskLabels[r.task])),
    modes: [report.suite === 'heldout' ? 'Held-out qualification' : 'Baseline qualification'],
  }
  return null
}

const empty = { commit: '', digest: '', benchmarks: '', configurations: '', capabilities: '', modes: '' }

export function useExperimentFilters(entries: Entry[]) {
  const [open, setOpen] = useState(false)
  const [values, choose] = useState(empty)
  const [index, setIndex] = useState(new Map<string, Index | null>())
  const [unreadable, warn] = useState(0)
  const active = fields.some((field) => values[field])
  // Load one validated local artifact at a time, only on demand. Retain the
  // small facets only. An unreadable entry must never hide the rest of History.
  const ids = entries.filter((e) => e.complete && !['diagnostic', 'compatibility'].includes(e.suite ?? ''))
    .map((e) => e.id).join(',')
  const enabled = open || active
  const pending = !!ids && ids.split(',').some((id) => !index.has(id))
  useEffect(() => {
    if (!enabled || !pending) return
    let stop = false
    async function load() {
      const result = new Map<string, Index | null>()
      let failed = 0
      for (const id of ids.split(',')) {
        try {
          const source = await library.load(id)
          if (stop) return
          if (source.id !== id) throw new Error()
          result.set(id, summarize(source))
        } catch {
          if (stop) return
          result.set(id, null)
          failed++
        }
      }
      warn(failed)
      setIndex(result)
    }
    void load()
    return () => { stop = true }
  }, [enabled, pending, ids])
  function matches(e: Entry) {
    const item = index.get(e.id)
    return (!values.commit || e.commit?.startsWith(values.commit.trim().toLowerCase())) &&
      (!values.digest || e.digest?.startsWith(values.digest.trim().toLowerCase())) &&
      fields.every((key) => !values[key] || item?.[key].includes(values[key]))
  }
  const reset = () => choose(empty)
  const count = Object.values(values).filter(Boolean).length
  const controls = (
    <details className="experiment-filters" open={open} onToggle={(event) => setOpen(event.currentTarget.open)}>
      <summary>Filter by revision, model and protocol{count > 0 && ' · ' + count + ' active'}</summary>
      <div className="form-grid">
        {(['commit', 'digest'] as const).map((key) => (
          <label className="field" key={key}>
            {key === 'commit' ? 'Git commit' : 'Model digest'}
            <input placeholder="Hash or prefix" value={values[key]}
              onChange={(event) => choose({ ...values, [key]: event.target.value })} />
          </label>
        ))}
        {fields.map((key) => (
          <div className="field" key={key}>
            {labels[key]}
            <Select label={labels[key]} value={values[key]} onChange={(v) => choose({ ...values, [key]: v })}>
              <option value="">All {key}</option>
              {unique([...index.values()].flatMap((item) => item?.[key] ?? []).concat(values[key]).filter(Boolean))
                .map((value) => <option value={value} key={value}>{value}</option>)}
            </Select>
          </div>
        ))}
      </div>
      <div className="bar">
        <small>{pending ? 'Reading local report metadata…' :
          'Protocol filters use completed archives.' + (unreadable ? ' Unreadable reports · ' + unreadable : '')}</small>
        {count > 0 && <button className="link" onClick={reset}>Reset protocol filters</button>}
      </div>
    </details>
  )
  return { matches, controls, reset }
}
