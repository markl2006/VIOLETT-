# Phase D · Intelligence Landscape

## Integration baseline

The isolated branch starts at Phase C `9584b64b47533379e3c1f65147a4c4a836d72428`,
which includes B.1 `9ea10fa87f1d4bb2e4b4745be41336e76425f357`. Phase A opens
immutable local qualifications. B pairs a Windows agent over private transport.
B.1 separates completed schedules from answer quality, retains traces and
checks the 49-turn baseline. C adds read-only GitHub discovery, comparison
and review-only candidate plans. See [architecture](../lab/architecture.md),
[security](../lab/security.md) and [telemetry](../lab/telemetry.md).

Retain protocol v1, archive formats 1 and 2, Keychain pairing and approval
checks. Negotiate a versioned, closed catalog. A successful diagnostic for
the same owner, checkout and weights must precede a smoke run. No remote
paths, downloads, command strings, code proposals or provider credentials.
Measure matched bare and orchestrated trials with tools and external evidence
disabled. Keep failures, missing values, scripted observations and published
citations distinguishable. Never infer a population improvement from a smoke set.

## Acceptance checklist · 18 December 2026

Checked items are implemented and tested offline. Only the separate workstation
checks can establish hardware readiness. See the [completion report](../development/PHASE_D_COMPLETION_REPORT.md)
for commands, versions, counts and the precise installation sequence.

- [x] D1 · `ae777a3` pins two public four-example subsets. The [scorer and asset tests](../../tests/test_standardized.py)
  exercise multiple instructions, normalization, ambiguous answers and changed
  data, prompt or implementation fingerprints. [Catalog tests](../../tests/test_landscape_catalog.py)
  require agreement with the desktop release and reject planned suite names.
- [x] D1 · `c80ada7`, `4e2d770` and `c720d0b` implement the runtime, supervised
  jobs, closed settings, diagnostic gate, call accounting, execution status,
  replay and immutable reports. The [agent tests](../../tests/test_lab_landscape.py)
  include 1–3 repetitions, stale approval, bad settings, cancellation, invalid
  grades, privacy, byte limits and rejected tool proposals. The [native contract](../../apps/lab/src-tauri/src/agent/tests.rs)
  exercises the Python HTTP service with injected inference and temporary storage.
- [x] D1 audit · `e4e1d7e` rejects competing loaded models and a mismatched
  context before a smoke warmup and at subsequent residency checks. The
  [regression test](../../tests/test_lab_landscape.py) covers a valid warm
  start and a competing model appearing after a scored attempt. Reserve the
  workstation for Lab because sampling cannot prevent other clients from
  loading a model between checks.
- [ ] D1 hardware gate · Both live smoke runs remain unverified on a reviewed
  Windows RTX 5080. No Qwen performance result is claimed.
- [x] D2 · `d05f26b` and `bc1c3f9` add the lazy-loaded [Landscape page](../../apps/lab/src/Landscape.tsx)
  with category, model, protocol, execution, comparison, evolution and efficiency
  views. [Workflow tests](../../apps/lab/src/Landscape.test.tsx) exercise disconnected
  startup, older agents, diagnostic readiness, live paging, reopening a result,
  comparison, source filtering, inaccessible archives and keyboard navigation.
- [x] D2/D3 · `d37681f` and `d05f26b` separate external records, require edit review
  and preserve revisions. [SQLite tests](../../apps/lab/src-tauri/src/archive/references.rs)
  cover reopen, stale writes and limits. [Renderer tests](../../apps/lab/src/landscape/registry.test.tsx)
  cover hostile markup, date, currency, missing rates, cache usage, human confirmation
  and energy assumptions. No rates or external model claims ship as current facts.
- [x] D3 · [Measurement tests](../../apps/lab/src/landscape/analysis.test.ts) cover
  multi-call totals, missingness, zeros, repeated events, matching, threshold
  comparisons and the distinction between a workload and a context maximum.
- [ ] D3 hardware gate · Observed GPU and process conditions on the target PC
  remain unverified. No profiler or energy meter is connected.
- [x] D4 · `2daa2f6` implements the [synthetic multi-session protocol](../lab/longitudinal.md)
  with controlled reset. [Isolation tests](../../tests/test_longitudinal.py) include
  stale answers and denied interventions. Human review stays unresolved.
- [x] Integration · Existing pairing, diagnostic harness, 49-turn qualification,
  legacy imports, history, comparison, read-only development and review-only
  candidate behavior passed focused offline tests. The unsigned Mac bundle builds.
- [ ] Integration · Live B.1 retest, paired physical machines, upgrade with the
  owner's archives, interruption/recovery on Windows and real Keychain acceptance
  are pending. Full corpora and expanded longitudinal collection are deferred.

## Protocol and evidence

### Two runnable methods

