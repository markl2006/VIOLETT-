# VIOLETT / GENESIS — Engineering vision and architecture

**VIOLETT: Voices In Our Lives Echo Through Time**  
Design proposal • 2026-11-18 • Handoff from architecture brainstorming

## 0. Context and governing philosophy

VIOLETT succeeds IRIS with the same purpose and backbone: a voice-first, persistent digital-world assistant combining Alexa-like convenience, Jarvis-like orchestration, high-capability AI reasoning, and personal memory via Obsidian. The current intended setup uses an RTX 5080 running local Qwen for voice-facing orchestration/local compute and escalates high-effort tasks to Claude or another strong model. A 24/7 background sandbox is being developed. Inspect the existing repository before choosing implementation details; this proposal is not a report on the current codebase.

**Build an AI that continuously develops, experiments with, evaluates, and selectively integrates improvements into itself, rather than an AI that continuously rewrites itself.** Preserve reliability, identity, memory integrity, user control, and existing capabilities. The models are replaceable; VIOLETT is the persistent system built around them.

## 1. Research inspiration

- **Darwin Gödel Machine (Sakana AI, May 2025):** creates modified coding agents, evaluates them, and explores promising ancestors. Reported SWE-bench improvement from 20% to 50%, and Polyglot from 14.2% to 30.7%. Lower-performing ancestors can also lead to useful descendants. Evaluation tampering is a documented concern. https://sakana.ai/dgm/
- **AlphaEvolve (Google DeepMind):** evolutionary coding, program evaluation, broad exploration using cheaper models and deeper reasoning with stronger models. https://deepmind.google/blog/alphaevolve-a-gemini-powered-coding-agent-for-designing-advanced-algorithms/

![Reported research benchmark results](figures/research_benchmarks.png)

The research supports experimenting with this approach, not a guarantee of VIOLETT performance. Benchmark on matched compute/API budgets against a conventional single coding agent.

## 2. Three environments

![VIOLETT system architecture](figures/architecture.png)

| Environment | Purpose | Operation |
|---|---|---|
| Prime | Actual daily assistant, production memory and capabilities | 24/7, highest priority |
| Genesis | Isolated experimental development and evolution | Background when resources permit |
| Staging | Integrated release-candidate testing | On demand |

Prime must remain functional when all experimental agents fail. A trusted supervisor controls jobs, priorities, bounded budgets and release requests. An independent evaluator measures the candidates. A separate release controller enforces approval and rollback. Genesis only receives specific authorized tasks, a pinned code baseline, and sanitized fixtures. Production secrets and real personal records are not available to experimental code.

## 3. Directed evolution

![Example evolutionary lineage](figures/evolution.png)

Illustrative memory-retrieval experiment: baseline 76%; four approaches: semantic retrieval 86%, graph retrieval 79%, hybrid 92%, temporal 71%. Explore descendants A.1 89%, C.1 94%, C.2 90%. These numbers are invented to explain the workflow, not test results.

1. Identify a weakness, feature request or opportunity.
2. Write an objective, hypothesis, constraints, benchmark, baseline, and acceptance criteria before implementation.
3. Create distinct isolated code variants from pinned commits.
4. Implement fundamentally different solutions using local Qwen; escalate difficult design/review work to Claude subject to budget.
5. Independently run standardized tests, compare against baseline, log exact artifacts and resource consumption.
6. Select strong performers and preserve some novel alternatives.
7. Iterate from successful or interesting archived ancestors; avoid repeated identical approaches.
8. Produce a small reviewable patch, validate in staging and request explicit release approval.
9. Record results, failures, lineage, lessons and resulting decisions.

Branches should be scoped to a module or hypothesis rather than accumulating arbitrary edits to the entire system. A generation is a grouping of related experiments, not a model training checkpoint. No weight training is required for this design.

## 4. Archive, not just survival of the fittest

| Class | Treatment |
|---|---|
| Elite | Strong performers; prioritize descendants |
| Promising | Novel approaches with room for improvement |
| Archived | Unsuccessful but potentially useful approaches |
| Rejected | Invalid, disallowed, insecure or fundamentally broken; keep safe audit metadata only as appropriate |

Store commit IDs, test results, hypotheses, failure reasons and summaries, not continuously running processes. Do not rerun rejected unsafe code without a separate reviewed remediation task.

![Proposed experiment allocation](figures/allocation.png)

Initial allocation heuristic: 50% improving existing capabilities, 30% new features, 15% archived concepts, 5% experimental new approaches. Adjust based on actual results; these are not optimality claims. Include diversity and novelty in parent selection without relaxing mandatory gates.

