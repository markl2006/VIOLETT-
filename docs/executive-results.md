# Autonomous Cognitive Executive V1 evaluation

This is the historical PR 6 report. Use the [stabilization comparison](stabilization-results.md) for the current code, additional experiment family and matched latency measurements.

All measurements below use disposable synthetic data on macOS arm64 with CPython 3.11.13. The measured implementation is `737db0f0a91432b9e894145498ae1e28dcad8a22`. The base is PR #5 at `d78fec5`. See the [machine-readable results](../benchmarks/results-executive.json) and [release matrix](executive-requirements.md). No live model, cloud, GPU or human quality scores are included.

## Reproduce the investigation

The archived JSON files are exact registry bytes, one complete trace per experiment. With the checkout at this change, run the following commands from its root. The verifier requires the recorded PRIME and benchmark Python source fingerprint. If working on a later revision, use the matching code and the evidence files from this change.

```sh
export PYTHONPATH=src
for record in benchmarks/evidence/*.json
do
    id=$(basename "$record" .json)
    uv run --frozen --python 3.11 python -m benchmarks.autonomous --registry benchmarks/evidence --verify "$id" || exit 1
done
```

For a readable view of any recorded decision, use `python -m json.tool` on its file. Use [the developer guide](autonomous-executive.md) to produce a new run. Repeating an existing seed checks determinism. It cannot add independent topics.

### Observed transitions

1. The approved objective was to improve source retrieval. All 24 development requests ran against the merged hybrid scorer. Eight failed. For `dev-tram-measurement`, an inferred record outranked the expected record at position two.
2. PRIME selected the diagnostic branch for tentative evidence above confirmed evidence. It recorded a prediction and thresholds before evaluating any held-out ranking. This branch cannot diagnose arbitrary failure types.
3. One process scored 144 requests grouped into 24 new topics. After a host restart, a different process regenerated the records and reconstructed counts from matching IDs, sources and answers. These passes share the fixture and candidate code. An independent command then reproduced each decision from a new workspace.
4. The successful branch issued a proposal requiring further review. Both controls revised the predicted improvement to below threshold and archived it. The experiment consumed three of four allowed launches, one fixture approval, zero inference rounds, zero model tokens and zero external writes per arm.

| Synthetic experiment and structured trace | Correct first source | Wins / losses | Control losses | Wall ms | Worker CPU ms | Disposition |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| [Unchanged hybrid](../benchmarks/evidence/076601590c4c4e2a68e96bc8a299387e9d861a000c76108b679e8903b6bfac14.json) | 96/144 | 0 / 0 | 0/96 | 183.113 | 139.485 | Archive, no gain |
| [Lexical only](../benchmarks/evidence/70dd3627f4905ef58812fe5a75fae4d1c61df55e4e8ccef0be794bb1c78fa9f0.json) | 72/144 | 0 / 24 | 24/96 | 179.841 | 134.176 | Archive, regressions |
| [Provenance reranking](../benchmarks/evidence/097d4f058f2d6fee43068290acea8f248f4a49faa27edb630b3d841df06af0f2.json) | 117/144 | 21 / 0 | 0/96 | 190.649 | 140.701 | Review only |

The candidate gained 14.58 percentage points, with a paired topic-level 95% interval of 9.80 to 19.37 points. It introduced no new wrong confirmed leaders. Peak worker RSS was 30,912 KiB. Timings include both arms, process startup and replay. They do not isolate ranker overhead. The [retrieval study](retrieval-lab.md) documents the discarded pilot, sample-size rationale, shared templates, sign test and 27 remaining misses. Real corpus quality and latency are unmeasured.

## Reproduce the comparison tracks

```sh
export PYTHONPATH=src
uv run --frozen --python 3.11 python -W error -m unittest discover -s tests
uv run --frozen --python 3.11 python -m benchmarks --json
uv run --frozen --python 3.11 python -m benchmarks.cognitive --seed 263 --json
uv run --frozen --python 3.11 python -m benchmarks.reasoning --seed 313 --json
uv run --frozen --python 3.11 python -m benchmarks.attention --seed 263 --json
uv run --frozen --python 3.11 python -m benchmarks.transfer --items 100
uv run --frozen --python 3.11 python -m benchmarks.transfer_forge
```

The same 214 tests passed locally with CPython 3.11 and 3.14. The original 158 tests remain. The source and benchmark packages passed strict mypy and ty. Ruff checked and formatted the source, tests and benchmark packages.

| Track | Paired results | Limits and costs |
| --- | --- | --- |
| Smoke | 27/27 expected outcomes on both revisions. Tool correctness 21/27. | 49 scripted model rounds, 24 tool rounds, 154,143 estimated input and 1,802 output units. Includes deliberately invalid proposals. |
| Existing cognitive ladder | Bare 6, PRIME 14, memory 18, adaptive 18, procedures 16, full 24, lexical 22 and no graph 22 out of 24 each. | Identical scores to the base. These small deterministic probes do not establish general capability. |
| [Reasoning](metacognition.md) | Merged 112/160 and candidate 144/160. Sixteen held-out wins, zero regressions. | 288 → 336 rounds, 16 interventions each, 5.266 → 6.139 ms median and 8.848 → 10.828 ms p95. Held family bootstrap interval 0 to 50 points. Gains depend on injected repairable errors. |
| [Attention](attention.md) | 144 discretionary events and 96 controls. Net credits 872 against FIFO 190, rotation 141 and random −48. | 55 productive attempts against FIFO's 56. Twenty-six of 27 idle choices avoided nonpositive work. Forecast quality and the ability to abstain favor the selector. |
| [Reference transfer](transfer.md) | 33/100 preview-only, 67/100 memory and 100/100 approved lookup. Zero regressions. | Model rounds 200, 100 and 300 respectively. One scripted task family, with distinct training, approval and final records. Unseen records do not prove transfer to a different domain. |
| [Forge](transfer.md#exe-001) | One missing row detected and repaired, one fixture approval and one verified local write across restart. | A temporary CSV-to-JSON index. No unsupervised service or production delivery. |

Timing samples in the individual feature guides were collected during development. The table and aggregate JSON above use the integrated build. In five additional alternating runs of each revision, all 27 smoke cases passed each time. The median of the five per-run median latencies rose from **4.944 to 6.753 ms**. The median of p95 values rose from **10.821 to 16.985 ms**. Median total CPU rose from 131.969 to 175.855 ms. The new vault freshness checks reread small files at context boundaries. This comparison includes all changes and does not isolate their individual effects. Large-vault overhead and long-running resource behavior need further measurement. Treat the latency increase as a regression.

These experiments do not supply a global intelligence score. Empirical calibration on natural requests, human judgments, live Qwen accuracy and [RTX 5080 qualification](windows-ollama.md) remain open.
