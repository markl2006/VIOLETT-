# Phase F cognition, memory and GENESIS interfaces

These changes implement bounded software mechanisms and experimental switches. Fixture
results demonstrate contract behavior and integration correctness. They do not demonstrate
an intelligence improvement, model quality, GPU performance, or RTX 5080 validation.
Phase E datasets, scorers and reports remain separate historical evidence.

## Production selection and compatibility

`PrimeBrain` still uses the existing `CognitiveController` by default. A trusted host can
select `production_controller(phase_f=True, features=CognitiveFeatures(...))` from
`violett.prime.phase_f`, or construct `PhaseFCognitivePolicy` explicitly. Revert by selecting
the default controller. No data migration, provider escalation, account grant, or live model
invocation is performed by selecting a policy. A persisted task refuses to resume if the
policy, feature switches, strategy hint or public verification contract changes.

The existing executive still authenticates the account, scopes the project, checks memory
revision, obtains provider admission, enforces generation limits, authorizes tools, and
verifies tool results. The policy verifier now dispatches through the selected controller.
Its default implementation is unchanged. The new context hook ranks only after original
records are classified. It preserves sources, sensitivity and correction/revocation checks.
Disabling retrieval still checks revisions. Supplied history is a separate input.

An optional trusted `strategy` hint avoids routing on an evaluation wrapper. When no hint
is supplied, an executor JSON envelope is routed from its `request` field, excluding
untrusted background records and protocol vocabulary. User-selected instant/thoughtful/deep
modes remain authoritative. No embedded record can issue a grant or expand a host budget.

## Execution and objective verification

`execution.run_cognitive` (also exported as `execute`) accepts the request, an asynchronous
`generate(prompt)` callback, an authorized `operate(name, args)` callback, tool schemas,
public constraints, feature switches and `ExecutionLimits`. It returns final text, strategy,
exercised modules, call/tool/repair/check counts, failure code and a bounded metadata trace.
The trace contains no prompt, answer key, unrestricted reasoning or raw tool arguments.
The evaluation driver separately measures provider tokens and failed-attempt telemetry.
Executor character counts are resource guards. They do not substitute for token measurements.

The shared wire protocol accepts exactly one JSON operation `{"op":name,"args":{...}}` or
one final `{"decision":...,"value":...,"evidence":[...]}`. Duplicate keys, non-finite JSON,
invalid schemas and unknown operations fail closed. The host supplies schemas and
reauthorizes every operation. `verification.py` provides a bounded JSON-schema subset,
receipt checks and public schedule/selection/dependency validators. Unsupported schema
keywords are rejected. These checks validate declared feasibility and structure. The
independent evaluation scorer measures optimality and task correctness separately.

Receipt success requires `executed=True` and explicit success. A model claim never creates
a receipt. Unknown outcomes stop. Exact operation replay is blocked except for an explicit
host-confirmed `executed=False, retryable=True` failure within the retry ceiling. Schemas
may wrap `{"parameters": schema, "read_only": True}`. A repeated read is allowed only after
an independently successful receipt with `mutated=True` advances the state epoch. This
permits read/change/readback without permitting duplicate writes.

Strategy selection is deterministic. Direct social requests use one call. Contextual
requests pack whole records. Analytical and planning requests can activate objective
contracts. Failed planning checks may receive a bounded solver witness constructed only
from public constraints. Schedule search explores ready-job orderings. Selection search
explores bounded subsets. The result distinguishes complete from partial search. A partial
search never establishes impossibility or optimality. Deliberative uncertainty may receive
one additional advisory review when no objective check exists. That review is not proof.

Limits bound model calls, tool operations, total output characters, context characters,
wall time and repairs. Production routing additionally retains the existing token, cost,
round, step and retry budgets. Simple requests skip extra inference. No flag can enable a
paid cloud provider or bypass an existing authorization/evidence check.

Each switch below has an independent execution test.

| Switch | Execution path disabled when false |
| --- | --- |
| `memory` | Retrieved store context and production memory retrieval. Supplied history remains available |
| `context` | Additional transparent relevance ranking and context prioritization |
| `adaptive` | Adaptive strategy/resource allocation. A fixed contextual profile is used |
| `metacognition` | New no-progress controller and uncertainty-triggered advisory review |
| `planning` | New plan scaffold, feasibility checks and bounded public-constraint solver feedback |
| `verification` | New optional objective final contracts. Existing safety/evidence checks remain active |
| `recovery` | New correction attempts after independently observed errors |
| `tools` | Tool orchestration enhancements such as argument-error recovery. Equivalent baseline tool access remains available |

## Reviewed memory lifecycle

