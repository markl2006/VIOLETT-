# Cognitive Engine V1

## Decision record and pre-implementation audit

**Baseline** · The merged conversation engine at `4ea55c0` passed 102 offline tests and 27 scripted outcomes on macOS with CPython 3.11.13. On a fresh run, 21/27 proposed tool steps were correct, including deliberately invalid stress proposals. The 49 model rounds and 24 tool rounds used an estimated 150,541 input and 1,802 output units. Median first visible response was 6.076 ms. Total latency was 6.080 ms median and 14.799 ms at p95. Python CPU time was 126.965 ms and peak RSS was 28.42 MiB. These timings exclude real inference.

| Area | Merged behavior | Integration point |
| --- | --- | --- |
| Execution | Working authentication, private job stores, structured tools, grants, approvals and durable receipts | Keep PrimeBrain as sole coordinator. Preserve ActionGateway and existing recovery checks. |
| Reasoning | Partial. Static routes, per-job budgets and some claim checks | Select a host-owned profile at admission. Persist constraints, objective checks and bounded retries with Job. |
| Memory | Partial. Lexical Markdown, recent turns, corrections and private work history | Extend Memory.retrieve through a reviewed local index. Compile bounded records and invalidate stale context. |
| Transfer | Missing typed concept links. Repeated successes yield a suggestion only | Use source-linked associations and a separately reviewed, tested procedure library. Hints never authorize calls. |
| Evaluation | Scripted benchmark, no controlled ablations or inference comparison | Isolate experiments in synthetic hosts, record measurements and give foreground inference priority. |
| GENESIS | Contract and test queue only | Keep research out of production execution and require human review for promotion. |

**Decision** · Extend the current modular application. A separate agent service would duplicate persistence and authorization. Prompt-only mode switches would leave the model in control of retry cost and acceptance. Use typed host decisions, enforce limits in the current generation loop, and keep the original interfaces usable without an index or procedure library. Additional private state increases invalidation and recovery obligations.

The December 15 Cognitive Intelligence Technical Spec distinguishes required capabilities from an experimental roadmap. Prioritize adaptive control, context, verified outcomes and reproducible measurement. Keep the research boundary explicit and leave the archives untouched.

## Use the engine

Run the following from the checkout root with Python 3.11+ and uv. The first installation may download locked dependencies. These exercises run without inference services or weights.

```sh
PYTHONPATH=src uv run --frozen --python 3.11 python -m violett.prime.demo --mode deep
PYTHONPATH=src uv run --frozen --python 3.11 python -m unittest discover -s tests
PYTHONPATH=src uv run --frozen --python 3.11 python -m benchmarks
PYTHONPATH=src uv run --frozen --python 3.11 python -m benchmarks.cognitive --seed 263 --repeats 3
```

The first command retrieves two rates, verifies a 25% increase and shows the profile and number of rejected answers. The last command builds fresh two-account hosts, exercises all eight configurations, and requires the full configuration to pass its synthetic checks. See [the Windows guide](windows-ollama.md) for the separate opt-in local-model comparison.

### Integration in a trusted host

The existing host supplies credentials, the two disjoint private roots, the provider and the account grants. The example uses the same safe read-only tools as the demo. Limit grants to each account's actual authorization. Use this construction only with provisioned, protected directories.

```python
from violett.prime.brain import BrainDependencies, PrimeBrain
from violett.prime.builtins import project_gateway
from violett.prime.knowledge import KnowledgeMemory
from violett.prime.memory import VaultMemory
from violett.prime.priority import InferenceSlots
from violett.prime.procedures import ProcedureLibrary
from violett.prime.routing import ModelRouter
from violett.prime.types import BrainRequest, Budget
from violett.prime.work import SQLiteWorkStore

store = SQLiteWorkStore(roots)
knowledge = KnowledgeMemory(roots, vault=VaultMemory(roots))
procedures = ProcedureLibrary(roots, store)
slots = InferenceSlots()
brain = PrimeBrain(
    BrainDependencies(
        sessions,
        store,
        knowledge,
        ModelRouter([provider]),
        project_gateway(tuple(roots), knowledge, store),
        procedures=procedures,
        inference=slots,
        budget=Budget(seconds=90),
    )
)
request = BrainRequest("Which is cheaper, 4 at 12 or 7 at 8?", project="sourcing", mode="auto")
response = await brain.handle(credential, request)
state = brain.inspect(credential, response.task_id).cognition
telemetry = brain.self_model(credential)
```

