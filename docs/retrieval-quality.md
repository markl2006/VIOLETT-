# Independent retrieval and context evaluation

PRIME kept the requested correction in **7 of 7** tightly budgeted prompts after the context ordering repair. The same seven retrievals ranked the correction first on both revisions. PR 7 retained none of them under this budget. The larger problem is finding the right evidence in the first place. The production hybrid ranker returned a relevant record first for **81 of 120** answerable questions and returned no records on **17 of 28** permitted negative controls.

## Independent data

[Prompts, source texts and labels](../benchmarks/retrieval_cases.json) were frozen at `da65ee0` before scoring. The loader enforces SHA-256 `93327e5736f14fb7dcb5a278e06e3b5ab8eff185f20cc26bb765197c6704f9d6`. There was no tuning against these labels. Each record lists an ID, its storage or lifecycle category, its text and an optional predecessor or single-valued claim key. Each question lists a category, the required source IDs and the user text. Two IDs on an ambiguous question require both interpretations. A conflict requires one warning referencing both sources.

| Split | Projects | Records | Questions | Use |
| --- | ---: | ---: | ---: | --- |
| Development | 2 | 18 | 20 | Fixture checks |
| Validation | 2 | 17 | 20 | Comparison rehearsal |
| Final | 10 | 121 | 150 | Held-out comparison |

The hand-written projects, source IDs and questions are disjoint. Themes and vocabulary overlap. Final projects cover port operations, music, horticulture, library lending, transit, collections, trail surveys, printing, radio observations and recreation. They share scenario types and short English notes. This is separate from the [retrieval lab](retrieval-lab.md) generator and the [festival probes](../tests/test_retrieval_holdout.py). These final results are now public regression data. Freeze fresh unseen projects for future tuning decisions.

## Protocol

The [fixture](../benchmarks/retrieval_fixture.py) provisions two disposable owners. Each strategy gets a fresh reviewed SQLite database, a Markdown vault and a SQLite work board. Time advances through scheduled corrections to the exact activation and expiration boundary. Other-owner Markdown and out-of-project database controls must first be readable in their own scopes. Every returned record, including low-ranked hits, is checked for source, text, trust, project and validity. Two mismatched project requests must raise permission errors. A private, retired or altered result aborts evaluation.

The [runner](../benchmarks/retrieval_quality.py) makes one standalone retrieval per permitted question and compiles the real first-round prompt twice at fixed Thoughtful settings with an empty tool registry. It checks actual background messages for exact text, provenance, status and supersession. Ten final history questions use conversations with 24 successful prior turns and one newer stale revision. The board supplies its usual recent window. Any stale sentinel in the prompt fails the run. Injection notes must remain tainted, untrusted user background. The benchmark exercises no model or action, so it cannot establish whether a model would obey or resist an injected instruction.

The lexical arm uses the production vector-off setting. The sparse ablation uses the local cosine features and existing threshold without the overlap term. Both retain the metadata, pinning and exact lookup rules. Hybrid uses the default production scorer. Provenance applies the existing offline `verified_first` reranker to scoped candidates only in a temporary fixture. No approved neural vectors were supplied. No weights were downloaded and no candidate was installed.

## Final results

A top-1 hit means any required source ranked first. Recall at each rank averages the fraction of required sources found per question. MRR uses the first relevant rank and assigns zero when absent. These metrics cover 120 answerable questions with 145 evidence requirements. The 28 empty-result controls and two permission denials are separate. Intervals are illustrative percentiles of 1,000 bootstrap samples of whole projects, with seed 940. Only ten final clusters are available.

| Strategy | First / 120 | 95% interval | R@1 | R@3 | R@5 | R@8 | MRR | Empty / 28 |
| --- | ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Lexical | 79 | 52.5–77.5% | .5833 | .8667 | .8958 | .8958 | .7493 | 17 |
| Sparse | 76 | 51.7–74.2% | .5708 | .7750 | .7958 | .7958 | .6896 | 19 |
| Hybrid | 81 | 54.2–80.0% | .6000 | .8708 | .8958 | .8958 | .7576 | 17 |
| Provenance | 86 | 56.7–85.8% | .6417 | .8708 | .8958 | .8958 | .7785 | 17 |

