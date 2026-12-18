# Bounded experiment families

PRIME can investigate source ranking and context selection through the same approval, agenda, worker and review path. Both experiments use synthetic records. Neither experiment changes the production policy.

## Run and replay

Use an installed development environment on macOS or Linux with the isolation prerequisites in the [execution guide](autonomous-executive.md#execution-boundary). Run the following commands from the repository root.

```sh
export PYTHONPATH=src
.venv/bin/python -m benchmarks.autonomous --family context --seed 263 --registry runtime/experiments
.venv/bin/python -m benchmarks.autonomous --family context --seed 263 --candidate unchanged
.venv/bin/python -m benchmarks.autonomous --family context --seed 263 --candidate single_record
.venv/bin/python -m benchmarks.autonomous --family retrieval --seed 263
.venv/bin/python -m unittest discover -s tests -p 'test_families.py' -v
```

The first command prints a run ID. Substitute that value for `RUN_ID` to reproduce the result under the recorded source fingerprint.

```sh
.venv/bin/python -m benchmarks.autonomous --registry runtime/experiments --verify RUN_ID --json
```

Each run provisions two disposable accounts and grants one candidate to the fixture owner. The owner approves one goal. A development observation drives a hypothesis and a single paired comparison. The host closes after evaluation and reopens with a different session. Another isolated worker independently checks the result before PRIME records a belief and decides whether to submit a proposal. Inspect the `trace`, `evaluation`, `belief`, `review` and `cost` sections of the JSON output.

## Context selection results

The [context experiment](../src/violett/prime/context_lab.py) asks whether both confirmed measurements for one synthetic lot survive an input budget. Its baseline is the existing [whole-record context packer](../src/violett/prime/memory.py). Four development lots and 24 held-out lots each have five conditions. The selector receives the topic, eligible records and byte limit. Expected sources and labels stay with the scorer.

At seed 263 the development packer missed required evidence on 7 of 20 cases. In the first failure it packed two copies of the same field into 183 of 225 bytes, leaving the other field out. The candidate gives the first confirmed record for each requested field priority, then gives the remaining records to the same packer. Corrections retain the packer's existing priority. A partial record with an inferred counterpart only requires the available confirmed source.

| Held-out policy | Complete evidence | Wins | Losses | Control losses | Bytes packed | Wall ms | Worker CPU ms | Peak KiB |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Existing order repeated | 77/120 | 0 | 0 | 0 | 24,355 | 288.471 | 202.954 | 29,616 |
| Confirmed pairs first | 120/120 | 43 | 0 | 0 | 25,003 | 266.045 | 199.395 | 29,504 |
| First record only | 24/120 | 0 | 53 | 48 | 12,336 | 310.202 | 208.188 | 29,664 |

These are [single recorded runs](../benchmarks/stabilization-evidence) on macOS arm64 with CPython 3.11.13. Wall times include the full investigation. Each condition used three isolated worker launches, one approval and one restart, with zero model calls. No run exceeded a per-case byte ceiling. Of 43 baseline misses, 24 involved repeated fields and 19 involved a long unrelated record. All 72 controls retained their required evidence under the candidate, including corrected, already ordered and partial records.

The predeclared test requires at least five percentage points improvement, a two-sided exact sign test below 0.05 across lot-level paired changes, zero lost cases, zero overflow and a successful independent replay. All 24 held-out lots improved, for +35.83 percentage points and a nominal sign-test p-value of 0.0000001192. Only this candidate reached review. The unchanged and single-record controls stopped at `no_improvement` and `control_regression`.

The verifier reconstructs the packed JSON, checks every retained record against the original text, source, trust label, kind and correction, and rebuilds coverage and resource counts. It rejects missing content even when a selector claims the right source IDs. The selector and synthetic generator are shared with the evaluator. All lots use the same small set of schemas and failure patterns. The statistical test describes this fixture, with limited evidence about different workloads. The results establish evidence retention only. Real-model response quality, full prompt assembly, latency on the target GPU and ordinary user documents remain unmeasured.

## Host and extension interface

The account host may opt into context selection with `Exploration(owners=frozenset({uid}), candidates=("pack_pairs",))` and propose `Goal(seed=263, expires=deadline, family="context")`. Keep credentials, grants and owner decisions outside chat and tool inputs. The default host grants no owners. The existing retrieval candidate grant does not authorize a context investigation. Approval covers one revision of one family. A correction preserves reservations and requires reapproval. Switching families requires a new goal.

| Responsibility | Boundary |
| --- | --- |
| Description and applicability | [ExperimentFamily](../src/violett/prime/experiment_families.py) binds a family name and version to a question, candidate-specific hypotheses, diagnostic predicate, acceptance criteria, typed observation and scorecard, validators, baseline and rollback. |
| Authorization and scheduling | [Investigations](../src/violett/prime/investigations.py) authenticates an account-wide session, checks the candidate grant and approval, applies deadlines and quiet hours, and asks the shared attention policy to choose a permitted transition. |
| Durable state | The [agenda](../src/violett/prime/agenda.py) reconstructs steps from owner-scoped task events. A reservation precedes execution under a store lease. A competing coordinator defers. Cancelled and late results cannot replace receipts. Consumed reservations survive interruption. |
| Measurement | [Trial](../src/violett/prime/sandbox.py) carries the family, operation, seed and, when needed, candidate and typed scorecard. The parent and worker validate the family version, operations and candidate scope. The parent matches each response to the SHA-256 of its exact request before validating the receipt. |
| Verification and review | An independent scorer reconstructs the result. A matching finding revises only the belief about the recorded experiment. A successful proposal retains rollback instructions and requires manual review. Accepting review cannot deploy anything. |

To add a family, implement a bounded pure source module with deterministic development and held-out generators, typed observation and evaluation records, a selector, a paired scorer and an independent verifier. Extend the observation and evaluation unions and register an immutable descriptor in the closed family table. Candidate names must be unique across families. Add controls, unsupported-input checks, replay and a negative transfer test. Use a new version for changes to dataset semantics or scoring. Keep compatible decoders for extant events. Registration requires a reviewed source change. There is no runtime plugin loader.

The system retains the original retrieval-only test adapter through `Laboratory.run`. A trusted multi-family test adapter implements `FamilyLaboratory.measure(Trial)`. Keep the default `Sandbox` for host execution. Injected test adapters run inside the host and provide no isolation.

## Containment and rollback

The worker starts with isolated Python, an empty environment, closed inherited descriptors other than its standard streams and a temporary working directory. It imports only trusted installed modules before confinement. Linux requires a libseccomp allowlist and a 256 MiB address-space ceiling. macOS requires its default-deny sandbox profile and reports peak resident memory without a hard address-space limit. Both workers set two CPU seconds, zero file growth, zero core size and a zero process-count limit. Before parsing a request the worker requires source-file opening, local socket binding and process creation to fail. The parent limits each launch to three seconds or remaining goal lifetime and limits each pipe payload to 8 KiB. Unsupported platforms, including native Windows, fail closed. The code is restricted to trusted fixed computations. These probes do not qualify adversarial programs for execution.

The host resolves the default candidate once, when constructing a goal. Both proposals and corrections store that name. Each approval belongs to one account and task and repeats the complete goal, its scope and the revision of the proposal or correction. An intervening attention decision advances the event cursor without changing that revision. Replay compares the approval with the stored goal before loading any receipts. It also checks current family membership, version, question, criteria and host grants before execution. A registry reorder cannot redirect the approval. Change the version whenever a candidate's behavior or dataset semantics change.

Existing event-schema-1 goals without a family field decode as retrieval goals. The original version-one defaults were `verified_first` for retrieval and `pack_pairs` for context. Legacy approvals must match the original candidate, scope, expiry and pre-approval cursor. Unsupported families, retired candidates and incompatible versions keep their raw traces available for inspection. PRIME skips their offers and withholds pending reviews. The owner can cancel or erase open work, or correct a goal within its family and approve the replacement. No database migration is needed.

Disable a candidate by stopping wake events, cancelling work and withdrawing the host grant. For binary rollback, preserve and restore a matching pre-upgrade snapshot before opening an older build. Older agenda decoders cannot interpret new goal fields. Exported synthetic reports remain separate and require the original source fingerprint for replay.

## Windows containment decision

Native Windows EXPLORE remains disabled. The [Windows Sandbox defaults](https://learn.microsoft.com/en-us/windows/security/application-security/application-isolation/windows-sandbox/windows-sandbox-configure-using-wsb-file) allow networking, virtual GPU use and clipboard exchange. A normal subprocess, developer WSL session or unverified Sandbox configuration does not satisfy the experiment contract.

For a separate authorized qualification, evaluate a disposable Hyper-V Linux guest. Use a pinned image, a fresh writable overlay, one capped vCPU, fixed memory, no GPU, no credentials, no host directories or clipboard and [no virtual network adapter](https://learn.microsoft.com/en-us/powershell/module/hyper-v/remove-vmnetworkadapter?view=windowsserver2025-ps). Inspect [integration services](https://learn.microsoft.com/en-us/windows-server/virtualization/hyper-v/manage/manage-hyper-v-integration-services) and disable guest file copy and other data exchange paths. Require a trusted supervisor outside the guest to check the configuration, inject only a signed, bounded synthetic trial via read-only media, enforce a wall deadline, receive one bounded schema-checked receipt over a dedicated channel, then destroy the guest. Never mount a guest-controlled filesystem on the host.

Before enabling any path, repeat Linux worker confinement and verify denials for file access, subprocesses, sockets, credential canaries, tools and GPU access. Exercise timeouts, oversized output, memory pressure, power interruption, replay and forged receipts. Require external review of the boundary and documented host support. No guest has been provisioned or tested. Generated or untrusted code remains disabled on every platform.
