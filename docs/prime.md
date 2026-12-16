# PRIME developer guide

[PrimeBrain](../src/violett/prime/brain.py) coordinates an authenticated conversation turn. A turn can answer a question, ask for clarification, run a bounded tool workflow, pause for review or queue a GENESIS contract. See [the conversation engine](conversation.md) for the execution loop and validation results, and [the legacy comparison](legacy-brain.md) for the source review.

## Cognitive Engine V1

[Automatic reasoning](cognitive-engine.md#reasoning-working-memory-and-verification) runs inside the executive. Use `BrainRequest(text, mode="deep")` for a bounded complex turn or `mode="instant"` for short conversation without tools. Host-routed explicit actions retain their original checks. Inspect `job.cognition` for the selection, public criteria, verification stage, uncertainties and retry counts. Use `brain.self_model(credential)` for a credential-scoped snapshot.

[Host construction](cognitive-engine.md#integration-in-a-trusted-host) shows how to opt into [reviewed memory and graph links](knowledge.md) and a [versioned procedural library](procedures.md). Read the storage and rollback notes before opening persistent accounts.

## Run on macOS

From the checkout root, use `uv` and Python 3.11 or later with SQLite. The commands below select Python 3.11 and use [the lockfile](../uv.lock), including `httpx` for Ollama. The first run may download Python or packages. Once installed, the default demos, tests and benchmark run offline.

```sh
PYTHONPATH=src uv run --frozen --python 3.11 python -m violett.prime.demo
PYTHONPATH=src uv run --frozen --python 3.11 python -m violett.prime
PYTHONPATH=src uv run --frozen --python 3.11 python -m unittest discover -s tests -v
PYTHONPATH=src uv run --frozen --python 3.11 python -m benchmarks --json
```

### Compare project data

The [project demo](../src/violett/prime/demo.py) gives a simulated model access to a synthetic note through the tool gateway. The initial prompt omits the figures. The simulation uses the search result's note ID, extracts the values from the read result, and passes them to a verified percentage calculation. A successful default run prints four model rounds, three tool rounds and the source `Prime/Projects/line.md#Throughput`. Throughput rises from 80 to 100 units per hour, a 25% increase.

Use `--ask` to rephrase that specific comparison. The simulation recognizes a small set of cues. Its exit check expects the same fixture and outcome.

```sh
PYTHONPATH=src uv run --frozen --python 3.11 python -m violett.prime.demo --ask 'How much did throughput increase as a percentage according to my notes?'
```

The [benchmark](../benchmarks/README.md) measures scripted scenarios through the real executive, gateway, verifiers and SQLite store. Its [human review sheet](../benchmarks/review.md) covers the conversational judgments that need separate evaluation.

### Inspect two isolated accounts

The [two-account demo](../src/violett/prime/__main__.py) sends the same synthetic input to both accounts. Its simpler `MockProvider` quotes the selected Markdown note or mirrors an explicit command. The default Atlas question should produce green for one account and blue for the other. Both verify that 7 + 5 equals 12. Use only synthetic data.

```sh
PYTHONPATH=src uv run --frozen --python 3.11 python -m violett.prime --ask 'Could you add 18 and 24?'
PYTHONPATH=src uv run --frozen --python 3.11 python -m violett.prime --ask '/tool add {"a":1,"b":false}'
PYTHONPATH=src uv run --frozen --python 3.11 python -m violett.prime --ask '/forge develop and test a new skill'
PYTHONPATH=src uv run --frozen --python 3.11 python -m violett.prime --persist
```

Expect 42, an argument error and a delegation receipt respectively from the first three commands. Both demos normally use temporary storage. Running the last command twice shows the prior job counts increase under `~/.violett-prime-demo/<account>/`. The host issues fresh credentials on restart. It marks earlier demo delegations blocked because the test queue exists only in memory.

## Module map

| Module | Responsibility |
| --- | --- |
| [access](../src/violett/prime/access.py), [types](../src/violett/prime/types.py) | Authenticate an opaque credential, keep account identity outside request text and define typed requests, messages, events and budgets. |
| [brain](../src/violett/prime/brain.py), [planning](../src/violett/prime/planning.py) | Coordinate the turn, recognize explicit commands, choose a route and manage interruption. |
| [context](../src/violett/prime/context.py), [memory](../src/violett/prime/memory.py), [dialogue](../src/violett/prime/dialogue.py) | Assemble scoped notes, complete exchanges and task context. Retain paired proposals and observations. |
| [routing](../src/violett/prime/routing.py), [generation](../src/violett/prime/generation.py) | Choose an eligible provider, bound generation, collect complete proposals and account for usage. |
| [workflow](../src/violett/prime/workflow.py), [actions](../src/violett/prime/actions.py), [builtins](../src/violett/prime/builtins.py) | Apply policy and schemas, request review, run authorized handlers and verify each result. |
| [evidence](../src/violett/prime/evidence.py) | Check known calculation and action claims against verified results before releasing an answer. |
| [work](../src/violett/prime/work.py), [learning](../src/violett/prime/learning.py) | Persist jobs, events and checkpoints and derive reviewable experience. |
| [skills](../src/violett/prime/skills.py), [genesis](../src/violett/prime/genesis.py) | Select host-approved workflows or pass a scoped contract to Forge. |

## Host API

Create `BrainDependencies` in trusted host code. Supply the session verifier, work store, memory adapter, router and gateway. The host also controls the budget, data classification, personality, approved skills and Forge grants. `TestSessions` can issue and revoke credentials for either configured account. Keep issuance outside any client-facing API.

Call `await brain.handle(credential, request)` for a single `BrainResponse`. To handle progress and text separately, consume the equivalent event stream in an async function.

```python
from contextlib import aclosing
from violett.prime.types import BrainRequest, EventKind

request = BrainRequest("What is the launch color?", project="atlas", conversation="design")
printed = False
async with aclosing(brain.stream(credential, request)) as events:
    async for event in events:
        if event.kind is EventKind.DELTA:
            print(event.text, end="", flush=True)
            printed = True
        elif event.response is not None:
            print("" if printed else event.response.text)
            print(event.response.status, event.response.sources)
```

`START` supplies the task ID. `PLAN` gives the completion criterion. `CHECKPOINT` follows verification. The provider streams into PRIME, which holds the answer until the generation and evidence checks finish. It then emits answer chunks as `DELTA` events. `FINAL` carries the persisted response, including approval and error messages that may have no deltas. Render all text as inert data.

### Authorization, pause and recovery

- Use `board(credential)` to list work and `inspect(credential, task_id)` to read a private snapshot, including arguments, results and metrics. Keep raw snapshots and credentials out of prompts and general logs.
- For `awaiting_approval`, show the exact `job.preview` to the authenticated reviewer. After explicit confirmation, call `await brain.resume(credential, task_id, approval=job.approval_id)`. Each ticket binds the account, session, task, step, preview, exposure to untrusted data and five-minute expiry. A new session or expired ticket requires a new review. The model cannot issue approval.
- Use `request_pause(credential, task_id)` to request a pause at a tool boundary. Check the returned status. Resume a `checkpointed` job with `await brain.resume(credential, task_id)`. Observed steps retain their results and stable IDs. The executive rechecks the plan before continuing.
- Call `await brain.cancel(credential, task_id)` to stop remaining work or decline an action. Closing the stream stops its active worker. `await brain.shutdown()` closes admission and cancels live workers. Cancellation cannot undo an operation already dispatched.
- `SQLiteWorkStore` expects one writer process per account. A transaction saves the snapshot and appends an event in `db/prime.sqlite3`. On restart, safe unfinished work becomes resumable. An operation interrupted in flight without a receipt is blocked for reconciliation. Check its actual outcome before any retry. Integrations must deduplicate stable step IDs.

## Tools and completion

The project demo registers `search_notes`, `read_note`, `calculate`, `project_state` and `add`. Search returns up to four excerpts and read accepts an exact note ID. Both require an exact active project match. The calculator accepts two integers for addition, subtraction, multiplication, division or percentage change from left to right. Project state returns up to 16 recent job IDs and statuses.

A capable provider can propose tools in ordinary conversation. Only registered, granted tools appear in the model's schemas. The host checks each proposal, validates its arguments and verifies its result independently. Consequential model proposals require review. Some read-only errors return as controlled observations so the model can try an alternative. Identical calls within the turn are rejected.

Developer commands remain available. For `/tool add {"a":7,"b":5}` the model must propose exactly the requested operation. A host can activate a reviewed [SKILL.md](../skills/check-sums/SKILL.md) with `load_skill(path, approved_sha256)` and `SkillRegistry({uid: [skill]})`. The command `/skill check-sums` then uses declarative calls through the same gateway. No skill grants its own permissions.

A successful response satisfies the implemented checks. Those checks cover specific action phrases, calculation results and recognized percentage requests. They cannot establish the truth of arbitrary prose or verify every possible paraphrase. Unsupported workflows can remain blocked. Review the final status and source evidence before treating a request as complete.

## Memory and learning

Obsidian remains authoritative for existing Markdown records. The optional knowledge store maintains separately reviewed records. The read-only POSIX adapter scans small Markdown fixtures under `vault/Prime/` and its People, Projects, Preferences, Decisions and Commitments directories. It excludes linked files, Inbox proposals and oversized notes. A Windows host needs an equivalent safe filesystem adapter. Project strings act as filters.

Use flat frontmatter, a unique ID for each revision and `supersedes` only on a correction.

```markdown
---
id: atlas-store-v2
type: decision
project: atlas
source: user
status: confirmed
sensitivity: P1
supersedes: atlas-store-v1
---
# Storage
We chose SQLite so the demo works offline. We rejected a separate database service.
```

Confirmed user corrections retire earlier claims before lexical ranking. Other sources remain inferred. PRIME includes recent successful exchanges matching the active correction revision and omits earlier ones. An intervening correction can invalidate a paused turn. Context compaction drops whole background records and exchanges, keeping the current question with its tool-call and result pairs. If those cannot fit, the turn stops. This adapter does not edit the vault or generate summaries.

`learning(credential)` derives account-local experience from tool workflows, including verified results, failed approaches, corrections and source references. Three successful runs with the same skill key and tool sequence can produce a review suggestion. This heuristic never installs skills, writes memory or changes code.

## Providers and budgets

The default job allows four tool rounds, four steps in total, 15 seconds, 8,192 input units per generation, 2,048 output units across the job and zero paid spend. A final answer generation can follow the fourth tool round. PRIME uses conservative UTF-8 byte estimates with input framing and schemas. Where supplied, provider counts and duration contribute to `job.metrics`. The router filters providers by privacy and budget and pins the selected provider for continuation.

### Optional local model

Follow the [Windows and Mac Ollama guide](windows-ollama.md) before selecting a live endpoint. Configure `VIOLETT_OLLAMA_MODEL` and `VIOLETT_OLLAMA_URL`. The [adapter](../src/violett/prime/ollama.py) accepts loopback HTTP or an approved tailnet HTTPS gateway with a bearer token. The host must provide that gateway and authorize access separately. No command below pulls weights.

```sh
PYTHONPATH=src uv run --frozen --python 3.11 python -m violett.prime.demo --live
PYTHONPATH=src uv run --frozen --python 3.11 python -m violett.prime.demo --live --chat
```

The first checks the throughput task against a configured server. The second keeps a synthetic conversation open until a blank line. The live demo allows 180 seconds and reserves 2,048 units of the configured context window for output. The offline suite uses an in-process transport. It cannot establish real Qwen behavior, GPU usage or Windows readiness.

### Optional billable cloud smoke test

The [Anthropic adapter](../src/violett/prime/anthropic.py) supports a single buffered text response. After approval, supply `ANTHROPIC_API_KEY`, an approved model and a verified upper-bound reservation in millionths of a dollar through the environment. This command sends a synthetic P0 request without history or tools.

```sh
PYTHONPATH=src uv run --frozen --python 3.11 python -m violett.prime.anthropic --allow-cloud \
  --model "$APPROVED_MODEL" --reserved-micros "$WORST_CASE_MICROS"
```

PRIME defaults to P2 and zero spend. A cloud route requires a trusted data classifier, an account allowlist and sufficient budget. P2 stays local. The router enforces configured reservations without fetching live prices. Stopping a request cannot guarantee cancellation of remote billing.

## Forge and remaining work

`/forge <objective>` and recognized research or engineering requests use the Forge contract. The host must grant the specific account and project. PRIME passes the owner, goal, project, expiring read scope, deliverables, acceptance criteria and remaining budget. The in-memory test queue acknowledges requests and accepts cancellations. A matching receipt yields `delegated`. No worker produces a deliverable. Production needs an authenticated job service, per-owner checkpoints, artifact verification and release controls.

The earlier [architecture note](../archive/violett-1.0/Architecture.md) remains in the archive. The December 2026 Official Architecture and Technical Spec were consulted outside Git for the initial executive. Synchronizing approved revisions and milestone numbering remains a follow-up. No private document exports belong in this checkout.

The synthetic host lacks production device authentication, OS isolation, encryption at rest and retention controls. Its SQLite snapshots contain complete inputs and results accessible to a host administrator. Voice, an adaptive client, scheduling, production-scale search, reviewed vault writes and Windows deployment remain separate work. Keep real user data out of these fixtures.
