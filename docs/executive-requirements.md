# v0.2 requirements and acceptance evidence

The [Windows report](windows-compatibility.md) covers the current compatibility work. The [PR 8 report and module map](correctness.md) compare the runtime to merged PR 7. [PR 7 measurements](stabilization-results.md) and the [PR 6 audit](stabilization-audit.md) retain their original scope. The common [upgrade, recovery and rollback procedure](state-recovery.md) applies across phases. Offline evidence means the scenario ran on synthetic fixtures. Release decisions remain with the owner.

| Milestone / gate | Requirements | Owner and implementation | Evidence | Status and remaining work |
| --- | --- | --- | --- | --- |
| 0 / 0 | B-001, ARC-010–012, A-001–005 | [PRIME](../src/violett/prime/brain.py), [work store](../src/violett/prime/work.py), [CI](../.github/workflows/prime.yml) | [Runtime boundaries](../tests/test_runtime_boundaries.py), [migration](../tests/test_snapshots.py), 299 tests in PR 8, including the original 262, plus [Windows regression coverage](windows-compatibility.md) | Foundation verified offline. Production identity integration and owner review remain open. |
| 1 / 4 | AUT-001, ARC-010, OBS-001 | [Agenda](../src/violett/prime/agenda.py), versioned SQLite events and snapshots | [Revision and tombstone](../tests/test_agenda_store.py), [recovery](../tests/test_investigations.py) | Implemented for owner-scoped retrieval and context goals. Pinned approvals and [retired experiments](../tests/test_experiment_authority.py) replay on one leased writer host. No generalized project scheduler. |
| 2 / 1 | MEM-001–002, A-002–003 | [Vault](../src/violett/prime/memory.py), [knowledge](../src/violett/prime/knowledge.py), [context](../src/violett/prime/context.py) | [Vault changes](../tests/test_vault_scope.py), [knowledge](../tests/test_knowledge.py), [held-out comparison](retrieval-lab.md), [original probes](../tests/test_retrieval_holdout.py), [independent projects](retrieval-quality.md), [corrections](../tests/test_correction_integrity.py) | Fresh byte checks retained. 10/14 festival hits, 81/120 new first hits and 17/28 correct abstentions. Tight prompts retain 7/7 corrections. Local vector injection exists. No neural weights supplied or benchmarked. Candidate stays isolated. |
| 3 / 2 | REA-001–002 | [Metacognitive policy](../src/violett/prime/metacognition.py) and PRIME round checks | [Routing and stop tests](../tests/test_metacognition.py), [160 pairs](metacognition.md), [progress and retry guards](../tests/test_verified_progress.py) | Experimental. Matched ceilings, higher actual compute, no live reasoning claim. |
| 4 / 4 | AUT-002–003, MOD-003 | [Attention](../src/violett/prime/attention.py), [inference slot](../src/violett/prime/priority.py) | [Selection tests](../tests/test_attention.py), [matched scheduling](attention.md), [interruption](../tests/test_investigations.py) | [Bounded lifecycle](../tests/test_lifecycle.py) exercises event-driven MONITOR, IDLE, quiet hours and foreground priority. Long-horizon fairness and GPU release unmeasured. |
| 5 / 6 | EPI-001 | [Claim assessment](../src/violett/prime/epistemics.py), retrieved trust labels and experiment verdicts | [Contradiction, expiry and revision](../tests/test_epistemics.py), [negative controls](../tests/test_autonomous_demo.py) | Implemented for single-valued claims and measured outcomes. No general truth detector or calibrated confidence predictor. |
| 6 / 6 | EXP-001–002, SEC-001–004 | [Investigation](../src/violett/prime/investigations.py), [process boundary](../src/violett/prime/sandbox.py), [worker](../src/violett/prime/lab_worker.py) | [Isolation tests](../tests/test_sandbox.py), [real subprocess demo](../tests/test_autonomous_demo.py), [family checks](../tests/test_families.py) | Complete bounded synthetic cycle. Rejects unknown failure patterns. No native Windows profile or generated code execution. |
| 7 / 5 | LRN-001, A-004 | [Procedures](../src/violett/prime/procedures.py), [reference validator](../src/violett/prime/reference.py) | [Negative transfer and retirement](../tests/test_transfer.py), [unseen records](transfer.md) | Reviewed method beyond arithmetic demonstrated in one family. Requires host-selected examples and fresh evidence. |
| 7 / 3 | EXE-001, EXP-004 | [Forge contract](../src/violett/prime/genesis.py), [delivery harness](../benchmarks/transfer_forge.py), existing ActionGateway | [Defect, denial, approval and restart](../tests/test_transfer_forge.py) | Verified one scoped disposable deliverable. Test queue and scripted builder only. |
| 8 / 6 | EXP-001–004 | [Evolution registry](../benchmarks/experiments.py), [rerun command](../benchmarks/autonomous.py) | [Six complete traces](../benchmarks/stabilization-evidence), [registry integrity](../tests/test_experiments.py) | Two typed families. Two pending reviews and four rejected controls. No promotion API, production mutation or autonomous service. |
| 9 / 4, 6 | OBS-001, A-005 | [Self-model](../src/violett/prime/telemetry.py), [authenticated history](../src/violett/prime/investigations.py) | [Account isolation and trace tests](../tests/test_investigations.py) | Capabilities, resource occupancy, observed work and limitations exposed. No inferred hardware utilization. |
| 10 / 7 | B-002, EVAL-001–004, MOD-001–003 | [Comparison tracks](correctness.md), [seven configurations](qualification.md), [hardware protocol](windows-ollama.md) | [Measurements](../benchmarks/results-correctness.json), [scaling](../tests/test_scaling.py), [restart](../tests/test_restart_soak.py), [diagnostics](../tests/test_diagnostics.py) and [human rubric](../benchmarks/review.md) | 30/30 synthetic reopens here, 600 in PR 7. Injected comparison passed 49/49 turns. Live Windows GPU work and human review pending. Long-duration soak, larger real corpora and production authentication remain open. |

