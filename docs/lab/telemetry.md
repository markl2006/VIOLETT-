# Reading a Lab trace

Start with the run status, approved commit, model digest, configuration and seed. Check
the environment events for the actual server version, GPU, driver and placement. Open
a task to see the prompt, model rounds, tool checks and grading in order. A diagnostic
can stop at the first failed check. A qualification can finish its schedule with failed
turns or wrong answers. Read the status and scores separately.

The [v1 protocol](protocol.md) assigns increasing sequence numbers per run. Use these
for order and replay. UTC records when the agent journaled an event. Latencies come
from monotonic timers in the benchmark or durations reported by Ollama. Subtracting
UI timestamps would include transport and polling delays.

## What the events establish

| Event | Interpretation |
| --- | --- |
| `run_started`, `run_completed` | The scheduler accepted a run and later recorded its terminal status. A cancelled or interrupted run can end without a complete report. |
| `model_identity`, `environment_validated` | Installed tag, approved SHA-256, model metadata and the initial hardware checks. Full diagnostic success also requires subsequent checks around inference. |
| `task_started` | A task, arm and repeat began. The qualification marks warmup, idle and interruption probes with `scored=false`. Main trials include conversations reserved for review. |
| `profile_selected` | Active cognitive mode, policy, host plan stage count where available and number of repairs so far. A later model round can select a different mode. |
| `prompt_submitted`, `generation_started` | A model adapter attempt began with the indicated budget, tool menu and releasable input. Preflight can still fail before the model receives a request. |
| `generation_completed` | A validated provider finish for one round. A tool proposal or a rejected answer can precede another generation. An interrupted stream can lack this event entirely. |
| `tool_proposed`, `tool_executed`, `tool_verified` | Separate observations of a parsed proposal, actual invocation and independent result check. A schema rejection can prevent invocation. A failed invocation can prevent verification. |
| `response` | The final visible reply released by the successful turn, subject to the release rules below. The evaluator can still reject it. |
| `resources`, `system_sample` | A benchmark checkpoint and an independent periodic Windows sample, respectively. |
| `evaluation`, `error`, `task_completed` | Applicable checks, public failure codes and per-turn costs. A worker terminated mid-task may leave only partial events. |
| `compatibility_progress` | Progress through Windows unit tests. The launcher summary determines the result. This suite performs no live inference. |

For a task, group by `arm`, `repeat` and `task`. Within it use `lane` and
`model_round` to distinguish the foreground request from a streaming background
request in cancellation probes. Inspect [tool diagnostics](../qwen-tool-verification.md)
and the [qualification criteria](../qualification.md) alongside the events.
`failure_source` identifies the observed failure class, such as a missing retrieval,
a tool exception, a model answer mismatch, an evaluator exception or a runtime
failure. This classification alone cannot prove the underlying cause.

## Timing and context

- **Task latency** runs from the benchmark turn timer through the reply, including
  any model rounds and tool workflow. Setup, external hardware checkpoints and the
  benchmark grader are outside that timer. Trace delivery and other instrumentation
  can add overhead. Compare runs using the same capture settings.
- **First token** measures the first validated nonempty assistant text chunk in any
  round. Tool-only output has no such timestamp. **First visible** measures the
  first answer delta released by PRIME after its checks. Bare Qwen uses the first
  text chunk for both. Neither includes Mac display latency.
- **Generation elapsed** covers the client adapter, including preflight and
  streaming. Server total, load, prompt evaluation and decoding durations come
  directly from Ollama when supplied. They may overlap. All `_ns` values are
  nanoseconds. Missing values stay unknown.
- **Retrieval** includes host context assembly. **Tools** sums time inside the
  synthetic tool handlers, including note lookups. **Verification** adds the
  independent tool result checks and host answer checks. The benchmark evaluator
  is separate. PRIME plans and checks answers in host code. The plan stage count
  describes observable requirements and carries no model reasoning text.
- **Cancellation** reports foreground turn timing separately from the full overlap
  probe's `workflow_ns`, which includes background startup, interruption and cleanup.
  `background_first_token_ns` comes from the background stream. The checks establish
  cancellation of the client job and release of scheduler slots. GPU activity can
  persist. A manual cancellation stops the worker and need not yield final usage.
