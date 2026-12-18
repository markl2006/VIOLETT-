# VIOLETT Lab Phase C

Phase C adds read-only development discovery, archived qualification comparisons
and a review-only plan for a future candidate. No candidate can run in this phase.
See [Lab architecture](../lab/architecture.md), [security](../lab/security.md)
and [the Phase C report](../development/PHASE_C_OVERNIGHT_REPORT.md).

## Integration boundary

The branch starts at B.1 `9ea10fa87f1d4bb2e4b4745be41336e76425f357`, ahead
of the merged Lab B work. The mixed-result fix is under stabilization. Its
[hardware acceptance](../lab/testing.md) remains separate. Preserve protocol v1,
private pairing, pinned checkout and digest checks, the closed settings vocabulary
and SQLite archive formats 1 (import) and 2 (paired run). Reconcile any subsequent
B.1 changes with the protocol, projections and completion logic before integration.
Do not infer execution status from scores, the presence of a report or a GitHub check.

## Implementation decisions and acceptance

### C1. Inspect development activity

- [x] Development opens disconnected. An explicit read uses the macOS Rust host
  and the fixed public GitHub API for `markl2006/VIOLETT-`. Show open pull requests,
  branches, full head SHAs, file changes and CI states with coverage limits.
- [x] Bound time, response sizes, identifiers and output fields. Deny redirects,
  arbitrary URLs, mutations and renderer network access. Never interpret PR
  content or expose response bodies in errors. Distinguish unavailable checks
  from successful checks and identify illustrative data.
- [x] Public GitHub metadata carries no authentication or local checkout proof.
  No approved GitHub credential store is configured for Lab. Do not borrow Git,
  CLI, connector or agent credentials. A future authenticated reader requires
  separate approval and repository-scoped read grants in the native layer.
  Even authenticated metadata would still need local verification.

### C3. Compare archived qualifications

- [x] Select two archived sources independently of the active dashboard. Use
  hash-checked native loads, keep raw originals and archived artifacts unchanged,
  and display archive identity, agent-recorded Git revision and user labels
  separately. Imported reports have no authenticated revision.
- [x] Align by arm, repeat and task. Check completeness, suite and scoring
  generation, prompt hash, task schedule and order, seed, repeats, model identity,
  context, platform, runtime and hardware. Explain mismatches and data gaps.
  Permit side-by-side inspection across releases without implying comparability.
- [x] Expose per-metric denominators and missing values. Separate runtime outcomes,
  applicable scores, evaluation misses, review material, tool appropriateness
  and recall. Compare latency, usage, context and sampled resources only where
  supported by observations. No aggregate intelligence score or inferred GPU time.

### C4. Inspect evidence

- [x] Show signed candidate-minus-baseline changes, metric definitions, sample
  sizes, median and supported tail latency. Make small-sample uncertainty visible.
  Report improvements, regressions, unchanged and inconclusive outcomes with
  reasons. An increase in tool volume alone is never an improvement.
- [x] Inspect both sides of a task from original released observations. Use
  plain text, preserve held-out restrictions and never regenerate missing prompts,
  responses or private review evidence. Separate fixtures from live results.

### C2. Prepare a candidate plan

- [x] Bind a read-only selection to an exact revision and a versioned, reproducible
  qualification proposal. Human review gates creation of the plan. No approval
  in Lab grants execution rights. Never pass a path, command or ref to the agent.
- [ ] Before any future execution, require independent code and dependency
  review, human authorization of the immutable plan, a threat model, OS-level
  containment with denied egress, disposable isolated storage, pinned environment
  and inputs, resource limits, secret separation and independent result validation.
  A worktree only separates editing. No checkout, installation, merge or deployment.

## Measurement and trust decisions

The native client pins a [GitHub REST version](https://docs.github.com/en/rest/about-the-rest-api/api-versions)
and uses the [commit comparison endpoint](https://docs.github.com/en/rest/commits/commits#compare-two-commits)
for PR changes. A branch selection shows changes in its head commit alone.
Apply a four-second connection limit, ten seconds per request and 4 MiB per
response. Only one request group runs at a time. Limit display to 25 open
PRs, 50 branches, 50 files and 50 results per CI source. Refresh replaces the
snapshot. A changed PR base or head requires reselection. There is no local
checkout verification or GitHub login. The agent's recorded engine commit
belongs to the archived execution alone.

The archive reader validates known schedule shapes, unique observations and
summary consistency. A comparison also checks prompt identity, final runtime
states, order, per-turn budgets, warmup, interruption, placement and runtime
controls before filtering by configuration. Legacy and V1.1 formats separate
known scoring generations. Neither includes an independent scorer hash. Missing
template or parameter fingerprints on both sides are disclosed gaps. A missing
fingerprint on just one side prevents paired conclusions.

Each metric displays all eligible data for each source. Paired change subtracts
the baseline statistic from the candidate statistic after restricting both to
the same measured coordinates. A missing round count invalidates that turn's
corresponding token total. Timing uses successful turns, midpoint median and
nearest-rank p95 with at least 20 observations. A percentage-point change
uses the metric's own denominator. The tool precision proxy counts successful,
scored proposal-bearing turns with correct tool selection. Actual unnecessary
dispatch share additionally requires matching completion and execution events.
GPU utilization is sampled after a turn. VRAM and RAM extrema use both snapshots.

One success replacing one runtime failure is a runtime improvement, with
answer quality unpaired. The reverse is a regression. For gradable successes,
invert unsupported and incorrect claim flags before comparing direction.
Conflicting directions, missing or unequal required checks, two failures and
ungraded conversation are inconclusive. Identical complete checks are unchanged.
Timings and costs never decide a task verdict. Display evidence without
regrading it. Restrict drill-down to the selected trial's released main events
and withhold held-out text.

The version 1 proposal records the fixed repository and candidate SHA, source
kind, archive hash where available, engine revision where recorded, V1.1 suite
and prompt set, arm list, seed, repeats, model settings and observed environment.
It references the source report for the precise schedule and budgets. Review
is scoped to the exact pair and resets when either choice changes. It is
ephemeral, has no execution authority and contains no free-form annotations.

## Validation and future scope

Exercise the Rust trust boundary, Python benchmark and agent contracts, React
flows and TypeScript comparison logic locally. Verify history reopen, mismatched
and incomplete evidence, inert text and mixed outcomes. Keep hardware and
packaged-app checks distinct from fixture tests. Record outcomes and remaining
gates in the handoff report.

Phase D may introduce reviewed versioned adapters for other model families,
source URLs and dates, context limits at each validation stage, latency
distributions and separate dated API rates or estimated local costs. GENESIS
may propose experiments only. This phase adds no provider calls or charges.
