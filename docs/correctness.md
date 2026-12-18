# PRIME correctness and intelligence readiness

**Decision.** Ready for review and a separately authorized local Qwen qualification. Keep continuous operation, production delivery and promotion disabled. The largest demonstrated improvements are correction integrity, durable approval binding and less work on large project stores. Retrieval still supplies irrelevant evidence on 11 of 28 negative controls.

## Baseline and scope

The review used *VIOLETT 2.0 Official Architecture.md*, Current Cognitive Baseline v0.2. The [requirements matrix](executive-requirements.md) identifies owners, revisions and open gates. The contract is unchanged.

The first-parent history covers preservation in PRs 1–2, PRIME, conversation, cognition and investigation in 3–6, then [PR 7](https://github.com/markl2006/VIOLETT-/pull/7) at `ce066eb`. The initial checkout was clean. All three [post-merge jobs](https://github.com/markl2006/VIOLETT-/actions/runs/49867251305) were green. Before editing the runtime, an export of that revision passed all 262 tests, 27 smoke cases and 30 synthetic reopens locally. The IRIS and VIOLETT archives and previous experiment exports are unchanged.

[Measurements](../benchmarks/results-correctness.json) compare `ce066eb` with runtime `20cd5cf` on macOS arm64, CPython 3.11.13, SQLite 3.50.4. No external model, network inference, private user content or installed service participated. The [independent study](retrieval-quality.md) also records the exact earlier revision used for its three paired timing trials. A final run confirmed the same quality results.

## Verified defects, in priority order

Locations below refer to the **merged base**. Links point to the current implementations and reproductions.

| Priority and original location | Reproduction and effect | Correction and acceptance test |
| --- | --- | --- |
| High · [agenda.py](../src/violett/prime/agenda.py) 41–59, 124–158 and [investigations.py](../src/violett/prime/investigations.py) 166–184, 394–468 | Propose `pack_pairs`, reorder defaults to `unchanged`, reopen. The selected candidate changed. Removing a control raised `ValueError` while rebuilding another valid task. Replaying design or evaluation for a different selection could yield verified evidence. | Bind family, version, concrete candidate, goal fields and goal revision on the owner task stream. Check before dispatch, after awaits and through replay. Mismatches lose authority and derived beliefs. Preserve trace, cancellation and erasure. [Upgrade and stale receipt tests](../tests/test_experiment_authority.py) include seven mismatches. All six legacy PR 7 traces still project successfully. |
| High · [knowledge.py](../src/violett/prime/knowledge.py) 258–285 | At time 10 approve A, schedule B over A at 20, then approve C over B at 10. B ends before it starts. A and C can appear together. A second direct successor also branches the chain. | Validate the later of approval and requested start against the predecessor interval in one transaction. Refuse an already scheduled handoff. Inverted legacy intervals stop active reads pending owner review. [Boundary and conflict tests](../tests/test_correction_integrity.py). |
| High · [knowledge.py](../src/violett/prime/knowledge.py) approval and deletion | Schedule B and C, delete B while A is current, then try to attach D to A before C starts. Looking only for a surviving successor permits both C and D. | [Delete and reopen](../tests/test_knowledge.py) records a separate salted marker for the consumed handoff. Deleting a draft leaves the handoff available. Review earlier deletions during [upgrade](state-recovery.md). |
| High · [context.py](../src/violett/prime/context.py) 105–133, 199–220 | Retrieval ranks corrected freight before music. A constrained prompt retained the rehearsal, and even the wide prompt answered with the rehearsal first. A Markdown type could also obtain procedure priority or a duplicated source could credit an omitted hint. | Append within priority groups. Give only the retained library block method priority and credit. [Both adapters through final verification](../tests/test_correction_integrity.py) at 1,200 and 8,192 units, with a private distractor. |
| High for hardware sign-off · [diagnostics.py](../benchmarks/diagnostics.py) 61–71, 108–124, 201–212 | With 16,303 MiB total and 10,551 free the four-field fixture accepted 24 GiB and 12 GiB GPU allocations. One exceeds capacity, both exceed observed use. | Reconcile provider identity, size, context and full placement against stable device and driver information and occupied bytes. Allow one MiB for rounding, never more than capacity. [Negative tests](../tests/test_diagnostics.py) reject both with `inconsistent_vram`. Device-wide use cannot identify the owning process. |
| Medium · [cognition.py](../src/violett/prime/cognition.py) 58–83, 217–249 and [brain.py](../src/violett/prime/brain.py) 361–373, 449–454 | An empty or tentative search completed a source stage. Deep mode retried a missing mandatory receipt with no grant or steps left. | Share [confirmed-source accounting](../src/violett/prime/dialogue.py) with the allocator and finalize before clearing context. [Regression tests](../tests/test_verified_progress.py) cut those impossible repairs from two to one and three to two generations, respectively. Keep repair of a wrong transcription with a valid receipt. |
| Medium · [work.py](../src/violett/prime/work.py) 307–319, 338–357 and [knowledge.py](../src/violett/prime/knowledge.py) 429–480 | Twenty newer stale checkpoints hid a current task. Eight open trials required nine connections. A scoped read decoded even unrelated projects. | Apply scope, route and revision before the limit. Fetch open traces in one owner-bound query. Use an indexed project subset and include complete reviewed transfer source groups before resolving conflicts. [Scaling tests](../tests/test_scaling.py) check isolation, ordering, connection count and interleaved writes. |

## Ownership and control flow

| Owner | Authority and handoff |
| --- | --- |
| [Access](../src/violett/prime/access.py), [PRIME](../src/violett/prime/brain.py), [planning](../src/violett/prime/planning.py) | Authenticate every entry point against one of two identities. Acquire the account lease, route the request, reserve limits, checkpoint and stream the response. The host supplies the session issuer. The bundled issuer is for tests. |
| [Work](../src/violett/prime/work.py), [storage](../src/violett/prime/storage.py), [snapshots](../src/violett/prime/snapshots.py) | Per-owner `prime.sqlite3` owns tasks, receipts and event history. Boards, agenda, beliefs and [telemetry](../src/violett/prime/telemetry.py) are derived. Reopen blocks uncertain effects and checkpoints safe work. Restore quarantines unfinished work. |
| [Memory](../src/violett/prime/memory.py), [knowledge](knowledge.md), [search](../src/violett/prime/knowledge_search.py), [epistemics](../src/violett/prime/epistemics.py) | Obsidian owns human-edited text. The optional knowledge DB owns separate reviewed records and link assertions. Validate scope, time, trust and conflicts before ranking. Retain the highest original sensitivity. A claim conflict can require clarification before inference. |
| [Controller](cognitive-engine.md), [metacognition](metacognition.md), [context](../src/violett/prime/context.py) | Social turns can skip retrieval. Other turns compile scoped background, compatible history and pending tasks. Preserve complete user and tool exchanges and recheck freshness. The selected profile allocates effort. It confers no permissions. |
| [Routing](../src/violett/prime/routing.py), [generation](../src/violett/prime/generation.py), [evidence](../src/violett/prime/evidence.py) | Apply provider constraints and budget. A model proposes calls or an answer. PRIME verifies receipts and supported claims, permits bounded correction where feasible and stops on failure, clarification or acceptance. |
| [Gateway](../src/violett/prime/actions.py), [workflow](../src/violett/prime/workflow.py), [Forge](../src/violett/prime/genesis.py) | Check scope, arguments, taint, fresh consent and limits. Record dispatch before invoking the adapter. Verify the result before advancing. Forge requires separate deliverable evidence. A queue acknowledgement cannot complete a job. |
| [Attention](attention.md), [investigations](autonomous-executive.md), [priority](../src/violett/prime/priority.py) | An explicit host wake offers eligible work. Selection can defer or idle. The host checks policy and expiry, reserves lifetime spend, yields to foreground work and records the outcome. An approved goal represents bounded pending work. No timer or daemon runs here. |
| [Evolution](experiments.md), [procedures](procedures.md), [learning](../src/violett/prime/learning.py) | Only reviewed synthetic families execute in restricted CPU workers. Verify independently and stop at review. Verified private task receipts can separately support an episode or method proposal. The procedure DB owns approval, expiry and retirement. Learning never invokes Forge, installs a candidate or grants permission. |

### Review conclusions and extension rules

- **Cleanup implemented.** Removed two unused agenda aliases, duplicate product parsing and the policy-specific evidence reader. Shared the diagnostic monitor. Eliminated one sequence query per event insert, full pending-job decoding and the per-goal read loop. Keep explicit opt-in for optimized adapters so inherited read shortcuts cannot bypass custom checks.
- **Coupling.** The 43 runtime modules excluding `__init__` have 144 distinct top-level relative import edges and no cycle, unchanged on this measure. The count follows named sibling modules in module-level `from` imports. It excludes deferred imports and dynamic calls. PRIME imports 18 siblings and investigations 11. Keep orchestration there. Extend typed dependencies with scoped fixtures and denial tests. Version changed family semantics, preserve historical decoding and supply a rollback test.
- **Operational risks.** Work-store commits and replay run synchronously on the event loop. Knowledge work runs in a thread and may commit after caller cancellation. Do not blindly retry. Event streams, retirement markers, procedure records and backups have no automatic retention policy. Scanning every vault byte protects against edits that preserve size and timestamps. A metadata-only cache would break that guarantee.
- **Intelligence limits.** Language cues, a small English concept map, keyed conflicts and narrow arithmetic contracts cannot establish general relevance, entailment or calibrated confidence. Keep identity, time, receipts, budget, cancellation and approvals deterministic. Evaluate real models for paraphrase, clarification, planning and synthesis. Avoid adding prompt-specific exceptions, extra policy knobs or new services to improve fixture scores.
- **Optional next optimizations.** Measure a serialized asynchronous work writer under cancellation, then consider bounded history paging and owner-approved retention. Preserve the transaction boundary, erase semantics and immediate edit visibility. Neither weaker durability nor scheduled inference is justified by these timings.

## Performance and scalability

[Scale harness](../benchmarks/scale.py), mean milliseconds over five passes per size on the same machine. The harness bulk-loads disposable databases before timing. Each size includes that many reviewed records over 20 projects, Markdown files, completed tasks and prior turns, a timeline with N + 1 events, and 5, 32 or 32 open investigations. The knowledge path queries one project. Vault checks run separately. Each cell shows PR 7 → updated.

| Operation | 100 | 1,000 | 10,000 |
| --- | ---: | ---: | ---: |
| SQLite knowledge search | 0.621 → 0.428 | 3.869 → 1.868 | 44.661 → 15.283 |
| Initial context including search | 1.219 → 0.991 | 5.362 → 2.783 | 52.732 → 15.906 |
| Open agenda | 0.912 → 0.225 | 5.770 → 0.621 | 11.574 → 0.722 |
| Two simultaneous turns | 12.166 → 7.290 | 21.389 → 11.998 | 128.306 → 77.214 |
| Recent conversation window | 0.387 → 0.395 | 0.537 → 0.627 | 0.643 → 0.731 |
| Full single-task event replay | 0.253 → 0.254 | 1.447 → 1.741 | 14.355 → 14.591 |
| Vault revision | 1.132 → 1.127 | 13.910 → 13.848 | 146.190 → 149.302 |
| Vault retrieval | 1.251 → 1.299 | 14.012 → 15.101 | 162.093 → 167.634 |

Peak traced Python allocation for one 10,000-row knowledge search fell from 7,161,865 to 459,699 bytes. This excludes native allocations, caches and fixture construction. The index helps most with selective projects. A single large global project, a dense transfer graph and large note bodies need separate tests. Full replay and fresh vault reads remain linear. The small increases above remain visible.

### Short turns and restart costs

| Median of per-run results, ms | 7 alternating pairs | 20 additional alternating pairs |
| --- | ---: | ---: |
| First response | 4.785 → 4.909 | 4.577 → 4.465 |
| Completion | 5.002 → 5.104 | 4.810 → 4.802 |
| Completion p95 | 11.503 → 13.312 | 10.612 → 10.487 |
| CPU per 27 tasks | 125.291 → 129.351 | 127.562 → 133.188 |

A slower exploratory run before the cursor change is also in the results file. The seven final pairs prompted a longer follow-up. Each run used a fresh process, with the base first on odd pairs. The new build had lower p95 in 10/20 follow-up pairs. The restock workflow accounted for 20 of the 27 slowest responses on each build. CPU rose about 4.4% on that follow-up. There is no reliable across-the-board speedup. Host load and filesystem caches were uncontrolled. New indexes add maintenance to writes. These data cannot isolate their individual costs.

Two instrumented cold smoke passes on the new build spent 157 of 291 ms inside 558 synchronous saves. In the uninstrumented 30-cycle reopen workload both builds passed 30/30 with 60 access denials and 40 verified actions. Median cycle time went from 10.961 to 11.692 ms, p95 from 17.702 to 15.028 ms. The separate six-cycle local trace recorded 156 transaction exits per build. Exit time varied from 79.341 of 132.560 ms in the baseline run to 21.656 of 77.168 ms in the branch run. No durability setting changed.

The previous hosted 12-cycle medians differed substantially between Windows and Linux. [CI](../.github/workflows/prime.yml) now adds the same six-cycle trace on all three platforms, using seed 313. Compare dataset digests, call counts, CPU, journal, page size and synchronous mode before comparing elapsed time. Transaction exits include commit and any waits inside SQLite. Save and connection timings overlap other stages. Do not sum them. The PR records the hosted measurements. Distinguishing filesystem flushes from runner load, storage, scanning or driver effects requires a controlled target-host trace. These PR 8 Windows fixtures omitted vault traversal and restricted experiments. The [Windows update](windows-compatibility.md) enables native vault traversal and retains the sandbox restriction.

## Evidence by evaluation type

### Deterministic regression and recovery

**299/299** passed with warnings treated as errors on Python 3.11 and 3.14. All 262 original test method identities are present. The frozen lock, Ruff, strict mypy and ty checks passed. See [security and isolation](../tests/test_isolation.py), [gateway](../tests/test_actions.py), [worker denials](../tests/test_sandbox.py), [real process recovery](../tests/test_recovery.py) and [snapshot tests](../tests/test_snapshots.py).

The [lifecycle exercise](../benchmarks/lifecycle.py) covers 72 **simulated** hours with real SQLite, two accounts, a mock provider and a trusted fixture worker. It exercises edited knowledge, expired approval, quiet hours, revoked credentials, foreground interruption, restart and shutdown. A child exits abruptly after a disposable write and a research reservation. Reopening blocks the uncertain effect. Exactly one write remains. Only verification resumes, ending with three receipts from five lifetime reservations. A separate one-call goal stops at exhaustion. All 24 idle wakes issue zero model or lab calls. Restore cancels open research and preserves completed receipts. This does not measure wall-clock uptime, idle power or production authentication.

### Retrieval and simulated cognition

- The [independent study](retrieval-quality.md) separates 20 development, 20 validation and 150 final questions. Production hybrid gets 8/14, 8/15 and 81/120 first hits respectively. The original festival evaluation remains 10/14. On the new final set, recall at three is 87.08%, MRR .7576 and correct abstention 17/28. Two additional disallowed requests are denied. Ordinary corrections account for nine unrelated hits. All scope and injection-format checks passed.
- At 1,200 units the complete evidence count rose from 59 to 67 of 120, with eight gains and no losses. Relevant corrections rose from 0/7 to 7/7. At 4,096 units both retain 107 complete cases. The provenance candidate gets five extra first hits but no extra complete prompts. Ten project clusters give wide uncertainty. Future tuning requires fresh withheld projects. No approved neural vectors were available.
- The smoke suite remains 27/27, with 21/27 correct proposals, three invalid and six unnecessary calls. There were 49 model rounds and 24 tool rounds. Task success alone hides these costs. The [cognitive comparison](cognitive-engine.md#measured-results) again scored 6, 14, 18, 18, 16, 24, 22 and 22 of 24 for bare, PRIME, memory, adaptive, procedures, full, lexical and no graph respectively. These are matched scripted tasks.
- The separate [160-pair test](metacognition.md) compares policies on the same build. The default passed 112 and opt-in allocation 144 using 288 and 336 model rounds respectively. Median latency rose from 4.405 to 5.237 ms. The held subset gained 16 with zero regressions, concentrated in transcription and omission. The family bootstrap interval spans 0–50 percentage points. Sixteen persistent calculation errors remain. Both builds had the same success counts. No default policy changed.
- [Attention](attention.md) realized 872 synthetic net credits versus FIFO's 190, with zero failures on 96 controls. The two isolated investigations reached owner review at 117/144 versus 96/144 for source ranking and 120/120 versus 77/120 for context pairs. [Transfer](transfer.md) scored 33, 67 and 100 of 100 without background, with memory and with a reviewed method. The last used 300 rounds. The scripted Forge job failed verification, repaired, resumed after approval and made one verified disposable delivery. These narrow experiments establish no autonomous software development capability.

### Live qualification and next milestone

[Windows preflight](windows-ollama.md) and the [seven-arm comparison](qualification.md) now share placement checks. Injected controls completed 49/49 turns, including six ordered workflows, two reviewed hints and a separate cancellation probe. Negative controls exposed seven output-limit failures and seven invented codes. No approved Windows RTX 5080 or Qwen service was available for live qualification. Real token speed, first-visible latency, context usage, VRAM headroom, interruption behavior and human conversation scores remain unmeasured.

**Next milestone.** Run the separately authorized local Qwen qualification with a pinned installation and independent hardware samples. Start with the diagnostic, then one paired block, blinded conversation review and a larger unseen grounded test set. Stop on privacy, placement or receipt failures. In parallel, investigate negative-query retrieval on fresh data. Before continuous operation require production identity, supervised bounded scheduling, cancellation and crash tests under real load, retention and resource limits, sustained recovery and explicit owner acceptance. Native Windows investigation, arbitrary code execution, automatic promotion and production Forge delivery remain disabled or unimplemented.

## Reproduce offline

Run from a checkout with cached dependencies, macOS or a supported Linux worker. See the [study](retrieval-quality.md) for each split and [execution boundary](autonomous-executive.md#execution-boundary) for sandbox requirements. The commands use synthetic stores.

```sh
export PYTHONPATH=src:.
uv sync --offline --frozen --python 3.11
PY="$PWD/.venv/bin/python"
"$PY" -W error -m unittest discover -s tests -v
"$PY" -m benchmarks --json
"$PY" -m benchmarks.cognitive --seed 263 --json
"$PY" -m benchmarks.reasoning --seed 313
"$PY" -m benchmarks.attention --seed 263 --json
"$PY" -m benchmarks.autonomous --seed 263 --json
"$PY" -m benchmarks.autonomous --family context --seed 263 --json
"$PY" -m benchmarks.transfer --items 100
"$PY" -m benchmarks.transfer_forge
"$PY" -m benchmarks.lifecycle
"$PY" -m benchmarks.restart_soak --cycles 30 --seed 313
"$PY" -m benchmarks.profile_runtime --repeats 2 --json
"$PY" -m benchmarks.scale --repeats 5
"$PY" -m benchmarks.diagnostics --investigation
"$PY" tests/test_retrieval_holdout.py
"$PY" -m benchmarks.retrieval_quality --split final --json
```

To test the original defects against the merged runtime, keep the harness in a separate temporary export. The base accepts four GPU fields. The snippet removes the added utilization field so both versions see the same capacity readings. Both probes return success on PR 7. The current build rejects both. The earlier test file supplies the same injected transport without importing the new comparison runner.

```sh
BASE="$(mktemp -d)"
git archive ce066eb src benchmarks tests | tar -x -C "$BASE"
git show 302880e:tests/test_diagnostics.py > "$BASE/test_diagnostics.py"
cp benchmarks/scale.py "$BASE/benchmarks/"
cp tests/test_correction_integrity.py tests/test_experiment_authority.py "$BASE/"
(
    cd "$BASE" || exit 1
    "$PY" -m benchmarks.scale --repeats 5
    "$PY" - <<'PY'
import asyncio
from test_diagnostics import Fixture
async def probe():
    for fault in ("oversized", "unaccounted"):
        lab = Fixture(fault)
        lab.gpu = lab.gpu.rsplit(",", 1)[0]
        r = await lab.run()
        print(fault, lab.gpu, r["ok"], r.get("error"))
asyncio.run(probe())
PY
    "$PY" -m unittest test_correction_integrity \
        test_experiment_authority.ApprovalTests.test_reorder_preserves_proposal_approval_and_dispatch_across_restart \
        test_experiment_authority.ApprovalTests.test_retired_candidate_can_be_inspected_cancelled_and_erased_alongside_live_work
)
```

The last command intentionally fails on PR 7. On the updated checkout run the full suite above. Historical synthetic registry exports require their matching revision and source fingerprint. Use the [rollback guide](state-recovery.md) before opening any prior account data.
