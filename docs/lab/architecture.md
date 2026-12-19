# VIOLETT Lab architecture

## Desktop and agent

The standalone macOS Tauri 2 app packages a React and TypeScript interface. The Rust
host owns the private SQLite archive, native file dialogs, Keychain and HTTPS client.
Offline import, inspection and comparisons work without a workstation.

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
  with injected HTTP, GPU and memory readers on Python 3.11 and httpx. The desktop
  runs without Python. The [Windows test launcher](../../scripts/windows_tests.py)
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

For Phase D, extend the envelope with a methodology record and a source record.
The **Intelligence Landscape** design groups measurements by explicit model version,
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
Neither the new adapters nor an external leaderboard ship in Phase B.

## Windows update authority

A benchmark worker can stop, fail or outlive a Mac connection. An update
must replace that worker's parent and survive a failed replacement. The
[Agent Supervisor](../../services/lab-supervisor/supervise.py) therefore
runs as a separate foreground process under the same dedicated Windows
standard account. It owns the existing single-instance lock and the
exclusive loopback listener. The agent retains the scheduler and paired
HTTP API. A [Windows socket share](https://docs.python.org/3.11/library/socket.html#socket.socket.share)
gives each child a copy without releasing the port between versions.
Anonymous pipes carry bounded status and approval records. The child joins
a [kill-on-close job](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects)
before loading approved code. The existing benchmark Job Object remains
nested. Neither the webview nor the Mac transports packages.

1. [Release discovery](../../services/lab-supervisor/releases.py) uses fixed
   HTTPS origins, a bounded response and at most one GitHub asset redirect.
   It requires an immutable tag in the stable Windows channel and a locally
   pinned [Ed25519 signature](https://cryptography.io/en/latest/hazmat/primitives/asymmetric/ed25519/).
   The signed manifest binds the complete bundle by size and SHA-256.
2. [Approval](../../services/lab-agent/lab_agent/management.py) reserves the
   idle scheduler. [Staging](../../services/lab-supervisor/slots.py) checks the
   same offer again and builds a fresh detached checkout. It rejects
   unexpected refs, unsafe names, links, submodules, changed files, additional
   importable files and incompatible dependency pins. The controller, Python
   environments, benchmark journal and model directory are outside all slots.
3. The [activation database](../../services/lab-supervisor/state.py) records
   the highest verified version and manifest identity. It commits the trial
   and attempted version before stopping the old child. The prior good slot
   stays authoritative until the new child passes the paired health gate.
   A single transaction promotes the candidate. Timeout, process loss or a
   restart with a pending trial restores the good slot while retaining the
   attempted version floor. A failed version needs a higher signed successor.
4. The [runbook](windows-agent-updates.md) covers standard-user installation,
   retained artifacts, operation and recovery. Service management, changing
   runtime dependencies, database migrations and self-updating the supervisor
   are outside the remote interface.

## Coordinated updates

Lab 0.5.0 uses one native approval for a [Windows-first operation](../../apps/lab/src-tauri/src/updates.rs).
The renderer can present a single-use Mac ticket and the Windows manifest ID.
Native code independently reconstructs the plan from signed metadata, Keychain,
the approved Tailscale peer and authenticated health. The package and manifest
are verified before changing either installation. The Mac never transports
the Windows bundle. Normal background health cannot promote a trial that a
coordinated plan rejected.

1. A process-level write lock excludes IPC operations that access the archive
   or agent. A per-account file lock covers update attempts, pairing changes,
   job admission and receipt dismissal across app copies. Windows checks the
   current run again under its scheduler lock. A lost approval response starts
   observation of the existing attempt. It cannot authorize another POST.
2. The [plan](../../apps/lab/src-tauri/src/agent/plan.rs) checks the expected
   boot challenge, version, SHA, model, run, v1 suites and pairing on reconnect.
   A Supervisor rollback or an unknown outcome stops the sequence. Once the
   Windows trial succeeds the old Mac must still be able to talk to it.
3. The private channel rebuilds the native app offline from authenticated
   source and signed static assets. The [archive policy](../../apps/lab/src-tauri/src/private.rs)
   freezes the dependency graph, build hook, Tauri configuration, permissions
   and pin except for the app version. The [builder](../../apps/lab/src-tauri/src/local_build.rs)
   uses fresh build directories, a restricted environment and a prepared
   native Rust toolchain. Only its fresh app receives an ad hoc signature.
   The Developer ID path retains its universal bundle and same-team checks.
4. The Mac rechecks the release and Windows health, then obtains the
   [short restart reservation](protocol.md#supervisor-extension-1). For a
   local build it atomically exchanges the installed and candidate bundles,
   keeps the previous one and asks Launch Services to open the result.
   The new process must report the target version and random handoff ID
   after reading its archive. A definitive launch failure reverses the swap.
   The connection receipt requires a separate successful authenticated
   handshake from the expected device. No receipt supplies install authority.

The [operating guide](private-updates.md) covers ambiguous launches, offline
maintenance and setup. This is an ordered sequence with two independent
commit points. The last healthy Windows version stays active after Mac failure.
