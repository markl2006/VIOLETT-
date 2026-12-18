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

- [ ] Development opens disconnected. An explicit read uses the macOS Rust host
  and the fixed public GitHub API for `markl2006/VIOLETT-`. Show open pull requests,
  branches, full head SHAs, file changes and CI states with coverage limits.
- [ ] Bound time, response sizes, identifiers and output fields. Deny redirects,
  arbitrary URLs, mutations and renderer network access. Never interpret PR
  content or expose response bodies in errors. Distinguish unavailable checks
  from successful checks and identify illustrative data.
- [ ] Public GitHub metadata carries no authentication or local checkout proof.
  No approved GitHub credential store is configured for Lab. Do not borrow Git,
  CLI, connector or agent credentials. A future authenticated reader requires
  separate approval and repository-scoped read grants in the native layer.
  Even authenticated metadata would still need local verification.

### C3. Compare archived qualifications

- [ ] Select two archived sources independently of the active dashboard. Use
  hash-checked native loads, keep raw originals and archived artifacts unchanged,
  and display archive identity, agent-recorded Git revision and user labels
  separately. Imported reports have no authenticated revision.
- [ ] Align by arm, repeat and task. Check completeness, suite and scoring
  generation, prompt hash, task schedule and order, seed, repeats, model identity,
  context, platform, runtime and hardware. Explain mismatches and data gaps.
  Permit side-by-side inspection across releases without implying comparability.
- [ ] Expose per-metric denominators and missing values. Separate runtime outcomes,
  applicable scores, evaluation misses, review material, tool appropriateness
  and recall. Compare latency, usage, context and sampled resources only where
  supported by observations. No aggregate intelligence score or inferred GPU time.

### C4. Inspect evidence

- [ ] Show signed candidate-minus-baseline changes, metric definitions, sample
  sizes, median and supported tail latency. Make small-sample uncertainty visible.
  Report improvements, regressions, unchanged and inconclusive outcomes with
  reasons. An increase in tool volume alone is never an improvement.
- [ ] Inspect both sides of a task from original released observations. Use
  plain text, preserve held-out restrictions and never regenerate missing prompts,
  responses or private review evidence. Separate fixtures from live results.

### C2. Prepare a candidate plan

- [ ] Bind a read-only selection to an exact revision and a versioned, reproducible
  qualification proposal. Human review gates creation of the plan. No approval
  in Lab grants execution rights. Never pass a path, command or ref to the agent.
- [ ] Before any future execution, require independent code and dependency
  review, human authorization of the immutable plan, a threat model, OS-level
  containment with denied egress, disposable isolated storage, pinned environment
  and inputs, resource limits, secret separation and independent result validation.
  A worktree only separates editing. No checkout, installation, merge or deployment.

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
