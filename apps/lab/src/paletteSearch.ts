import { standardized, suites, type Health, type Remote } from './agent'
import { entryName, suiteName } from './HistoryView'
import type { Entry, Selection } from './library'
import type { View } from './Navigation'
import { stages } from './ReportSummary'
import { armLabels, outcome, taskLabels } from './report'
import { outcomeLabels } from './shared'
import { object, taskKey, taskName, text } from './Trace'

const pages = {
  Dashboard: 'overview update everything run tests report',
  'Intelligence Landscape': 'benchmarks methodology dataset provenance',
  Tests: 'windows workstation pair agent connection tailscale',
  'Live inspector': 'current run events timeline',
  'Task inspector': 'individual evaluation trace diagnostics failures',
  Experiments: 'compare configurations cognitive components',
  Compare: 'historical comparison changes regressions',
  History: 'results archive reports notes annotations import export',
  Development: 'github branch commits revisions synchronization',
} satisfies Record<View, string>

export type Destination = {
  view: View | 'Report'
  suite?: string
  id?: string
  task?: number
  trace?: string
}

type Group =
  | 'Navigate'
  | 'Benchmark suites'
  | 'Reports & experiments'
  | 'Hardware'
  | 'Tasks'
  | 'Event traces'
  | 'Offline simulations'
const normalize = (s: string) => s.toLowerCase().replace(/[_-]/g, ' ')
const join = (...parts: (string | null | undefined)[]) => parts.filter(Boolean).join(' · ')

function hit(
  group: Group,
  label: string,
  detail: string,
  to: Destination,
  ...terms: (string | null | undefined)[]
) {
  return {
    group,
    label,
    detail,
    to,
    title: normalize(label),
    key: [group, to.view, to.id, to.task, to.trace, label].join('/'),
    index: normalize([group, label, detail, ...terms].join(' ')),
  }
}
export type Hit = ReturnType<typeof hit>

export const workspace = [
  ...(Object.keys(pages) as (keyof typeof pages)[]).map((view) =>
    hit('Navigate', view, '', { view }, pages[view]),
  ),
  ...stages.map(({ suite, key, label }) => {
    const view = standardized(suite) ? 'Intelligence Landscape' : 'Tests'
    return hit(
      'Benchmark suites',
      label,
      view,
      { view, suite: key },
      suite,
      key,
      suites[suite],
      suite === 'compatibility' ? 'offline software' : '',
    )
  }),
]

export function archiveHit(entry: Entry) {
  const title = entryName(entry)
  const suite = suiteName(entry)
  const detail = join(
    title === suite ? entry.model : suite,
    entry.scope,
    entry.utc.slice(0, 10),
    entry.id.slice(0, 8),
  )
  return hit(
    'Reports & experiments',
    title,
    detail,
    { view: 'Report', id: entry.id },
    entry.id,
    entry.remoteId,
    entry.commit,
    entry.digest,
    entry.model,
    entry.suite,
    entry.batch,
    entry.status,
    entry.utc,
    stages.find((stage) => stage.key === entry.suite)?.label,
    ...Object.values(entry.metadata ?? {}),
  )
}

export function workstation(health: Health | null) {
  if (!health) return []
  return [
    hit(
      'Hardware',
      health.gpu?.name || 'Windows workstation',
      join('Last agent check', health.model, health.device),
      { view: 'Tests' },
      'telemetry gpu vram ram cpu utilization',
      health.commit,
      health.digest,
      health.gpu?.driver,
      health.ollama?.version,
      health.ollama?.placement,
      health.ollama?.residency,
      health.error,
    ),
  ]
}

