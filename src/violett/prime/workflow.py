"""One authorized dispatch path for planned, skill and model-proposed actions."""

from asyncio import Event
from collections.abc import Awaitable, Callable
from hashlib import sha256
from secrets import compare_digest
from time import time
from typing import Protocol

from .actions import ActionError, ActionGateway, args_hash
from .builtins import source_refs
from .dialogue import Step
from .types import Sensitivity, Status, ToolCall, UserContext
from .work import Job


class Record(Protocol):
    def __call__(self, name: str, **fields: str | float) -> None: ...


def _ticket(step_id: str, digest: str, expires: float) -> str:
    return sha256(f"{step_id}/{digest}/{expires}".encode()).hexdigest()


async def _dispatch(
    job: Job,
    step: Step,
    index: int,
    user: UserContext,
    gateway: ActionGateway,
    record: Record,
    approval: str | None,
    *,
    proposed: bool,
) -> None:
    call = step.call
    step_id = f"{job.id}/{index}"
    record("requested", tool=call.name, args_hash=args_hash(call), step=index)
    decision = gateway.check(user, call, tainted=job.tainted)
    consequential = gateway.consequential(call)
    # Even a usually automatic write needs a fresh review when selected by a model.
    review = decision.needs_approval or (proposed and consequential)
    if review:
        if (
            not approval
            or job.approval_expires <= time()
            or not compare_digest(_ticket(step_id, decision.digest, job.approval_expires), approval)
        ):
            job.approval_expires = time() + 300
            job.approval_id = _ticket(step_id, decision.digest, job.approval_expires)
            job.preview = decision.preview
            job.status = Status.AWAITING_APPROVAL
            job.reply = f"Please review this action before it runs.\n{decision.preview}"
            record("approval_required", step=index)
            return
        job.approval_id = job.preview = ""
        job.approval_expires = 0
        record("approved", step=index, receipt=sha256(approval.encode()).hexdigest())

    job.approval_id = job.preview = ""
    job.approval_expires = 0
    job.in_flight = step_id
    job.uncertain = consequential
    record("dispatch", step=index)
    value = await gateway.run(
        user,
        call,
        tainted=job.tainted,
        step_id=step_id,
        approved_digest=decision.digest if review else None,
    )
    job.in_flight = ""
    job.uncertain = False
    job.tainted = True
    job.sensitivity = Sensitivity.P2
    step.result = value
    job.results.append(value)
    job.sources = tuple(dict.fromkeys(job.sources + source_refs(call, value)))
    job.status = Status.CHECKPOINTED
    record("verified", tool=call.name, step=index)


def _pending(job: Job, planned: tuple[ToolCall, ...]) -> list[Step]:
    if planned:
        # Preserve the original public Job.results layout of archived v2 snapshots.
        return [Step(call, 0, result) for call, result in zip(planned, job.results)] + [
            Step(call, 0) for call in planned[len(job.results) :]
        ]
    return job.dialogue.steps


async def execute(
    job: Job,
    gateway: ActionGateway,
    authenticate: Callable[[], UserContext],
    record: Record,
    approval: str | None,
    pause: Event,
    fresh: Callable[[], Awaitable[None]],
) -> None:
    """Continue the saved batch without repeating already observed steps."""
    planned = job.plan.calls
    steps = _pending(job, planned)
    if not 1 <= len(steps) <= job.budget.max_steps:
        raise ActionError("step_limit")
    for index, step in enumerate(steps):
        if step.complete:
            continue
        await fresh()
        try:
            await _dispatch(
                job, step, index, authenticate(), gateway, record, approval, proposed=not planned
            )
        except ActionError as exc:
            if exc.code in ("invalid_arguments", "not_allowed"):
                job.metrics.invalid_calls += 1
            if planned or job.uncertain or exc.code == "not_allowed":
                raise
            # Only sanitized failures from read-only tools may guide another attempt.
            job.in_flight = ""
            step.error = exc.code
            job.tainted = True
            job.status = Status.CHECKPOINTED
            record("observation_error", step=index, error=exc.code)
        approval = None
        if job.status is Status.AWAITING_APPROVAL:
            return
        if pause.is_set() and (not planned or index + 1 < len(steps)):
            job.reply = f"Paused after {len(job.results)} verified steps."
            return
        job.status = Status.RUNNING

    if planned:
        job.reply = "\n".join(f"{step.call.name} returned {step.result}" for step in steps)
        job.status = Status.SUCCEEDED
