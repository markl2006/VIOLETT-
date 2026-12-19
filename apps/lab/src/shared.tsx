import { useEffect, useRef, type ReactNode } from 'react'
import { ChevronDown, Check, CircleAlert, MessageSquare, Minus, TriangleAlert, X } from 'lucide-react'
import { armLabels, taskLabels, type Outcome, type Report } from './report'

export const outcomeLabels = {
  pass: 'Passed',
  review: 'Human review',
  miss: 'Evaluation miss',
  failed: 'Runtime failure',
  unsupported: 'Unsupported',
  unscored: 'Unscored',
}

export const fmt = (n?: number | null) =>
  n == null ? '—' : n.toLocaleString('en-US', { maximumFractionDigits: 2 })
export const duration = (ns?: number | null) => {
  if (ns == null) return '—'
  if (ns >= 1e9) return fmt(ns / 1e9) + ' s'
  if (ns > 0 && ns < 1e6) return fmt(ns / 1e3) + ' µs'
  return fmt(ns / 1e6) + ' ms'
}
export const pct = (fraction?: number | null) => (fraction == null ? '—' : fmt(fraction * 100) + '%')
export const date = (utc: string) =>
  new Date(utc).toLocaleString('en-US', {
    month: 'short',
    day: 'numeric',
    year: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  })
export const platform = (name: string) => (name === 'win32' ? 'Windows' : name === 'darwin' ? 'macOS' : name)

export function Mark({ value }: { value: Outcome }) {
  const Icon = {
    pass: Check,
    review: MessageSquare,
    miss: X,
    failed: CircleAlert,
    unsupported: TriangleAlert,
    unscored: Minus,
  }[value]
  return (
    <span className={'mark ' + value} aria-label={outcomeLabels[value]}>
      <Icon size={14} strokeWidth={2.2} />
    </span>
  )
}

export function ExecutionStatus({ status }: { status: string }) {
  const tone =
    status === 'running' || status === 'cancelling' || status === 'syncing'
      ? 'review'
      : status === 'succeeded' || status === 'completed'
        ? 'good'
        : 'warn'
  return <span className={'chip ' + tone}>{status === 'completed' ? 'Completed' : status}</span>
}

export function Status({ complete }: { complete: boolean }) {
  return (
    <span className={'chip ' + (complete ? 'good' : 'warn')}>
      <i className="dot" />
      {complete ? 'Complete' : 'Incomplete'}
    </span>
  )
}

export function Notice({ report }: { report: Report }) {
  const p = report.pending
  if (report.complete) return null
  return (
    <div className="notice">
      <TriangleAlert size={15} />
      <span>
        Schedule incomplete · {report.error ?? 'No error recorded'}
        {p && (
          <>
            {' '}
            · Pending {armLabels[p.arm]} / {p.task === 'interruption' ? 'Interruption' : taskLabels[p.task]} /
            trial {p.repeat}
          </>
        )}
      </span>
    </div>
  )
}

export function Select({
  value,
  label,
  onChange,
  children,
}: {
  value: string | number
  label: string
  onChange: (value: string) => void
  children: ReactNode
}) {
  return (
    <label className="select">
      <select aria-label={label} value={value} onChange={(e) => onChange(e.target.value)}>
        {children}
      </select>
      <ChevronDown size={13} />
    </label>
  )
}

export function Modal({
  title,
  close,
  children,
  locked = false,
}: {
  title: string
  close: () => void
  children: ReactNode
  locked?: boolean
}) {
  const ref = useRef<HTMLDialogElement>(null)
  useEffect(() => {
    const dialog = ref.current!
    dialog.showModal()
    return () => dialog.close()
  }, [])
  return (
    <dialog
      ref={ref}
      aria-label={title}
      onCancel={(e) => {
        if (locked) e.preventDefault()
        else close()
      }}
      onClick={(e) => {
        if (!locked && e.target === e.currentTarget) close()
      }}
    >
      <section>
        <div className="bar">
          <h2>{title}</h2>
          <button className="icon" aria-label="Close" onClick={close} disabled={locked}>
            <X size={17} />
          </button>
        </div>
        <div className="modal-body">{children}</div>
      </section>
    </dialog>
  )
}

export function Facts({ items }: { items: [string, ReactNode][] }) {
  return (
    <dl>
      {items.map(([k, v]) => (
        <div key={k}>
          <dt>{k}</dt>
          <dd>{v ?? '—'}</dd>
        </div>
      ))}
    </dl>
  )
}

export function RecordView({ data }: { data: unknown }) {
  return <pre tabIndex={0}>{JSON.stringify(data, null, 2)}</pre>
}
