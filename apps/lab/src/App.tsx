import { Activity as KeepState, lazy, memo, Suspense, useCallback, useEffect, useRef, useState } from 'react'
import {
  Activity,
  ChartNoAxesCombined,
  Download,
  FileJson,
  FileUp,
  FlaskConical,
  Search,
  X,
} from 'lucide-react'
import {
  ModeSwitch,
  Sidebar,
  simplePages,
  shortcuts,
  useMode,
  type SimplePage,
  type View,
} from './Navigation'
import { Workstation, useFreshHealth } from './Workstation'
import { LatestEvaluation } from './LatestEvaluation'
import { Palette, type Destination } from './Palette'
import { Dashboard } from './Dashboard'
import { DevelopmentActions, RepositoryDetails, useDevelopmentUpdate } from './DevelopmentActions'
import { useTestReport } from './TestReport'
import { RunDetails } from './RunDetails'
import { Modal } from './shared'
import { example, library, type Entry, type Selection } from './library'

import { running, useAgent } from './agent'
import { ConnectionNotice, QuickStart, RunBar, Tests } from './Tests'
import { EditExperiment, entryName, HistoryView } from './HistoryView'
import { RemoteDetails, RemoteResults } from './RemoteResults'
import { TraceInspector } from './Trace'
import './remote.css'

const Development = lazy(async () => ({ default: (await import('./Development')).Development }))
const Comparison = lazy(async () => ({ default: memo((await import('./Compare')).Compare) }))
const ExperimentAnalysis = lazy(async () => ({ default: memo((await import('./Experiments')).Experiments) }))
const Landscape = lazy(async () => ({ default: (await import('./Landscape')).Landscape }))
// An incoming health sample does not change the selected archive.
const Qualification = memo(Dashboard)
const TaskDetail = lazy(async () => ({ default: memo((await import('./Inspector')).Inspector) }))
const SavedTrace = memo(TraceInspector)

