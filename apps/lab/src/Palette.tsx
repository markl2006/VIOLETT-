import { useId, useLayoutEffect, useMemo, useRef, useState } from 'react'
import {
  Activity,
  CornerDownLeft,
  Cpu,
  FileText,
  FolderSearch,
  Search,
  TestTubes,
  Waypoints,
} from 'lucide-react'
import type { Agent } from './agent'
import { icons as destinations } from './Navigation'
import { library, type Entry, type Selection } from './library'
import {
  archiveHit,
  search,
  selectionHits,
  traceHits,
  workspace,
  workstation,
  type Destination,
  type Hit,
} from './paletteSearch'
import './palette.css'

export type { Destination } from './paletteSearch'

const icons = {
  Navigate: Waypoints,
  'Benchmark suites': TestTubes,
  'Reports & experiments': FileText,
  Hardware: Cpu,
  Tasks: FolderSearch,
  'Event traces': Activity,
  'Offline simulations': TestTubes,
}

type Props = {
  entries: Entry[]
  selection: Selection
  agent: Pick<Agent, 'health' | 'progress'>
  close: () => void
  select: (destination: Destination) => void
}

export function Palette({ entries, selection, agent: { health, progress }, close, select }: Props) {
  const dialog = useRef<HTMLDialogElement>(null)
  const input = useRef<HTMLInputElement>(null)
  const active = useRef<HTMLDivElement>(null)
  const list = useId()
  const [query, setQuery] = useState('')
  const [choice, choose] = useState('')
  const [scanning, setScanning] = useState(false)
  const [scanned, setScanned] = useState(new Map<string, Hit[] | null>())
  const searching = !!query.trim()

  const reports = useMemo(() => entries.map(archiveHit), [entries])
  const current = useMemo(() => (searching ? selectionHits(selection) : []), [selection, searching])
  const timeline = useMemo(() => {
    if (!searching || !progress || progress.removed || progress.run.id === selection.remote?.run.id) return []
    return traceHits(progress, progress.archived ?? undefined)
  }, [progress, selection, searching])
  const candidates = useMemo(
    () => entries.filter((entry) => entry.id !== selection.id && !scanned.has(entry.id)).slice(0, 3),
    [entries, selection.id, scanned],
  )
  const extra = [...scanned].filter(([id]) => id !== selection.id)
  const unavailable = extra.filter(([, hits]) => !hits).length
  const indexed = useMemo(() => {
    if (!searching) return [...workspace, ...reports.slice(0, 3)]
    const more = entries.flatMap(({ id }) => (id !== selection.id ? (scanned.get(id) ?? []) : []))
    const live = progress?.archived && scanned.get(progress.archived) ? [] : timeline
    return [...workspace, ...reports, ...workstation(health), ...current, ...live, ...more]
  }, [searching, entries, selection, reports, current, scanned, timeline, progress, health])
  const groups = useMemo(() => search(indexed, query), [indexed, query])
  const rows = groups.flatMap(([, group]) => group.items)
  const index = Math.max(
    0,
    rows.findIndex((item) => item.key === choice),
  )

  useLayoutEffect(() => {
    const previous = document.activeElement
    const modal = dialog.current!
    modal.showModal()
    input.current?.focus()
    return () => {
      modal.close()
      if (previous instanceof HTMLElement) previous.focus({ preventScroll: true })
    }
  }, [])
  useLayoutEffect(() => {
    active.current?.scrollIntoView?.({ block: 'nearest' })
  }, [index, query])

  // Load one validated archive at a time. Keep compact results only for this dialog.
  async function scan() {
    if (scanning) return
    input.current?.focus()
    setScanning(true)
    for (const entry of candidates) {
      let hits = null
      try {
        const report = await library.load(entry.id)
        if (!dialog.current) return
        if (report.id === entry.id) hits = selectionHits(report)
      } catch {
        // One missing or unreadable item should not hide the rest of the archive.
      }
      if (!dialog.current) return
      setScanned((prev) => new Map(prev).set(entry.id, hits))
    }
    setScanning(false)
  }

  function open(item: Hit) {
    close()
    select(item.to)
  }

  return (
    <dialog
      className="palette"
      ref={dialog}
      aria-label="Search Lab"
      onCancel={(event) => {
        event.preventDefault()
        close()
      }}
      onClick={(event) => {
        if (event.target === event.currentTarget) close()
      }}
      onKeyDown={(event) => {
        if (event.nativeEvent.isComposing) return
        if (event.key === 'Escape' || (event.metaKey && event.key.toLowerCase() === 'k')) {
          event.preventDefault()
          event.stopPropagation()
          close()
        }
      }}
    >
      <div className="palette-input">
        <Search size={18} />
        <input
          ref={input}
          role="combobox"
          aria-label="Search Lab"
          aria-description="Use the arrow keys to navigate, Enter to open a result and Escape to close."
          aria-expanded="true"
          aria-controls={list}
          aria-autocomplete="list"
          aria-activedescendant={rows.length ? list + index : undefined}
          autoComplete="off"
          autoCorrect="off"
          maxLength={256}
          spellCheck={false}
          autoCapitalize="none"
          placeholder="Search reports, tasks, commits or views…"
          value={query}
          onChange={(event) => {
            setQuery(event.target.value)
            choose('')
          }}
          onKeyDown={(event) => {
            if (event.nativeEvent.isComposing || !rows.length) return
            if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
              event.preventDefault()
              const delta = event.key === 'ArrowDown' ? 1 : -1
              choose(rows[(index + delta + rows.length) % rows.length].key)
            } else if (event.key === 'Enter') {
              event.preventDefault()
              open(rows[index])
            }
          }}
        />
        <button aria-label="Close search" onClick={close}>
          <kbd>Esc</kbd>
        </button>
      </div>
      <div className="palette-list" role="listbox" id={list} aria-label="Search results">
        {groups.map(([name, { items, count }]) => {
          return (
            <div key={name} role="group" aria-label={name}>
              <h4>
                {name}
                {count > items.length && (
                  <span>
                    First {items.length} of {count} · refine search
                  </span>
                )}
              </h4>
              {items.map((item) => {
                const Icon =
                  name === 'Navigate' && item.to.view !== 'Report' ? destinations[item.to.view] : icons[name]
                const row = rows.indexOf(item)
                const selected = index === row
                return (
                  <div
                    key={item.key}
                    id={list + row}
                    role="option"
                    aria-selected={selected}
                    title={[item.label, item.detail].filter(Boolean).join(' · ')}
                    ref={selected ? active : null}
                    onClick={() => open(item)}
                    onMouseDown={(event) => event.preventDefault()}
                    onMouseMove={() => choose(item.key)}
                  >
                    <Icon size={16} />
                    <span>{item.label}</span>
                    {item.detail && <small>{item.detail}</small>}
                    {selected && <CornerDownLeft size={14} />}
                  </div>
                )
              })}
            </div>
          )
        })}
        {!rows.length && (
          <div className="empty" role="status">
            <strong>{scanning ? 'Searching local reports…' : 'No local matches'}</strong>
            <p>Try a shorter name, task ID or part of a commit.</p>
          </div>
        )}
      </div>
      <div className="palette-scope">
        <p>
          Names, notes and revisions from all local reports. Tasks and failures from the open report
          {timeline.length > 0 && ' and current timeline'}
          {extra.length > unavailable && ' plus ' + (extra.length - unavailable) + ' more'}. Individual
          compatibility test names stay on Windows.
        </p>
        {searching && !!candidates.length && (
          <button className="link" disabled={scanning} onClick={scan}>
            {scanning
              ? 'Searching…'
              : 'Search ' + candidates.length + ' more ' + (candidates.length === 1 ? 'report' : 'reports')}
          </button>
        )}
        {!!unavailable && (
          <small role="status">
            {unavailable} {unavailable === 1 ? 'report' : 'reports'} unavailable
          </small>
        )}
      </div>
    </dialog>
  )
}
