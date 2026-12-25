# Phase 1 procedural data on the RTX 5080

The committed v7 examples train the [v11 family adapters](training-pipeline.md).
The local calibration set measures performance on fresh instances of the same
task types. The sampling loop collects additional training examples. These
three workflows use different seed ranges and exclude duplicate task text.

## Reproduce the training data offline

From the repository root, run the generator with Python 3.11 or newer.

```powershell
py -3.12 -m benchmarks.phase_1_adapter.generate_train_v7
```

The writer uses seed 711000 plus the family index. For each family it
generates 50 easy, 50 medium and 50 hard examples in `fixtures_train_v7`.
Each JSON file contains only the ID, family, task and expected answer.
The separate `fixtures_train_v7.thinking.json` maps each ID to a computed
solution. The manifest records the seed, generator SHA-256, counts and
deduplication result. Replay uses the original tools templates and preserves
the original generator revision in the v7 manifest. The writer checks a
digest of all 750 fixtures and explanations before writing. New calibration
runs use the current generator and record its SHA-256 separately.

## Prepare for live collection

Use the separate, clean training checkout and Python environment from
[the training guide](training-pipeline.md). Run the following commands in
that PowerShell session. Reserve the GPU for this process. Stop other jobs
and use local Ollama with cloud access disabled. The collection commands
use real model calls at `127.0.0.1:11434`.

```powershell
Set-Location -LiteralPath $repo
$env:PYTHONPATH = (Resolve-Path .\src).Path
$env:HF_HUB_OFFLINE = '1'
ollama ps
```

## Calibrate once and freeze the set

```powershell
& $py -m benchmarks.phase_1_adapter.calibrate_heldout
if ($LASTEXITCODE) { throw 'Calibration failed. Review the counts before continuing.' }
```

For each family, calibration starts with 40 tasks at each difficulty and
probes `qwen3.5:9b` with the benchmark's deterministic thinking profile.
It adds batches of 20 targeting the missing outcome, up to 200 candidates
per family. Budget for 600 to 1,000 calls on the first run. Medium and hard
tools prompts include lookalike file IDs, case-sensitive owner and size
filters, exclusions and sums. Hard tasks also require resolving conflicting
updates in order before applying filters.

| Family | Passes | Misses | Selected |
| --- | ---: | ---: | ---: |
| Memory | 12 | 12 | 24 |
| Planning | 12 | 12 | 24 |
| Reasoning | 12 | 12 | 24 |
| Robustness | 12 | 12 | 24 |
| Tools | 6 | 6 | 12 |
| Total | 54 | 54 | 108 |

The **54/108 selection score is fixed by design**. Tools contributes half
as many pairs as each other family. A fresh baseline run can differ. Use this set
to compare models on the same prompts, and keep the original extended
held-out suite as the primary gate. The shared generator templates also mean
these scores measure transfer within known task types.

The directory `benchmarks/phase_1_adapter/fixtures_heldout_calibrated/`
and its sibling `fixtures_heldout_calibrated_manifest.json` stay local to
the checkout. Each completed family immediately writes a `.cache-<family>.json`
file in that directory. If a family falls short, the final fixtures and
manifest stay unpublished. Rerun the same command to reuse completed families.
Only the families with missing checkpoints need model calls. The evaluator
excludes these files from both the fixture count and the report fingerprint.

Keep the directory and manifest together. Review `model_errors` and
`selected_model_errors` in the manifest. Generation failures count as
misses, with regular incorrect answers preferred when filling the quota.
Calibration checks cached IDs, task uniqueness, schema, counts and the model
and generator profile before reuse. Use `--force` to discard all checkpoints
and probe every family again. If a replacement stops partway through, leave
the previous fixtures and manifest intact and rerun without `--force` to resume.
The original held-out directories and Run All suite list stay unchanged.

## Evaluate the approved pair

The helper uses the Windows [local model approvals](lab/setup-windows.md#optional-phase-1-candidate)
including the single-candidate tag and digest. The approved commit must
match the clean checkout. If a managed update changed revisions, check the
local approval and configure the reviewed revision before running the helper.
Stop the Agent and start with Ollama idle.

```powershell
& $py -m benchmarks.phase_1_adapter.eval_calibrated
if ($LASTEXITCODE) { throw 'Calibrated evaluation failed.' }
```

By default it reads `%LOCALAPPDATA%\VIOLETT\LabAgent\approval.json`
and creates `runtime/phase_1_adapter_calibrated.json`. Use `--approval`
for another local approval file and `--output` for a fresh report filename.
It evaluates 108 baseline calls and then 108 candidate calls. Compare
`fixtures_sha256` across reports to confirm they used the same rows. Review
`baseline_error` and `candidate_error` for zero scores caused by model errors.

## Collect verified training rows

```powershell
& $py -m benchmarks.phase_1_adapter.self_train --family all --rounds 2 --samples-per-task 2 --tasks-per-family 30 --start-model qwen3.5:9b --seed 42
```

Each round samples twice the requested number of tasks per family, with
different seeds per attempt, temperature 0.7, top-p 1 and top-k 40. At the
defaults this is up to 1,200 calls across two rounds. Only a completed
response with a nonempty thinking field and a passing exact-match score
qualifies. The collector keeps one successful trace per selected task.
It chooses mixed outcomes first, then tasks that passed every sample.

Each `runtime/adapter-out-self-<round>-<family>/` contains `rows.json` and
a private `thinking-traces.json` with the selected examples, seeds and
outcome counts. Use `--out-root` to start a separate run. Keep the raw cache
out of reports and source control.

Rounds collect data without updating model weights. The starting model
continues across rounds unless you supply `--round-model TAG` for a subsequent
round. Repeat that flag in order for multiple installed models. The v11
trainer reads only the committed v7 examples and their separate gold solutions.
