import { Fragment } from 'react'
import type { Diagnostics } from './report'
import { Facts } from './shared'
import './diagnostics.css'

function check(value: boolean | null) {
  if (value == null) return <span className="muted">—</span>
  return value ? <span className="good">Passed</span> : <span className="bad">Failed</span>
}

function yesNo(value: boolean | null | undefined) {
  return value == null ? '—' : value ? 'Yes' : 'No'
}

export function DiagnosticsView({ trace }: { trace: Diagnostics }) {
  // The provider and tool gateway have separate round counters.
  const records = [...trace.proposals, ...trace.candidate_checks, ...trace.model_errors].sort(
    (a, b) => a.model_round - b.model_round,
  )
  const evidence: [string, boolean | null | undefined][] = [
    ['Project state tool offered', trace.project_state_offered],
    ['Confirmed correction in prompt', trace.confirmed_correction_in_prompt],
    ['Superseded record in prompt', trace.superseded_in_prompt],
    ['Inferred record in prompt', trace.inferred_in_prompt],
    ['Draft in prompt', trace.draft_in_prompt],
    ['Fixture source present', trace.fixture_source_present],
    ['Source attributed', trace.source_attributed],
    ['Verified evidence chain', trace.verified_evidence_chain],
    ['Verified multiplication', trace.verified_product],
    ['Expected phrase present', trace.expected_phrase_present],
    ['Number written as a digit', trace.number_as_digit],
    ['Number only', trace.number_only],
    ['Obsolete answer', trace.obsolete_answer],
    ['Abstained', trace.abstained],
  ]
  return (
    <>
      <section className="evidence">
        <h3>Model diagnostics</h3>
        {!records.length && <p>No tool proposals, response checks or model errors recorded.</p>}
        {records.map((record, i) => (
          <div className="model-record" key={i}>
            <h4>Round {record.model_round}</h4>
            {'name' in record ? (
              <div>
                Proposed <code>{record.name}</code> · Parser {check(record.parser_validation)}
              </div>
            ) : 'code' in record ? (
              <div>
                Model error · <code className="bad">{record.code ?? '—'}</code>
              </div>
            ) : (
              <div>
                <strong>Response checks</strong>
                <Facts
                  items={[
                    ['Percentage present', yesNo(record.percentage_present)],
                    ['Percentage values match', yesNo(record.percentage_values_match_expected)],
                    ['Percentage claim matches', yesNo(record.percent_claim_matches_expected)],
                    ['Expected direction present', yesNo(record.expected_direction_present)],
                    ['Valid direction', yesNo(record.direction_valid)],
                  ]}
                />
              </div>
            )}
          </div>
        ))}
      </section>
      <section className="evidence">
        <h3>Tool steps</h3>
        {trace.steps.length ? (
          <>
            <table className="tool-steps">
              <thead>
                <tr>
                  <th>Round</th>
                  <th>Tool</th>
                  <th>Schema</th>
                  <th>Execution</th>
                  <th>Verification</th>
                </tr>
              </thead>
              <tbody>
                {trace.steps.map((step, i) => (
                  <Fragment key={i}>
                    <tr>
                      <th>{step.tool_round}</th>
                      <td>
                        <code>{step.name}</code>
                      </td>
                      <td>{check(step.schema_validation)}</td>
                      <td>{check(step.execution)}</td>
                      <td>{check(step.result_verification)}</td>
                    </tr>
                    {(step.error || step.operation) && (
                      <tr>
                        <td className="step-detail" colSpan={5}>
                          {step.error && <code className="bad">{step.error}</code>}
                          {step.operation && <code>{step.operation}</code>}
                          {step.expected_operands_match != null && (
                            <span>Operands match · {yesNo(step.expected_operands_match)}</span>
                          )}
                          {step.result_verification && step.verified_result != null && (
                            <span>Verified result · {step.verified_result}</span>
                          )}
                        </td>
                      </tr>
                    )}
                  </Fragment>
                ))}
              </tbody>
            </table>
            <small>A dash means the stage has no recorded result.</small>
          </>
        ) : (
          <p>No tool steps recorded.</p>
        )}
      </section>
      <section className="evidence">
        <h3>Evidence and response</h3>
        <Facts
          items={evidence.filter(([, value]) => value != null).map(([label, value]) => [label, yesNo(value)])}
        />
      </section>
    </>
  )
}
