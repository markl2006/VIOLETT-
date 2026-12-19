import { useState } from 'react'
import type { Report } from './report'
import type { Entry, Selection } from './library'
import { duration, Facts, fmt, Modal, Notice, platform, RecordView } from './shared'

export function RunDetails({
  selection: { report, id, remote },
  entry,
  close,
}: {
  entry?: Entry
  selection: Selection & { report: Report }
  close: () => void
}) {
  const [page, setPage] = useState('Metadata')
  const { checks, interruption } = report
  const { model, gpu_before: gpu, warmup } = checks
  return (
    <Modal title="Run details" close={close}>
      <div className="tabs">
        {['Metadata', 'Checks', 'Interruption', 'Report JSON'].map((p) => (
          <button key={p} aria-pressed={page === p} onClick={() => setPage(p)}>
            {p}
          </button>
        ))}
      </div>
      {page === 'Metadata' && (
        <>
          <Notice report={report} />
          {remote && (
            <Facts
              items={[
                ['Run ID', <code>{remote.run.id}</code>],
                ['Execution', entry?.status ?? remote.run.status],
                ['Original agent status', [remote.run.status, remote.run.error].filter(Boolean).join(' · ')],
                ['Events saved', remote.events.length],
                ['Experiment name', entry?.metadata?.name || '—'],
                ['Cognitive engine version', entry?.metadata?.engine || '—'],
                ['Notes', entry?.metadata?.notes || '—'],
              ]}
            />
          )}
          <Facts
            items={[
              ['Local report ID', <code>{id}</code>],
              ['Started (UTC)', report.utc],
              [
                'Suite',
                report.suite === 'heldout' ? 'Held-out' : report.suite ? 'Baseline' : 'Historical baseline',
              ],
              ['Captured / scheduled turns', report.rows.length + ' / ' + (report.scheduled ?? '—')],
              [
                'Source',
                (report.scope === 'live' ? 'Live recording' : 'Injected fixture') +
                  ' · ' +
                  platform(report.platform),
              ],
              ['Model', model?.tag],
              ['Quantization', model?.quantization],
              ['Context length', fmt(model?.context)],
              ['Ollama version', checks.version],
              ['GPU', gpu?.name],
              ['Driver', gpu?.driver],
              ['Seed', report.seed],
              ['Repetitions', report.repeats],
              ['Model digest', <code>{model?.digest ?? '—'}</code>],
              ['Prompt set SHA-256', <code>{report.prompts_sha256}</code>],
              ['Template SHA-256', <code>{model?.template_sha256 ?? '—'}</code>],
              ['Parameters SHA-256', <code>{model?.parameters_sha256 ?? '—'}</code>],
              ['Agent-verified commit', remote ? <code>{remote.run.commit}</code> : 'Not recorded'],
            ]}
          />
        </>
      )}
      {page === 'Checks' && (
        <>
          <Facts
            items={[
              ['Initial residency', checks.before?.residency],
              ['Warm-up mode', warmup?.mode],
              ['Warm-up duration', duration(warmup?.elapsed_ns)],
              ['Placement', checks.resident?.provider.placement],
            ]}
          />
          <RecordView data={checks} />
        </>
      )}
      {page === 'Interruption' &&
        (interruption.length === 0 ? (
          <p>No interruption probe recorded.</p>
        ) : (
          interruption.map((probe) => (
            <section key={probe.repeat}>
              <h3>Trial {probe.repeat}</h3>
              <Facts
                items={[
                  ['Background cancelled', probe.cancelled ? 'Yes' : 'No'],
                  ['Background first token', duration(probe.background_first_token_ns)],
                  ['Idle foreground', duration(probe.idle.elapsed_ns)],
                  ['Under pressure', duration(probe.foreground.elapsed_ns)],
                ]}
              />
              <details>
                <summary>Probe JSON</summary>
                <RecordView data={probe} />
              </details>
            </section>
          ))
        ))}
      {page === 'Report JSON' && (
        <>
          <p>Recognized qualification fields only. Unrecognized input fields are excluded.</p>
          <RecordView data={report} />
        </>
      )}
    </Modal>
  )
}
