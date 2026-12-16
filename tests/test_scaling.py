"""Verify scoped results and work preserved by the scaling changes."""

import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from benchmarks.scale import restarts, scale
from violett.prime import knowledge
from violett.prime.access import TestSessions, provision
from violett.prime.agenda import Goal
from violett.prime.investigations import Exploration, Investigations
from violett.prime.knowledge import KnowledgeMemory
from violett.prime.memory import Note
from violett.prime.planning import Plan, Route
from violett.prime.priority import InferenceSlots
from violett.prime.types import BrainRequest, Budget, Intent, Status
from violett.prime.work import Event, Job, SQLiteWorkStore


class ScalingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.sessions = TestSessions(("first", "second"))
        self.key = self.sessions.issue("first")
        self.user = self.sessions.authenticate(self.key)
        self.roots = provision(Path(self.enterContext(TemporaryDirectory())), self.sessions)
        self.store = SQLiteWorkStore(self.roots)
        self.api = Investigations(
            self.sessions,
            self.store,
            InferenceSlots(),
            Exploration(owners=frozenset({"first"}), clock=lambda: 1.0),
        )

    async def test_read_decodes_only_global_and_requested_records(self):
        memory = KnowledgeMemory(self.roots)
        for name, project in (("all", ""), ("here", "garden"), ("there", "kitchen")):
            await memory.propose(self.user, Note(name, "fact", f"Mint in {name}", name, project))
            await memory.approve(self.user, name)
        with patch.object(knowledge, "_decode", wraps=knowledge._decode) as decoder:
            hits = await memory.retrieve(self.user, BrainRequest("mint", "garden"))
        self.assertEqual({n.id for n in hits}, {"all", "here"})
        self.assertEqual(decoder.call_count, 2)

    def test_agenda_uses_one_consistent_read_and_keeps_owner_order(self):
        tasks = [self.api.propose(self.key, Goal(i, 600)) for i in range(8)]
        self.api.approve(self.key, tasks[2], 1)
        expected = [
            self.api.inspect(self.key, j.id) for j in self.store.open_investigations(self.user)
        ]
        with patch.object(self.store, "_connect", wraps=self.store._connect) as connect:
            self.assertEqual(list(self.api.agenda(self.key)), expected)
            self.assertEqual(connect.call_count, 1)
        self.assertFalse(self.api.agenda(self.sessions.issue("second")))
        self.assertFalse(self.store.open_traces(replace(self.user, project="x")))

    def test_recent_stale_work_does_not_hide_current_pending_tasks(self):
        def checkpoint(i, version):
            job = Job(
                "first",
                BrainRequest(f"task {i}", "garden"),
                Plan(Intent.TASK, Route.ANSWER, "verify"),
                Budget(),
                status=Status.CHECKPOINTED,
            )
            job.dialogue.memory_revision = version
            self.store.save(job, Event(job.id, "paused", {}, i))
            return job

        checkpoint(1, "v2")
        for i in range(2, 22):
            checkpoint(i, "v1")
        current = checkpoint(22, "v2")
        self.assertEqual(
            self.store.pending(self.user, current), ("checkpointed: task 1 (0 steps verified)",)
        )

    def test_checkpoint_uses_its_insert_cursor_even_with_interleaved_jobs(self):
        plan = Plan(Intent.TASK, Route.ANSWER, "verify")
        one, two = (Job("first", BrainRequest(n), plan, Budget()) for n in ("one", "two"))
        statements = []
        with self.store.lease(self.user, one.id), self.store._writer("first") as db:
            db.set_trace_callback(statements.append)
            for job in (one, two, one):
                self.store._write(db, job, Event(job.id, "paused", {}))
        self.assertEqual((one._seq, two._seq), (3, 2))
        self.assertFalse(any("last_insert_rowid" in s.lower() for s in statements))
        self.store.save(one, Event(one.id, "running", {}))

    async def test_profile_checks_results_and_commit_exits(self):
        result = await restarts(3)
        self.assertEqual(result["outcomes"]["passed"], 3)
        self.assertGreaterEqual(result["calls"]["transaction_exit"], result["calls"]["save"])
        self.assertGreater(result["sqlite"]["synchronous"], 0)
        report = await scale(20, 1)
        self.assertEqual(report["pending"], 1)
        self.assertGreater(report["knowledge_peak_bytes"], 0)
        with self.assertRaises(ValueError):
            await scale(10001, 1)
