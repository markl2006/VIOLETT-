# Reviewed procedures

PRIME can reuse a verified tool sequence for a recurring arithmetic task. The host puts the method in private context as an inferred hint. The model still needs fresh inputs, current tool grants and successful receipts. Procedures have no executable payload, approval token or authority to change permissions.

## Reproduce the offline check

From a checkout with the project environment installed, run the following command.

```sh
PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -p 'test_procedures*.py' -v
```

[The controlled experiment](../tests/test_procedures.py) runs the real executive, gateway and SQLite stores with synthetic accounts and a scripted provider. Three distinct verified multiplication examples establish a pattern. An invalid proposal contributes failure evidence. For two new questions the fixture deliberately needs a method hint. The baseline answers 0/2 correctly and the assisted run answers 2/2. After owner approval and a database reopen, a third new question returns the verified product 70. These results establish that the workflow works under controlled conditions. They provide no estimate of Qwen accuracy or hardware performance. Model parameters remain unchanged.

## Host integration

Construct `ProcedureLibrary(roots, store)` with the same trusted per-account roots and private work store as PRIME. Pass the instance through `BrainDependencies(procedures=library, ...)`. Each account gets a separate `db/procedures.sqlite3` when the library is constructed. Existing task databases, vault notes and skill manifests stay unchanged.

The host authenticates the owner before every review operation. Keep these methods outside model tools. The following calls belong to the review workflow.

```python
candidate = await library.propose(user, selected_task_ids)
failures = await library.failed_approaches(user, candidate.source)
report = await library.evaluate(user, candidate.source, held_out_cases, run_trial)
review = await library.inspect(user, candidate.source)
```

The owner reviews the exact source, method, evidence and comparison. Only an explicit approval of that version may trigger `await library.approve(user, reviewed_source, ttl_seconds=2_592_000)`. A passing comparison alone never activates a method. There is no background promotion or approval UI.

| Stage | Checks and stored evidence |
| --- | --- |
| Proposal | Select 3–32 distinct tasks from the same owner, project and operation. At least three successes must share a sequence of up to four verified calls ending in `calculate` or `add`. Earlier calls may only search or read project notes. The original job IDs link to successes, failed attempts and recoveries. |
| Applicability | The request must contain one unambiguous English operation cue for addition, subtraction, multiplication, division or percentage change. A percentage change requires a direction or change cue and a nonzero earlier baseline. Requests must contain two whole numbers or refer to data, notes, reports or similar records. For a direct calculation, both operand occurrences must match the request. Other inputs need confirmed, complete note text from earlier verified rounds. Slash commands are excluded. A hint contains controlled method names and assumptions, with no prior queries, operands or answers. |
| Evaluation | Supply 2–32 distinct `Trial(BrainRequest(...), expected)` cases in scope. Direct calculations are fingerprinted by operation and operands, ignoring wording and the order of operands for addition and multiplication. This rejects repeats and overlap with the selected examples. Each arm has a 30-second timeout. The library records case fingerprints, task IDs and outcomes. |
| Validation | Compare exact expected replies against persisted successful jobs. Assisted successes also need the candidate source and a matching verified tool path. Every assisted case must pass and the score must strictly improve over baseline. A tie or regression rejects that version. Incomplete trials confer no approval. |
| Use | A matching non-Instant answer request can receive the active hint when all required tools are still available. The unique source identifies the version. PRIME checks that source again before continuing a saved turn. |
| Retirement | Each completed exposure counts once by task ID. Three failed or blocked exposures suspend the version, including when failures arrive after retirement. The default approval lasts 30 days and the maximum is 365 days. Expiry and suspension leave no automatic fallback. |

## Experiment boundary and rollback

Implement `async run_trial(request, hint)` using isolated synthetic hosts. Return the actual `(BrainResponse, WorkStore)` pair from a fresh store for each arm. Use identical fixtures, model configuration, tool policy, authenticated account ID and budget. Allow only read-only trial tools. The baseline receives `None`, and the assisted host receives the candidate note via its private memory adapter. The scorer keeps the expected reply outside the model prompt.

The library checks source IDs, persisted jobs, provider names, budgets and tool receipts. Each trial account board must contain just its own trial job. This catches a reopened store with existing jobs after execution. The trusted harness must ensure independent fixtures, comparable model settings and genuinely novel examples. Text fingerprints for note-driven tasks cannot detect all paraphrases. The harness cannot distinguish test data previously seen by a model. Keep held-out material private and retain trial stores separately if full audit replay is needed.

Use `await library.rollback(user, current_source)` after an explicit owner decision to withdraw the current version. It restores the most recent eligible earlier approval with its original deadline, or returns `None` when none remain. A delayed approval cannot override a newer approved version. Use `inspect` to check status, comparison results, exposure counts and failures. Exposure counts describe observed task outcomes and do not establish that the procedure caused them.
