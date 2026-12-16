# Cognitive Executive stabilization audit

Scope covers merged PR 6 at `ffddafb`. All short file names below are relative to `src/violett/prime/` unless otherwise marked. Line numbers refer to **that base**. Links lead to the fixes and tests. Severity reflects potential impact under the documented host contract. All reproductions used synthetic data. No actual account disclosure was observed.

## Verified defects, in priority order

| Severity | Base location and reproduction | Repair and regression evidence |
| --- | --- | --- |
| High · authority | `brain.py:120–135,211–218`, `work.py:221–281`. Bind a session to green, submit blue or open a prior blue job. The request project replaced the authenticated restriction and board access was account-wide. `investigations.py:76–103,205–217` admitted project sessions to account-wide goals. | [Executive](../src/violett/prime/brain.py) enforces the session ceiling. [Work projections](../src/violett/prime/work.py) filter at read time. Research requires an account session. See [runtime boundaries](../tests/test_runtime_boundaries.py) and [supervisor checks](../tests/test_families.py). |
| High · private state | `knowledge.py:261–295,343–380` and `procedures.py:270–292,562–578`. A scoped host context could address another project's record or method via management APIs. `work.py:110–151` and `procedures.py:220–267` did not durably bind each file to an owner. Reopen a populated work database under a different UID. | [Knowledge](../src/violett/prime/knowledge.py), [procedures](../src/violett/prime/procedures.py) and [storage](../src/violett/prime/storage.py) check scope, file identity and version. [Migration and isolation tests](../tests/test_snapshots.py) reject a foreign owner and stale authority. The old account filters still protected many reads. Rebinding alone did not demonstrate a cross-account leak. |
| High · side effects | `actions.py:181–200` classified a side effect declared on an observation differently for approval and execution. An explicitly requested write could run immediately. `workflow.py:56` persisted the consumed ticket. `brain.py:383–384` checked memory once for a multi-step batch. Replace a note during step one with instructions to override approval and step two still ran. | [Gateway](../src/violett/prime/actions.py) enforces review for that manifest under an ordinary grant. [Workflow](../src/violett/prime/workflow.py) clears consumed consent, records a digest and tests freshness before each dispatch. The [adversarial batch](../tests/test_runtime_boundaries.py) now stops after one receipt. Earlier private logs are unchanged. |
| High · recovery | `work.py:110–151,176–188`. Construct a second store during a suspended tool. Startup recovery changed a live job. Saving a stale checkpoint after cancellation then revived it. | [Account lease and revision check](../src/violett/prime/work.py) serialize recovery against workers and reject stale writes. [Two-process exclusion](../tests/test_runtime_boundaries.py), [abrupt exit](../tests/test_recovery.py) and [conversation recovery](../tests/test_conversation_recovery.py) cover distinct failure modes. |
| High · late acknowledgment | `actions.py:226–245`, `brain.py:165–188,432–450` and `investigations.py:205–217,383–449`. Suppress cancellation and return success from a handler, Forge submission or lab. The host could accept the late result. Revoke the session during queue cancellation and the host still returned a response. | Check cancellation, deadline and identity after awaited work. [Forge cleanup](../src/violett/prime/brain.py) reconciles the queue. [Investigations](../src/violett/prime/investigations.py) discard late measurements and retain the reservation. See the boundary and supervisor suites. |
| Medium · experimental evidence | `sandbox.py:71–87`. A scorecard with a negative probability passed preliminary validation. | [Family contracts](../src/violett/prime/experiment_families.py) reject impossible totals, effects and probabilities. [Worker transport](../src/violett/prime/sandbox.py) binds the request and version. [Forgery tests](../tests/test_families.py) include false claims about packed content. |
| Medium · performance | `context.py:151–152`, `memory.py:88–114,144–155`, `knowledge.py:399–436` and `work.py:158–188`. Initial compilation opened memory twice. Revisions parsed unchanged documents. Every event opened a new database connection and deep-copied a growing job. | [Measured repair](stabilization-results.md#latency-and-cost), [matched profiler](../benchmarks/profile_runtime.py) and [freshness tests](../tests/test_freshness.py). Timeline reads remain more expensive. |
| Medium · false readiness | `benchmarks/local_models.py:245–250,298–300,361–383`. A completed comparison could contain skips, absent placement or failed answers. An exit code alone cannot qualify a GPU. | Preserve that data collector. The [diagnostic](../benchmarks/diagnostics.py) has a separate success condition. [Injected failures](../tests/test_diagnostics.py) cover partial mocks, missing telemetry, CPU spill, tag changes, malformed answers and failure to interrupt. |

### Reproduce the original failures

From the current checkout with the frozen environment installed, run the nine compatible tests against the unmodified base. The tenth exercises the new lease API and is intentionally excluded from the base run. Expect nine failures on the base and all ten passing on the new build.

```sh
root=$PWD
base=$(mktemp -d)
git archive ffddafb src tests skills benchmarks | tar -x -C "$base"
(cd "$base" && PYTHONPATH="src:$root/tests" "$root/.venv/bin/python" - <<'PY'
import unittest
from test_runtime_boundaries import RuntimeBoundaries
suite = unittest.TestSuite(RuntimeBoundaries(n)
    for n in unittest.defaultTestLoader.getTestCaseNames(RuntimeBoundaries)
    if n != "test_other_process_cannot_take_live_account")
result = unittest.TextTestRunner(verbosity=2).run(suite)
assert len(result.failures) == 9 and not result.errors
PY
)
PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -p 'test_runtime_boundaries.py' -v
```

A further pre-release fault concerned new snapshot integrity. Removing an empty vault directory did not change a file-only manifest. Directory markers now bind the tree. [The regression](../tests/test_snapshots.py) requires rejection before publication.

## Risks and improvement opportunities

- **Coupling and duplication.** An AST count of top-level relative `from .module import ...` edges, excluding `__init__.py`, went from 39 modules and 133 edges to 43 and 144. Both graphs sorted with `graphlib.TopologicalSorter`. This excludes conditional, dynamic and type-only imports. PRIME remains the composition root with 18 direct edges. Investigations went from 10 to 11. Keep the latter responsible for authorization and lifecycle, with the [closed registry](experiments.md) owning experiment semantics. Replaced the retrieval-only worker dispatch, redundant per-snapshot deep copies and the full-board scan on agenda wakes. Keep separate independent verification, even where it resembles scoring.
- **Ownership and failure semantics.** The [state ledger](state-recovery.md) distinguishes the three SQLite authorities, source vault and rebuildable views. No fourth persistent agenda or vector database was justified. OS locks on a trusted local host do not coordinate multiple machines. Real external adapters still need idempotency and authoritative reconciliation.
- **Cognition and evidence.** The [controller](../src/violett/prime/cognition.py) and [experimental policy](metacognition.md) share one dispatch path. Existing ceilings and refusal behavior stayed in place. Simulated repair wins concentrate in two injected error classes. [Attention](attention.md) can decline work that controls must attempt. [Epistemics](../src/violett/prime/epistemics.py) verifies scoped claims and expiry, with no calibration for natural-language certainty. A scripted provider cannot validate real tool judgment. [Forge](transfer.md) delivers one controlled fixture. Evolution proposes only.
- **Residual boundaries.** Test sessions, trusted adapters and private local directories remain prerequisites. No real credentials, hostile code, arbitrary imports or personal data were used. Full vault scans scale with eligible bytes. OS-specific confinement, independent real corpora, retention, multiday stability, Windows hardware and blinded acceptance remain release gates. See [Windows containment](experiments.md#windows-containment-decision) and [the requirements matrix](executive-requirements.md).
