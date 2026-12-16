# Transfer beyond arithmetic and scoped delivery

## Reproduce the offline checks

Run from the checkout using the installed Python 3.11 environment. The commands create disposable synthetic accounts. They use scripted providers, the real PRIME execution loop and local SQLite stores.

```sh
PYTHONPATH=src .venv/bin/python -m unittest discover -s tests -p 'test_transfer*.py' -v
PYTHONPATH=src .venv/bin/python -m benchmarks.transfer --items 100
PYTHONPATH=src .venv/bin/python -m benchmarks.transfer_forge
```

### LRN-001 and Gate 5

The [procedure library](procedures.md) now accepts a second family of traces when the host provides `ProcedureLibrary(roots, store, memory=memory)`. Supply the same trusted project memory used by the gateway. Existing arithmetic procedures need no new dependency. There is no schema migration.

For example, a user asks “Find the reference for ITEM101 in project notes.” The supported English requests name one alphanumeric key in a nonempty project. The verifier checks that the owner searched for that key, got one confirmed match and read its exact ID in a later round. A complete read must match the preview, source and record heading. The response must give the single Reference value and the matching source in brackets. A search snippet alone cannot train this method.

The [synthetic experiment](../benchmarks/transfer.py) consolidates three verified demonstrations and two incomplete searches. The latter produced replies but lacked a full read. The owner can inspect those task IDs and the `missing_reference_read` count through `failure_patterns`. The reusable hint contains the method and preconditions, with no prior keys or answers. It can neither invoke a tool nor expand a grant.

The promotion check compares six fresh records with the same provider and budget. Memory cards alone solved four. Adding the candidate solved six and preserved both short and medium answers. A negative control deliberately breaks one previously correct answer. Even though the score rises from four to five, one regression rejects the candidate. Only the disposable fixture owner approves the successful version. Real activation requires the host's separate owner decision.

The final evaluation uses 100 more records disjoint from both training and validation. Short records fit the 280-character search preview, medium records fit a 512-character memory card, and long records require a full read. All arms have the same limits. A successful answer must match the expected reference and source. The approved arm must also have used its procedure and the two tool receipts.

| Scripted condition | Correct | Model rounds | Tool rounds | Input units | Output units | Total elapsed ms |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| No background, preview lookup | 33/100 | 200 | 100 | 526130 | 6363 | 557.08 |
| Memory card alone | 67/100 | 100 | 0 | 284045 | 2937 | 308.95 |
| Card and approved method | 100/100 | 300 | 200 | 1166803 | 11100 | 2034.01 |

The approved arm lost zero control successes and used three times as many model rounds as memory alone. Timings are one local run of the measured turns, excluding initial consolidation and validation. Units are conservative host estimates. The scripted reader explicitly recognizes a two-step method. This checks applicability, execution and verification under controlled clipping. It provides no estimate of Qwen accuracy, generalization to arbitrary documents, real user preference or GPU cost.

An active version applies only to matching owner, project, request syntax and available tools. Proposal, inspection, evaluation, approval and use recheck the underlying training records. Changes to text, confirmation, source or identity and missing records revoke that version when next checked. Restoration of a retired version rechecks its original witnesses. A revoked method requires a new proposal and review. Repeated invalid live outcomes suspend use even when a model returned fluent text. These checks concern method eligibility and after-turn accounting. They do not provide a general-purpose fact checker for replies. The original job receipts stay in the private board.

### EXE-001

The [Forge demonstration](../benchmarks/transfer_forge.py) starts a PRIME objective to index every row in a synthetic CSV. A read-only Forge contract names just `catalog.csv`. A test host consumes this contract and links the delegated task to a separate PRIME task. The read grant provides no delivery authority.

1. A scripted builder drops the last row. A typed checker using Python's CSV parser reports `missing OAK`.
2. The builder repairs the index once. A failed second check ends the demonstration with zero writes.
3. A separate scoped `deliver_index` tool needs the corrected candidate, passing validation, the original task linkage and an explicit approval of the exact preview. Withholding approval leaves the request pending.
4. The tool creates one exclusive local `index.json` inside the temporary owner directory. PRIME checkpoints the digest receipt. A reopened work store and fresh session resume from that receipt.
5. The harness compares the actual bytes with an independently parsed source, checks the approval and verified events, and records a `forge_verified` event with the child ID and SHA-256 digest. The expected digest is `2f98bdc8418ee8ffd079bbf3dda76559b4e3b1020d115a26255faefe0f36ca26`.

The demo reopens the SQLite work store after a verified effect. Existing conversation recovery tests separately cover process death before a receipt and required reconciliation. The queue is a test adapter. The harness has no persistent worker, arbitrary filesystem access, network capability or production delivery grant. The disposable files and local receipts are removed when the run exits.