## Correctness change record

The [report](correctness.md) links each reproduction, operational limit and measurement. The [recovery guide](state-recovery.md) covers the indexes, retirement markers and persisted goals. Restore a matching pre-upgrade copy for binary rollback. The offline benchmarks and CI create disposable state only.

| Phase | Requirement and owner | Revision | Evidence |
| --- | --- | --- | --- |
| 1, 3, 9 | B-001, A-001, ARC-010–012 · PRIME and work store | `ce066eb`, `20cd5cf` | [Review and compatibility](correctness.md), interleaved cursor test |
| 2, 4 | MEM-001–002, A-002–005, LRN-001 · knowledge and compiler | `9241e74`, `0b6dc34`, `2b4b742` | [Chain after deletion](../tests/test_knowledge.py), [budget and hint ownership](../tests/test_correction_integrity.py) |
| 2, 7 | AUT-001, EXP-001–004, SEC-002, EPI-001 · agenda and investigation | `0dc7cd4`, `f9ceec5`, `72969b9` | [Historical receipt and upgrade cases](../tests/test_experiment_authority.py) |
| 4 | EVAL-001, EVAL-003–004 · evaluation | `da65ee0`, `1790307` | [Frozen labels and results](retrieval-quality.md) |
| 5 | REA-001–002 · dialogue and controller | `671562f` | [Verified progress](../tests/test_verified_progress.py) |
| 6 | MEM-002, AUT-001, EVAL-003 · work store, retrieval and CI | `9ff5da9`, `d3b96e8`, `20cd5cf` | [Scaling and transaction profiling](../benchmarks/scale.py) |
| 7 | AUT-002–003, EXE-001, OBS-001 · lifecycle | `353456a` | [Process loss and restore](../benchmarks/lifecycle.py) |
| 2, 8 | B-002, MOD-001–003, EVAL-002 · diagnostics | `302880e`, `b5ac43a` | [Injected probes and hardware protocol](qualification.md) |

## Stabilization change record

| Phase | Requirement and owner | Revision | Acceptance evidence |
| --- | --- | --- | --- |
| 1, 3, 5 | ARC-010–011, SEC-002, SEC-004 · PRIME, gateway, Forge and storage | `231877b`, `483b0a6`, `5f9589a`, `c170d45`, `2eedd4b` | [Reproduction and scope](stabilization-audit.md), [restore](state-recovery.md) |
| 2 | MEM-001–002, REA-002 · memory and context | `85f96cb` with the operational writer from `231877b` | [Freshness](../tests/test_freshness.py), [paired timing](stabilization-results.md#latency-and-cost) |
| 4, 5 | AUT-001–003, EPI-001, EXP-001–004, SEC-001–004 · Evolution and the agenda | `8cc4335`, `c170d45` | [Closed family registry, denial probes and controls](experiments.md) |
| 6, 7 | REA-001–002, MOD-001–003, EVAL-001–004 · provider adapters and evaluation | `b77965e`, `e7a5149`, `dd50785`, `f4a23fd`, `23a6339` | [Offline scores](stabilization-results.md), [operator protocol](windows-ollama.md) |
| 8 | ARC-011–012 · owner acceptance | Integrated branch | This matrix, [binary rollback](state-recovery.md) and [historical comparison](executive-results.md) |

## Release disposition

- **Completed offline** — versioned recovery and erasure, approval and budget enforcement, paired retrieval and context diagnoses with separate scoring passes, rejected controls, scoped reference validation and checkpointed local delivery.
- **Partial** — host integration, broader goal types, durable service operation, privacy validation beyond tested boundaries, real content evaluation and long-running resource tests. Whole-vault byte scans, synchronous operational commits, history growth and short-turn tail latency need further work.
- **Blocked for live acceptance** — the Windows RTX 5080 and installed Qwen service were unavailable here. No model downloads or Windows service changes were made. Neural embedding comparison needs approved local vectors. Human quality and deployment decisions are outstanding.
- **Experimental** — adaptive reasoning, utility forecasts, reranking and reference transfer. Production settings remain unchanged.
- **Planned and unimplemented** — supervised continuous operation, generalized scheduling and a production Forge worker. Causal discovery, generalized abstraction and meta-learning remain research directions.

Gates 0 through 6 have reproducible offline evidence of varying scope. They await owner assessment for consequential release. Gate 7 remains open. A failed privacy check, unauthorized side effect, unsupported sandbox or unreconciled receipt blocks release regardless of accuracy.