export function App() {
  const [selection, setSelection] = useState<Selection>(example)
  const [entries, setEntries] = useState<Entry[]>([])
  const mode = useMode()
  const { advanced, enterAdvanced } = mode
  const [view, setView] = useState<View>('Dashboard')
  const [simplePage, setSimplePage] = useState<SimplePage>('Dashboard')
  const [group, setGroup] = useState<string>()
  const [searching, search] = useState(false)
  const [focusSuite, setFocusSuite] = useState<string>()
  const [liveTrace, setLiveTrace] = useState<string>()
  const [focus, refocus] = useState(0)
  const page = advanced ? view : simplePage
  const initialized = useRef(false)
  const [task, setTask] = useState(0)
  const [modal, setModal] = useState<'details' | 'help' | Entry | null>(null)
  const [editing, edit] = useState<Entry | null>(null)
  const [trace, setTrace] = useState<string>()
  const [ready, setReady] = useState(false)
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(true)
  const main = useRef<HTMLElement>(null)
  const { id, report, remote } = selection
  const selected = entries.find((e) => e.id === id)
  const update = useDevelopmentUpdate(ready)
  const updating = !!update.step
  const agent = useAgent(
    ready,
    async (localId) => {
      try {
        const saved = await library.list()
        setEntries(saved)
        // Run All opens its own archive inline, including when returning to Tests later.
        if (page === 'Tests' && saved.some((e) => e.id === localId && e.suite === 'phase_1_adapter_full')) return
        if (!busy && (page === 'Tests' || page === 'Live inspector')) {
          setSelection(await library.load(localId))
          setTask(0)
          setTrace(undefined)
        }
      } catch (e) {
        setError(typeof e === 'string' ? e : 'Could not reopen the saved run.')
      }
    },
    updating,
  )
  const batch = useTestReport(agent, entries)
  const { health, progress } = agent
  const latest = progress?.run ?? health?.latest
  const archived = latest ? entries.find((e) => e.remoteId === latest.id) : undefined
  const active = running(latest)
  const pc = useFreshHealth(agent)
  const connection = pc
    ? active
      ? 'Running'
      : 'Connected'
    : health
      ? 'Stale'
      : agent.warning
        ? 'Reconnecting'
        : agent.checked
          ? 'Disconnected'
          : 'Checking…'
  const monitor = () => navigate('Live inspector')
  const displayReport = advanced && ['Dashboard', 'Task inspector', 'Experiments'].includes(view)
  const isExample = id === example.id

  const navigate = useCallback(
    (next: View) => {
      if (!advanced) enterAdvanced()
      setLiveTrace(undefined)
      setFocusSuite(undefined)
      setView(next)
      if (main.current) main.current.scrollTop = 0
    },
    [advanced, enterAdvanced],
  )

  function simple(next: SimplePage, reportGroup?: string) {
    setSimplePage(next)
    setGroup(reportGroup)
    if (main.current) main.current.scrollTop = 0
  }

  function show(item: Selection) {
    initialized.current = true
    setSelection(item)
    setTask(0)
    setTrace(undefined)
    navigate('Dashboard')
  }

  function selectDestination({ id: target, view, task, trace, suite }: Destination) {
    const select = (item: Selection) => {
      if (view === 'Report') return show(item)
      navigate(view)
      setFocusSuite(suite)
      if (view === 'Live inspector') setLiveTrace(trace)
      if (view === 'Task inspector' && (task !== undefined || trace)) {
        setSelection(item)
        setTrace(trace)
        setTask(task ?? 0)
      }
      refocus((n) => n + 1)
    }
    if (!target || target === id) select(selection)
    else void perform(async () => select(await library.load(target)))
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

  // Keep archive controls disabled through the initial read. Simple only needs
  // the index and its independently validated qualification summaries.
  async function initialize(list: Entry[]) {
    initialized.current = true
    if (list.length) setSelection(await library.load(list[0].id))
  }
  useEffect(() => {
    void perform(async () => {
      const list = await library.list()
      setEntries(list)
      if (advanced) await initialize(list)
    }).finally(() => setReady(true))
  }, [])

  useEffect(() => {
    if (!ready || !advanced || initialized.current || busy || updating) return
    void perform(() => initialize(entries))
  }, [ready, advanced, entries, busy, updating])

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
      if (!e.metaKey || busy || updating || e.repeat || document.querySelector('dialog[open]')) return
      const index = Number(e.key) - 1
      if (advanced && e.key.toLowerCase() === 'k') search(true)
      else if (advanced && e.key === 'o') void pick()
      else if (advanced && shortcuts[index]) navigate(shortcuts[index])
      else if (!advanced && simplePages[index]) simple(simplePages[index])
      else if (e.key === '/') setModal('help')
      else return
      e.preventDefault()
    }
    document.addEventListener('keydown', key)
    return () => document.removeEventListener('keydown', key)
  }, [busy, advanced, updating])

  const details = useCallback(() => setModal('details'), [])
  const inspect = useCallback(
    (index: number) => {
      setTrace(undefined)
      setTask(index)
      navigate('Task inspector')
    },
    [navigate],
  )

  const history = (simpleMode: boolean) => (
    <HistoryView
      key={simpleMode ? (group ?? 'all') : 'history'}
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
      results={
        simpleMode
          ? { group, compare: () => navigate('Compare'), history: () => navigate('History') }
          : undefined
      }
    />
  )

  const tools = page === 'Dashboard' || (!advanced && page === 'Development') || updating
  return (
    <div className="shell">
      <Sidebar
        page={page}
        advanced={advanced}
        disabled={updating}
        connection={connection}
        reporting={batch.active}
        active={active}
        help={() => setModal('help')}
        navigate={navigate}
        simple={simple}
      />
      <div className="workspace">
        <header data-tauri-drag-region="">
          <strong>{page}</strong>
          <div className="spacer" data-tauri-drag-region="" />
          {advanced && !updating && (
            <>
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
              <button
                className="secondary import-button"
                aria-label="Import JSON"
                title="Import JSON (⌘O)"
                onClick={pick}
                disabled={busy}
              >
                <FileUp size={15} />
                <span>Import JSON</span>
              </button>
              <button
                className="secondary palette-trigger"
                aria-label="Search"
                title="Search this workspace (⌘K)"
                onClick={() => search(true)}
                disabled={busy}
              >
                <Search size={15} />
                <kbd>⌘K</kbd>
              </button>
            </>
          )}
          <ModeSwitch {...mode} />
        </header>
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
          className={
            !advanced
              ? 'simple-space'
              : !updating && (page === 'Task inspector' || page === 'Live inspector')
                ? 'inspecting'
                : ''
          }
        >
          {tools && (
            <DevelopmentActions
              agent={agent}
              pc={pc}
              batch={batch}
              update={update}
              open={open}
              viewGroup={advanced ? undefined : (key) => simple('Results', key)}
              disabled={busy || !ready}
            />
          )}
          {!advanced && !updating && (
            <div className="simple-content">
              {page === 'Development' && (
                <RepositoryDetails update={update} pc={pc} browse={() => navigate('Development')} />
              )}
              {page !== 'Results' && (
                <Workstation agent={agent} manage={() => navigate('Tests')} monitor={monitor} />
              )}
              {page === 'Dashboard' && (
                <LatestEvaluation
                  entries={entries}
                  ready={ready}
                  open={open}
                  results={() => simple('Results')}
                />
              )}
              {page === 'Results' && (ready ? history(true) : <p role="status">Reading local history…</p>)}
            </div>
          )}
          {/* Keep the current editor, filters and experiment settings across mode changes.
              The agent, deployment and report queue always run above this boundary. */}
          {mode.visited && (
            <KeepState mode={advanced && !updating ? 'visible' : 'hidden'}>
              {view === 'Dashboard' &&
                (report ? (
                  <Qualification
                    key={id}
                    execution={selected?.remoteId ? selected.status : undefined}
                    report={report}
                    inspect={inspect}
                    details={details}
                  />
                ) : (
                  remote && (
                    <RemoteResults
                      key={id}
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
              <Suspense
                fallback={
                  <div className="empty" role="status">
                    Opening {view}…
                  </div>
                }
              >
                {view === 'Development' && <Development entries={entries} />}
                {view === 'Intelligence Landscape' &&
                  (ready ? (
                    <Landscape
                      focusSuite={focusSuite}
                      entries={entries}
                      selected={selected}
                      agent={agent}
                      monitor={monitor}
                      open={open}
                      tests={() => navigate('Tests')}
                      compare={() => navigate('Compare')}
                    />
                  ) : (
                    <div className="empty" role="status">
                      Reading history…
                    </div>
                  ))}
                {view === 'Compare' && ready && <Comparison entries={entries} />}
                {view === 'Experiments' &&
                  (report ? (
                    <ExperimentAnalysis key={id} report={report} inspect={inspect} events={remote?.events} />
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
              </Suspense>
              {view === 'Tests' && (
                <Tests
                  focusSuite={focusSuite}
                  agent={agent}
                  monitor={monitor}
                  archived={archived}
                  open={open}
                />
              )}
              {view === 'Live inspector' && (
                <div className="inspector live">
                  <ConnectionNotice agent={agent} />
                  <RunBar agent={agent} open={open} archived={archived} />
                  {progress && !progress.removed ? (
                    <TraceInspector
                      key={progress.run.id + focus}
                      initial={liveTrace}
                      run={progress.run}
                      events={progress.events}
                      execution={archived?.status}
                      connected={!!pc}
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
              {view === 'Task inspector' && (
                <div className="inspector task-view" key={id + focus}>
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
                    <Suspense fallback={<div className="empty" role="status">Opening task inspector…</div>}>
                      <TaskDetail report={report} initial={task} onSelect={setTask} events={remote?.events} />
                    </Suspense>
                  ) : (
                    remote && (
                      <SavedTrace
                        execution={selected?.status}
                        run={remote.run}
                        events={remote.events}
                        initial={trace}
                      />
                    )
                  )}
                </div>
              )}
              {view === 'History' && history(false)}
            </KeepState>
          )}
        </main>
      </div>
      {advanced && searching && (
        <Palette
          agent={{ health: pc, progress }}
          selection={selection}
          entries={entries}
          close={() => search(false)}
          select={selectDestination}
        />
      )}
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
      {modal === 'help' && (
        <Modal title="Using VIOLETT Lab" close={() => setModal(null)}>
          <p>
            Use Simple for live workstation status and saved Results. Switch to Advanced for pairing in Tests,
            detailed reports, experiments and local search. Opening a run or a tool switches to Advanced.
          </p>
          {advanced && (
            <>
              <p>
                Import a private JSON report from <code>benchmarks.qualification</code> (UTF-8, up to 8 MiB).
                The example uses injected responses and simulated hardware. Its timing describes the offline
                harness.
              </p>
              <p>
                Select a point on the latency chart or a result in the task grid to open the inspector. A
                complete schedule may include failed turns. A successful turn can still miss a scoring
                condition.
              </p>
              <p>
                Compare two archived qualifications or explore the illustrative pair. Development reads public
                GitHub metadata on demand. Neither view starts an experiment.
              </p>
              <p>
                Open Tests to pair with your private Windows agent and run an approved benchmark. The Live
                inspector resumes after a disconnect. History keeps reports and your experiment notes on this
                Mac.
              </p>
            </>
          )}
          {[
            ...(advanced ? shortcuts : simplePages).map((p, i) => ['⌘' + (i + 1), p]),
            ...(advanced
              ? [
                  ['⌘O', 'Import JSON'],
                  ['⌘K', 'Search workspace'],
                ]
              : []),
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
