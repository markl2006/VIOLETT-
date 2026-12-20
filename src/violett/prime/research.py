"""GENESIS review-only improvement proposals and isolated development evaluations.

No method modifies source, deploys a candidate, reads personal memory, sends an
external message, or downloads a model. Host-supplied evaluators run only after
explicit review, using the same foreground-priority inference governor as PRIME.
"""

import asyncio
import json
import re
from collections.abc import Awaitable, Callable, Mapping
from contextlib import closing
from dataclasses import asdict, dataclass
from hashlib import sha256
from pathlib import Path
from time import monotonic
from typing import Protocol

from .memory import VaultMemory
from .priority import InferenceSlots
from .storage import connect
from .types import UserContext


class LocalResearchModel(Protocol):
    cloud: bool

    async def infer(self, prompt: str) -> str: ...


def _text(value: str, size: int = 2000) -> None:
    if type(value) is not str or not value.strip() or len(value.encode()) > size:
        raise ValueError("Invalid proposal description")


def _ids(values: tuple[str, ...]) -> None:
    if (
        type(values) is not tuple
        or not 1 <= len(values) <= 32
        or len(set(values)) != len(values)
        or any(
            type(v) is not str or not re.fullmatch(r"[A-Za-z0-9_.:/-]{1,160}", v) for v in values
        )
    ):
        raise ValueError("Invalid evidence or component references")


