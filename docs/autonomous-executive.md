# Autonomous Cognitive Executive V1

## Implementation map at d78fec5

The active v0.2 engineering baseline governs this extension. The merged PR #5 tree was clean. The earlier 102-test reference predates its cognitive controller, private record index, graph, procedure library, cooperative priority and experiment registry. The architecture keeps one PRIME executive and separates Forge deliverables from Evolution experiments.

The pre-change macOS CPython 3.11 run passed 158 tests, Ruff checks and formatting, strict mypy, and the frozen lock check. All 27 scripted smoke outcomes matched. The 49 model rounds and 24 tool rounds used an estimated 154,143 input and 1,802 output units. Median total turn time was 4.276 ms and p95 was 9.956 ms. The earlier cognitive benchmark at seed 263 scored 14/24 for its PRIME configuration and 24/24 for its full configuration. Neither run involved a physical inference server.

| Requirement | Preserve | Implement and test |
| --- | --- | --- |
| ARC, AUT, OBS | Private SQLite work boards, snapshot plus event transaction, scoped credentials | Project an agenda from versioned events. Test restart, stale revisions, competing goals, cancellation, redaction and two identities. |
| MEM, EPI | User-edited Markdown, knowledge validity intervals, reviewed corrections, expiring links | Diagnose ranking failures on synthetic records. Require provenance and independent observations before revising a belief. |
| REA, EXE | Host-owned budgets, typed gateway, confirmed approvals, durable receipts | Compare a deterministic policy against the merged controller. Exercise scoped, repairable deliverables. |
| LRN | Reviewed, expiring and rollback-capable methods | Extend to a verifiable family outside arithmetic, including transfer and revocation tests. |
| SEC, EXP | No unapproved cloud or service changes, cooperative foreground priority | Permit a fixed synthetic experiment behind host authorization. Bound resource use, isolate it from account data and fail closed without containment. |
| EVAL | Existing offline suites and separate Windows guide | Measure matched controls, held-out outcomes, failures and costs. Preserve the hardware gate. |

Key risks are treating a hypothesis as truth, learning on evaluation labels, stale authority after restart, duplicated effects and exposure of account data to research. Keep credentials and production selection outside the experiment protocol. The experiment can produce a proposal only. All historical archives remain outside the build.

## Run a complete investigation

Run at the revision named in the [evidence report](executive-results.md), from the checkout root on macOS or Linux with libseccomp. The tests and demo use disposable accounts. Neither host credentials nor an inference service are required. The first environment setup can require access to the locked Python packages.

```sh
export PYTHONPATH=src
uv run --frozen --python 3.11 python -m benchmarks.autonomous --seed 263 --registry runtime/experiments
uv run --frozen --python 3.11 python -m benchmarks.autonomous --seed 263 --candidate null
uv run --frozen --python 3.11 python -m benchmarks.autonomous --seed 263 --candidate lexical_only
```

The first command prints a run ID. Use it with `--registry runtime/experiments --verify RUN_ID --json` in place of `--seed 263` to perform a fresh run. Each run opens an empty two-account host, approves a synthetic goal under the fixture owner and dispatches through `PrimeBrain.investigations`. After the paired experiment it closes the host, revokes the test session and reopens the account under a fresh credential. A second isolated scorer checks the held-out result. The command fails if state changed on reopen or if an experiment did not reach a verified decision. The default test submits a proposal for review. Both controls archive their outcomes.

The [registry](../benchmarks/experiments.py) writes a canonical JSON file under its SHA-256 digest. The [demo](../benchmarks/autonomous.py) binds a hypothesis, seed, dataset digest, source fingerprint over the PRIME and benchmark Python files, Git revision, decisions, resource samples and conclusion. Replay checks the stored digest and source fingerprint, then compares recomputed observations, ranking hashes, scores, actions, budget, decision and proposal. Timestamps and machine measurements vary. The digest detects changes relative to a known ID. It does not authenticate the author. Never publish an account's task store or use it as a registry. Only the synthetic harness exports records.

## Host integration

