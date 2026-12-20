# VIOLETT Lab architecture

## Module map

| Area | Responsibility |
| --- | --- |
| [Dashboard](../../apps/lab/src/DevelopmentActions.tsx) and [report queue](../../apps/lab/src/TestReport.tsx) | Display revisions, collect the owner's actions, order six test stages and reopen results. |
| [Navigation](../../apps/lab/src/Navigation.tsx) and [local search](../../apps/lab/src/Palette.tsx) | Present the two [interface modes](interface.md) over one connected session and open selected archive evidence. |
| [Workstation](../../apps/lab/src/Workstation.tsx) and [evaluation](../../apps/lab/src/LatestEvaluation.tsx) | Expire live health readings and summarize validated Windows qualifications separately. |
| [Rust coordinator](../../apps/lab/src-tauri/src/development.rs) and [journal](../../apps/lab/src-tauri/src/development/journal.rs) | Select main, request native approval, track one attempt across restarts and check both hosts. |
| [Mac helper](../../scripts/lab_mac_helper.py) and [Windows manager](../../services/lab-agent/manager.py) | Stage approved source, start local development processes and recover failed replacements. Each script is standalone so it can survive a checkout change. |
| [Agent](../../services/lab-agent/lab_agent/) and [worker](../../services/lab-agent/worker.py) | Authenticate requests, serialize Windows jobs, enforce model and diagnostic prerequisites and preserve events. |
| [Benchmarks](../../benchmarks/) and [PRIME](../../src/violett/prime/) | Define evaluation protocols and the cognitive engine. Development updates never deploy a production service. |
| [Archive](../../apps/lab/src-tauri/src/archive/) and [summary](../../apps/lab/src/ReportSummary.tsx) | Validate and index results on the Mac, keep annotations separate and compare eligible evidence. |
| [Tests](../../tests/) and [workflows](../../.github/workflows/) | Run offline fixtures, native contracts and platform checks. The desktop also has colocated TypeScript and Rust tests. |

## Development dashboard

**Update Everything** checks GitHub `main`, shows both installed revisions
and asks the owner to approve one full SHA in a native dialog. The
[Mac helper](development-macos.md) stages a local bundle first. After a
fresh head and idle check, the [Windows manager](development-windows.md)
verifies or builds the same revision and starts the Agent with its existing
journal. Lab confirms authenticated health and model identity before exiting.
The helper switches bundles, waits for the new PID and compiled revision,
and restores the previous bundle if startup fails. Lab checks Windows again
after relaunch before displaying success.

