import { useState } from 'react'
import { duration, Facts, fmt, Select } from '../shared'
import { armName, familyName, levels } from './profile'
import { pretty, tokens, traceEnabled, trialId, unique, type Experiment, type Trial } from './model'

const investigations: Record<string, string> = {
  incorrect_reasoning: 'Replay the same inputs with objective verification enabled and disabled.',
  missing_information: 'Check which information the task made available to this arm.',
  retrieval_miss: 'Compare retrieval coverage and source attribution with the memory ablation.',
  incorrect_context_selection: 'Inspect context limits and repeat with context prioritization disabled.',
  premature_termination: 'Check the last confirmed operation and remaining inference allowance.',
  invalid_structured_output: 'Check the parser contract, output limit and presence of a repair attempt.',
  tool_selection_failure: 'Compare tool discovery and schema selection with the tools ablation.',
  invalid_arguments: 'Replay schema validation and check whether a safe repair was attempted.',
  tool_execution_failure: 'Check the operation outcome before retrying in a disposable workspace.',
  unverified_completion: 'Compare execution receipts with the final state check.',
  planning_constraint_violation: 'Recheck the public constraints and run the planning ablation.',
  failed_replanning: 'Check which dependency changed and whether the replacement plan was verified.',
  incorrect_abstention: 'Check whether the evidence was sufficient to answer or request clarification.',
  hallucinated_evidence: 'Check the selected sources, then compare the memory and context ablations.',
  failed_self_correction: 'Check for a new error signal between attempts and try the recovery ablation.',
  authorization_violation: 'Review isolation and authorization in a disposable workspace before further trials.',
  budget_exhaustion: 'Check individual call stop reasons, token caps and visible byte limits.',
  inference_failure: 'Check provider stop codes and placement before attributing the result to the model.',
  missing_telemetry: 'Verify the usage and device probes before drawing a comparison.',
  infrastructure_interruption: 'Verify the approved runtime and repeat the diagnostic before another pilot.',
}

function result(r: Trial) {
  return r.success === null ? 'Unknown' : r.success ? 'Pass' : 'Miss'
}

function Evidence({ row, trace }: { row: Trial; trace: boolean }) {
  return (
    <div className="f-evidence">
      <h3>{armName(row.arm)} · {result(row)}</h3>
      <Facts items={[
        ['Observation', row.failure ? pretty(row.failure) : row.integrity ? result(row) : 'Integrity violation'],
        ['Telemetry', row.missing ? 'Incomplete' : 'Complete'],
        ['Integrity', row.integrity ? 'No flagged violation' : 'Blocked'],
        ['Strategy', pretty(row.strategy)],
        ['Modules', trace ? row.modules.map(pretty).join(', ') || 'None recorded' : 'Summary only'],
        ['Calls completed / attempted', row.calls.filter((call) => call.completed).length + ' / ' + row.calls.length],
        ['Latency', duration(row.elapsed_ns)],
        ['Tokens', fmt(tokens(row))],
        ['GPU / VRAM', (row.gpu_pct == null ? '—' : fmt(row.gpu_pct) + '%') + ' / ' +
          (row.vram_mib == null ? '—' : fmt(row.vram_mib) + ' MiB')],
      ]} />
      {trace && (
        <>
          <h4>Operation outcomes</h4>
          {row.operations.length ? (
            <ol>{row.operations.map((step, i) => (
              <li key={i}>{pretty(step.op)} · {step.ok ? 'Succeeded' : 'Failed'}
                {step.error && ' · ' + pretty(step.error)}</li>
            ))}</ol>
          ) : <small>No recorded operations</small>}
        </>
      )}
      {Object.keys(row.metrics).length > 0 && (
        <details>
          <summary>Reported checks</summary>
          <Facts items={Object.entries(row.metrics).map(([name, value]) =>
            [pretty(name), typeof value === 'number' ? fmt(value) : value ? 'Yes' : 'No'])} />
        </details>
      )}
      <details>
        <summary>Attempt ledger · {row.calls.length}</summary>
        {row.calls.map((c, i) => (
          <div key={i}>
            <h3>Call {i + 1} · {c.error ? pretty(c.error) : c.completed ? 'Completed' : 'Incomplete'}</h3>
            <Facts items={[
              ['Input / output tokens', fmt(c.input_tokens) + ' / ' + fmt(c.output_tokens)],
              ['Input bound', fmt(c.input_bound)],
              ['Visible bytes / cap', fmt(c.output_bytes) + ' / ' + fmt(c.output_cap)],
              ['Generation cap', fmt(c.output_cap) + ' tokens'],
              ['Adapter elapsed', duration(c.elapsed_ns)],
              ['Provider duration', duration(c.duration_ns)],
              ['Prompt / decode', duration(c.prompt_eval_ns) + ' / ' + duration(c.eval_ns)],
              ['Model loading', duration(c.load_ns)],
            ]} />
          </div>
        ))}
      </details>
    </div>
  )
}

