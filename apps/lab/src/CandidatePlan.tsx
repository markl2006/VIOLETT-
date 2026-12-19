import { useState } from 'react'
import { finalTurn, knownPrompts, stableEnvironment } from './comparison'
import { entryName } from './HistoryView'
import { example, type Entry, type Selection } from './library'
import { Facts, RecordView, Select } from './shared'
import { qualification, useSource } from './sources'

type PlanningReview = { candidate: string; baseline: string }

// This is a local proposal, never agent settings. There is no IPC for submitting it.
// Only copy reproducibility fields. Do not include PR text, events or annotations.
export function preparePlan(sha: string, source: Selection, review?: PlanningReview) {
  const { id, report, remote } = source
  if (
    !review ||
    review.candidate !== sha ||
    review.baseline !== id ||
    !/^[0-9a-f]{40}$/.test(sha) ||
    !report?.complete ||
    !report.suite ||
    (id === example.id ? source !== example : !/^[0-9a-f]{64}$/.test(id)) ||
    !report.rows.every(finalTurn) ||
    !knownPrompts(report) ||
    !stableEnvironment(report)
  )
    return null
  const { model, gpu_before: gpu, version, before, resident } = report.checks
  if (
    !model ||
    !gpu ||
    !version ||
    !before ||
    !resident ||
    resident.provider.placement !== 'gpu' ||
    resident.provider.size_vram !== resident.provider.size ||
    resident.provider.size <= 0 ||
    model.quantization !== 'Q4_K_M' ||
    model.thinking !== false ||
    !['qwen3.5:9b', 'qwen3.5:9b-q4_K_M'].includes(model.tag) ||
    !/^[0-9a-f]{64}$/.test(model.digest) ||
    model.context !== 8192 ||
    !Number.isInteger(report.seed) ||
    report.seed < 0 ||
    report.seed > 2147483647 ||
    !Number.isInteger(report.repeats) ||
    report.repeats < 1 ||
    report.repeats > 5
  )
    return null
  return {
    version: 1,
    purpose: 'qualification-proposal',
    execution: 'blocked',
    candidate: { repository: 'markl2006/VIOLETT-', sha, provenance: 'public-unverified' },
    baseline: {
      archiveSha256: id === example.id ? null : id,
      source: id === example.id ? 'baseline-v11.json fixture' : remote ? 'paired' : 'unverified import',
      scope: report.scope,
      engineSha: remote?.run.commit ?? null,
    },
    qualification: {
      contract: 'V1.1',
      suite: report.suite,
      promptsSha256: report.prompts_sha256,
      arms: report.arms,
      repeats: report.repeats,
      seed: report.seed,
      scheduled: report.scheduled,
      model: model.tag,
      digest: model.digest,
      context: model.context,
      quantization: model.quantization,
      thinking: model.thinking,
      templateSha256: model.template_sha256,
      parametersSha256: model.parameters_sha256,
    },
    environment: {
      platform: report.platform,
      server: version,
      gpu: gpu.name,
      driver: gpu.driver,
      deviceMiB: gpu.total_mib,
      initialResidency: before.residency,
      placement: resident.provider.placement,
      loadedContext: resident.provider.context_length,
    },
  }
}

function Review({ sha, source }: { sha: string; source: Selection }) {
  const [checked, setChecked] = useState(false)
  const [review, setReview] = useState<PlanningReview>()
  const report = source.report
  if (!report) return <p>Choose an archived qualification with a report.</p>
  const plan = preparePlan(sha, source, review)
  return (
    <>
      <Facts
        items={[
          [
            'Source',
            report.scope === 'injected'
              ? 'Illustrative fixture'
              : source.remote
                ? 'Paired agent'
                : 'Unverified import',
          ],
          ['Archive SHA-256', <code>{source.id === example.id ? 'Bundled fixture' : source.id}</code>],
          ['Baseline revision', <code>{source.remote?.run.commit ?? 'Unavailable'}</code>],
          [
            'Model / context',
            report.checks.model && report.checks.model.tag + ' / ' + report.checks.model.context,
          ],
          ['Model digest', <code>{report.checks.model?.digest ?? 'Unavailable'}</code>],
          [
            'Suite / repeats / seed',
            (report.suite ?? 'legacy') + ' / ' + report.repeats + ' / ' + report.seed,
          ],
        ]}
      />
      <label className="review-plan">
        <input
          type="checkbox"
          checked={checked}
          onChange={(e) => {
            setChecked(e.target.checked)
            setReview(undefined)
          }}
        />
        I reviewed this SHA and baseline for planning only.
      </label>
      <button
        className="secondary"
        disabled={!checked || !!review}
        onClick={() => setReview({ candidate: sha, baseline: source.id })}
      >
        Prepare local plan
      </button>
      {review &&
        (plan ? (
          <RecordView data={plan} />
        ) : (
          <p role="alert">This source lacks a supported, complete V1.1 schedule or environment.</p>
        ))}
    </>
  )
}

export function CandidatePlan({ sha, entries }: { sha: string; entries: Entry[] }) {
  const [id, setId] = useState('')
  const { source, error } = useSource(id)
  const eligible = entries.filter(
    (e) => qualification(e) && e.suite && e.complete && (!e.remoteId || e.status === 'completed'),
  )
  return (
    <details className="candidate-plan">
      <summary>Plan a qualification</summary>
      <p>
        Choose a V1.1 baseline for this public SHA. Plans stay in this view. Execution is blocked pending code
        review, isolation, pinned dependencies and separate authorization.
      </p>
      <Select label="Planning baseline" value={id} onChange={setId}>
        <option value="">Choose baseline…</option>
        {eligible.map((e) => (
          <option key={e.id} value={e.id}>
            {entryName(e)} · {e.id.slice(0, 10)}
          </option>
        ))}
        <option value={example.id}>Illustrative fixture · Baseline</option>
      </Select>
      {error && <p role="alert">{error}</p>}
      {source && (source.id === example.id || eligible.some((e) => e.id === source.id)) && (
        <Review key={sha + id} sha={sha} source={source} />
      )}
    </details>
  )
}