Each [adapter](../../benchmarks/standardized/__init__.py) takes a known suite
ID and produces an ordered tuple of immutable cases. Each has a public task ID,
category, rendered prompt and bounded, pure response scorer. Its separate
manifest pins source revision, selected data, split, usage note, retrieval day,
ordered prompt hash, policy and scorer file hash. [Source notes](../../benchmarks/standardized/README.md)
link the exact files, reference algorithms, permissions and licenses. All sample
data is prepackaged. There is no network fetch or executable dataset loader.
Only public validation labels are included for MMLU-Pro. The renderer catalog
contains no grading labels. Limit training and prompt development to independent
materials and reserve any future held-out evaluation for a separately reviewed run.

| Identifier | Method | Sample and interpretation |
| --- | --- | --- |
| `ifeval` | [Google IFEval](https://huggingface.co/datasets/google/IFEval/tree/966cd89545d6b6acfd7638bc708b98261ca58e84), smoke-v1, Apache-2.0 | Train keys 1001, 1005, 1012, 1094. Score nonempty replies under the original strict and loose prompt-level rules for these checks. All required instructions must pass. Loose can choose different allowed text variants per check. Category is the first instruction family. Strict is primary. |
| `mmlu_pro` | [TIGER-Lab MMLU-Pro](https://huggingface.co/datasets/TIGER-Lab/MMLU-Pro/tree/b189ec765aa7ed75c8acfea42df31fdae71f97be), smoke-v1, MIT | Validation IDs 2, 4, 12, 13. Math and physics each have two questions. Direct zero-shot prompting, remove trailing N/A padding, use the reference three-pass extraction and compare the letter exactly. Missing extraction is a miss. This avoids random fallback credit. |

The samples are deliberately small and publicly exposed. They are unsuitable
for estimating official test performance. Full runs remain disabled until
full data, access, licensing, complete scorer coverage, contamination and
resource budgets have been reviewed. Keep existing method definitions when
adding versions so that archived runs retain a matching reader.

### Execution and reproducibility

1. The [desktop](../../apps/lab/src/Tests.tsx) checks the negotiated
   [agent extension](../lab/protocol.md#landscape-extension-1), availability
   and matching diagnostic. Windows validates the six closed fields and
   clean approved checkout, enforces one job at a time and uses the existing
   secret-filtered Job Object worker. The new timeout is 5,400 seconds.
   Unknown suite, model, seed, configuration, path, URL, module, command,
   manifest or revision overrides are rejected. No arbitrary acquisition,
   tool execution, generated code or user-provided question is available.
2. The [runtime](../../benchmarks/landscape.py) verifies SHA-256 of assets
   before inference. Windows uses the locally approved Qwen3.5 9B Q4_K_M
   digest and local Ollama provider with thinking, shift and truncation off.
   Check the server, tag, quantization and placement. Require an empty
   model inventory or only the approved digest at 8,192 before warmup.
   Recheck GPU, RAM, residency and model around each trial. The paired agent
   requires `live` and `win32`. Injected use requires all provider and device
   readers together. Only the isolated loopback tests stub the wire identity.
3. Each of 1–3 repeats walks the pinned order. The first arm alternates by
   task and reverses on each repeat. Seed 313 identifies this fixed schedule.
   Temperature and top-p are unspecified provider defaults. No decoding
   determinism is assumed. Every task receives fresh disposable stores, no
   tools, empty notes and no external evidence. Bare sends the task alone.
   Full uses PRIME with the metacognitive policy, policy instructions and
   an empty context envelope. This isolates closed-book orchestration.
4. Both arms have 8,192 configured tokens, a 6,144-byte conservative framed
   input bound, 2,048 total output tokens and 180 seconds per task. Ollama's
   adapter also caps each generation in UTF-8 bytes at its remaining output
   token allowance. A byte cap can end a response before the token limit.
   Bare generates once. Full may make a second call within the remaining
   budget. This can increase total input and wall time. Equal limits alone
   do not imply equal compute. A model error can leave a call incomplete.
5. Standardized prompt, response and context text is restricted in the event
   log. The explorer reads the public catalog separately. Use the archived
   run, approved engine SHA, exact model digest, environment, ordered task
   rows, manifest and events together as the experiment record. The local ID
   is SHA-256 of the serialized v2 envelope. The exported report alone omits
   the outer run ID, event stream, annotations and archive digest. Reopen the
   agent run in History for that evidence. Imported qualifications have no
   authority to supply paired records.
6. [Agent validation](../../services/lab-agent/lab_agent/landscape.py) and
   [native validation](../../apps/lab/src-tauri/src/report/landscape.rs)
   enforce schedule and grade consistency. Rust also reconciles generation
   counters and checkpoints with the events. A full schedule with wrong
   grades can be completed. Output limits, rejected tool attempts and
   completed whitespace-only replies are ungraded turn failures. Infrastructure
   failures, cancellation and restart can leave trace-only records. Never
   infer a missing reply or grade from a current scorer.

### Reading the measurements

- Accuracy is true grades divided by applicable explicit grades. Count
  ungraded attempts, runtime successes and misses separately. No review-only
  cases in the two closed-book presets. For recall, tool selection, abstention
  and review-required examples use **Compare** on qualifications. A D4
  conversation awaits human judgment. No combined intelligence score.
- Each graded trial has unit weight. The paired difference in percentage
  points is 100 × (Full-only passes − bare-only passes) / jointly graded
  pairs, matched by task and repeat. Missing pairs are excluded. Repeats
  reuse the same items. No confidence interval, significance, generalization
  or subgroup superiority is justified on four selected items. Report multiple
  inspected slices as exploratory. Evolution uses Phase C runtime verdicts,
  compares corresponding grades and withholds signals for incompatible
  fingerprints, controls, hardware, schedule or missing model evidence.
- [Efficiency](../../apps/lab/src/landscape/Efficiency.tsx) groups the selected
  category by arm. Each successful turn contributes one eligible duration in
  nanoseconds, rendered with units. p50 averages the central pair. Nearest-rank
  p95 needs 20 samples and p99 needs 100. Counts beside each value show
  coverage. Both higher percentiles stay empty at the maximum 12 attempts
  per arm in these presets. Missing values stay unknown. First observed text and first
  released text are distinct. Sum server load, prompt, decode and total times
  separately within a turn. Do not add overlapping durations. Outside-adapter
  time subtracts all matched serial client generation intervals from the task
  timer and includes host instrumentation. It estimates host overhead. There
  is no independent planning timer. Retrieval timing includes empty assembly.
- Sum provider input and output counters over all attempts, including repairs
  and failed turns with usage. Compute the peak from a single call. Separately
  report loaded, configured, advertised and unmeasured usable limits. No
  retrieval extension. Missing call usage makes affected totals unknown.
  Throughput uses attempts over summed task time. Decode rate uses output
  tokens over recorded decode seconds. A pass cost divides the whole selected
  workload by verified successes. Zero successes leave it undefined.
- Sampled GPU utilization and used VRAM, provider allocation and system RAM
  are observed at two checkpoints per task. The separate whole-run CPU median
  uses periodic machine samples. Sampling can miss peaks. Neither process-only
  resource usage nor GPU seconds are measured. Budget filters count attempts
  passing under common retrospective token or seconds limits. Actual early
  cutoff experiments, hidden reasoning counts, separate model planning or
  verifier tokens and intrinsic capacity tests require additional evidence.
- Local estimates multiply active task hours by incremental watts / 1,000,
  optionally by PUE, then USD/kWh. Add optional hardware USD per active hour
  separately. No idle, warmup or setup costs. Nothing is assumed about
  utilization, electricity rates or metered energy. API estimates sum
  uncached input, cached input, ordinary output and separate reasoning
  counts times their respective USD-per-million rates, divided by one
  million. Unknown applicable rates or invalid usage suppress the estimate.
  The [telemetry guide](../lab/telemetry.md) describes the underlying timers.

### External sources and future adapters

The [reference validator](../../apps/lab/src/landscape/registry.ts) requires
a versioned model name, provider, family, citation, dated HTTPS source and
conditions. A result adds benchmark ID, version, split, applicable metric,
fraction, denominator, context, tool status, reasoning budget, compatibility
and evidence class. A tariff instead supplies USD rates, tier and discount
conditions. Dates use UTC calendar days. Human review must confirm exact
identity and source accuracy. The app never follows submitted URLs.
`locally_measured` comes only from an authenticated live archive. Manual
records use `published_first_party`, `independent_third_party`, `estimated`
or `fixture`. Even a reported protocol match cannot establish a paired delta.

Review JSON before confirming. Reusing an ID shows the previous revision.
The [native journal](../../apps/lab/src-tauri/src/archive/references.rs)
appends a UTC revision in a separate SQLite table. It rejects changed record
kinds, stale revision counts and oversized entries. Maximum 250 revisions,
12 KiB each and 1 MiB total. The latest revision is active. The journal is
local, without cryptographic protection from a machine administrator.

A future paid adapter would require provider, dated model snapshot, immutable
settings, explicit owner budget, data handling approval, credential custody
outside the renderer and worker, usage receipts and a hard pre-request spend
gate. No such transport or credential path exists today.

[Planning records](../../benchmarks/landscape_catalog.py) have no executable
adapter or request ID. Sources checked on 18 December 2026 include
[GPQA](https://huggingface.co/datasets/Idavidrein/gpqa) for gated science
questions, [OpenAI MRCR](https://huggingface.co/datasets/openai/mrcr) for
the December 2025 correction, prefix gate and sequence ratio,
[LiveCodeBench](https://github.com/LiveCodeBench/LiveCodeBench#dataset-versions)
for release_v6 and [τ²-bench](https://github.com/sierra-research/tau2-bench)
for the English retail target. MRCR at 32K or 128K exceeds the approved
window. Synthetic memory probes are separate. Coding tasks need disposable
OS isolation. Tool agents need resettable environments and a reviewed
simulator. SWE-bench Verified, OSWorld, AIME, Humanity’s Last Exam and
FrontierMath remain plans pending data, permissions, grading and containment.