- **Context** distinguishes the model metadata limit, configured window, observed
  loaded window and host input budget after output reservation. Only a successful
  matching live diagnostic qualifies the tested setting. A larger advertised
  limit supplies no evidence of local capacity. Ollama truncation and shifting
  are disabled. `evicted_blocks` counts background blocks dropped to fit that
  model round after initial context selection. It excludes initial omissions
  and excerpt compression. Input bounds include conservative framing allowances.
  Background and tool-result bytes are UTF-8 content lengths.
- **Usage** sums server-reported input and output tokens across the task. Peak
  context is the largest single round's input plus output. Intermediate usage
  sums all rounds before the last. Repair usage counts the first model round
  after each explicit host answer repair. These subsets can overlap. A missing
  finish or missing count leaves the affected aggregate unknown. Ollama provides
  no separate token attribution here for planning instructions, verification,
  retrieved memory, tool results or internal reasoning. Keep byte counts separate.

## Checking one qualification

Use main trials only (`task_completed` with `scored=true`). Match arm, repeat
and task to the JSON rows in order. Compare status, error and elapsed nanoseconds.
For the dashboard median, sort successful elapsed times, average the middle
pair when needed and divide by 1,000,000 for milliseconds. Correct answers use
only rows with an explicit `answer_correct` grade. Evaluation misses count a
successful turn once across all applicable checks, including unsupported claims.

For each task, compare completed generations with attempted rounds. Sum supplied
input and output counts separately, then check the maximum single-round sum
divided by the configured window against `max_context_fraction`. Missing usage
can make the total and peak unknown. Count actual `tool_executed` events separately
from `tool_verified` events with `verified=true`. The latter match `verified_calls`.
Compare both `resources` checkpoints with each row's GPU and provider snapshots.
Device use is total minus free MiB. Ollama model allocation is in bytes. A missing
utilization reading stays unknown. A measured zero is a real sample.

## Comparing configurations

In Experiments the measured efficiency table uses captured main trials for each
arm, with optional task and initial residency filters. Residency is the latest
verified pre-turn observation. For diagnostics it can be the previous checkpoint.
Qualification warms the model before its paired block. To study cold starts,
compare the diagnostic's first request after observed natural unload with its
warm request. Avoid grouping a loaded model at another context with a cold start.

An automated pass requires all applicable checks, including the absence of flagged
unsupported or incorrect claims. A conversation awaiting human review contributes
no automatic pass. A failed tool-selection check can still record a miss.
The pass denominator counts explicit true and false outcomes. Review attempts and
runtime failures separately. Per-pass costs divide the selected turns' total
work, including failed and review turns, by automatic passes. Passes per thousand
tokens uses the same workload. Unnecessary calls count actual invocations on tasks
that expect no tools, divided by all invocations. This conservative measure cannot
identify every redundant call in a valid multi-step workflow.

Latency distributions use successful runtime turns with observed timings. The
median averages the middle pair for even samples. Nearest-rank p95 and p99 require
at least 20 and 100 observations respectively. Many Phase B blocks are too small
for either. A missing denominator or an incomplete cost measurement leaves the
corresponding estimate unavailable. Tool access and available evidence vary by
arm. Compare matched tasks and trials before drawing conclusions.

The [Windows sampler](../../services/lab-agent/lab_agent/probes.py) waits three
seconds between probe cycles. The interval also includes the probes' own runtime.
CPU use comes from the change in system CPU times. RAM and NVIDIA readings cover
the machine and device, including background activity. Ollama reports its model
allocation and placement separately. Samples can miss spikes and cannot attribute
contention to an individual process. GPU kernel time and GPU seconds per pass
remain unmeasured. A server duration or sampled utilization cannot substitute for
a GPU profiler.

## Release boundaries

The [trace producer](../../benchmarks/lab_trace.py) observes only synthetic
benchmark tasks. It can release the actual diagnostic and baseline request,
selected background and prior visible messages, and a validated final reply.
It omits system instructions, rejected drafts, hidden output, raw frames,
credentials, private identifiers and evaluator answer keys. The [tool
observer](../../benchmarks/lab_tools.py) releases arguments only after schema
validation and only for allowlisted fixture values. Project board contents and
unverified results stay private. A text filter also withholds common credential
patterns. Treat all generated prose as untrusted and keep reports private.

Remote held-out runs suppress prompt and context text, replies, tool values and
conversation review text, including during probes. Their summaries count only
reviewable material actually released. Use the separate authorized offline
[blind review workflow](../qualification.md) when needed. Historical imports
retain their original gaps. Lab never reconstructs a trace from current code.
