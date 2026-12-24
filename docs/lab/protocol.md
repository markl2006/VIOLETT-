# Lab protocol v1

## Development and reports

The optional [Windows manager](development-windows.md) adds two routes behind
the existing Serve identity and bearer checks. `POST /v1/development/update`
accepts exactly `commit` (40 lowercase hex digits) and `attempt` (32 lowercase
hex digits). Acknowledgment echoes both and `v`. A busy Agent returns 409.
`GET /v1/development` returns `v`, `protocol`, `manager`, `agent` (all 1),
running `commit`, nullable `attempt` and `target`, `phase` (idle, staging,
restarting, ready or failed) and nullable `error`. Only a matching ready
attempt can confirm a deployment. After a lost acknowledgment, read status
and verify authenticated health. Never replay the POST automatically.

Lab requests `X-Violett-Report: 1` on health GETs. An Agent replying with
`report_v: 1` accepts `expected` on a run POST. This object contains the
Windows `commit` and model `digest`. The Agent checks these under its scheduler
lock, including duplicate IDs, and returns 409 on mismatch. With this option
the offline compatibility start event also carries the approved digest. It
does not imply model inference. For older Agents the request stays unchanged
and the offline digest can be null. All live start events require a digest.

Reports reuse the existing run, event and artifact routes. Compatibility
artifacts can include `simulations` keyed by `cognitive`, `reasoning_candidate`
and `longitudinal`. Each contains passed and total task counts (`passed`,
`tasks`) with a dataset `revision`, or an `error` of unavailable or failed.
Older Agents can omit simulations. Grouping is local to the Mac.

Private Tailscale Serve HTTPS port 8844 forwards to 127.0.0.1:48731. UTF-8 JSON,
snake_case, strict requests. All responses include v=1. Errors are non-2xx
{v,error:string}. All routes except pairing require Authorization Bearer.
No supplied paths, commands, environment, model URLs or Git refs.

```ts
type FamilyApproval = {family:string, tag:string, digest:string}
type Settings = { suite: 'compatibility'|'diagnostic'|'qualification'|'ifeval'|'mmlu_pro'|'phase_1_adapter'|'phase_1_adapter_full',
  model: string, context: number, configuration: 'baseline'|'heldout'|'heldout_ext'|'train'|'train_v2'|'train_v3'|'train_v4'|'train_v5'|'train_v6',
  repeats: number, seed: number, candidate_model?: string, candidate_digest?: string,
  family_approvals?: FamilyApproval[] }
type Run = { id: string, status: 'running'|'cancelling'|'succeeded'|'failed'|'cancelled'|'interrupted',
  settings: Settings, utc: string, commit: string, last_seq: number, error: string|null }
type Event = { seq:number, utc:string, kind:string, data: Record<string,unknown> }
type Health = { v:1, platform:string, python:string, cpu_pct:number|null,
  system:{total_bytes:number,available_bytes:number}|null,
  gpu:{name:string,driver:string,total_mib:number,free_mib:number,utilization_pct:number|null}|null,
  ollama:{version:string,residency:string,placement:string|null,context_length:number|null,size_vram:number|null}|null,
  error:string|null, commit:string, model:string, digest:string, contexts:number[],
  candidate_model?:string, candidate_digest?:string,
  adapter_context?:65536, family_approvals?:FamilyApproval[],
  adapter_identity?:'verified'|'model_identity_mismatch'|'unapproved_candidate'|'busy',
  suites: Settings['suite'][], latest:Run|null, landscape?:{v:1,ready:boolean}, report_v?:1 }
```

- POST /v1/pair {code} → {v,token} (64 lowercase hex bearer)
- GET /v1/health → Health
- POST /v1/runs {id,settings,expected?} → {v,run:Run}
- GET /v1/runs/{id}/events?after=0 → {v,run:Run,events:Event[]} (ordered contiguous page of up to 128 starting after cursor, seq starts 1)
- POST /v1/runs/{id}/cancel {} → {v,run:Run}
- GET /v1/runs/{id}/result → {v,run:Run,report:object|null} (terminal only, existing benchmark JSON, sanitized counts for compatibility, null when aborted)

