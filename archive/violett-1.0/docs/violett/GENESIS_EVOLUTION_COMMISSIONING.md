# Genesis retrieval research, 19 November 2026

The staged RTX 5080 ran six local Qwen campaigns. Each evolutionary challenger inherited executable retrieval instructions, and the broker recorded the cost of each admitted call. All 18 finalists improved grounded citations over the literal baseline on the original confirmation questions. All 18 missed the predefined lookup-latency gate. The independent transfer check found a more consequential limitation. The finalists often found the right file, yet returned the date or the link to the file when the task required the sentence containing the answer. No release candidate qualified.

## Research design

The study used two objectives. One prioritized finding a relevant project record. The other prioritized declining unsupported questions. Each objective ran with seeds 11003, 22037 and 33049. For each seed, the three research strategies used the same reviewed baseline, local Qwen3-4B-Instruct-2507 Q4_K_M model, bounded retrieval language, sampling policy and resource ceilings. Model calls generated short retrieval programs or one constrained edit. Model weights remained fixed.

| Strategy | Design under test |
|---|---|
| Legacy-style independent search | Start each candidate from the baseline. Each candidate receives its assigned family and the public development examples. |
| Single author | Develop one implementation and revise the last measured source. Each revision can observe its own parent's development results. |
| Evolution | Start with lexical, graph, corpus-association and date-aware approaches. Select a high-performing parent and a second parent that recovers different development failures. A descendant can copy one exact instruction from the other parent. Earlier same-objective development findings are available to this arm. |

The conventional and legacy-style controls exercised the same bounded language as Genesis. This compares three search strategies inside the retrieval engine. It cannot establish an advantage over a general-purpose coding agent or every historical Sandbox behavior.

Each arm could attempt six implementations in two generations and consume up to 24,000 input tokens, 8,000 output tokens, 600 seconds of model occupancy and 1,800 active worker-seconds. An individual campaign could lease two workers. One shared GPU slot admitted local authoring calls. The grader froze the baseline and one finalist per arm before opening two independent panels. Each panel had 60 fictional scenario families, 96 answerable questions and 24 unsupported questions. Development had 30 separate families and 60 questions. Original confirmation used fresh family names and new phrasing from the same generator.

## Official independent confirmation

Each cell gives the number of fully grounded answers out of 96, followed by false answers out of 24 unsupported questions. The literal baseline scored 24 and 0 in each campaign. Grounding requires the correct file, supporting passage and provenance on the first result.

| Objective | Seed | Legacy | Single author | Evolution |
|---|---:|---:|---:|---:|
| Find the project record | 11003 | 80 / 12 | 59 / 0 | 80 / 12 |
| Find the project record | 22037 | 62 / 0 | 61 / 0 | 62 / 0 |
| Find the project record | 33049 | 77 / 12 | 71 / 12 | 63 / 0 |
| Decline unsupported questions | 11003 | 78 / 12 | 79 / 12 | 78 / 12 |
| Decline unsupported questions | 22037 | 62 / 0 | 81 / 12 | 54 / 0 |
| Decline unsupported questions | 33049 | 43 / 0 | 53 / 12 | 76 / 12 |

On project-record lookups, evolution averaged **+4.9 percentage points** of grounded accuracy versus the single author and **−4.9 points** versus independent search. Between-seed sample standard deviations were 15.5 and 8.4 points. On unsupported-question campaigns, the corresponding changes were **−1.7** and **+8.7** points, with sample standard deviations of 26.0 and 22.6 points. Direction changed with the seed. The campaigns ran in sequence, and later evolutionary authors could see earlier development findings. Three seeds and two priorities on one synthetic task family offer limited evidence about other workloads.

The original p95 lookup gate required a finalist to stay within both 20% and 50 ms of the literal baseline. Baseline p95 values were 0.123–0.150 ms. Finalists measured 0.173–0.525 ms. All 18 missed the relative limit, and ten also produced at least one new unsupported answer on confirmation. The measured timings cover retrieval in the staged evaluator and exclude speech. Reconsidering a sub-millisecond gate requires a separately justified, preregistered contract.

## Authoring cost and genealogy

| Strategy | Attempts | Measured | Duplicates | Qwen calls | Input tokens | Output tokens | Allocated CUDA seconds |
|---|---:|---:|---:|---:|---:|---:|---:|
| Legacy | 36 | 36 | 0 | 45 | 37,137 | 3,500 | 69.332 |
| Single author | 36 | 22 | 14 | 41 | 39,882 | 1,081 | 29.642 |
| Evolution | 36 | 36 | 0 | 42 | 42,710 | 2,444 | 52.355 |

All 128 calls had settled usage. The sum of the CUDA slots was 151.329 seconds. Hardware-active milliseconds attributable to each call were unavailable. Six campaigns preserved 294 events and 136 engineering memory entries at the time of inspection. The reported external API cost was zero.

An independent read-only audit reconstructed all 42 inherited programs from their recorded parents, compared them with the committed Git blobs and verified each Git parent edge. Every edit retained at least seven unchanged instructions. All 12 generation-two evolutionary edits copied a donor instruction, including scoring for confirmed decisions, learned corpus associations, heading, link and effective-date evidence. Thirty serial control edits also had valid lineage, including the implementations later classified as duplicates. This demonstrates executable inheritance inside the bounded retrieval language. The substantive result remains the performance of the resulting programs.

