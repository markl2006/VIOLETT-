"""PRIME hands a contract to Forge. Only a verified deliverable could close it."""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from time import time
from typing import Protocol
from uuid import uuid4

from .types import Budget, Status, UserContext


@dataclass(frozen=True)
class Scope:
    id: str
    uid: str
    task_id: str
    project: str
    resources: tuple[str, ...]
    operations: tuple[str, ...]
    expires: float


@dataclass(frozen=True)
class ForgeJob:
    user: UserContext
    goal: str
    project: str
    scope: Scope
    deliverables: tuple[str, ...]
    acceptance: tuple[str, ...]
    budget: Budget
    status: Status = Status.QUEUED
    checkpoints: tuple[str, ...] = ()


class Genesis(Protocol):
    async def submit(self, job: ForgeJob) -> str:
        """Idempotently queue the job and acknowledge its task ID."""
        ...

    async def cancel(self, user: UserContext, task_id: str) -> bool: ...


@dataclass(frozen=True)
class Forge:
    service: Genesis
    # Only an explicit (account, project) grant can authorize delegation.
    grants: Mapping[tuple[str, str], tuple[str, ...]]

    def contract(
        self, user: UserContext, task_id: str, project: str, goal: str, budget: Budget
    ) -> ForgeJob:
        resources = self.grants.get((user.uid, project))
        if resources is None:
            raise PermissionError("No Forge grant")
        scope = Scope(
            uuid4().hex, user.uid, task_id, project, resources, ("read",), time() + budget.seconds
        )
        return ForgeJob(
            user,
            goal,
            project,
            scope,
            (goal, "Manifest with sources, assumptions, limitations and reproduction steps"),
            ("Check the artifact against the goal", "Attach reproducible passing checks"),
            budget,
        )


class TestQueue:
    """A local acceptance queue with no worker or access to private files."""

    __test__ = False

    def __init__(self) -> None:
        self._jobs: dict[tuple[str, str], ForgeJob] = {}

    async def submit(self, job: ForgeJob) -> str:
        grant = job.scope
        if (
            grant.uid != job.user.uid
            or grant.project != job.project
            or grant.expires <= time()
            or grant.operations != ("read",)
            or job.status != Status.QUEUED
        ):
            raise PermissionError("Invalid job scope")
        key = job.user.uid, grant.task_id
        if self._jobs.setdefault(key, job) != job:
            raise ValueError("Conflicting submission")
        return grant.task_id

    def inspect(self, user: UserContext, task_id: str) -> ForgeJob:
        return self._jobs[user.uid, task_id]

    async def cancel(self, user: UserContext, task_id: str) -> bool:
        key = user.uid, task_id
        if key not in self._jobs:
            return False
        self._jobs[key] = replace(self._jobs[key], status=Status.CANCELLED)
        return True