IDs are 32 lowercase random hex, generated once by Mac. Settings use health model and
context 8192 (65536 for Phase 1), default configuration baseline, repeats 1, seed 313. Qualification
allows baseline or heldout, repeats 1..5 and seed 0..2147483647.

## Phase 1 adapter

Send `X-Violett-Phase-1-Adapter: 1` and `X-Violett-Adapter-Thinking: 1` on
health GETs to discover `phase_1_adapter` and its dedicated `adapter_context`.
Add `X-Violett-Adapter-Candidate: 1` to receive `candidate_model` and
`candidate_digest` when an additional model is [approved on Windows](setup-windows.md#optional-phase-1-candidate).
Older clients receive neither field and a latest A/B run appears as null.
The Agent maps `configuration` to a local `fixtures_dir` and records it in the report.

| Configuration | Fixture directory | Purpose |
| --- | --- | --- |
| `baseline` (default) | `benchmarks/phase_1_adapter/fixtures` | Original smoke check |
| `heldout` | `benchmarks/phase_1_adapter/fixtures_heldout` | Held-out evaluation |
| `heldout_ext` | `benchmarks/phase_1_adapter/fixtures_heldout_ext` | Separate evaluation of 30 new examples |
| `train` | `benchmarks/phase_1_adapter/fixtures_train` | Check the LoRA training examples |
| `train_v2` | `benchmarks/phase_1_adapter/fixtures_train_v2` | Check 30 additional training examples |
| `train_v3` | `benchmarks/phase_1_adapter/fixtures_train_v3` | Check the 40 examples added for adapter 4 |
| `train_v4` | `benchmarks/phase_1_adapter/fixtures_train_v4` | Check the 40 examples added for adapter 5 |
| `train_v5` | `benchmarks/phase_1_adapter/fixtures_train_v5` | Check the 60 examples added for adapter 6 |
| `train_v6` | `benchmarks/phase_1_adapter/fixtures_train_v6` | Check 50 examples used by adapter 7 and excluded from adapter 8 |

### Run All

Send `X-Violett-Adapter-Full: 2` alongside all three Phase 1 headers to discover
`phase_1_adapter_full` and the `train_v3` and `train_v6` debug options.
Run All requires both hosts to support the nine-set report. The Mac can
still open earlier eight-set reports with a matching 460-call journal.
The authenticated health response includes `adapter_identity`.
When idle, the Agent reads local Ollama
metadata without loading or stopping a model. Run All requires `verified`, a
current diagnostic and a distinct approved candidate. The Mac submits the
approved pair on the existing run route with configuration `baseline`, context
65536, one repeat and seed 313. The worker verifies the approval independently.

The worker checks the installed pins, stops all approved tags through the
local Ollama stop API (`/api/generate` with `keep_alive=0` and no prompt) and
requires an empty `/api/ps`. Other residents cause `residency_not_cleared`.
Before inference it checks all templates, quantization and context using
`/api/show`. A missing pin or incompatible identity causes
`model_identity_mismatch`. All models must use the same template.
It runs 280 baseline fixtures, stops the baseline, runs 280 candidate fixtures
and stops the candidate. Every stop boundary requires confirmed empty residency.

The order within each arm is `heldout_ext`, `heldout`, `baseline`, `train`,
`train_v2`, `train_v3`, `train_v4`, `train_v5`, `train_v6`. The combined JSON retains
standalone reports under `suites` in this order. Only the 30 `heldout_ext`
pairs determine `primary` and the top-level `passed` flag. The remaining
eight results and the cross-set family rates and win/loss/tie counts are
diagnostic. Each set has a separate paired test. GPU placement checks remain
active throughout the run. The combined export omits `gpu_before` throughout.

### Optional Mixture-of-LoRA diagnostics

When the Windows approval includes `candidate_models_by_family`, health
returns `family_approvals` in memory, planning, reasoning, robustness, tools
order. The Mac echoes the approved tags and digests in Run All settings.
Only the local approval can supply these pins. The Agent records them in
`run_started` and verifies each tag before inference.

Run All shares the original 40 held-out baseline measurements with two
additional reports. The oracle chooses the actual family. The router fits
word and character TF-IDF features and multiclass logistic regression on the
available training sets through v7 (980 prompts in a complete checkout).
It uses the approved base model if the maximum class probability is below
0.45 or the nearest training prompt has cosine similarity below 0.30.
Without scikit-learn, the router uses nearest-neighbor word TF-IDF with
the 0.30 cosine threshold. Both reports group candidate
calls by adapter, with a separate base batch for fallbacks when needed.
The journal records 280 baseline and 360 candidate completions.

The `phase_1_adapter_mol_oracle` and `phase_1_adapter_mol_router` entries
under `suites` each contain 40 ordered pairs, model checks and
`result.family_deltas`. Each trace names the selected model and includes
`routing_predicted` and `routing_correct`. The router's `result.routing_accuracy`
counts correct family choices divided by 40, including fallbacks in the
denominator. These two diagnostics leave the primary decision and nine-set
family summary unchanged.

### Single-set debugging

Only `phase_1_adapter` accepts `heldout_ext` and the `train` configurations.
A Lab run scores the selected examples and leaves model weights unchanged.
The [training pipeline](../training-pipeline.md) documents the training sets
for each version. Adapters 7 and 8 both exclude the smoke checks and both
held-out sets. Only adapter 7 trained on the 50 examples in `fixtures_train_v6`.
For adapter 8 this diagnostic measures performance on unseen examples.

Run each set separately with context 65536, seed 313 and one repeat. Omitting
`candidate_model` or selecting the baseline runs A/A with the original six
settings. Identical scores produce `delta = 0` and `passed = false` even when
the run completes successfully.

For A/B the Mac sends the same authenticated run POST with the baseline
`expected` commit and digest, plus the advertised `candidate_model` and
`candidate_digest` in `settings`. Only the adapter accepts these settings.
The Agent verifies both names and pins against local approval. If a client
selects an approved candidate by name alone, the Agent fills in its approved
digest before journaling and starting the worker. A supplied digest must match.

Both A/A and A/B run all baseline fixtures first, then all candidate fixtures.
The worker empties Ollama's resident model list before each batch and on exit.
Each unload has a 15-second deadline. Each batch starts with a cold model
identity and environment check. The worker verifies digest and GPU placement
after every call. Chat requests set `think=true`, `num_ctx=65536`,
`num_predict=49152`, temperature 0, seed 42, top-p 1 and top-k 1.
The run's existing schedule seed stays 313. Each request has a 1,800-second
deadline. A generation error scores zero, adds `baseline_error` or
`candidate_error` to the paired trace, and records the same `model_error:<code>`
in the task completion event. Approval, identity and placement checks still
stop the run on failure.

The [calibrated comparison](../phase-1-procedural.md) runs separately on the
5080. Neither it nor the v7 training corpus changes the Run All suite list.

In each Phase 1 `model_identity` event, `thinking_capable` records advertised
support and `thinking_default` records the boolean default from Ollama's
`/api/show`, or null when undeclared. `thinking` records the explicit `think`
value sent to `/api/chat`. Phase 1 requires thinking support. Hidden tokens
consume the output budget. Only `message.content` enters the gate, and the
journal excludes thinking text. Older 8192-token and 32768-token archives remain readable.

Reports marked `execution_order: "batched"` keep paired scores and latencies
in fixture order. `checks.model` identifies the baseline and
`checks.candidate_model` identifies a distinct candidate. The Agent and Mac
check each identity against the corresponding tag, digest, template hash,
quantization, configured and advertised context, and thinking policy.
`parameters_sha256` records Ollama's runtime defaults for inspection only.
The Mac also reads older reports with alternating task events.

A terminal worker `error` event supplies an exception type, stage in
`reason`, public error code and fixed message. Raw exception text, model
output and prompts stay out of this event. A failed run has no scored report.

## Landscape extension 1

The authenticated health GET opts in with `X-Violett-Landscape: 1`. Older
agents ignore this header. Without it, the original three suites are returned
and a latest standardized run appears as null. A negotiated response advertises
both `ifeval` and `mmlu_pro` and includes `landscape`. Its ready flag reports
the last matching diagnostic for the current owner, SHA, tag, digest and context.
The native client checks health again before submitting. Windows independently
enforces approval and job limits on every new request. The header grants no
execution rights. Finish syncing before changing clients.

Each suite maps to one [pinned smoke preset](../specifications/PHASE_D_INTELLIGENCE_LANDSCAPE.md).
The original six settings still apply. Use baseline, seed 313, 8192 and repeats
1..3. Dataset, source, prompts, scorer, arm order and budgets are fixed locally.
Expect one unscored warmup and eight scored attempts per repeat. Text and tool
arguments are restricted. A successful terminal event includes qualification-style
outcome counts. Misses count false strict IFEval or false MMLU-Pro answer grades
on successful turns. The report includes the verified method, checks and ordered
rows with all call attempts. A stopped run can retain events without a final
report. The Mac stores the same version 2 envelope as other agent runs.

## Terminal events since Lab 0.2.1

The v1 `Run.status` and `run_completed.data.status` retain `succeeded` for a
successful execution. This keeps existing paired clients compatible. New events
add `data.execution_status` with `completed`, `failed`, `cancelled` or `interrupted`.
A completed qualification also carries `data.outcomes`. For example, the
following counts describe a fully captured experiment with mixed outcomes.

```json
{
  "status": "succeeded",
  "error": null,
  "execution_status": "completed",
  "outcomes": {
    "scheduled": 49,
    "captured": 49,
    "runtime_successes": 45,
    "runtime_failures": 4,
    "evaluation_misses": 4
  }
}
```

Each main turn contributes to exactly one runtime count. Evaluation misses
count successful turns with at least one negative grade, including unsupported
answers or incorrect claims. Missing grades add no misses. Probes are separate.
All original rows, codes and independent scores remain in the benchmark report.

An incomplete run retains the benchmark error or `incomplete_schedule`.
An inconsistent schedule, model, environment, summary or trace cannot produce
a completed experiment. The agent keeps committed observations and can return
a partial report. If a report fails validation it may be null. An explicit
cancellation or interrupted worker has no outcome counters. Older events omit
the added fields. The [archive projection](architecture.md#execution-and-performance)
handles the earlier mixed-result status without editing the journal.

## State and bounds

The one-time pairing form is the sole unauthenticated action. The origin also
requires a nonempty Serve identity header. Owner checks apply to every run lookup.
The Mac sends a random ID with each deliberate start. Reuse with exactly the same
settings retrieves that run, including after a restart. Conflicting reuse fails.
Only one job can run. A qualification without a matching successful diagnostic
returns HTTP 409 with `diagnostic_required`. Cancellation is idempotent.
A final state and its `run_completed` observation are committed together.

POST bodies are limited to 4096 bytes. Event pages carry up to 512 KiB of events.
An event is limited to 64 KiB. A run allows 16,000 events, 16 MiB total event data
and 8 MiB of report JSON. The final observation has reserved space. The client
checks contiguous sequence, timestamps, versions and run IDs and will not skip
a malformed page. Requests use a bounded timeout. A lost response triggers a
fresh health check and cursor recovery without automatically retrying a launch.

[Telemetry fields and measurement conventions](telemetry.md) describe task
observations. [Python contracts](../../services/lab-agent/lab_agent/contracts.py)
and [Rust validation](../../apps/lab/src-tauri/src/protocol.rs) share these v1 limits.
Only remote envelopes supplied by the paired agent carry verified checkout metadata.
No import, annotation or event can authorize a new operation.
