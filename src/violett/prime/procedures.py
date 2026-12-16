"""Private, non-executable procedure hints learned from verified work."""

import asyncio
import json
import re
import sqlite3
from collections import Counter
from collections.abc import Awaitable, Callable, Generator, Mapping
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from hashlib import sha256
from pathlib import Path
from time import time
from uuid import uuid4

from .actions import args_hash
from .learning import experiences
from .memory import Memory, Note
from .reference import REFERENCE, current_reference, subject, verified_reference
from .storage import bind, check_identity, connect
from .types import BrainRequest, BrainResponse, Status, UserContext
from .work import Job, WorkStore

# Applicability is intentionally narrower than general text similarity.
_CUES = {
    "add": r"\b(?:add|sum|total|plus|combined)\b",
    "subtract": r"\b(?:subtract|difference|minus|remaining)\b",
    "multiply": r"\b(?:multiply|times|product|multiplied)\b",
    "divide": r"\b(?:divide|quotient|split|divided)\b",
    "percent_change": r"\bpercent(?:age)?\b|%",
}
_INTEGER = re.compile(r"(?<![\w.+-])(?<!\d,)[+-]?\d{1,19}(?!\w|[.,]\d)")


def _integers(text: str) -> list[int]:
    """Extract whole signed operands without splitting decimals or grouped digits."""
    return [int(n) for n in _INTEGER.findall(text)]


def _operation(request: BrainRequest) -> str:
    if subject(request):
        return REFERENCE
    text = request.text.casefold()
    if text.lstrip().startswith("/"):
        return ""
    hits = [op for op, pattern in _CUES.items() if re.search(pattern, text)]
    if len(_integers(text)) != 2 and not re.search(
        r"\b(?:notes?|records?|figures?|data|values?|reports?|metrics?)\b", text
    ):
        return ""
    if hits == ["percent_change"] and not re.search(
        r"\b(?:change|growth|increase|decrease|rise|drop|grew|fell|decline)\b", text
    ):
        return ""
    return hits[0] if len(hits) == 1 else ""


def _fingerprint(request: BrainRequest) -> str:
    text = request.text.casefold()
    op, operands = _operation(request), _integers(text)
    if op == REFERENCE:
        key = json.dumps([op, subject(request)])
    elif len(operands) == 2:
        if op in ("add", "multiply"):
            operands.sort()
        elif op == "subtract" and re.search(r"\bsubtract\b.*\bfrom\b", text):
            operands.reverse()
        key = json.dumps([op, *operands])
    else:
        key = " ".join(re.findall(r"\w+", text))
    return sha256(key.encode()).hexdigest()


@dataclass(frozen=True)
class Trial:
    request: BrainRequest
    expected: str


# The host runs each arm in a clean sandbox. Expected answers stay with the scorer.
Runner = Callable[[BrainRequest, Note | None], Awaitable[tuple[BrainResponse, WorkStore]]]


@dataclass(frozen=True)
class Outcome:
    fingerprint: str
    baseline_id: str
    assisted_id: str
    baseline: bool
    assisted: bool


@dataclass(frozen=True)
class Evaluation:
    outcomes: tuple[Outcome, ...]

    @property
    def total(self) -> int:
        return len(self.outcomes)

    @property
    def baseline(self) -> int:
        return sum(o.baseline for o in self.outcomes)

    @property
    def assisted(self) -> int:
        return sum(o.assisted for o in self.outcomes)

    @property
    def regressions(self) -> int:
        return sum(o.baseline and not o.assisted for o in self.outcomes)

    @property
    def passed(self) -> bool:
        return self.total >= 2 and self.baseline < self.assisted == self.total


@dataclass(frozen=True)
class Procedure:
    source: str
    version: int
    project: str
    operation: str
    tools: tuple[str, ...]
    examples: tuple[str, ...]
    failed_tasks: tuple[str, ...]
    status: str
    expires: float
    report: Evaluation | None
    uses: int
    failures: int

    def hint(self) -> Note:
        method = " then ".join(self.tools)
        text = (
            f"Reviewed method for {self.operation}: {method}. "
            "Use only current verified inputs and check units. Ask if evidence is missing."
        )
        if self.operation == "percent_change":
            text += " Use the earlier value as the nonzero baseline and the later value second."
        if self.operation == REFERENCE:
            text = (
                f"Reviewed method for project references: {method}. Search for the record key. "
                "Read its only confirmed match by ID, including when the preview is clipped. "
                "Match the Record heading and return the unique Reference value followed by "
                "the source in brackets. Ask if missing or ambiguous."
            )
        return Note(
            self.source, "procedure", text, self.source, project=self.project, inferred=True
        )


