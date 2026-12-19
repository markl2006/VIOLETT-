import { lazy, Suspense, useEffect, useRef, useState } from 'react'
import {
  Activity,
  ChartNoAxesCombined,
  Download,
  CircleHelp,
  FileJson,
  FileUp,
  FlaskConical,
  GitBranch,
  GitCompareArrows,
  History,
  LayoutDashboard,
  Monitor,
  Orbit,
  RefreshCw,
  ScanSearch,
  TestTubes,
  X,
} from 'lucide-react'
import { Dashboard } from './Dashboard'
import { Compare } from './Compare'
import { Development } from './Development'
import { Experiments } from './Experiments'
import { Inspector } from './Inspector'
import { RunDetails } from './RunDetails'
import { Modal } from './shared'
import { SoftwareUpdates } from './Updates'
import { useUpdateStatus } from './updatePlan'
import { updateSignal } from './AgentUpdates'
import { example, library, type Entry, type Selection } from './library'

import { running, useAgent } from './agent'
import { ConnectionNotice, QuickStart, RunBar, Tests } from './Tests'
import { EditExperiment, entryName, HistoryView, suiteName } from './HistoryView'
import { RemoteDetails, RemoteResults } from './RemoteResults'
import { TraceInspector } from './Trace'
import './remote.css'

const Landscape = lazy(async () => ({ default: (await import('./Landscape')).Landscape }))

