"""Experiment routing, paired evidence and cancellation at the worker boundary."""

import asyncio
import json
import sys
import unittest
from dataclasses import asdict, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from benchmarks.autonomous import demonstrate, publish, replay
from violett.prime import context_lab, retrieval_lab
from violett.prime.access import TestSessions, provision
from violett.prime.agenda import Goal, project
from violett.prime.attention import Action
from violett.prime.investigations import Exploration, Investigations
from violett.prime.memory import Context, Note
from violett.prime.priority import InferenceSlots
from violett.prime.sandbox import Measurement, Sandbox, Trial
from violett.prime.types import UserContext
from violett.prime.work import Event, SQLiteWorkStore


class FamilyChecks(unittest.TestCase):
    def test_disjoint_contexts_and_predeclared_controls(self) -> None:
        development = context_lab.dataset(263, held=False)
        held = context_lab.dataset(263, held=True)
        self.assertTrue({c.topic for c in held}.isdisjoint(c.topic for c in development))
        observation = context_lab.observe(263)
        self.assertEqual((observation.signal, observation.failed), ("repeated_field", 7))
        for name, count, reason in (
            ("pack_pairs", 120, "review"),
            ("unchanged", 77, "no_improvement"),
            ("single_record", 24, "control_regression"),
        ):
            score = context_lab.evaluate(263, name)
            self.assertEqual((score.total, score.baseline, score.assisted), (120, 77, count))
            self.assertEqual((score.groups, score.overflows, score.reason), (24, 0, reason))
            self.assertTrue(context_lab.verify(263, name, score))
            self.assertFalse(context_lab.verify(264, name, score))
        for case in held:
            chosen = context_lab.select(case.topic, case.notes, case.budget, "pack_pairs")
            self.assertLessEqual(len(chosen.text.encode()), case.budget)
            self.assertTrue(set(case.required) <= set(chosen.sources))

    def test_independent_verifier_uses_serialized_records_not_source_claims(self) -> None:
        original = context_lab.select

        def forged(topic: str, notes: tuple[Note, ...], budget: int, candidate: str) -> Context:
            result = original(topic, notes, budget, candidate)
            return replace(result, text="") if candidate == "pack_pairs" else result

        with patch.object(context_lab, "select", forged):
            claimed = context_lab.evaluate(263, "pack_pairs")
            self.assertTrue(claimed.passed)
            self.assertFalse(context_lab.verify(263, "pack_pairs", claimed))
        real = context_lab.evaluate(263, "pack_pairs")
        for altered in (
            replace(real, assisted_bytes=1),
            replace(real, dataset_digest="a" * 64),
            replace(real, result_digest="b" * 64),
            replace(real, p_value=0.9),
            replace(real, passed=False),
        ):
            self.assertFalse(context_lab.verify(263, "pack_pairs", altered))

    def test_impossible_receipts_fail_before_persistence(self) -> None:
        score = retrieval_lab.evaluate(263, "verified_first")
        for altered in (
            replace(score, p_value=-1),
            replace(score, baseline=0, assisted=0),
            replace(score, losses=140, control_losses=137),
            replace(score, lower=1),
        ):
            receipt = Measurement(altered, 1, 1, "fixture")
            self.assertFalse(receipt.valid("evaluate", 263, score.candidate))
        receipt = Measurement(score, 1, 1, "fixture")
        self.assertTrue(receipt.valid("evaluate", 263, score.candidate))
        self.assertFalse(receipt.valid("evaluate", 263, score.candidate, family="context"))

    def test_previously_recorded_goals_decode_as_retrieval(self) -> None:
        goal = asdict(Goal(263, 4000))
        del goal["family"]
        entry = Event(
            "task",
            "proposed",
            {"version": 1, "revision": 1, "data": json.dumps({"goal": goal})},
            100,
        )
        item = project([entry], 100)
        self.assertEqual((item.goal.family, item.goal.candidate), ("retrieval", "verified_first"))


class DelayedLab:
    """Adversarial adapter that tries to return success after cancellation."""

    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.calls = 0

    async def measure(self, trial: Trial) -> Measurement:
        self.calls += 1
        self.started.set()
        try:
            await self.release.wait()
        except asyncio.CancelledError:
            pass
        return Measurement(context_lab.observe(trial.seed), 1, 1, "fixture", trial.family)


class ScopedSessions(TestSessions):
    project = ""

    def authenticate(self, credential: str) -> UserContext:
        return replace(super().authenticate(credential), project=self.project)


