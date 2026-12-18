"""Check allocation independently of model preference or benchmark scores."""

import json
import unittest
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory

from benchmarks.reasoning import SimulatedProvider, cases, run
from violett.prime.access import TestSessions, provision
from violett.prime.brain import BrainDependencies, PrimeBrain
from violett.prime.builtins import project_gateway
from violett.prime.cognition import CognitiveController, CognitiveState
from violett.prime.demo import FixtureNotes
from violett.prime.memory import Note
from violett.prime.metacognition import MetacognitivePolicy
from violett.prime.planning import Plan, Route
from violett.prime.routing import ModelRouter
from violett.prime.types import BrainRequest, Budget, Intent, Mode, Status
from violett.prime.work import Event, Job, SQLiteWorkStore


class MetacognitionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.policy = MetacognitivePolicy()
        self.plan = Plan(Intent.QUESTION, Route.ANSWER, "Answer")
        accounts = ("lab", "peer")
        self.sessions = TestSessions(accounts)
        self.credential = self.sessions.issue("lab")
        self.user = self.sessions.authenticate(self.credential)
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.store = SQLiteWorkStore(provision(self.root, self.sessions))
        self.notes = FixtureNotes(
            {"lab": Note("parcel", "fact", "Parcel counts. Earlier 36. Current 45.", "sample")}
        )

    def host(self, fault: str, budget: Budget | None = None, *, legacy: bool = False) -> PrimeBrain:
        model = SimulatedProvider(fault)
        deps = BrainDependencies(
            self.sessions,
            self.store,
            FixtureNotes({}),
            ModelRouter((model,)),
            project_gateway(("lab",), self.notes, self.store),
            budget=budget or Budget(),
            controller=CognitiveController() if legacy else self.policy,
        )
        return PrimeBrain(deps)

    async def test_bounded_repair_and_persistence_without_drafts(self) -> None:
        req = BrainRequest("Multiply 43 by 17.")
        brain = self.host("slip")
        reply = await brain.handle(self.credential, req)
        self.assertEqual(reply.text, "731")
        job = self.host("").inspect(self.credential, reply.task_id)
        assert job.cognition
        self.assertEqual(job.cognition.policy, self.policy.policy_id)
        self.assertEqual(job.cognition.mode, Mode.DEEP)
        self.assertEqual(job.cognition.repairs, 1)
        self.assertEqual(job.cognition.decisions[-2:], ["repair_with_verifier", "stop_accepted"])
        self.assertEqual(len(job.results), 1)
        self.assertNotIn("732", repr(job.cognition))
        self.assertEqual(Job.decode(json.dumps(asdict(job))), job)

    async def test_explicit_mode_and_exhausted_compute_cannot_promote(self) -> None:
        for i, (mode, budget) in enumerate(
            (
                ("thoughtful", Budget()),
                ("auto", Budget(max_retries=0)),
                ("auto", Budget(output_tokens=160)),
            )
        ):
            req = BrainRequest("Multiply 11 by 19.", conversation=str(i), mode=mode)
            brain = self.host("slip", budget)
            reply = await brain.handle(self.credential, req)
            job = brain.inspect(self.credential, reply.task_id)
            self.assertEqual(reply.error, "unverified_calculation")
            self.assertEqual(job.metrics.model_rounds, 2)
            assert job.cognition
            self.assertEqual(job.cognition.repairs, 0)
            self.assertEqual(job.cognition.mode, Mode.THOUGHTFUL)

    async def test_stalled_observations_stop_without_third_call(self) -> None:
        brain = self.host("", Budget(max_retries=3))
        reply = await brain.handle(self.credential, BrainRequest("Read missing records."))
        job = brain.inspect(self.credential, reply.task_id)
        self.assertEqual((reply.error, job.metrics.model_rounds), ("no_progress", 2))
        self.assertEqual([s.error for s in job.dialogue.steps], ["note_unavailable"] * 2)

    async def test_evidence_and_calculation_are_actual_host_observations(self) -> None:
        brain = self.host("")
        reply = await brain.handle(
            self.credential, BrainRequest("Find parcel counts and calculate percent change.")
        )
        self.assertEqual(reply.text, "25%")
        job = brain.inspect(self.credential, reply.task_id)
        assert job.cognition
        self.assertIn("evidence_gap", job.cognition.decisions)
        self.assertIn("source_observed", job.cognition.decisions)
        self.assertEqual(job.cognition.completed, ("sources", "calculate", "answer"))

    def test_tool_scope_time_and_stakes_affect_allocation(self) -> None:
        req = BrainRequest("Find conflicting notes about a transfer.")
        state = self.policy.select(req, self.plan)
        self.assertEqual(state.mode, Mode.DEEP)
        self.assertIn("reversibility_unknown", state.decisions)
        self.assertIn("uncertainty_signal", state.decisions)
        job = Job("lab", req, self.plan, Budget(), cognition=state)
        self.policy.before_round(job, ())
        self.assertEqual(state.mode, Mode.THOUGHTFUL)
        self.assertIn("no_verification_path", state.decisions)
        state = self.policy.select(req, self.plan)
        self.policy.limit(state, self.plan, Budget(seconds=0.1))
        self.assertEqual(state.mode, Mode.THOUGHTFUL)
        self.assertIn("limited_compute", state.decisions)

    def test_legacy_state_defaults_and_no_deep_for_hypotheticals_alone(self) -> None:
        req = BrainRequest("What if it rains?")
        baseline = CognitiveController().select(req, self.plan)
        self.assertEqual(baseline.mode, Mode.DEEP)
        self.assertEqual(self.policy.select(req, self.plan).mode, Mode.THOUGHTFUL)
        legacy = asdict(baseline)
        del legacy["policy"], legacy["decisions"]
        self.assertEqual(CognitiveState.decode(legacy), baseline)

    async def test_policy_mismatch_blocks_resumed_turn(self) -> None:
        job = Job("lab", BrainRequest("Hello"), self.plan, Budget(), status=Status.CHECKPOINTED)
        job.cognition = self.policy.select(job.request, self.plan)

        self.store.save(job, Event(job.id, "checkpointed", {}))
        reply = await self.host("", legacy=True).resume(self.credential, job.id)
        self.assertEqual(reply.error, "policy_changed")

    async def test_matched_comparison_and_negative_controls(self) -> None:
        self.assertEqual(cases(312, False), cases(313, False))
        self.assertNotEqual(cases(312, True), cases(313, True))
        report = await run(seed=312)
        self.assertGreaterEqual(
            len([r for r in report["cases"] if r["candidate"]["proposals"]]), 100
        )
        for split in ("fixed", "held"):
            self.assertGreater(report["paired"][split]["wins"], 0)
            # Synthetic case IDs and measurements explain a miss without exposing prompts.
            regressions = [
                row
                for row in report["cases"]
                if row["split"] == split
                and row["merged"]["passed"]
                and not row["candidate"]["passed"]
            ]
            self.assertEqual(report["paired"][split]["regressions"], 0, regressions)
        for row in report["cases"]:
            old, new = row["merged"], row["candidate"]
            self.assertEqual(old["budget"], new["budget"])
            if row["family"] == "persistent":
                self.assertFalse(new["passed"])
                self.assertEqual(new["repairs"], 1)
            if row["family"] == "approval":
                self.assertEqual((new["verified"], new["interventions"]), (0, 1))
            if row["family"] in {"clean", "social", "hypothetical"}:
                self.assertEqual(new["rounds"], old["rounds"])
                self.assertNotEqual(new["mode"], Mode.DEEP)
