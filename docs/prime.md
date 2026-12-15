# PRIME executive

[PrimeBrain](../src/violett/prime/brain.py) runs one turn for an authenticated server session. It can deliver an answer, verify a bounded tool workflow, request review, or queue a contract for GENESIS Forge. The default host uses synthetic fixtures. Read [the legacy source comparison](legacy-brain.md) for the design rationale.

## Run on macOS

Use a Python 3.11+ interpreter with SQLite. The commands below use `python3.11`. Run them from the checkout root. The project has no third-party runtime or test dependencies. The optional `uv.lock` records that empty dependency set.

```sh
export PYTHONPATH=src
python3.11 -m violett.prime
python3.11 -m violett.prime --ask 'Could you add 18 and 24?'
python3.11 -m violett.prime --ask '/tool add {"a":1,"b":false}'
python3.11 -m violett.prime --ask '/forge develop and test a new skill'
python3.11 -m unittest discover -s tests -v
```

Each invocation creates two test accounts. The first command streams different, sourced project answers for the two accounts and verifies addition. The following commands should yield 42, an argument error and a delegation receipt respectively. The CLI sends the **same synthetic input to both fixtures**. Use no real personal data.

By default a temporary directory holds both fixtures. Run the following twice to see the counts of previously stored jobs increase. State stays under `~/.violett-prime-demo/<account>/`. A restart creates fresh session credentials. Earlier demo delegations become blocked because the test queue exists only in memory.

```sh
PYTHONPATH=src python3.11 -m violett.prime --persist
```

## Turn and module map

```text
terminal or host ── credential + BrainRequest ──► brain.PrimeBrain
                                                     │
     access.Sessions ── trusted UserContext ──────────┤
     planning + skills ── intent, plan and criteria ──┤
     memory + work ── current notes, turns, jobs ─────┤
                                                     ├─ routing.ModelRouter → answer or proposal
                                                     ├─ workflow → actions.ActionGateway → verify
                                                     └─ genesis.Forge → scoped queue receipt
                                 │
             work.WorkStore ◄────┴────► types.BrainEvent / BrainResponse → display
                   │
             learning.Experience
```

1. The host validates an opaque credential. The request body contains only text, project and conversation. Account keys, grants, provider choices and budgets come from trusted setup. `TestSessions` issues revocable random credentials to exactly two configured accounts. Never expose its issuance method as a login API.
2. The planner recognizes questions, tasks, projects, objectives and automations using a small command grammar. It persists the original request and completion criteria. Unknown conversation text defaults to a question. Recognized work without an implemented route stays blocked. The executive rechecks the plan and active skill before acting.
3. PRIME retrieves the authenticated vault, recent whole exchanges for this conversation and project, and open work in this project. A prompt includes the configured personality, classified data, a capability list and any explicit call. Memory and tool content carry no authority.
4. Questions stream through the router. For direct commands such as `add 7 and 5` or `/tool add {"a":7,"b":5}`, a provider must return exactly one matching typed proposal. PRIME executes only the original call. Strings cannot request tools. Approved workflows run without an extra inference call. Substantial project requests take the Forge route.
5. A nonempty, uninterrupted answer completes a question. Factual correctness still requires separate evaluation. For actions, each tool's verifier must accept the outcome. Only verified checkpoints count toward completion. The final event reads the committed state. A cancelled or failed turn never becomes successful history.

### API and work management

See [the runnable composition root](../src/violett/prime/__main__.py) for dependency setup. In a trusted host, use either `await brain.handle(credential, request)` or the equivalent event stream.

```python
from contextlib import aclosing
from violett.prime.types import BrainRequest, EventKind

request = BrainRequest("What is the launch color?", project="atlas")
async with aclosing(brain.stream(credential, request)) as events:
    async for event in events:
        if event.kind is EventKind.DELTA:
            print(event.text, end="", flush=True)
        elif event.response is not None:
            print(event.response.status, event.response.sources)
```

- `START` supplies the task ID. `PLAN` gives the criterion. `DELTA` is provisional answer text. `CHECKPOINT` follows verification. `FINAL` carries the current response. Render text as inert data. The minimal Answer plan accepts only a panel layout hint and drops unknown fields and actions.
- `board(credential)` and `inspect(credential, task_id)` return private snapshots, including original arguments. The server must keep these out of model inputs and general logs. Use `request_pause(credential, task_id)` to stop a live multi-step workflow at the next verified boundary. Use `cancel` for active or pending work. Closing a stream stops its active worker. Cancellation cannot undo an already dispatched operation.
- For `awaiting_approval`, show the exact `preview` to the authenticated reviewer. Only after explicit confirmation may the host call `await brain.resume(credential, task_id, approval=job.approval_id)`. Declining uses `cancel`. Tickets bind account, session, task, step, preview, taint and a five-minute expiry. A changed session or expired consent requires fresh review. An approval never applies to a later step.
- `SQLiteWorkStore` expects one host process and one event loop. Each account has its own `db/prime.sqlite3`. Each transaction updates a job snapshot and appends an event. Audit fields include time, owner, task, stage, tool name, argument hash, budget reservation and outcome where applicable. The private snapshot stores full inputs and results. It needs protected storage. The demo uses small synchronous SQLite transactions and asynchronous provider, vault and tool I/O.
- Startup recovers safe unfinished jobs to `checkpointed`. Call `await brain.resume(credential, task_id)` to continue. Verified steps retain stable IDs and are skipped. An in-flight operation with no receipt becomes `blocked` for reconciliation. Never automatically replay a possible side effect. Integrations must deduplicate the provided step ID. The board retains blocked, failed and cancelled work for inspection.

