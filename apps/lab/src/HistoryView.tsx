import { useState } from 'react'
import { ArrowUpRight, ChevronRight, Download, FileJson, FileUp, Pencil, Search, Trash2 } from 'lucide-react'
import { emptyMetadata, type Entry, type Metadata } from './library'
import { date, ExecutionStatus, Facts, Modal, Select, Status } from './shared'
import { pilot, standardized, suites } from './agent'
import { useExperimentFilters } from './phaseF/HistoryFilters'
import { ReportSummary } from './ReportSummary'
import { isLiveQualification, LatestEvaluation } from './LatestEvaluation'

export function suiteName(item: Entry) {
  if (item.suite === 'phase_f' || pilot(item.suite) || item.suite === 'phase_1_adapter_full') return suites[item.suite]
  if (standardized(item.suite)) return suites[item.suite] + ' smoke'
  return item.suite === 'heldout'
    ? 'Held-out'
    : item.suite === 'diagnostic' || item.suite === 'compatibility' || item.suite === 'phase_1_adapter'
      ? suites[item.suite]
      : 'Baseline'
}
export function entryName(item: Entry) {
  return item.metadata?.name || (item.remoteId ? suiteName(item) : item.model || 'Qualification')
}

export function provenance(item: Entry) {
  if (item.suite === 'compatibility') return 'Software compatibility · Offline checks'
  if (item.scope === 'injected') return 'Offline simulation · Injected responses'
  if (!item.remoteId) return 'Imported · ' + (item.scope === 'live' ? 'Recorded inference' : 'Offline')
  if (item.suite === 'phase_f') return 'Phase F · Live development pilot'
  if (pilot(item.suite)) return 'Phase E · ' + (item.scope === 'live' ? 'Live inference' : 'Offline')
  if (standardized(item.suite)) return 'Live inference · Small smoke sample'
  return item.scope === 'live' ? 'Live inference' : 'Offline'
}
const state = (entry: Entry) => entry.status || (entry.complete ? 'complete' : 'incomplete')
const fields = {
  name: 'Experiment name',
  engine: 'Cognitive engine version',
  label: 'Manual label',
  category: 'Category',
  hypothesis: 'Hypothesis',
  notes: 'Notes',
  summary: 'Result summary',
}

export function EditExperiment({
  entry,
  busy,
  save,
  close,
  error,
}: {
  entry: Entry
  busy: boolean
  save: (data: Metadata) => void
  close: () => void
  error: string
}) {
  const [data, setData] = useState(entry.metadata ?? emptyMetadata)
  return (
    <Modal title="Edit experiment" close={close}>
      <p>
        {suiteName(entry)} · {date(entry.utc)} · {state(entry)}
      </p>
      <Facts
        items={[
          ['Model', entry.model],
          ['Digest', <code>{entry.digest ?? '—'}</code>],
          ['Repetitions', entry.repeats],
          ['Agent-verified commit', <code>{entry.commit ?? 'Unavailable'}</code>],
        ]}
      />
      <p>
        These notes and labels stay on this Mac. They leave the benchmark and its recorded provenance
        unchanged.
      </p>
      <form
        onSubmit={(e) => {
          e.preventDefault()
          save(data)
        }}
      >
        <div className="form-grid">
          {(Object.keys(fields) as (keyof Metadata)[]).map((k) => {
            const long = ['hypothesis', 'notes', 'summary'].includes(k)
            const props = {
              value: data[k],
              maxLength: long ? 4000 : 160,
              onChange: (e: React.ChangeEvent<HTMLInputElement | HTMLTextAreaElement>) =>
                setData({ ...data, [k]: e.target.value }),
            }
            return (
              <label key={k} className={'field' + (long ? ' full' : '')}>
                {fields[k]}
                {long ? <textarea rows={2} {...props} /> : <input {...props} />}
              </label>
            )
          })}
        </div>
        {error && (
          <div className="notice" role="alert">
            {error}
          </div>
        )}
        <div className="actions">
          <button type="button" className="secondary" onClick={close}>
            Cancel
          </button>
          <button type="submit" className="primary" disabled={busy}>
            Save changes
          </button>
        </div>
      </form>
    </Modal>
  )
}

