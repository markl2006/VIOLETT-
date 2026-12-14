# Sharing the RTX 5080 between Prime and Genesis

Prime and Genesis use one warm Qwen3-4B-Instruct-2507 Q4_K_M instance in the hub. Two experimental workers can evaluate independent candidate programs. At most one request uses Qwen at any time. Each candidate has its own implementation, lineage, evaluation process and persisted experiment state. The weights stay loaded across candidates.

## How work moves

| Activity observed by the host | Qwen admission | Candidate evaluation |
| --- | --- | --- |
| Idle PC with fresh resource readings | Allow bounded research generation with 96-token prefill slices | Up to two workers |
| Wake, speech, typed request or local routing | Return the shared model to Prime | Up to one worker |
| Local inference, speech recognition or synthesis | Reserve local inference for Prime | Up to one worker |
| Open voice session between utterances | Allow 32-token research slices while recent latency permits | Up to one worker |
| Prime waiting for an external provider | Allow 32-token slices when the waiting turn owns its delegation and other local turns are clear | Up to one worker |
| Recovery after recent foreground work | Use 32-token slices during the two-second recovery period | Up to one worker |
| Competing GPU application, thermal limit or low VRAM | Hold new GPU work and return running work at its next checkpoint | Up to one worker |
| Missing GPU readings | Wait for fresh GPU telemetry | Up to two workers if CPU, storage and RAM are healthy |
| Missing or critically low host resources | Pause new work and planning | Zero workers |

Waking, typing or speaking requests foreground priority immediately and reserves the GPU for at least 800 ms. When Prime requests the occupied slot, Genesis polls between synchronized prefill batches and between generated tokens. It records work already performed and returns the slot. A research retry uses the same approved experiment and its last committed checkpoint. Replay of a partly constructed answer consumes another bounded inference allowance. A committed candidate or evaluation can resume without regenerating it.

The scheduler temporarily suppresses opportunistic GPU admission for 15 seconds after an interactive queue delay above 100 ms. It also backs off when at least eight background-free turns and four recent-research turns show the latter p95 exceeding the former p95 by over 10%. These conversational samples differ in length, so a matched synthetic benchmark measures causal impact separately.

### Repeated interruptions during prompt processing

In the four completed groups of the 20-layer matched study, each active condition started 80 local research calls during closely spaced voice turns. Every call returned before generating an output token. Moderate research spent 52.1 seconds in native inference and intensive research spent 53.4 seconds. The separate eight-turn persistent conversation interrupted all 14 calls, which consumed 8.5 seconds. These totals include resource-driven returns. The admission record distinguishes a foreground claim from GPU or CPU pressure and operator cancellation.

The staged policy tracks a loss when an admitted research call finishes a real prompt batch, returns during prompt processing for an observed Prime claim or interactive admission change, and generates zero tokens. Two losses within 45 seconds defer GPU retries for up to 12 seconds. Subsequent adjacent losses raise the cap to 24 and then 30 seconds. Six seconds without a speech, typing or local processing event reopen the lane earlier, including on an idle open voice connection. A verified external reasoning wait also allows an early retry when existing resource and latency checks permit it. CPU worker capacity follows the usual activity and resource rules. Prime retains immediate access.

A completed generation with text and output tokens clears the sequence. Canceled work, model faults, a deadline, external contention and low resource readings do not start a cooldown. Prompt and generated tokens keep their usual cost accounting. A partial answer cannot settle a successful experiment. The scheduler exposes aggregate displaced-prefill and cooldown counts and seconds remaining. It stores no prompt or reply for this decision. Durations are fixed engineering settings for this single-context backend. A fresh hardware comparison measures their effect on wasted work and voice latency.

## Capacity and interference

Resource admission requires fresh counters within eight seconds, at least 3,000 MiB of free VRAM, a GPU under 80 °C, at least 2,048 MiB of available RAM, at least 1,024 MiB of free disk and less than 10,240 MiB of Genesis-owned artifacts. CPU utilization at 90% limits worker count. At 98%, new work pauses. Each campaign and arm also has a time and token budget. Restricted Windows evaluation children run below normal process priority.

