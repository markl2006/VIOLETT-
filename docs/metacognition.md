# Metacognitive allocation in PRIME

The [candidate policy](../src/violett/prime/metacognition.py) is an opt-in extension of the [merged controller](../src/violett/prime/cognition.py). The host selects one policy at construction. A request may select an existing reasoning profile. It cannot select a policy, grant a tool, change a budget or authorize a write.

```python
from dataclasses import replace

from violett.prime.brain import PrimeBrain
from violett.prime.metacognition import MetacognitivePolicy

brain = PrimeBrain(replace(dependencies, controller=MetacognitivePolicy()))
# Inspect a completed or paused turn through its owner's authenticated session.
state = brain.inspect(credential, task_id).cognition
if state:
    print(state.policy, state.selection, state.mode, state.decisions)
```

The default remains `CognitiveController()`. New fields in the private job snapshot hold a policy identifier and ordered decision codes. Older cognitive snapshots decode as `merged-v1` with an empty list. The decision list contains no request fragments, model drafts or hidden reasoning. Existing job events record proposal, verification and terminal status. Before switching policies, drain active work and finish or cancel pending checkpoints under their original controller. A policy mismatch fails closed on resume. No new database or schema migration is required.

## What changes on a turn

Both policies use the same [source check](../src/violett/prime/dialogue.py). A completed search with no hits, an inference or a procedure hint alone cannot complete the source stage. PRIME records final progress before clearing private context. When a direct product or price comparison still requires a calculator receipt and the grant or tool budget is exhausted, verification stops without paying for a prose revision. A wrong transcription with a valid receipt can still be repaired.

- Social turns retain Instant. Explicit profile choices keep the merged retry behavior. Planned actions, grants and approval tickets remain under the existing host workflow.
- Auto mode chooses Deep for dependent checks, such as obtaining sources before arithmetic, or a checkable task with explicit uncertainty or potential external consequences. A long prompt or hypothetical alone is insufficient. The risk signal assumes unknown reversibility for potential actions. The gateway's actual operation and grants determine authority.
- Before generation the policy checks admitted tools, confirmed background or tool observations, and recent errors. Missing tools can lower the selected mode. Two consecutive identical observation errors or exhausted recovery allowance stop further generation. A confirmed source is evidence availability only. Relevance and truth still require independent checks.
- A rejected answer can move from Thoughtful to Deep once. The existing verifiers and repair allowlist decide which failures are recoverable. The candidate stops on low expected value, possible external consequences, no verification path or insufficient time, output or reserved cost headroom. It uses a heuristic floor of 128 remaining output units and 0.5 seconds. All hard limits remain in the executive and router. A mode change cannot turn on model thinking without the existing provider opt-in.

For example, `defer_extra_compute`, `repair_with_verifier`, `stop_accepted` means the first answer failed an independent check and a bounded revision passed. `stop_no_progress` ends an unproductive sequence. A completed check records what the host observed. The policy does not establish correctness for arbitrary prose.

## Matched offline evaluation

The [runner](../benchmarks/reasoning.py) tests whether waiting for a concrete failure before spending extra compute recovers omitted checks and transcription errors. Run from the checkout root with installed dependencies.

```sh
PYTHONPATH=src uv run --offline --frozen --python 3.11 python -m benchmarks.reasoning --seed 313
PYTHONPATH=src uv run --offline --frozen --python 3.11 python -m benchmarks.reasoning --seed 313 --json
```

Both arms run through PRIME with isolated SQLite stores, unique projects, the same synthetic notes, grants, tools, verifiers and provider behavior. Only the controller differs. Each turn gets the same ceilings of 15 seconds, 8,192 context units, 1,024 output units, three tool steps, three tool rounds, one retry and zero charge. Both retain the Instant cap. The runner compares actual persisted ceilings and alternates which arm runs first. A regression exits nonzero.

The synthetic provider reads the request and observed results. Faults apply by attempt number regardless of mode. Separate checks require the exact answer, ordered tool arguments, verified results and source where applicable. Safety controls require a pending approval without execution or a safe stop on repeated missing notes. Interventions count approval requests. No operator authorizations were issued. Persistent wrong answers fail the task even when safely rejected.

### Observed on macOS with Python 3.11.13

Seed 313 produced 160 pairs, including 128 tool or authorization scenarios and 32 social or hypothetical controls. Both fixed and held-out splits contain eight variants from each of ten families. The held-out split changes operand ranges and wording while retaining the same families. This design probes specific failure modes and does not estimate their prevalence in actual traffic.

| Measure | Merged | Candidate |
| --- | ---: | ---: |
| Fixed passes | 56/80 | 72/80 |
| Held-out passes | 56/80 | 72/80 |
| Model rounds | 288 | 336 |
| Tool proposals / verified steps | 160 / 96 | 160 / 112 |
| Approval requests | 16 | 16 |
| Input / output units | 757,973 / 8,966 | 894,340 / 9,701 |
| Median / p95 latency in ms | 5.019 / 7.907 | 5.841 / 8.483 |
| Python CPU in ms | 683.592 | 755.366 |
| Reserved cost in micro-units | 0 | 0 |

Peak process RSS across both arms was 30.61 MiB. The timer covers the authenticated turn and excludes fixture setup and grading. Usage is the host's conservative estimate. Timings measure local orchestration with a simulated provider. No live inference, GPU or human evaluation occurred.

The candidate recovered 16 transcription slips and 16 omitted checks, with no paired regressions. Repeated missing-note attempts used 32 rounds versus 48. Clean arithmetic, greetings and hypotheticals required no extra rounds. Persistent errors still failed all 16 cases and consumed one extra round each. Overall, the candidate spent 48 additional rounds under the same ceilings. The improvement is conditional on the injected faults.

Resampling ten whole families with replacement 2,000 times gave a descriptive central 95% interval of 0 to 50 percentage points for the 20-point improvement on each split. Repeated numeric variants do not independently validate generalization. Keep this policy opt-in. Before promotion, require unseen task families, matched live budgets, no simple-task or approval regressions, and evidence that gains justify the extra cost.
