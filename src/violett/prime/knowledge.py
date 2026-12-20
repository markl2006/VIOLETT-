"""Opt-in, account-local knowledge store. Only the trusted host can review records."""

import asyncio
import json
import math
import re
import sqlite3
from collections.abc import Callable, Mapping, Sequence
from contextlib import closing
from dataclasses import asdict, replace
from hashlib import sha256
from pathlib import Path
from time import time
from typing import TypeVar

from .associations import Edge, Relation, Support
from .knowledge_search import LocalSearch, Record, compact, resolve
from .learning import experiences
from .memory import Note, VaultMemory, _check_project
from .storage import VERSION, connect
from .types import BrainRequest, Sensitivity, Status, UserContext
from .work import WorkStore

_T = TypeVar("_T")
_SCHEMA = """
CREATE TABLE IF NOT EXISTS owner (
    singleton INTEGER PRIMARY KEY CHECK(singleton=1), uid TEXT NOT NULL, revision INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS namespace (
    singleton INTEGER PRIMARY KEY CHECK(singleton=1), salt BLOB NOT NULL
);
INSERT OR IGNORE INTO namespace VALUES(1, randomblob(32));
CREATE TABLE IF NOT EXISTS retired (digest BLOB PRIMARY KEY) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS items (
    id TEXT PRIMARY KEY, note TEXT NOT NULL, claim TEXT NOT NULL, confidence REAL NOT NULL,
    valid_from REAL NOT NULL, valid_until REAL, approved REAL
);
CREATE TABLE IF NOT EXISTS links (
    origin TEXT REFERENCES items(id) ON DELETE CASCADE,
    target TEXT REFERENCES items(id) ON DELETE CASCADE,
    relation TEXT, support TEXT, source TEXT, created REAL, valid_until REAL,
    PRIMARY KEY(origin, target, relation)
);
CREATE INDEX IF NOT EXISTS starts ON items(valid_from) WHERE approved IS NOT NULL;
CREATE INDEX IF NOT EXISTS ends ON items(valid_until) WHERE approved IS NOT NULL;
CREATE INDEX IF NOT EXISTS project_records ON items(json_extract(note, '$.project'), valid_from)
    WHERE approved IS NOT NULL;
CREATE INDEX IF NOT EXISTS invalid_intervals ON items(id)
    WHERE approved IS NOT NULL AND valid_until < valid_from;
CREATE INDEX IF NOT EXISTS link_ends ON links(valid_until);
"""
_ACTIVE = "approved IS NOT NULL AND valid_from <= ? AND (valid_until IS NULL OR valid_until > ?)"


def _decode(row: sqlite3.Row | None) -> Record:
    if row is None:
        raise LookupError("Record unavailable")
    values = json.loads(row["note"])
    values["sensitivity"] = Sensitivity(values["sensitivity"])
    return Record(
        Note(**values),
        row["claim"],
        row["confidence"],
        row["valid_from"],
        row["valid_until"],
        row["approved"],
    )


def _get(db: sqlite3.Connection, note_id: str, user: UserContext) -> Record:
    record = _decode(db.execute("SELECT * FROM items WHERE id=?", (note_id,)).fetchone())
    if user.project and user.project != record.note.project:
        raise LookupError("Record unavailable")
    return record


def _managed(db: sqlite3.Connection, now: float, user: UserContext) -> dict[str, Record]:
    return _active(
        [r for r in _records(db, now) if not user.project or r.note.project == user.project]
    )


def _retired_id(db: sqlite3.Connection, note_id: str, *, handoff: bool = False) -> bytes:
    salt = db.execute("SELECT salt FROM namespace").fetchone()[0]
    # A NUL prefix is impossible in a record ID. Keep retired handoffs separate
    # from retired identities so the predecessor can still be inspected and deleted.
    prefix = b"\0" if handoff else b""
    return sha256(salt + prefix + note_id.encode()).digest()


def _check_intervals(db: sqlite3.Connection) -> None:
    # An earlier writer could close a scheduled correction before its start.
    # The chain cannot be repaired by guessing which value its owner intended.
    if db.execute(
        "SELECT 1 FROM items WHERE approved IS NOT NULL AND valid_until < valid_from LIMIT 1"
    ).fetchone():
        raise ValueError("Invalid knowledge interval. Review the affected records offline.")