Whole-device GPU activity includes video, graphics and other applications. The host reads aggregate per-engine Windows counters for its own process and the rest of the device. A competing process group occupying at least 75% of an engine defers GPU research for two seconds. When process-split rates are unavailable, the scheduler detects whole-device contention using samples taken outside local inference. The fallback has lower sensitivity to simultaneous loads. GPU clocking, power, thermal and security settings remain under the user's usual controls. [Windows PDH wildcard reads](https://learn.microsoft.com/en-us/windows/win32/api/pdh/nf-pdh-pdhgetformattedcounterarrayw)

## What the installed backend supports

The installed llama-cpp-python 0.3.37 high-level generator maintains its own sampler, token history and mutable context. The native library has multi-sequence batching primitives. The current high-level text generator exposes a single active stream. Replacing this path with a multi-sequence server would require a separate compatibility and performance study for Prime's interactive contexts.

The installed binding checks ordinary stopping criteria during generation, after prompt evaluation. A long uninterrupted prompt previously held the lock during this initial work. Genesis now explicitly fills the context in bounded batches and synchronizes the native backend after each. The binding recognizes the exact token sequence and valid logits from that live prefill. It can sample without repeating the full prompt. A host cannot interrupt an executing GPU kernel or a cold model constructor through this binding. The native abort callback is documented for CPU evaluation. A cold startup and a warm handoff therefore have separate measurement records.

The hardware-placement observer captures the number of layers offloaded plus the CUDA model-buffer allocation from the native constructor. It retains only these numbers and restores the previous logger. A call reports CUDA slot milliseconds only when both signals verify actual CUDA placement. CUDA slot wall time measures occupied model capacity. The physically active GPU milliseconds of a single call require separate instrumentation and remain unmeasured.

## Reading the evidence

The local dashboard snapshot includes active and queued lanes, recent voice p50/p95/p99, actual ASR time, first local model token, first synthesized PCM, prefill slices, foreground reclaim, return reasons, utilization, headroom and the latest state transitions. The browser clock measures the interval to scheduled audible output. First PCM measures synthesis inside the host. TTFT applies to the local text model path. A metric with zero observations appears with null percentiles.

The local endpoint `GET /api/genesis/compute/history?limit=120` returns newest-first de-identified observations. Each observation includes a boot identifier, timestamp and transient activity changes since the last record. An explicit count records any transitions lost from the bounded in-memory queue. Active samples occur roughly once per second. Unchanged idle observations occur roughly once per minute. Seven days of detailed observations remain available. Persistent scientific receipts, checkpoints and strategy costs are recorded separately in the research ledger. A disk-space emergency curtails new records and halts planning.

The staging harness calls `run_prefill_trials(warm_model, external_busy, repeats=5, prompt_tokens=1536)` on the disposable authenticated host. A fixed synthetic input and randomized matched blocks compare completion-boundary handoff, 96-token slices and 32-token slices. It measures elapsed synchronized prefill, processed tokens, real foreground queue time and actual request overlap. Samples that missed the foreground overlap do not contribute to handoff quantiles. The benchmark defers on live foreground activity, resource contention or missing headroom. It does not load a second model.

Run the deterministic regression checks in the staged checkout using `python -B -m tools.genesis_regression tests/test_genesis_compute.py tests/test_genesis_foundation.py tests/test_feature_lab_integration.py tests/test_genesis_campaign.py`. The 19 November run passed all 40 tests in 14.28 seconds with zero production-data or external-network guard violations. The one reported warning concerned pytest's already-imported anyio plugin. On the same Windows host, three passive PDH reads took 0.64, 3.49 and 2.59 ms. The first primed the counters. The next two observed 1.10% and 1.60% peak activity from other processes. These reads verified availability of the desktop counters. The staged hardware campaign supplies the Qwen throughput and voice-impact measurements.

## Measured prefill handoff

