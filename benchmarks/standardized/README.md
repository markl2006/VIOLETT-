# Lab smoke adapters

These are engineering checks of the evaluation path. Each suite selects four
public examples, weighted equally within a configuration. Selection is deliberate
and tiny. Exposure during model training is unknown. A result here cannot estimate
full-benchmark performance or support a leaderboard comparison.

## Data and scoring decisions

Both datasets and the referenced scoring definitions were inspected on 2026-12-18.
Lab ships only the selected records and a small Python implementation of the
checks they need. The upstream harnesses are never imported or executed.

| Suite | Pinned public source and declared license | Selection |
| --- | --- | --- |
| IFEval | [Google dataset card](https://huggingface.co/datasets/google/IFEval/blob/966cd89545d6b6acfd7638bc708b98261ca58e84/README.md) · [Apache 2.0](Apache-2.0.txt) | [Input](https://huggingface.co/datasets/google/IFEval/blob/966cd89545d6b6acfd7638bc708b98261ca58e84/ifeval_input_data.jsonl) keys 1001, 1005, 1012 and 1094 from the split named train. Original prompts, instruction IDs and arguments retained. |
| MMLU-Pro | [TIGER-Lab dataset card](https://huggingface.co/datasets/TIGER-Lab/MMLU-Pro/blob/b189ec765aa7ed75c8acfea42df31fdae71f97be/README.md) · [MIT](MIT.txt) | [Validation split](https://huggingface.co/datasets/TIGER-Lab/MMLU-Pro/blob/b189ec765aa7ed75c8acfea42df31fdae71f97be/data/validation-00000-of-00001.parquet) question IDs 2, 4, 12 and 13. The public rows API returned the pinned revision in its X-Revision header. Explanations were removed. |

**IFEval** uses Google's [strict and loose algorithms](https://github.com/google-research/google-research/blob/e6890f85757dd84e27ca6df2dd30651dafad28e0/instruction_following_eval/evaluation_lib.py)
and [instruction definitions](https://github.com/google-research/google-research/blob/e6890f85757dd84e27ca6df2dd30651dafad28e0/instruction_following_eval/instructions.py).
The selected checks cover commas, bracketed placeholders, prompt repetition,
titles and JSON. Strict requires a nonempty response meeting all its checks.
Loose tests each constraint separately on the original response and versions
with the first line, last line or both removed, each with and without asterisks.
Report both prompt-level rates, using strict as the primary grade. The first
instruction family supplies the category. Compliance does not evaluate prose
quality or factual accuracy.

**MMLU-Pro** uses direct zero-shot prompting on two math and two physics
validation questions. Each prompt includes the question and lettered choices,
with N/A padding removed. The public answer label stays in the local scorer.
The [TIGER local evaluator](https://github.com/TIGER-AI-Lab/MMLU-Pro/blob/26d41d02c9f6e1794e74a2740ed378cb0562faea/evaluate_from_local.py)
defines the three extraction passes. Prefer the first explicit answer phrase,
then a colon-labeled answer, then the last standalone A–J letter. This can
resolve ambiguous prose accidentally. Compare the extracted letter exactly.
An unparseable successful response counts as a miss, without the random
fallback used by the upstream aggregate script. The split, prompt and missing
answer policy preclude comparison with official test-set results.

**Source notices.** Google Research Authors, IFEval, copyright 2026 on the
referenced implementation. TIGER-AI-Lab, MMLU-Pro evaluation scripts. Both
upstream scoring repositories use [Apache 2.0](Apache-2.0.txt). Lab restricts
implementation to these examples, bounds inputs, avoids repeated regex scans
and never logs model replies. Dataset permissions above apply separately.

## Verification

Run the following from the repository root in the existing Python environment.

```sh
PYTHONPATH=src:tests .venv/bin/python -B -m unittest -v test_standardized
```

`load(suite)` and `manifest(suite)` validate the fixed [catalog](manifests.json),
the selected data file, the shared [scorer](scoring.py) and the fully rendered
prompt list before returning. File SHA-256 values normalize CRLF to LF. The
prompt hash uses the ordered JSON array of strings in UTF-8, without extra
whitespace or ASCII escaping. The dataset digest covers the bundled sample.
The upstream revision identifies the source. The catalog digest is pinned in
[the loader](__init__.py). Review and version any protocol change before
updating these hashes and rebuilding the native client.

Offline analysis can slice with `load("mmlu_pro", category="physics")`. The
remote preset always uses the complete four-example order. Count only successful
responses for capability metrics and show task failures alongside the denominator.
A missing metric stays null. Full suites remain disabled pending separate dataset,
usage, complete scorer, environment and resource review.