def _verified(store: WorkStore, user: UserContext, job: Job) -> tuple[str, ...]:
    """Require receipt events and a supported method. Never copy argument values."""
    records = experiences([job])
    if not records:
        raise ValueError("Missing tool evidence")
    actions = records[0].successful_actions
    steps = job.dialogue.steps
    completed = [s for s in steps if s.result]
    if steps:
        calls = [s.call for s in completed]
        expected = [(i, s.call.name) for i, s in enumerate(steps) if s.result]
    else:
        calls = list(job.plan.calls)
        expected = list(enumerate(actions))
    events = store.events(user, job.id)
    requested = {
        e.fields.get("step"): e.fields.get("args_hash") for e in events if e.name == "requested"
    }
    verified = [
        (e.fields.get("step"), e.fields.get("tool")) for e in events if e.name == "verified"
    ]
    if (
        job.status != Status.SUCCEEDED
        or job.uid != user.uid
        or job.error
        or job.uncertain
        or not actions
        or len(actions) > 4
        or tuple(c.name for c in calls) != actions
        or len(job.results) != len(actions)
        or (steps and job.results != [s.result for s in completed])
        or not all(job.results)
        or verified != expected
        or any(requested.get(i) != args_hash(c) for (i, _), c in zip(expected, calls))
    ):
        raise ValueError("Missing verified workflow evidence")
    if subject(job.request):
        verified_reference(job)
        return actions
    if actions[-1] not in {"calculate", "add"} or not set(actions[:-1]) <= {
        "search_notes",
        "read_note",
    }:
        raise ValueError("Expected a verified read-only arithmetic workflow")
    op = "add" if actions[-1] == "add" else calls[-1].arguments.get("operation")
    if op not in _CUES or _operation(job.request) != op:
        raise ValueError("Operation does not match the objective")
    fields = ("a", "b") if actions[-1] == "add" else ("left", "right")
    operands = [calls[-1].arguments.get(k) for k in fields]
    available = _integers(job.request.text)
    if len(available) != 2:
        for step in completed[:-1]:
            if step.round >= completed[-1].round:
                continue
            data = json.loads(step.result)
            notes = data["notes"] if step.call.name == "search_notes" else [data]
            for note in notes:
                if note["status"] == "confirmed" and not note["truncated"]:
                    available.extend(_integers(note["text"]))
    if any(type(n) is not int for n in operands) or not Counter(operands) <= Counter(available):
        raise ValueError("Operands lack evidence in the request or prior confirmed notes")
    return actions