export function HistoryView({
  entries,
  busy,
  open,
  pick,
  remove,
  edit,
  exportReport,
  example,
  results,
}: {
  entries: Entry[]
  busy: boolean
  open: (id: string) => void
  pick: () => void
  remove: (entry: Entry) => void
  edit: (entry: Entry) => void
  exportReport: (id: string) => void
  example: () => void
  results?: { group?: string; compare: () => void; history: () => void }
}) {
  const [query, setQuery] = useState('')
  const [category, setCategory] = useState('')
  const [suite, setSuite] = useState('')
  const [status, setStatus] = useState('')
  const [batch, selectBatch] = useState(results?.group ?? '')
  const [summary, selectSummary] = useState<string>()
  const groups = new Map<string, Entry>()
  for (const e of entries) if (e.batch) groups.set(e.batch, e)
  const experiments = useExperimentFilters(entries)
  const filtered = entries.filter(
    (e) =>
      experiments.matches(e) &&
      (!category || category === e.metadata?.category) &&
      (!suite || suite === suiteName(e)) &&
      (!status || state(e) === status) &&
      [
        e.id,
        e.remoteId,
        e.model,
        e.digest,
        e.commit,
        e.utc,
        date(e.utc),
        e.scope,
        provenance(e),
        suiteName(e),
        state(e),
        ...Object.values(e.metadata ?? {}),
      ]
        .join(' ')
        .toLowerCase()
        .includes(query.trim().toLowerCase()),
  )
  function filter(label: string, value: string, onChange: (s: string) => void, values: string[]) {
    return (
      <Select label={label} value={value} onChange={onChange}>
        <option value="">All {label}</option>
        {[...new Set([...values, value])]
          .filter(Boolean)
          .sort()
          .map((v) => (
            <option key={v} value={v}>
              {v}
            </option>
          ))}
      </Select>
    )
  }
  return (
    <div className={results ? 'result-library' : 'page'}>
      {results && summary ? (
        <LatestEvaluation
          entries={entries}
          selectedId={summary}
          open={open}
          ready
          results={() => selectSummary(undefined)}
        />
      ) : results ? (
        <div className="bar result-heading">
          <h2>
            Saved on this Mac{' '}
            <small>
              · {entries.length} {entries.length === 1 ? 'run' : 'runs'}
            </small>
          </h2>
          <div className="actions">
            <button className="link" onClick={results.compare}>
              Compare runs <ArrowUpRight size={14} />
            </button>
            <button className="link" onClick={results.history}>
              Manage history <ArrowUpRight size={14} />
            </button>
          </div>
        </div>
      ) : (
        <>
          <h1>Local history</h1>
          <p>
            {filtered.length} of {entries.length} {entries.length === 1 ? 'experiment' : 'experiments'} ·
            Stored on this Mac
          </p>
        </>
      )}
      {groups.size > 0 && (
        <section className="report-history">
          <div className="bar">
            <h2>Test reports</h2>
            <Select
              label="Saved test report"
              value={groups.has(batch) ? batch : ''}
              onChange={(key) => {
                selectSummary(undefined)
                selectBatch(key)
              }}
            >
              <option value="">Choose a report…</option>
              {[...groups].map(([key, e]) => (
                <option key={key} value={key}>
                  {date(e.utc)} · {e.commit?.slice(0, 10)} · {key.slice(0, 8)}
                </option>
              ))}
            </Select>
          </div>
          {groups.has(batch) && <ReportSummary group={batch} entries={entries} open={open} />}
        </section>
      )}
      {entries.length > 0 && (
        <div className="history-filters">
          <label className="search">
            <Search size={15} />
            <input
              aria-label="Search experiments"
              placeholder="Search names, versions, notes…"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          </label>
          {filter('suites', suite, setSuite, entries.map(suiteName))}
          {!results &&
            filter(
              'categories',
              category,
              setCategory,
              entries.map((e) => e.metadata?.category ?? ''),
            )}
          {!results && filter('statuses', status, setStatus, entries.map(state))}
        </div>
      )}
      {entries.length > 0 && experiments.controls}
      <div className="panel">
        {!entries.length ? (
          <div className="empty">
            <FileJson />
            <h2>{results ? 'No saved results' : 'No reports imported'}</h2>
            <p>Run an approved test or choose a qualification JSON to add it to your history.</p>
            <button disabled={busy} className="secondary" onClick={pick}>
              <FileUp size={15} />
              Choose file
            </button>
          </div>
        ) : !filtered.length ? (
          <div className="empty">
            No matching experiments
            <button
              className="link"
              onClick={() => {
                setCategory('')
                setSuite('')
                setStatus('')
                setQuery('')
                experiments.reset()
              }}
            >
              Clear filters
            </button>
          </div>
        ) : (
          filtered.map((item) => {
            const short = item.id.slice(0, 10)
            const meta = item.metadata
            const preview = results && isLiveQualification(item)
            return (
              <div className="history-item" key={item.id}>
                <button
                  className="history-open"
                  disabled={busy}
                  title={preview ? 'View summary' : 'Open run in Advanced'}
                  onClick={(event) => {
                    if (!preview) return open(item.id)
                    selectSummary(item.id)
                    selectBatch('')
                    const main = event.currentTarget.closest('main')
                    if (main) main.scrollTop = 0
                  }}
                >
                  <FileJson size={18} />
                  <span>
                    {entryName(item)}
                    <small>
                      {date(item.utc)} · {(meta?.name || !item.remoteId) && suiteName(item) + ' · '}
                      {provenance(item)}
                      {!results &&
                        ' · ' +
                          item.attempts +
                          (pilot(item.suite) || item.suite === 'phase_f'
                            ? ' trials'
                            : item.suite === 'compatibility'
                              ? ' tests'
                              : ' tasks')}
                    </small>
                    {(meta?.category || meta?.label || meta?.engine) && (
                      <small className="history-labels">
                        {[meta.category, meta.engine, meta.label].filter(Boolean).join(' · ')}
                      </small>
                    )}
                    {meta?.summary && <small>{meta.summary}</small>}
                  </span>
                  <code
                    title={
                      item.commit ? 'Agent-verified commit ' + item.commit : 'Local report ID ' + item.id
                    }
                  >
                    {item.commit ? 'Git ' + item.commit.slice(0, 8) : short}
                  </code>
                  {item.remoteId ? (
                    <ExecutionStatus status={state(item)} />
                  ) : (
                    <Status complete={item.complete} />
                  )}
                  {results && !preview ? <ArrowUpRight size={16} /> : <ChevronRight size={16} />}
                </button>
                {!results && (
                  <button
                    className="icon"
                    title="Edit experiment"
                    aria-label={'Edit ' + short}
                    disabled={busy}
                    onClick={() => edit(item)}
                  >
                    <Pencil size={15} />
                  </button>
                )}
                <button
                  className="icon"
                  title="Export report"
                  aria-label={'Export ' + short}
                  disabled={busy}
                  onClick={() => exportReport(item.id)}
                >
                  <Download size={15} />
                </button>
                {!results && (
                  <button
                    className="icon danger"
                    title="Remove report"
                    aria-label={'Remove ' + short}
                    disabled={busy}
                    onClick={() => remove(item)}
                  >
                    <Trash2 size={15} />
                  </button>
                )}
              </div>
            )
          })
        )}
      </div>
      {!results && (
        <button className="link" disabled={busy} onClick={example}>
          Open example report <ArrowUpRight size={15} />
        </button>
      )}
    </div>
  )
}