The [component contract](../../lab-development.json) pins the protocol, Lab,
Agent and both controllers at version 1. Only compatible source can be
staged. Controller maintenance runs separately, Windows first, from a fresh
reviewed checkout. Use [manager maintenance](development-windows.md#manager-maintenance)
and [helper maintenance](development-macos.md#helper-maintenance) for a
version transition or a pre-versioned PR #21 installation. Keep both
controllers idle until the compatible pair is installed.

**[Run Tests & Report](test-report.md)** uses the existing serial worker and
archive receipts. Each stage remains independently inspectable. A separate
local table groups archived runs without rewriting benchmark evidence.

## Deployment recovery

The hosts switch independently. Before staging, Lab records an attempt ID,
both previous revisions, the common target SHA and the model tag and digest
under `~/VIOLETT-Lab-Dev/deployment-<id>.json`. The `latest-attempt` file
selects the record to check on launch. The last phase identifies the step
that began, even when its response was lost. Windows records the same ID
with its own active checkout in `LabDevelopment\state.json`. Leave these
files in place. The PC and Mac keep separate local rollback copies.

| Dashboard finding | What to do |
| --- | --- |
| **UNVERIFIED** | Restore private connectivity and start the existing manager. Use **Recheck deployment** to read status again, without submitting a build. |
| **PARTIAL** | Only one host is at the target. Keep the healthy host running. If Mac startup failed, inspect the restored app or [recover the interrupted restart](development-macos.md#ordinary-update-recovery). If Windows failed, [restart its manager](development-windows.md#update-behavior-and-recovery). |
| **MISMATCH** | Compare the running commits and approved model in Tests with the recorded deployment. Verify the correct paired PC and development app. Do not change the model approval to silence a mismatch. |
| **FAILURE** | Read the reason. Resolve tool, disk, pairing or version issues. If maintenance was interrupted, complete the device's maintenance recovery before retrying. |
| **SUCCESS** | The running Mac SHA, Windows manager acknowledgment, Agent SHA and original approved model matched at verification. This does not qualify inference hardware. |

After resolving a failed or partial attempt, use **Update Everything** to
review the current main SHA and approve a new attempt. A host already at
the target is checked in place. If main moved, review the new SHA before
proceeding. Lab never automatically replays a lost update request or rolls
back a healthy Windows installation because the Mac is unavailable.

## Phase F development experiments

The [Phase F controls](../../apps/lab/src/phaseF/) send a finite preset to
the paired Agent. The [controller](../../services/lab-agent/lab_agent/phase_f.py)
validates the ordered trial journal and reconstructs the summary. The
[desktop reader](../../apps/lab/src-tauri/src/report/phase_f.rs) verifies
the frozen task metadata, order, measurements and descriptive estimates.
These pilots run separately from the six-stage report. See the
[protocol and update procedure](phase-f.md) and the
[PRIME and GENESIS boundaries](../development/PHASE_F_COGNITION.md).

## Desktop and agent

The standalone macOS Tauri 2 app packages a React and TypeScript interface. The Rust
host owns the private SQLite archive, native file dialogs, Keychain and HTTPS client.
Offline import, inspection and comparisons work without a workstation.

The [Mac bundle](setup-macos.md#build-from-source) and [Windows Agent](setup-windows.md)
run from local builds. The PC owner approves the checkout, model and digest
on the PC. The [benchmark worker supervisor](../../services/lab-agent/lab_agent/supervisor.py)
checks the revision and limits benchmark processes. It has no installation role.

[Intelligence Landscape](../specifications/PHASE_D_INTELLIGENCE_LANDSCAPE.md)
adds two negotiated smoke presets to the same client, scheduler and archive.
The desktop renders a public prompt catalog and reads measurements only from
validated agent envelopes. Examples require explicit selection. A separate
bounded SQLite revision log holds reviewed citations and tariffs. No IPC
operation can promote an external result to a paired measurement.

1. [Tests](../../apps/lab/src/Tests.tsx) discovers Windows peers via a fixed local
   Tailscale status call. [Rust](../../apps/lab/src-tauri/src/agent.rs) resolves the
   chosen peer again, authenticates the agent over private HTTPS and keeps the
   session secret outside the webview. [Pairing instructions](setup-macos.md)
   and [trust boundaries](security.md) describe the operator's responsibilities.
2. The [Windows agent](../../services/lab-agent/agent.py) validates a locally
   approved source tree, model digest and tag. A single-owner scheduler records
   idempotent requests, handles cancellation and owns the event journal. A separate
   sampler records system observations. The bounded worker calls the existing
   benchmark entry points with fixed local inputs. The Mac never runs inference.
3. [Protocol v1](protocol.md) separates live status, incremental events and
   immutable results. The desktop polls status every four seconds and follows the
   live event cursor roughly once a second. It drains a backlog immediately.
   Sequence numbers order events even if wall clocks shift. The agent keeps working
   if the Mac closes. Reopening recovers the owner's latest unsaved run, including
   one whose initial HTTP acknowledgement was lost. The client checks that the
   last experiment is archived before starting another. Interrupted agent runs
   stay interrupted. Recovery never starts inference.
4. [Lab observations](telemetry.md) run inside the synthetic diagnostic and
   qualification harnesses. The CLI stays independent of pairing. The live inspector
   groups observations by arm, trial and task. Historical imports have no synthetic
   timeline. The app reuses the original qualification reader for remote comparisons.
5. [History](../../apps/lab/src-tauri/src/archive/experiments.rs) stages validated
   events in SQLite. Replayed sequence numbers must have identical content. In
   one transaction it stores a version 2 artifact containing the v1 run, ordered
   event list and final report, indexes it, and removes staged events. Version 1
   imports retain their IDs. Annotations use a separate table and cannot rewrite
   evidence. The remote receipt retains only the run ID on local removal to prevent
   automatic reimport. Export writes the benchmark report or the available run
   envelope if the worker stopped before producing one.

## Execution and performance

The Windows [qualification validator](../../services/lab-agent/lab_agent/qualification.py)
checks the requested schedule, prompt hash, unique trials, warmup, RTX placement,
memory, interruption probes and recomputed summaries. The scheduler also matches
journaled main turns to the report in order, checks model and environment evidence
and commits the final event and report together. Failed, blocked or cancelled
individual turns remain observations. An operator cancellation stops the experiment.
The existing diagnostic prerequisite and compatibility exit checks are unchanged.

The Mac validates the report, event order and new counters before archiving.
History derives **Completed** from successful remote qualifications. For older
`failed` / `benchmark_failed` records it reopens and verifies the hashed artifact,
requires a complete mixed schedule, matching live and placement evidence,
successful interruption probes and matching task events. The original status
remains in Run details and the event log. Other failures stay failed. No history
rewrite, new schema or change to offline imports is required.

The experiment name, engine version and notes are local annotations. The agent
supplies the Git revision and approved model identity. Neither editing annotations
nor replaying a run can replace those values. The application reads the same
archive on restart, even when the agent is offline.

## Existing contracts

- [Qualification](../../benchmarks/qualification.py) emits one JSON object. Its
  [tasks](../../benchmarks/qualification_tasks.py) distinguish successful execution,
  applicable scores, unsupported claims and ungraded conversation. The summary counts
  scored rows for each metric and computes medians on successful turns only.
- The [native reader](../../apps/lab/src-tauri/src/report.rs) accepts the original
  49-turn baseline and the V1.1 baseline and [held-out](../../benchmarks/qualification_holdout.py)
  schedules. It cross-checks all reported aggregate counts and medians against
  observations. V1.1 adds per-task summaries, source grounding, failure categories,
  sampled resource extrema and [diagnostics](../../benchmarks/qualification_trace.py).
  The task inspector shows model and tool rounds separately. No historical events
  are synthesized. Generic grading guidance is tied to the known prompt-set hashes.
- Configuration comparisons stay within one report. The separate
  [revision comparison](../../benchmarks/qualification_compare.py) and
  [blinded review](../../benchmarks/qualification_review.py) tools remain independent.
  Lab is an owner-facing reader. It never opens private reviewer keys.
- [Local model measurements](../../benchmarks/local_models.py) separate byte bounds
  from per-round server tokens. [Diagnostics](../../benchmarks/diagnostics.py) supply
  model identity, placement and GPU samples. Task snapshots are observations, never
  peak process memory. Historical files expose only recorded review text.
- [Offline fixtures](../../tests/test_diagnostics.py) exercise the real benchmark
  with injected HTTP, GPU and memory readers on Python 3.11 and httpx. The manual
  desktop runs without Python. The managed app uses Command Line Tools Python
  for its helper. The [Windows test launcher](../../scripts/windows_tests.py)
  produces a different summary format.
- PRIME's [storage](../../src/violett/prime/storage.py), [test sessions](../../src/violett/prime/access.py)
  and [telemetry](../../src/violett/prime/telemetry.py) belong to its account boundary.
  Lab does not open those stores or treat synthetic credentials as agent authentication.

## Phase C

[Development](../../apps/lab/src/Development.tsx) requests a public repository
snapshot from the [Rust host](../../apps/lab/src-tauri/src/github.rs). An
on-demand detail request accepts only a head in that snapshot and, for a PR,
its number and exact base. The host checks the current PR before reading the
immutable diff. No network capability is added to the webview. A proposal
references the selected SHA and a reviewed set of benchmark inputs. No worker,
checkout or agent operation consumes it.

[Compare](../../apps/lab/src/Compare.tsx) loads two independent copies through
the existing archive reader. The [comparison](../../apps/lab/src/comparison.ts)
checks controls before filtering and joins turn coordinates in both directions.
It computes paired differences independently of the all-observation totals.
Task details reuse the inspector's evaluation view. No comparison writes an
annotation, changes a run status or replaces the dashboard selection. See the
[decision record and checklist](../specifications/PHASE_C_GITHUB_INTEGRATION.md).

## Future comparisons

Keep the run and observation envelope separate from each adapter's versioned
report. A new suite requires a reviewed agent entry point, a bounded settings
schema, a privacy projection, a result validator and its own inspector. Unknown
versions fail closed. A PR or uploaded file cannot register a new adapter.

Any future candidate runner needs a separate sandbox and approval design.
Running a test confers no authority to merge, deploy or install a model.

Phase D adds methodology and source records. The **Intelligence Landscape**
design groups measurements by explicit model version,
digest, engine revision, licensed dataset and split, prompt hash, scorer version,
task family, information access, permitted tools, inference budget, contamination
assessment and sampling conditions. A local reproduction must retain its run ID.
Published reference observations must carry a source URL and measurement date.
Show comparable conditions by default. Flag unmatched system and bare-model results
as *Not directly comparable* and absent values as *Not measured*.

Adapters for reasoning, mathematics, coding, instruction following, retrieval,
tool use and longitudinal cognition should preserve their native units and
eligible denominators. Historical and per-capability plots can then relate verified
outcomes to latency, tokens, measured device time and cost. Record advertised,
requested, loaded and qualified context separately. Store dated API input, output
and cache rates separately from local electricity, depreciation, utilization and
ownership assumptions. Derived estimates need units, inputs and uncertainty.
The current public presets cover smoke samples only.
