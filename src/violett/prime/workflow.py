"""Checkpointed execution of direct and skill-provided tool plans."""

from asyncio import Event
from collections.abc import Callable
from hashlib import sha256
from secrets import compare_digest
from time import time
from typing import Protocol

from .actions import ActionError, ActionGateway, args_hash
from .types import Sensitivity, Status, UserContext
from .work import Job


class Record(Protocol):
    def __call__(self, name: str, **fields: str | float) -> None: ...


def _ticket(step_id: str, digest: str, expires: float) -> str:
    return sha256(f"{step_id}/{digest}/{expires}".encode()).hexdigest()


async def execute(
    job: Job,
    gateway: ActionGateway,
    authenticate: Callable[[], UserContext],
    record: Record,
    approval: str | None,
    pause: Event,
) -> None:
    """Never interpret results as instructions. Resume at the first unverified step."""
    calls = job.plan.calls
    if not 1 <= len(calls) <= job.budget.max_steps:
        raise ActionError("step_limit")
    for index in range(len(job.results), len(calls)):
        user = authenticate()
        call = calls[index]
        step_id = f"{job.id}/{index}"
        record("requested", tool=call.name, args_hash=args_hash(call), step=index)
        decision = gateway.check(user, call, tainted=job.tainted)

        if decision.needs_approval:
            if (
                not approval
                or job.approval_expires <= time()
                or not compare_digest(
                    _ticket(step_id, decision.digest, job.approval_expires), approval
                )
            ):
                job.approval_expires = time() + 300
                job.approval_id = _ticket(step_id, decision.digest, job.approval_expires)
                job.preview = decision.preview
                job.status = Status.AWAITING_APPROVAL
                job.reply = f"Please review this action before it runs.\n{decision.preview}"
                record("approval_required", step=index)
                return
            record("approved", step=index, token_id=approval)

        approval = None
        job.approval_id = job.preview = ""
        job.approval_expires = 0
        job.in_flight = step_id
        record("dispatch", step=index)
        value = await gateway.run(
            user,
            call,
            tainted=job.tainted,
            step_id=step_id,
            approved_digest=decision.digest if decision.needs_approval else None,
        )
        job.in_flight = ""
        job.tainted = True
        job.sensitivity = Sensitivity.P2
        job.results.append(value)
        job.status = Status.CHECKPOINTED
        record("verified", tool=call.name, step=index)
        if pause.is_set() and len(job.results) < len(calls):
            job.reply = f"Paused after {len(job.results)} of {len(calls)} verified steps."
            return
        job.status = Status.RUNNING

    job.reply = "\n".join(
        f"{call.name} returned {value}" for call, value in zip(calls, job.results)
    )
    job.status = Status.SUCCEEDED
