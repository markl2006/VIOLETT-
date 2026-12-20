# F0 · Architecture and evidence inventory

Baseline `05ff20d1f8675e49782aa349ed50c2f35dff2e44` merged the Phase E pilot. The following observations precede the Phase F changes.

## What actually executes

- `PrimeBrain._run` authenticates, classifies, retrieves, rechecks the plan and permissions, then either blocks, delegates through Forge or enters `_converse`. Each round checks source freshness, claims an inference slot and routes through the chosen provider. A proposal is separate from authorization in ActionGateway. The host checks pending steps and receipts. Failed or uncertain writes cannot simply be replayed.
- `MetacognitivePolicy.select/limit/before_round` budgets explicit routes, detects missing check paths and can stop stalled work. It does not itself invoke a second model. Stage counts and selected profiles do not show that a constraint was solved. The baseline calls the base class verifier statically. Existing objective checks are narrow. Repairs require a qualifying rejection and remaining budget.
- KnowledgeMemory already has owner-specific SQLite, proposed and approved notes, source relationships, conflict and validity windows, supersession, lexical and optional vector retrieval. Context construction can evict background blocks. Obsidian is a scoped read source. Learning, procedural storage and autonomous consolidation are not measured by the E assistant pilot.
- GENESIS takes scoped Forge work. The local inference slot prioritizes foreground work and can cancel a research generation in the same event loop. It is not a cross-process GPU lock. Lab's physical research worker requires exclusive hardware. Preserve both boundaries.
- Phase D qualifies the approved local model, device placement and workflow. E reuses monitored preflight, a restricted warmup, pinned settings and isolated hosts. E A/A2/B use one direct call. C and D rank already supplied notes and can use the shared JSON simulator. D may request independent review. E and F enter the real brain with no native action grants. F indexes visible notes and enables metacognition. Each outer step starts a new temporary host, repeats context construction and uses a separate JSON operation loop. This cannot establish cross-session retention. The ordinary action gateway does not execute the pilot operations.
- The Windows worker emits restricted events. Agent validates the schedule, probes and summary, then journals results. Tauri checks archive imports and reopens validated runs. The React views currently bind exactly two E presets. Updates, pairing, diagnostic tests and the six-stage report are separate pathways.

## Read-only Phase E investigation

Inspected the local Lab archive's completed, restricted assistant pilot for this revision, generator assistant-v1 and scorer verified-v1. No responses, task keys or user data are reproduced here. Counts are observations from 902 development trials.

| Observation | Interpretation and discriminating check |
| --- | --- |
| All 17 missing usage rows were planning tasks with budget_exceeded and null final call counts. D had four second calls, C one first call, Core five first calls and Full seven first calls. | TrialMeter records an attempt before the provider yields Finish. Ollama can reject oversized visible output or a length finish before yielding usage, and the E meter can reject a finish before recording it. E collapses several limit errors. The redacted archive cannot identify which check fired. Capture per-attempt counters before rejection, retain the specific termination code and count partial bytes independently. |
| 114 of 140 planning rows violated constraints, 17 hit budgets, eight passed and one stopped early. Full had 13 violations and seven exhausted budgets. | Planning here requires a feasible schedule, not a fluent outline. No operations were recorded on these tasks. Test general public constraints and objective feasibility independently of the scorer. |
| Only 12 of 80 tool rows passed. 46 incomplete plans, 17 early terminations, four wrong answers and one execution failure. Full proposed zero recorded operations in 13 of 20 rows. | E requires a strict operation envelope. Absence of a parsed operation cannot distinguish malformed text from a premature answer. Separate parsing, selection, argument checks, receipt verification and terminal state in F. |
| Full recorded metacognition and planning stages on 140 rows, verification on 133, context sources on 46, no recorded repairs. All 140 continuity rows passed. | Invocation alone is weak evidence. Test actual feature removal and persistent sessions. Supplied-history success is a ceiling on this template. |
| The Full comparable rate trailed D by 6.67 points and the interval crossed zero. Integrity did not pass. | No improvement conclusion. Keep integrity and missingness separate. Require paired evidence, adequate A/A precision and actual device data. |

## Implementation order and baseline lock

1. Freeze E in place, including its existing eligibility, seeds, prompts, reports and inference defaults. Add independent F versions and redacted attempt records. Exercise failures, partial usage, controls, uncertainty, pairing and deterministic scorers before changing PRIME.
2. Add opt-in cognitive execution with public constraints and bounded repair, then reuse the approved memory lifecycle across fresh synthetic sessions. No real grants in evaluation.
3. Validate task diversity, leakage, boundaries and standalone reference solutions before exposing any F job. Keep development separate from validation and final custody.
4. Add a negotiated development-only Agent contract, Mac validation and Lab controls. Reopen historical reports and exercise updater, authorization and cancellation regressions.
5. Record measured software outcomes, costs and gaps. Leave physical trials and final evidence to separate approval.
