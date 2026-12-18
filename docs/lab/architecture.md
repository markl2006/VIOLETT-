# VIOLETT Lab architecture

## Phase A plan

Build the offline qualification reader first. A Tauri 2 host on macOS owns a native JSON
picker and a private SQLite archive. The React and TypeScript frontend ships as local
Vite assets. It can request a pick, list reports, reopen a report by content ID and remove
an archived copy. There is no path-based read API, model client, test launcher or network
service. The connection indicator represents a disconnected workstation.

1. Validate the existing qualification shape in Rust. Index a versioned, allowlisted
   JSON artifact in the same database transaction as its metadata. Support incomplete
   runs, UTF-8 with a PowerShell BOM, and duplicate imports.
2. Render the dashboard, experiment comparison across configurations, chronological
   task inspector and history from the same selected report. Keep the synthetic example
   separate from imported reports.
3. Test with the offline provider, malformed input and restarts. Build and launch the
   macOS bundle and inspect a newly generated report through the native picker.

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
  real-time health or peak memory. Only recorded review text is available.
- [Offline fixtures](../../tests/test_diagnostics.py) exercise the real benchmark
  with injected HTTP, GPU and memory readers on Python 3.11 and httpx. The desktop
  runs without Python. The [Windows test launcher](../../scripts/windows_tests.py)
  produces a different summary format.
- PRIME's [storage](../../src/violett/prime/storage.py), [test sessions](../../src/violett/prime/access.py)
  and [telemetry](../../src/violett/prime/telemetry.py) belong to its account boundary.
  Lab does not open those stores or treat synthetic credentials as agent authentication.

## Later milestones

Review the Windows agent and event schema separately. Preserve benchmark output and
evaluation while adding versioned, ordered observations and cancellation. Require an
actual RTX 5080 diagnostic before accepting remote execution. Follow with immutable
GitHub revision selection, then matched experiments and review workflows. No benchmark
operation should deploy code or merge changes.
