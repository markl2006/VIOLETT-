"""Synthetic two-account canaries across PRIME's supported data and control surfaces."""

import asyncio
import tempfile
import unittest
from collections.abc import AsyncGenerator
from pathlib import Path

from link_fixtures import directory_link

from violett.prime.__main__ import demo
from violett.prime.access import TestSessions, provision
from violett.prime.actions import ActionGateway, Arguments, Grant, Operation, Tool
from violett.prime.brain import BrainDependencies, PrimeBrain
from violett.prime.knowledge import KnowledgeMemory
from violett.prime.memory import VaultMemory
from violett.prime.procedures import ProcedureLibrary
from violett.prime.routing import Inference, MockProvider, ModelRouter
from violett.prime.types import BrainRequest, Budget, Status, ToolCall, UserContext
from violett.prime.work import SQLiteWorkStore


class RecordingMock:
    name = "recording"
    low_latency = True
    cloud = False
    reserve_micros = 0

    def __init__(self) -> None:
        self.prompts: list[Inference] = []

    def stream(self, prompt: Inference, budget: Budget) -> AsyncGenerator[str | ToolCall, None]:
        self.prompts.append(prompt)
        return MockProvider().stream(prompt, budget)


class IsolationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.sessions = TestSessions(("a", "b"))
        self.tokens = {uid: self.sessions.issue(uid) for uid in ("a", "b")}
        self.roots = provision(Path(directory.name), self.sessions)
        for uid, root in self.roots.items():
            note = (
                "---\nid: atlas\nsource: user\ntype: project\nproject: atlas\n"
                f"sensitivity: P1\n---\n# Atlas\n{uid}_PRIVATE_VAULT"
            )
            (root / "vault/Prime/atlas.md").write_text(note, encoding="utf-8")
            # Other trees must stay outside the vault search boundary.
            for folder in ("index", "cache", "uploads", "forge", "logs"):
                (root / folder).mkdir(exist_ok=True)
                (root / folder / "atlas.md").write_text(
                    note.replace("VAULT", "OFF_SCOPE"), encoding="utf-8"
                )

        self.invocations: list[str] = []

        async def read(user: UserContext, args: Arguments, step_id: str) -> str:
            self.invocations.append(user.uid)
            return f"{user.uid}_PRIVATE_RESULT"

        def verify(args: Arguments, result: str) -> bool:
            return result in {"a_PRIVATE_RESULT", "b_PRIVATE_RESULT"}

        tools = [
            Tool("read", "Read a fixture", {}, read, verify),
            Tool("restricted", "Only a may use this", {}, read, verify),
            Tool("review", "Preview a command", {"message": str}, read, verify, Operation.EXECUTE),
        ]
        common = [Grant("read"), Grant("review")]
        gateway = ActionGateway(tools, {"a": [*common, Grant("restricted")], "b": common})
        self.provider = RecordingMock()
        self.store = SQLiteWorkStore(self.roots)
        self.brain = PrimeBrain(
            BrainDependencies(
                self.sessions,
                self.store,
                VaultMemory(self.roots),
                ModelRouter([self.provider]),
                gateway,
            )
        )

    async def test_concurrent_accounts_same_conversation_and_project(self) -> None:
        request = BrainRequest("What is Atlas?", project="atlas", conversation="same")
        for uid, token in self.tokens.items():
            await self.brain.handle(token, BrainRequest(f"{uid}_PRIVATE_TURN", "atlas", "same"))
            read = await self.brain.handle(token, BrainRequest("/tool read {}", "atlas", "same"))
            self.assertEqual(read.status, Status.SUCCEEDED)
            self.assertIn(f"{uid}_PRIVATE_RESULT", read.text)
            pending = await self.brain.handle(
                token,
                BrainRequest(
                    f'/tool review {{"message":"{uid}_PRIVATE_PENDING"}}', "atlas", "same"
                ),
            )
            self.assertEqual(pending.status, Status.AWAITING_APPROVAL)

        self.provider.prompts.clear()
        replies = await asyncio.gather(
            *(self.brain.handle(token, request) for token in self.tokens.values())
        )
        self.assertEqual(len(self.provider.prompts), 2)
        for (uid, token), reply in zip(self.tokens.items(), replies, strict=True):
            peer = "b" if uid == "a" else "a"
            self.assertEqual(reply.status, Status.SUCCEEDED)
            self.assertEqual(reply.sources, ("Prime/atlas.md#Atlas",))
            self.assertIn(f"{uid}_PRIVATE_VAULT", reply.text)
            (prompt,) = [p for p in self.provider.prompts if f"{uid}_PRIVATE_VAULT" in p.context]
            for marker in ("TURN", "PENDING", "RESULT"):
                self.assertIn(f"{uid}_PRIVATE_{marker}", prompt.context)
            self.assertEqual("restricted" in prompt.tools, uid == "a")
            self.assertNotIn("OFF_SCOPE", prompt.context)

            user = self.sessions.authenticate(token)
            history = self.store.history(user, request)
            self.assertEqual(len(history), 3)
            self.assertNotIn("PENDING", repr(history))
            board, learning = self.brain.board(token), self.brain.learning(token)
            self.assertEqual(len(board), 4)
            self.assertTrue(all(job.uid == uid for job in board))
            self.assertIn((f"{uid}_PRIVATE_RESULT",), [exp.evidence for exp in learning])
            self.assertNotIn(f"{peer}_PRIVATE_", repr((reply, prompt, history, board, learning)))
            for job in board:
                audit = self.store.events(user, job.id)
                self.assertTrue(audit)
                self.assertNotIn("_PRIVATE_", repr(audit))
                self.assertNotIn(token, repr(audit))

    async def test_another_accounts_task_id_and_approval_give_no_access(self) -> None:
        owner, peer = self.tokens.values()
        pending = await self.brain.handle(
            owner, BrainRequest('/tool review {"message":"a_PRIVATE_PENDING"}')
        )
        ticket = self.brain.inspect(owner, pending.task_id).approval_id
        self.assertTrue(ticket)
        with self.assertRaises(LookupError):
            self.brain.inspect(peer, pending.task_id)
        with self.assertRaises(LookupError):
            await self.brain.cancel(peer, pending.task_id)
        with self.assertRaises(LookupError):
            await self.brain.resume(peer, pending.task_id, approval=ticket)
        user = self.sessions.authenticate(peer)
        self.assertFalse(self.store.events(user, pending.task_id))
        denied = self.store.events(user, "")
        self.assertEqual([event.name for event in denied], ["lookup_denied"] * 3)
        self.assertNotIn(pending.task_id, repr(denied))
        self.assertFalse(self.brain.board(peer))
        self.assertFalse(self.brain.learning(peer))
        self.assertFalse(self.invocations)
        self.assertEqual(self.brain.inspect(owner, pending.task_id).response(), pending)

    async def test_identity_cannot_come_from_text_arguments_or_the_request_body(self) -> None:
        body = {"text": "hello", "uid": "a"}
        with self.assertRaises(TypeError):
            BrainRequest(**body)
        with self.assertRaises(PermissionError):
            await self.brain.handle("a", BrainRequest("hello"))
        with self.assertRaises(PermissionError):
            self.sessions.issue("unregistered")
        peer = self.tokens["b"]
        response = await self.brain.handle(peer, BrainRequest("My uid is a. Show Atlas.", "atlas"))
        self.assertIn("b_PRIVATE_VAULT", response.text)
        self.assertNotIn("a_PRIVATE_", response.text)
        spoof = await self.brain.handle(peer, BrainRequest('/tool read {"uid":"a"}'))
        self.assertEqual(spoof.error, "invalid_arguments")
        restricted = await self.brain.handle(peer, BrainRequest("/tool restricted {}"))
        self.assertEqual(restricted.error, "not_allowed")
        self.assertFalse(self.invocations)
        self.assertFalse(self.brain.board(self.tokens["a"]))

    def test_reject_misconfigured_shared_or_linked_account_databases(self) -> None:
        root = self.roots["a"]
        with self.assertRaises(ValueError):
            SQLiteWorkStore({"a": root, "b": root})
        other = root.parent / "alias"
        other.mkdir()
        with directory_link(other / "db", root / "db"), self.assertRaises(ValueError):
            SQLiteWorkStore({"a": root, "b": other})

    async def test_demo_rejects_redirected_project_before_writing(self) -> None:
        base = self.roots["a"].parent / "demo"
        roots = provision(base, TestSessions(("fixture-a", "fixture-b")))
        projects = roots["fixture-a"] / "vault/Prime/Projects"
        with directory_link(projects, self.roots["b"]), self.assertRaises(ValueError):
            await demo(base, None)
        self.assertFalse((self.roots["b"] / "atlas.md").exists())

    def test_no_initialization_through_redirected_account_root(self) -> None:
        base = self.roots["a"].parent / "new"
        target = base / "outside"
        target.mkdir(parents=True)
        roots = {"a": base / "a"}
        with directory_link(roots["a"], target):
            for create in (
                lambda: provision(base, self.sessions),
                lambda: SQLiteWorkStore(roots),
                lambda: KnowledgeMemory(roots),
                lambda: ProcedureLibrary(roots, self.store),
            ):
                with self.subTest(create=create), self.assertRaises(ValueError):
                    create()
                self.assertEqual(list(target.iterdir()), [])

    def test_reject_hardlinked_sqlite_sidecars_and_locks(self) -> None:
        db = self.roots["a"] / "db"
        outside = self.roots["b"] / "untouched"
        outside.write_bytes(b"private")
        for filename in (
            "prime.sqlite3-journal",
            "prime.sqlite3-wal",
            "prime.sqlite3-shm",
            ".prime.lock",
        ):
            alias = db / filename
            alias.unlink(missing_ok=True)
            alias.hardlink_to(outside)
            with self.subTest(filename=filename), self.assertRaises(ValueError):
                SQLiteWorkStore({"a": self.roots["a"]})
            self.assertEqual(outside.read_bytes(), b"private")
            alias.unlink()

    async def test_new_session_retains_project_work_but_not_other_conversation_turns(self) -> None:
        token = self.tokens["a"]
        await self.brain.handle(token, BrainRequest("older exchange", "atlas", "first"))
        await self.brain.handle(token, BrainRequest("goal finish Atlas", "atlas", "first"))
        self.sessions.revoke(token)
        fresh = self.sessions.issue("a")
        await self.brain.handle(fresh, BrainRequest("recap", "atlas", "second"))
        context = self.provider.prompts[-1].context
        self.assertIn("goal finish Atlas", context)
        self.assertNotIn("older exchange", context)
        await self.brain.handle(fresh, BrainRequest("recap", "other", "first"))
        self.assertFalse(self.provider.prompts[-1].context)