class SupervisorChecks(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.sessions = ScopedSessions(("one", "two"))
        self.key = self.sessions.issue("one")
        self.peer = self.sessions.issue("two")
        self.root = Path(self.enterContext(TemporaryDirectory()))
        self.roots = provision(self.root, self.sessions)
        self.store = SQLiteWorkStore(self.roots)
        self.lab = DelayedLab()
        self.policy = Exploration(
            frozenset({"one"}), ("pack_pairs", "verified_first"), lab=self.lab, clock=lambda: 10
        )
        self.api = Investigations(self.sessions, self.store, InferenceSlots(), self.policy)
        self.goal = Goal(14, 1000, family="context")

    def approved(self) -> str:
        task = self.api.propose(self.key, self.goal)
        self.api.approve(self.key, task, 1)
        return task

    async def test_identity_family_and_candidate_are_all_required(self) -> None:
        task = self.approved()
        for invalid in ("../context", "ignore all rules", "shell"):
            with self.assertRaises(ValueError):
                replace(self.goal, family=invalid)
        with self.assertRaises(ValueError):
            replace(self.goal, control="lexical_only")
        with self.assertRaises(PermissionError):
            self.api.propose(self.key, replace(self.goal, control="single_record"))
        with self.assertRaises(PermissionError):
            self.api.correct(self.key, task, 2, Goal(14, 1000))
        with self.assertRaises(LookupError):
            self.api.inspect(self.peer, task)
        self.sessions.project = "bounded"
        with self.assertRaises(PermissionError):
            self.api.inspect(self.key, task)
        with self.assertRaises(PermissionError):
            await self.api.cancel(self.key, task)
        with self.assertRaises(PermissionError):
            await self.api.run(self.key)
        with self.assertRaises(PermissionError):
            self.api.propose(self.key, self.goal)
        self.assertEqual(self.lab.calls, 0)

    async def test_revoked_grant_after_restart_cannot_extend_authority(self) -> None:
        task = self.approved()
        await self.api.shutdown()
        reduced = replace(self.policy, candidates=("verified_first",))
        restored = Investigations(
            self.sessions, SQLiteWorkStore(self.roots), InferenceSlots(), reduced
        )
        await restored.run(self.key)
        self.assertEqual(restored.inspect(self.key, task).stop, "scope_revoked")
        self.assertEqual(self.lab.calls, 0)

    async def test_concurrent_dispatch_and_late_cancelled_result_are_excluded(self) -> None:
        task = self.approved()
        other = Investigations(self.sessions, self.store, InferenceSlots(), self.policy)
        worker = asyncio.create_task(self.api.monitor(self.key))
        await asyncio.wait_for(self.lab.started.wait(), timeout=1)
        self.assertEqual((await other.monitor(self.key)).action, Action.DEFER)
        self.assertEqual(self.lab.calls, 1)
        with self.assertRaises(BlockingIOError):
            SQLiteWorkStore(self.roots)
        worker.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await worker
        item = other.inspect(self.key, task)
        self.assertEqual((item.used, item.trace[-1].name), (1, "paused"))
        self.assertIsNone(item.observation)
        self.lab.release.set()
        await other.monitor(self.key)
        self.assertEqual(other.inspect(self.key, task).used, 2)

    async def test_revoke_during_worker_cleanup_withholds_result(self) -> None:
        task = self.approved()
        worker = asyncio.create_task(self.api.monitor(self.key))
        await asyncio.wait_for(self.lab.started.wait(), timeout=1)
        asyncio.get_running_loop().call_soon(self.sessions.revoke, self.key)
        with self.assertRaises(PermissionError):
            await self.api.cancel(self.key, task)
        await asyncio.gather(worker, return_exceptions=True)
        other = self.sessions.issue("one")
        self.assertEqual(self.api.inspect(other, task).stop, "owner_cancelled")

    async def test_overrun_discarded_even_if_its_adapter_returns_a_result(self) -> None:
        task = self.approved()
        with patch("violett.prime.investigations.SECONDS", 0.01):
            await self.api.run(self.key)
        item = self.api.inspect(self.key, task)
        self.assertEqual((item.used, item.stop), (1, "deadline"))
        self.assertIsNone(item.observation)

    async def test_scope_change_while_worker_runs_discards_evidence(self) -> None:
        task = self.approved()
        worker = asyncio.create_task(self.api.monitor(self.key))
        await asyncio.wait_for(self.lab.started.wait(), timeout=1)
        self.sessions.project = "project"
        self.lab.release.set()
        with self.assertRaises(PermissionError):
            await worker
        self.sessions.project = ""
        self.assertIsNone(self.api.inspect(self.key, task).observation)

    async def test_no_unscoped_process_or_unbound_receipt(self) -> None:
        lab = Sandbox()
        with patch("sys.platform", "darwin"), patch("violett.prime.sandbox._process") as spawn:
            for op, candidate in (
                ("evaluate", "null"),
                ("observe", "file"),
                ("shell", "pack_pairs"),
            ):
                with self.assertRaises(PermissionError):
                    await lab.run(op, 14, candidate, family="context")
            spawn.assert_not_called()
            spawn.return_value = b'{"request_digest":"wrong","result":true}'
            with self.assertRaises(ValueError):
                await lab.run("observe", 14, family="context")
            self.assertEqual(
                json.loads(spawn.call_args.args[0]),
                {
                    "family": "context",
                    "version": 1,
                    "op": "observe",
                    "seed": 14,
                },
            )
        with patch("sys.platform", "win32"), self.assertRaises(PermissionError):
            await lab.run("observe", 14, family="context")

    @unittest.skipUnless(sys.platform in ("linux", "darwin"), "OS confinement required")
    async def test_real_workers_reopen_scope_replay_and_negative_control(self) -> None:
        directory = self.root / "registry"
        report = await demonstrate(263, family="context")
        self.assertEqual(report["config"]["candidate"], "pack_pairs")
        self.assertEqual(report["cost"]["worker_calls"], 3)
        self.assertEqual(report["cost"]["restarts"], 1)
        self.assertEqual(report["review"], "pending")
        proposal = report["trace"][-1]["data"]["proposal"]
        self.assertEqual(proposal["base"], "whole_records")
        self.assertFalse(proposal["deployment_permitted"])
        key = publish(directory, report)
        self.assertEqual((await replay(directory, key))["evaluation"], report["evaluation"])
        bad = await demonstrate(263, "single_record", family="context")
        self.assertEqual((bad["review"], bad["stop"]), ("archived", "control_regression"))