## Transfer to a fresh document layout

The transfer protocol was registered before the observer opened Qwen results. It applied 192 unseen questions to 160 fictional station notes across 32 families. Every family supplied four answerable questions and two unsupported ones. All finalists saw exactly the same panel and the same expected outcomes. The primary score required the exact top file, operative passage and provenance, or an empty response where evidence was missing.

The grader used one restricted CPU worker per distinct frozen implementation, reusing observations for byte-identical programs. Fifteen distinct Qwen-study implementations covered the baseline and all finalists. Each distinct program also repeated six queries. No model authoring was performed during transfer.

| Objective | Seed | Baseline correct / 192 | Legacy | Single author | Evolution |
|---|---:|---:|---:|---:|---:|
| Find the project record | 11003 | 96 | 64 | 96 | 64 |
| Find the project record | 22037 | 96 | 96 | 96 | 96 |
| Find the project record | 33049 | 96 | 64 | 64 | 96 |
| Decline unsupported questions | 11003 | 96 | 64 | 64 | 64 |
| Decline unsupported questions | 22037 | 96 | 96 | 64 | 96 |
| Decline unsupported questions | 33049 | 96 | 96 | 64 | 64 |

All 18 Qwen finalists grounded the 32 literal identifiers correctly and abstained on all 32 deliberately similar identifier queries. Across the other 96 answerable questions, none returned the exact required passage. Differences in the primary score came from responses to absent fields. Every evolutionary finalist either abstained on all 32 absent-field questions or answered all 32 incorrectly.

The comparison used 2,000 paired bootstrap samples of both author seeds and station families. Identical families and seeds were sampled together across arms. On the project-record objective, evolution versus the single author was **0.0 points** with a descriptive 95% interval of **−16.7 to +16.7**. Versus legacy it was **+5.6 points**, interval **0.0 to +16.7**. For the unsupported-question objective, the corresponding comparisons were **+5.6 points** (0.0 to +16.7) and **−5.6 points** (−16.7 to 0.0). The small number of seeds, highly correlated templates and six arm-pair comparisons limit these intervals. All six paired comparisons per objective are retained in the transfer receipt.

Manual examination identified an ambiguity in the alias questions. Asking “Where is the mooring record for Octant Red?” can reasonably be answered with a link. All six evolutionary finalists produced a direct link to the right record in all 192 alias observations across campaigns. They also found the correct effective-date document in all 192 date observations but returned the date line instead of the operating decision. These file and pointer counts were inspected after scoring. They explain the predetermined strict metric and do not change it. The next independent study should grade locating a record, retrieving its correct passage and answering about a genuinely absent field separately. It should use multiple distinct authoring styles per task family and keep a further unseen panel sealed.

## Reliability and calibration

The supervisor checks source, lineage, suite and protocol hashes before continuing a job. It renews active leases, fences stale writers, and persists every block of 16 development or blind assessments. An interruption can resume from the most recent committed block. It never treats partial model output as completed code. Previously submitted inference reservations remain charged or unresolved until settled. Frozen panel judgments can be replayed from reviewed evaluator source. Both the November 18 evaluator and this study's evaluator have independent allowlisted fingerprints.

Separate CPU calibration used three other seeds per objective with deterministic reference programs. The six runs contained 114 variants, including six baselines. They yielded 108 completed records, six duplicates, 42 inherited edits, six donor transfers, and 18 exact confirmation replays. No finalist qualified on both original panels. These runs verified the protocol and archival pipeline. Their reference strategies did not invoke Qwen.

## Evidence and reproduction

The Qwen-study database is the independent stage's `state/genesis/genesis.db`. The sealed transfer contract, Qwen output, separate reference calibration and full source reconstruction audit are in `state/genesis-overnight/20261119/evidence/transfer/`. The complete calibration ledger and preregistration for seeds 491, 2281 and 9027 are in the build stage at `state/overnight-evidence/reference-study/`.

| Artifact | SHA-256 |
|---|---|
| Scientific selection protocol | `64b3bbba3892cc072fa7eb475b0425fc22824fca10f10975b8fc09e5fef6507b` |
| Projected retrieval worker source manifest | `0cdd00f89f38e4285c6a65badf72257ad52b48b11dab11960af647c893bb3f12` |
| Independent evaluator source manifest | `379f8ebc402d0dfcc2caef74a113a2aeffb30b466c031fd65b77d9847ecea144` |
| Independent transfer contract | `6687d89e9596f50eced6ac7c7e49f90479d4bf1a65062d05045d5855f8aff66f` |

To reproduce CPU calibration and regrade an existing six-campaign Qwen copy using the same frozen sources, run these commands in the staged source environment. Use a fresh output location for each repeated transfer study.

```powershell
python -B -m tools.genesis_reference_study --directory state/replay/calibration --workers 2
python -B -m tools.genesis_transfer_study register --directory state/replay/transfer
python -B -m tools.genesis_transfer_study verify --scope reference --directory state/replay/transfer --db state/replay/calibration/calibration.db
python -B -m tools.genesis_transfer_study verify --scope qwen --directory state/replay/transfer --db PATH_TO_SIX_CAMPAIGN_LEDGER
```
