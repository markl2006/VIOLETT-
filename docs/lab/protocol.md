# Lab protocol v1

Private Tailscale Serve HTTPS port 8844 forwards to 127.0.0.1:48731. UTF-8 JSON,
snake_case, strict requests. All responses include v=1. Errors are non-2xx
{v,error:string}. All routes except pairing require Authorization Bearer.
No supplied paths, commands, environment, model URLs or Git refs.

```ts
type Settings = { suite: 'compatibility'|'diagnostic'|'qualification'|'ifeval'|'mmlu_pro',
  model: string, context: number, configuration: 'baseline'|'heldout',
  repeats: number, seed: number }
type Run = { id: string, status: 'running'|'cancelling'|'succeeded'|'failed'|'cancelled'|'interrupted',
  settings: Settings, utc: string, commit: string, last_seq: number, error: string|null }
type Event = { seq:number, utc:string, kind:string, data: Record<string,unknown> }
type Health = { v:1, platform:string, python:string, cpu_pct:number|null,
  system:{total_bytes:number,available_bytes:number}|null,
  gpu:{name:string,driver:string,total_mib:number,free_mib:number,utilization_pct:number|null}|null,
  ollama:{version:string,residency:string,placement:string|null,context_length:number|null,size_vram:number|null}|null,
  error:string|null, commit:string, model:string, digest:string, contexts:number[],
  suites: Settings['suite'][], latest:Run|null, landscape?:{v:1,ready:boolean},
  supervisor?:Supervisor }
```

- POST /v1/pair {code} → {v,token} (64 lowercase hex bearer)
- GET /v1/health → Health
- POST /v1/runs {id,settings} → {v,run:Run}
- GET /v1/runs/{id}/events?after=0 → {v,run:Run,events:Event[]} (ordered contiguous page of up to 128 starting after cursor, seq starts 1)
- POST /v1/runs/{id}/cancel {} → {v,run:Run}
- GET /v1/runs/{id}/result → {v,run:Run,report:object|null} (terminal only, existing benchmark JSON, sanitized counts for compatibility, null when aborted)

IDs are 32 lowercase random hex, generated once by Mac. Settings use health model and
context 8192, default configuration baseline, repeats 1, seed 313. Qualification
allows baseline or heldout, repeats 1..5 and seed 0..2147483647.

## Supervisor extension 1

Lab 0.4.0 requests `X-Violett-Supervisor: 1` on the authenticated health GET.
Only managed agents return this field. Older agents ignore the request.
Absence keeps manual mode. Explicit null or an invalid extension fails validation.

```ts
type Offer = { id:string, signer:string, version:string, min_mac:string,
  protocol:1, commit:string, notes:string }
type Supervisor = { version:string, supervisor_version:string, protocol:1,
  challenge:string, reason:string|null, offer:Offer|null,
  phase:'idle'|'available'|'installing'|'verifying'|'rolled_back'|'error'|'disabled'|'incompatible' }
type Proof = { challenge:string, version:string, protocol:1, commit:string, mac:string }
```

All three POSTs require the existing Serve identity and application bearer.
The per-process challenge is 16 random bytes encoded as lowercase hex.
The native client keeps it outside the webview. Versions are stable X.Y.Z.
The commit is the running agent's 40-character SHA. The offer ID and
signer are the SHA-256 of the exact signed manifest and raw public key,
respectively. Notes are plain text limited to 2,048 UTF-8 bytes.

- `POST /v1/handshake` takes exactly Proof and returns the same fields
  plus `v:1`. Rust requires this echo on every supervised health poll,
  including after either app restarts. A managed agent admits no new
  experiment before the first compatible handshake.
- `POST /v1/updates/approve` takes Proof plus `id` and `latest` (the newest
  run ID or null). Rust checks the archive receipt and rechecks the exact
  device, offer, challenge and latest run after native confirmation. The
  scheduler validates approval and closes admission under the same lock
  as run creation. The response `{v:1,id}` only acknowledges admission.
  Do not replay a lost POST. Poll status and compare version and SHA.
- Agent 1.1.0 adds `POST /v1/updates/restart`. It accepts Proof plus
  `latest` and `target` (the newer approved Mac version). After confirming
  the same boot, authenticated Mac and idle worker under the scheduler lock,
  it returns `{v:1,challenge,target}`. The reservation refuses new runs and
  update approvals until the target Mac sends a valid handshake or the
  120-second monotonic lease expires. It reserves capacity only. It cannot
  install software, restart Windows or authorize a different agent.

During a trial, a handshake counts toward Windows activation. Lab 0.5.0
votes only on the expected new boot for the currently approved target.
Restarting Lab mid-trial loses that in-memory approval. Allow the Supervisor
to recover and reconnect before starting another operation.

No URL, tag, branch, path, command, model change or replacement credential
is accepted. A trial keeps the run gate closed until the
[supervisor confirms the restart](windows-agent-updates.md#subsequent-updates-from-the-mac).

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