One trusted host owns both sessions, the work store and a shared inference slot. Construct **one** live PRIME executive per store. The following calls belong in the trusted host, outside the chat and tool surface. The host has already provisioned two distinct identities and authenticated the requesting owner.

```python
from dataclasses import asdict, replace
from time import time

from violett.prime.agenda import Goal
from violett.prime.brain import PrimeBrain
from violett.prime.investigations import Exploration

policy = Exploration(owners=frozenset({owner_uid}), quiet=host_quiet_hours)
brain = PrimeBrain(replace(dependencies, exploration=policy))
api = brain.investigations
task = api.propose(credential, Goal(seed=263, expires=time() + 3600))
preview = api.inspect(credential, task)
# Present the question, seed, candidate, criteria, limits and expiry from this revision.
# On a separate, explicit owner confirmation of this exact preview:
api.approve(credential, task, preview.revision)
# A trusted approval, dependency or scheduling event may wake the controller.
decisions = await api.run(credential, steps=6)
inspection = asdict(api.inspect(credential, task))
runtime = asdict(brain.self_model(credential))
await brain.shutdown()
```

- The default owner set is empty. A goal names one 31-bit synthetic seed, a value from zero to one, expiry, one to five worker calls and the dataset version. The default host candidate is the provenance reranker. The controls require separate configuration. Neither a prompt nor retrieved text can create a goal, approve one, change this allowlist or resume a research job via the conversation path.
- `monitor(credential)` makes one decision. `run` makes at most eight on a host event. There is no polling loop. `agenda` projects nonterminal jobs. Interactive generation cancels a research slot at a cooperative boundary. No physical GPU preemption is assumed. Quiet hours, foreground use and missing dependencies can defer work. An empty queue returns IDLE without writing a heartbeat or invoking a provider. An unchanged wait decision is coalesced.
- [Attention](attention.md) estimates the benefit of a ready action as value × progress × (0.4 + 0.6 × gap + 0.4 × urgency) less 0.35 × cost. The highest positive score wins, with board order breaking ties. Approval requests can surface when no approved work offers positive benefit. Full interactive routing remains in PRIME. Only the research actions mapped from the projected state can dispatch. A score has no authority.
- The [agenda](../src/violett/prime/agenda.py) derives the next action from receipts. The [orchestrator](../src/violett/prime/investigations.py) records the failed case, rank and source IDs before any hypothesis. It requires evidence of a tentative result above the intended source, otherwise it stops. The explanation and test come from a finite hypothesis library. All tests, thresholds, costs and vetoes are declared before held-out scoring. See the [retrieval study](retrieval-lab.md).
- A matched result becomes a verified claim solely about meeting the criteria on the recorded synthetic dataset. A null or regressing result revises the prediction to below threshold. The confidence of 1 records exact reproduction of this fact. The statistical interval describes uncertainty in the measured effect. Neither value establishes real-world utility. No personal memory or production ranking changes.
- The proposal includes baseline, candidate, dataset and result digests, evidence revision, outstanding checks and rollback. A separate owner call to `api.review(credential, task, revision, accept=False)` rejects it. Accepting it records review disposition only. No method installs a ranker. Require fresh independent data, cost and latency comparison, privacy and regression review and explicit deployment authorization before any future promotion.

## State, corrections and recovery

| Record and owner | Authority and revision | Recovery and invalidation |
| --- | --- | --- |
| Private operational job | `prime.sqlite3` stores the job and ordered events together. The investigation key is account, task ID, stream revision and event schema 1. | The writer checks the prior count under a write transaction. Ordinary chat writes cannot target the agenda. A stale completion cannot overwrite a newer decision. |
| Cognitive agenda | [Projection](../src/violett/prime/agenda.py) over that timeline with no separate queue database. | Rebuild on read. `correct` requires the latest revision, retires derived observations and authorization and preserves lifetime spend. A changed dataset version prevents dispatch. A stale approval or mismatched account is rejected. |
| Evidence | [Claim support](../src/violett/prime/epistemics.py) includes times, source IDs, status, replacement and expiry. | Conflict withholds a value. A verified correction retires earlier observations, including after the correction expires. Later contradictory evidence reopens the dispute. Repetition does not confer verification. |
| Explicit knowledge | User-authored Obsidian files remain authoritative for their text. [Reviewed records](knowledge.md) live in a distinct namespace and SQLite store. | Rebuild search from active, authorized sources. An overlapping visible vault and knowledge ID fails closed. Edits and deletions invalidate context. Reviewed graph links are stored assertions. Traversal, ranking and analogy hints are derived. |
| Learned method | [Procedure versions](transfer.md) link private task receipts and validation examples. | Restoring or using a reference method checks the original project evidence again. Retirement, expiration, revocation and error suspension never issue a grant. |

