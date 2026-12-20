# Phase F technical report

**Software validation passed on macOS. Physical validation remains open.** This branch makes the new cognitive policy explicitly selectable, leaves the default production behavior in place, and gives Lab a separate development experiment. No physical RTX 5080, live Qwen, independent human ratings or held-out measurements were obtained. No improvement in assistant intelligence can be inferred.

## Evidence and decisions by stage

| Stage | Baseline and intervention | Measured software evidence | Cost, limitations and regression risk |
| --- | --- | --- | --- |
| F0 | Phase E conflated resource limits and some missing model counters. Trace the stored observations and actual call path first. | All 17 unknown usage observations were planning failures with a budget stop. The exact provider-level cause cannot be recovered. [Audit](PHASE_F_AUDIT.md) | Historical evidence stays unchanged. Future diagnostics cannot retroactively identify the failed check. |
| F1 | Observe numeric done-frame counters before rejection. Separate absent usage from unknown outcomes. Reuse paired, clustered statistics. | Tests cover disconnection, length limits, invalid counters, double charging, tampered receipts, and A/A controls with wide, biased, narrow and degenerate intervals. | One bounded entry per attempted call. Optional server timing may be absent. The byte guard can end long answers early. |
| F2 | Replace static verification dispatch with an opt-in host policy. Route by public constraints, check plans, limit repair and verify simulated effects. | All eight ablations disable an observed path. The readback control initially failed all four calendar levels. Allowing a read after a confirmed mutation fixed those failures. Repeated writes, uncertain execution and immediate duplicate reads remain blocked. | A second judgment can reverse a correct draft. Tests retain this negative example. Search has a node ceiling and cannot certify an optimum when truncated. |
| F3 | Replace supplied-history-only continuity measurement with scoped, reopened synthetic knowledge stores. Review and rank authorized candidates. | All 44 memory and longitudinal scenarios exercised real persistence in the two scripted conditions. Checks include temporal validity, coexisting claims, replacement, retirement, rejected events and delayed application. | Store setup and retrieval consume time in each trial. Selection uses supplied candidate metadata. A perfect scripted response says nothing about autonomous extraction quality. |
| F4 | Compare strong baselines and PRIME on a new, versioned workload with independent objectives. | 140 development and 140 validation tasks passed construction checks across eight families and four levels. Exact overlap scan found no duplicates across partitions. The 280 answer-supplied C/F trials passed. | The templates share structure. Simulated workflows cannot establish transfer to new tools or real accounts. |
| F5 | Add five opt-in Lab presets, controlled interventions, trial progress, uncertainty, cost and diagnostic views to the existing archive. | The Windows contract fixture rejected revision drift, private fields, reordered trials and forged summaries. Rust reopened Quick Check, memory ablation and planning profiles plus both historical E presets. History and cancellation tests retain prior IDs. | Method drift requires a versioned reader. Full traces cost more than summary depth. Connection recovery reattaches to the journal. |
| F6 | Keep GENESIS proposals review-only and isolate registered studies from pilots. Validate release safety. | Negative controls reject invalid evidence. PRIME preemption cancels a research stream and records interruption. Study fixtures distinguish positive, negative, equivalent, inconclusive and withheld outcomes. | Resource priority applies to the shared inference scheduler. Separate Windows research still requires exclusive hardware. GENESIS cannot deploy or merge. |

## Measured software controls

- The positive control used scripted operation sequences and reference answers in fresh synthetic environments. C and F each reached 140 of 140 expected outcomes with 57 operations apiece. C made 197 simulated model calls and F made 202. Five additional calls on this fixture show why extra deliberation must justify its cost. There was no model inference in this measurement.
- The broken-response control used the existing diagnostic HTTP fixture throughout a two-repeat full practical schedule. It produced **1,528 trials, 2,088 attempted calls and 3,067 captured events**. The complete redacted report passed Agent schedule, probe and summary checks. The all-constant outcomes failed A/A equivalence as intended. The in-memory Windows envelope in contract tests simulates transport only.
- The desktop suite exposed a loading race in a legacy Phase B test under concurrent load. The assertion now waits for the same completed status after asynchronous health and archive loading. No status check was removed.

## Final local checks

| Check | Result |
| --- | --- |
| Python 3.12.13 full discovery | 608 discovered, 605 passed, 3 platform skips for Windows shared sockets, Job Objects and the worker gate |
| Python 3.11.13 Phase F discovery | 69 passed |
| Rust including ignored contract tests | 49 passed, including Python wire replay, legacy archives, updater and restart checks |
| React and TypeScript | 166 tests in 17 suites passed. Type checking and production frontend build passed. |
| Static and packaging checks | Ruff on the new Python implementation and tests, Cargo formatting, Clippy with warnings denied, diff whitespace and unsigned debug macOS app build passed. |

The platform matrices are defined in [PRIME CI](../../.github/workflows/prime.yml) and [Lab CI](../../.github/workflows/lab.yml). Hosted cross-platform checks are separate from these local results. Real Windows process containment, Tailscale reconnection, paired updates and hardware throughput still require physical acceptance.

## Reproduction and next decision

Use a clean checkout with the locked Python dependencies and the [desktop test commands](../lab/testing.md#automated-checks). Focused checks from the repository root follow.

```sh
PYTHONPATH=src .venv/bin/python -B -m unittest discover -s tests -p 'test_phase_f*.py'
PYTHONPATH=src .venv/bin/python -B -m unittest discover -s tests -p 'test_lab_agent_phase_f.py'
cargo test --manifest-path apps/lab/src-tauri/Cargo.toml --locked phase_f -- --include-ignored
```

After approval and merge, use the [paired update and Quick Check guide](../lab/phase-f.md). Record actual missingness, integrity, failure distribution, provider counters and device measurements before scaling up. Then compare Full against D, Core and the individual interventions under the [registered decision rules](../specifications/PHASE_F_EVALUATION.md). Review precision, effect size and regression risk before any independent evaluation. The default controller remains available without migrating user data.
