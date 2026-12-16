"""Durable work board, transcript and event history for a single PRIME host."""

import json
import sqlite3
from collections.abc import Generator, Mapping
from contextlib import AbstractContextManager, ExitStack, closing, contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from time import time
from typing import Protocol
from uuid import uuid4

from .cognition import CognitiveState
from .dialogue import Dialogue, Metrics
from .planning import Plan, Route
from .storage import bind, check_identity, connect, exclusive
from .types import (
    BrainRequest,
    BrainResponse,
    Budget,
    Intent,
    Sensitivity,
    Status,
    ToolCall,
    UserContext,
)

TERMINAL = frozenset({Status.SUCCEEDED, Status.FAILED, Status.CANCELLED})


@dataclass
class Job:
    uid: str
    request: BrainRequest
    plan: Plan
    budget: Budget
    id: str = field(default_factory=lambda: uuid4().hex)
    status: Status = Status.QUEUED
    sensitivity: Sensitivity = Sensitivity.P2
    sources: tuple[str, ...] = ()
    corrections: tuple[str, ...] = ()
    results: list[str] = field(default_factory=list)
    tainted: bool = False
    in_flight: str = ""
    proposed: bool = False
    preview: str = ""
    approval_id: str = ""
    approval_expires: float = 0
    reply: str = ""
    error: str | None = None
    provider: str = ""
    reserved_micros: int = 0
    elapsed: float = 0
    dialogue: Dialogue = field(default_factory=Dialogue)
    metrics: Metrics = field(default_factory=Metrics)
    uncertain: bool = False
    cognition: CognitiveState | None = None

    def __post_init__(self) -> None:
        # Optimistic cursor is private to the process and excluded from the wire schema.
        self._seq = 0

    def response(self) -> BrainResponse:
        sources = self.sources if self.plan.route is Route.ANSWER else ()
        return BrainResponse(self.id, self.status, self.reply, sources, self.error)

    @classmethod
    def decode(cls, payload: str, seq: int = 0) -> "Job":
        values = json.loads(payload)
        cognition = values.pop("cognition", None)
        spec = values.pop("plan")
        contract = Plan(
            Intent(spec["intent"]),
            Route(spec["route"]),
            spec["criteria"],
            tuple(ToolCall(**call) for call in spec["calls"]),
            spec["skill"],
        )
        job = cls(
            request=BrainRequest(**values.pop("request")),
            plan=contract,
            budget=Budget(**values.pop("budget")),
            status=Status(values.pop("status")),
            sensitivity=Sensitivity(values.pop("sensitivity")),
            sources=tuple(values.pop("sources")),
            corrections=tuple(values.pop("corrections")),
            cognition=CognitiveState.decode(cognition) if cognition else None,
            dialogue=Dialogue.decode(values.pop("dialogue", {})),
            metrics=Metrics(**values.pop("metrics", {})),
            **values,
        )
        job._seq = seq
        return job


@dataclass(frozen=True)
class Event:
    task_id: str
    name: str
    fields: dict[str, str | float]
    timestamp: float = field(default_factory=time)


class WorkStore(Protocol):
    def lease(self, user: UserContext, task_id: str) -> AbstractContextManager[None]: ...
    def open_investigations(self, user: UserContext) -> list[Job]: ...
    def save(self, job: Job, event: Event) -> None: ...
    def append_revision(
        self, job: Job, event: Event, expected: int, *, erase: bool = False
    ) -> None: ...
    def get(self, user: UserContext, task_id: str) -> Job: ...
    def board(self, user: UserContext) -> list[Job]: ...
    def recent(self, user: UserContext, request: BrainRequest) -> tuple[Job, ...]: ...
    def history(self, user: UserContext, request: BrainRequest) -> tuple[str, ...]: ...
    def pending(self, user: UserContext, job: Job) -> tuple[str, ...]: ...
    def events(self, user: UserContext, task_id: str) -> list[Event]: ...


