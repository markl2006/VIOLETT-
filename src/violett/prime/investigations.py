"""PRIME's bounded Evolution path. Host events and owner decisions are the only inputs."""

import asyncio
import json
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from time import monotonic, time

from .access import Sessions
from .agenda import AgendaItem, Goal, budget, project
from .attention import Action, Attention, Decision, Offer
from .epistemics import Evidence, Support
from .experiment_families import CANDIDATES, RETRIEVAL
from .planning import Plan, Route
from .priority import InferenceSlots
from .retrieval_lab import Evaluation as RetrievalEvaluation
from .sandbox import SECONDS, FamilyLaboratory, Laboratory, Measurement, Sandbox, Trial
from .types import BrainRequest, Budget, Intent, Status, UserContext
from .work import TERMINAL, Event, Job, WorkStore

_OPS = {Action.RETRIEVE: "observe", Action.EXPERIMENT: "evaluate", Action.VERIFY: "verify"}


@dataclass(frozen=True)
class Exploration:
    """Trusted per-host capabilities. A configured identity still needs approval per goal."""

    owners: frozenset[str] = frozenset()
    candidates: tuple[str, ...] = ("verified_first",)
    attention: Attention = field(default_factory=Attention)
    lab: Laboratory | FamilyLaboratory = field(default_factory=Sandbox)
    quiet: Callable[[], bool] = lambda: False
    clock: Callable[[], float] = time

    def __post_init__(self) -> None:
        if (
            type(self.owners) is not frozenset
            or len(self.owners) > 2
            or type(self.candidates) is not tuple
            or any(type(c) is not str or c not in CANDIDATES for c in self.candidates)
        ):
            raise ValueError("Invalid exploration capabilities")

    def allows(self, user: UserContext, goal: Goal) -> bool:
        return (
            type(goal) is Goal
            and not user.project
            and goal.compatible
            and (goal.experiment is RETRIEVAL or isinstance(self.lab, FamilyLaboratory))
            and user.uid in self.owners
            and goal.candidate in self.candidates
            and self.clock() < goal.expires
        )


