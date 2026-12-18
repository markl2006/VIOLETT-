# Diagnose the live Deep throughput workflow

The owner reported successful hardware checks, full GPU residency, Instant and warm responses, reviewed memory retrieval and conversational follow-up on Windows Python 3.11, Ollama 0.40.23 and Qwen3.5 9B Q4_K_M at an 8,192-token context with thinking disabled. The following Deep scenario failed with `tools_unverified_calculation`. The reported timings concern that owner's run and have not been reproduced in this development environment.

## Established failure boundary

The `tools_` prefix identifies the scenario. The suffix comes from PRIME's answer verifier before the diagnostic's answer-format and workflow checks. For this percentage-change request, [check_answer](../src/violett/prime/evidence.py) raises `unverified_calculation` after a verified `calculate` receipt with operation `percent_change`, when the proposed answer lacks a recognizable percentage, gives another percentage, or contradicts the result's direction. Operand grounding runs before that check.

This distinguishes the reported failure from invalid Ollama tool parsing (`invalid_tool_call` or `provider_protocol`), schema rejection (`invalid_arguments`), invocation failure (`tool_failed`), result verification failure (`verification_failed`) and missing executed percentage calculation (`missing_calculation`). Offline wrong-direction frames reproduce the reported code. The original model candidate and receipt were not captured, so the precise percentage, direction or operand mistake remains unknown.

