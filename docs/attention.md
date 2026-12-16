# Event-driven attention benchmark

The [attention policy](../src/violett/prime/attention.py) chooses one offered action, defers work or stays idle. A decision has no dispatch authority. The [offline benchmark](../benchmarks/attention.py) exercises the production selector against three simple schedulers with the same offers and budgets. It creates no persistent jobs, sends no requests and invokes no model.

```sh
PYTHONPATH=src uv run --frozen --python 3.11 python -m benchmarks.attention --seed 263 --json
PYTHONPATH=src uv run --frozen --python 3.11 python -m unittest discover -s tests -p 'test_attention_benchmark.py' -v
```

## Experiment design

The hypothesis is that using noisy estimates of goal value, evidence gaps, urgency, progress and cost increases realized net benefit over an arrival queue. Each seeded batch contains ten shuffled events.

- Six events offer four competing tasks each, with at least two ready. Five use mixed values and one deliberately makes every action cost more than it can earn. Each policy gets one action slot and up to ten credits per event. Unused capacity expires.
- Four controls cover an empty queue, unmet dependencies, a busy or quiet period, and an interactive request during background work. They check IDLE, DEFER and RESPOND separately from utility. The CLI fails if any policy violates a control. A dispatch outside the available offers or spending limit aborts scoring.

Every scheduler sees the same queues. FIFO takes the oldest ready offer. The fixed schedule rotates through retrieval, verification, investigation, experiment, consolidation and approval, one category per tick. It falls back to FIFO when the scheduled category is unavailable. The random policy samples a ready offer using its own seeded stream. All three baselines dispatch whenever eligible. The production selector can also abstain when the highest estimated benefit is nonpositive.

The simulation draws potential outcomes **before selection** with a separate random stream. Forecast errors of up to 0.16 on the normalized scale obscure actual task characteristics. Two independent draws determine whether a task would succeed and yield new evidence. Only an outcome that satisfies both earns the task's reward, plus a 50% bonus rounded down if due immediately. Every attempt pays the true cost, even on failure. Idle earns and spends zero. Net benefit is earned credits minus cost. The scorer never uses the selector's ranking formula or reported score. Regret measures the gap from the best available result in hindsight, including idling. A simulated approval request represents an interruption and confers no permission.

## Results for seed 263

All policies passed 96 controls. The remaining 144 events determined utility. The dataset digest is `70841fc4f258d0a85cfeb468139e00b1a9e04cd54d54285c77a6f345b8adc2cf`.

| Policy | Attempts | Productive | Idle | Approval requests | Credits spent | Net benefit |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Attention | 117 | 55 | 27 | 22 | 547 | 872 |
| FIFO | 144 | 56 | 0 | 32 | 854 | 190 |
| Fixed schedule | 144 | 50 | 0 | 27 | 823 | 141 |
| Seeded random | 144 | 52 | 0 | 26 | 866 | −48 |

Attention made one fewer productive attempt than FIFO and earned more net credits. It lost to FIFO on 34 events, won on 74 and tied on 36. In 26 of its 27 idle events no ready action would have earned positive net credits. The hindsight optimum was 1,744 credits across the discretionary events.

| Paired comparison | Gain per discretionary event | Approximate 95% interval |
| --- | ---: | ---: |
| Attention versus FIFO | 4.736 | [2.318, 7.154] |
| Attention versus fixed schedule | 5.076 | [2.822, 7.331] |
| Attention versus seeded random | 6.389 | [4.421, 8.357] |

Intervals use the 24 paired batch means and a two-sided Student t multiplier with 23 degrees of freedom. Each interval describes a single comparison. They do not correct for multiple comparisons. The JSON report includes full-harness elapsed time, action counts, regressions and opportunity costs. Repetition with an identical seed measures timing variability only.

These are synthetic utility credits. Calibrated forecasts and deliberately expensive queues favor a policy that can abstain. The benchmark isolates one-step choices and cannot establish real user benefit, backlog fairness, long-term goal completion or the quality of future model-generated estimates. A next experiment should compare against an abstaining FIFO policy under miscalibrated costs and persistent queue pressure.
