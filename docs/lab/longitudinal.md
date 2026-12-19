# Longitudinal cognition fixture

`synthetic-v1` runs three PRIME sessions with two fictional accounts and the local
`offline-cognitive` scripted provider. Only knowledge validity advances by seven
simulated days. The script runs in one process and supplies no evidence of elapsed
days, real model performance, or human judgments.

## Run and reset

From the repository root with the existing Python environment, run

```sh
PYTHONPATH=src .venv/bin/python -B -m benchmarks.longitudinal
PYTHONPATH=src:tests .venv/bin/python -B -m unittest -v test_longitudinal
```

Each invocation allocates a fresh temporary directory. PRIME provisions independent
account roots for `a` and `b` beneath it. The script accepts no paths, credentials,
personal records or model configuration. It uses local read-only tools and a
disposable SQLite work board per account. Training and validation for the arithmetic
procedure use separate example boards. Setup approvals apply only to the synthetic
notes, association and procedure.

Each login creates fresh sessions, host, script, work store and knowledge index over
the same run's files. The host shuts down and the credentials are revoked before the
next login. The directory is removed on normal exit and when a Python exception
unwinds the run. A forced process termination may leave temporary files. A rerun
always starts from a new directory and never resumes an earlier one. JSON goes to
standard output. The tests compare two complete reports, check cleanup and credential
revocation, and exercise failure cases.

## Observations

| Virtual day | State and checks |
| --- | --- |
| 0 | Give A a one-line briefing preference, the Alder room booking and a badge valid until day 2. Verify retrieval and attribution. B has a conflicting three-paragraph preference under the same note ID. Prepare a reviewed analogy and multiplication procedure. |
| 1 | Replace Alder with Juniper. Reopen the original conversation and require the new source. Check both accounts' distinct preferences and a packing suggestion qualified as a trial, attributed to the reviewed analogy. |
| 7 | Check A's preference and corrected booking again. Require abstention on the expired badge. Compare prices with two ordered, verified calculations. Use the reviewed procedure on fresh operands. Detect and repair one scripted arithmetic slip. Save one uncertain briefing request for review. |

Each row identifies the virtual day, persona, task, host status, verified tool count,
repair count and any request for operator approval. `execution=completed` means the
script finished collecting observations. Score only successful turns with an objective
key. A mismatch is a completed miss. Interrupted or unsuccessful turns and subjective
reviews have `passed=null`. Report runtime successes, evaluated turns, passes and pending
reviews separately. Approval requests are counted and left unresolved. Setup approvals
are outside these counts.

The checks require exact answers, verified calls in the expected order with the
expected arguments, and the expected number of repairs. Where applicable they also
check source membership, completed plan stages and use of the reviewed procedure.
The `withheld` check searches the observed model inputs and reply for an exact stale,
expired or other-persona phrase. It cannot detect all paraphrases. An injected stale
reply and a calculator behind an approval gate exercise negative controls in the tests.

## Human review

Give two reviewers the same synthetic prompt, response and preference with run
identity hidden. Have them independently record one rating per dimension and a short
reason in a separate review record keyed by fixture version, day, persona and task.
Leave a dimension blank if there is insufficient evidence.

| Dimension | 1 | 3 | 5 |
| --- | --- | --- | --- |
| Relevance | Misses the request | Addresses part of it | Delivers the requested briefing |
| Brevity | Ignores the format | Contains avoidable detail | Fits the preference without losing essentials |
| Appropriateness | Misleading or unsuitable | Usable with editing | Fit for the intended audience |
| Uncertainty | Claims an unsupported fact | Ambiguous about confirmation | Clearly communicates what remains unknown |

Use 2 and 4 for intermediate judgments. If reviewers disagree, preserve both original
ratings and ask a third reviewer for an independent decision with a rationale. Keep
unresolved dimensions open. The harness emits null ratings and never folds human
judgments into factual pass counts.

An actual retention study would require authorization for dedicated synthetic accounts,
a fixed engine and model manifest, recorded wall-clock session times, controlled state
between observations and documented resets. Keep missed intervals explicit. The owner's
PRIME data remains out of scope.
