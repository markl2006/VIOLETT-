import { useEffect, useState } from 'react'
import { Facts, RecordView, Select } from '../shared'
import {
  append,
  estimate,
  readRegistry,
  validate,
  type Price,
  type Revision,
  type RecordItem,
} from './registry'

const template = {
  id: '',
  provider: '',
  family: '',
  model: '',
  date: '',
  source: '',
  citation: '',
  conditions: '',
}
const templates = {
  result: {
    ...template,
    kind: 'result',
    evidence: 'published_first_party',
    suite: 'ifeval',
    version: '',
    split: '',
    metric: 'strict',
    value: null,
    denominator: null,
    tools: null,
    reasoning: '',
    context: null,
    compatibility: 'unknown',
  },
  price: {
    ...template,
    kind: 'price',
    tier: '',
    currency: 'USD',
    input: null,
    output: null,
    cached: null,
    reasoning: null,
  },
}
const format = (v: unknown) => JSON.stringify(v, null, 2)
export const dollars = (n: number | null) =>
  n === null ? 'Not measured' : '$' + (n && n < 0.000001 ? n.toPrecision(3) : n.toFixed(6))
export function useRegistry(writing?: (busy: boolean) => void) {
  const [state, save] = useState({ history: [] as Revision[], loading: true, blocked: false })
  useEffect(() => {
    let active = true
    readRegistry()
      .then((history) => {
        if (active) save({ history, loading: false, blocked: false })
      })
      .catch(() => {
        if (active) save({ history: [], loading: false, blocked: true })
      })
    return () => {
      active = false
    }
  }, [])
  const active = Array.from(new Map(state.history.map((r) => [r.item.id, r.item])).values())
  return {
    ...state,
    active,
    add: async (v: RecordItem) => {
      writing?.(true)
      try {
        save({ history: await append(state.history, v), loading: false, blocked: false })
      } finally {
        writing?.(false)
      }
    },
  }
}

function Calculator({ prices }: { prices: Price[] }) {
  const [choice, select] = useState('')
  const price = prices.find((p) => p.id === choice) ?? prices[0]
  const [work, setWork] = useState('[{"input":null,"cached":0,"output":null,"reasoning":0}]')
  let amount = null
  try {
    const calls = JSON.parse(work)
    if (
      price &&
      Array.isArray(calls) &&
      calls.every((c) => c && Object.keys(c).sort().join() === 'cached,input,output,reasoning')
    )
      amount = estimate(calls, price)
  } catch {
    /* malformed while editing */
  }
  return (
    <section className="panel land-card">
      <h2>API estimate · USD per million tokens</h2>
      {!price ? (
        <p>No dated prices. Import a reviewed tariff to estimate a workload. No provider connections.</p>
      ) : (
        <>
          <Select label="Tariff" value={price.id} onChange={select}>
            {prices.map((p) => (
              <option key={p.id} value={p.id}>
                {p.model} · {p.date} · {p.tier} · {p.id}
              </option>
            ))}
          </Select>
          <Facts
            items={[
              ['USD / 1M in · out', price.input + ' · ' + price.output],
              ['Cached · reasoning', (price.cached ?? 'Unknown') + ' · ' + (price.reasoning ?? 'Unknown')],
              ['Conditions', price.conditions],
              ['Price source', price.source],
            ]}
          />
          <p>
            One object per call. Input includes cached tokens. Output excludes separately metered reasoning.
            Enter zero only for known zero usage.
          </p>
          <textarea
            maxLength={24000}
            aria-label="Calls in tokens"
            rows={4}
            value={work}
            onChange={(e) => setWork(e.target.value)}
          />
          <strong>
            Estimated workload · {amount === null ? 'Incomplete usage or missing rates' : dollars(amount)} USD
          </strong>
          <small>For this exact tier and date only. No live requests or invoicing.</small>
        </>
      )}
    </section>
  )
}

export function References({ book }: { book: ReturnType<typeof useRegistry> }) {
  const [draft, edit] = useState(format(templates.result))
  const [pending, review] = useState<RecordItem>()
  const [message, tell] = useState('')
  const previous = book.active.find((x) => x.id === pending?.id)
  const start = (v: unknown) => {
    review(undefined)
    edit(format(v))
    tell('')
  }
  const [busy, writing] = useState(false)
  async function submit() {
    try {
      if (!pending) {
        review(validate(JSON.parse(draft)))
        tell('')
        return
      }
      writing(true)
      await book.add(pending)
      start(templates[pending.kind])
      tell('Saved locally with review time.')
    } catch (e) {
      tell(
        e instanceof SyntaxError
          ? 'Enter valid JSON.'
          : e instanceof Error
            ? e.message
            : typeof e === 'string'
              ? e
              : 'Could not save this reference.',
      )
    } finally {
      writing(false)
    }
  }
  return (
    <div className="land-columns">
      <section className="panel land-card">
        <h2>Review a citation or tariff</h2>
        <p>
          Paste one record. Verify the publisher, exact version, ISO date and HTTPS URL without query
          parameters. No secrets. All citations are inert text.
        </p>
        <div className="bar">
          <button className="secondary" disabled={busy} onClick={() => start(templates.result)}>
            Result template
          </button>
          <button className="secondary" disabled={busy} onClick={() => start(templates.price)}>
            Price template
          </button>
        </div>
        <details>
          <summary>Field definitions</summary>
          <p>
            Use a lowercase record ID. For ifeval choose strict or loose. For mmlu_pro use correct. Value is a
            fraction from 0 to 1 with a positive denominator. Use null for unknown tools or context. Evidence
            can be published_first_party, independent_third_party, estimated or fixture. Compatibility can be
            unknown, incomparable or reported_match. Reported matches still require independent verification.
            Rates use USD per million tokens. Give the tier and any discount conditions.
          </p>
        </details>
        <textarea
          rows={15}
          maxLength={12000}
          aria-label="Reference JSON"
          disabled={busy}
          value={draft}
          onChange={(e) => {
            edit(e.target.value)
            review(undefined)
            tell('')
          }}
        />
        {pending && (
          <>
            <strong>
              {previous ? 'Replace active record · ' + previous.id : 'New record · ' + pending.id}
            </strong>
            {previous && (
              <>
                <h3>Previous revision</h3>
                <RecordView data={previous} />
              </>
            )}
            <h3>Proposed revision</h3>
            <RecordView data={pending} />
            <p>
              Confirm you checked the source, methodology and units. This local review cannot verify a
              publisher automatically.
            </p>
          </>
        )}
        <button className="primary" disabled={book.blocked || busy || book.loading} onClick={submit}>
          {pending ? 'Confirm reviewed record' : 'Review JSON'}
        </button>
        {message && <p role="status">{message}</p>}
      </section>
      <div>
        <Calculator prices={book.active.filter((x) => x.kind === 'price')} />
        <section className="panel land-card">
          <h2>Revision log · {book.history.length}</h2>
          <p>
            Stored on this Mac. Editing the same ID keeps prior revisions. Separate from the immutable
            experiment archive.
          </p>
          {book.history
            .slice()
            .reverse()
            .map(({ item, utc }, i) => (
              <details key={i}>
                <summary>
                  {item.id} · {item.model} · {utc}
                </summary>
                <RecordView data={item} />
                <button className="secondary" disabled={busy} onClick={() => start(item)}>
                  Edit as revision
                </button>
              </details>
            ))}
        </section>
      </div>
    </div>
  )
}
