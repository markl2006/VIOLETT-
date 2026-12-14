# Genesis commissioning and the next release decision

## Where the system runs

The live Windows assistant on port 8766 owns its identity, existing conversation history, memory and voice. Its approved commissioning run used one local Qwen model. The November 19 engineering build lives in a separate, owner-controlled staging tree. Its database, source history, synthetic note corpus and operator keys are local to that tree. A restricted worker receives a reviewed retrieval interpreter and fictional records. Candidate authors return a bounded retrieval program or one edit. Native arbitrary candidate Python, host tools and personal data stay outside this execution contract.

## Engineering path

| Milestone | Implemented path | Next decision or verification |
|---|---|---|
| Protect Prime | A DPAPI-encrypted owner snapshot includes the actual working Windows sources, indexed by their individual hashes. An independent process checks deployed idleness and hardware headroom while commissioning the parallel assistant. | Authorize a new live canary only after reviewing the complete staged latency and recovery evidence. The earlier port-8766 restart and single campaign were consumed. |
| Share compute | One Qwen context serves the staged Prime and its research workers. Foreground requests can reclaim the context between synchronized prefill slices and decode steps. CPU-only evaluation may continue during model contention. The supervisor records lane, memory, thermal and capacity measurements. | Use the measured 96-token prefill setting as the idle starting point, with smaller slices under interaction pressure as allowed by the actual policy. Compare recorded queue wait, p95 voice response and useful research in a release-specific live canary. |
| Communicate | Paired local requests can submit bounded research objectives. The planner deduplicates signals and ranks opportunities, and Prime can read structured briefings. The personal reason attached to a flag stays with Learning. The lab receives a category and aggregate evidence. | Commission an independently scored protocol for the next skill before enabling it in the planner. Review whether the fixed symptom categories capture user priorities. |
| Evolve | A source revision records the parent, exact edit, retained instructions, donor and frozen evaluator. Multiple independent arms share caps and a starting implementation. Resumption follows a committed case checkpoint. | Use the observed citation and abstention failures to guide the next source review. Require an unchanged baseline, an independent author for unseen tasks and an explicit stop condition. |
| Evaluate | Three matched development strategies ran at three seeds for each of two objectives. Independently locked panels test missing evidence, temporal changes, cross-note lookup, latency and provenance. | Examine elapsed lookup time alongside end-to-end voice impact. A revised latency threshold would require a justified new protocol before exposing its holdout. |
| Package and recover | A separate release laboratory validates, signs and packages exact source. It owns the staging authority, signed read-only projection, current version and rollback history. All 18 Qwen finalists received signed rejections. A baseline rehearsal verified the same staged Prime citation and abstention before and after rollback. | A real challenger must pass the complete scientific and reliability gates before the owner can approve its exact digest in staging. Production authorization is a separate operator decision. |
| Preserve evidence | The engineering database, source Git history, archived evaluators, development reports and a portable checksummed projection can be inspected and replayed. The evaluator archive is independently pinned before historical code can execute. | Compare future findings across genuinely different task layouts and independent authors. Track unsupported answers and time to a validated improvement. |

## Reproduce a staged verification on this PC

Run these commands from the VIOLETT project using the same installed Python environment. Choose a fresh stage directory. The restore routine refuses to overwrite an existing tree. The pinned weights for Qwen and Whisper must also be present in their existing local model caches.

~~~powershell
$window = '20261119'
$violettPython = Join-Path $env:USERPROFILE '.cache/codex-runtimes/codex-primary-runtime/dependencies/python/python.exe'
$revision = (Get-Content "state/genesis-overnight/$window/latest.json" -Raw | ConvertFrom-Json).revision
$prepared = Join-Path $env:LOCALAPPDATA 'Violett/staging/overnight-20261119'
$restored = Join-Path $env:LOCALAPPDATA 'Violett/staging/overnight-replay-01'
& $violettPython -B -m tools.overnight_checkpoint restore --window $window --stage $restored --revision $revision
& $violettPython -B -m tools.overnight_checkpoint fixtures --window $window --stage $restored --fixture-source $prepared
Set-Location -LiteralPath $restored
& $violettPython -B -m tools.genesis_regression
~~~

The full regression command can initialize real CUDA Whisper and Qwen. Run it separately from timing studies. A Windows commissioning lock serializes the protected runners. For a quick model-free test of session cleanup, run `python -B -m tools.genesis_regression tests/test_genesis_voice_disconnect.py` from the restored directory.

The `tools.genesis_coexistence` and `tools.genesis_endurance` modules take an explicit deadline, a fresh evidence directory and bounded workload parameters. They launch a private, authenticated staging listener. They observe the normal hub's idle state and terminate their own staged job if the desktop needs it. Their measured audio endpoint is the muted browser renderer's first voiced output. Physical acoustic delay requires speaker loopback. Instructions for historical evaluation and portable receipts are in the research and compute appendices.

To reproduce the lighter voice protocol in a future authorized commissioning window, select a new output directory and run from the restored source with the normal hub idle. The protocol uses five independently warmed processes, ten paired blocks, three intensities and ten turns per condition in each block. The locally cached base.en Whisper recognizer uses CUDA int8-float16. Qwen keeps 20 of 37 layers on the GPU. A new process needs 6,200 MiB free before launch. The external watchdog retains the 3,000 MiB running reserve and checks for activity on the production assistant. The earlier distilled version used a separate frozen source and needed 6,700 MiB at launch. Each study has a separate registration and result.

~~~powershell
$receipts = Join-Path $restored 'state/overnight-evidence/matched-voice-repeat'
$deadline = [DateTimeOffset]::UtcNow.AddMinutes(65).ToUnixTimeSeconds()
& $violettPython -B -m tools.genesis_matched_voice --output $receipts --fixture-asr cuda-base --fixture-gpu-layers 20 --calibrated-admission --session-deadline $deadline
~~~

## Highest-value next work

1. Evaluate reference traversal together with ordinary direct retrieval, missing facts and terminal attribution. The first isolated reference instruction found nine linked answers and lost 30 previously correct ordinary answers. The owner study directory preserves both source projections and the sealed decision. A descendant must also beat the original graph parent.
2. Treat the now-public transfer cases as regression fixtures. Design a separate closed evaluation before training or editing against the evidence.
3. Decide whether a staged build warrants a bounded live canary. Measure responsiveness on the normal deployed float16 speech recognizer, use the same synthetic turns with and without research, and retain the independent recovery path.
4. Add one new independently measurable skill, such as deterministic verification of tool results, after the retrieval protocol demonstrates reliable transfer. Keep arbitrary code execution, paid research and automatic production releases outside this staged implementation.

[Compute measurements](GENESIS_COMPUTE.md) · [Research bridge and commands](GENESIS_RESEARCH_BRIDGE.md) · [Matched retrieval study](GENESIS_EVOLUTION_COMMISSIONING.md)

