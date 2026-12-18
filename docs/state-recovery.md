# PRIME state, upgrade and disaster recovery

The trusted host provisions exactly two separate account roots on local storage. Keep one event loop and one writer host. Grant access to the service identity only. Parent directories, installed code, session issuer and adapters are trusted. These controls do not protect against a hostile process with access to the same files. Do not put the database directory in a synced vault.

## Which copy is authoritative?

| State | Authoritative data | Recovery |
| --- | --- | --- |
| Work, conversation, tool receipts and research | Per-owner `db/prime.sqlite3`. Each job snapshot and ordered event commit in one transaction. | Inspect the last checkpoint. The normal task writer compares its last observed event sequence under `BEGIN IMMEDIATE`. An agenda write compares the stream length and respects terminal erasure. Only the agenda can write an investigation. |
| Agenda, attention input and beliefs about trials | Projections of the same operational history | Recompute from authorized events. The monitor fetches open investigations only. Discarded evidence, exhausted reservations and tombstones survive restart. |
| Explicit records and links | The optional `db/knowledge.sqlite3` owns reviewed records, validity, edges, salted retired IDs and revision. Obsidian owns its separate files under `vault/`. | Correct or delete at the source. The next context, action and generation boundaries recheck active records and vault bytes. Ranking, traversal, vector features and the per-owner digest pair can be discarded. No index restore is needed. Independent transcripts and backups have separate retention. |
| Procedure lifecycle | Optional `db/procedures.sqlite3` owns immutable examples, reviews, versions and uses, referencing private operational receipts. | Revalidate applicability, expiry and task evidence. Retire or roll back through the library. Observing an outcome is separate from committing it. Never replay a completed effect to repair missing bookkeeping. |
| Synthetic experiment reports | Opt-in exports outside private accounts | Verify against the matching source and dataset digests. They cannot authorize a job or install code. |

### Normal restart

The [work store](../src/violett/prime/work.py) holds a nonblocking OS lock on `db/.prime.lock` through recovery and while any worker for that owner runs. Different tasks in that loop can share its connection. Each write commits before the next await. Independent reads still check file and owner identity. A competing opener or writer should stop on a busy error. Never unlink a live lock. In a crash the OS releases the descriptor. Reviewed knowledge and methods use their own SQLite transactions. There is no distributed transaction, multiple-host scheduler or network filesystem support.

Queued or running jobs become checkpoints on reopen unless dispatch is outstanding. An unacknowledged operation becomes blocked. Check the external system by task and step ID before deciding on a new request. A verified step remains in the timeline and is skipped on resume. Losing the session invalidates the old consent digest. Request a new preview for the current authorized session. Expiry, a changed preview, taint or a changed plan cannot silently authorize the original call. A late Forge receipt triggers queue reconciliation. An unconfirmed cancellation stays blocked. A queue acknowledgment is insufficient proof of delivery.

## Upgrade from PR 7

Use the same quiescence, private backup and isolated rehearsal below. Schema version 1 remains in place. The stores add three rebuildable indexes, `open_work`, `project_records` and `invalid_intervals`. Check for SQLite JSON support, free space and startup time on a representative copy. The work log now persists an explicit goal candidate and the exact approval binding. See [legacy approvals](experiments.md) before reviewing old results.

On the isolated knowledge copy, review approved rows where `valid_until < valid_from`. The adapter refuses active knowledge reads for an affected account. Inspect each chain with the owner, remove the affected records through the adapter and re-propose confirmed evidence with new IDs. Check for multiple successors and historical deletions separately. Earlier builds could erase the only link to a scheduled successor. A missing historical link cannot be reconstructed from a closed interval alone. Never infer which value to reinstate or edit the production database directly. Test exact activation and expiry boundaries before enabling the account. The [correction tests](../tests/test_correction_integrity.py) cover these boundaries.

## Upgrade from the PR 6 build

1. Stop admissions, finish or reconcile work and stop both account writers, editors and sync tools. Quiesce any external Forge queue. Retain an offline private copy of **both complete roots**, including SQLite sidecars, with the matching previous binary and configuration. Protect these copies and test restoration in isolation before upgrade. The new export API expects initialized version 1 stores.
2. Start with a disposable copy, new sessions, empty exploration grants and no outbound adapters. Open the work store and each enabled library with the correct owner map. The [shared checks](../src/violett/prime/storage.py) accept SQLite user versions 0 and 1 only. Work and procedure stores check existing owner columns and add a singleton store kind and owner binding. Knowledge checks its existing owner. The upgrade adds metadata, indexes and `user_version=1`. An empty legacy store depends on the trusted initial mapping. Job JSON and existing events stay intact. Missing family fields mean retrieval.
3. Stop if any store rejects its owner or version. Initialization is per file. Discard a partially upgraded copy and investigate against the untouched original. Compare both accounts, job IDs, receipts, review state, deletions, scopes and pending external work. Run the [migration tests](../tests/test_snapshots.py) and [process recovery suite](../tests/test_recovery.py) on synthetic data before admitting work.

## Coordinated export and restore

Use the [snapshot API](../src/violett/prime/snapshots.py) offline with the same quiescence rules. This example uses placeholder locations and owners. Use private, access-controlled, encrypted storage and separately protect the trusted manifest digest. The snapshot is plaintext and its hash alone cannot authenticate an untrusted backup.

```python
from pathlib import Path
from violett.prime.snapshots import backup, restore

owners = ("alpha", "beta")
roots = {uid: Path("/private/live") / uid for uid in owners}
copy = Path("/private/offline/release-01")
digest = backup(roots, copy)
# Keep the returned digest independently. For a later recovery use that trusted value.
restore(copy, Path("/private/recovery-01"), expected_digest=digest, accounts=owners)
```

Both destinations must be new and outside the source. Export locks the accounts in a stable order, acquires SQLite write reservations on all present stores and uses SQLite backup readers to include committed WAL pages. It verifies database ownership and integrity, checks the entire vault copy against the original before and after and records files and directories in the manifest. It includes **all** vault contents, even files outside PRIME's reader. Credentials, other host files and external services are outside the backup. Keep the digest and copy private. Verify a second copy on durable media. Publication uses a staged rename, with no guarantee against power loss before filesystem flush.

Restore verifies the manifest, copied bytes, identities, schema, database integrity and foreign keys before publishing a new pair of roots. It blocks every unfinished ordinary job, clears pending tickets and cancels outstanding investigations. The original remains intact. Before connecting the restored host, revoke old sessions and grants, reconcile later deletions, corrections, procedure withdrawals and all external receipts since the cutoff. **An earlier snapshot can contain data deleted later.** Historical record approvals survive. Issue fresh credentials and reapprove any new work only after reconciliation. Test the restored roots with isolation canaries.

For binary rollback stop all work, reconcile effects, and restore the untouched pre-upgrade roots with their matching executable in isolation. Older decoders cannot consume new experiment records safely. Never point an older build at the upgraded live databases. Keep the new copy separately for reconciliation. See [the executive guide](autonomous-executive.md#deployment-and-rollback) for disabling individual capabilities.
