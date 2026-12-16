# Synthetic retrieval investigation

The [retrieval lab](../src/violett/prime/retrieval_lab.py) tests one question. When an inferred note wins by repeating a query, can the strongest confirmed alternative improve first-place retrieval without introducing new wrong confirmed answers?

The experiment runs the production `LocalSearch` CPU ranker against [generated records](../src/violett/prime/retrieval_dataset.py). It reads no accounts or files and calls no model, database, network service or GPU. The research entry points accept a nonnegative 31-bit seed, a fixed candidate name where needed and an evaluation receipt for replay. The host runs them in [separate restricted workers](../src/violett/prime/sandbox.py) and records resource measurements. The ranker cannot change settings or deploy a proposal.

## Evidence and eligibility

1. `observe(seed)` scores only 24 development requests across four subjects. It returns actual failure counts, the first missed case, expected and observed IDs, the expected record's rank and a diagnostic tag. `inferred_first` requires a retrieved, confirmed answer below a tentative first hit. A missing answer is a different failure.
2. `evaluate(seed, candidate)` scores 144 fresh requests in 24 other subject groups. Every pair uses identical scoped records, timestamps, confidence values, query and single-result budget. Each arm runs once per query. A pass on an individual item requires the expected ID, source and supporting text, or an empty result for a no-evidence control.
3. `verify(seed, candidate, evaluation)` regenerates the fixtures, scores the baseline directly with `LocalSearch`, replays the candidate and reconstructs a second scorecard from sets of matching case IDs. It checks the full-ranking digest, label manifest, counts, uncertainty and verdict. Replay shares the fixture generator, candidate and statistical functions. It can detect an altered receipt or incorrect primary tally. It cannot establish that the synthetic labels reflect real user intent.

Each topic contributes a measurement, a dated episode and four controls covering recency, supersession, semantic aliases, and one of explicit ID lookup, draft intent or abstention. The 96 controls include duplicates of query wording in out-of-project records and unapproved drafts. The fixture filters these before ranking and excludes records outside their validity intervals. Live authorization and deletion are separately tested in [knowledge tests](../tests/test_knowledge.py). Empty hits, answerable queries and queries about tentative drafts have distinct targets. Candidate code receives records and query text without the scoring key.

## Decision rule

- `null` reruns unchanged hybrid scoring. `lexical_only` removes the sparse features. Both are diagnostic controls.
- `verified_first` keeps the same eligible IDs. If an inference leads, it can move the strongest sourced, confirmed alternative to first place when confidence is at least 0.8 and its existing score reaches half the leader's score. It preserves direct lookups, corrections, conflicts and explicit requests for tentative information. The name refers to the fixture's review status. It does not independently certify the truth of a human-entered note.
- Stop after one paired pass. Veto any lost correct answer, including a control regression. Also veto any newly promoted wrong confirmed leader, even if the old leader was wrong. Require an absolute gain of at least five percentage points, a positive lower confidence bound and a two-sided sign-test probability below 0.05. Passing permits a human review proposal only. Dropping the experimental ranker leaves production retrieval unchanged.

Each subject is a unit of analysis. The paired interval is the mean of 24 subject-level changes plus or minus 2.06865761 times their standard error, with 23 degrees of freedom. The exact sign test ignores tied groups. With zero losses, six independent improving groups are the minimum for the sign test to pass. The six requests per group give 144 observations and the five-point threshold requires at least eight net wins. Shared templates limit independence even between subjects. Interpret the interval and test as diagnostics for this fixture family.

## Reproduce the offline evidence

```sh
PYTHONPATH=src uv run --frozen --python 3.11 python -m unittest discover -s tests -p 'test_retrieval_lab.py' -v
```

Seed 263 found eight development failures. In the first one, `dev-tram-measurement`, the reviewed record ranked second. Before the final evaluation, a separate pilot exposed a risk of swapping a tentative miss for an unrelated confirmed miss. The confidence guard and veto were fixed before running the final set with new subjects. The development and evaluation sets share scenario patterns. Repeating seeds changes IDs, values and ages and does not create a new independent corpus.

| Configuration | Hits out of 144 | Wins | Losses | New wrong confirmed leaders | Decision |
| --- | ---: | ---: | ---: | ---: | --- |
| Unchanged hybrid | 96 | 0 | 0 | 0 | Stop, no gain |
| Lexical only | 72 | 0 | 24 | 0 | Stop, controls regressed |
| Provenance reranking | 117 | 21 | 0 | 0 | Eligible for review |

The estimated gain was 14.58 percentage points, with a paired 95% interval from 9.80 to 19.37 points and sign-test p = 0.00001526. All three replays matched. The dataset SHA-256 digest is `dad1413e9c4a1ddd47c738ec344b68fbb21c93dbdc60eb8f8a85dda9ed335a56`. Twenty-seven misses remain. The fixtures intentionally overrepresent lexical traps. This result measures first-place source selection, with no evidence yet for actual answer quality, production latency, other languages or neural embeddings. A future embedding trial needs approved local weights, a fresh corpus, matched resource limits and separate measurement before changing defaults.