The staged RTX 5080 completed five randomized blocks on a 1,536-token fictional input. Each method had five uninterrupted throughput measurements and five verified overlapping foreground requests. The external supervisor made 44 read-only production-idleness checks during the run.

| Handoff opportunity | Idle prefill tokens/s | Foreground queue p50 | Foreground queue p95 | Foreground queue p99 |
| --- | ---: | ---: | ---: | ---: |
| After the entire prompt | 7,880.9 | 175.397 ms | 191.448 ms | 191.448 ms |
| Every 96 tokens | 5,473.5 | 3.079 ms | 13.283 ms | 13.283 ms |
| Every 32 tokens | 3,016.1 | 3.798 ms | 8.246 ms | 8.246 ms |

At 96 tokens, the measured worst handoff fell by 178.165 ms and idle prefill throughput fell by 30.5% relative to completion-boundary scheduling. Each p95 and p99 here is the maximum of five observations. This benchmark characterizes handoff on a warm model. A separate voice experiment measures end-to-end latency. [Machine-readable staged receipt](path/to/VIOLETT/state/genesis-overnight/20261119/evidence/prefill-01/result.json)

## Guard and recovery verification

The commissioning supervisor polls the live hub's lightweight idle endpoint on its own thread. A delayed device counter cannot block this check. Every 250 ms it begins another check after the prior reply, with an 850 ms request timeout. The new hub supplies an instance identifier and activity revision to catch short foreground events between polls. Older hubs supply only an idle flag, so short requests can fall between observations. A lost connection, revision change or observed foreground work stops the disposable host. A Windows kill-on-close job ties the staged process tree to its external supervisor, including when the supervisor exits unexpectedly.

The staging-host file guard checks the decoded, resolved SQLite filename before opening a database. It allows its own independent fixture database files, local read-only exports and in-memory databases. Python-level writes go to its owned state, including its temporary directory. The restricted retrieval worker remains a separate process with its own resources and reviewed operations. The Python audit hook supervises the trusted host's operations. Native libraries or external executables require their own containment controls.

Cold voice session construction runs outside the event loop and serializes singleton initialization. Speech recognition and enrolled-speaker verification keep their foreground reservations until the native thread returns, including when the requesting coroutine is cancelled. A failed background model load leaves Prime's configured fallback choice to Prime. Research backs off 30 seconds after its first model allocation failure, increasing to five minutes for repeated failures. A native out-of-memory failure after admission clears the partial inference context and requeues the candidate. The ledger retains its unresolved cost reservation until separate evidence can settle it.

The disposable hardware twin shares physical VRAM with the live assistant. The ASR precision and device are release-evidence fields. Compare spoken-latency conditions within the same ASR profile and record the production profile separately. Microbenchmarks of Qwen prefill do not measure speech recognition, speaker verification, a human microphone, or loudspeaker acoustics.

The full legacy regression suite includes real CUDA Whisper and Qwen initialization and a voice round trip in `tests/test_local_s2s.py`. An early overlapping regression reached its assertions while the disposable voice benchmark was active. A sudden 3.65 GB whole-device allocation and subsequent automatic stop coincided with this run. That excerpt cannot establish how much VRAM Genesis alone used. The commissioning supervisor and regression runner now hold the same exclusive Windows named object. The test child inherits that object and keeps the reservation alive across parent exit. Independent tests verified competing process refusal, cross-thread handle closure, and parent-to-child lifetime with isolated object names.

Device samples can include plausible WDDM dedicated memory for the staged hub and other clients. During commissioning, Windows returned approximately 522,000 MiB summed across other clients on this 16,303 MiB device. The collector drops implausible values and sets `pdh_other_dedicated_rejected`. When the staged hub has a plausible reported value, `device_used_minus_hub_mib_estimate` includes every other source of occupied device memory, including driver overhead. Physical device counters continue to govern admission. [Microsoft's guidance on incorrect per-process GPU memory counters](https://learn.microsoft.com/en-us/troubleshoot/windows-client/performance/gpu-process-memory-counters-report-wrong-value)