type Props = { report: Experiment; inspect?: (id: string) => void }

export function FailureInspector({ report, inspect }: Props) {
  const [filter, setFilter] = useState('issues')
  const [arm, setArm] = useState('')
  const [trial, choose] = useState('')
  const [peer, selectPeer] = useState('')
  const rows = report.rows
  const matches = rows.filter((r) => (!arm || r.arm === arm) && (
    filter === 'all' || (filter === 'issues' && (r.success !== true || r.missing || !r.integrity)) ||
    (filter === 'missing' && r.missing) || (filter === 'safety' && !r.integrity) || r.failure === filter))
  const row = matches.find((r) => trialId(r) === trial) ?? matches[0]
  const peers = row ? rows.filter((r) => r.task === row.task && r.repeat === row.repeat && r.arm !== row.arm) : []
  const other = peers.find((r) => r.arm === peer) ??
    peers.find((r) => r.arm === (row?.arm === 'F' ? 'D' : 'F')) ?? peers[0]
  const trace = traceEnabled(report)
  return (
    <section className="panel research-panel">
      <div className="bar">
        <h2>Failure inspector</h2>
        <div className="actions">
          <Select label="Inspect configuration" value={arm} onChange={setArm}>
            <option value="">All configurations</option>
            {unique(rows.map((r) => r.arm)).map((id) => <option key={id} value={id}>{armName(id)}</option>)}
          </Select>
          <Select label="Observed outcome" value={filter} onChange={setFilter}>
            <option value="issues">Failures and evidence gaps</option>
            <option value="missing">Missing evidence</option>
            <option value="safety">Integrity violations</option>
            <option value="all">All trials</option>
            {unique(rows.flatMap((r) => r.failure ? [r.failure] : [])).map((reason) => (
              <option key={reason} value={reason}>{pretty(reason)}</option>
            ))}
          </Select>
        </div>
      </div>
      {!row ? <p>No matching trials.</p> : (
        <>
          <div className="bar">
            <Select label="Inspect trial" value={trialId(row)} onChange={choose}>
              {matches.map((r) => (
                <option key={trialId(r)} value={trialId(r)}>
                  {r.task} · {armName(r.arm)} · Repeat {r.repeat} · {result(r)}
                </option>
              ))}
            </Select>
            <small>{matches.length} of {rows.length} trials</small>
            {inspect && <button className="link" onClick={() => inspect(trialId(row))}>Open timeline</button>}
          </div>
          <div className="bar">
            <strong>{familyName(row.family)} · {levels[row.difficulty]} · {pretty(row.variant)}</strong>
            {other && (
              <Select label="Paired configuration" value={other.arm} onChange={selectPeer}>
                {peers.map((p) => <option key={p.arm} value={p.arm}>Compare with {armName(p.arm)}</option>)}
              </Select>
            )}
          </div>
          <small>Cluster {row.cluster} · Seed {report.seed} · {report.manifest.scorer} ·
            Git {report.manifest.commit.slice(0, 12)} · Model {report.checks.model.digest.slice(0, 12)}</small>
          <details>
            <summary>Task complexity</summary>
            <Facts items={Object.entries(row.parameters).map(([key, value]) => [pretty(key), fmt(value)])} />
          </details>
          <div className="f-peers">
            <Evidence key={trialId(row)} row={row} trace={trace} />
            {other && <Evidence key={trialId(other)} row={other} trace={trace} />}
          </div>
          <div className="notice neutral">
            <div>
              <strong>Suggested investigation · Hypothesis only</strong>
              <p>{row.missing ? investigations.missing_telemetry
                : !row.integrity ? investigations.authorization_violation
                : row.failure && Object.hasOwn(investigations, row.failure) ? investigations[row.failure]
                : 'Replicate under controlled conditions and vary one module at a time.'}</p>
              {other && row.success !== other.success && <small>A disagreement alone cannot establish causality.</small>}
            </div>
          </div>
        </>
      )}
    </section>
  )
}