_SELECT = """SELECT payload, coalesce((SELECT max(seq) FROM events
             WHERE events.uid=jobs.uid AND task_id=jobs.id),0) FROM jobs """


class SQLiteWorkStore:
    """One writer process per account. Each small snapshot and event commit together."""

    def __init__(self, roots: Mapping[str, Path]):
        self._paths: dict[str, Path] = {}
        self._active: dict[str, tuple[ExitStack, set[str], sqlite3.Connection]] = {}
        for uid, root in roots.items():
            directory = root / "db"
            directory.mkdir(parents=True, exist_ok=True, mode=0o700)
            path = directory / "prime.sqlite3"
            if root.is_symlink() or directory.is_symlink() or path.is_symlink():
                raise ValueError("Invalid work store location")
            if path.exists() and path.stat().st_nlink != 1:
                raise ValueError("Invalid database link")
            if any(path.samefile(other) for other in self._paths.values() if path.exists()):
                raise ValueError("Shared database")
            self._paths[uid] = path
            with exclusive(directory), closing(connect(path)) as db, db:
                db.executescript("""
                    CREATE TABLE IF NOT EXISTS jobs (
                      id TEXT PRIMARY KEY, uid TEXT, conversation TEXT, project TEXT,
                      status TEXT, updated REAL, payload TEXT
                    );
                    CREATE INDEX IF NOT EXISTS history ON jobs(uid, conversation, project, updated);
                    CREATE INDEX IF NOT EXISTS open_work ON jobs(uid, updated DESC)
                      WHERE status NOT IN ('succeeded','failed','cancelled');
                    CREATE TABLE IF NOT EXISTS events (
                      seq INTEGER PRIMARY KEY, uid TEXT, task_id TEXT, name TEXT, fields TEXT, ts REAL
                    );
                    CREATE INDEX IF NOT EXISTS timeline ON events(uid, task_id, seq);
                """)
                bind(db, uid, "work")
                for (payload,) in db.execute(
                    "SELECT payload FROM jobs WHERE uid=? AND status IN ('queued','running')",
                    (uid,),
                ).fetchall():
                    job = Job.decode(payload)
                    # An unacknowledged dispatch may already have taken effect.
                    job.status = Status.BLOCKED if job.in_flight else Status.CHECKPOINTED
                    job.reply = (
                        "Review interrupted operation." if job.in_flight else "Ready to resume."
                    )
                    self._write(db, job, Event(job.id, "recovered", {"status": job.status}))

    def _connect(self, uid: str) -> sqlite3.Connection:
        if uid not in self._paths:
            raise PermissionError("Unknown account")
        db = connect(self._paths[uid])
        try:
            check_identity(db, uid, "work")
            return db
        except BaseException:
            db.close()
            raise

    @contextmanager
    def lease(self, user: UserContext, task_id: str) -> Generator[None, None, None]:
        # One event loop owns the store. Independent tasks share its account lease.
        uid = user.uid
        if uid not in self._paths:
            raise PermissionError("Unknown account")
        if uid not in self._active:
            with ExitStack() as opening:
                opening.enter_context(exclusive(self._paths[uid].parent))
                connection = opening.enter_context(closing(self._connect(uid)))
                self._active[uid] = opening.pop_all(), set(), connection
        stack, keys, _ = self._active[uid]
        if task_id in keys:
            raise BlockingIOError("Task is already executing")
        keys.add(task_id)
        try:
            yield
        finally:
            keys.remove(task_id)
            if not keys:
                del self._active[uid]
                stack.close()

    @contextmanager
    def _writer(self, uid: str) -> Generator[sqlite3.Connection, None, None]:
        if uid not in self._paths:
            raise PermissionError("Unknown account")
        if uid in self._active:
            db = self._active[uid][2]
            with db:
                db.execute("BEGIN IMMEDIATE")
                yield db
        else:
            with exclusive(self._paths[uid].parent), closing(self._connect(uid)) as db, db:
                db.execute("BEGIN IMMEDIATE")
                yield db

    @staticmethod
    def _append(db: sqlite3.Connection, uid: str, event: Event) -> int:
        cursor = db.execute(
            "INSERT INTO events(uid,task_id,name,fields,ts) VALUES(?,?,?,?,?)",
            (uid, event.task_id, event.name, json.dumps(event.fields), event.timestamp),
        )
        if cursor.lastrowid is None:
            raise RuntimeError("Missing event sequence")
        return cursor.lastrowid

    def _write(self, db: sqlite3.Connection, job: Job, event: Event) -> None:
        db.execute(
            """INSERT INTO jobs VALUES(?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
               status=excluded.status, updated=excluded.updated, payload=excluded.payload""",
            (
                job.id,
                job.uid,
                job.request.conversation,
                job.request.project,
                job.status,
                event.timestamp,
                json.dumps(
                    {k: v for k, v in vars(job).items() if k != "_seq"},
                    default=vars,
                    allow_nan=False,
                    separators=(",", ":"),
                ),
            ),
        )
        job._seq = self._append(db, job.uid, event)

    def save(self, job: Job, event: Event) -> None:
        if job.plan.route is Route.INVESTIGATION or job.id != event.task_id:
            raise ValueError("Agenda requires a checked revision")
        with self._writer(job.uid) as db:
            prior = db.execute(
                """
                  SELECT uid, json_extract(payload,'$.plan.route'),
                         (SELECT max(seq) FROM events WHERE uid=jobs.uid AND task_id=jobs.id)
                    FROM jobs WHERE id=?""",
                (job.id,),
            ).fetchone()
            if prior != ((job.uid, job.plan.route, job._seq) if job._seq else None):
                raise ValueError("Stale or invalid task revision")
            self._write(db, job, event)

    def append_revision(
        self, job: Job, event: Event, expected: int, *, erase: bool = False
    ) -> None:
        """The agenda is the task timeline. Never overwrite a newer receipt or a tombstone."""
        if job.plan.route is not Route.INVESTIGATION or event.task_id != job.id:
            raise ValueError("Invalid investigation")
        with self._writer(job.uid) as db:
            row = db.execute("SELECT payload FROM jobs WHERE id=?", (job.id,)).fetchone()
            count, last = db.execute(
                "SELECT count(*), max(seq) FROM events WHERE uid=? AND task_id=?",
                (job.uid, job.id),
            ).fetchone()
            if count != expected or bool(row) != bool(expected):
                raise ValueError("Stale revision")
            if row:
                prior = Job.decode(row[0])
                if (
                    prior.uid != job.uid
                    or prior.plan.route is not Route.INVESTIGATION
                    or db.execute("SELECT name FROM events WHERE seq=?", (last,)).fetchone()[0]
                    == "erased"
                ):
                    raise ValueError("Invalid prior revision")
            if erase:
                if event.name != "erased" or job.status is not Status.CANCELLED:
                    raise ValueError("Expected tombstone")
                db.execute("DELETE FROM events WHERE uid=? AND task_id=?", (job.uid, job.id))
            self._write(db, job, event)

    def get(self, user: UserContext, task_id: str) -> Job:
        with closing(self._connect(user.uid)) as db, db:
            row = db.execute(
                _SELECT + "WHERE uid=? AND id=? AND (?='' OR project=?)",
                (user.uid, task_id, user.project, user.project),
            ).fetchone()
            if row:
                return Job.decode(row[0], row[1])
            self._append(db, user.uid, Event("", "lookup_denied", {}))
        raise LookupError("Task unavailable")

    def board(self, user: UserContext) -> list[Job]:
        with closing(self._connect(user.uid)) as db:
            return [
                Job.decode(row[0], row[1])
                for row in db.execute(
                    _SELECT + "WHERE uid=? AND (?='' OR project=?) ORDER BY updated DESC",
                    (user.uid, user.project, user.project),
                )
            ]

    def open_investigations(self, user: UserContext) -> list[Job]:
        if user.project:
            return []
        with closing(self._connect(user.uid)) as db:
            return [
                Job.decode(row[0], row[1])
                for row in db.execute(
                    _SELECT
                    + """WHERE uid=? AND status NOT IN ('succeeded','failed','cancelled')
                 AND json_extract(payload,'$.plan.route')='investigation' ORDER BY updated DESC""",
                    (user.uid,),
                )
            ]

    def open_traces(self, user: UserContext) -> list[list[Event]]:
        """Read an owner's agenda in one snapshot, without loading job payloads."""
        if user.project:
            return []
        with closing(self._connect(user.uid)) as db:
            rows = db.execute(
                """SELECT j.id,e.name,e.fields,e.ts FROM jobs AS j
                   LEFT JOIN events AS e ON e.uid=j.uid AND e.task_id=j.id
                   WHERE j.uid=? AND j.status NOT IN ('succeeded','failed','cancelled')
                   AND json_extract(j.payload,'$.plan.route')='investigation'
                   ORDER BY j.updated DESC, j.rowid, e.seq""",
                (user.uid,),
            )
            traces: list[list[Event]] = []
            for task, name, fields, ts in rows:
                if name is None:
                    raise ValueError("Missing investigation timeline")
                if not traces or traces[-1][0].task_id != task:
                    traces.append([])
                traces[-1].append(Event(task, name, json.loads(fields), ts))
            return traces

    def history(self, user: UserContext, request: BrainRequest) -> tuple[str, ...]:
        return tuple(
            f"User: {job.request.text}\nPRIME: {job.reply}" for job in self.recent(user, request)
        )

    def recent(self, user: UserContext, request: BrainRequest) -> tuple[Job, ...]:
        if user.project and user.project != request.project:
            raise PermissionError("Mismatched project")
        with closing(self._connect(user.uid)) as db:
            return tuple(
                Job.decode(row[0], row[1])
                for row in db.execute(
                    _SELECT
                    + """WHERE uid=? AND conversation=? AND project=?
                   AND status='succeeded' AND json_extract(payload,'$.plan.route')!='investigation' ORDER BY updated DESC LIMIT 20""",
                    (user.uid, request.conversation, request.project),
                )
            )

    def pending(self, user: UserContext, job: Job) -> tuple[str, ...]:
        request = job.request
        if user.project and user.project != request.project:
            raise PermissionError("Mismatched project")
        with closing(self._connect(user.uid)) as db:
            # Filter before LIMIT so unrelated or stale checkpoints cannot
            # displace the current conversation. No full job decode is needed.
            rows = db.execute(
                """SELECT status, json_extract(payload, '$.request.text'),
                          json_array_length(payload, '$.results')
                   FROM jobs WHERE uid=? AND id!=? AND project=?
                   AND (project!='' OR conversation=?)
                   AND status NOT IN ('succeeded','failed','cancelled')
                   AND json_extract(payload,'$.plan.route')!='investigation'
                   AND coalesce(json_extract(payload,'$.dialogue.memory_revision'),'')=?
                   ORDER BY updated DESC LIMIT 16""",
                (
                    user.uid,
                    job.id,
                    request.project,
                    request.conversation,
                    job.dialogue.memory_revision,
                ),
            )
            return tuple(
                f"{status}: {text} ({count} steps verified)" for status, text, count in rows
            )

    def events(self, user: UserContext, task_id: str) -> list[Event]:
        with closing(self._connect(user.uid)) as db:
            return [
                Event(task_id, name, json.loads(fields), ts)
                for name, fields, ts in db.execute(
                    """SELECT name,fields,ts FROM events WHERE uid=? AND task_id=?
                           AND (?='' OR EXISTS(SELECT 1 FROM jobs WHERE id=task_id AND jobs.uid=events.uid AND project=?))
                           ORDER BY seq""",
                    (user.uid, task_id, user.project, user.project),
                )
            ]
