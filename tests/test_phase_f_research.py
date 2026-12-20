"""GENESIS may record/review development evidence; it cannot deploy or preempt PRIME."""

import asyncio
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path

from violett.prime.access import TestSessions, provision
from violett.prime.priority import InferenceSlots
from violett.prime.research import (
    DevelopmentExperiment,
    ImprovementProposal,
    ImprovementRegistry,
    ResearchBudget,
)
from violett.prime.types import UserContext


class ResearchTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.roots = provision(Path(temp.name), TestSessions(("a", "b")))
        self.slots = InferenceSlots()
        self.registry = ImprovementRegistry(self.roots, self.slots)
        self.user = UserContext("a", "trusted", "synthetic-project")
        self.proposal = ImprovementProposal(
            "A public development schedule violated a resource constraint",
            ("report:development-fixture",),
            "An unchecked final plan may explain this failure",
            "Check explicit schedule constraints",
            "Reject objectively infeasible schedules",
            ("prime.verification",),
            "Extra checks may add latency or false rejections",
            ("tests/test_phase_f_cognition.py",),
            "Use fixed synthetic tasks with paired controls",
            "No integrity regression; report paired differences",
        )
        self.plan = DevelopmentExperiment(
            "disposable-branch",
            "phase-f-v1",
            "development-fixtures-v1",
            "discard isolated workspace",
            ("same-agent-AA",),
        )
        self.id = self.registry.record(self.user, self.proposal, authorized=True)

    async def test_required_schema_and_scoped_persistence_after_restart(self):
        with self.assertRaises(ValueError):
            replace(self.proposal, evidence=())
        with self.assertRaises(ValueError):
            replace(self.proposal, hypothesis="")
        with self.assertRaises(PermissionError):
            self.registry.record(self.user, self.proposal)
        reopened = ImprovementRegistry(self.roots, self.slots)
        self.assertEqual(reopened.inspect(self.user, self.id), self.proposal)
        for other in [
            UserContext("b", "other", "synthetic-project"),
            replace(self.user, project="different"),
        ]:
            with self.assertRaises(LookupError):
                reopened.inspect(other, self.id)

    async def test_no_heldout_unisolated_unreviewed_or_cloud_experiment(self):
        for kwargs in [{"split": "heldout"}, {"isolated": False}]:
            with self.assertRaises(PermissionError):
                replace(self.plan, **kwargs)

        async def evaluator(*args):
            return {"checks_passed": True, "negative_controls_passed": True}

        with self.assertRaises(PermissionError):
            await self.registry.evaluate(self.user, self.id, self.plan, evaluator)
        with self.assertRaises(PermissionError):
            await self.registry.evaluate(
                self.user,
                self.id,
                self.plan,
                evaluator,
                model=type("Cloud", (), {"cloud": True})(),
                authorized=True,
            )
        self.assertFalse(hasattr(self.registry, "deploy"))
        self.assertFalse(hasattr(self.registry, "apply_modification"))

    async def test_success_is_only_evaluation_evidence_not_deployment_authority(self):
        async def evaluator(proposal, session):
            self.assertEqual(proposal.id, self.id)
            return {"checks_passed": True, "negative_controls_passed": True}

        receipt = await self.registry.evaluate(
            self.user, self.id, self.plan, evaluator, authorized=True
        )
        self.assertEqual(receipt.status, "evaluated")
        self.assertFalse(receipt.deploy_authorized)
        self.assertEqual(self.registry.receipts(self.user, self.id), (receipt,))

    async def test_failed_negative_control_rejects_evidence(self):
        async def evaluator(*args):
            return {"checks_passed": True, "negative_controls_passed": False}

        receipt = await self.registry.evaluate(
            self.user, self.id, self.plan, evaluator, authorized=True
        )
        self.assertEqual(receipt.status, "rejected")

    async def test_model_and_output_budgets_are_cumulative_and_bounded(self):
        class Local:
            cloud = False

            async def infer(self, prompt):
                return "fixture"

        async def too_many(proposal, session):
            await session.call("first")
            await session.call("second")
            return {"checks_passed": True, "negative_controls_passed": True}

        plan = replace(self.plan, budget=ResearchBudget(model_calls=1))
        receipt = await self.registry.evaluate(
            self.user, self.id, plan, too_many, model=Local(), authorized=True
        )
        self.assertEqual(
            (receipt.status, receipt.model_calls, receipt.failure),
            ("blocked", 1, "model_call_budget"),
        )
        plan = replace(self.plan, budget=ResearchBudget(output_chars=2))
        receipt = await self.registry.evaluate(
            self.user, self.id, plan, too_many, model=Local(), authorized=True
        )
        self.assertEqual(receipt.failure, "output_budget")

    async def test_prime_preempts_research_closes_model_and_records_interruption(self):
        entered, closed = asyncio.Event(), asyncio.Event()

        class Slow:
            cloud = False

            async def infer(self, prompt):
                entered.set()
                try:
                    await asyncio.Event().wait()
                finally:
                    closed.set()

        async def evaluator(proposal, session):
            await session.call("bounded synthetic trial")
            return {}

        background = asyncio.create_task(
            self.registry.evaluate(
                self.user, self.id, self.plan, evaluator, model=Slow(), authorized=True
            )
        )
        await asyncio.wait_for(entered.wait(), 1)
        async with self.slots.claim():
            self.assertTrue(closed.is_set())
        with self.assertRaises(asyncio.CancelledError):
            await background
        self.assertEqual(self.registry.receipts(self.user, self.id)[-1].status, "cancelled")
        self.assertFalse(self.slots.research_busy)

    async def test_foreground_busy_defers_research_and_failure_text_is_redacted(self):
        class Local:
            cloud = False

            async def infer(self, prompt):
                return "fixture"

        async def evaluator(proposal, session):
            await session.call("fixture")
            return {}

        async with self.slots.claim():
            receipt = await self.registry.evaluate(
                self.user, self.id, self.plan, evaluator, model=Local(), authorized=True
            )
        self.assertEqual((receipt.status, receipt.failure), ("deferred", "prime_priority"))

        async def broken(*args):
            raise RuntimeError("PRIVATE_ERROR_DETAILS")

        receipt = await self.registry.evaluate(
            self.user, self.id, self.plan, broken, authorized=True
        )
        self.assertEqual(receipt.failure, "evaluation_failure")
        self.assertNotIn("PRIVATE_ERROR", repr(receipt))
