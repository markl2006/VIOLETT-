"""Live Markdown revisions, project boundaries and graph isolation."""

import os
import tempfile
import unittest
from collections.abc import AsyncGenerator
from dataclasses import replace
from pathlib import Path

from violett.prime.access import TestSessions, provision
from violett.prime.actions import ActionGateway, Arguments, Grant, Operation, Tool
from violett.prime.associations import Relation, Support
from violett.prime.brain import BrainDependencies, PrimeBrain
from violett.prime.knowledge import KnowledgeMemory
from violett.prime.memory import Note, VaultMemory
from violett.prime.routing import Inference, MockProvider, ModelRouter
from violett.prime.types import BrainRequest, Budget, Status, ToolCall, UserContext
from violett.prime.work import SQLiteWorkStore


class RecordingModel(MockProvider):
    def __init__(self) -> None:
        self.inputs: list[Inference] = []

    async def stream(
        self, prompt: Inference, budget: Budget
    ) -> AsyncGenerator[str | ToolCall, None]:
        self.inputs.append(prompt)
        async for part in super().stream(prompt, budget):
            yield part


class VaultScopeTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.sessions = TestSessions(("a", "b"))
        self.token = self.sessions.issue("a")
        self.user = self.sessions.authenticate(self.token)
        self.roots = provision(Path(temp.name), self.sessions)
        self.vault = VaultMemory(self.roots)
        self.combined = KnowledgeMemory(self.roots, vault=self.vault)
        self.request = BrainRequest("Which locker?", project="alpha")

    def write(
        self, key: str, text: str, project: str = "alpha", *, uid: str = "a", prior: str = ""
    ) -> Path:
        path = self.roots[uid] / "vault" / "Prime" / f"{key}.md"
        path.write_text(
            f"---\nid: {key}\ntype: fact\nsource: user\nproject: {project}\n"
            f"supersedes: {prior}\n---\n{text}",
            encoding="utf-8",
        )
        return path

    async def test_other_projects_and_global_notes_cannot_retire_each_other(self) -> None:
        self.write("first", "Locker A")
        self.write("foreign", "Locker B", "beta", prior="first")
        self.write("shared", "Shared locker", "")
        self.write("wrong", "Another locker", "alpha", prior="shared")
        for memory in (self.vault, self.combined):
            notes = await memory.retrieve(self.user, self.request)
            self.assertEqual({n.id for n in notes}, {"first", "shared", "wrong"})
            self.assertFalse(any(n.supersedes for n in notes))
            scoped = replace(self.user, project="alpha")
            for query in (replace(self.request, project="beta"), replace(self.request, project="")):
                with self.assertRaises(PermissionError):
                    await memory.retrieve(scoped, query)
                with self.assertRaises(PermissionError):
                    await memory.revision(scoped, query)
        self.write("next", "Locker C", prior="first")
        self.write("final", "Locker D", prior="next")
        for memory in (self.vault, self.combined):
            notes = await memory.retrieve(self.user, self.request)
            self.assertEqual({n.id for n in notes}, {"final", "shared", "wrong"})
            self.assertEqual([n.supersedes for n in notes if n.supersedes], ["next"])

    async def test_revision_tracks_visible_content_even_when_query_and_mtime_do_not_change(
        self,
    ) -> None:
        path = self.write("locker", "Locker North")
        request = replace(self.request, text="unrelated")
        before = await self.vault.revision(self.user, request)
        self.write("other", "Locker X", "beta")
        self.write("locker", "Locker Z", uid="b")
        self.assertEqual(before, await self.vault.revision(self.user, request))
        stamp = path.stat()
        self.write("locker", "Locker South")
        os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
        edited = await self.vault.revision(self.user, request)
        self.assertNotEqual(before, edited)
        path.unlink()
        self.assertNotEqual(edited, await self.vault.revision(self.user, request))
        with self.assertRaises(PermissionError):
            await self.vault.revision(UserContext("missing", "x"), request)

    async def test_edited_or_deleted_text_is_not_replayed_in_later_conversation(self) -> None:
        path = self.write("locker", "Locker North")
        model = RecordingModel()
        deps = BrainDependencies(
            self.sessions,
            SQLiteWorkStore(self.roots),
            self.vault,
            ModelRouter([model]),
            ActionGateway([], {}),
        )
        first = await PrimeBrain(deps).handle(self.token, self.request)
        self.assertIn("North", first.text)
        self.write("locker", "Locker South")
        reopened = PrimeBrain(
            replace(deps, store=SQLiteWorkStore(self.roots), memory=VaultMemory(self.roots))
        )
        second = await reopened.handle(self.token, self.request)
        self.assertIn("South", second.text)
        self.assertNotIn("North", repr(model.inputs[-1]))
        path.unlink()
        third = await reopened.handle(self.token, self.request)
        self.assertEqual(third.status, Status.SUCCEEDED)
        self.assertNotIn("South", repr(model.inputs[-1]))
        self.assertNotIn("North", repr(model.inputs[-1]))

    async def test_in_place_edit_cancels_stale_proposal_before_dispatch(self) -> None:
        self.write("locker", "Locker North")
        calls = []

        async def draft(user: UserContext, args: Arguments, step: str) -> str:
            calls.append(step)
            return "done"

        gateway = ActionGateway(
            [
                Tool(
                    "draft",
                    "Prepare draft",
                    {},
                    draft,
                    lambda args, result: result == "done",
                    operation=Operation.EXECUTE,
                )
            ],
            {"a": [Grant("draft")]},
        )
        brain = PrimeBrain(
            BrainDependencies(
                self.sessions,
                SQLiteWorkStore(self.roots),
                self.vault,
                ModelRouter([MockProvider()]),
                gateway,
            )
        )
        request = replace(self.request, text="/tool draft {}")
        first = await brain.handle(self.token, request)
        self.assertEqual(first.status, Status.AWAITING_APPROVAL)
        pending = brain.inspect(self.token, first.task_id)
        self.write("locker", "Locker South")
        resumed = await brain.resume(self.token, pending.id, approval=pending.approval_id)
        self.assertEqual(resumed.error, "context_revised")
        self.assertFalse(calls)

    async def test_vault_lookup_cannot_expand_hidden_database_edges(self) -> None:
        self.write("locker", "Locker North")
        for key, text in (("locker", "Locker South"), ("detail", "PRIVATE_BETA")):
            await self.combined.propose(self.user, Note(key, "fact", text, "receipt", "beta"))
            await self.combined.approve(self.user, key)
        await self.combined.link(
            self.user,
            "locker",
            "detail",
            Relation.RELATED,
            source="review",
            support=Support.VERIFIED,
        )
        alpha = await self.combined.retrieve(self.user, self.request)
        self.assertEqual([n.text for n in alpha], ["Locker North"])
        beta = await self.combined.retrieve(self.user, replace(self.request, project="beta"))
        self.assertEqual([n.text for n in beta], ["Locker South", "PRIVATE_BETA"])