`MemoryLifecycle` builds on `KnowledgeMemory`. It does not introduce another store.
KnowledgeMemory retains its owner-bound SQLite databases, project boundaries, pending
proposals, approval, temporal validity, active-claim resolution, lexical/concept/optional
host-vector search, reviewed relationships and secure deletion. Additive `review` and
non-destructive `retire` methods support management without changing retrieval defaults.

Candidates preserve a source, scope, memory type, inference status, claim key, importance
and optional validity interval. Explicit `Remember:` extraction produces a candidate only.
It does not write. Duplicate and same-key conflict assessment occurs before staging.
Staging, approval, retirement and deletion each require trusted authorization through the
facade. Inferences cannot be promoted to confirmed facts or supersede confirmed records.
Correction approval closes the predecessor's interval, so retirement or deletion of a
replacement never resurrects obsolete information. Retirement retains provenance. Deletion
requires its own explicit control and retains the existing retired-ID protection.

The optional deterministic autonomous selection policy selects only authorized durable
project/preference/instruction candidates with importance at least two. It rejects ephemeral,
unapproved and inferred candidates. This is an inspectable selection baseline, not learned
or model-driven autonomous memory formation. Every persisted candidate is still scoped
and reviewed under the supplied host policy.

`PrioritizedMemory` delegates authorization and revision checks to the existing adapter.
`context_priority.rank_notes` exposes correction, conflict, exact identity, lexical overlap,
project and confirmation factors. Similarity never establishes truth. Original source
attribution and sensitivity remain attached to every result.

`benchmarks.phase_f.sessions.retrieve_sessions` creates disposable synthetic accounts,
uses the same production SQLite memory, recreates the store between independent sessions,
and retrieves in a final session without reinserting prior prompts. It reads only public
session/document instructions and constraints. All comparable arms share the write policy.
The helper supports explicit temporal intervals, corrections, retirement, source-grounded
conflict contributors, and a separately labeled authorized selection variant. It returns
source/text pairs plus formation/retrieval/reopen counts. Account and project peers stay
separate. Store construction and simulated authorized lifecycle actions are fixture
operations. The results must not be described as LLM memory extraction performance.

## GENESIS proposals and development governance

`research.ImprovementProposal` records an observed failure, evidence references, a clearly
labeled hypothesis, proposed modification, expected effect, affected components, risk,
required regressions, evaluation plan and acceptance criteria. `ImprovementRegistry` stores
proposals and receipts under the account's existing provisioned root, with project checks.
Descriptions and evidence references are host-reviewed, redacted inputs. The registry does
not harvest private transcripts or personal memories.

A `DevelopmentExperiment` requires an isolated development workspace label, versioned
protocol/dataset, rollback plan, negative controls and a bounded `ResearchBudget`. Held-out
and unisolated plans are refused. Evaluation requires separate explicit host review and a
trusted callback. Its `ResearchSession.call` admits only explicitly local providers and
charges attempted calls, output characters and deadlines. The callback is trusted host code.
This interface does not execute generated programs or grant filesystem access.

Each research model call shares PRIME's `InferenceSlots`. An occupied foreground slot
defers research. A new foreground request cancels an active research model stream. The
interruption is persisted and cancellation propagates. Failed checks or negative controls
reject the evidence. Even a passing receipt has `deploy_authorized=False`. There is no
source-edit, deployment, merge, model-download, external-account or unrestricted autonomous
loop API. Creating actual disposable branches/environments and evaluating code changes
remains a separately reviewed future integration.

## Validation and limits

Focused unittest fixtures cover strict/adversarial output, schema boundaries, schedule and
resource feasibility, bounded solver/repair, equivalent tool access, exact replay safety,
readback after mutation, ablations, opt-in production dispatch, revision and sensitivity
compatibility, actual persistent sessions, temporal correction/retirement, account/project
isolation, proposal scope, local research budgets and foreground preemption. Windows Agent
fixtures exercise negotiated Phase F access, revision binding, strict timeline/report
validation, durable journal reopening, cancellation and restricted artifacts.

Run the focused software checks from the repository root:

```sh
PYTHONPATH=src:tests .venv/bin/python -m unittest \
  test_phase_f_cognition test_phase_f_memory test_phase_f_research \
  test_lab_agent_phase_f test_cognition test_memory test_knowledge test_metacognition
```

These tests use deterministic callbacks, temporary storage and mocked HTTP/hardware
observations. No real model or personal data is accessed. New ranking weights, routing
rules and solver budgets are development baselines requiring controlled comparisons and
ablations. Additional inference can reduce accuracy or increase latency. Scientific success
requires compatible untouched evaluation evidence, not these software fixtures.
