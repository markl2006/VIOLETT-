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
