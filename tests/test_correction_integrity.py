"""Review-time temporal semantics and relevance through the executive."""

import sqlite3
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock

from violett.prime.access import TestSessions, provision
from violett.prime.actions import ActionGateway
from violett.prime.brain import BrainDependencies, PrimeBrain
from violett.prime.knowledge import KnowledgeMemory
from violett.prime.memory import Note, VaultMemory
from violett.prime.routing import MockProvider, ModelRouter
from violett.prime.types import BrainRequest, Budget, Status
from violett.prime.work import SQLiteWorkStore


class CorrectionIntegrity(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.now = 10.0
        self.sessions = TestSessions(("east", "west"))
        self.key = self.sessions.issue("east")
        self.user = self.sessions.authenticate(self.key)
        self.roots = provision(Path(self.enterContext(TemporaryDirectory())), self.sessions)
        self.memory = self.reopen()
        self.question = BrainRequest("Which airport gate?", "trip")
        self.deps = BrainDependencies(
            self.sessions,
            SQLiteWorkStore(self.roots),
            self.memory,
            ModelRouter([MockProvider()]),
            ActionGateway([], {}),
        )

    def reopen(self):
        return KnowledgeMemory(self.roots, vault=VaultMemory(self.roots), clock=lambda: self.now)

    async def stage(self, name, prior="", start=None, end=None, *, key=""):
        note = Note(name, "fact", f"Airport gate {name}", f"log/{name}", "trip", supersedes=prior)
        await self.memory.propose(self.user, note, valid_from=start, valid_until=end, key=key)

    async def approve(self, *args, **kwargs):
        await self.stage(*args, **kwargs)
        await self.memory.approve(self.user, args[0])

    async def current(self):
        return [n.id for n in await self.reopen().retrieve(self.user, self.question)]

    async def test_earlier_successor_is_rejected_atomically_then_can_be_reviewed_on_time(self):
        await self.approve("A")
        await self.approve("B", "A", 20)
        await self.stage("C", "B", 10)
        before = await self.memory.revision(self.user, self.question)
        with self.assertRaises(ValueError):
            await self.memory.approve(self.user, "C")
        self.assertEqual(await self.reopen().revision(self.user, self.question), before)
        self.assertIsNone((await self.memory.inspect(self.user, "B")).valid_until)
        self.assertIsNone((await self.memory.inspect(self.user, "C")).approved)
        self.assertEqual(await self.current(), ["A"])
        self.now = 20
        self.assertEqual(await self.current(), ["B"])
        self.now = 21
        await self.reopen().approve(self.user, "C")
        self.assertEqual(await self.current(), ["C"])
        self.assertEqual((await self.memory.inspect(self.user, "B")).valid_until, 21)

    async def test_two_future_successors_cannot_branch_even_without_a_claim_key(self):
        await self.approve("A")
        await self.approve("B", "A", 20)
        for name, start in (("C", 15), ("D", 20), ("E", 25)):
            with self.subTest(start=start), self.assertRaises(ValueError):
                await self.approve(name, "A", start)
        self.now = 30
        self.assertEqual(await self.current(), ["B"])

    async def test_expiry_or_deletion_never_revives_a_superseded_record(self):
        await self.approve("A", key="gate")
        await self.approve("B", "A", 20)
        await self.approve("C", "B", 30, 40)
        for t, expected in [(19, ["A"]), (20, ["B"]), (29, ["B"]), (30, ["C"]), (40, [])]:
            self.now = t
            self.assertEqual(await self.current(), expected)
        await self.memory.delete(self.user, "C")
        await self.memory.delete(self.user, "B")
        self.assertEqual(await self.current(), [])
        with self.assertRaises(ValueError):
            await self.approve("D", "A")

    async def test_future_correction_deleted_before_activation_preserves_retirement(self):
        await self.approve("A")
        await self.approve("B", "A", 20)
        await self.memory.delete(self.user, "B")
        self.assertEqual(await self.current(), ["A"])
        self.now = 20
        self.assertEqual(await self.current(), [])

    async def test_impossible_legacy_interval_requires_owner_review(self):
        await self.approve("A")
        await self.approve("B", "A", 20)
        with closing(sqlite3.connect(self.roots["east"] / "db/knowledge.sqlite3")) as db, db:
            db.execute("UPDATE items SET valid_until=10 WHERE id='B'")
        with self.assertRaisesRegex(ValueError, "interval"):
            await self.current()
        self.assertEqual((await self.memory.inspect(self.user, "B")).valid_from, 20)

    async def test_conflict_is_scoped_and_rechecked_at_the_boundary(self):
        await self.approve("A", key="gate")
        await self.approve("B", "A", 20)
        await self.approve("C", start=20, key="gate")
        host = PrimeBrain(self.deps)
        before = await host.handle(self.key, self.question)
        self.assertIn("gate A", before.text)
        self.now = 20
        after = await host.handle(self.key, self.question)
        self.assertEqual(after.status, Status.BLOCKED)
        self.assertEqual(host.inspect(self.key, after.task_id).metrics.model_rounds, 0)
        self.assertNotIn("gate A", after.text)

    async def test_ranked_corrections_survive_compilation_and_answer_verification(self):
        for name, text, prior, project in (
            ("oldship", "Freight dock closes at noon.", "", "local"),
            ("oldmusic", "Violin rehearsal starts at noon.", "", "local"),
            ("ship", "Freight dock closes at sunset.", "oldship", "local"),
            ("music", "Violin rehearsal starts at dusk.", "oldmusic", "local"),
            ("private", "Freight dock closes overseas.", "", "other"),
        ):
            (self.roots["east"] / "vault/Prime" / f"{name}.md").write_text(
                f"---\nid: {name}\ntype: fact\nsource: user\nproject: {project}\n"
                f"supersedes: {prior}\n---\n{text}",
                encoding="utf8",
            )
        for limit in (1200, 8192):
            for memory in (self.memory, VaultMemory(self.roots)):
                with self.subTest(limit=limit, adapter=type(memory).__name__):
                    q = BrainRequest(
                        "When does the freight dock close?",
                        "local",
                        f"{limit}-{type(memory).__name__}",
                    )
                    self.assertEqual(
                        [n.id for n in await memory.retrieve(self.user, q)], ["ship", "music"]
                    )
                    host = PrimeBrain(
                        replace(self.deps, memory=memory, budget=Budget(context_tokens=limit))
                    )
                    result = await host.handle(self.key, q)
                    self.assertEqual(result.status, Status.SUCCEEDED)
                    self.assertIn("sunset", result.text)
                    self.assertEqual(result.sources[0], "Prime/ship.md")
                    self.assertEqual(len(result.sources), 1 if limit == 1200 else 2)
                    self.assertNotIn("private", str(result.sources))

    async def test_markdown_type_cannot_claim_reviewed_procedure_priority(self):
        await self.approve("A")
        await self.approve("B", "A")
        (self.roots["east"] / "vault/Prime/method.md").write_text(
            "---\nid: method\ntype: procedure\nproject: trip\n---\nAirport gate Z",
            encoding="utf8",
        )
        reviewed = Note(
            "reviewed", "procedure", "Check gate logs.", "approved", "trip", inferred=True
        )
        for hint, expected in ((None, "log/B"), (reviewed, "approved")):
            with self.subTest(source=expected):
                procedures = AsyncMock()
                procedures.suggest.return_value = hint
                procedures.revision.return_value = reviewed.source
                host = PrimeBrain(
                    replace(self.deps, procedures=procedures, budget=Budget(context_tokens=1080))
                )
                result = await host.handle(self.key, replace(self.question, conversation=expected))
                self.assertEqual(result.status, Status.SUCCEEDED)
                self.assertEqual(result.sources, (expected,))
                if hint:
                    procedures.observe.assert_awaited_once()
                else:
                    self.assertIn("gate B", result.text)
                    procedures.observe.assert_not_awaited()

    async def test_source_collision_cannot_credit_an_excluded_procedure(self):
        source = "method/v1"
        await self.memory.propose(self.user, Note("gate", "fact", "Airport gate B", source, "trip"))
        await self.memory.approve(self.user, "gate")
        procedures = AsyncMock()
        procedures.suggest.return_value = Note(
            "reviewed", "procedure", "Large method " * 100, source, "trip", inferred=True
        )
        procedures.revision.return_value = source
        host = PrimeBrain(
            replace(self.deps, procedures=procedures, budget=Budget(context_tokens=1200))
        )
        result = await host.handle(self.key, self.question)
        self.assertEqual(result.sources, (source,))
        self.assertIn("gate B", result.text)
        self.assertFalse(host.inspect(self.key, result.task_id).cognition.procedure)
        procedures.observe.assert_not_awaited()