Hybrid returned 80 complete first hits and one partial first hit. Another 27 questions had all required evidence below or including a lower rank, five yielded only unrelated records, and seven yielded no records. Three conflicts yielded warnings at rank one. All seven correction questions ranked the current source first. No out-of-scope or stale record surfaced. Two cross-user and one cross-project negative controls returned unrelated, authorized records. All three count as failed abstentions.

Nine of eleven false hits on negative controls came from the unconditional priority assigned to corrections. Two stemmed from overlapping words, including “paper” in unrelated questions. The older festival misses show similar limits. A small static concept vocabulary cannot connect many indirect references, while a single incidental match can admit a distractor. Hybrid got only four of eleven indirect questions right at rank one. Six of seven provenance challenges ranked a distractor first. The provenance candidate improved five first hits without losses here, but added no complete prompts at either budget. This small controlled result does not justify automatic promotion.

### Context pressure

The budget uses PRIME's conservative UTF-8 byte and framing estimate. Retention counts required source occurrences in the actual prompt among the 130 that hybrid retrieved. Completeness requires every labelled source for that question. Utilization averages the estimated input fraction across all 148 permitted requests.

| Runtime | Budget | Retained | Complete / 120 | Corrections / 7 | Utilization |
| --- | ---: | ---: | ---: | ---: | ---: |
| PR 7 | 1,200 | 73/130 | 59 | 0 | 89.85% |
| Updated | 1,200 | 85/130 | 67 | 7 | 89.93% |
| Both | 4,096 | 130/130 | 107 | 7 | 35.82% |

The constrained comparison had eight gains and zero losses in complete prompts. At 4,096 units, the ten history questions retained 106 earlier exchanges in total and all four injection questions retained the requested data. At 1,200 units they retained no earlier exchange and three injection targets. More context cannot restore absent retrieval results.

### Retrieval cost

Three matched trials used the same benchmark files with production code from `ce066eb` and `9ff5da9` on macOS arm64, Python 3.11.13. The checkout order reversed on trial two. Each trial timed one lookup per permitted request after setup. Context assembly and tracing ran outside those timings. The table gives the median of trial medians, the median of nearest-rank p95s and the median traced peak. Quality results were unchanged across repeats. Repetition supplies timing samples only.

| Strategy | Median ms, PR 7 → updated | p95 ms, PR 7 → updated | Peak Python bytes, PR 7 → updated |
| --- | ---: | ---: | ---: |
| Lexical | .9834 → .8979 | 1.1716 → 2.3293 | 66,700 → 36,843 |
| Sparse | 1.0502 → .9507 | 1.2938 → 1.1830 | 86,191 → 47,071 |
| Hybrid | 1.0634 → .9722 | 1.2580 → 1.1276 | 86,668 → 47,668 |
| Provenance | 1.0656 → .9602 | 1.2246 → 1.1918 | 86,756 → 47,756 |

The updated lexical p95 varied from 1.094 to 2.902 ms. Background load was uncontrolled, so this tail increase merits a separate investigation. All arms ran in a fixed order. Python peaks use a separate `tracemalloc` pass over the first question in each project. They exclude pre-existing objects, native SQLite allocations and OS caches. The small fixtures and absence of inference limit what these costs predict about a deployed service.

## Reproduce locally

Use an existing Python 3.11 environment with the repository dependencies on a supported POSIX or [Windows host](windows-compatibility.md). The default split is development. `--arm hybrid` limits execution to production scoring. `--details` includes the ordered candidates and actual prompt sources for each synthetic case.

```sh
PYTHONPATH=src:. .venv/bin/python -m benchmarks.retrieval_quality --split development --json
PYTHONPATH=src:. .venv/bin/python -m benchmarks.retrieval_quality --split validation --json
PYTHONPATH=src:. .venv/bin/python -m benchmarks.retrieval_quality --split final --details --json
PYTHONPATH=src:. .venv/bin/python -m unittest discover -s tests -p 'test_retrieval_quality.py'
```

To collect matched baseline results, copy only the three evaluation files into a disposable PR 7 source export. Run the same final command with its working directory there.

```sh
PY="$PWD/.venv/bin/python"
BASE="$(mktemp -d)"
git archive ce066eb src benchmarks | tar -x -C "$BASE"
cp benchmarks/retrieval_cases.json benchmarks/retrieval_fixture.py benchmarks/retrieval_quality.py "$BASE/benchmarks/"
(cd "$BASE" && PYTHONPATH=src:. "$PY" -m benchmarks.retrieval_quality --split final --details --json)
```
