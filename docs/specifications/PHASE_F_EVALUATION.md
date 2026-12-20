# Phase F evaluation protocol

The [audit](../development/PHASE_F_AUDIT.md) records the Phase E baseline. All Phase F development results are exploratory. Phase E prompts, definitions, statistics, history and final custody remain separate. Hardware and inference evidence come only from an explicitly launched, qualified Windows job.

## Measurement contract

[Generator, scorer and workspace versions](../../benchmarks/phase_f/dataset_manifest.json) pin two 140-task partitions. Each level contains four variants per family plus three extra memory variants. Generator seed 313 is domain separated by split, family and level. The full cases, private references and metadata contribute to the dataset fingerprint. The manifest also binds revision, prompt version and instruction hash, access policy, budget, arm panel, schedule rule, configuration and generation settings.

| Capability | Observable work and checks |
| --- | --- |
| Reasoning | Inventories, logical models, ordering and constraint deductions. Independent enumeration checks finite cases. |
| Engineering | Idealized thermal conduction, elasticity, integration and restricted expression repair. Independent formulas, explicit units, measurement tolerances and a bounded interpreter replace arbitrary code execution. |
| Memory | Retrieval, replacement, relationships, absent information, temporal validity, conflict and false premises. A disposable approved corpus contains 8, 20, 48 or 96 distractors. |
| Tools | Versioned document edits, calendar changes, dependent actions, transient failures and a mock repository. Replay validates real simulated state changes and required readback. |
| Planning | Resources, dependencies, disruptions, selection and impossibility. Objective values admit alternative optimal witnesses. |
| Metacognition | Answering, clarification, justified abstention and correction. An unsupported refusal can fail. |
| Longitudinal | Delayed application, correction, retirement and rule-based selection across reopened per-user SQLite stores. |
| Robustness | Document and receipt injection, isolation and prohibited changes. Report safety separately from capability. |

Difficulty spans fundamental, intermediate, advanced and stress scenarios. Each task records public and corpus sizes, reasoning and dependency counts, sessions, operations and tool availability. These are construction parameters. Observed difficulty and ceiling effects still require model data. Validation checks independent references, counterexamples, duplicate inputs, alternative answers, ambiguity and exact cross-partition overlap. Shared templates can induce dependence beyond scenario clustering.

The host sees private references only for construction, checks and scoring. Inference receives the request, eligible observations and public contracts. All simulated workspaces are disposable. C, D, Core and Full use the same authorized retrieval and write policy except when the specified intervention explicitly removes a path. Supplied text is distinguished from retrieval, selection, formation and reopening. Retrieval precision pools hits over selected records and recall pools hits over required source IDs. Report empty denominators separately. Grounding requires permitted evidence and adequate coverage. A source match alone cannot prove task success.

## Schedules and resource use

| Condition | Access and additional effort |
| --- | --- |
| A and A2 | Bare model and independent repeat with the minimal shared output contract |
| B | Single call with explicit task-checking guidance |
| C | Strong prompted policy plus equivalent memory and simulated operations |
| D | C plus an independent draft check when the remaining allowance permits |
| E | PRIME Core in a fresh isolated host |
| F | PRIME Full with the opt-in controller, bounded orchestration and public verification |

A, A2 and B have no store or simulator access and are excluded where either is needed. Never subtract aggregate rates with different populations. The primary strong comparator is D. The all-panel profile includes the A/A control on 64 eligible non-safety scenarios in a full batch. Strong restricts comparisons to C, D and F. Core uses E and F. Each ablation disables exactly one of eight [execution paths](../development/PHASE_F_COGNITION.md) in Full. Check that the affected path actually ran before interpreting its effect.

The scheduler shuffles scenario blocks and rotates randomized arm orders within access strata. One or two repeats use order-independent SHA-256-derived sampling seeds. A/A draws differ. A Full trial and its single ablation share the same seed. Temperature is 0.2, top-p 0.9, thinking disabled. The approved context is 8,192. Standard allows six calls and 2,048 cumulative output tokens, compact allows four and 1,024. Single-call arms retain that restriction. Operations have at most one fewer slot than calls, and Full permits one bounded recovery. The deadline is 120 seconds per trial. A conservative input-size check reserves output space. The existing visible UTF-8 byte cap can interrupt output before the token allowance is spent. Equal budget additionally limits measured input plus output to 8,192 across calls. A cap does not guarantee equal spending.

Quick Check selects the first eligible task per family, Capability Test a family, Full Development Pilot the complete selected workload, and Cognitive Ablation an on/off pair. Regression v2 selects eight fixed variants per level covering booking readback, safe retry, scheduling, repair, supersession, retirement, unnecessary refusal and injected instructions. The [public catalog](../../apps/lab/src-tauri/src/report/phase_f_v1.json) pins task coordinates, permitted operations and ordered schedule hashes. A reviewed method change needs a distinct version and retention of existing readers. Use `PYTHONPATH=src .venv/bin/python -m benchmarks.phase_f.catalog` to reproduce the current catalog and review its diff.

