# PRIME conversation engine

This document describes the baseline merged in PR #4. See [Cognitive Engine V1](cognitive-engine.md) for the current profiles, opt-in thinking controls, reviewed knowledge, ablations and recovery behavior.

## Design review

At `e594af3`, PRIME had a single proposal slot. The planner had to predict a complete tool call from the user's wording. The model could echo that call or stream an answer. Verified outputs ended the turn. A string representation of recent exchanges lost the boundary between a tool observation and a speaker.

The archived IRIS and VIOLETT terminal loops in `ask_iris` returned tool results to Claude and requested another generation. The 1.0 speech path in `LocalS2SSession._execute_cognitive_turn` screened history and stopped fallback once text was visible. The new design restores continuation and preserves the newer access gateway, per-account work board and replay rules. See [the legacy comparison](legacy-brain.md) for the original call paths.

## Execution flow

```text
PrimeBrain → authenticate → load private turn and context
    │
    ├─ explicit skill or command → trusted workflow
    ├─ scoped Forge request → delegated receipt only
    └─ conversation → ModelRouter → provider stream
            ↑                             │
            │                  complete generation
            │                     ├─ answer → check evidence → final event
            │                     └─ structured proposals
            │                               ↓
            │                 validate → ActionGateway → review if needed
            │                               ↓
            └── paired tool messages ← verify result and checkpoint

SQLite stores the account-local turn, approvals, action receipts and metrics.
```

Keep one executive and one tool dispatch path. Model responses cannot change the authenticated principal, active project, grants, budgets, approval state or verified evidence. Treat a broken stream as incomplete. Hold every proposal until generation ends. Persist an intent to dispatch before invoking a handler, then checkpoint its verified outcome before asking the model to continue.

## How one turn works

1. The host authenticates a credential and creates an account-local job. The request selects a conversation and project inside that account. The planner recognizes developer commands, reviewed skills, unsupported workflows and scoped research or engineering handoffs. Ordinary questions and open-ended requests enter the same conversation loop.
2. Context assembly reserves the system policy, task metadata, current request and active tool pairs. It adds pending work, confirmed memory and corrections, recent exchanges, other source records and older exchanges as space permits. Only complete turns can be evicted. If the active exchange alone is too large, the turn stops with `context_limit`.
3. The model sees role-tagged messages and only granted function schemas. The host keeps session identity, review tickets and resource limits outside model control. Source records have explicit untrusted labels. The system style comes from `BrainDependencies.personality`. It contains no account-specific profile.
4. The router pins the provider that produced the first generation. A tool-capable adapter must produce a clean stop. PRIME discards provisional narration that accompanies a proposed action. It never interprets prose as an instruction to execute a function.
5. PRIME validates the batch, checks grants and arguments, and obtains review for each model-selected side effect. It records a stable dispatch ID before invoking the handler. The handler's independent verifier must accept the result. The gateway returns a controlled error for recoverable failures. The model can try a different approach.
6. The host checkpoints each observation and sends the whole assistant call batch followed by its named tool results in original order. The receipt, source references, budget usage and approval status survive a restart. A resumed turn consumes pending steps before generating again.
7. On a text answer, the host checks completion and applicable evidence contracts before releasing deltas. The final response and verified steps feed a per-account experience record. The host never promotes a proposed skill or edits the vault on this basis.

The default ceiling is four tool batches and four total steps, with a final generation allowed after the last tool. Time, output and provider reservations accumulate across rounds and resumes. Paused review time is excluded. The host caps input per generation and reserves output space within a single configured local model's window. Each tool has its own timeout. Identical proposals stop the turn. See the [host API](prime.md#host-api) for pause, cancellation and shutdown.

## Model transport and trust

