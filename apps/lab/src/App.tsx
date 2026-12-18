import { useEffect, useRef, useState } from 'react'
import {
  ArrowUpRight,
  ChartNoAxesCombined,
  ChevronRight,
  CircleHelp,
  FileJson,
  FileUp,
  FlaskConical,
  History,
  LayoutDashboard,
  Monitor,
  ScanSearch,
  Trash2,
  X,
} from 'lucide-react'
import { Dashboard } from './Dashboard'
import { Experiments } from './Experiments'
import { Inspector } from './Inspector'
import { RunDetails } from './RunDetails'
import { date, Modal, Status } from './shared'
import { example, library, type Entry, type Selection } from './library'

const views = {
  Dashboard: LayoutDashboard,
  'Task inspector': ScanSearch,
  Experiments: ChartNoAxesCombined,
  History,
}
type View = keyof typeof views
const pages = Object.keys(views) as View[]

function Logo() {
  return (
    <div className="logo" data-tauri-drag-region="">
      <svg viewBox="0 0 32 26" width="31" height="26" aria-hidden="true">
        <path fill="#cebaff" d="M0 1h9l12 24h-9z" />
        <path fill="#a17afa" d="M32 1h-9L12 25h9z" />
        <path fill="#7449db" d="M12 25h9l-4.7-9.4z" />
      </svg>
      <strong>VIOLETT</strong> Lab
    </div>
  )
}

