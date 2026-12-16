"""PRIME's executive. All entry points share one authenticated turn path."""

import asyncio
import logging
from collections.abc import AsyncGenerator, Callable
from contextlib import aclosing
from dataclasses import dataclass, field, replace
from time import monotonic

from .access import Sessions
from .actions import ActionError, ActionGateway, args_hash
from .context import DEFAULT_STYLE, for_round, retrieve
from .evidence import check_answer
from .generation import accept_calls, answer_text, generate
from .genesis import Forge
from .learning import Experience, experiences
from .memory import Memory
from .planning import Route, plan
from .routing import Inference, ModelError, ModelRouter
from .skills import SkillRegistry
from .types import (
    BrainEvent,
    BrainRequest,
    BrainResponse,
    Budget,
    EventKind,
    Sensitivity,
    Status,
    UserContext,
)
from .work import TERMINAL, Event, Job, WorkStore
from .workflow import Record, execute

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class BrainDependencies:
    sessions: Sessions
    store: WorkStore
    memory: Memory
    router: ModelRouter
    actions: ActionGateway
    skills: SkillRegistry = field(default_factory=SkillRegistry)
    forge: Forge | None = None
    budget: Budget = field(default_factory=Budget)
    classify_data: Callable[[UserContext, BrainRequest], Sensitivity] = lambda *_: Sensitivity.P2
    personality: str = DEFAULT_STYLE


@dataclass(frozen=True)
class _Worker:
    task: asyncio.Task[None]
    pause: asyncio.Event


