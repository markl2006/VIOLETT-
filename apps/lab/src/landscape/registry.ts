import { invoke } from '@tauri-apps/api/core'
import { standardized, type Benchmark } from '../agent'
import { known, metrics, sum, type Metric } from './analysis'

export type Reference = {
  id: string
  provider: string
  family: string
  model: string
  date: string
  source: string
  citation: string
  conditions: string
}
export type Result = Reference & {
  kind: 'result'
  evidence: 'published_first_party' | 'independent_third_party' | 'estimated' | 'fixture'
  suite: Benchmark
  version: string
  split: string
  metric: Metric
  value: number
  denominator: number
  tools: boolean | null
  context: number | null
  reasoning: string
  compatibility: 'unknown' | 'incomparable' | 'reported_match'
}
export type Price = Reference & {
  kind: 'price'
  tier: string
  currency: 'USD'
  input: number
  output: number
  cached: number | null
  reasoning: number | null
}
export type RecordItem = Result | Price
export type Revision = { utc: string; item: RecordItem }
const required = ['id', 'provider', 'model', 'family', 'date', 'source', 'citation', 'conditions']
const resultFields = ['evidence', 'version', 'split', 'reasoning', 'compatibility', 'suite', 'metric']
const positive = (n: unknown) => known(n) && Number.isSafeInteger(n) && n > 0
const rate = (n: unknown) => known(n) && n <= 1e9
const label = (v: unknown) =>
  typeof v === 'string' &&
  !!v.trim() &&
  v === v.trim() &&
  v.length <= 512 &&
  !/[\u0000-\u001f\u007f\u202a-\u202e\u2066-\u2069]/u.test(v)
const day = (v: string) =>
  /^\d{4}-\d{2}-\d{2}$/.test(v) &&
  Number.isFinite(Date.parse(v)) &&
  new Date(v).toISOString().slice(0, 10) === v &&
  v <= new Date().toISOString().slice(0, 10)
const invalid = (): never => {
  throw Error(
    'Check the exact model version, date, HTTPS citation, units, field names and required evidence.',
  )
}
export function validate(v: unknown): RecordItem {
  if (!v || typeof v !== 'object' || Array.isArray(v)) return invalid()
  const x = v as RecordItem
  const fields =
    x.kind === 'result'
      ? [...resultFields, 'value', 'denominator', 'tools', 'context']
      : ['currency', 'tier', 'input', 'output', 'cached', 'reasoning']
  const keys = new Set([...required, 'kind', ...fields])
  if (
    Object.keys(x).length !== keys.size ||
    Object.keys(x).some((k) => !keys.has(k)) ||
    ![...required, ...(x.kind === 'result' ? resultFields : ['tier'])].every((k) =>
      label(Reflect.get(x, k)),
    ) ||
    !/^[a-z0-9_.-]{1,64}$/.test(x.id) ||
    !day(x.date) ||
    !/[0-9]/.test(x.model) ||
    /latest|^(gpt|claude|gemini)$/i.test(x.model)
  )
    return invalid()
  let url: URL
  try {
    url = new URL(x.source)
  } catch {
    return invalid()
  }
  if (
    !x.source.startsWith('https://') ||
    url.username ||
    url.password ||
    !url.hostname.includes('.') ||
    url.search ||
    x.source.includes('\\')
  )
    return invalid()
  if (x.kind === 'result') {
    if (
      !standardized(x.suite) ||
      !metrics(x.suite).includes(x.metric) ||
      !known(x.value) ||
      x.value > 1 ||
      !positive(x.denominator) ||
      !(x.tools === null || typeof x.tools === 'boolean') ||
      !(x.context === null || positive(x.context)) ||
      !['unknown', 'incomparable', 'reported_match'].includes(x.compatibility) ||
      !['published_first_party', 'independent_third_party', 'estimated', 'fixture'].includes(x.evidence)
    )
      return invalid()
  } else if (
    x.kind !== 'price' ||
    x.currency !== 'USD' ||
    !rate(x.input) ||
    !rate(x.output) ||
    !(x.cached === null || rate(x.cached)) ||
    !(x.reasoning === null || rate(x.reasoning))
  )
    return invalid()
  return x
}

function revisions(list: unknown): Revision[] {
  if (!Array.isArray(list) || list.length > 250) return invalid()
  const kinds = new Map<string, string>()
  return list.map((v) => {
    if (!v || typeof v.utc !== 'string' || new Date(v.utc).toISOString() !== v.utc) return invalid()
    const item = validate(v.item)
    if (kinds.has(item.id) && kinds.get(item.id) !== item.kind) return invalid()
    kinds.set(item.id, item.kind)
    return { utc: v.utc, item }
  })
}
export const readRegistry = async () => revisions(await invoke('read_references'))
export async function append(before: Revision[], item: RecordItem) {
  validate(item)
  if (before.some((r) => r.item.id === item.id && r.item.kind !== item.kind)) return invalid()
  return revisions(await invoke('append_reference', { expected: before.length, item }))
}

// Inputs include the cached subset. Outputs exclude separately priced reasoning.
// A null rate does not authorize treating separately metered usage as free.
type Usage = { input: number; output: number; cached: number; reasoning: number }
export function estimate(calls: Usage[], price: Price) {
  return sum(
    calls.map((c) => {
      if (
        ![c.input, c.output, c.cached, c.reasoning].every((n) => known(n) && Number.isSafeInteger(n)) ||
        c.cached > c.input ||
        (c.cached > 0 && price.cached === null) ||
        (c.reasoning > 0 && price.reasoning === null)
      )
        return null
      return (
        ((c.input - c.cached) * price.input +
          c.output * price.output +
          c.cached * (price.cached ?? 0) +
          c.reasoning * (price.reasoning ?? 0)) /
        1e6
      )
    }),
  )
}
export function energy(
  ns: number | null,
  watts: number | null,
  usd: number | null,
  pue: number | null,
  hourly: number | null,
) {
  if (
    !known(ns) ||
    !known(watts) ||
    !known(usd) ||
    (pue !== null && (!known(pue) || pue < 1)) ||
    (hourly !== null && !known(hourly))
  )
    return null
  const hours = ns / 3.6e12
  const kwh = ((hours * watts) / 1000) * (pue ?? 1)
  const electricity = kwh * usd
  const depreciation = hourly === null ? null : hourly * hours
  const total = electricity + (depreciation ?? 0)
  return Number.isFinite(total) && Number.isFinite(kwh) ? { kwh, electricity, depreciation, total } : null
}