The [Ollama adapter](../src/violett/prime/ollama.py) uses [native chat](https://docs.ollama.com/api/chat), [streaming JSON](https://docs.ollama.com/api/streaming) and [structured function calls](https://docs.ollama.com/capabilities/tool-calling). It checks local metadata before sending conversation data, requests thinking off and ignores private reasoning fields. A clean end of stream must follow the final stop record. A malformed frame, duplicate key, invalid call, [in-stream error](https://docs.ollama.com/api/errors), disconnect or length stop prevents dispatch. Calls are never built by concatenating fragments of prose.

Provider tokens arrive asynchronously. PRIME buffers user-facing text until the final generation passes its checks. This adds time to the first visible word and avoids displaying discarded plans or a partial answer from a broken connection. The demo measures first visible response and total turn time. Where the server reports counts, `job.metrics` records them along with the number of reported generations. Otherwise it uses conservative byte estimates.

The [Windows guide](windows-ollama.md) covers endpoint restrictions, an authenticated tailnet gateway, model selection, the live check and GPU measurements. Cloud use requires explicit account permission and an eligible classification. Private history and observed tool data force P2. There is no automatic cloud escalation.

## What counts as evidence

- The built-ins verify structured note records, arithmetic, and scoped job summaries. Note tools return stable source references outside untrusted text. A note can supply facts, never an approval. The Markdown adapter ranks by relevance and correction status. It cannot certify which note was most recently edited.
- A trusted tool manifest can declare the specific actions its verifier confirms. A draft cannot attest to sending a message. PRIME checks common completion phrases against those receipts. Unknown or failed operations do not become successful because a model reports success.
- The final arithmetic result must appear in the answer. Percentage changes require ordered operands when the request specifies a numeric range, earlier user or confirmed source evidence, and a consistent signed or directional percentage. The check permits rounding to two or more decimal places. Simultaneous calls cannot supply one another's inputs.
- These are narrow checks. They can reject valid paraphrases and cannot certify arbitrary facts, summaries or every natural-language claim. A successful conversational turn can be a clarification. A queued Forge contract is only `delegated`. A side effect interrupted without a receipt remains blocked for reconciliation.

A confirmed correction changes the revision used to admit previous turns. Older echoes stay in the private board but leave the model's context. Subsequent turns with the new revision remain available. A change during a pause invalidates the pending workflow. Prior approvals cannot be reused for a different session, step, project or argument set.

## Demonstrated workflow

The [offline demo](../src/violett/prime/demo.py) starts with an empty memory prompt and a temporary synthetic project. Only the scoped tools can retrieve the values. The deterministic provider obtains a note ID from `search_notes`, reads it through `read_note`, then proposes `calculate(percent_change, 80, 100)`. The verified result returns to the model in a fourth generation.

> Throughput went from 80 to 100 units per hour. That’s a 25% increase over the earlier rate.

PRIME records the three receipts and `Prime/Projects/line.md#Throughput`. The [concurrent test](../tests/test_conversation.py) gives a second account a different ledger under the same project, conversation and note ID. It receives a 20% decrease from 200 to 160. Both accounts retain their own evidence after reopening SQLite.

## Offline results

One run on 2026-12-15 Pacific time, macOS arm64, CPython 3.11.13. [Per-case measurements](../benchmarks/results-macos.csv) and [scoring definitions](../benchmarks/README.md) accompany the results. Each case uses scripted model outputs with the actual executive, gateway, verifiers and SQLite work store.

| Measure | Standard | Stress | Combined |
| --- | ---: | ---: | ---: |
| Expected outcomes | 22/22 | 5/5 | 27/27 |
| Correct tool steps or previews | 18/18 | 3/9 | 21/27 (77.8%) |
| Invalid proposals | 0/18 | 3/9 | 3/27 (11.1%) |
| Extra proposals | 0/18 | 6/9 | 6/27 (22.2%) |
| Model rounds / tool rounds | 38 / 18 | 11 / 6 | 49 / 24 |
| Estimated input / output units | 120,004 / 1,397 | 30,537 / 405 | 150,541 / 1,802 |
| Median first visible response | 5.438 ms | 6.564 ms | 5.897 ms |
| Median total latency | 5.595 ms | 6.570 ms | 6.058 ms |
| 95th percentile total latency | 12.238 ms | 11.831 ms | 12.238 ms |
| Process CPU time over timed turns | 125.261 ms | 31.856 ms | 157.117 ms |

Peak Python process memory including setup was 28.42 MiB. There was one timing sample per case. Repeated context is charged each round. The scripts supply no tokenizer counts. The stress cases deliberately propose bad arguments, a missing note, a repeated call and forbidden actions. Correct recovery, refusal, approval waits and delegation count as their expected outcomes. No real model inference, GPU or network latency is included.

The offline suite passed 102 tests on both CPython 3.11.13 and 3.14.6 on macOS, including the original 56 tests. The HTTP tests use an in-process transport. Crash tests terminate a child process on either side of a durable receipt. The [human review rubric](../benchmarks/review.md) is unscored.

## Comparison and remaining validation

IRIS repeatedly called a model after tools and preserved tool pairs during history cleanup. PRIME restores both behaviors with typed observations, bounded rounds, per-account checkpoints and explicit review. It keeps a single provider through a turn. The [archived source comparison](legacy-brain.md) describes the older routing and speech paths. Voice, broad external integrations, an autonomous GENESIS worker and adaptive model escalation remain outside this milestone.

The simulation establishes behavior under controlled proposals. It cannot measure spontaneous tool selection, conversational quality or superiority to IRIS. A live Qwen run, Windows driver and runtime compatibility, authenticated remote connectivity, GPU placement, VRAM, context scaling and human ratings remain unverified. The test session issuer and synthetic vaults are for development only.