class PrimeBrain:
    """One executive per host. Credentials are authenticated outside the request body."""

    def __init__(self, dependencies: BrainDependencies):
        self.deps = dependencies
        self._active: dict[tuple[str, str], _Worker] = {}
        self._closed = False

    async def shutdown(self) -> None:
        """Stop admission and close live model and tool streams. Paused work stays durable."""
        self._closed = True
        tasks = [w.task for w in self._active.values() if not w.task.done()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def _admit(self) -> None:
        if self._closed:
            raise RuntimeError("PRIME is shutting down")

    def inspect(self, credential: str, task_id: str) -> Job:
        return self.deps.store.get(self.deps.sessions.authenticate(credential), task_id)

    def board(self, credential: str) -> list[Job]:
        return self.deps.store.board(self.deps.sessions.authenticate(credential))

    def learning(self, credential: str) -> list[Experience]:
        return experiences(self.board(credential))

    async def handle(self, credential: str, request: BrainRequest) -> BrainResponse:
        return await self._collect(self.stream(credential, request))

    async def stream(
        self, credential: str, request: BrainRequest
    ) -> AsyncGenerator[BrainEvent, None]:
        self._admit()
        user = self.deps.sessions.authenticate(credential)
        job = Job(
            user.uid,
            request,
            plan(user, request, self.deps.skills),
            self.deps.router.fit(self.deps.budget),
            sensitivity=self.deps.classify_data(user, request),
        )
        self.deps.store.save(job, Event(job.id, "queued", {"intent": job.plan.intent}))
        async with aclosing(self._events(credential, job)) as events:
            async for event in events:
                yield event

    async def resume(
        self, credential: str, task_id: str, *, approval: str | None = None
    ) -> BrainResponse:
        """Only the trusted confirmation handler supplies a reviewed step ticket."""
        self._admit()
        job = self.inspect(credential, task_id)
        if job.status not in (Status.CHECKPOINTED, Status.AWAITING_APPROVAL):
            raise ValueError("Task is not resumable")
        if approval is not None and (not job.approval_id or approval != job.approval_id):
            raise PermissionError("Invalid approval")
        return await self._collect(self._events(credential, job, approval))

    def request_pause(self, credential: str, task_id: str) -> bool:
        """Ask a live workflow to stop at the next verified step boundary."""
        job = self.inspect(credential, task_id)
        worker = self._active.get((job.uid, job.id))
        if not worker or worker.task.done():
            return False
        if job.plan.route is not Route.ANSWER and len(job.plan.calls) - len(job.results) < 2:
            return False
        worker.pause.set()
        return True

    async def cancel(self, credential: str, task_id: str) -> BrainResponse:
        user = self.deps.sessions.authenticate(credential)
        job = self.deps.store.get(user, task_id)
        if worker := self._active.get((user.uid, job.id)):
            worker.task.cancel()
            await asyncio.gather(worker.task, return_exceptions=True)
            job = self.deps.store.get(user, task_id)
        if job.status in TERMINAL or (worker is not None and job.uncertain):
            return job.response()
        if (
            job.status is Status.DELEGATED or job.in_flight == "forge"
        ) and not await self._stop_forge(user, job):
            raise RuntimeError("Forge cancellation unconfirmed")
        job.status, job.reply = Status.CANCELLED, "Cancelled."
        if job.uncertain:
            job.reply = "Remaining work cancelled. The previous action still needs reconciliation."
        job.approval_id = job.preview = ""
        self.deps.store.save(job, Event(job.id, "cancelled", {}))
        return job.response()

    async def _stop_forge(self, user: UserContext, job: Job) -> bool:
        if self.deps.forge is None:
            return False
        try:
            async with asyncio.timeout(min(job.budget.seconds, 3)):
                if await self.deps.forge.service.cancel(user, job.id):
                    job.in_flight = ""
                    return True
        except Exception:  # noqa: BLE001 - a broken adapter cannot confirm cancellation
            logger.warning("prime_forge_cancel_failed", extra={"task_id": job.id})
        return False

    @staticmethod
    async def _collect(events: AsyncGenerator[BrainEvent, None]) -> BrainResponse:
        async with aclosing(events):
            async for event in events:
                if event.response is not None:
                    return event.response
        raise RuntimeError("Missing final event")

    async def _events(
        self, credential: str, job: Job, approval: str | None = None
    ) -> AsyncGenerator[BrainEvent, None]:
        key = (job.uid, job.id)
        if key in self._active:
            raise ValueError("Task is already running")
        # The worker owns the deadline, even when a client pauses mid-stream.
        queue: asyncio.Queue[BrainEvent | None] = asyncio.Queue()

        def authenticate() -> UserContext:
            user = self.deps.sessions.authenticate(credential)
            if user.uid != job.uid:
                raise PermissionError("Account changed")
            return replace(user, project=job.request.project)

        pause = asyncio.Event()
        task = asyncio.create_task(self._run(authenticate, job, approval, queue.put_nowait, pause))
        worker = _Worker(task, pause)
        self._active[key] = worker
        task.add_done_callback(lambda _: queue.put_nowait(None))
        try:
            while (event := await queue.get()) is not None:
                authenticate()
                yield event
            if not task.cancelled():
                await task
            self._active.pop(key)
            latest = self.deps.store.get(authenticate(), job.id)
            if task.cancelled() and latest.status not in TERMINAL:
                # A cancellation before the first scheduling point skips _run entirely.
                latest.status, latest.reply = Status.CANCELLED, "Cancelled."
                latest.approval_id = latest.preview = ""
                self.deps.store.save(latest, Event(job.id, "cancelled", {}))
            yield BrainEvent(job.id, EventKind.FINAL, response=latest.response())
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
            if self._active.get(key) is worker:
                del self._active[key]

    async def _run(
        self,
        authenticate: Callable[[], UserContext],
        job: Job,
        approval: str | None,
        emit: Callable[[BrainEvent], None],
        pause: asyncio.Event,
    ) -> None:
        start, previous = monotonic(), job.elapsed

        def record(name: str, **fields: str | float) -> None:
            job.elapsed = previous + monotonic() - start
            self.deps.store.save(job, Event(job.id, name, fields))
            if name == "verified":
                emit(BrainEvent(job.id, EventKind.CHECKPOINT, str(fields["tool"])))

        try:
            user = authenticate()
            job.status = Status.RUNNING
            record("running")
            emit(BrainEvent(job.id, EventKind.START))
            if previous >= job.budget.seconds:
                raise TimeoutError
            async with asyncio.timeout(job.budget.seconds - previous):
                job.sensitivity = max(job.sensitivity, self.deps.classify_data(user, job.request))
                prompt = await retrieve(
                    user,
                    job,
                    self.deps.memory,
                    self.deps.store,
                    self.deps.actions,
                    self.deps.personality,
                )
                record("retrieved", sources=len(job.sources))
                authenticate()
                current = plan(user, job.request, self.deps.skills)
                if current != job.plan or tuple(map(args_hash, current.calls)) != tuple(
                    map(args_hash, job.plan.calls)
                ):
                    raise ActionError("plan_changed")
                emit(BrainEvent(job.id, EventKind.PLAN, current.criteria))
                record("planned", route=current.route, steps=len(current.calls))
                if current.route is Route.BLOCKED:
                    job.status, job.reply = Status.BLOCKED, current.criteria
                elif current.route is Route.FORGE:
                    await self._delegate(user, job, record)
                else:
                    await self._converse(job, prompt, authenticate, emit, record, approval, pause)
        except asyncio.CancelledError:
            job.status, job.reply = Status.CANCELLED, "Cancelled."
        except (ActionError, ModelError) as exc:
            job.error = exc.code
        except TimeoutError:
            job.error = "deadline_exceeded"
        except PermissionError:
            job.error = "not_allowed"
        except Exception as exc:  # noqa: BLE001 - isolate adapter errors and redact payloads
            logger.error(
                "prime_adapter_failure", extra={"task_id": job.id, "kind": type(exc).__name__}
            )
            job.error = "adapter_failed"

        if job.error:
            job.status = Status.BLOCKED if job.results else Status.FAILED
            job.reply = f"I couldn't verify completion ({job.error})."
        if job.uncertain:
            job.status = Status.BLOCKED
            job.reply = "The action may have taken effect. Check its outcome before retrying."
        if job.in_flight == "forge" and not await self._stop_forge(user, job):
            job.status = Status.BLOCKED
            job.reply = "GENESIS did not confirm cancellation. Check the queue before retrying."
        if job.status in TERMINAL or job.status is Status.BLOCKED:
            job.approval_id = job.preview = ""
            job.approval_expires = 0
            job.dialogue.background.clear()
        record(
            job.status.value,
            error=job.error or "",
            provider=job.provider,
            cost_reserved=job.reserved_micros,
            model_rounds=job.metrics.model_rounds,
            tool_rounds=job.metrics.tool_rounds,
            input_tokens=job.metrics.input_tokens,
            output_tokens=job.metrics.output_tokens,
            elapsed_ms=int((monotonic() - start) * 1000),
        )

    async def _converse(
        self,
        job: Job,
        prompt: Inference,
        authenticate: Callable[[], UserContext],
        emit: Callable[[BrainEvent], None],
        record: Record,
        approval: str | None,
        pause: asyncio.Event,
    ) -> None:
        """Resume saved work before generating anything new. Only the host advances rounds."""
        while job.status is Status.RUNNING:
            authenticate()
            pending = any(not step.complete for step in job.dialogue.steps)
            if job.plan.skill or job.proposed or pending:
                await execute(job, self.deps.actions, authenticate, record, approval, pause)
                approval = None
                continue

            current = for_round(prompt, job)
            generation = await generate(job, current, self.deps.router, record)
            authenticate()
            if generation.calls:
                accept_calls(job, current, generation.calls)
                if len(generation.calls) > 1:
                    # A malformed sibling must not allow a partial batch to run.
                    for call in generation.calls:
                        try:
                            self.deps.actions.check(authenticate(), call, tainted=job.tainted)
                        except ActionError:
                            job.metrics.invalid_calls += 1
                            raise
                record("proposed", count=len(generation.calls), provider=job.provider)
                continue

            if current.requested:
                raise ActionError("expected_call")
            answer = answer_text(generation)
            check_answer(job, self.deps.actions, answer)
            job.reply = answer
            job.status = Status.SUCCEEDED
            # Even a text-only provider may end a stream with an error or an unsupported claim.
            for part in generation.parts:
                emit(BrainEvent(job.id, EventKind.DELTA, part))

    async def _delegate(self, user: UserContext, job: Job, record: Record) -> None:
        forge = self.deps.forge
        if not forge:
            job.status, job.reply = Status.BLOCKED, "GENESIS is unavailable."
            return
        contract = forge.contract(
            user,
            job.id,
            job.request.project,
            job.request.text,
            replace(job.budget, seconds=job.budget.seconds - job.elapsed),
        )
        job.in_flight = "forge"
        record("forge_submit", token_id=contract.scope.id, expires=contract.scope.expires)
        if await forge.service.submit(contract) != job.id:
            raise ActionError("unconfirmed_delegation")
        job.in_flight = ""
        job.status = Status.DELEGATED
        job.reply = "Queued for GENESIS. No deliverable has been verified yet."