export function App() {
  const [selection, setSelection] = useState<Selection>(example)
  const [entries, setEntries] = useState<Entry[]>([])
  const [page, setPage] = useState<View>('Dashboard')
  const [task, setTask] = useState(0)
  const [modal, setModal] = useState<'details' | 'help' | Entry | null>(null)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(true)
  const main = useRef<HTMLElement>(null)
  const { id, report } = selection
  const isExample = id === example.id

  function navigate(view: View) {
    setPage(view)
    if (main.current) main.current.scrollTop = 0
  }

  function show(item: Selection) {
    setSelection(item)
    setTask(0)
    navigate('Dashboard')
  }

  async function perform(operation: () => Promise<void>) {
    setError('')
    setBusy(true)
    try {
      await operation()
    } catch (e) {
      setError(typeof e === 'string' ? e : 'Could not access the local report archive.')
    } finally {
      setBusy(false)
    }
  }

  useEffect(() => {
    void perform(async () => {
      const list = await library.list()
      setEntries(list)
      if (list.length) show(await library.load(list[0].id))
    })
  }, [])

  function open(item: Entry) {
    return perform(async () => show(await library.load(item.id)))
  }

  function pick() {
    return perform(async () => {
      const picked = await library.pick()
      if (!picked) return
      show(picked)
      setEntries(await library.list())
    })
  }

  function remove(item: Entry) {
    setModal(null)
    return perform(async () => {
      await library.remove(item.id)
      const next = entries.filter((e) => e.id !== item.id)
      setEntries(next)
      if (item.id === id) {
        setTask(0)
        setSelection(example)
        if (next.length) setSelection(await library.load(next[0].id))
      }
    })
  }

  useEffect(() => {
    function key(e: KeyboardEvent) {
      if (!e.metaKey || modal || busy || e.repeat) return
      if (e.key === 'o') void pick()
      else if (pages[Number(e.key) - 1]) navigate(pages[Number(e.key) - 1])
      else if (e.key === '/') setModal('help')
      else return
      e.preventDefault()
    }
    document.addEventListener('keydown', key)
    return () => document.removeEventListener('keydown', key)
  }, [busy, modal])

  const details = () => setModal('details')
  const inspect = (index: number) => {
    setTask(index)
    navigate('Task inspector')
  }

  return (
    <div className="shell">
      <aside>
        <div className="traffic" data-tauri-drag-region="" />
        <Logo />
        <nav aria-label="Workspace">
          {pages.map((view) => {
            const Icon = views[view]
            return (
              <button
                key={view}
                aria-current={view === page ? 'page' : undefined}
                onClick={() => navigate(view)}
              >
                <Icon size={17} />
                {view}
                {view === 'Task inspector' && <small>{report.rows.length}</small>}
              </button>
            )
          })}
        </nav>
        <div className="recent">
          <h4>Recent reports</h4>
          {entries.slice(0, 4).map((item) => (
            <button
              key={item.id}
              onClick={() => open(item)}
              disabled={busy}
              aria-current={id === item.id}
              title={item.id}
            >
              <FileJson size={16} />
              <span>
                {item.model || 'Qualification'}
                <small>
                  {item.suite === 'heldout' ? 'Held-out' : 'Baseline'} · {item.id.slice(0, 8)}
                </small>
              </span>
            </button>
          ))}
          <button onClick={() => show(example)} disabled={busy} aria-current={isExample}>
            <FlaskConical size={16} />
            <span>
              Example report<small>Injected fixture</small>
            </span>
          </button>
        </div>
        <div className="side-bottom">
          <button className="help" onClick={() => setModal('help')}>
            <CircleHelp size={16} />
            Help & shortcuts<kbd>⌘/</kbd>
          </button>
          <div className="connection">
            <Monitor size={19} />
            <span>
              Windows agent
              <small>
                <i className="dot" />
                Disconnected
              </small>
            </span>
          </div>
        </div>
      </aside>
      <div className="workspace">
        <header data-tauri-drag-region="">
          <strong>{page}</strong>
          <div className="spacer" data-tauri-drag-region="" />
          <button className="source" onClick={details} title="View run details">
            {report.scope === 'injected' ? <FlaskConical size={15} /> : <FileJson size={15} />}
            {isExample
              ? 'Example report'
              : (report.scope === 'injected' ? 'Injected' : 'Recorded') + ' · ' + id.slice(0, 8)}
          </button>
          <span className="divider" />
          <button className="primary" onClick={pick} disabled={busy}>
            <FileUp size={15} />
            Import JSON<kbd>⌘O</kbd>
          </button>
        </header>
        {error && (
          <div className="error" role="alert">
            {error}
            <button className="icon" onClick={() => setError('')} aria-label="Dismiss">
              <X size={16} />
            </button>
          </div>
        )}
        <main ref={main} key={id + page} className={page === 'Task inspector' ? 'inspecting' : ''}>
          {page === 'Dashboard' && <Dashboard report={report} inspect={inspect} details={details} />}
          {page === 'Task inspector' && <Inspector report={report} initial={task} onSelect={setTask} />}
          {page === 'Experiments' && <Experiments report={report} inspect={inspect} />}
          {page === 'History' && (
            <div className="page">
              <h1>Local history</h1>
              <p>
                {entries.length} imported {entries.length === 1 ? 'report' : 'reports'} · Stored on this Mac
              </p>
              <div className="panel">
                {!entries.length ? (
                  <div className="empty">
                    <FileJson />
                    <h2>No reports imported</h2>
                    <p>Choose a qualification JSON to add it to your history.</p>
                    <button disabled={busy} className="secondary" onClick={pick}>
                      <FileUp size={15} />
                      Choose file
                    </button>
                  </div>
                ) : (
                  entries.map((item) => (
                    <div className="history-item" key={item.id}>
                      <button className="history-open" onClick={() => open(item)} disabled={busy}>
                        <FileJson size={18} />
                        <span>
                          {item.model || 'Qualification'}
                          <small>
                            {date(item.utc)} · {item.suite === 'heldout' ? 'Held-out' : 'Baseline'} ·{' '}
                            {item.scope} · {item.attempts} tasks
                          </small>
                        </span>
                        <code>{item.id.slice(0, 10)}</code>
                        <Status complete={item.complete} />
                        <ChevronRight size={16} />
                      </button>
                      <button
                        className="icon danger"
                        aria-label={'Remove ' + item.id.slice(0, 10)}
                        disabled={busy}
                        onClick={() => setModal(item)}
                      >
                        <Trash2 size={15} />
                      </button>
                    </div>
                  ))
                )}
              </div>
              <button className="link" disabled={busy} onClick={() => show(example)}>
                Open example report <ArrowUpRight size={15} />
              </button>
            </div>
          )}
        </main>
      </div>
      {modal === 'details' && <RunDetails selection={selection} close={() => setModal(null)} />}
      {modal === 'help' && (
        <Modal title="Using VIOLETT Lab" close={() => setModal(null)}>
          <p>
            Import a private JSON report from <code>benchmarks.qualification</code> (UTF-8, up to 8 MiB). The
            example uses injected responses and simulated hardware. Its timing describes the offline harness.
          </p>
          <p>
            Select a point on the latency chart or a result in the task grid to open the inspector. A complete
            schedule may include failed turns. A successful turn can still miss a scoring condition.
          </p>
          <p>
            Reports stay in this Mac’s application data. The Windows agent is disconnected in this version.
            All hardware values are recorded snapshots.
          </p>
          {[
            ...pages.map((p, i) => ['⌘' + (i + 1), p]),
            ['⌘O', 'Import JSON'],
            ['⌘/', 'Help and shortcuts'],
          ].map(([key, text]) => (
            <div className="shortcut" key={key}>
              {text}
              <kbd>{key}</kbd>
            </div>
          ))}
        </Modal>
      )}
      {modal && typeof modal === 'object' && (
        <Modal title="Remove local report?" close={() => setModal(null)}>
          <p>
            This removes the archived copy of {modal.model || 'Qualification'} ({modal.id.slice(0, 10)}) from
            this Mac. Your original file stays in place.
          </p>
          <div className="actions">
            <button className="secondary" onClick={() => setModal(null)}>
              Cancel
            </button>
            <button className="secondary danger" onClick={() => remove(modal)}>
              Remove report
            </button>
          </div>
        </Modal>
      )}
    </div>
  )
}