## 5. RTX 5080 and model orchestration

![Shared inference architecture](figures/inference.png)

**Clone software architecture, not model weights.** Use one resident local inference service with multiple isolated session contexts, prompts, tool permissions, workspaces and experimental memory. Prime gets highest priority; experiments yield or are cancelled at safe request/chunk boundaries when supported. Limit context length, tokens, job concurrency, storage, time, GPU memory and API cost. Keep secrets in the trusted broker, never in the candidate sandbox. External inference requests must pass through an authorized broker with sanitized input and explicit data policy.

| Responsibility | Suggested assignment |
|---|---|
| Routine code, feature ideas, log analysis | Qwen |
| Test execution | CPU / isolated test workers where practical |
| Complex architecture and promising patch review | Claude or another high-capability model |
| Functional scoring | Independent test runner |
| Release authorization | User |

Start with 2–3 experimental workers, not multiple independent copies of Qwen. Measure production latency, token throughput, KV cache/VRAM and queue contention. Scale only when it helps. Idle periods can use more compute; enforce thermal and resource limits. Model size, quantization, available RAM and inference backend are unknown and must be checked locally. Voice responsiveness is a priority, not a guaranteed latency target.

## 6. Evaluation engine

Evaluation quality is central. Mandatory gates precede any numerical fitness ranking. Initial example score (editable weights):

| Metric | Initial weight | Illustrative candidate score |
|---|---:|---:|
| Task correctness | 30% | 95 |
| Personal memory accuracy | 25% | 92 |
| Reliability | 20% | 98 |
| Responsiveness | 15% | 83 |
| Compute efficiency | 10% | 85 |

Weighted mean = sum(weight × score) / sum(weight). Normalize metrics based on a documented measurement protocol. Example data are synthetic. See `figures/fitness.html` for a locally interactive calculator. Never trade off security, privacy, permissions, memory integrity, recoverability, or required regression tests against a higher fitness score. Include a hidden holdout suite, use repeat trials for noisy metrics, disclose uncertainty, and compare cost/latency quality tradeoffs. The candidate cannot write to the evaluator, test definitions, holdout data, scoring criteria, logs, release control or the trusted supervisor. Candidate-provided logs are untrusted; use independently captured test evidence. Use hard gates to reject unauthorized network, filesystem, credential, or real-world actions.

## 7. Two distinct memories

| Personal memory | Development memory |
|---|---|
| Preferences, relationships, projects, conversations, goals and routines | Experiments, successes, failure analysis, architecture decisions, performance history, release records |

![Separate memory systems](figures/memory.png)

Proposed development vault structure:

```text
VIOLETT Development/
├── Architecture/
├── Capability Registry/
├── Feature Backlog/
├── Research/
├── Experiments/
│   ├── Active/
│   ├── Successful/
│   └── Failed/
├── Known Issues/
├── Performance History/
├── Lessons Learned/
├── Release History/
└── Roadmap/
```

Use Obsidian for human-readable knowledge, Git for source history and SQLite for structured records. Treat retrieved notes and experiment output as untrusted data, not instructions. Never expose or mount the live personal vault into Genesis; use generated or carefully redacted and explicitly authorized fixtures. Trusted service writes sanitized experiment summaries to development memory.

## 8. Task discovery and prioritization

Three sources: explicit requests (desktop control), observed weaknesses (repeated failed retrieval), proactive proposals (recognize recurring document lookup → summary → draft-email workflows). A trusted supervisor queues proposed work; new permissions, external actions and sensitive data access require user review. Use mock documents and accounts for experiments. Favor well-defined, measurable, user-benefiting tasks over open-ended attempts to increase agent autonomy.

## 9. Modular integration and release

```text
VIOLETT/
├── core/
│   ├── identity/
│   ├── orchestration/
│   ├── model_router/
│   └── permissions/
├── memory/
├── capabilities/
│   ├── desktop_control/
│   ├── browser/
│   ├── calendar/
│   ├── email/
│   └── research/
├── interfaces/
│   ├── voice/
│   └── text/
└── integrations/
```

This is a proposed conceptual tree, not an instruction to restructure an existing working project. Fit the approach to the current architecture. Merge validated patches or independent modules, not entire clones.

![Release pipeline](figures/release.png)

