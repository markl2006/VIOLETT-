# Reviewed knowledge and associations

[PRIME](prime.md) can use `KnowledgeMemory` in the existing `BrainDependencies.memory` slot. It is opt-in. The constructor creates `db/knowledge.sqlite3` under each provisioned account root. It leaves the work board and Obsidian files unchanged. A host that offers note tools should pass the same memory instance to the project gateway.

## Host review

Use roots from trusted configuration and a freshly authenticated `UserContext` from the session boundary. Keep writes, review, graph management and inspection outside the model tool registry. The application hosting these APIs is responsible for showing proposals to the owner, recording consent and supplying fresh record IDs. The example assumes the user has approved the displayed proposal before the final line.

```python
from violett.prime.knowledge import KnowledgeMemory
from violett.prime.memory import Note, VaultMemory

memory = KnowledgeMemory(roots, vault=VaultMemory(roots))
draft = await memory.propose(
    user,
    Note("eta-1", "fact", "Shipping delay is four days.", "contract#4", "logistics"),
    key="delivery latency",
    confidence=0.95,
)
record = await memory.inspect(user, draft)
# Display record, then obtain explicit approval.
await memory.approve(user, draft)
```

- `propose` stages an immutable record. Approval activates it within its validity interval. Times are Unix seconds, with an inclusive start and exclusive end. A persistent `goal` requires the same explicit approval and cannot be inferred. It supplies context and schedules no work.
- `consolidate(user, store, task_id)` drafts an episode only for a successful private job whose recorded actions and results match the sequence of verification receipts. It stores a bounded objective, action names and a task reference. Detailed evidence stays on the private board. The episode remains invisible until approved. A conversational turn alone creates no proposal.
- Supply a stable `key` for a single-valued property. Within the project, confirmed evidence takes precedence over inference. Different active values under that key yield a request for clarification with source references. The store does not infer contradictions from unrelated free text.
- Approve a correction with a fresh ID and `supersedes="eta-1"`. It inherits the prior claim key when omitted. The handoff occurs at the later of approval and the proposed start. It may coincide with the predecessor's start or scheduled end, but cannot precede that start, bridge a gap or replace an already expired record. The change closes the predecessor atomically. To amend a scheduled change, correct its successor in chronological order. Two approved successors of one ID are forbidden, even for unkeyed notes.
- Expiry or deletion never extends the old interval. Removing a scheduled replacement can leave an interval without evidence. Its predecessor stays closed to additional successors through a separate salted digest with a NUL prefix in the retirement table. Removing an unapproved draft consumes no handoff. Expired records remain inspectable.
- `delete(user, note_id)` removes the stored record and its incident links. In the same transaction the adapter retires the ID permanently for this account, even for a deleted draft. A delayed approval cannot activate another record under that ID. The retirement table stores only a SHA-256 digest of the ID with a random per-database salt. Use opaque random IDs because someone with database access can test guesses for predictable IDs. Lexical and vector features are transient, so subsequent searches cannot recover deleted records from a secondary index. This operation leaves independent source notes, job history and backups intact. It does not promise forensic erasure.

## Retrieval

Search reads approved, valid data from one account. It considers global and matching project notes, ranks by exact ID, corrections, lexical overlap, cosine similarity, confidence and recency, deduplicates repeated text and returns up to eight entries by default. It shortens long records to relevant excerpts while retaining references. Exact-ID lookup and corrections preserve the original content. The executive applies its separate context budget.

Repeated text inherits the highest sensitivity among valid, approved copies in scope, including inferred duplicates that lose to confirmed records and copies omitted by exact-ID search.

The local database uses a project and activation index. It also loads complete claim groups from source projects of reviewed transfers so conflicting methods cannot slip through. Ordinary search still scores only authorized global and project records. A reviewed transfer can produce only the allowed directional hint. See [retrieval accuracy and context costs](retrieval-quality.md).

The default CPU encoder uses character trigrams and a small explicit English concept vocabulary. For example, “delivery latency” can match “shipping delay”. This is a deterministic feature test, with limited paraphrase coverage. Set `use_vectors=False` for a lexical comparison, or pass approved local `word_vectors` as equal-width finite number sequences for additional terms. There is no model download, remote embedding call or training. Retrieval scans the small local corpus on each request. Evaluate larger corpora before deploying this configuration.

Supplying `vault=VaultMemory(roots)` reuses the [existing Markdown format](prime.md), read-only file traversal and confirmed supersession rules. Edit vault records in Obsidian. Both adapters enforce the project bound to a scoped session. Global records can appear alongside the requested project. A Markdown correction retires only another Markdown record in the same project, with global records forming a separate scope. A missing or out-of-scope predecessor gives the note no correction priority. Database corrections only target database records.

Keep IDs distinct across records visible together. A Markdown ID matching a database ID in a different project cannot retrieve that project's graph links. Only active database matches can initiate graph expansion.