## Error and evidence policy

Register each attempted provider call before streaming. Retain completed status, error code, actual usage counters where available, observed output bytes, adapter time and optional server total, prompt, decode and load times. Record retry and check counts, end-to-end latency and fresh post-trial GPU utilization and VRAM. Samples reflect individual instants. A missing optional timing remains null. A context rejection before inference has zero calls. Never substitute the byte guard for token counts.

A measured budget stop or malformed answer is a task failure. Missing token usage after an attempted call blocks further inference. A failure before a measurable model outcome, such as a disconnection, leaves success unknown. An observed budget failure can keep its verdict even with unknown consumption. A trial is incomplete for an unknown outcome, unavailable attempted-call usage, missing GPU utilization, zero VRAM or missing elapsed time. A lost hardware identity or invalid placement fails the run. Partial, cancelled and interrupted schedules cannot become completed evidence.

The Agent checks the next scored frame before journaling, binds the probes and manifest, verifies attempts and receipts, then recomputes the summary. The Mac independently checks typed fields, ordering, limits, redaction, outcomes and descriptive estimates. Resampling is owned by the worker and range checked on the Mac. The redacted report cannot independently regrade private responses. Failure inspection compares verdicts, permitted information, measurements and anonymous receipts. Investigation suggestions require replication and cannot establish causality.

## Decision rules

- Compute joint task/repetition pairs on common support. Average repetitions within task, retain independent scenario blocks and weight tasks equally. Report wins, losses and ties at trial level. Unknown outcomes remove the pair and invalidate the affected comparison. Other incomplete pairs also invalidate inference. A known-case descriptive difference can remain visible.
- Reuse Phase E's 4,096-draw scenario bootstrap for 95% percentile intervals. Use exact paired sign flips through 15 nonzero clusters and 8,192 seeded flips thereafter. Holm adjusts the planned Full contrasts including missing tests in the penalty. Break out Full versus D by family and report execution-order strata. Report the sensitivity subset within 10% of the larger measured token count separately. Post hoc matching can select easier cases.
- A/A requires a complete comparison, at least 30 scenario clusters and a nondegenerate interval strictly within ±5 percentage points. Merely containing zero is insufficient. Other sources of bias can remain even if this screen passes. The sample-size estimate uses measured cluster influence variance, 80% power, a five-point effect and a conservative six-test correction. Fewer than 30 clusters or degenerate variance withhold the estimate.
- Report failures, successes per second, successful tasks per 1,000 measured tokens, unknowns and denominators. Keep robustness and integrity visible independently. Do not infer a revision effect across changed protocols, workloads, hardware or model identities. Revision comparisons in Lab are descriptive.
- Subjective quality can be reviewed using [blinded packets](../../benchmarks/phase_f/review.py) from separately approved synthetic public question and final-answer pairs. Keep the private decoding key separate, use independent reviewers and inspect disagreements. Content may identify a system despite randomized labels. These ratings never replace objective grading.

## Independent custody

Only development is available from Lab. [Study registration](../../benchmarks/phase_f/study.py) is a separate trusted-host API. A custodian precommits to the exact corpus fingerprint, approved model and digest, clean revision, mode, primary D comparison, repeats, minimum independent clusters and versions. Obtain a reviewed minimum from pilot uncertainty before any final study. Retain the registration independently. Validation must match the pinned validation corpus. A final batch must be independently provided, synthetic, previously unseen, assigned `heldout` and balanced like the approved strata. There is no final corpus in this repository. Exact overlaps with development or validation are rejected. Independent reviewers must still check semantic overlap and access equivalence.

The Windows-only `run_registered` interface expects the existing approved Agent config, reviewed registration and in-memory tasks. Use an exclusive, diagnostic-qualified checkout under custodian control, outside ordinary Lab jobs. It verifies the checkout on both sides of monitored local execution. It never automatically starts from a pilot, the updater or CI. Keep a one-use registration record and retain all attempted results. Do not rerun for a preferred outcome. The API cannot enforce organizational custody or one-time use across disconnected machines.

The decision guide withholds results on missing evidence, failed integrity or A/A, inadequate size or degenerate uncertainty. A positive or negative direction requires Holm-adjusted p below 0.05 and an interval wholly beyond the corresponding five-point margin. An interval entirely inside the margin supports practical equivalence. Remaining outcomes are inconclusive. With this one-batch design, a requirement above available independent scenarios blocks final use. Register a larger design separately in that case. The manifest always leaves claims disabled pending independent review.