class ProcedureLibrary:
    """Host-only lifecycle methods. No procedure grants capabilities or dispatches a tool."""

    def __init__(
        self,
        roots: Mapping[str, Path],
        store: WorkStore,
        *,
        clock: Callable[[], float] = time,
        memory: Memory | None = None,
    ) -> None:
        self._store = store
        self._clock = clock
        self._memory = memory
        self._paths: dict[str, Path] = {}
        for uid, root in roots.items():
            path = root / "db" / "procedures.sqlite3"
            if root.is_symlink() or path.parent.is_symlink():
                raise ValueError("Invalid account root")
            path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
            if path.exists() and any(path.samefile(p) for p in self._paths.values()):
                raise ValueError("Shared procedure database")
            self._paths[uid] = path
            with self._db(uid, initialize=True) as db:
                db.executescript("""
                    CREATE TABLE IF NOT EXISTS versions (
                      uid TEXT, source TEXT PRIMARY KEY, version INTEGER, project TEXT,
                      operation TEXT, tools TEXT, examples TEXT, failed_tasks TEXT,
                      training TEXT, status TEXT, report TEXT, expires REAL DEFAULT 0,
                      UNIQUE(uid, project, operation, version)
                    );
                    CREATE UNIQUE INDEX IF NOT EXISTS one_active
                      ON versions(uid, project, operation) WHERE status='active';
                    CREATE TABLE IF NOT EXISTS uses (
                      uid TEXT, source TEXT, task TEXT, failed INTEGER, PRIMARY KEY(uid, task)
                    );
                    CREATE INDEX IF NOT EXISTS exposures ON uses(uid, source, failed);
                """)
                bind(db, uid, "procedures")

    @contextmanager
    def _db(
        self, uid: str, *, write: bool = False, initialize: bool = False
    ) -> Generator[sqlite3.Connection, None, None]:
        path = self._paths.get(uid)
        if path is None:
            raise PermissionError("Unknown account")
        with closing(connect(path)) as db, db:
            db.row_factory = sqlite3.Row
            if not initialize:
                check_identity(db, uid, "procedures")
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db

    def _get(self, db: sqlite3.Connection, user: UserContext, source: str) -> Procedure:
        uid = user.uid
        row = db.execute(
            "SELECT * FROM versions WHERE uid=? AND source=?", (uid, source)
        ).fetchone()
        if row is None or (user.project and user.project != row["project"]):
            raise LookupError("Procedure unavailable")
        uses, failures = db.execute(
            "SELECT COUNT(*), COALESCE(SUM(failed),0) FROM uses WHERE uid=? AND source=?",
            (uid, source),
        ).fetchone()
        report = None
        if row["report"]:
            report = Evaluation(tuple(Outcome(**o) for o in json.loads(row["report"])))
        status = row["status"]
        if status in ("active", "retired") and row["expires"] <= self._clock():
            status = "expired"
        return Procedure(
            source,
            row["version"],
            row["project"],
            row["operation"],
            tuple(json.loads(row["tools"])),
            tuple(json.loads(row["examples"])),
            tuple(json.loads(row["failed_tasks"])),
            status,
            row["expires"],
            report,
            uses,
            failures,
        )

    async def inspect(self, user: UserContext, source: str) -> Procedure:
        with self._db(user.uid) as db:
            item = self._get(db, user, source)
        if item.operation != REFERENCE or item.status not in (
            "proposed",
            "validated",
            "active",
            "retired",
        ):
            return item
        if self._memory is None:
            raise PermissionError("Reference procedures require the current project memory")
        for task_id in item.examples:
            try:
                job = await asyncio.to_thread(self._store.get, user, task_id)
                if _verified(self._store, user, job) == item.tools and await current_reference(
                    user, job, self._memory
                ):
                    continue
            except (LookupError, ValueError):
                pass
            with self._db(user.uid, write=True) as db:
                db.execute(
                    """UPDATE versions SET status='revoked' WHERE uid=? AND source=?
                       AND status IN ('proposed','validated','active','retired')""",
                    (user.uid, source),
                )
                return self._get(db, user, source)
        # An owner may retire or withdraw a method during asynchronous source checks.
        with self._db(user.uid) as db:
            return self._get(db, user, source)

    async def failed_approaches(self, user: UserContext, source: str) -> dict[str, tuple[str, ...]]:
        """Owner review only. Resolve failure details from the original private receipts."""
        item = await self.inspect(user, source)
        result = {}
        for key in item.failed_tasks:
            job = await asyncio.to_thread(self._store.get, user, key)
            records = experiences([job])
            reasons = records[0].failed_approaches if records else ()
            if item.operation == REFERENCE and not reasons and job.status == Status.SUCCEEDED:
                # A completed reply can still fail the independent task check.
                if records and records[0].successful_actions == ("search_notes",):
                    reasons = ("missing_reference_read",)
                else:
                    reasons = ("unsupported_reference",)
            result[key] = reasons or (job.error or job.status.value,)
        return result

    async def failure_patterns(self, user: UserContext, source: str) -> dict[str, int]:
        attempts = await self.failed_approaches(user, source)
        return dict(Counter(reason for reasons in attempts.values() for reason in reasons))

    async def propose(self, user: UserContext, task_ids: tuple[str, ...]) -> Procedure:
        """A trusted review selects the examples. Reject repeated identical tasks."""
        if not 3 <= len(task_ids) <= 32:
            raise ValueError("Select three to 32 owner-scoped tasks")
        jobs = await asyncio.to_thread(lambda: [self._store.get(user, key) for key in task_ids])
        project, op = jobs[0].request.project, _operation(jobs[0].request)
        examples: list[str] = []
        failures: list[str] = []
        training: set[str] = set()
        paths: set[tuple[str, ...]] = set()
        for job in jobs:
            if (
                job.uid != user.uid
                or job.request.project != project
                or _operation(job.request) != op
            ):
                raise ValueError("Incompatible examples")
            training.add(_fingerprint(job.request))
            if job.status in (Status.BLOCKED, Status.FAILED):
                failures.append(job.id)
                continue
            try:
                paths.add(_verified(self._store, user, job))
            except ValueError:
                if op != REFERENCE or job.status is not Status.SUCCEEDED:
                    raise
                failures.append(job.id)
                continue
            if op == REFERENCE and (
                self._memory is None or not await current_reference(user, job, self._memory)
            ):
                raise ValueError("Reference training evidence is unavailable or stale")
            examples.append(job.id)
            if any(s.error for s in job.dialogue.steps):
                failures.append(job.id)
        if len(examples) < 3 or len(training) != len(jobs) or len(paths) != 1:
            raise ValueError("Need three distinct successes with a common method")
        with self._db(user.uid, write=True) as db:
            version = db.execute(
                "SELECT COALESCE(MAX(version),0)+1 FROM versions WHERE uid=? AND project=? AND operation=?",
                (user.uid, project, op),
            ).fetchone()[0]
            source = f"procedure:{uuid4().hex}@{version}"
            db.execute(
                """INSERT INTO versions(uid,source,version,project,operation,tools,examples,
                   failed_tasks,training,status) VALUES (?,?,?,?,?,?,?,?,?,'proposed')""",
                (
                    user.uid,
                    source,
                    version,
                    project,
                    op,
                    json.dumps(paths.pop()),
                    json.dumps(examples),
                    json.dumps(failures),
                    json.dumps(sorted(training)),
                ),
            )
            return self._get(db, user, source)

    async def evaluate(
        self, user: UserContext, source: str, cases: tuple[Trial, ...], run: Runner
    ) -> Evaluation:
        """Score both arms independently. Never trust a model-reported pass flag."""
        candidate = await self.inspect(user, source)
        with self._db(user.uid) as db:
            training = db.execute(
                "SELECT training FROM versions WHERE uid=? AND source=?", (user.uid, source)
            ).fetchone()[0]
        if candidate.status != "proposed" or not 2 <= len(cases) <= 32:
            raise ValueError("Expected an untested version and two to 32 held-out cases")
        seen = set(json.loads(training))
        for case in cases:
            key = _fingerprint(case.request)
            if (
                not case.expected.strip()
                or key in seen
                or case.request.project != candidate.project
                or _operation(case.request) != candidate.operation
            ):
                raise ValueError("Expected fresh applicable tasks")
            seen.add(key)
        ids = set(candidate.examples + candidate.failed_tasks)
        outcomes = []
        for case in cases:
            arms = []
            baseline: Job | None = None
            control_store: WorkStore | None = None
            for hint in (None, candidate.hint()):
                async with asyncio.timeout(30):
                    response, store = await run(case.request, hint)
                job = await asyncio.to_thread(store.get, user, response.task_id)
                board = await asyncio.to_thread(store.board, user)
                hints = {ref for ref in job.sources if ref.startswith("procedure:")}
                if (
                    job.id in ids
                    or job.uid != user.uid
                    or job.request != case.request
                    or job.response() != response
                    or store is self._store
                    or store is control_store
                    or len(board) != 1
                    or board[0].id != job.id
                    or not job.provider
                    or job.uncertain
                    or job.in_flight
                    or job.error in ("adapter_failed", "deadline_exceeded", "tool_timeout")
                    or job.status not in (Status.SUCCEEDED, Status.BLOCKED, Status.FAILED)
                    or hints != ({source} if hint else set())
                ):
                    raise ValueError("Invalid or replayed trial result")
                if baseline is None:
                    baseline = job
                    control_store = store
                elif (job.provider, job.budget) != (baseline.provider, baseline.budget):
                    raise ValueError("Trial changed model or budget")
                ids.add(job.id)
                passed = (
                    job.status is Status.SUCCEEDED and not job.error and job.reply == case.expected
                )
                if hint and passed:
                    try:
                        passed = _verified(store, user, job) == candidate.tools
                    except ValueError:
                        # Correct text alone is insufficient evidence of applying the method.
                        passed = False
                arms.append((job.id, passed))
            control, assisted = arms
            outcomes.append(
                Outcome(
                    _fingerprint(case.request), control[0], assisted[0], control[1], assisted[1]
                )
            )
        report = Evaluation(tuple(outcomes))
        if (
            candidate.operation == REFERENCE
            and (await self.inspect(user, source)).status != "proposed"
        ):
            raise ValueError("Review evidence changed during evaluation")
        with self._db(user.uid, write=True) as db:
            updated = db.execute(
                """UPDATE versions SET status=?, report=? WHERE uid=? AND source=? AND status='proposed'""",
                (
                    "validated" if report.passed else "rejected",
                    json.dumps([asdict(o) for o in outcomes]),
                    user.uid,
                    source,
                ),
            )
            if updated.rowcount != 1:
                raise ValueError("Version was already evaluated")
        return report

    async def approve(
        self, user: UserContext, source: str, *, ttl_seconds: float = 2592000
    ) -> Procedure:
        """Called by the host only after the owner reviews this exact immutable version."""
        if type(ttl_seconds) not in (float, int) or not 0 < ttl_seconds <= 365 * 86400:
            raise ValueError("Invalid approval lifetime")
        await self.inspect(user, source)
        with self._db(user.uid, write=True) as db:
            item = self._get(db, user, source)
            if item.status != "validated" or not item.report or not item.report.passed:
                raise PermissionError("Held-out improvement and owner review required")
            if db.execute(
                """SELECT 1 FROM versions WHERE uid=? AND project=? AND operation=?
                   AND version>? AND expires>0""",
                (user.uid, item.project, item.operation, item.version),
            ).fetchone():
                raise PermissionError("A newer version has already been approved")
            db.execute(
                """UPDATE versions SET status='retired' WHERE uid=? AND project=?
                   AND operation=? AND status='active'""",
                (user.uid, item.project, item.operation),
            )
            db.execute(
                "UPDATE versions SET status='active', expires=? WHERE uid=? AND source=?",
                (self._clock() + ttl_seconds, user.uid, source),
            )
            return self._get(db, user, source)

    async def rollback(self, user: UserContext, source: str) -> Procedure | None:
        with self._db(user.uid, write=True) as db:
            item = self._get(db, user, source)
            if item.status not in ("active", "suspended", "expired"):
                raise ValueError("Version is not current")
            update = db.execute(
                """UPDATE versions SET status='withdrawn' WHERE uid=? AND source=?
                   AND status IN ('active','suspended') AND NOT EXISTS
                   (SELECT 1 FROM versions WHERE uid=? AND project=? AND operation=?
                    AND status='active' AND source!=?)""",
                (user.uid, source, user.uid, item.project, item.operation, source),
            )
            if not update.rowcount:
                raise ValueError("Version is not current")
            prior = db.execute(
                """SELECT source FROM versions WHERE uid=? AND project=? AND operation=?
                   AND status='retired' AND expires>? AND version<? ORDER BY version DESC LIMIT 1""",
                (user.uid, item.project, item.operation, self._clock(), item.version),
            ).fetchone()
            if not prior:
                return None
            db.execute(
                "UPDATE versions SET status='active' WHERE uid=? AND source=?", (user.uid, prior[0])
            )
        restored = await self.inspect(user, prior[0])
        return restored if restored.status == "active" else None

    async def revision(self, user: UserContext, request: BrainRequest) -> str:
        if user.project and user.project != request.project:
            raise PermissionError("Mismatched project")
        with self._db(user.uid) as db:
            row = db.execute(
                """SELECT source FROM versions WHERE uid=? AND project=? AND operation=?
                   AND status='active' AND expires>?""",
                (user.uid, request.project, _operation(request), self._clock()),
            ).fetchone()
        if (
            row
            and subject(request)
            and (self._memory is None or (await self.inspect(user, row[0])).status != "active")
        ):
            return ""
        return str(row[0]) if row else ""

    async def suggest(
        self, user: UserContext, request: BrainRequest, tools: tuple[str, ...]
    ) -> Note | None:
        source = await self.revision(user, request)
        if not source:
            return None
        with self._db(user.uid) as db:
            item = self._get(db, user, source)
        if item.status != "active" or not set(item.tools) <= set(tools):
            return None
        return item.hint()

    async def observe(self, user: UserContext, job: Job, source: str) -> None:
        """Record an exposure once. Suspend repeatedly failing hints without promoting a replacement."""
        if user.uid != job.uid:
            raise PermissionError("Wrong owner")
        if source not in job.sources or job.status not in (
            Status.SUCCEEDED,
            Status.FAILED,
            Status.BLOCKED,
        ):
            return
        failed = job.status != Status.SUCCEEDED
        if not failed and subject(job.request):
            try:
                _verified(self._store, user, job)
            except ValueError:
                failed = True
        with self._db(user.uid, write=True) as db:
            item = self._get(db, user, source)
            if item.project != job.request.project or item.operation != _operation(job.request):
                raise ValueError("Procedure does not apply")
            db.execute(
                "INSERT OR IGNORE INTO uses VALUES(?,?,?,?)",
                (user.uid, source, job.id, int(failed)),
            )
            db.execute(
                """UPDATE versions SET status='suspended' WHERE uid=? AND source=?
                   AND status IN ('active','retired')
                   AND (SELECT COUNT(*) FROM uses WHERE uid=? AND source=? AND failed=1)>=3""",
                (user.uid, source, user.uid, source),
            )
