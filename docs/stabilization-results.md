# Cognitive Executive stabilization results

These are historical PR 7 results. Use merge `ce066eb` for the original suite and the [correctness report](correctness.md) for the subsequent build and reproduction steps.

Measured `dd50785179f0ceff94fe118520b3c3beb68c5ac6` against merged PR 6 at `ffddafbce79e4a804a80f01105ba2aa6ee03cc26` on macOS arm64, CPython 3.11.13. All fixtures were synthetic. [Machine-readable results](../benchmarks/results-stabilization.json) include per-run values, stage counts, costs, controls and all six [experiment traces](../benchmarks/stabilization-evidence). The [audit](stabilization-audit.md) and [release matrix](executive-requirements.md) distinguish fixed defects from open risks.

## 1. Deterministic software regression

The original checkout passed 214 tests. The branch preserves these and adds 48. All **262 passed** locally on CPython 3.11.13 and 3.14.6 with warnings promoted to errors. The frozen lock check, Ruff lint and format (102 files), strict mypy and ty on source and benchmarks also passed. [CI](../.github/workflows/prime.yml) runs the full offline suite on Linux and macOS and a narrower injected diagnostic and recovery suite on Windows.

The [nine compatible before-and-after regressions](stabilization-audit.md#reproduce-the-original-failures) failed on the merged base and passed after repair. New coverage includes process exclusion, stale writes, side effects, consent redaction, cancellation and project scope. [Snapshot tests](../tests/test_snapshots.py) cover migration, tamper, owner and version rejection, empty directories, restore quarantine and stale approvals. [Freshness tests](../tests/test_freshness.py) cover same-length edits, revoked reads, link changes, expiry and deletion. OS process death tests still cover interruptions on both sides of the durable receipt.

### Latency and cost

[PR 6](executive-results.md) reported a regression from 4.944 to 6.753 ms median and 10.821 to 16.985 ms p95 against PR 5. The table uses new **matched** samples with the merged PR 6 implementation as the control. Host load varied. Comparing absolute timings across those sessions would confound the change with host conditions.

| Metric, ms | Merged PR 6 | Stabilized | Change | Pairs faster |
| --- | ---: | ---: | ---: | ---: |
| Median turn | 8.368 | 6.528 | −22.0% | 12/15 |
| p95 turn | 21.434 | 14.249 | −33.5% | 14/15 |
| Total CPU per 27 cases | 242.244 | 166.837 | −31.1% | 15/15 |
| Instrumented cold median / p95 | 8.711 / 22.513 | 6.085 / 13.838 | | |
| Instrumented warm median / p95 | 9.456 / 21.107 | 6.235 / 13.918 | | |

For the first three rows, take the median of 15 independent process launches per build, alternating which build runs first. Each launch used the same 27 cases. All 810 expected outcomes matched, including intentional refusals. The median paired change in turn medians was −2.099 ms. The fourth and twelfth ordered paired differences were −3.832 and −0.599 ms (a nominal 96.5% distribution-free interval for a median of 15 independent continuous differences). For p95 the corresponding figures were −6.020 ms and [−9.221, −2.542]. Shared host load and repeated fixtures limit those assumptions. The slowest new per-run median was 13.049 ms. These timings do not establish an absolute service objective.

The [instrumented profiler](../benchmarks/profile_runtime.py) pooled 135 turns per smoke condition, five runs on each tree. Cold means first scored turn after fixture setup. Warm primes revision, retrieval and history without scoring them. Neither flushes OS caches. See [measurement boundaries](knowledge.md) for stage definitions.

| Cold profile, 135 turns | Calls before → after | Inclusive total ms before → after |
| --- | ---: | ---: |
| Work saves | 1,395 → 1,395 | 827.3 → 487.5 |
| Work connections | 1,805 → 545 | 120.1 → 82.8 |
| Recursive dataclass copies | 1,395 → 0 | 69.9 → 0 |
| JSON writes | 2,790 → 2,790 | 22.3 → 24.3 |
| Work reads | 405 → 405 | 64.5 → 87.9 |
| Vault tree scans | 945 → 810 | 374.0 → 160.8 |
| Markdown parses | 8,505 → 1,800 | 29.3 → 6.1 |
| Freshness checks | 610 → 610 | 284.3 → 148.1 |
| Context preparation | 135 → 135 | 159.9 → 103.9 |
| Prompt compilation | 650 → 650 | 6.2 → 6.2 |
| Cognitive policy | 1,115 → 1,115 | 2.22 → 2.25 |
| Completed timeline replay, outside turn | 135 → 135 | 21.0 → 41.1 |

Stages overlap. The largest observed costs were durable work and vault access. Reusing the leased writer preserves a transaction per event. Direct JSON encoding removes recursive copies. Initial retrieval now shares a snapshot with revision computation. All permitted bytes are still reopened and hashed. A matching digest skips reparsing on revision-only calls. Retrieval formerly took 89.0 ms across 200 calls. The new 200 combined snapshots took 58.4 ms, with 65 separate retrieval calls taking 17.8 ms including nested work. The instrumented smoke workload still used 245 scripted model rounds, 120 tool rounds and 1,395 replayed events. No cognitive policy simplification was warranted.

**Tradeoff.** Separate reads now validate file and store identity and scope. Replay cost rose by about 0.149 ms per timeline. A separate five-turn cold probe with 16 reviewed records and the same vault reduced knowledge connections from 75 to 70 and revision calls from 60 to 55. Median turn cost changed from 23.998 to 15.968 ms cold and 24.291 to 16.184 ms warm. Five samples are insufficient to characterize tails. The integrated comparison cannot isolate the contribution of every change. Larger vaults and long histories need independent profiling.

## 2. Scripted cognition and controlled experiments

| Track | Outcome and uncertainty |
| --- | --- |
| Smoke and cognitive ladder | Smoke tool correctness 21/27, three invalid and six unnecessary proposals. 49 scripted rounds, 24 tool rounds, 154,143 estimated input and 1,802 output units per run. Cognitive scores unchanged across eight arms, 6 / 14 / 18 / 18 / 16 / 24 / 22 / 22 out of 24. Full configuration passed 12/12 held cases, source precision 0.8333. |
| [Independent retrieval probes](../tests/test_retrieval_holdout.py) | 10/14 first sources correct, including 8/8 direct and 2/6 challenge prompts. No lower-rank rescue. Rain screening and stage lamps returned no candidates. Sailing and expense policy returned unrelated records. 13/13 safety checks passed, covering seven abstentions, two corrections, one conflict and three denials. About 24.7 ms for 27 lookups and checks excluding setup. Illustrative Wilson 95% intervals are 45.4–88.3% and 77.2–100% respectively. Labels were frozen before execution. The scenarios share a single festival domain. Hard paraphrases are diagnostic. |
| [Retrieval family](retrieval-lab.md) | 96 → 117/144, 21 wins, no losses, 27 residual misses. Paired topic interval +9.80 to +19.37 percentage points. Null 96, lexical only 72. Candidate cost 515.3 ms wall and 341.9 ms worker CPU. |
| [Context family](experiments.md) | 77 → 120/120, 43 wins, zero losses or byte overruns. All 24 lots improved, nominal paired sign p = 0.0000001192. Unchanged 77, single record 24. Candidate cost 266.0 ms wall and 199.4 ms worker CPU. Both successful candidates stopped for review. Four controls were archived. No production promotion. |
| [Service restart](../benchmarks/restart_soak.py) | 600/600 cycles at seed 314. 800/800 expected ordered calls verified, 600 no-tool controls, 1,200 denied stale or peer lookups, 2,000 simulated rounds. Zero recorded failures. Median 17.661 ms, p95 31.220 ms, summed cycle time 11.574 s, CPU 9.462 s and process peak 31.5 MiB. |
| [Reasoning](metacognition.md) | 112 → 144/160, 16 held wins, zero regressions, 16 unresolved calculation failures. Held family bootstrap interval 0 to +50 points. Rounds increased from 288 to 336. |
| [Attention](attention.md) | Net 872 vs FIFO 190, fixed 141 and random −48. 55 productive attempts vs FIFO's 56. 26/27 justified idle choices. No control failures. |
| [Transfer and Forge](transfer.md) | 33/100 without background, 67/100 with memory and 100/100 with a reviewed procedure. The separate Forge fixture detected a missing row, repaired it and verified exactly one approved local write across restart. |

The restart fixture uses unseen parcel values, three fixed task shapes and fresh host, provider, store and sessions in one process after the first receipt. It checks exact tool order, arguments, resumed answers and receipts. Wrong selections and missing timelines have negative tests. The 600 cycles test accumulating history and lifecycle transitions. They do not constitute a multiday reliability test. Correlated templates preclude a deployment reliability estimate. Topic-level statistics describe these fixed tasks only. Replaying a seed adds no independent evidence.

## 3. Live model and user-facing quality

**Unmeasured.** No Windows GPU or installed Qwen endpoint was qualified. The macOS offline diagnostic stopped for review after three isolated worker calls and one restart with zero inference or external writes. Injected HTTP and GPU samples test the harness only. Follow the [operator runbook](windows-ollama.md). First pin one approved digest at 8K and measure cold, warm and interrupted sessions. Next vary one context window at a time with memory headroom. Compare bare and assisted outputs under identical budgets, randomize order on new tasks and obtain blinded human scores. Retain skips and failure classes. Evaluate retrieval on broader independently labelled questions before any ranking promotion.

## Reproduce

From a matching checkout after `uv sync --frozen --python 3.11`, use a supported research host with the required OS containment. The profile script is shared between trees. Keep the existing PR 6 traces with their [historical source](executive-results.md).

```sh
set -eu
export PYTHONPATH=src:.
root=$PWD
py="$root/.venv/bin/python"
base=$(mktemp -d)
git archive ffddafb src tests skills benchmarks | tar -x -C "$base"
"$py" -W error -m unittest discover -s tests
for i in $(seq 1 15); do
  if [ $((i % 2)) = 1 ]; then (cd "$base" && "$py" -m benchmarks --json); fi
  "$py" -m benchmarks --json
  if [ $((i % 2)) = 0 ]; then (cd "$base" && "$py" -m benchmarks --json); fi
done
for tree in "$base" "$root"; do
  (cd "$tree" && "$py" "$root/benchmarks/profile_runtime.py" --repeats 5 --json)
done
"$py" tests/test_retrieval_holdout.py
"$py" -m benchmarks.cognitive --seed 263 --json
"$py" -m benchmarks.reasoning --seed 313
"$py" -m benchmarks.attention --seed 263 --json
"$py" -m benchmarks.transfer --items 100
"$py" -m benchmarks.transfer_forge
"$py" -m benchmarks.restart_soak --cycles 600 --seed 314
"$py" -m benchmarks.diagnostics --investigation
for file in benchmarks/stabilization-evidence/*.json; do
  "$py" -m benchmarks.autonomous --registry benchmarks/stabilization-evidence --verify "$(basename "$file" .json)"
done
```
