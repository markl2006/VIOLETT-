# Phase E experiment runbook

Read the [preregistered protocol](../specifications/PHASE_E_SCIENTIFIC_EVALUATION.md) before starting. The [implementation audit](../development/PHASE_E_FINAL_AUDIT.md) records the Windows replay diagnosis, scientific checks and remaining limitations. The two new presets are optional. **Run Tests & Report** still runs its original six stages. No Phase E job is launched by startup, updates or the six-stage report.

## Check the harness locally

Use a reviewed checkout with the [normal dependencies](testing.md#automated-checks). From its root on the Mac, these tests use injected providers, synthetic hardware and disposable archives.

```sh
PYTHONPATH=src:tests .venv/bin/python -B -m unittest discover -s tests -p 'test_phase_e*.py' -v
PYTHONPATH=src:tests .venv/bin/python -B -m unittest test_lab_agent_research test_lab_agent_research_validation -v
cd apps/lab
npm test
cargo test --locked --manifest-path src-tauri/Cargo.toml research_python_contract_reopens_both_presets -- --ignored
```

A positive replay knows the scripted development answers. The broken replay supplies invalid responses. These are software controls. Neither measures a model.

## First physical RTX 5080 pilot

1. After review and approval, use the existing [paired development setup](testing.md#two-button-acceptance) at the same reviewed main SHA on both computers. Keep pairing, model approval, archives and the private Tailscale route. Reserve the GPU and Ollama on Windows. Do not run PRIME or another benchmark concurrently. Use the already approved Qwen 3.5 9B Q4_K_M installation with context 8192 and thinking off. No Mac inference or model download is required.
2. In Lab choose **Advanced → Tests**. Confirm the checkout and model digest. Lab pins both when you start a pilot. If either changes, refresh the connection and review the new identity before proceeding. Run **Diagnostic** on the paired Agent. Confirm the RTX 5080, full GPU placement and correct model identity. If the presets are absent, check the Agent revision and connection. If disabled, finish syncing prior results and check the diagnostic. Keep the checks enabled.
3. Under **Approved test → Test suite**, choose **Assistant pilot · Practical** and **Run pilot** once. Use **exactly one 70-task batch**, seed 313 and two repeats. There are 57 tasks with seven arms and 13 with four arms, for **902 trials** plus warmup. Do not start a second job during a disconnect. Reconnect to the existing run. Cancellation or infrastructure failure preserves diagnostic evidence and cannot yield a complete pilot.
4. Open the completed run in **History**. Check provenance, 120 paired Full versus C and D observations each, 100 Full versus Bare pairs, 100 A/A pairs, the integrity gate and failure counts. Close and reopen Lab and verify the run ID and measurements. **Intelligence Landscape → Benchmark → Assistant pilots · Phase E** also opens these reports. Use **Compare** for side-by-side conditions. Incompatible runs do not get a change estimate.
5. If the first run is valid and affordable, separately run **Assistant pilot · Equal budget** with the same approval. Inspect actual matched-pair coverage and consumption. Do not pool the two modes. Stop before any final evaluation for displaced A/A, unclear integrity failures, missing usage, changes to the environment or inadequate coverage.

### Runtime and sample size

There are no physical timings in this implementation. Time the first live batch from run start to completion, including probes. For a provisional estimate while it runs, after a full balanced repeat multiply the elapsed time for 451 trials by two. For planning use measured seconds per complete batch times registered batches, separately per mode. Never extrapolate from injected latencies. Each trial admits at most six calls, 2048 generated tokens total and 180 seconds. The supervised pilot stops at 48 hours. The sum of trial ceilings alone is 45.1 hours, a bound rather than a prediction. The practical ceiling is 1,847,296 generated tokens per batch. Equal budget also reserves at most 8192 combined tokens per trial, or 7,389,184 per batch excluding warmup.

The primary workload has 60 checkpoints and 52 independent scenario clusters per batch. Select C or D on the practical pilot only. Use the displayed pilot power estimate as a planning input, review template diversity and cluster variance, and round up to whole batches. A missing estimate means there is insufficient evidence to size the study. No significance or component attribution follows from either pilot.

## Separately authorized validation and final evaluation

This is a custodian workflow outside the paired UI. A final trial is never an Agent preset. Use an idle, pinned Windows research checkout, the same approved interpreter and a dedicated private directory **outside** Git. Do not overlap a scheduled or supervised job. The custodian controls a freshly generated 32-byte random seed file. Register its SHA-256 commitment, keep the bytes away from developers and archive the agreed method before opening any final data. No personal records, GitHub signing material or production credentials are inputs.

Write `registration.json` in that private directory with these fields. Replace every placeholder from the signed-off practical pilot and sample-size review. For a separate exploratory equal-budget study use a separate registration, directory and seed. The custodian, not this file format, enforces independent review.

```json
{
  "revision": "<40 lowercase hex characters of the approved clean checkout>",
  "model": "<approved local tag>",
  "digest": "<64 lowercase hex characters>",
  "generator": "assistant-v1",
  "scorer": "verified-v1",
  "baseline": "<C or D>",
  "mode": "practical",
  "repeats": 2,
  "batches": 0,
  "seed_hash": "<64 lowercase hex characters of the seed commitment>"
}
```

Replace the deliberately invalid zero batch count with the approved integer. Run the validation split first. In PowerShell at the checkout root, with the directory above under the operator's profile, use

```powershell
$env:PYTHONPATH = 'src;services/lab-agent'
$env:PYTHONUTF8 = '1'
$study = Join-Path $HOME 'violett-study'
$lock = Join-Path $study 'registration.json'
.\.venv\Scripts\python.exe -B -m benchmarks.phase_e.study $lock --validation
if ($LASTEXITCODE -ne 0) { throw 'Validation failed' }
```

Review `validation.json` and freeze the method. Its comparison must use the baseline already chosen on the practical pilot. Analysis checks each saved batch against that registration and recomputes its summary before pooling. **Only with final authorization**, the custodian runs the following once per registered zero-based batch in the same shell, setting the batch number each time. Keep results sealed until all batches finish. An existing destination blocks overwrites. Preserve any interrupted file and log the failed attempt for independent review. Do not rerun individual tasks.

```powershell
$batch = 0
.\.venv\Scripts\python.exe -B -m benchmarks.phase_e.study $lock --final-batch $batch --seed-file (Join-Path $study 'seed.bin')
if ($LASTEXITCODE -ne 0) { throw 'Batch interrupted or rejected' }
```

After every registered batch is present, recompute paired statistics locally with

```powershell
.\.venv\Scripts\python.exe -B -m benchmarks.phase_e.study $lock --analyze
```

Archive the registration, read-only batch files and analysis together. Thresholds are necessary conditions for review. They cannot certify custody or lack of contamination. The Windows-only execution path and physical pilot require device validation. No held-out samples ship with Lab.