def _records(db: sqlite3.Connection, now: float, project: str | None = None) -> list[Record]:
    _check_intervals(db)
    sql = f"SELECT * FROM items WHERE {_ACTIVE}"
    args: tuple[float | str, ...] = (now, now)
    if project is not None:
        # Include complete claim groups for the source projects of explicitly
        # reviewed transfers. Only Edge.hint may surface one of their methods.
        sql += """
            AND json_extract(note, '$.project') IN (
                SELECT '' UNION SELECT ? UNION
                SELECT json_extract(src.note, '$.project') FROM links AS e
                JOIN items AS src ON src.id=e.origin
                JOIN items AS dst ON dst.id=e.target
                WHERE e.relation='transfer' AND (e.valid_until IS NULL OR e.valid_until>?)
                  AND json_extract(dst.note, '$.project')=?
            )"""
        args += (project, now, project)
    return [_decode(row) for row in db.execute(sql + " ORDER BY id", args)]


def _active(records: Sequence[Record]) -> dict[str, Record]:
    return {r.note.id: r for r in resolve(records)}


def _text_key(note: Note) -> str:
    return " ".join(note.text.casefold().split())


def _links(db: sqlite3.Connection, active: dict[str, Record], now: float) -> tuple[Edge, ...]:
    rows = db.execute(
        "SELECT * FROM links WHERE valid_until IS NULL OR valid_until > ? ORDER BY created DESC",
        (now,),
    )
    return tuple(
        Edge(a, b, Relation(r), Support(s), src, ts, end)
        for a, b, r, s, src, ts, end in rows
        if a in active and b in active
    )


def _label(value: str, limit: int, *, optional: bool = False) -> None:
    if (
        not isinstance(value, str)
        or len(value.encode()) > limit
        or (not (value.strip() and value.isprintable()) and not (optional and value == ""))
    ):
        raise ValueError("Invalid label")


def _number(value: float) -> None:
    if type(value) not in (int, float) or not math.isfinite(value):
        raise ValueError("Expected finite value")


def _expiry(now: float, until: float | None) -> None:
    if until is not None:
        _number(until)
        if until <= now:
            raise ValueError("Invalid validity interval")


