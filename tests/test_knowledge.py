"""Exercise the reviewed memory boundary with on-disk databases and a deterministic clock."""

import asyncio
import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from violett.prime.access import TestSessions, provision
from violett.prime.actions import demo_gateway
from violett.prime.associations import Relation, Support
from violett.prime.brain import BrainDependencies, PrimeBrain
from violett.prime.knowledge import KnowledgeMemory
from violett.prime.memory import Note, VaultMemory
from violett.prime.routing import MockProvider, ModelRouter
from violett.prime.types import BrainRequest, Sensitivity, Status, UserContext
from violett.prime.work import SQLiteWorkStore


class KnowledgeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.sessions = TestSessions(("east", "west"))
        self.token = self.sessions.issue("east")
        self.user = self.sessions.authenticate(self.token)
        self.other = self.sessions.authenticate(self.sessions.issue("west"))
        self.roots = provision(Path(directory.name), self.sessions)
        self.now = 100.0
        self.memory = KnowledgeMemory(self.roots, clock=self.clock)
        self.delay = Note(
            "dispatch", "fact", "The shipping delay is four days.", "orders:1", "logistics"
        )
        self.request = BrainRequest("What is the delivery latency?", "logistics")
        self.unrelated = BrainRequest("oranges", "groceries")

    def clock(self) -> float:
        return self.now

    async def add(self, note: Note, *, key: str = "", confidence: float = 1.0) -> None:
        draft = await self.memory.propose(self.user, note, key=key, confidence=confidence)
        await self.memory.approve(self.user, draft)

    async def version(self) -> str:
        return await self.memory.revision(self.user, self.unrelated)

    async def test_deleted_draft_cannot_be_rebound_to_a_stale_approval(self) -> None:
        original = replace(self.delay, id="obsolete-unique-id", text="DELETED_TEXT_CANARY")
        draft = await self.memory.propose(self.user, original)
        await self.memory.delete(self.user, draft)
        restarted = KnowledgeMemory(self.roots, clock=self.clock)
        with self.assertRaisesRegex(ValueError, "Retired"):
            await restarted.propose(self.user, replace(original, text="different"))
        with self.assertRaises(LookupError):
            await restarted.approve(self.user, draft)
        self.assertEqual(await restarted.retrieve(self.user, self.request), ())
        payload = (self.roots["east"] / "db" / "knowledge.sqlite3").read_bytes()
        self.assertNotIn(original.text.encode(), payload)
        self.assertNotIn(draft.encode(), payload)
        # Retiring an identity never reserves the same ID for a different owner.
        self.assertEqual(await restarted.propose(self.other, original), draft)
        await self.add(self.delay)
        await self.memory.delete(self.user, self.delay.id)
        with self.assertRaisesRegex(ValueError, "Retired"):
            await restarted.propose(self.user, self.delay)

    async def test_private_duplicates_protect_confirmed_and_exact_id_matches(self) -> None:
        private = replace(self.delay, id="a-private", inferred=True)
        public = replace(
            self.delay, id="z-public", sensitivity=Sensitivity.P0, text=self.delay.text.upper()
        )
        await self.add(private, key="eta")
        await self.add(public, key="eta")
        for query in ("shipping", public.id):
            (note,) = await self.memory.retrieve(self.user, replace(self.request, text=query))
            self.assertFalse(note.inferred)
            self.assertEqual(note.sensitivity, Sensitivity.P2)
        await self.memory.delete(self.user, private.id)
        self.assertEqual(await self.memory.retrieve(self.user, self.request), (public,))
        await self.add(replace(private, id="scoped", project="another"))
        self.assertEqual(await self.memory.retrieve(self.user, self.request), (public,))
        await self.add(replace(private, id="same-text", project=""))
        (note,) = await self.memory.retrieve(self.user, replace(self.request, text=public.id))
        self.assertEqual(note.sensitivity, Sensitivity.P2)

    async def test_revision_tracks_simultaneous_activation_and_expiry_without_reading_bodies(
        self,
    ) -> None:
        await self.memory.propose(self.user, self.delay, valid_until=120)
        await self.memory.approve(self.user, self.delay.id)
        await self.memory.propose(self.user, replace(self.delay, id="successor"), valid_from=120)
        await self.memory.approve(self.user, "successor")
        with patch("violett.prime.knowledge._decode", side_effect=AssertionError("payload scan")):
            before = await self.version()
            self.now = 119
            self.assertEqual(await self.version(), before)
            self.now = 120
            after = await self.version()
            self.assertNotEqual(before, after)
            self.memory = KnowledgeMemory(self.roots, clock=self.clock)
            self.assertEqual(after, await self.version())

    async def test_approval_persistence_vector_ablation_and_expiry(self) -> None:
        before = await self.version()
        await self.memory.propose(self.user, self.delay, valid_from=110, valid_until=130)
        self.assertEqual(await self.version(), before)
        self.assertEqual(await self.memory.retrieve(self.user, self.request), ())
        self.memory = KnowledgeMemory(self.roots, clock=self.clock)
        self.assertIsNone((await self.memory.inspect(self.user, "dispatch")).approved)
        await self.memory.approve(self.user, "dispatch")
        approved = await self.version()
        self.assertNotEqual(approved, before)
        self.assertEqual(await self.memory.retrieve(self.user, self.request), ())
        self.now = 110
        active = await self.version()
        self.assertNotEqual(approved, active)
        self.assertEqual(await self.memory.retrieve(self.user, self.request), (self.delay,))
        lexical = KnowledgeMemory(self.roots, use_vectors=False, clock=self.clock)
        self.assertEqual(await lexical.retrieve(self.user, self.request), ())
        by_id = replace(self.request, text="dispatch")
        self.assertEqual(await lexical.retrieve(self.user, by_id), (self.delay,))
        self.now = 130
        self.assertEqual(await self.memory.retrieve(self.user, by_id), ())
        self.assertNotEqual(active, await self.version())

    async def test_optional_local_embeddings_and_validators(self) -> None:
        note = Note("grid", "concept", "oscillation", "log:1")
        await self.add(note)
        query = BrainRequest("vibration")
        self.assertFalse(await self.memory.retrieve(self.user, query))
        embedding = KnowledgeMemory(
            self.roots, word_vectors={"oscillation": (1, 0), "vibration": (1, 0)}
        )
        self.assertEqual(await embedding.retrieve(self.user, query), (note,))
        with self.assertRaises(ValueError):
            KnowledgeMemory(self.roots, word_vectors={"a": (1,), "b": (0, 1)})
        with self.assertRaises(ValueError):
            await self.memory.propose(self.user, self.delay, confidence=float("nan"))
        with self.assertRaises(ValueError):
            await self.memory.propose(self.user, self.delay, valid_until=self.now)
        with self.assertRaises(ValueError):
            await self.add(replace(self.delay, kind="goal", inferred=True))

    async def test_timed_correction_remains_retired_after_replacement_deleted(self) -> None:
        await self.add(self.delay, key="eta")
        update = replace(self.delay, id="update", text="Expect one day.", supersedes="dispatch")
        await self.memory.propose(self.user, update, valid_from=120)
        await self.memory.approve(self.user, update.id)
        self.assertEqual(await self.memory.retrieve(self.user, self.request), (self.delay,))
        self.now = 120
        self.assertEqual((await self.memory.inspect(self.user, "update")).key, "eta")
        self.assertEqual(await self.memory.retrieve(self.user, self.request), (update,))
        before = await self.version()
        await self.memory.delete(self.user, update.id)
        restarted = KnowledgeMemory(self.roots, clock=self.clock)
        self.assertNotEqual(before, await restarted.revision(self.user, self.unrelated))
        self.assertEqual(await restarted.retrieve(self.user, self.request), ())
        with self.assertRaises(LookupError):
            await restarted.inspect(self.user, update.id)

    async def test_deleting_scheduled_middle_record_cannot_fork_the_chain(self) -> None:
        await self.add(self.delay)
        scheduled = replace(self.delay, id="middle", supersedes="dispatch")
        # Removing an unapproved draft must leave the first handoff available.
        abandoned = await self.memory.propose(self.user, replace(scheduled, id="abandoned"))
        await self.memory.delete(self.user, abandoned)
        last = replace(scheduled, id="last", supersedes="middle", text="New shipping delay.")
        for note, start in ((scheduled, 120), (last, 130)):
            await self.memory.propose(self.user, note, valid_from=start)
            await self.memory.approve(self.user, note.id)
        await self.memory.delete(self.user, scheduled.id)
        restarted = KnowledgeMemory(self.roots, clock=self.clock)
        branch = await restarted.propose(self.user, replace(scheduled, id="branch"), valid_from=115)
        with self.assertRaises(ValueError):
            await restarted.approve(self.user, branch)
        self.assertEqual(await restarted.retrieve(self.user, self.request), (self.delay,))
        self.now = 120
        self.assertEqual(await restarted.retrieve(self.user, self.request), ())
        self.now = 130
        self.assertEqual(await restarted.retrieve(self.user, self.request), (last,))
        await restarted.delete(self.user, self.delay.id)

    async def test_conflicts_withhold_values_and_prefer_confirmed_over_inference(self) -> None:
        await self.add(self.delay, key="delivery latency")
        inferred = replace(self.delay, id="guess", inferred=True, text="One week.")
        await self.add(inferred, key="delivery latency")
        self.assertEqual(await self.memory.retrieve(self.user, self.request), (self.delay,))
        other = replace(self.delay, id="audit", text="Three weeks.", source="audit:3")
        await self.add(other, key="delivery latency")
        (conflict,) = await self.memory.retrieve(self.user, self.request)
        self.assertEqual(conflict.kind, "conflict")
        self.assertIn("audit:3", conflict.text)
        self.assertNotIn("week", conflict.text)
        by_value = replace(self.request, text="three weeks")
        self.assertEqual(await self.memory.retrieve(self.user, by_value), (conflict,))
        correction = replace(self.delay, id="confirmed", supersedes="audit")
        await self.add(correction)
        (fixed,) = await self.memory.retrieve(self.user, self.request)
        self.assertEqual(fixed, correction)
        self.assertFalse(fixed.inferred)

    async def test_ranking_deduplication_and_bounded_provenance(self) -> None:
        await self.add(Note("old", "fact", "plans amber", "ref:1"))
        self.now += 90 * 86400
        await self.add(Note("new", "fact", "plans green", "ref:2"))
        await self.add(Note("low", "fact", "plans orange", "ref:3"), confidence=0.01)
        await self.add(Note("copy", "fact", "plans  GREEN", "ref:4"), confidence=0.2)
        notes = await self.memory.retrieve(self.user, BrainRequest("plans"))
        self.assertEqual([n.id for n in notes], ["new", "old", "low"])
        long = Note("manual", "decision", "unused π. " * 600 + "The bearing is sealed.", "manual#3")
        await self.add(long)
        (excerpt,) = await self.memory.retrieve(self.user, BrainRequest("bearing"))
        self.assertLessEqual(len(excerpt.text.encode()), 1200)
        self.assertIn("sealed", excerpt.text)
        self.assertEqual(excerpt.source, long.source)
        self.assertEqual(await self.memory.retrieve(self.user, BrainRequest("manual")), (long,))

    async def test_user_and_project_separation(self) -> None:
        await self.add(self.delay)
        self.assertFalse(await self.memory.retrieve(self.other, self.request))
        self.assertFalse(await self.memory.retrieve(self.user, replace(self.request, project="")))
        with self.assertRaises(PermissionError):
            await self.memory.retrieve(replace(self.user, project="other"), self.request)
        with self.assertRaises(PermissionError):
            await self.memory.retrieve(UserContext("unknown", "x"), self.request)
        with self.assertRaises(LookupError):
            await self.memory.delete(self.other, self.delay.id)
        with self.assertRaises(LookupError):
            await self.memory.inspect(self.other, self.delay.id)
        with self.assertRaises(ValueError):
            KnowledgeMemory({"east": self.roots["east"], "west": self.roots["east"] / "vault"})
        with self.assertRaises(PermissionError):
            KnowledgeMemory({"east": self.roots["west"]})

    async def test_transfer_is_explicit_one_way_and_never_confirmed(self) -> None:
        method = Note("method", "method", "Batch small packets.", "test:7", "network")
        goal = Note("goal", "goal", "Reduce queues.", "request:1", "logistics")
        await self.add(method)
        await self.add(goal)
        await self.add(Note("other", "fact", "SOURCE_CANARY", "doc:8", "network"))
        await self.memory.link(
            self.user,
            "other",
            "method",
            Relation.EXPLAINS,
            source="doc:8",
            support=Support.VERIFIED,
        )
        self.assertEqual(await self.memory.retrieve(self.user, self.request), (goal,))
        for relation, support in (
            (Relation.RELATED, Support.ANALOGY),
            (Relation.TRANSFER, Support.VERIFIED),
        ):
            with self.assertRaises(ValueError):
                await self.memory.link(
                    self.user, "method", "goal", relation, source="test:7", support=support
                )
        before = await self.version()
        await self.memory.link(
            self.user,
            "method",
            "goal",
            Relation.TRANSFER,
            source="review:1",
            support=Support.ANALOGY,
            valid_until=150,
        )
        self.assertNotEqual(before, await self.version())
        self.memory = KnowledgeMemory(self.roots, clock=self.clock)
        current, hint = await self.memory.retrieve(self.user, self.request)
        self.assertEqual(current, goal)
        self.assertEqual((hint.kind, hint.inferred, hint.source), ("analogy", True, "review:1"))
        self.assertIn("Verify applicability", hint.text)
        self.assertIn("Batch small packets", hint.text)
        self.assertNotIn("SOURCE_CANARY", hint.text)
        reverse = await self.memory.retrieve(self.user, BrainRequest("packets", "network"))
        self.assertNotIn(goal, reverse)
        self.assertEqual(await self.memory.edges(self.other), ())
        active = await self.version()
        self.now = 150
        self.assertNotEqual(active, await self.version())
        self.assertEqual(await self.memory.retrieve(self.user, self.request), (goal,))
        await self.memory.delete(self.user, "method")
        self.assertEqual(await self.memory.edges(self.user), ())

    async def test_discovery_proposes_only_without_persisting_and_support_stays_tentative(
        self,
    ) -> None:
        await self.add(Note("energy", "principle", "Reduce energy use", "ref:1"))
        await self.add(Note("power", "constraint", "Lower power", "ref:2"))
        await self.add(Note("apart", "goal", "Track costs", "ref:3", "other"))
        before = await self.version()
        (edge,) = await self.memory.discover(self.user, "energy")
        self.assertEqual((edge.target, edge.support), ("power", Support.HYPOTHESIS))
        self.assertEqual(await self.memory.edges(self.user), ())
        self.assertEqual(before, await self.version())
        await self.memory.link(
            self.user,
            "energy",
            "power",
            Relation.CONSTRAINS,
            source="ref:4",
            support=Support.SUPPORTED,
        )
        self.assertEqual(await self.memory.discover(self.user, "energy"), ())
        _, hint = await self.memory.retrieve(self.user, BrainRequest("use"))
        self.assertTrue(hint.inferred)
        self.assertIn("supported", hint.text)
        await self.memory.unlink(self.user, "energy", "power", Relation.CONSTRAINS)
        self.assertEqual(await self.memory.edges(self.user), ())

    async def test_compatible_read_only_vault_and_revision_invalidation(self) -> None:
        memory = KnowledgeMemory(self.roots, vault=VaultMemory(self.roots))
        path = self.roots["east"] / "vault" / "Prime" / "fixture.md"
        path.write_text(
            "---\nid: ref1\ntype: fact\nsource: user\n---\n# Parcel\nShipping delay is short."
        )
        before = path.read_bytes()
        fingerprint = await memory.revision(self.user, self.unrelated)
        (note,) = await memory.retrieve(self.user, self.request)
        self.assertEqual(note.source, "Prime/fixture.md#Parcel")
        self.assertEqual(path.read_bytes(), before)
        info = path.stat()
        path.write_bytes(before.replace(b"short", b"large"))
        os.utime(path, ns=(info.st_atime_ns, info.st_mtime_ns))
        changed = await memory.revision(self.user, self.unrelated)
        self.assertNotEqual(fingerprint, changed)
        path.unlink()
        self.assertNotEqual(changed, await memory.revision(self.user, self.unrelated))
        self.assertEqual(await memory.retrieve(self.user, self.request), ())

    async def test_concurrent_approvals_are_atomic(self) -> None:
        await self.memory.propose(self.user, self.delay)
        results = await asyncio.gather(
            *(self.memory.approve(self.user, "dispatch") for _ in range(2)), return_exceptions=True
        )
        self.assertEqual(sum(isinstance(r, ValueError) for r in results), 1)
        self.assertEqual(await self.memory.retrieve(self.user, self.request), (self.delay,))

    async def test_consolidation_requires_verified_actions_then_explicit_review(self) -> None:
        store = SQLiteWorkStore(self.roots)
        brain = PrimeBrain(
            BrainDependencies(
                self.sessions,
                store,
                self.memory,
                ModelRouter([MockProvider()]),
                demo_gateway(("east", "west")),
            )
        )
        chat = await brain.handle(self.token, BrainRequest("Hello"))
        with self.assertRaises(ValueError):
            await self.memory.consolidate(self.user, store, chat.task_id)
        job = await brain.handle(self.token, BrainRequest("add 4 and 3", project="test"))
        self.assertIs(job.status, Status.SUCCEEDED)
        with self.assertRaises(LookupError):
            await self.memory.consolidate(self.other, store, job.task_id)
        draft = await self.memory.consolidate(self.user, store, job.task_id)
        query = BrainRequest(draft, project="test")
        self.assertEqual(await self.memory.retrieve(self.user, query), ())
        await self.memory.approve(self.user, draft)
        (note,) = await self.memory.retrieve(self.user, query)
        self.assertEqual(note.source, "task:" + job.task_id)
        self.assertIn("Verified actions: add", note.text)
