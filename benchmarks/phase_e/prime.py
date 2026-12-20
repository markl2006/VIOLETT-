"""Disposable PRIME hosts for one outer protocol step. No native action grants."""

from pathlib import Path
from tempfile import TemporaryDirectory

from violett.prime.access import TestSessions, provision
from violett.prime.actions import ActionGateway
from violett.prime.brain import BrainDependencies, PrimeBrain, StageSample
from violett.prime.demo import FixtureNotes
from violett.prime.knowledge import KnowledgeMemory
from violett.prime.memory import Note
from violett.prime.metacognition import MetacognitivePolicy
from violett.prime.routing import ModelError, ModelRouter
from violett.prime.types import BrainRequest, Budget, Status
from violett.prime.work import SQLiteWorkStore

from ..local_models import Meter
from .schema import Observation


async def respond(
    arm: str, observation: Observation, prompt: str, meter: Meter, budget: Budget
) -> str:
    """Only the shared benchmark driver may interpret a JSON operation or receipt.

    Both configurations see the complete rendered request. Full additionally indexes
    the visible synthetic corpus. No hidden labels, workflow graph, claims about
    priority or supersession, or user credentials are imported from the grader.
    """
    if arm not in ("E", "F") or meter.cloud or meter.reserve_micros != 0:
        raise ModelError("invalid_configuration")
    if not prompt.strip() or len(prompt.encode()) > min(budget.context_tokens, 8192):
        raise ModelError("context_limit")
    features = getattr(meter, "features", {})

    def count(key: str, amount: int = 1) -> None:
        if amount:
            features[key] = features.get(key, 0) + amount

    def observe(sample: StageSample) -> None:
        count("prime_" + sample.stage)
        count("prime_evictions", sample.evicted_blocks)
        if sample.stage == "profile" and sample.policy == MetacognitivePolicy.policy_id:
            count("prime_metacognition")

    with TemporaryDirectory(prefix="phase-e-") as root:
        sessions = TestSessions(("lab", "peer"))
        credential = sessions.issue("lab")
        try:
            roots = provision(Path(root), sessions)
            user = sessions.authenticate(credential)
            memory: KnowledgeMemory | FixtureNotes = FixtureNotes({})
            if arm == "F" and observation.notes:
                # All documents are supplied together. Wall-clock insertion delays
                # must not change recency scores or choose between equal claims.
                memory = KnowledgeMemory(roots, clock=lambda: 1.0)
                for identifier, text in observation.notes:
                    note = Note(identifier, "document", text, identifier)
                    await memory.propose(user, note)
                    await memory.approve(user, identifier)

            brain = PrimeBrain(
                BrainDependencies(
                    sessions=sessions,
                    store=SQLiteWorkStore(roots),
                    memory=memory,
                    router=ModelRouter((meter,)),
                    actions=ActionGateway((), {}),
                    budget=budget,
                    controller=MetacognitivePolicy() if arm == "F" else None,
                    observe_stage=observe,
                )
            )
            try:
                response = await brain.handle(credential, BrainRequest(prompt))
                job = brain.inspect(credential, response.task_id)
                count("prime_plans")
                count("prime_context_sources", len(job.sources))
                if job.cognition:
                    count("prime_planning_stages", len(job.cognition.stages))
                    count("prime_repairs", job.cognition.repairs)
                if response.status != Status.SUCCEEDED:
                    raise ModelError(response.error or "prime_blocked")
                if (
                    job.uid != user.uid
                    or job.provider != meter.name
                    or not job.metrics.model_rounds
                ):
                    raise ModelError("unexpected_provider_or_owner")
                return response.text
            finally:
                await brain.shutdown()
        finally:
            sessions.revoke(credential)
