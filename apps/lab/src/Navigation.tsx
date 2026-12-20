import { useCallback, useState } from 'react'
import {
  Activity,
  ChartNoAxesCombined,
  CircleHelp,
  FileChartColumn,
  GitBranch,
  GitCompareArrows,
  History,
  LayoutDashboard,
  Monitor,
  Orbit,
  ScanSearch,
  TestTubes,
} from 'lucide-react'

export const icons = {
  Dashboard: LayoutDashboard,
  Results: FileChartColumn,
  Development: GitBranch,
  History,
  Tests: TestTubes,
  'Live inspector': Activity,
  'Task inspector': ScanSearch,
  'Intelligence Landscape': Orbit,
  Experiments: ChartNoAxesCombined,
  Compare: GitCompareArrows,
}

export type Page = keyof typeof icons
export type View = Exclude<Page, 'Results'>
export const simplePages = ['Dashboard', 'Results', 'Development'] as const
export type SimplePage = (typeof simplePages)[number]
const groups = {
  Workspace: ['Dashboard', 'History', 'Development'],
  Evaluation: ['Tests', 'Live inspector', 'Task inspector'],
  Analysis: ['Experiments', 'Compare', 'Intelligence Landscape'],
} as const

// Keep the original reader's keyboard shortcuts in Advanced.
export const shortcuts: View[] = [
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

export const modeKey = 'violett.lab.interface'
export function useMode() {
  const [advanced, setAdvanced] = useState(() => {
    try {
      return localStorage.getItem(modeKey) === 'advanced'
    } catch {
      return false
    }
  })
  const [visited, visit] = useState(advanced)
  const enterAdvanced = useCallback(() => {
    visit(true)
    setAdvanced(true)
  }, [])
  function switchMode(next: boolean) {
    setAdvanced(next)
    if (next) visit(true)
    try {
      localStorage.setItem(modeKey, next ? 'advanced' : 'simple')
    } catch {
      // A restricted WebView can still switch for this session.
    }
  }
  return { advanced, visited, switchMode, enterAdvanced }
}

export function ModeSwitch({ advanced, switchMode }: ReturnType<typeof useMode>) {
  return (
    <div className="mode-switch" role="group" aria-label="Interface mode">
      <button aria-pressed={!advanced} onClick={() => switchMode(false)}>
        Simple
      </button>
      <button aria-pressed={advanced} onClick={() => switchMode(true)}>
        Advanced
      </button>
    </div>
  )
}

type SidebarProps = {
  page: Page
  advanced: boolean
  disabled: boolean
  connection: string
  reporting: boolean
  active: boolean
  help: () => void
  navigate: (view: View) => void
  simple: (view: SimplePage) => void
}

export function Sidebar({
  page,
  advanced,
  disabled,
  connection,
  active,
  reporting,
  help,
  navigate,
  simple,
}: SidebarProps) {
  function item(view: Page, select: () => void) {
    const Icon = icons[view]
    return (
      <button key={view} aria-current={view === page ? 'page' : undefined} onClick={select}>
        <Icon size={17} />
        {view}
        {view === 'Live inspector' && active && <small>Live</small>}
        {view === 'Dashboard' && reporting && <small>Running</small>}
      </button>
    )
  }
  return (
    <aside inert={disabled} data-tauri-drag-region="">
      <div className="traffic" data-tauri-drag-region="" />
      <div className="logo" data-tauri-drag-region="">
        <svg viewBox="0 0 32 26" width="27" height="23" aria-hidden="true">
          <path fill="#cebaff" d="M0 1h9l12 24h-9z" />
          <path fill="#a17afa" d="M32 1h-9L12 25h9z" />
          <path fill="#7449db" d="M12 25h9l-4.7-9.4z" />
        </svg>
        <strong>VIOLETT</strong> Lab
      </div>
      <nav aria-label="Workspace">
        {advanced
          ? Object.entries(groups).map(([label, pages]) => (
              <div key={label}>
                <h4>{label}</h4>
                {pages.map((view) => item(view, () => navigate(view)))}
              </div>
            ))
          : simplePages.map((view) => item(view, () => simple(view)))}
      </nav>
      <div className="side-bottom">
        <button className="help" onClick={help}>
          <CircleHelp size={16} />
          Help &amp; shortcuts<kbd>⌘/</kbd>
        </button>
        <button
          className="connection"
          title={advanced ? 'Manage workstation in Tests' : 'View development status'}
          onClick={() => (advanced ? navigate('Tests') : simple('Development'))}
        >
          <Monitor size={18} />
          <span>
            Windows agent
            <small
              aria-live="polite"
              className={
                connection === 'Connected' || connection === 'Running'
                  ? 'good'
                  : connection === 'Reconnecting' || connection === 'Stale'
                    ? 'warn'
                    : ''
              }
            >
              <i className="dot" />
              {connection}
            </small>
          </span>
        </button>
      </div>
    </aside>
  )
}
