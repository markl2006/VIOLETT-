# Run Tests & Report

Use **Dashboard → Run Tests & Report** on the paired Mac. The Windows PC
must be awake, with the [Agent](setup-windows.md#existing-pairings) running
on its approved checkout. Reserve Ollama for Lab. This button starts local
inference on the PC. It works with both the manual Agent and the
[development manager](development-windows.md).

Lab refreshes the authenticated connection, records the Windows commit and
model identity, and runs the following stages in order. Keep Lab open for
the whole report. You can switch [modes](interface.md) and watch **Advanced → Live inspector**.

| Stage | Evidence |
| --- | --- |
| Windows compatibility | The [offline test suite](../../scripts/windows_tests.py) and three synthetic evaluations. Only counts, scores and the summary leave the PC. |
| Qwen diagnostic | Live model and device checks, memory, verified tool use and interruption probes. |
| Baseline and held-out qualification | Two seven-configuration schedules with 49 and 63 turns. Inspect task scores, failures, memory recall and multistep reasoning. Conversation quality needs human review. |
| IFEval and MMLU-Pro | Two [Phase D smoke presets](../../benchmarks/standardized/README.md). Each uses four public questions in both Bare Qwen and VIOLETT Full. Full benchmark datasets are disabled. |

## Read the report

Lab saves each result and event timeline to the existing local archive before
starting the next stage. Choose **View report** when Simple finishes, or use
**Results → Test reports** or **Advanced → History → Test reports** and select
the group by timestamp and commit. **Open run** shows the underlying experiment.
Annotations and individual exports still work. Deleting a run removes that
stage from the group.

Open **Test provenance** for the exact Windows commit, approved model tag
and digest. Lab checks the run ID, revision, settings and saved evidence
before advancing. Current Agents also check the requested revision and
digest when accepting each job. On older Agents Lab verifies the live
run’s digest from its start event. The older offline compatibility stage
has no model record and is labeled separately.

- **Offline simulations** shows passed and graded counts for Cognitive Full
  and the Reasoning candidate (seed 313), plus objective longitudinal checks.
  These use simulated providers. The Qwen diagnostic and later stages run
  separately on the PC. Open **Method** for dataset revisions. Older Agents,
  missing data and failed simulations leave their scores unavailable.
- Live benchmarks use seed 313, one repeat and 8,192 tokens of context. Qualification
  configurations have different tools and evidence. The Phase D difference
  uses only jointly graded pairs under the closed-book protocol. Smoke scores
  describe this small sample. IFEval uses strict scores here. Open Intelligence
  Landscape for loose grades and the full methodology.
- Latency is the median elapsed time of successful turns. Decode throughput is
  the median reported tokens per second for successful qualification turns.
  For Phase D it is total generated tokens divided by total measured decode
  time. Missing counters or a zero decode duration suppress that rate.
  GPU utilization is the median of available device samples before and after
  each attempt. Peak VRAM is the largest sampled total minus free memory in
  MiB. These snapshots include other processes and can miss short spikes.
  Missing measurements stay blank or show a dash.
- Regression checks select the preceding completed live experiment for the
  same suite, model tag, digest and repeats. The existing Compare and Landscape
  checks gate verdicts on matching controls. Changed schedules, prompts,
  placement, hardware or missing model fingerprints make the report verdict
  inconclusive. Qualification compares all seven configurations. Follow
  **Prior run** to inspect its evidence and Windows revision.

## Interrupted or partial reports

**Stop report** on the Dashboard or **Cancel** in Live inspector stops the
queue, even if the running job finishes before Windows receives the request.
When disconnected, **Stop report** cannot cancel the Windows job. Check
**Live inspector** after reconnecting and cancel it there if still running.
The final timeline remains available in History.

If you keep Lab open, a temporary disconnect resumes collection by event
sequence. Between stages the queue waits for the same workstation, revision,
model and most recent job. If Lab quits, the PC may finish that job. Reopen
Lab to sync it as an individual experiment. Previously grouped evidence
remains in History. New jobs never start on launch.

A failed diagnostic, changed workstation or model, missing capability, ambiguous
start, cancellation or archive error stops further submissions. An ordinary
compatibility or task failure remains visible even when independent stages
continue. If a start response is lost, check the PC and let the current run
sync before starting another report. No missing score is inferred.