Standalone `VaultMemory` hashes all active Markdown records visible to the request, independently of search terms. An in-place edit, removal or change of visible scope invalidates old conversation context and paused proposals. The adapter reads the files afresh to detect edits that preserve modification time and file size. Earlier unversioned snapshots may require a fresh request.

`KnowledgeMemory` fingerprints the database identity, write revision and most recent activation or expiry boundaries across the account. SQLite indexes support these checks without decoding note bodies. Make database changes through this adapter so the write revision advances. The optional Obsidian vault is read afresh on each check because edits can preserve file size and modification time. This deliberately invalidates stale conversation context even when a deleted or expired record no longer matches the query. It can also invalidate a conversation after a change in an unrelated project. SQLite work runs off the event loop. If an awaiting caller is cancelled, a transaction already running in the worker may still commit. Inspect state before retrying a write.

### Freshness and retrieval cost

Both adapters implement `await snapshot(user, request)`, returning the revision and ranked notes together. For a new conversation turn that needs memory, this uses one vault walk and, for reviewed knowledge, one read transaction. The two stores have no shared transaction. PRIME rechecks freshness around generation and before dispatch. Resumed turns still check the saved revision before retrieval. A custom adapter can implement `retrieve` and `revision` separately. To opt into combined reads, define `snapshot` directly on the concrete adapter and enforce the same authorization and scoping there.

Every check reopens the allowed directories and Markdown files relative to pinned POSIX descriptors or [Windows handles](windows-compatibility.md). It validates file type, size and link count, and reads the current bytes. A read error aborts the check. After each successful walk the adapter retains one pair of SHA-256 digests per account. One covers the project, database revision when present, paths and file contents. The other preserves the existing parsed revision used by saved conversations. A matching first digest lets a revision-only check reuse the second digest and skip Markdown parsing. The adapter retains no file contents or ranked results between calls. Retrieval always parses the current files. This design still reads the full allowed tree into temporary memory on each check and targets small test vaults.

## Reviewed graph

Each node is an approved note with a kind such as `user`, `preference`, `project`, `goal`, `concept`, `principle`, `file`, `decision`, `constraint`, `action`, `experiment`, `outcome`, `method` or `skill`. Use `discover(user, note_id)` to suggest related records within the same project. The suggestions are transient hypotheses. Call `link` only after reviewing the source and both endpoints. The owner can inspect active edges with `edges(user)` and revoke a link with `unlink(user, origin, target, relation)`.

```python
from violett.prime.associations import Relation, Support

# Both records are already approved by this owner in different projects.
await memory.link(
    user,
    "tested-batching-method",
    "queue-reduction-goal",
    Relation.TRANSFER,
    source="review#12",
    support=Support.ANALOGY,
)
```

Links carry a type, creation time, source, optional expiry and reviewer-supplied evidence level. A verified association can retrieve the adjacent note. Supported inferences, hypotheses and analogies retain explicit uncertainty. Expansion stops after one hop. Only an explicitly reviewed transfer can surface a method in another project, in the direction of the target. Review the method text and link source for disclosure before linking. They appear as an inferred analogy requiring a target-specific applicability check. No link promotes a skill, proves applicability or grants execution rights. A reviewer must validate the method in the target setting separately.

## Offline checks

```sh
PYTHONPATH=src uv run --frozen --python 3.11 python -m unittest discover -s tests -p 'test_knowledge*.py' -v
PYTHONPATH=src uv run --frozen --python 3.11 python -m unittest discover -s tests -p 'test_freshness*.py' -v
```

Run the same profiler against two source trees from a checkout with a Python 3.11 environment. Set `BASE` to the unpacked baseline tree. The script imports the code and smoke fixtures from the working directory.

```sh
HEAD_DIR="$PWD"
for TREE in "$BASE" "$HEAD_DIR"; do
  (cd "$TREE" && PYTHONPATH=src:. "$HEAD_DIR/.venv/bin/python" "$HEAD_DIR/benchmarks/profile_runtime.py" --repeats 5 --json)
done
```

The profiler grades all 27 offline smoke cases, then repeats the three-tool `east` case with 16 approved records in the database alongside the vault. Every sample uses a fresh fixture. Cold measures its first scored turn after required setup, which may already include prior conversation turns. Warm adds an untimed revision check, retrieval and work-history read. The order alternates across repetitions. Neither condition flushes OS caches. Timeline replay is timed separately after each turn. Timers inside a turn are inclusive and overlap. For example, `work.save` includes `work.json` and, where used, `work.asdict`. Compare their totals separately. The baseline `vault.scan` timer covers file reads and parsing. The combined adapter's timer also includes digest work and scope selection. Per-stage median and nearest-rank p95 use cumulative time per turn, including zero when a stage is skipped. Instrumentation adds overhead, so use the uninstrumented benchmark for end-to-end latency.