@dataclass(frozen=True)
class ImprovementProposal:
    observed_failure: str
    evidence: tuple[str, ...]
    hypothesis: str
    modification: str
    expected_effect: str
    components: tuple[str, ...]
    risk: str
    regression_tests: tuple[str, ...]
    evaluation_plan: str
    acceptance_criteria: str
    version: int = 1

    def __post_init__(self) -> None:
        if self.version != 1:
            raise ValueError("Unsupported proposal version")
        for value in (
            self.observed_failure,
            self.hypothesis,
            self.modification,
            self.expected_effect,
            self.risk,
            self.evaluation_plan,
            self.acceptance_criteria,
        ):
            _text(value)
        for value in (self.evidence, self.components, self.regression_tests):
            _ids(value)

    @property
    def id(self) -> str:
        return sha256(
            json.dumps(asdict(self), sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()


@dataclass(frozen=True)
class ResearchBudget:
    model_calls: int = 4
    output_chars: int = 16000
    seconds: float = 60

    def __post_init__(self) -> None:
        if (
            type(self.model_calls) is not int
            or not 0 <= self.model_calls <= 32
            or type(self.output_chars) is not int
            or not 1 <= self.output_chars <= 128000
            or type(self.seconds) not in (int, float)
            or not 0 < self.seconds <= 600
        ):
            raise ValueError("Invalid research budget")


@dataclass(frozen=True)
class DevelopmentExperiment:
    workspace: str
    protocol: str
    dataset: str
    rollback: str
    negative_controls: tuple[str, ...]
    budget: ResearchBudget = ResearchBudget()
    split: str = "development"
    isolated: bool = True

    def __post_init__(self) -> None:
        _text(self.workspace, 128)
        _text(self.protocol, 128)
        _text(self.dataset, 128)
        _text(self.rollback, 512)
        _ids(self.negative_controls)
        if not isinstance(self.budget, ResearchBudget):
            raise TypeError("Expected bounded research budget")
        if self.split != "development" or self.isolated is not True:
            raise PermissionError("Only isolated development experiments are permitted")


class ResearchLimit(Exception):
    pass


class ResearchSession:
    """All model admission passes through one cumulative budget and priority lease."""

    def __init__(
        self, model: LocalResearchModel | None, budget: ResearchBudget, slots: InferenceSlots
    ):
        if model is not None and model.cloud is not False:
            raise PermissionError("Research inference must be explicitly local")
        self.model, self.budget, self.slots = model, budget, slots
        self.calls = self.output_chars = 0
        self.started = monotonic()

    async def call(self, prompt: str) -> str:
        _text(prompt, 32000)
        if not self.model or self.calls >= self.budget.model_calls:
            raise ResearchLimit("model_call_budget")
        remaining = self.budget.seconds - (monotonic() - self.started)
        if remaining <= 0:
            raise ResearchLimit("deadline")
        async with self.slots.claim(research=True):
            self.calls += 1  # Attempted calls count, including failures and cancellation.
            async with asyncio.timeout(remaining):
                result = await self.model.infer(prompt)
        if not isinstance(result, str):
            raise ResearchLimit("invalid_inference")
        self.output_chars += len(result)
        if self.output_chars > self.budget.output_chars:
            raise ResearchLimit("output_budget")
        return result


@dataclass(frozen=True)
class ResearchReceipt:
    proposal_id: str
    status: str
    protocol: str
    dataset: str
    model_calls: int
    output_chars: int
    checks_passed: bool
    negative_controls_passed: bool
    elapsed_ms: int
    failure: str = ""
    deploy_authorized: bool = False


_SCHEMA = """
CREATE TABLE IF NOT EXISTS research_owner (singleton INTEGER PRIMARY KEY CHECK(singleton=1), uid TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS proposals (id TEXT PRIMARY KEY, project TEXT NOT NULL, body TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS research_receipts (id INTEGER PRIMARY KEY, proposal TEXT NOT NULL, body TEXT NOT NULL);
"""


class ImprovementRegistry:
    """Account-local evidence records; approval authorizes a test, never a deployment."""

    def __init__(self, roots: Mapping[str, Path], slots: InferenceSlots):
        VaultMemory(roots)  # Same disjoint, host-provisioned root invariant as PRIME memory.
        self.roots, self.slots = dict(roots), slots
        for uid in roots:
            with closing(self._db(uid)) as db, db:
                db.executescript(_SCHEMA)
                db.execute("INSERT OR IGNORE INTO research_owner VALUES(1,?)", (uid,))
                self._owner(db, uid)

    def _db(self, uid: str):
        if uid not in self.roots:
            raise PermissionError("Unknown research account")
        return connect(self.roots[uid] / "db" / "research.sqlite3", timeout=1)

    @staticmethod
    def _owner(db, uid: str) -> None:
        if db.execute("SELECT uid FROM research_owner").fetchone() != (uid,):
            raise PermissionError("Research owner mismatch")

    def record(
        self, user: UserContext, proposal: ImprovementProposal, *, authorized: bool = False
    ) -> str:
        if authorized is not True:
            raise PermissionError("Proposal recording requires host authorization")
        with closing(self._db(user.uid)) as db, db:
            self._owner(db, user.uid)
            existing = db.execute(
                "SELECT project FROM proposals WHERE id=?", (proposal.id,)
            ).fetchone()
            if existing and existing[0] != user.project:
                raise PermissionError("Proposal project mismatch")
            db.execute(
                "INSERT OR IGNORE INTO proposals VALUES(?,?,?)",
                (proposal.id, user.project, json.dumps(asdict(proposal))),
            )
        return proposal.id

    def inspect(self, user: UserContext, proposal_id: str) -> ImprovementProposal:
        with closing(self._db(user.uid)) as db:
            self._owner(db, user.uid)
            row = db.execute(
                "SELECT project,body FROM proposals WHERE id=?", (proposal_id,)
            ).fetchone()
        if not row or row[0] != user.project:
            raise LookupError("Proposal unavailable")
        body = json.loads(row[1])
        for name in ("evidence", "components", "regression_tests"):
            body[name] = tuple(body[name])
        return ImprovementProposal(**body)

    async def evaluate(
        self,
        user: UserContext,
        proposal_id: str,
        plan: DevelopmentExperiment,
        evaluator: Callable[[ImprovementProposal, ResearchSession], Awaitable[Mapping[str, bool]]],
        *,
        model: LocalResearchModel | None = None,
        authorized: bool = False,
    ) -> ResearchReceipt:
        if authorized is not True:
            raise PermissionError("Experiment requires host review")
        proposal = self.inspect(user, proposal_id)
        session = ResearchSession(model, plan.budget, self.slots)
        start = monotonic()
        checks = controls = False
        status, failure = "evaluated", ""
        cancelled = False
        try:
            async with asyncio.timeout(plan.budget.seconds):
                evidence = await evaluator(proposal, session)
            checks = evidence.get("checks_passed") is True
            controls = evidence.get("negative_controls_passed") is True
            if not checks or not controls:
                status, failure = "rejected", "checks_or_controls_failed"
        except ResearchLimit as exc:
            status, failure = "blocked", str(exc)
        except TimeoutError:
            status, failure = "blocked", "deadline"
        except BlockingIOError:
            status, failure = "deferred", "prime_priority"
        except asyncio.CancelledError:
            status, failure, cancelled = "cancelled", "interrupted", True
        except Exception:  # noqa: BLE001 - redact trusted adapter exception details
            status, failure = "failed", "evaluation_failure"
        receipt = ResearchReceipt(
            proposal_id,
            status,
            plan.protocol,
            plan.dataset,
            session.calls,
            session.output_chars,
            checks,
            controls,
            int((monotonic() - start) * 1000),
            failure,
        )
        with closing(self._db(user.uid)) as db, db:
            self._owner(db, user.uid)
            db.execute(
                "INSERT INTO research_receipts(proposal,body) VALUES(?,?)",
                (proposal_id, json.dumps(asdict(receipt))),
            )
        if cancelled:
            raise asyncio.CancelledError
        return receipt

    def receipts(self, user: UserContext, proposal_id: str) -> tuple[ResearchReceipt, ...]:
        self.inspect(user, proposal_id)
        with closing(self._db(user.uid)) as db:
            self._owner(db, user.uid)
            rows = db.execute(
                "SELECT body FROM research_receipts WHERE proposal=? ORDER BY id", (proposal_id,)
            ).fetchall()
        return tuple(ResearchReceipt(**json.loads(row[0])) for row in rows)