const views = {
  Dashboard: LayoutDashboard,
  'Intelligence Landscape': Orbit,
  Tests: TestTubes,
  'Live inspector': Activity,
  'Task inspector': ScanSearch,
  Experiments: ChartNoAxesCombined,
  Compare: GitCompareArrows,
  History,
  Development: GitBranch,
}
type View = keyof typeof views
const pages = Object.keys(views) as View[]
// Retain the original reader's four navigation shortcuts.
const shortcuts: View[] = [
  'Dashboard',
  'Task inspector',
  'Experiments',
  'History',
  'Tests',
  'Live inspector',
  'Development',
  'Compare',
  'Intelligence Landscape',
]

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
  const [modal, setModal] = useState<'details' | 'help' | 'updates' | Entry | null>(null)
  const [editing, edit] = useState<Entry | null>(null)
  const [trace, setTrace] = useState<string>()
  const [ready, setReady] = useState(false)
  const [error, setError] = useState('')
  const [working, setBusy] = useState(true)
  const [writingReference, setWritingReference] = useState(false)
  const updates = useUpdateStatus(ready)
  const busy = working || updates.installing
  const main = useRef<HTMLElement>(null)
  const { id, report, remote } = selection
  const selected = entries.find((e) => e.id === id)
  const agent = useAgent(ready, async (localId) => {
    try {
      setEntries(await library.list())
      if (!busy && (page === 'Tests' || page === 'Live inspector')) {
        setSelection(await library.load(localId))
        setTask(0)
        setTrace(undefined)
      }
    } catch (e) {
      setError(typeof e === 'string' ? e : 'Could not reopen the saved run.')
    }
  }, updates.installing)
  const { health, progress } = agent
  const latest = progress?.run ?? health?.latest
  const archived = latest ? entries.find((e) => e.remoteId === latest.id) : undefined
  const active = running(latest)
  const agentNotice = active ? '' : updateSignal(agent)
  const connection = health
    ? active
      ? 'Running'
      : 'Connected'
    : agent.warning
      ? 'Reconnecting'
      : 'Disconnected'
  const monitor = () => navigate('Live inspector')
  const displayReport = ![
    'Live inspector',
    'Tests',
    'Development',
    'Compare',
    'Intelligence Landscape',
  ].includes(page)
  const isExample = id === example.id

  function navigate(view: View) {
    setPage(view)
    if (main.current) main.current.scrollTop = 0
  }

  function show(item: Selection) {
    setSelection(item)
    setTask(0)
    setTrace(undefined)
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
    }).finally(() => setReady(true))
  }, [])

  function open(reportId: string) {
    return perform(async () => show(await library.load(reportId)))
  }

  function exportReport(reportId: string) {
    return perform(async () => {
      await library.export(reportId)
    })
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
      agent.discard(item.id)
      const next = await library.list()
      setEntries(next)
      if (item.id === id) {
        setTask(0)
        setTrace(undefined)
        setSelection(example)
        if (next.length) setSelection(await library.load(next[0].id))
      }
    })
  }

  useEffect(() => {
    function key(e: KeyboardEvent) {
      if (!e.metaKey || modal || editing || busy || e.repeat) return
      if (e.key === 'o') void pick()
      else if (shortcuts[Number(e.key) - 1]) navigate(shortcuts[Number(e.key) - 1])
      else if (e.key === '/') setModal('help')
      else return
      e.preventDefault()
    }
    document.addEventListener('keydown', key)
    return () => document.removeEventListener('keydown', key)
  }, [busy, modal, editing])

  const details = () => setModal('details')
  const inspect = (index: number) => {
    setTrace(undefined)
    setTask(index)
    navigate('Task inspector')
  }

  return (
    <div className="shell">
      <aside inert={updates.installing}>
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
                {view === 'Live inspector' && active && <small>Live</small>}
                {view === 'Task inspector' && <small>{report?.rows.length ?? selected?.attempts}</small>}
              </button>
            )
          })}
        </nav>
        <div className="recent">
          <h4>Recent reports</h4>
          {entries.slice(0, 4).map((item) => (
            <button
              key={item.id}
              onClick={() => open(item.id)}
              disabled={busy}
              aria-current={id === item.id}
              title={item.id}
            >
              <FileJson size={16} />
              <span>
                {entryName(item)}
                <small>
                  {suiteName(item)} · {item.id.slice(0, 8)}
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
          <button
            className="help updates-link"
            aria-haspopup="dialog"
            aria-label="Updates"
            aria-describedby={updates.info ? 'installed-version' : undefined}
            onClick={() => setModal('updates')}
          >
            <RefreshCw size={16} />
            Updates
            {updates.info?.recovery && (
              <i className="dot warn" aria-label="Update report available" title="Review the last update" />
            )}
            {updates.info && (
              <small id="installed-version" title={updates.info.version}>
                {'v' + updates.info.version}
              </small>
            )}
          </button>
          <button className="help" onClick={() => setModal('help')}>
            <CircleHelp size={16} />
            Help & shortcuts<kbd>⌘/</kbd>
          </button>
          <button className="connection" title="Manage Windows agent in Tests" onClick={() => navigate('Tests')}>
            <Monitor size={19} />
            <span>
              Windows agent{' '}
              <small
                aria-live="polite"
                className={agentNotice ? 'review' : health ? 'good' : agent.warning ? 'warn' : ''}
              >
                <i className="dot" />
                {agentNotice || connection}
              </small>
            </span>
          </button>
        </div>
      </aside>
      <div className="workspace" inert={updates.installing}>
        <header data-tauri-drag-region="">
          <strong>{page}</strong>
          <div className="spacer" data-tauri-drag-region="" />
          {page === 'Dashboard' && (
            <QuickStart agent={agent} show={(live) => navigate(live ? 'Live inspector' : 'Tests')} />
          )}
          {displayReport && (
            <>
              {!isExample && !(page === 'Dashboard' && !report) && (
                <button
                  className="icon"
                  aria-label="Export report"
                  title="Export report"
                  onClick={() => exportReport(id)}
                  disabled={busy}
                >
                  <Download size={15} />
                </button>
              )}
              <button className="source" onClick={details} title="View run details">
                {report?.scope === 'injected' ? <FlaskConical size={15} /> : <FileJson size={15} />}
                {isExample ? (
                  'Example report'
                ) : (
                  <span>
                    {selected?.metadata?.name ||
                      (report?.scope === 'injected' ? 'Injected' : 'Recorded') + ' · ' + id.slice(0, 8)}
                  </span>
                )}
              </button>
              <span className="divider" />
            </>
          )}
          <button className="primary" onClick={pick} disabled={busy}>
            <FileUp size={15} />
            Import JSON<kbd>⌘O</kbd>
          </button>
        </header>
        {updates.info?.recovery && modal !== 'updates' && (
          <div className="notice neutral update-recovery" role="status">
            <span>{updates.info.recovery}</span>
            <button className="link" onClick={() => setModal('updates')}>Review update</button>
          </div>
        )}
        {error && !editing && (
          <div className="error" role="alert">
            {error}
            <button className="icon" onClick={() => setError('')} aria-label="Dismiss">
              <X size={16} />
            </button>
          </div>
        )}
        <main
          ref={main}
          key={displayReport ? id + page : page}
          className={page === 'Task inspector' || page === 'Live inspector' ? 'inspecting' : ''}
        >
          {page === 'Dashboard' &&
            (report ? (
              <Dashboard
                execution={selected?.remoteId ? selected.status : undefined}
                report={report}
                inspect={inspect}
                details={details}
              />
            ) : (
              remote && (
                <RemoteResults
                  remote={remote}
                  name={selected?.metadata?.name}
                  inspect={(key) => {
                    setTrace(key)
                    navigate('Task inspector')
                  }}
                  details={details}
                  exportReport={() => exportReport(id)}
                  explore={() => navigate('Intelligence Landscape')}
                />
              )
            ))}
          {page === 'Development' && <Development entries={entries} />}
          {page === 'Intelligence Landscape' &&
            (ready ? (
              <Suspense
                fallback={
                  <div className="empty" role="status">
                    Opening Landscape…
                  </div>
                }
              >
                <Landscape
                  entries={entries}
                  writingReference={setWritingReference}
                  selected={selected}
                  agent={agent}
                  monitor={monitor}
                  open={open}
                  tests={() => navigate('Tests')}
                  compare={() => navigate('Compare')}
                />
              </Suspense>
            ) : (
              <div className="empty" role="status">
                Reading history…
              </div>
            ))}
          {page === 'Compare' && ready && <Compare entries={entries} />}
          {page === 'Tests' && (
            <Tests
              agent={agent}
              monitor={monitor}
              archived={archived}
              open={open}
              mac={updates.info?.version}
              busy={!ready || busy || writingReference}
            />
          )}
          {page === 'Live inspector' && (
            <div className="inspector live">
              <ConnectionNotice agent={agent} />
              <RunBar agent={agent} open={open} archived={archived} />
              {progress && !progress.removed ? (
                <TraceInspector
                  key={progress.run.id}
                  run={progress.run}
                  events={progress.events}
                  execution={archived?.status}
                  connected={!!health}
                />
              ) : (
                <div className="empty">
                  <Activity size={20} />
                  <h2>No active test</h2>
                  <p>Choose an approved test or reopen an archived timeline in History.</p>
                  <button className="secondary" onClick={() => navigate('Tests')}>
                    Open Tests
                  </button>
                </div>
              )}
            </div>
          )}
          {page === 'Task inspector' && (
            <div className="inspector task-view">
              {report && remote && (
                <div className="tabs">
                  <button aria-pressed={!trace} onClick={() => setTrace(undefined)}>
                    Qualification tasks
                  </button>
                  <button aria-pressed={!!trace} onClick={() => setTrace('run')}>
                    Full event log
                  </button>
                </div>
              )}
              {report && !trace ? (
                <Inspector report={report} initial={task} onSelect={setTask} events={remote?.events} />
              ) : (
                remote && (
                  <TraceInspector
                    execution={selected?.status}
                    run={remote.run}
                    events={remote.events}
                    initial={trace}
                  />
                )
              )}
            </div>
          )}
          {page === 'Experiments' &&
            (report ? (
              <Experiments report={report} inspect={inspect} events={remote?.events} />
            ) : (
              <div className="empty">
                <ChartNoAxesCombined />
                <h2>Compare cognitive configurations</h2>
                <p>Open a qualification report in History or run a seven-configuration test.</p>
                <button className="secondary" onClick={() => navigate('History')}>
                  Open History
                </button>
              </div>
            ))}
          {page === 'History' && (
            <HistoryView
              entries={entries}
              busy={busy}
              open={open}
              pick={pick}
              remove={setModal}
              edit={(entry) => {
                setError('')
                edit(entry)
              }}
              exportReport={exportReport}
              example={() => show(example)}
            />
          )}
        </main>
      </div>
      {editing && (
        <EditExperiment
          entry={editing}
          busy={busy}
          error={error}
          close={() => {
            setError('')
            edit(null)
          }}
          save={(metadata) =>
            perform(async () => {
              await library.save(editing.id, metadata)
              setEntries(await library.list())
              edit(null)
            })
          }
        />
      )}
      {modal === 'details' &&
        (report ? (
          <RunDetails entry={selected} selection={{ ...selection, report }} close={() => setModal(null)} />
        ) : (
          remote && <RemoteDetails remote={remote} close={() => setModal(null)} />
        ))}
      {modal === 'updates' && (
        <SoftwareUpdates
          local={updates}
          agent={agent}
          manageAgent={() => {
            setModal(null)
            navigate('Tests')
          }}
          busy={!ready || busy || writingReference}
          close={() => setModal(null)}
        />
      )}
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
            Compare two archived qualifications or explore the illustrative pair. Development reads public
            GitHub metadata on demand. Neither view starts an experiment.
          </p>
          <p>
            Open Tests to pair with your private Windows agent and run an approved benchmark. The Live
            inspector resumes after a disconnect. History keeps reports and your experiment notes on this Mac.
          </p>
          {[
            ...shortcuts.map((p, i) => ['⌘' + (i + 1), p]),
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
            This removes the archived copy of {entryName(modal)} ({modal.id.slice(0, 10)}) from this Mac.
            Source files and Windows records stay in place.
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