// Keep only searchable identifiers and outcomes. Never index prompts, responses or tool arguments.
export function traceHits({ run, events }: Pick<Remote, 'run' | 'events'>, id?: string): Hit[] {
  const groups = new Map<string, { label: string; failure: Set<string> }>()
  const from = id ? id.slice(0, 8) : 'Live inspector'
  for (const { kind, data } of events) {
    const key = kind === 'system_sample' ? 'samples' : taskKey(data)
    if (!groups.has(key)) {
      const title =
        key === 'samples'
          ? 'System samples'
          : key === 'run'
            ? 'Run events'
            : join(taskName(text(data.task)), taskName(text(data.arm)), 'Trial ' + data.repeat)
      groups.set(key, { label: title, failure: new Set() })
    }
    const { failure } = groups.get(key)!
    for (const code of [data.failure_category, data.failure_source, data.error]) {
      if (typeof code === 'string' && code) failure.add(code)
    }
    if (data.correct === false) failure.add('Evaluation miss')
    if (data.status === 'failed') failure.add('Runtime failure')
  }
  return Array.from(groups, ([trace, { label, failure }]) =>
    hit(
      'Event traces',
      label,
      join([...failure].join(', '), suites[run.settings.suite], from),
      id ? { view: 'Task inspector', id, trace } : { view: 'Live inspector', trace },
      trace,
      run.id,
      run.settings.model,
      run.commit,
      run.error,
      run.settings.suite,
      failure.size ? 'failure' : '',
    ),
  )
}

export function selectionHits({ id, report, remote }: Selection): Hit[] {
  const example = id === 'example'
  const source = example ? 'Example · injected' : id.slice(0, 8)
  const target = example ? {} : { id }
  const hits: Hit[] = []
  if (report) {
    report.rows.forEach((row, task) => {
      const category = row.diagnostics?.failure_category
      const key = [row.arm, row.task, row.repeat].join('/')
      hits.push(
        hit(
          'Tasks',
          join(taskLabels[row.task], armLabels[row.arm], 'Trial ' + row.repeat),
          join(category || outcomeLabels[outcome(row)], source),
          { view: 'Task inspector', ...target, task },
          key,
          row.task,
          row.status,
          row.error,
          row.diagnostics?.failure_code,
          category ? 'failure' : '',
          report.suite,
          report.checks.model?.tag,
          report.checks.model?.digest,
        ),
      )
    })
  }
  const checks = report?.checks ?? object(remote?.report?.checks)
  const gpu = object(checks.gpu_before)
  const model = object(checks.model)
  const tools = object(remote?.report?.tool_diagnostics)
  if (text(gpu.name) || text(tools.failure_category)) {
    hits.push(
      hit(
        'Hardware',
        text(gpu.name) || 'Tool diagnostics',
        join('Recorded', source, text(tools.failure_category)),
        { view: 'Report', ...target },
        'gpu driver ollama diagnostic',
        text(gpu.driver),
        text(model.tag),
        text(model.digest),
        text(checks.version),
      ),
    )
  }
  if (remote?.run.settings.suite === 'compatibility') {
    const simulations = object(remote.report?.simulations)
    for (const name of ['cognitive', 'reasoning_candidate', 'longitudinal']) {
      if (!Object.hasOwn(simulations, name)) continue
      const result = object(simulations[name])
      hits.push(
        hit(
          'Offline simulations',
          taskName(name),
          join('Offline simulation', source),
          { view: 'Report', id },
          text(result.revision),
          text(result.error),
        ),
      )
    }
  }
  if (remote) hits.push(...traceHits(remote, id))
  return hits
}

export function search(hits: Hit[], query: string) {
  const phrase = normalize(query).trim()
  const words = phrase.split(/\s+/)
  const groups = new Map<Group, { items: Hit[]; count: number }>()
  // Match exact destinations before aliases (e.g. Tests before "run tests").
  const rank = (hit: Hit) => (hit.title === phrase ? 0 : hit.title.startsWith(phrase) ? 1 : 2)
  for (const hit of hits) {
    if (!words.every((word) => hit.index.includes(word))) continue
    if (!groups.has(hit.group)) groups.set(hit.group, { items: [], count: 0 })
    const group = groups.get(hit.group)!
    group.count++
    const priority = rank(hit)
    const index = priority < 2 ? group.items.findIndex((item) => rank(item) > priority) : -1
    if (index >= 0) group.items.splice(index, 0, hit)
    else if (group.items.length < 12) group.items.push(hit)
    if (group.items.length > 12) group.items.pop()
  }
  return [...groups].sort(([, a], [, b]) => rank(a.items[0]) - rank(b.items[0]))
}