class KnowledgeMemory:
    """Private, reviewed memory with transient, scoped lexical and vector indexes."""

    def __init__(
        self,
        roots: Mapping[str, Path],
        *,
        vault: VaultMemory | None = None,
        use_vectors: bool = True,
        word_vectors: Mapping[str, Sequence[float]] | None = None,
        clock: Callable[[], float] = time,
        limit: int = 8,
    ):
        VaultMemory(roots)  # Reuse the vault's disjoint-root check.
        if vault is not None and vault._roots != dict(roots):
            raise ValueError("Mismatched account roots")
        if type(use_vectors) is not bool:
            raise TypeError("Expected boolean vector setting")
        if type(limit) is not int or not 1 <= limit <= 64:
            raise ValueError("Invalid retrieval limit")
        self._roots = dict(roots)
        self._vault = vault
        self._clock = clock
        self._search = LocalSearch(use_vectors, word_vectors)
        self._limit = limit
        for uid in roots:
            with closing(self._connect(uid)) as db, db:
                db.executescript(_SCHEMA)
                db.execute("INSERT OR IGNORE INTO owner VALUES(1,?,0)", (uid,))
                self._check_owner(db, uid)
                db.execute(f"PRAGMA user_version={VERSION}")

    def _connect(self, uid: str) -> sqlite3.Connection:
        if uid not in self._roots:
            raise PermissionError("Unknown account")
        root = self._roots[uid]
        file = root / "db" / "knowledge.sqlite3"
        db = connect(file, timeout=1)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA secure_delete=ON")
        return db

    @staticmethod
    def _check_owner(db: sqlite3.Connection, uid: str) -> None:
        row = db.execute("SELECT uid FROM owner").fetchone()
        if not row or row[0] != uid:
            raise PermissionError("Owner mismatch")

    async def _run(
        self,
        user: UserContext,
        action: Callable[[sqlite3.Connection, float], _T],
        *,
        change: bool = False,
        stage: bool = False,
    ) -> _T:
        def transact() -> _T:
            with closing(self._connect(user.uid)) as db, db:
                db.execute("BEGIN IMMEDIATE" if change or stage else "BEGIN")
                self._check_owner(db, user.uid)
                result = action(db, self._clock())
                if change:
                    db.execute("UPDATE owner SET revision=revision+1")
                return result

        return await asyncio.to_thread(transact)

    async def propose(
        self,
        user: UserContext,
        note: Note,
        *,
        key: str = "",
        confidence: float = 1.0,
        valid_from: float | None = None,
        valid_until: float | None = None,
    ) -> str:
        """Stage an immutable proposal. It is invisible until explicitly approved."""
        if user.project and user.project != note.project:
            raise PermissionError("Mismatched project")
        _label(note.source, 512)
        _label(note.project, 128, optional=True)
        _label(key, 128, optional=True)
        _label(note.kind, 64)
        _number(confidence)
        _label(note.supersedes, 128, optional=True)
        _label(note.id, 128)
        if not isinstance(note.text, str):
            raise TypeError("Expected note text")
        for name in [note.id] + ([note.supersedes] if note.supersedes else []):
            if not re.fullmatch(r"[\w-][\w.-]{0,127}", name) or re.fullmatch(
                r"(?:link|conflict)-[a-f0-9]{24}", name
            ):
                raise ValueError("Invalid record id")
        if (
            not note.text.strip()
            or len(note.text.encode()) > 8192
            or not 0 <= confidence <= 1
            or not isinstance(note.sensitivity, Sensitivity)
            or type(note.inferred) is not bool
            or note.id == note.supersedes
            or note.kind in {"conflict", "analogy", "association"}
            or (note.inferred and (note.supersedes or note.kind in {"goal", "method"}))
        ):
            raise ValueError("Invalid proposal")

        def stage(db: sqlite3.Connection, now: float) -> str:
            start = now if valid_from is None else valid_from
            _number(start)
            _expiry(max(now, start), valid_until)
            digest = _retired_id(db, note.id)
            if db.execute("SELECT 1 FROM retired WHERE digest=?", (digest,)).fetchone():
                raise ValueError("Retired record id")
            try:
                db.execute(
                    "INSERT INTO items VALUES (?,?,?,?,?,?,NULL)",
                    (note.id, json.dumps(asdict(note)), key, confidence, start, valid_until),
                )
            except sqlite3.IntegrityError as exc:
                raise ValueError("Duplicate record id") from exc
            return note.id

        return await self._run(user, stage, stage=True)

    async def inspect(self, user: UserContext, note_id: str) -> Record:
        return await self._run(user, lambda db, now: _get(db, note_id, user))

    async def approve(self, user: UserContext, note_id: str) -> None:
        def promote(db: sqlite3.Connection, now: float) -> None:
            draft = _get(db, note_id, user)
            _expiry(now, draft.valid_until)
            if draft.approved is not None:
                raise ValueError("Already reviewed")
            key = draft.key
            prior = draft.note.supersedes
            if prior:
                old = _get(db, prior, user)
                boundary = max(draft.valid_from, now)
                if (
                    old.approved is None
                    or boundary < old.valid_from
                    or (
                        old.valid_until is not None
                        and (old.valid_until <= now or boundary > old.valid_until)
                    )
                    or old.note.project != draft.note.project
                    or (key and old.key and key != old.key)
                ):
                    raise ValueError("Incompatible correction")
                # BEGIN IMMEDIATE serializes approvals. An already planned handoff
                # cannot be branched, even while its predecessor remains active.
                if db.execute(
                    """SELECT 1 FROM retired WHERE digest=?
                       UNION ALL SELECT 1 FROM items WHERE approved IS NOT NULL
                       AND json_extract(note, '$.supersedes')=? LIMIT 1""",
                    (_retired_id(db, prior, handoff=True), prior),
                ).fetchone():
                    raise ValueError("Predecessor already superseded")
                key = key or old.key
                # Closing the old interval permanently avoids resurrection if the
                # replacement later expires or is itself removed.
                db.execute(
                    "UPDATE items SET valid_until=? WHERE id=? AND (valid_until IS NULL OR valid_until>?)",
                    (boundary, prior, boundary),
                )
            db.execute("UPDATE items SET approved=?,claim=? WHERE id=?", (now, key, note_id))

        await self._run(user, promote, change=True)

    async def delete(self, user: UserContext, note_id: str) -> None:
        def remove(db: sqlite3.Connection, now: float) -> None:
            record = _get(db, note_id, user)
            if not db.execute("DELETE FROM items WHERE id=?", (note_id,)).rowcount:
                raise LookupError("Record unavailable")
            # Deleting a scheduled link must never free up a second branch.
            if record.approved is not None and record.note.supersedes:
                digest = _retired_id(db, record.note.supersedes, handoff=True)
                db.execute("INSERT OR IGNORE INTO retired VALUES(?)", (digest,))
            # The same transaction retires the identity even for an unapproved draft.
            db.execute("INSERT INTO retired VALUES(?)", (_retired_id(db, note_id),))

        await self._run(user, remove, change=True)

    async def review(self, user: UserContext, *, include_inactive: bool = False) -> tuple[Record, ...]:
        """Host-only lifecycle inspection. Pending records remain absent from retrieval."""
        def read(db: sqlite3.Connection, now: float) -> tuple[Record, ...]:
            rows = [_decode(row) for row in db.execute("SELECT * FROM items ORDER BY id")]
            return tuple(r for r in rows
                         if (not user.project or r.note.project == user.project)
                         and (include_inactive or r.valid_until is None or r.valid_until > now))

        return await self._run(user, read)

    async def retire(self, user: UserContext, note_id: str) -> None:
        """Host-authorized non-destructive retirement; never resurrect a predecessor."""
        def close(db: sqlite3.Connection, now: float) -> None:
            record = _get(db, note_id, user)
            if record.approved is None:
                raise ValueError("Approved record required")
            boundary = max(now, record.valid_from)
            if record.valid_until is not None and record.valid_until <= boundary:
                raise ValueError("Already retired")
            db.execute("UPDATE items SET valid_until=? WHERE id=?", (boundary, note_id))

        await self._run(user, close, change=True)

    async def consolidate(self, user: UserContext, store: WorkStore, task_id: str) -> str:
        """Propose an episode from a persisted, verified workflow. Never copy model prose."""
        job = await asyncio.to_thread(store.get, user, task_id)
        records = experiences([job])
        if (
            job.uid != user.uid
            or job.status is not Status.SUCCEEDED
            or not records
            or not job.results
        ):
            raise ValueError("Verified workflow required")
        events = await asyncio.to_thread(store.events, user, task_id)
        verified = tuple(e.fields.get("tool") for e in events if e.name == "verified")
        if verified != records[0].successful_actions or len(verified) != len(job.results):
            raise ValueError("Incomplete evidence")
        objective = records[0].objective[:512]
        actions = ", ".join(records[0].successful_actions)
        return await self.propose(
            user,
            Note(
                f"task-{task_id}",
                "episode",
                f"Objective: {objective}\nVerified actions: {actions}. Evidence retained on the task board.",
                f"task:{task_id}",
                job.request.project,
            ),
        )

    async def link(
        self,
        user: UserContext,
        origin: str,
        target: str,
        relation: Relation,
        *,
        source: str,
        support: Support,
        valid_until: float | None = None,
    ) -> None:
        """Record a host-reviewed relationship. Discovery never invokes this method."""
        _label(source, 512)

        def connect(db: sqlite3.Connection, now: float) -> None:
            _expiry(now, valid_until)
            active = _managed(db, now, user)
            if any(k not in active or active[k].note.kind == "conflict" for k in (origin, target)):
                raise LookupError("Inactive relationship endpoint")
            edge = Edge(origin, target, relation, support, source, now, valid_until)
            edge.validate(active[origin].note, active[target].note)
            try:
                db.execute("INSERT INTO links VALUES(?,?,?,?,?,?,?)", tuple(asdict(edge).values()))
            except sqlite3.IntegrityError as exc:
                raise ValueError("Duplicate relationship") from exc

        await self._run(user, connect, change=True)

    async def unlink(self, user: UserContext, origin: str, target: str, relation: Relation) -> None:
        def remove(db: sqlite3.Connection, now: float) -> None:
            _get(db, origin, user)
            _get(db, target, user)
            if not db.execute(
                "DELETE FROM links WHERE origin=? AND target=? AND relation=?",
                (origin, target, relation),
            ).rowcount:
                raise LookupError("Relationship unavailable")

        await self._run(user, remove, change=True)

    async def edges(self, user: UserContext) -> tuple[Edge, ...]:
        return await self._run(user, lambda db, now: _links(db, _managed(db, now, user), now))

    async def discover(self, user: UserContext, note_id: str) -> tuple[Edge, ...]:
        """Suggest same-project candidates for human review. No persistent changes."""

        def suggest(db: sqlite3.Connection, now: float) -> tuple[Edge, ...]:
            active = _managed(db, now, user)
            if note_id not in active:
                raise LookupError("Inactive record")
            seed = active[note_id].note
            linked = {
                e.target if e.origin == note_id else e.origin
                for e in _links(db, active, now)
                if note_id in (e.origin, e.target)
            }
            peers = [
                r
                for k, r in active.items()
                if k != note_id
                and k not in linked
                and r.note.project == seed.project
                and r.note.kind != "conflict"
            ]
            scores = self._search.score(seed.text, peers, now, pin=False)
            return tuple(
                Edge(note_id, k, Relation.RELATED, Support.HYPOTHESIS, seed.source, now)
                for k in sorted(scores, key=scores.__getitem__, reverse=True)[: self._limit]
            )

        return await self._run(user, suggest)

    def _view(
        self,
        db: sqlite3.Connection,
        now: float,
        user: UserContext,
        request: BrainRequest,
        *,
        include: bool,
    ) -> tuple[str, tuple[Note, ...]]:
        if not include:
            _check_intervals(db)
        # Each mutation increments revision. Between writes the latest crossed
        # start and end boundaries identify a stable interval, even if two
        # records exchange places at the same instant. No note decoding needed.
        version = db.execute(
            """SELECT uid, revision, salt,
               (SELECT max(valid_from) FROM items WHERE approved IS NOT NULL AND valid_from<=?),
               (SELECT max(valid_until) FROM items WHERE approved IS NOT NULL AND valid_until<=?),
               (SELECT max(valid_until) FROM links WHERE valid_until<=?)
               FROM owner CROSS JOIN namespace""",
            (now, now, now),
        ).fetchone()
        prefix = repr(tuple(version)).encode()
        if self._vault:
            return self._vault._read(user, request, include=include, database=prefix)
        return sha256(prefix).hexdigest(), ()

    async def revision(self, user: UserContext, request: BrainRequest) -> str:
        """Account-wide fingerprint independent of the current search terms."""
        _check_project(user, request)

        def fingerprint(db: sqlite3.Connection, now: float) -> str:
            return self._view(db, now, user, request, include=False)[0]

        return await self._run(user, fingerprint)

    async def snapshot(
        self, user: UserContext, request: BrainRequest
    ) -> tuple[str, tuple[Note, ...]]:
        """Read the revision and ranked records in one database read transaction."""
        _check_project(user, request)

        def search(db: sqlite3.Connection, now: float) -> tuple[str, tuple[Note, ...]]:
            version, vault = self._view(db, now, user, request, include=True)
            records = _records(db, now, request.project)
            active = _active(records)
            links = _links(db, active, now)
            visible = {k: r for k, r in active.items() if r.note.project in ("", request.project)}
            # A Markdown ID may coincide with a database ID in another project.
            # Only scoped database matches can seed a reviewed relationship.
            graph_ids = set(visible)
            for n in vault:
                if n.id in visible:
                    raise ValueError("Knowledge and vault IDs must be distinct")
                visible[n.id] = Record(n, confidence=0.5 if n.inferred else 1)
                records.append(visible[n.id])
            # Trust filtering, exact-ID searches and top-k ranking may exclude
            # a private duplicate. Its classification still applies to this text.
            levels: dict[str, Sensitivity] = {}
            for row in records:
                if row.note.project in ("", request.project):
                    key = _text_key(row.note)
                    levels[key] = max(levels.get(key, Sensitivity.P0), row.note.sensitivity)
            scores = self._search.score(request.text, list(visible.values()), now)
            direct = [visible[k].note for k in sorted(scores, key=scores.__getitem__, reverse=True)]
            hints = []
            graph_ids.intersection_update(scores)
            for edge in links:
                if edge.origin in graph_ids and edge.target in graph_ids:
                    continue
                for seed in (edge.target, edge.origin):
                    if seed in graph_ids:
                        hint = edge.hint(active[edge.origin].note, active[edge.target].note, seed)
                        if hint:
                            hints.append(hint)
            unique: dict[str, Note] = {}
            for note in direct + hints:
                key = _text_key(note)
                previous = unique.get(key)
                levels[key] = max(note.sensitivity, levels.get(key, Sensitivity.P0))
                if previous and (not previous.inferred or note.inferred):
                    note = previous
                unique[key] = replace(note, sensitivity=levels[key])
            return version, tuple(
                compact(n, request.text) for n in list(unique.values())[: self._limit]
            )

        return await self._run(user, search)

    async def retrieve(self, user: UserContext, request: BrainRequest) -> tuple[Note, ...]:
        _, notes = await self.snapshot(user, request)
        return notes
