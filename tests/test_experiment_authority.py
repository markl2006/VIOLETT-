"""Exercise registry upgrades against real, owner-scoped approval histories."""

import asyncio
import json
import unittest
from dataclasses import asdict, replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from violett.prime.access import TestSessions, provision
from violett.prime.agenda import Goal, project
from violett.prime.attention import Action
from violett.prime.epistemics import Support
from violett.prime.experiment_families import CONTEXT, RETRIEVAL, family
from violett.prime.investigations import Exploration, Investigations
from violett.prime.priority import InferenceSlots
from violett.prime.sandbox import Measurement, Trial
from violett.prime.types import Status
from violett.prime.work import Event, SQLiteWorkStore


def registry(**changes):
    return patch(
        "violett.prime.experiment_families.FAMILIES",
        {"retrieval": RETRIEVAL, "context": replace(CONTEXT, **changes)},
    )


class ApprovalTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.sessions = TestSessions(("owner", "peer"))
        self.key = self.sessions.issue("owner")
        self.roots = provision(Path(self.enterContext(TemporaryDirectory())), self.sessions)
        self.policy = Exploration(
            frozenset({"owner"}),
            CONTEXT.candidates + RETRIEVAL.candidates,
            lab=self,
            clock=lambda: 10,
        )
        self.api = self.open_host()
        self.goal = Goal(263, 4000, family="context")
        self.started, self.release = asyncio.Event(), asyncio.Event()
        self.release.set()
        self.trials = []

    def open_host(self):
        return Investigations(
            self.sessions, SQLiteWorkStore(self.roots), InferenceSlots(), self.policy
        )

    def approve(self, goal):
        task = self.api.propose(self.key, goal)
        self.api.approve(self.key, task, 1)
        return task

    async def measure(self, trial: Trial) -> Measurement:
        self.trials.append(trial)
        self.started.set()
        await self.release.wait()
        spec = family(trial.family)
        if trial.op == "observe":
            result = spec.observe(trial.seed)
        elif trial.op == "evaluate":
            result = spec.evaluate(trial.seed, trial.candidate)
        else:
            assert trial.evaluation is not None
            result = spec.verify(trial.seed, trial.candidate, trial.evaluation)
        return Measurement(result, 1, 1, "fixture", trial.family)

    async def test_reorder_preserves_proposal_approval_and_dispatch_across_restart(self):
        task = self.api.propose(self.key, self.goal)
        await self.api.monitor(self.key)  # attention advances the cursor but not the goal
        with registry(candidates=("unchanged", "pack_pairs", "single_record")):
            self.api = self.open_host()
            proposal = self.api.inspect(self.key, task)
            self.assertEqual(proposal.goal.candidate, "pack_pairs")
            self.api.approve(self.key, task, proposal.revision)
        with registry(candidates=("single_record", "pack_pairs", "unchanged")):
            self.api = self.open_host()
            await self.api.run(self.key)
            item = self.api.inspect(self.key, task)
            self.assertEqual(item.trace[item.approved - 1].data["goal_revision"], 1)
            self.assertEqual([t.candidate for t in self.trials], ["", "pack_pairs", "pack_pairs"])
            self.assertTrue(item.verified)
            self.assertEqual(item.review, "pending")

    async def test_retired_candidate_can_be_inspected_cancelled_and_erased_alongside_live_work(
        self,
    ):
        old = self.approve(replace(self.goal, control="unchanged"))
        await self.api.run(self.key, steps=3)
        live = self.approve(self.goal)
        with registry(candidates=("pack_pairs", "single_record")):
            self.api = self.open_host()
            self.assertEqual(len(self.api.agenda(self.key)), 2)
            retired = self.api.inspect(self.key, old)
            self.assertEqual(retired.goal.candidate, "unchanged")
            self.assertEqual((retired.next_action, retired.approved), (Action.IDLE, 0))
            self.assertEqual(retired.trace[-1].data["result"]["candidate"], "unchanged")
            await self.api.run(self.key)
            self.assertTrue(self.api.inspect(self.key, live).verified)
            self.assertEqual(self.api.inspect(self.key, old), retired)
            self.assertEqual((await self.api.cancel(self.key, old)).status, Status.CANCELLED)
            self.api.erase(self.key, old, retired.revision + 1)

    async def test_removing_family_does_not_require_its_decoder_or_allow_review(self):
        task = self.approve(self.goal)
        await self.api.run(self.key)
        open_task = self.approve(self.goal)
        live = self.approve(Goal(263, 4000))
        with patch("violett.prime.experiment_families.FAMILIES", {"retrieval": RETRIEVAL}):
            item = self.api.inspect(self.key, task)
            self.assertEqual((item.review, item.belief.status), ("stale", Support.UNKNOWN))
            self.assertIsNone(item.evaluation)
            with self.assertRaises(PermissionError):
                self.api.review(self.key, task, item.revision, accept=True)
            self.assertEqual((await self.api.monitor(self.key)).task_id, live)
            self.assertEqual((await self.api.cancel(self.key, open_task)).status, Status.CANCELLED)

    async def test_version_change_while_worker_runs_discards_the_late_result(self):
        task = self.approve(self.goal)
        self.release.clear()
        running = asyncio.create_task(self.api.monitor(self.key))
        await asyncio.wait_for(self.started.wait(), timeout=2)
        with registry(version=2):
            self.release.set()
            await running
            item = self.api.inspect(self.key, task)
            self.assertFalse(item.approved)
            self.assertEqual(item.used, 1)
            self.assertNotIn("observed", [e.name for e in item.trace])
            self.assertEqual((await self.api.cancel(self.key, task)).status, Status.CANCELLED)

    async def test_changed_criteria_without_version_bump_require_new_authority(self):
        task = self.approve(self.goal)
        with registry(criteria="Different comparison"):
            self.assertEqual((await self.api.monitor(self.key)).action, Action.IDLE)
            self.assertEqual(self.api.inspect(self.key, task).stop, "version_changed")
            self.assertFalse(self.trials)

    def test_mismatched_approval_cannot_authorize_or_load_receipts(self):
        task = self.approve(self.goal)
        events = self.api._store.events(self.sessions.authenticate(self.key), task)
        fields = events[-1].fields
        for key, value in {
            "family": "retrieval",
            "scope": "other",
            "dataset_version": 2,
            "goal_revision": True,
            "seed": 264,
            "candidate": "unchanged",
            "calls": 5,
            "expires": 5000,
        }.items():
            with self.subTest(key=key):
                payload = {**json.loads(fields["data"]), key: value}
                changed = replace(events[-1], fields={**fields, "data": json.dumps(payload)})
                item = project([events[0], changed], 10)
                self.assertEqual((item.approved, item.stop), (0, "approval_mismatch"))

    async def legacy_events(self, goal):
        task = self.approve(goal)
        await self.api.run(self.key)
        events = self.api._store.events(self.sessions.authenticate(self.key), task)
        legacy = []
        for event in events:
            data = json.loads(event.fields["data"])
            if event.name == "proposed":
                del data["goal"]["candidate"]
                if goal.family == "retrieval":
                    del data["goal"]["family"]
            elif event.name == "approved":
                data = {k: data[k] for k in ("scope", "expires", "candidate", "goal_revision")}
            elif goal.family == "retrieval":
                data.pop("family", None)
                if data.get("proposal"):
                    del data["proposal"]["family"]
            legacy.append(replace(event, fields={**event.fields, "data": json.dumps(data)}))
        return legacy

    async def test_legacy_receipts_must_belong_to_the_approved_experiment(self):
        events = await self.legacy_events(self.goal)
        for safe in (events, await self.legacy_events(Goal(263, 4000))):
            item = project(safe, 10)
            self.assertEqual((item.approved, item.verified, item.review), (2, True, "pending"))
        for name, section, field, value in (
            ("observed", "result", "seed", 264),
            ("designed", "", "candidate", "unchanged"),
            ("evaluated", "result", "candidate", "unchanged"),
            ("evaluated", "result", "seed", 264),
            ("verified", "", "family", "retrieval"),
            ("learned", "proposal", "candidate", "unchanged"),
            ("learned", "evidence", "source", "unrelated"),
        ):
            with self.subTest(name=name, field=field):
                index = next(i for i, e in enumerate(events) if e.name == name)
                event = events[index]
                data = json.loads(event.fields["data"])
                (data[section] if section else data)[field] = value
                changed = replace(event, fields={**event.fields, "data": json.dumps(data)})
                mixed = [*events[:index], changed, *events[index + 1 :]]
                if name != "learned":
                    self.assertEqual(project(mixed[: index + 1], 10).stop, "approval_mismatch")
                item = project(mixed, 10)
                self.assertEqual(item.trace[index].data, data)
                self.assertEqual((item.approved, item.verified, item.review), (0, False, "stale"))
                self.assertIsNone(item.evaluation)
                self.assertEqual(item.belief.status, Support.UNKNOWN)
                self.assertEqual(item.next_action, Action.IDLE)

    def test_pre_family_schema_uses_original_primary_even_under_a_new_default(self):
        goal = asdict(Goal(263, 4000))
        del goal["family"], goal["candidate"]
        entries = [
            ("proposed", {"goal": goal}),
            ("attention", {}),
            (
                "approved",
                {
                    "goal_revision": 2,
                    "scope": "synthetic_retrieval_only",
                    "expires": 4000,
                    "candidate": "verified_first",
                },
            ),
        ]
        events = [
            Event("task", name, {"version": 1, "revision": i, "data": json.dumps(data)}, 10)
            for i, (name, data) in enumerate(entries, 1)
        ]
        shifted = replace(RETRIEVAL, candidates=("null", "verified_first", "lexical_only"))
        with patch("violett.prime.experiment_families.FAMILIES", {"retrieval": shifted}):
            item = project(events, 10)
            self.assertEqual((item.goal.candidate, item.approved), ("verified_first", 3))