## Memory and learning

Obsidian remains authoritative. The read-only POSIX adapter scans small Markdown fixtures under `vault/Prime/` and its People, Projects, Preferences, Decisions and Commitments directories. It excludes linked files, Inbox drafts and oversized notes. A future Windows host needs an equivalent safe filesystem adapter. Project strings are filters, never filesystem paths.

A fixture can use this flat frontmatter. Use a unique ID for each revision and omit `supersedes` on the first note.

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

Only explicit confirmed user records retire earlier claims. Other records remain inferred. The reader applies supersession chains before lexical ranking. It packs whole corrections, checkpoints, notes and exchanges into the remaining input budget, including source anchors and rationale. When a correction applies, it omits raw historical exchanges because they have no claim IDs. Full transcripts and job evidence stay in SQLite. This conservative approach can omit unrelated conversation details. It does not write summaries or edit the vault.

`learning(credential)` derives private experience records from stored tool workflows. Each references the task, objective, verified steps, failed approach, corrections, evidence, source anchors and skill version. The third verified run with the same skill version and tool sequence yields a review suggestion. This simple similarity heuristic needs evaluation. Suggestions cannot install a skill, write memory or change code.

### Tools and skills

The demo registers only integer addition. Each trusted tool declares a scalar schema, operation, required scopes, timeout, effects, reversibility, async handler and independent verifier. The gateway enforces per-account grants twice, including immediately before invocation. Execute and outbound steps need review unless explicitly automated, reversible and free of untrusted context. Retrieved records and prior tool results force review for consequential steps. The handler receives server identity and immutable arguments. Third-party Python is outside the trust boundary and must never be loaded as a tool without review and isolation.

A host can pin an approved [SKILL.md](../skills/check-sums/SKILL.md) with `load_skill(path, approved_sha256)` and pass `SkillRegistry({uid: [skill]})` in its dependencies. The pin must come from trusted review. Only the declarative JSON calls are interpreted. Use `/skill check-sums` after activation. The tests cover mutation, inactive versions, unauthorized calls and mid-workflow approval. Full lifecycle review, sandboxing and version evaluation remain future work.

## Providers and GENESIS

The default router is local and deterministic. The mock quotes the first selected note or echoes the question. It can mirror one explicit call. It cannot reason autonomously. Provider selection uses task preference and latency, then the allowed fallback order. No fallback occurs after visible output. The budget reserves one unit per UTF-8 byte plus framing as a conservative token proxy. It also caps steps, elapsed time and cumulative provider cost reservations. A real adapter must enforce its tokenizer window, deadline and monetary ceiling.

For Windows Qwen, implement [Provider](../src/violett/prime/routing.py). Set a unique name, local classification, latency flag and reservation. Supply an async generator `stream(prompt, budget)` that isolates each request's model state, yields text chunks or a typed call, propagates cancellation and raises on truncation. Register the adapter with `ModelRouter((qwen,), preferred={Intent.QUESTION: qwen.name})`. Keep model loading, GPU admission, telemetry and transport outside PRIME. Run the same isolation, timeout, failure and action-proposal cases before enabling it.

### Optional billable smoke test

An [Anthropic adapter](../src/violett/prime/anthropic.py) supports a text-only test with a single buffered response. After approval, supply `ANTHROPIC_API_KEY`, an approved model identifier and a verified upper-bound reservation in millionths of a dollar through the environment. The command sends one synthetic P0 request without account history or tools.

```sh
PYTHONPATH=src python3.11 -m violett.prime.anthropic --allow-cloud \
  --model "$APPROVED_MODEL" --reserved-micros "$WORST_CASE_MICROS"
```

The router enforces the configured reservation. It never fetches live pricing. Stopping a request cannot guarantee cancellation of remote billing. A key alone enables nothing. PRIME defaults to P2 and zero spend. An approved host must separately provide a trusted classifier, per-account provider allowlist and budget. P2, included history and pending tasks stay local. Normal tests mock HTTPS.

### Forge handoff

`/forge <objective>` and recognized research or development requests use the job boundary in [genesis.py](../src/violett/prime/genesis.py). The host must grant the specific account and project. PRIME passes a goal, owner, project, expiring read scope, deliverables, acceptance criteria and remaining budget. It never sends the full prompt, credential or vault. The demo grants no private resources. The queue accepts and cancels jobs without running a worker. Only a matching receipt yields `delegated`. Unconfirmed cancellation keeps work open.

Replace `TestQueue` with an authenticated, idempotent job service. Enforce revocable resource grants through a trusted gateway and store checkpoints per owner. Add a result manifest, source and test evidence, reproducible checks, artifact verification and user review before any success transition. Evolution and production promotion remain outside this path.

## Specification and release gaps

The baseline commit contains a brief [historical architecture note](../archive/violett-1.0/Architecture.md). The December 2026 Official Architecture, its technical tab and the separate Technical Spec were consulted outside Git. The newer Mac-first sequencing guides this slice. **Follow-up** — synchronize approved revisions and milestone numbering in the repository with owner approval. This branch includes no private document exports.

The suite exercises the implemented interfaces with synthetic data, including process exits after a checkpoint and after an unacknowledged dispatch. Its off-scope file canaries test vault exclusion. There are no upload, search-index or shared-project APIs to certify yet. Production still needs authenticated devices, OS isolation and encryption, retention and backup controls, hybrid search and reviewed vault writes, scheduling and notifications, real Forge verification, a Windows host, voice and an adaptive client. A host administrator can access this demo's data. Do not deploy it or store real user data.