The same example works on [Windows](windows-compatibility.md) and POSIX. Use `KnowledgeMemory(roots)` alone for a database-only host. Keep review and deletion actions in the authenticated host. The libraries accept a trusted `UserContext`, so allowing an untrusted client to construct one would break the ownership boundary. The demo session issuer, filesystem protections and unencrypted SQLite stores are development fixtures. Real personal data still needs production device authentication, account isolation at the OS layer, retention and encryption controls.

## Reasoning, working memory and verification

The [current flow and checks](correctness.md) include constrained context packing. Only an actual hint supplied by the procedure library gets first priority and usage credit when retained. Corrections and conflicts preserve retrieval order within their group. An arbitrary note labelled `procedure` has no special standing.

[The controller](../src/violett/prime/cognition.py) selects a profile at admission. The host persists the decision, constraints, dependencies, verified stages, uncertainties, repair count and selected procedure alongside the existing request, job, observations and budget. It stores no private reasoning text. Set `BrainRequest.mode` or the demo's `--mode` to override automatic selection.

| Profile | Host behavior |
| --- | --- |
| Instant | Short social turns omit memory, history and tool schemas. Conversational output is capped at 384 units. An explicit override does not relax any action or completion check. |
| Thoughtful | Normal default. Compile context and expose scoped tools. Keep existing independent checks and allow safe alternatives to failed reads. |
| Deep | Multi-check, uncertain or extended requests get a task plan, evidence dependencies and bounded answer repair. The model can use a verified result again without repeating the action. |

Selection uses transparent language cues and task size. Host-routed commands, skills and GENESIS contracts keep their existing checks. `controller=None` restores the earlier conversational route for evaluation. The original per-turn ceilings still apply. `Budget.max_retries` defaults to one and allows zero through three. Time, token and cost reservations carry across attempts. A stop follows the first acceptable answer. Only designated check failures are eligible for another candidate. A repeated identical tool call, uncertain side effect or forbidden operation cannot trigger automatic replay.

The calculation checker requires a matching multiply receipt for a recognized direct product. A two-option price comparison asks for each quantity times its unit price, verifies both receipts, independently compares totals and checks the selected option. The repair test first returns 45 for six times seven. PRIME rejects the answer, keeps the verified 42, and accepts a corrected candidate. Generic planning stages provide guidance. These narrow executable checks cannot determine the truth of arbitrary prose, prove causation or solve arbitrary planning problems.

[Working context](../src/violett/prime/context.py) preserves complete exchanges and exact corrections, drops duplicates and uses bounded excerpts with provenance. Excerpts can omit relevant details. Read an exact note ID when the full text matters. Classification uses original labels before compression. Conflicting keyed records request clarification. A changed knowledge revision invalidates pending context and older conversation echoes. A revoked procedure invalidates its pending use. Deletion from the knowledge store does not erase the pre-existing private job audit history.

[The self-model](../src/violett/prime/telemetry.py) reports per-account task IDs and states, granted tools and scopes, configured local models, observed providers, reported usage, verified steps and failures. Configuration alone cannot establish that a server is running or that the GPU is available. [Inference priority](../src/violett/prime/priority.py) is cooperative. Share one `InferenceSlots` instance on one event loop between the foreground host and an isolated research host configured with `research=True`. A waiting foreground generation cancels an active research generation and a busy device rejects new research. This mechanism does not control another process, cancel already billed remote work or arbitrate Windows GPU drivers.

## Reviewed knowledge and learning

- [Knowledge storage and graph](knowledge.md) cover versioned claims, validity intervals, approval, conflict handling, retraction, optional Obsidian reads, local lexical and cosine scoring, typed edges and tentative transfer. By default the encoder uses sparse concept and character features. Hosts may supply local word vectors. No embeddings service or neural weights are required.
- [Procedural learning](procedures.md) uses three or more distinct verified arithmetic traces to propose a method. The host compares fresh tasks with and without that method in separate test stores. Activation requires a strict improvement, all assisted trials passing and explicit owner approval. The procedure is a scoped, expiring hint. It cannot authorize execution. Failure tracking and rollback are separate from the older declarative skill registry.
- A reviewed goal note supplies persistent context. It cannot start a task. Successful jobs can produce a proposed episode through explicit consolidation. Ordinary turns remain in the existing private work ledger. No engine component autonomously edits an Obsidian note or trains model weights.