class Investigations:
    def __init__(
        self, sessions: Sessions, store: WorkStore, slots: InferenceSlots, policy: Exploration
    ):
        self._sessions = sessions
        self._store = store
        self._slots = slots
        self._policy = policy
        self._clock = policy.clock
        self._closed = False
        self._running: dict[tuple[str, str], asyncio.Task[Measurement]] = {}

    async def shutdown(self) -> None:
        self._closed = True
        tasks = list(self._running.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def _account(self, credential: str) -> UserContext:
        user = self._sessions.authenticate(credential)
        if user.project:
            raise PermissionError("An account session is required for investigations")
        return user

    def _admit(self, credential: str) -> UserContext:
        if self._closed:
            raise RuntimeError("PRIME is shutting down")
        return self._account(credential)

    def _record(self, job: Job, expected: int, name: str, **data: object) -> None:
        fields: dict[str, str | float] = {
            "version": 1,
            "revision": expected + 1,
            "data": json.dumps(data, sort_keys=True, allow_nan=False),
        }
        self._store.append_revision(job, Event(job.id, name, fields, self._clock()), expected)

    def inspect(self, credential: str, task_id: str) -> AgendaItem:
        user = self._account(credential)
        job = self._store.get(user, task_id)
        if job.plan.route is not Route.INVESTIGATION:
            raise LookupError("Investigation unavailable")
        return project(self._store.events(user, task_id), self._clock())

    def agenda(self, credential: str) -> tuple[AgendaItem, ...]:
        user = self._account(credential)
        # A custom store may impose stronger per-task filters. It must opt in
        # explicitly before the batched reader can replace its events method.
        batch = getattr(self._store, "open_traces", None)
        if batch is not None and "open_traces" in vars(type(self._store)):
            return tuple(project(trace, self._clock()) for trace in batch(user))
        return tuple(
            project(self._store.events(user, job.id), self._clock())
            for job in self._store.open_investigations(user)
        )

    def _checked(
        self, credential: str, task_id: str, revision: int
    ) -> tuple[UserContext, Job, AgendaItem]:
        user = self._admit(credential)
        item = self.inspect(credential, task_id)
        if (
            type(revision) is not int
            or item.revision != revision
            or (user.uid, task_id) in self._running
        ):
            raise ValueError("Stale or busy investigation")
        return user, self._store.get(user, task_id), item

    def propose(self, credential: str, goal: Goal) -> str:
        user = self._admit(credential)
        if not self._policy.allows(user, goal):
            raise PermissionError("Exploration not granted")
        job = Job(
            user.uid,
            BrainRequest(goal.experiment.title, conversation=f"synthetic-{goal.family}"),
            Plan(Intent.OBJECTIVE, Route.INVESTIGATION, goal.experiment.criteria),
            Budget(seconds=goal.calls * SECONDS, max_steps=goal.calls),
            status=Status.AWAITING_APPROVAL,
        )
        self._record(
            job,
            0,
            "proposed",
            goal=asdict(goal),
            question=goal.experiment.question,
            criteria=goal.experiment.criteria,
            budget=budget(goal),
            scope=f"synthetic_{goal.family}_only",
        )
        return job.id

    def correct(self, credential: str, task_id: str, revision: int, goal: Goal) -> None:
        user, job, item = self._checked(credential, task_id, revision)
        if (
            not self._policy.allows(user, goal)
            or goal.family != item.goal.family
            or goal.calls != item.goal.calls
            or job.status in TERMINAL
        ):
            raise PermissionError("New goal required")
        job.status = Status.AWAITING_APPROVAL
        self._record(
            job,
            revision,
            "corrected",
            goal=asdict(goal),
            supersedes=revision,
            budget=budget(goal),
            used=item.used,
            question=goal.experiment.question,
            criteria=goal.experiment.criteria,
        )

    def approve(self, credential: str, task_id: str, revision: int) -> None:
        user, job, item = self._checked(credential, task_id, revision)
        if (
            not self._policy.allows(user, item.goal)
            or item.approved
            or item.stop
            or job.status is not Status.AWAITING_APPROVAL
        ):
            raise PermissionError("Approval unavailable")
        job.status = Status.CHECKPOINTED
        proposed = next(
            e.revision for e in reversed(item.trace) if e.name in ("proposed", "corrected")
        )
        self._record(job, revision, "approved", **item.goal.approval(proposed))

    def review(self, credential: str, task_id: str, revision: int, *, accept: bool) -> None:
        """Record disposition for manual engineering review. No installer or grant path."""
        user, job, item = self._checked(credential, task_id, revision)
        if (
            type(accept) is not bool
            or not item.approved
            or not item.verified
            or item.review != "pending"
            or not self._policy.allows(user, item.goal)
        ):
            raise PermissionError("Review unavailable")
        self._record(
            job,
            revision,
            "reviewed",
            review="accepted_for_review" if accept else "rejected",
            deployed=False,
        )

    def erase(self, credential: str, task_id: str, revision: int) -> None:
        _, job, _ = self._checked(credential, task_id, revision)
        job.status, job.reply = Status.CANCELLED, "Erased."
        self._store.append_revision(
            job, Event(task_id, "erased", {"version": 1}, self._clock()), revision, erase=True
        )

    async def cancel(self, credential: str, task_id: str) -> Job:
        user = self._account(credential)
        job = self._store.get(user, task_id)
        if job.plan.route is not Route.INVESTIGATION:
            raise LookupError("Investigation unavailable")
        if job.status not in TERMINAL:
            item = self.inspect(credential, task_id)
            job.status, job.reply = Status.CANCELLED, "Cancelled."
            self._record(job, item.revision, "cancelled", stop="owner_cancelled")
            if task := self._running.get((user.uid, task_id)):
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
                if self._account(credential) != user:
                    raise PermissionError("Account changed")
        return job

    def _stop(self, job: Job, revision: int, reason: str) -> None:
        job.status, job.reply = Status.FAILED, reason
        self._record(job, revision, "stopped", stop=reason)

    async def run(self, credential: str, *, steps: int = 6) -> tuple[Decision, ...]:
        """A finite batch on a trusted wake event. No timer or unprompted inference."""
        if type(steps) is not int or not 1 <= steps <= 8:
            raise ValueError("Expected one to eight transitions")
        decisions = []
        for _ in range(steps):
            decision = await self.monitor(credential)
            decisions.append(decision)
            if decision.action in (Action.IDLE, Action.DEFER, Action.APPROVAL):
                break
        return tuple(decisions)

    async def monitor(self, credential: str) -> Decision:
        user = self._admit(credential)
        available: dict[str, AgendaItem] = {}
        offers: list[Offer] = []
        for item in self.agenda(credential):
            if (user.uid, item.task_id) in self._running:
                continue
            if item.stop in ("version_changed", "approval_mismatch"):
                # Leave unsupported history available for owner cancellation or correction.
                continue
            if not self._policy.allows(user, item.goal):
                job = self._store.get(user, item.task_id)
                self._stop(job, item.revision, item.stop or "scope_revoked")
                continue
            available[item.task_id] = item
            offers.append(item.offer(self._clock()))
        # Never let an unanswered request starve an already approved goal.
        approved = [o for o in offers if available[o.task_id].approved]
        busy = self._slots.foreground_busy or self._slots.research_busy or bool(self._running)
        quiet = self._policy.quiet()
        policy = self._policy.attention
        if approved and policy.select(approved, busy=busy, quiet=quiet).action is not Action.IDLE:
            offers = approved
        decision = policy.select(offers, busy=busy, quiet=quiet)
        if not offers:
            return Decision("", Action.IDLE, "empty", ())
        item = available.get(decision.task_id, available[offers[0].task_id])
        job = self._store.get(user, item.task_id)
        if decision.action not in (Action.IDLE, Action.DEFER) and (
            busy
            or quiet
            or item.task_id != decision.task_id
            or item.next_action is not decision.action
        ):
            raise PermissionError("Policy cannot authorize that transition")
        scores = dict(decision.scores)
        reason = {
            "policy": self._policy.attention.version,
            "reason": decision.reason,
            "selected": decision.action,
            "authority": item.approved,
            "remaining": item.goal.calls - item.used,
            "quiet": quiet,
            "busy": busy,
            "options": [
                {
                    **asdict(o),
                    "task_id": "self" if o.task_id == item.task_id else "other",
                    "score": scores.get(o.task_id),
                }
                for o in offers
            ],
        }
        if decision.action in (Action.IDLE, Action.DEFER, Action.APPROVAL):
            last = item.trace[-1]
            # A clock tick alone must not invalidate an outstanding approval.
            if last.name != "attention" or any(
                last.data.get(k) != reason[k]
                for k in ("selected", "authority", "reason", "quiet", "busy")
            ):
                self._record(job, item.revision, "attention", **reason)
            return decision
        if (
            not item.approved
            or job.status is not Status.CHECKPOINTED
            or not self._policy.allows(user, item.goal)
        ):
            raise PermissionError("Investigation not approved")
        if decision.action in _OPS:
            try:
                with self._store.lease(user, item.task_id):
                    self._record(job, item.revision, "attention", **reason)
                    await self._measure(credential, user, job, item, _OPS[decision.action])
            except BlockingIOError:
                return Decision(item.task_id, Action.DEFER, "busy", decision.scores)
            if self._closed or self.inspect(credential, item.task_id).trace[-1].name == "paused":
                return Decision(item.task_id, Action.DEFER, "interrupted", decision.scores)
        else:
            self._record(job, item.revision, "attention", **reason)
            if decision.action is Action.INVESTIGATE:
                self._design(job, item)
            elif decision.action is Action.CONSOLIDATE:
                self._learn(job, item)
        return decision

    def _design(self, job: Job, item: AgendaItem) -> None:
        goal = item.goal
        result = item.observation
        if not result or not result.failed:
            self._stop(job, item.revision + 1, "no_gap")
        elif not goal.experiment.diagnose(result):
            self._stop(job, item.revision + 1, "unsupported_failure")
        else:
            self._record(
                job,
                item.revision + 1,
                "designed",
                case=result.case_id,
                gap=goal.experiment.gap,
                baseline=goal.experiment.baseline,
                candidate=item.goal.candidate,
                hypothesis=goal.experiment.hypothesis(goal.candidate),
                prediction="meets_threshold",
                criteria=goal.experiment.criteria,
            )

    def _learn(self, job: Job, item: AgendaItem) -> None:
        score = item.evaluation
        if not item.verified or not score:
            raise ValueError("Missing independent validation")
        # The verified claim is about this exact experiment only.
        observed = self._clock()
        if observed >= item.goal.expires:
            self._stop(job, item.revision + 1, "expired")
            return
        evidence = Evidence(
            score.result_digest,
            "meets_threshold" if score.passed else "below_threshold",
            Support.VERIFIED,
            observed,
            item.goal.expires,
            1.0,
            "design",
        )
        job.status, job.reply = Status.SUCCEEDED, score.reason
        proposal = None
        if score.passed:
            proposal = {
                "candidate": score.candidate,
                "family": item.goal.family,
                "base": item.goal.experiment.baseline,
                "dataset": score.dataset_digest,
                "verification": score.result_digest,
                "evidence_revision": item.revision,
                "rollback": item.goal.experiment.rollback,
                "required": [
                    "owner_review",
                    "new_corpus",
                    "latency",
                    "privacy",
                    "regression_suite",
                ],
                "deployment_permitted": False,
            }
        self._record(
            job,
            item.revision + 1,
            "learned",
            evidence=asdict(evidence),
            previous=asdict(item.belief),
            review="pending" if score.passed else "archived",
            proposal=proposal,
            stop=score.reason,
        )

    async def _measure(
        self, credential: str, owner: UserContext, job: Job, item: AgendaItem, op: str
    ) -> None:
        goal = item.goal
        if item.used >= goal.calls:
            self._stop(job, item.revision + 1, "budget_exhausted")
            return
        self._record(
            job, item.revision + 1, "reserved", operation=op, call=item.used + 1, seconds=SECONDS
        )
        revision = item.revision + 2
        key = (job.uid, job.id)
        start = monotonic()

        def current_approval() -> bool:
            # A second host may have corrected or cancelled the task during an await.
            events = self._store.events(owner, job.id)
            return (
                len(events) == revision and project(events, self._clock()).approved == item.approved
            )

        async def dispatch() -> Measurement:
            async with self._slots.claim(research=True):
                user = self._admit(credential)
                if (
                    user.uid != job.uid
                    or not self._policy.allows(user, goal)
                    or self._policy.quiet()
                    or not current_approval()
                ):
                    raise PermissionError
                candidate = goal.candidate if op != "observe" else ""
                prior = item.evaluation if op == "verify" else None
                lab = self._policy.lab
                duration = min(SECONDS, goal.expires - self._clock())
                if duration <= 0:
                    raise TimeoutError
                async with asyncio.timeout(duration) as timer:
                    if isinstance(lab, FamilyLaboratory):
                        result = await lab.measure(
                            Trial(goal.family, op, goal.seed, candidate, prior)
                        )
                    elif goal.experiment is RETRIEVAL and (
                        prior is None or isinstance(prior, RetrievalEvaluation)
                    ):
                        result = await lab.run(op, goal.seed, candidate, prior)
                    else:
                        raise PermissionError("No adapter for this family")
                if timer.expired() or monotonic() - start >= duration:
                    raise TimeoutError
                return result

        child = self._running[key] = asyncio.create_task(dispatch())
        try:
            reading = await child
            current = asyncio.current_task()
            if self._closed or child.cancelling() or (current and current.cancelling()):
                # An adapter may swallow cancellation and return a late answer.
                raise asyncio.CancelledError
        except (asyncio.CancelledError, BlockingIOError):
            # Foreground preemption keeps the reservation and leaves a safe checkpoint.
            if current_approval():
                self._record(job, revision, "paused", operation=op)
            current = asyncio.current_task()
            if current and current.cancelling():
                raise
            return
        except Exception as exc:  # noqa: BLE001 - never persist adapter or subprocess text
            if current_approval():
                self._stop(
                    job, revision, "deadline" if isinstance(exc, TimeoutError) else "worker_failed"
                )
            return
        finally:
            del self._running[key]

        if not current_approval():
            return
        user = self._admit(credential)
        if user.uid != job.uid or not self._policy.allows(user, goal):
            self._stop(job, revision, "authority_expired")
            return
        elapsed = monotonic() - start
        job.elapsed += elapsed
        if not isinstance(reading, Measurement) or not reading.valid(
            op, goal.seed, goal.candidate, family=goal.family
        ):
            self._stop(
                job, revision, "verification_failed" if op == "verify" else "invalid_receipt"
            )
            return
        self._record(
            job,
            revision,
            {"observe": "observed", "evaluate": "evaluated", "verify": "verified"}[op],
            wall_ms=round(elapsed * 1000, 3),
            **asdict(reading),
        )