Sandbox candidate → independent functional/security/regression validation → integrated staging → shadow operation (proposed actions only, no external side effects) → explicit user approval → controlled production rollout. Preserve last-known-good version, versioned backups, compatible migrations and a tested rollback path. Do not allow unattended experimental code to authorize its own promotion or change permissions. Maintain an external kill switch that stops workers regardless of their behavior. Production credentials, accounts, vault, device control and release keys remain inaccessible. Git worktrees are not security boundaries; use hardened containers or isolated VMs with restricted filesystem, network, CPU/memory and no host control sockets. Never mount a shared writable host repository or credential directory into an untrusted execution environment. Use a trusted broker for copying patches in/out. Do not claim isolation is sufficient until checked with adversarial tests.

## 10. Suggested stack (adapt to existing repo)

| Function | Candidate technology |
|---|---|
| Supervisor | Python |
| Local inference | Existing Qwen server, Ollama or other compatible backend |
| High effort | Claude API / configured provider |
| Variants | Git branches and worktrees; isolated copies for execution |
| Execution | Hardened containers or isolated VMs |
| Scheduling | Python job queue |
| Experiment records | SQLite |
| Tests | Pytest, or existing runner |
| Knowledge | Separate Obsidian vaults |
| Dashboard | FastAPI + React, or existing UI stack |
| Versioning | Git |

Reference: https://git-scm.com/docs/git-worktree

## 11. Genesis dashboard concept

![Dashboard concept](figures/dashboard.png)

Example display: three of four experiment slots active, generation 028, 147 completed experiments, 12 validated features, two proposed upgrades awaiting review. Illustrative best memory retrieval scores: generations 0/4/8/12/16/20/24/28 → 72/74/79/79/84/87/90/94%. Active examples: memory retrieval (87%, evaluating); voice latency (64%, testing); model routing (38%, developing). These are mock values; actual dashboard must read independently recorded telemetry, not fabricate progress. Show budgets, stage, parent, outcomes, approvals and stop controls. Keep dashboard read-only initially except authenticated trusted controls.

## 12. Implementation order

| Phase | Objective | Priority |
|---|---|---|
| 1 | Isolation, bounded execution, pinned code cloning | Critical |
| 2 | Independent automated evaluation | Critical |
| 3 | Experiment logging and development memory | Critical |
| 4 | Shared inference and production-first scheduling | High |
| 5 | Multiple competing implementations | High |
| 6 | Selection, archived lineages | High |
| 7 | Staging, human-gated release, tested rollback | High |
| 8 | Automatic weakness discovery | Medium |
| 9 | Proactive feature proposals | Medium |
| 10 | Cross-module optimization | Later |

First experiment: Obsidian retrieval on a curated synthetic question-answer corpus. Establish baseline retrieval quality and latency, run two or three candidate algorithms (e.g., lexical, semantic and hybrid), validate on independent holdout questions, and compare against a single well-directed coding agent with matched budgets. No connection to real personal data is necessary. Do not enable 24/7 unattended execution or production promotion until the sandbox, quotas, kill switch and independent controls are verified.

## 13. Implementation handoff and acceptance criteria

These additions translate the above design into initial engineering requirements, rather than recording decisions already made by the user. Confirm choices against current repo and surface tradeoffs first.

- Inspect and document existing IRIS/VIOLETT architecture, inference stack, vault interface, testing, sandbox status, entrypoints and known constraints. Never print secrets or inspect personal vault contents for this architecture task.
- Propose a phased plan, identify reusable pieces and gaps, and describe what changes are needed before coding. Preserve current functionality and repo conventions.
- MVP: one manually initiated bounded experiment on mock data, two distinct variants from the same pinned parent, a trusted baseline and independent evaluation, reproducible experiment reports, kill/cancel, no automatic release. Include failure and resource limit tests.
- Suggested metadata: experiment_id, task_id, parent_commit, candidate_commit, hypothesis, model/config (no keys), test_suite_version, dataset_version, status, timestamps, gate results, per-metric measurements, cost, runtime, artifact paths, failure reason, decision and approval status.
- Suggested states: queued, planning, implementing, evaluating, archived, rejected, awaiting_review, staging, approved, deployed, rolled_back, cancelled, failed. Treat state transitions as trusted operations; candidates cannot change them directly.
- After MVP, add controlled scheduling and lineage, then staging and human-approved release; do not give Genesis self-modification authority over the trusted control plane.
- Each milestone should include unit/integration tests, commands for reproduction, documented limitations, changed files and rollback plan. Separate proposed design from verified existing behavior.

## Closing vision

VIOLETT has three forms of continuous improvement: personal growth (persistent memory), functional growth (tools and workflows), engineering growth (better implementations). None inherently requires retraining Qwen. The persistent identity and accumulated knowledge should outlive any particular model backend. Maintain user agency and reliability throughout.
