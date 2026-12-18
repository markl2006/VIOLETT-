"""Revision and disclosure checks at the live Markdown boundary."""

import os
import sys
import tempfile
import unittest
from collections.abc import AsyncGenerator
from dataclasses import replace
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from violett.prime import memory
from violett.prime.access import TestSessions, provision
from violett.prime.actions import ActionGateway
from violett.prime.brain import BrainDependencies, PrimeBrain
from violett.prime.knowledge import KnowledgeMemory
from violett.prime.memory import Memory, Note, VaultMemory
from violett.prime.routing import Inference, MockProvider, ModelRouter
from violett.prime.types import BrainRequest, Budget, EventKind, ToolCall, UserContext
from violett.prime.work import SQLiteWorkStore


class FreshnessTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.sessions = TestSessions(("a", "b"))
        self.token = self.sessions.issue("a")
        self.user = self.sessions.authenticate(self.token)
        self.roots = provision(Path(directory.name), self.sessions)
        self.vault = VaultMemory(self.roots)
        self.request = BrainRequest("Which locker?", "alpha")
        self.path = self.roots["a"] / "vault/Prime/Projects/private.md"
        self.path.parent.mkdir()
        self.path.write_text(
            "---\nid: key\ntype: fact\nsource: user\nproject: alpha\n---\nLocker North"
        )

    def brain(self, adapter: Memory, model: MockProvider) -> PrimeBrain:
        return PrimeBrain(
            BrainDependencies(
                self.sessions,
                SQLiteWorkStore(self.roots),
                adapter,
                ModelRouter([model]),
                ActionGateway([], {}),
            )
        )

    async def test_turn_reads_once_for_context_and_reopens_without_reparsing(self) -> None:
        brain = self.brain(self.vault, MockProvider())
        with (
            patch.object(memory, "_parse", wraps=memory._parse) as parse,
            patch.object(memory, "_vault_files", wraps=memory._vault_files) as read,
            patch.object(self.vault, "revision", wraps=self.vault.revision) as revision,
        ):
            reply = await brain.handle(self.token, self.request)
            self.assertIn("Locker North", reply.text)
            self.assertGreaterEqual(revision.await_count, 2)
            self.assertEqual(read.call_count, 1 + revision.await_count)
            self.assertEqual(parse.call_count, 1)

    async def test_revision_preserves_legacy_order_and_switches_scope(self) -> None:
        (self.path.parent.parent / "a.md").write_bytes(
            b"---\r\nid: old\r\ntype: fact\r\n---\r\nUnrelated"
        )
        first = Note("old", "fact", "Unrelated", "Prime/a.md", inferred=True)
        second = Note("key", "fact", "Locker North", "Prime/Projects/private.md", "alpha")
        expected = sha256((repr(first) + repr(second)).encode()).hexdigest()
        version, notes = await self.vault.snapshot(self.user, self.request)
        self.assertEqual((version, notes), (expected, (second,)))
        other = replace(self.request, project="beta")
        self.assertEqual(
            await self.vault.revision(self.user, other), sha256(repr(first).encode()).hexdigest()
        )
        self.assertEqual(await self.vault.revision(self.user, self.request), expected)

    async def test_combined_revision_observes_approval_expiry_and_vault_deletion(self) -> None:
        now = 5.0
        layered = KnowledgeMemory(self.roots, vault=self.vault, clock=lambda: now)
        plain = await self.vault.revision(self.user, self.request)
        with (
            patch.object(layered, "_connect", wraps=layered._connect) as connect,
            patch.object(memory, "_vault_files", wraps=memory._vault_files) as read,
        ):
            version, _ = await layered.snapshot(self.user, self.request)
            self.assertEqual((connect.call_count, read.call_count), (1, 1))
        self.assertNotEqual(version, plain)
        self.assertEqual(await self.vault.revision(self.user, self.request), plain)
        self.assertEqual(await layered.revision(self.user, self.request), version)
        note = Note("b", "fact", "Waiting", "user", "alpha")
        await layered.propose(self.user, note, valid_until=10.0)
        await layered.approve(self.user, note.id)
        active = await layered.revision(self.user, self.request)
        self.assertNotEqual(active, version)
        now = 10.0
        expired = await layered.revision(self.user, self.request)
        self.assertNotEqual(expired, active)
        self.path.unlink()
        self.assertNotEqual(await layered.revision(self.user, self.request), expired)
        self.assertFalse(await layered.retrieve(self.user, self.request))

    async def test_rechecked_read_permissions_and_link_count(self) -> None:
        before = await self.vault.revision(self.user, self.request)
        reader = "violett.prime.windows_vault._read_file" if sys.platform == "win32" else "os.read"
        with patch(reader, side_effect=PermissionError), self.assertRaises(PermissionError):
            await self.vault.revision(self.user, self.request)
        (self.roots["b"] / "other.md").hardlink_to(self.path)
        self.assertNotEqual(await self.vault.revision(self.user, self.request), before)
        self.assertFalse(await self.vault.retrieve(self.user, self.request))

    async def test_same_size_edit_during_generation_suppresses_stale_reply(self) -> None:
        path = self.path

        class Editor(MockProvider):
            async def stream(
                self, prompt: Inference, budget: Budget
            ) -> AsyncGenerator[str | ToolCall, None]:
                async for part in super().stream(prompt, budget):
                    yield part
                stamp = path.stat()
                path.write_text(path.read_text().replace("North", "South"))
                os.utime(path, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))

        brain = self.brain(self.vault, Editor())
        events = [event async for event in brain.stream(self.token, self.request)]
        self.assertFalse(any(event.kind is EventKind.DELTA for event in events))
        final = events[-1].response
        assert final
        self.assertEqual(final.error, "context_revised")
        self.assertNotIn("North", final.text)

    async def test_adapter_retrieval_restrictions_are_not_bypassed_by_inheritance(self) -> None:
        class Restricted(VaultMemory):
            async def retrieve(self, user: UserContext, request: BrainRequest) -> tuple[Note, ...]:
                raise PermissionError

        brain = self.brain(Restricted(self.roots), MockProvider())
        reply = await brain.handle(self.token, self.request)
        self.assertEqual(reply.error, "not_allowed")
        self.assertNotIn("North", reply.text)