The optional stores create `db/knowledge.sqlite3` and `db/procedures.sqlite3` under each account. The [account migration and recovery guide](state-recovery.md) describes schema metadata and coordinated snapshots across these libraries, the work board and Obsidian. The job codec reads legacy snapshots with no cognitive state. New JSON includes optional cognitive state version 1 and extra budget, mode and revision fields. Back up the board before deployment. For rollback, drain or reconcile active work and restore a compatible board snapshot with the previous binary. An older binary should not read new-format snapshots.

## Measured results

The [machine-readable summary](../benchmarks/results-cognitive.json) records the experiment ID, code revision, dataset and source digests, per-track passes and timings. The run used seed 263, CPython 3.11.13 on macOS arm64, and three repeats of 12 fixed and 12 held-out probes per arm. The same deterministic model policy ran across arms. The held-out variants change phrasing, accounts or operands and are separate from procedure fitting and validation. They were designed alongside the fixtures. Repeats sample timing variation and do not add independent evidence of generalization.

| Configuration | Passed per 24 | Held-out per 12 | Required sources found | Input units per 24 | Median turn |
| --- | ---: | ---: | ---: | ---: | ---: |
| Bare simulation | 6 | 3 | 0% | 4,102 | 0.028 ms |
| Earlier PRIME configuration | 14 | 7 | 60% | 82,232 | 3.740 ms |
| PRIME with knowledge and graph | 18 | 9 | 100% | 83,009 | 4.478 ms |
| PRIME with adaptive controller | 18 | 9 | 60% | 84,770 | 4.167 ms |
| Fixed Thoughtful with procedures | 16 | 8 | 60% | 90,807 | 5.032 ms |
| All components | 24 | 12 | 100% | 91,878 | 5.249 ms |
| All except vectors | 22 | 11 | 80% | 91,557 | 5.232 ms |
| All except graph | 22 | 11 | 80% | 91,422 | 4.707 ms |

The earlier PRIME configuration runs the same host with the controller disabled, lexical Markdown and no learned procedures. The actual unmodified merge was measured separately in the audit. The bare lane has no personal context, history or tools, so it cannot satisfy receipt or provenance requirements. The simulation deliberately needs a method cue for unfamiliar product wording and misreports one estimate until corrected. The profile saves input on the short greeting probe, from 2,256 to 876 units. Across all tasks, more verified work raised input by 11.7% and model rounds from 34 to 38. Source precision on the ten provenance probes was 83.3% with all components. Extra context is a cost to investigate.

On the original 27-case suite the candidate preserved 27 expected outcomes, 49 generations, 24 tool rounds, 21/27 correct proposals and 1,802 estimated output units. Estimated input increased from 150,541 to 154,143. Median total time was 6.522 ms and p95 was 14.893 ms in the candidate run. These single-run timings include Python and local storage only. No live Qwen, IRIS, VIOLETT 1.0, VRAM or human conversational-quality results were gathered.

## GENESIS experiments and remaining work

The [offline registry](../benchmarks/experiments.py) stores immutable, hashed experiment records in a dedicated local directory. Supply `--registry /path/to/dedicated-directory` to `python -m benchmarks.cognitive`. Use `read(directory, run_id)` for integrity checks and `paired(directory, first, second)` to load comparable seeds and datasets. Keep records outside production data roots. This harness has no promotion path or autonomous worker.

Next, compare the sparse encoder with reviewed local embeddings on unseen synonyms and distractors. Compare full-note reads with excerpt selection under matched 8K and 16K windows. Measure zero versus one repair at equal token and wall-time ceilings. Evaluate transfer on unfamiliar projects with a target-specific acceptance test. Validate the configured model, 9B and 27B using the [Windows protocol](windows-ollama.md), blinded human review and direct latency and memory readings before selecting a default.

Persistent goal scheduling, general causal or world modeling, autonomous research, production promotion, GPU service management, and changes to model weights remain outside this release. The [legacy comparison](legacy-brain.md) is based on source review. Superiority to IRIS, VIOLETT 1.0 or larger models remains an open empirical question.