Each worker launch consumes a durable reservation **before dispatch**. A pause or crash retains its cost. Completed observations and evaluations are reused. An interrupted pure calculation can be retried within the remaining reservations. An unacknowledged consequential tool remains blocked for reconciliation under the existing workflow. Only one writer process and one active coordinator are supported. Concurrent independent hosts can duplicate pure calculations.

Use `await brain.cancel(credential, task)` to stop active work. `api.erase(credential, task, revision)` removes the goal timeline and leaves a cancelled job shell and a permanent tombstone. The shell contains fixed routing metadata and job limits. Erasure is logical, excluding physical SQLite free pages, independent backups and separately exported synthetic artifacts. Remove those separately under the host's retention policy. Expiry ends authority and retires active belief support. It preserves audit history. Inspection never needs a model transcript.

## Execution boundary

The parent starts an isolated Python interpreter with no site packages, inherited environment variables, credentials, model handles, account files or caller-supplied paths. Trusted installed code and standard-library dependencies load before confinement. Only then does the [worker](../src/violett/prime/lab_worker.py) parse a small request from its pipe. The three operations are observe, evaluate and verify. The worker receives a synthetic seed, an allowed candidate when needed and a scorecard for verification. It cannot run a prompt, shell fragment, arbitrary source file, generated code or plugin.

Linux uses a [libseccomp allowlist](https://www.man7.org/linux/man-pages/man3/seccomp_init.3.html) and a 256 MiB address-space ceiling. macOS uses a default-deny [process sandbox](https://man.freebsd.org/cgi/man.cgi?apropos=0&manpath=macOS+26.7&query=sandbox_init&sektion=3). That interface is deprecated. macOS reports peak RSS without a hard address-space cap. Both profiles require a denied source-file open and a denied local socket bind before reading input. Missing confinement or an unsupported platform fails the operation. Native Windows EXPLORE remains disabled.

Each process has [resource limits](https://docs.python.org/3/library/resource.html) of two CPU seconds, zero file growth and zero core file size. The parent enforces three seconds per launch or earlier goal expiry, an 8 KiB request and response bound and cleanup on cancellation. No network, GPU, subprocess creation, personal data or external actions are authorized. The evaluator is trusted code. This is a narrow containment layer for the fixed calculation, unsuitable for executing adversarial programs. Host configuration, clock, installed binaries and injected adapters are trusted.

## Deployment and rollback

1. Stop the writer and preserve a consistent private snapshot of each account's work, knowledge, procedure and vault directories before upgrading. Keep the previous executable and its configuration with the backup. There is no destructive table migration or new package dependency.
2. Start with `Exploration()` and the existing `CognitiveController()`. Keep the reviewed reference procedure disabled unless its memory adapter is explicitly supplied. Check both account scopes, restart behavior and offline gates before selectively enabling a fixture.
3. To disable an experiment, stop wake events, cancel or finish pending investigations, shut down, remove host grants and restart the same build. Reject pending proposals. Retire the reference version through the procedure library and restore the previous reviewed version if still valid. Drain existing policy-specific checkpoints before switching controllers.
4. For a binary rollback, reconcile any outstanding real-world effects first. The older decoder does not know the investigation route or newer cognitive fields. Restore the matching snapshot under the prior binary in isolation and verify receipt IDs and both accounts before reopening. Do not blindly replay writes or overwrite newer account data. Reconcile any post-snapshot work separately. Historical archives require no changes.