The [Ollama v0.40.23 Qwen3.5 parser](https://github.com/ollama/ollama/blob/v0.40.23/model/parsers/qwen35.go) delegates tool parsing to [Qwen3CoderParser](https://github.com/ollama/ollama/blob/v0.40.23/model/parsers/qwen3coder.go), which emits complete structured calls, converts integer schema values and assigns sequential indices. PRIME's current parser matches this protocol and the [official streaming tool workflow](https://docs.ollama.com/capabilities/tool-calling#tool-calling-with-streaming). No valid unsupported response has been demonstrated, so this change leaves parsing intact.

## Changes and unchanged acceptance

The calculator description now spells out `left=earlier`, `right=current` and `100 * (right - left) / left`, and explains that the result is a signed percentage. It contains no fixture operands or expected answer. The diagnostic prompt consistently asks for source retrieval, an executed `percent_change` calculation and a concise percentage plus direction. The earlier prompt combined an explanation request with an exact concise-output request.

The diagnostic still requires all of the following.

- A successful verified search, optionally followed by a note read.
- Source evidence available before the calculation.
- The exact `percent_change` call with observed earlier and current values, in separate ordered tool rounds.
- A verified executed result, a correct final percentage and direction, and the expected source.
- The original provider, mode, resource bounds, source freshness and model/GPU identity checks.

Model arithmetic cannot replace a tool receipt. Wrong operations, wrong direction, invented arithmetic, malformed calls and failed execution continue to fail. No approval or retry policy is changed.

## Optional safe tool diagnostics

Add `--tool-diagnostics` to the complete `--live` diagnostic. It requires the same independently approved model digest. It is incompatible with `--investigation`.

The optional top-level `tool_diagnostics` object describes only the synthetic Deep scenario and is retained on failure. It is empty if execution stops before that scenario. Without the flag, the report retains its existing structure.

| Field | Meaning |
| --- | --- |
| `proposals` | Model round, a registered tool name or `unregistered`, and whether the adapter accepted the structured proposal. This does not attest to execution. |
| `steps` | Persisted tool rounds and actual schema, execution and result-verification outcomes. Null means the outcome was not established. |
| `operation` / `expected_operands_match` | A known arithmetic operation and whether its arguments match the synthetic earlier/current pair in order. Arguments are never printed. |
| `verified_result` | Numeric result only for an independently rechecked registered operation on the public fixture values. Other operands and results are omitted. |
| `candidate_checks` | Boolean checks for a percentage, agreement with the fixture percentage, and the expected direction. Candidate text and numeric claims are never printed. These describe an answer and do not certify execution. |
| `fixture_source_present` | Whether the expected synthetic source appears in this turn's provenance. |
| `failure_code` / `failure_category` | Fixed allowed codes and a stage classification. Unknown codes are replaced. |
| `model_errors` | Allowed provider/parser error codes with model round. |

The collector never emits prompts, responses, hidden thinking, raw arguments, note text, unknown names, raw error messages, paths, URLs, tokens, account IDs or argument hashes. It observes adapter-validated chunks and persisted receipts. It neither executes tools nor grants authority.

## Rerun on the Windows RTX 5080

After review and merge, update the checkout. To validate the PR before merge, replace the two Git commands with `git fetch origin` and `git switch --detach origin/codex/qwen-tools-verification`. Keep the existing operator-approved loopback Ollama setup and installed model from the [hardware runbook](windows-ollama.md).

```powershell
Set-Location -LiteralPath (Join-Path $HOME 'VIOLETT')
git switch main
if ($LASTEXITCODE -ne 0) { throw 'Cannot switch to main' }
git pull --ff-only origin main
if ($LASTEXITCODE -ne 0) { throw 'Cannot update main' }
uv sync --frozen --python 3.11
if ($LASTEXITCODE -ne 0) { throw 'Locked environment setup failed' }
$env:PYTHONPATH = 'src'
$env:VIOLETT_OLLAMA_URL = 'http://127.0.0.1:11434'
$env:VIOLETT_OLLAMA_MODEL = 'qwen3.5:9b'
$env:VIOLETT_OLLAMA_CONTEXT = '8192'
$approved = Read-Host 'Previously approved full model SHA-256 digest'
if ($approved -cnotmatch '^[0-9a-f]{64}$') { throw 'Invalid digest' }
$file = Join-Path $env:TEMP ('violett-deep-' + [guid]::NewGuid() + '.json')
$raw = uv run --offline --frozen --python 3.11 python -m benchmarks.diagnostics --live --digest $approved --quantization Q4_K_M --tool-diagnostics
$diagnosticExit = $LASTEXITCODE
$raw | Set-Content -LiteralPath $file -Encoding utf8
Write-Output $file
$result = $raw | ConvertFrom-Json
$result.tool_diagnostics | ConvertTo-Json -Depth 8
if ($diagnosticExit -ne 0) { throw 'Diagnostic failed. Keep the saved report.' }
if ($result.ok -ne $true -or $result.scope -ne 'live' -or $result.platform -ne 'win32') { throw 'No successful Windows live result' }
```

In a second PowerShell window keep the independent sampler running during the diagnostic.

```powershell
nvidia-smi --query-gpu=timestamp,name,driver_version,utilization.gpu,memory.used,memory.free,memory.total --format=csv -l 1
```

Keep failed reports and inspect the tool stage category before changing anything else. A successful tool turn must also finish the cancellation/interruption scenario before the complete diagnostic passes.

## Validation scope

Offline tests use synthetic Ollama frames with the real PRIME host and gateway. They distinguish successful verified calculation, wrong direction, wrong operation, missing calculation, parser rejection, schema rejection, invocation failure, result rejection and unsafe candidate text. Privacy tests inject arbitrary names, operands, results and error strings. Windows CI runs the full existing suite on Python 3.11 and 3.15.

**One complete live diagnostic passed on the target PC, as reported by the owner.** At runtime commit `bb7df92`, the owner executed the full `--live --tool-diagnostics` command on the Windows RTX 5080 with the reported Python, driver, Ollama and Qwen configuration. The returned summary had `ok=true`, `exit_code=0` and `error=null`.

The trace recorded `search_notes` in model/tool round1, then `calculate` in round2, followed by a final candidate in model round3. Both proposals passed adapter validation. Both tools passed schema validation, execution and result verification. The calculation used `percent_change`, its operands matched the fixture in order, and the verified result was `25.0`. The expected source was present. All candidate percentage and direction checks were true. There were no model errors or failure categories. Complete diagnostic success also requires the subsequent interruption/cancellation scenario.

This is one successful model run following the combined instruction changes. It does not isolate which wording change or generation variation explains the difference from the original failure. The original rejected candidate remains unavailable. This macOS development workspace has no direct Windows GPU access. No model downloads, GPU changes or service changes were made.
