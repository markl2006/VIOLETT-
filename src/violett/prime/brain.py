"""PRIME's executive. All entry points share one authenticated turn path."""

import asyncio
import logging
from collections.abc import AsyncGenerator, Callable
from contextlib import ExitStack, aclosing
from dataclasses import dataclass, field, replace
from time import monotonic, perf_counter_ns

from .access import Sessions
from .actions import ActionError, ActionGateway, args_hash
from .cognition import CognitiveController
from .context import DEFAULT_STYLE, Procedures, check_fresh, for_round, retrieve
from .evidence import check_answer
from .generation import accept_calls, answer_text, generate
from .genesis import Forge
from .investigations import Exploration, Investigations
from .learning import Experience, experiences
from .memory import Memory
from .planning import Route, plan
from .priority import InferenceSlots
from .routing import Inference, ModelError, ModelRouter
from .skills import SkillRegistry
from .telemetry import SelfModel, snapshot
from .types import (
    BrainEvent,
    BrainRequest,
    BrainResponse,
    Budget,
    EventKind,
    Mode,
    Sensitivity,
    Status,
    UserContext,
)
from .work import TERMINAL, Event, Job, WorkStore
from .workflow import Record, execute

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class StageSample:
    """Optional process-local timings and policy labels. No account or message data."""

    stage: str
    elapsed_ns: int | None
    mode: Mode | None
    policy: str | None
    repairs: int
    planning_stages: int | None
    evicted_blocks: int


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
    controller: CognitiveController | None = field(default_factory=CognitiveController)
    procedures: Procedures | None = None
    inference: InferenceSlots = field(default_factory=InferenceSlots)
    research: bool = False
    exploration: Exploration = field(default_factory=Exploration)
    observe_stage: Callable[[StageSample], None] | None = None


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
        self.investigations = Investigations(
            dependencies.sessions,
            dependencies.store,
            dependencies.inference,
            dependencies.exploration,
        )

    def _observe(
        self, job: Job, stage: str, start: int | None = None, *, evicted_blocks: int = 0
    ) -> None:
        if observer := self.deps.observe_stage:
            state = job.cognition
            observer(
                StageSample(
                    stage,
                    perf_counter_ns() - start if start is not None else None,
                    state.mode if state else None,
                    state.policy if state else None,
                    state.repairs if state else 0,
                    len(state.stages) if state else None,
                    evicted_blocks,
                )
            )

    async def shutdown(self) -> None:
        """Stop admission and close live model and tool streams. Paused work stays durable."""
        self._closed = True
        tasks = [w.task for w in self._active.values() if not w.task.done()]
        for task in tasks:
            task.cancel()
        await self.investigations.shutdown()
        await asyncio.gather(*tasks, return_exceptions=True)

    def _admit(self) -> None:
        if self._closed:
            raise RuntimeError("PRIME is shutting down")

    def inspect(self, credential: str, task_id: str) -> Job:
        return self.deps.store.get(self.deps.sessions.authenticate(credential), task_id)

    def board(self, credential: str) -> list[Job]:
        return self.deps.store.board(self.deps.sessions.authenticate(credential))

    def self_model(self, credential: str) -> SelfModel:
        user = self.deps.sessions.authenticate(credential)
        return snapshot(
            user,
            self.deps.store.board(user),
            self.deps.actions,
            self.deps.router,
            self.deps.budget,
            closed=self._closed,
            exploration=user.uid in self.deps.exploration.owners,
            foreground_busy=self.deps.inference.foreground_busy,
            research_busy=self.deps.inference.research_busy,
        )

    def learning(self, credential: str) -> list[Experience]:
        return experiences(self.board(credential))

    async def handle(self, credential: str, request: BrainRequest) -> BrainResponse:
        return await self._collect(self.stream(credential, request))

    async def stream(
        self, credential: str, request: BrainRequest
    ) -> AsyncGenerator[BrainEvent, None]:
        self._admit()
        user = self.deps.sessions.authenticate(credential)
        if user.project and request.project != user.project:
            raise PermissionError("Mismatched project")
        job = Job(
            user.uid,
            request,
            plan(user, request, self.deps.skills),
            self.deps.router.fit(self.deps.budget),
            sensitivity=self.deps.classify_data(user, request),
        )
        if controller := self.deps.controller:
            job.cognition = controller.select(request, job.plan)
            job.budget = controller.limit(job.cognition, job.plan, job.budget)
        async with aclosing(self._events(credential, job)) as events:
            async for event in events:
                yield event

    async def resume(
        self, credential: str, task_id: str, *, approval: str | None = None
    ) -> BrainResponse:
        """Only the trusted confirmation handler supplies a reviewed step ticket."""
        self._admit()
        job = self.inspect(credential, task_id)
        if job.plan.route is Route.INVESTIGATION:
            raise PermissionError("Use the scoped investigation handler")
        if (
            job.in_flight
            or job.uncertain
            or job.status not in (Status.CHECKPOINTED, Status.AWAITING_APPROVAL)
        ):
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
        if job.plan.route is Route.INVESTIGATION:
            return (await self.investigations.cancel(credential, task_id)).response()
        if worker := self._active.get((user.uid, job.id)):
            worker.task.cancel()
            await asyncio.gather(worker.task, return_exceptions=True)
            if self.deps.sessions.authenticate(credential) != user:
                raise PermissionError("Account changed")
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
        job.approval_expires = 0
        job.approval_id = job.preview = ""
        self.deps.store.save(job, Event(job.id, "cancelled", {}))
        if self.deps.sessions.authenticate(credential) != user:
            raise PermissionError("Account changed")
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

        admitted = self.deps.sessions.authenticate(credential)

        def authenticate() -> UserContext:
            current = asyncio.current_task()
            if current and current.cancelling():
                raise asyncio.CancelledError
            user = self.deps.sessions.authenticate(credential)
            if (
                user != admitted
                or user.uid != job.uid
                or (user.project and user.project != job.request.project)
            ):
                raise PermissionError("Account changed")
            return replace(user, project=job.request.project)

        pause = asyncio.Event()
        # The worker owns the lease, even if a stream consumer holds a final event.
        with ExitStack() as lease:
            lease.enter_context(self.deps.store.lease(admitted, job.id))
            if job.status is Status.QUEUED:
                self.deps.store.save(job, Event(job.id, "queued", {"intent": job.plan.intent}))
            task = asyncio.create_task(
                self._run(authenticate, job, approval, queue.put_nowait, pause)
            )
            held = lease.pop_all()
        task.add_done_callback(lambda _: held.close())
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
            if job.cognition and name in ("verified", "observation_error"):
                job.cognition.progress(job)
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
                if job.cognition and (
                    not self.deps.controller
                    or job.cognition.policy != self.deps.controller.policy_id
                ):
                    raise ModelError("policy_changed")
                retrieval = perf_counter_ns()
                try:
                    prompt = await retrieve(
                        user,
                        job,
                        self.deps.memory,
                        self.deps.store,
                        self.deps.actions,
                        self.deps.personality,
                        self.deps.procedures,
                        controller=self.deps.controller,
                    )
                finally:
                    self._observe(job, "retrieval", retrieval)
                record("retrieved", sources=len(job.sources))
                authenticate()
                current = plan(user, job.request, self.deps.skills)
                if current != job.plan or tuple(map(args_hash, current.calls)) != tuple(
                    map(args_hash, job.plan.calls)
                ):
                    raise ActionError("plan_changed")
                emit(BrainEvent(job.id, EventKind.PLAN, current.criteria))
                record(
                    "planned",
                    route=current.route,
                    steps=len(current.calls),
                    mode=job.cognition.mode if job.cognition else "legacy",
                )
                if job.cognition and "conflicting_memory" in job.cognition.uncertainties:
                    job.status = Status.BLOCKED
                    job.reply = "I found conflicting records. Which source should I use?"
                    record("clarification_required", reason="conflicting_memory")
                elif current.route is Route.BLOCKED:
                    job.status, job.reply = Status.BLOCKED, current.criteria
                elif current.route is Route.FORGE:
                    await self._delegate(authenticate, job, record)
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
            if job.cognition:
                job.cognition.note(job.error)
        if job.uncertain:
            job.status = Status.BLOCKED
            job.reply = "The action may have taken effect. Check its outcome before retrying."
        if job.in_flight == "forge" and not await self._stop_forge(user, job):
            job.status = Status.BLOCKED
            job.reply = "GENESIS did not confirm cancellation. Check the queue before retrying."
        if job.status is Status.SUCCEEDED and job.cognition:
            # Derive final progress while source status is still available.
            job.cognition.progress(job)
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

        if (
            self.deps.procedures
            and job.cognition
            and job.cognition.procedure
            and job.status in (Status.SUCCEEDED, Status.FAILED, Status.BLOCKED)
        ):
            try:
                async with asyncio.timeout(min(0.5, job.budget.seconds - job.elapsed)):
                    await self.deps.procedures.observe(authenticate(), job, job.cognition.procedure)
            except Exception as exc:  # noqa: BLE001 - bookkeeping must not replay a durable result
                logger.warning(
                    "procedure_observation_failed",
                    extra={"task_id": job.id, "kind": type(exc).__name__},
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
            pending = any(not step.complete for step in job.dialogue.steps)
            if job.plan.skill or job.proposed or pending:

                async def fresh() -> None:
                    await check_fresh(authenticate(), job, self.deps.memory, self.deps.procedures)

                await execute(job, self.deps.actions, authenticate, record, approval, pause, fresh)
                approval = None
                continue

            if self.deps.controller and job.cognition:
                self.deps.controller.before_round(job, prompt.tools)
            blocks = len(job.dialogue.background)
            current = for_round(prompt, job)
            if job.cognition:
                current = replace(current, think=job.cognition.mode is Mode.DEEP)
            async with self.deps.inference.claim(research=self.deps.research):
                await check_fresh(authenticate(), job, self.deps.memory, self.deps.procedures)
                authenticate()
                self._observe(job, "profile", evicted_blocks=blocks - len(job.dialogue.background))
                generation = await generate(job, current, self.deps.router, record)
            await check_fresh(authenticate(), job, self.deps.memory, self.deps.procedures)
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
            if job.cognition:
                job.cognition.candidates += 1
            verification = perf_counter_ns()
            try:
                try:
                    check_answer(job, self.deps.actions, answer, tools=current.tools)
                    if job.cognition:
                        (self.deps.controller or CognitiveController()).verify(job, answer)
                finally:
                    self._observe(job, "verification", verification)
            except ActionError as exc:
                if not CognitiveController.can_retry(job, exc.code, current.tools):
                    raise
                if not (self.deps.controller or CognitiveController()).repair(job, exc.code):
                    raise
                record("candidate_rejected", reason=exc.code)
                continue
            job.reply = answer
            job.status = Status.SUCCEEDED
            # Even a text-only provider may end a stream with an error or an unsupported claim.
            for part in generation.parts:
                emit(BrainEvent(job.id, EventKind.DELTA, part))

    async def _delegate(
        self, authenticate: Callable[[], UserContext], job: Job, record: Record
    ) -> None:
        forge = self.deps.forge
        if not forge:
            job.status, job.reply = Status.BLOCKED, "GENESIS is unavailable."
            return
        contract = forge.contract(
            authenticate(),
            job.id,
            job.request.project,
            job.request.text,
            replace(job.budget, seconds=job.budget.seconds - job.elapsed),
        )
        job.in_flight = "forge"
        record("forge_submit", token_id=contract.scope.id, expires=contract.scope.expires)
        if await forge.service.submit(contract) != job.id:
            raise ActionError("unconfirmed_delegation")
        # Keep the dispatch outstanding until a still-authorized caller can accept it.
        authenticate()
        job.in_flight = ""
        job.status = Status.DELEGATED
        job.reply = "Queued for GENESIS. No deliverable has been verified yet."
