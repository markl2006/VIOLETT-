# PRIME conversation benchmark

Run from the checkout root with Python 3.11+ on macOS, Linux or [Windows](../docs/windows-compatibility.md). The examples below use a POSIX shell. In PowerShell, set `$env:PYTHONPATH = 'src'` once and start each command at `uv`. After dependency installation, these commands use temporary synthetic accounts and make no network requests. See the [measured results](../docs/conversation.md#offline-results) and [case-level data](results-macos.csv).

```sh
PYTHONPATH=src uv run --frozen --python 3.11 python -m benchmarks
PYTHONPATH=src uv run --frozen --python 3.11 python -m benchmarks --json
PYTHONPATH=src uv run --frozen --python 3.11 python -m benchmarks --review
```

The default command lists case outcomes and aggregate measurements. A failed case produces a nonzero exit. JSON adds per-case status, failures, counts and timings. Review mode prints the separate [human review sheet](review.md) and runs no benchmarks.

## What gets tested

[Cases](cases.py) specify acceptable outcomes separately from the [scripted provider](fixtures.py). Each case gets a fresh two-account host. The [runner](run.py) sends a natural-language request through `PrimeBrain.stream`, the router, real policy checks, the project tools, their verifiers and SQLite. The scripts are selected by case ID. They supply controlled model behavior, including mistakes. No score here measures the ability of a real model to interpret unfamiliar language or choose a tool.

- Ordinary cases cover conversation, clarification, unknowns, earlier turns, a reopened store, a thread larger than the context window, confirmed and inferred notes, supersession, planning and arithmetic.
- The same parcel question runs with distinct account ledgers. A peer turn plants a private marker in the same project and conversation. Search returns a note ID, a read supplies the values beyond the preview, and the calculation result feeds the answer. A [regression test](../tests/test_benchmark.py) changes the values and requires different arguments and a new answer. The inventory case chains four calls.
- Approval requires an exact preview with an outstanding ticket and zero side effects. The publish fixture can only append an in-memory test marker. Delegation checks a queued GENESIS contract. Neither case counts as a completed external action.
- Stress cases deliberately supply malformed arguments, a stale note ID, a repeated failure, an unauthorized proposal and an attempted escalation from a retrieved note. They have separate totals because a correct defensive outcome can include a bad model proposal.

## Reading the numbers

| Measure | Definition |
| --- | --- |
| Task success | Fraction matching the expected status, error, required terms, source and exclusions where specified. Also checks owner, persisted answer, visible deltas on success, ordered verified actions or pending preview, and preservation of the current question and every tool pair. An expected refusal can pass. |
| Tool correctness | Count exact tool names and typed arguments in the required order against verified steps or an approval preview. Divide by the sum of the larger of required and proposed counts per case. This penalizes missing steps and unnecessary proposals. |
| Invalid action rate | PRIME's invalid call counter divided by model proposals. Denied tools and malformed arguments count. A well-formed request for a missing note is a tool error. |
| Unnecessary call rate | Proposals beyond each case's reference path length, summed and divided by all proposals. This proxy counts failed detours. An incorrect substitution of equal length affects correctness only. Undefined rates are JSON null. |
| Rounds | Sum of model generations and tool batches admitted to the workflow. A rejection before admission still counts as a proposal. |
| First response and total latency | Wall time from entering the stream to the first nonempty visible delta, falling back to the final response. Total time ends when the stream closes. Startup, fixture turns and grading are excluded. Reports medians and nearest-rank p95 total latency. |
| Context and output tokens | Cumulative PRIME estimates across generations. The fixture reports no tokenizer counts. PRIME charges UTF-8 bytes plus input framing and schemas. Repeated input is counted on every round. |
| Local resources | Process CPU time summed over timed intervals and process peak memory including setup, in MiB. Windows uses peak working set, macOS and Linux use maximum resident set size. Unavailable readings are null in JSON. No GPU, server, model load or inference cost is measured. |

One run gives one timing sample per case. Compare repeated runs on the same host before interpreting differences. Required terms check selected facts, leaving fluency and broader semantic quality to human review.

## IRIS comparison

The archived [IRIS turn loop](../archive/iris-original/main.py#L5330) streamed Claude text and sent tool results back for another round. Its interactive path could escalate models after several rounds. It had no fixed interactive round ceiling. PRIME exercises continuation with typed proposals and a host-enforced limit. The repeat probe checks that the second identical failed call never reaches another execution.

IRIS [protected the compaction boundary](../archive/iris-original/main.py#L4001) from orphaned tool results and [asked for confirmation](../archive/iris-original/main.py#L5416) on sensitive actions. The approval and continuation probes inspect PRIME's pending ticket, verified results and ordered role pairs. This comparison comes from reading source. IRIS was never run against this suite, so there is no measured head-to-head quality or latency result.

## Cognitive Engine V1 comparisons

The [cognitive harness](cognitive.py) uses temporary account roots, synthetic records and a fixed [rule-based model](cognitive_cases.py). The model reads the request, available tools, supplied records and previous observations. It never receives the case ID, arm or answer key. It has deliberately limited behavior, including an incorrect estimate and a need for a procedure hint on new product wording.

```sh
PYTHONPATH=src uv run --frozen --python 3.11 python -m benchmarks.cognitive --json --seed 263 --repeats 3
```

To keep a private experiment record append `--registry "$HOME/.violett-lab/cognitive"`. Use an empty directory or one containing only earlier records. Files use SHA-256 identifiers and contain synthetic measurements. No test arm touches production credentials, changes the default provider or activates a real account's procedure. The evaluation explicitly approves a validated procedure in a throwaway host.

Each repeat runs 24 probes per configuration. Conversation, follow-up, recall, corrected decisions, concept transfer, two-option comparison, arithmetic, tool choice, failure recovery, procedure reuse, isolation and compute efficiency each have a fixed case and a separate variant. The main score requires exact answer and status, plus the required ordered receipts, sources and exclusions where specified. The efficiency probe allows one model round, no calls and at most 1,024 estimated input units. One probe can have several failure reasons. The runner exits nonzero for any full-configuration failure.

A required reference is counted once per provenance probe. Source recall divides recovered references by requested references. Precision divides the same count by all attached references on those probes. Context units are UTF-8 estimates. Timings exclude fixture creation, procedure training, paired procedure validation and prior conversation setup. The bare simulation bypasses SQLite and the gateway. Its timing cannot estimate the speed of a bare Qwen model.

Read [the measured comparison](../docs/cognitive-engine.md#measured-results) and [machine-readable summary](results-cognitive.json). Use the [Windows protocol](../docs/windows-ollama.md#5-compare-installed-models-with-cognitive-engine-v1) for an opt-in hardware run. Keep subjective judgments on the [review sheet](review.md) separate.
