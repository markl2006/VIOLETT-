"""Real persisted synthetic sessions with explicit review, correction and isolation."""

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

from violett.prime.access import TestSessions, provision
from violett.prime.knowledge import KnowledgeMemory
from violett.prime.memory import Note
from violett.prime.memory_lifecycle import Candidate, MemoryLifecycle, PrioritizedMemory, rank_notes
from violett.prime.types import BrainRequest, Sensitivity, UserContext


class LifecycleTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.roots = provision(Path(temporary.name), TestSessions(("a", "b")))
        self.now = 10.0
        self.memory = KnowledgeMemory(self.roots, clock=lambda: self.now)
        self.lifecycle = MemoryLifecycle(self.memory)
        self.user = UserContext("a", "first-session", "project")

    def candidate(self, id="one", text="Delivery lead time is four days", **kwargs):
        return Candidate(
            Note(id, "project", text, "source-" + id, "project", **kwargs), "lead-time"
        )

    async def store(self, candidate):
        assessment = await self.lifecycle.propose(self.user, candidate, authorized=True)
        await self.lifecycle.approve(self.user, candidate.note.id, authorized=True)
        return assessment

    async def test_explicit_candidate_approval_and_reopen_retrieval(self):
        candidate = self.candidate()
        for action in [
            lambda: self.lifecycle.propose(self.user, candidate),
            lambda: self.lifecycle.approve(self.user, "one"),
        ]:
            with self.assertRaises(PermissionError):
                await action()
        await self.lifecycle.propose(self.user, candidate, authorized=True)
        self.assertFalse(await self.memory.retrieve(self.user, BrainRequest("Delivery", "project")))
        await self.lifecycle.approve(self.user, "one", authorized=True)
        reopened = KnowledgeMemory(self.roots, clock=lambda: self.now)
        independent = replace(self.user, session_id="second-independent-session")
        selected = await reopened.retrieve(independent, BrainRequest("Shipping latency", "project"))
        self.assertEqual([n.source for n in selected], ["source-one"])
        self.assertIn("four days", selected[0].text)

    async def test_confirmed_correction_retirement_never_resurrects_old_record(self):
        await self.store(self.candidate())
        corrected = self.candidate("two", "Delivery lead time is six days", supersedes="one")
        await self.store(corrected)
        self.assertEqual(
            [
                n.id
                for n in await self.memory.retrieve(self.user, BrainRequest("Delivery", "project"))
            ],
            ["two"],
        )
        await self.lifecycle.retire(self.user, "two", authorized=True)
        restarted = KnowledgeMemory(self.roots, clock=lambda: self.now)
        self.assertFalse(await restarted.retrieve(self.user, BrainRequest("Delivery", "project")))
        self.assertEqual(len(await restarted.review(self.user, include_inactive=True)), 2)

    async def test_duplicate_conflict_and_inference_precedence(self):
        await self.store(self.candidate())
        duplicate = await self.lifecycle.propose(self.user, self.candidate("copy"), authorized=True)
        self.assertEqual(duplicate.state, "duplicate")
        other = self.candidate("different", "Delivery lead time is eleven days")
        self.assertEqual((await self.lifecycle.assess(self.user, other)).state, "conflict")
        await self.store(other)
        notes = await self.memory.retrieve(self.user, BrainRequest("Delivery", "project"))
        self.assertEqual(notes[0].kind, "conflict")
        with self.assertRaises(ValueError):
            Candidate(Note("bad", "inference", "Unconfirmed guess", "model", "project"))
        with self.assertRaises(ValueError):
            await self.lifecycle.propose(
                self.user, self.candidate("bad", inferred=True, supersedes="one"), authorized=True
            )

    async def test_auto_selection_is_authorized_durable_and_relevance_bounded(self):
        for kind, important, durable, selected in [
            ("preference", 2, True, True),
            ("project", 1, True, False),
            ("instruction", 3, False, False),
            ("fact", 3, True, False),
        ]:
            candidate = Candidate(
                Note(kind, kind, "Synthetic useful detail", "source", "project"),
                importance=important,
                durable=durable,
            )
            assessed = await self.lifecycle.propose(
                self.user, candidate, authorized=True, autonomous=True
            )
            self.assertEqual(assessed.state == "staged", selected)
        with self.assertRaises(PermissionError):
            await self.lifecycle.propose(self.user, self.candidate(), autonomous=True)

    async def test_user_and_project_isolation_including_host_lifecycle_inspection(self):
        await self.store(self.candidate())
        peer = UserContext("b", "peer", "project")
        self.assertFalse(await self.memory.retrieve(peer, BrainRequest("Delivery", "project")))
        self.assertFalse(await self.memory.review(peer))
        other = replace(self.user, project="other")
        self.assertFalse(await self.memory.retrieve(other, BrainRequest("Delivery", "other")))
        with self.assertRaises(PermissionError):
            await self.lifecycle.propose(other, self.candidate("cross"), authorized=True)
        with self.assertRaises(LookupError):
            await self.lifecycle.retire(other, "one", authorized=True)

    async def test_temporal_validity_and_expiry_invalidate_revision(self):
        candidate = replace(self.candidate(), valid_from=20, valid_until=30)
        await self.store(candidate)
        request = BrainRequest("Delivery", "project")
        self.assertFalse(await self.memory.retrieve(self.user, request))
        old = await self.memory.revision(self.user, request)
        self.now = 20
        self.assertTrue(await self.memory.retrieve(self.user, request))
        self.assertNotEqual(old, await self.memory.revision(self.user, request))
        self.now = 30
        self.assertFalse(await self.memory.retrieve(self.user, request))

    async def test_retirement_and_deletion_need_separate_explicit_controls(self):
        await self.store(self.candidate())
        with self.assertRaises(PermissionError):
            await self.lifecycle.retire(self.user, "one")
        with self.assertRaises(PermissionError):
            await self.lifecycle.delete(self.user, "one")
        await self.lifecycle.delete(self.user, "one", authorized=True)
        with self.assertRaises(ValueError):
            await self.lifecycle.propose(self.user, self.candidate(), authorized=True)

    async def test_extraction_does_not_persist_arbitrary_conversation(self):
        with self.assertRaises(ValueError):
            self.lifecycle.extract(self.user, "I chatted about a passing feeling", source="user")
        candidate = self.lifecycle.extract(
            self.user, "Remember: Prefer short project updates", source="user", kind="preference"
        )
        self.assertEqual(candidate.note.text, "Prefer short project updates")
        self.assertFalse(await self.memory.review(self.user))

    async def test_context_priority_is_transparent_and_ablatable_preserving_sensitivity(self):
        notes = (
            Note("noise", "fact", "Gardening detail", "noise", sensitivity=Sensitivity.P0),
            Note("match", "fact", "Thermal project limit", "match", sensitivity=Sensitivity.P2),
            Note("correction", "correction", "Thermal limit revised", "new", supersedes="old"),
        )
        request = BrainRequest("Thermal limit", "project")
        ranked = rank_notes(notes, request)
        self.assertEqual(ranked[0].note.id, "correction")
        self.assertTrue(dict(ranked[0].factors)["correction"])

        class Source:
            async def retrieve(self, *args):
                return notes

        yes = await PrioritizedMemory(Source()).retrieve(self.user, request)
        no = await PrioritizedMemory(Source(), enabled=False).retrieve(self.user, request)
        self.assertEqual(no, notes)
        self.assertNotEqual(yes, no)
        self.assertEqual(max(n.sensitivity for n in yes), Sensitivity.P2)


class SessionTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_sessions_correct_retire_select_and_keep_peer_private(self):
        from benchmarks.phase_f.sessions import retrieve_sessions

        def event(id, text, **extra):
            return {
                "action": "remember",
                "id": id,
                "key": "deadline",
                "text": text,
                "source": id,
                "kind": "project",
                "importance": 2,
                "durable": True,
                "authorized": True,
                **extra,
            }

        sessions = (
            {"uid": "synthetic-a", "project": "p", "events": [event("old", "Launch due day five")]},
            {
                "uid": "synthetic-b",
                "project": "p",
                "events": [event("peer", "Launch due secret day nine")],
            },
            {
                "uid": "synthetic-a",
                "project": "p",
                "events": [
                    event("new", "Launch due day seven", action="correct", supersedes="old")
                ],
            },
            {
                "uid": "synthetic-a",
                "project": "p",
                "events": [
                    event(
                        "temporary",
                        "Temporary low priority",
                        action="auto_select",
                        key="temp",
                        importance=1,
                    )
                ],
            },
        )
        task = SimpleNamespace(
            sessions=sessions,
            documents=(),
            observe=lambda: SimpleNamespace(
                prompt="Which launch day?",
                constraints={"uid": "synthetic-a", "project": "p", "query": "Launch"},
            ),
        )
        notes, metrics = await retrieve_sessions(task)
        self.assertEqual(notes, (("new", "Launch due day seven"),))
        self.assertEqual(metrics["not_selected"], 1)
        self.assertEqual(metrics["persistence_reopens"], 5)
        off, metrics = await retrieve_sessions(task, memory=False)
        self.assertEqual(off, ())
        self.assertEqual(metrics["approved"], 0)
