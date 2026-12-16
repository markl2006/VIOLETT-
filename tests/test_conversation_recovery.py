"""Recover native model proposals and observations without replaying an approved write."""

import asyncio
import json
import multiprocessing
import os
import tempfile
import unittest
from collections.abc import AsyncGenerator
from pathlib import Path

from violett.prime.access import TestSessions, provision
from violett.prime.actions import ActionGateway, Arguments, Grant, Operation, Tool
from violett.prime.brain import BrainDependencies, PrimeBrain
from violett.prime.builtins import project_tools
from violett.prime.memory import VaultMemory
from violett.prime.routing import Inference, ModelRouter
from violett.prime.types import BrainRequest, Budget, Finish, Message, Status, ToolCall, UserContext
from violett.prime.work import Event, Job, SQLiteWorkStore

_CRASH = 73
_REQUEST = BrainRequest("Make a draft from the color note.", project="atlas")
_READ = ToolCall("read_note", {"note_id": "color"})
_DRAFT = ToolCall("draft", {"label": "amber"})


class DraftModel:
    name = "draft-fixture"
    supports_tools = True
    cloud = False
    low_latency = True
    reserve_micros = 0

    def __init__(self) -> None:
        self.inputs: list[Inference] = []

    async def stream(
        self, prompt: Inference, budget: Budget
    ) -> AsyncGenerator[ToolCall | str | Finish, None]:
        self.inputs.append(prompt)
        last = prompt.messages[-1]
        if last.role == "user":
            yield _READ
        elif last.tool_name == "read_note":
            yield ToolCall("draft", {"label": json.loads(last.content)["text"]})
        elif last.tool_name == "draft":
            yield f"I saved the {last.content}."
        yield Finish("stop")


class Host:
    def __init__(self, base: Path, crash: str = "", entered: asyncio.Event | None = None):
        self.sessions = TestSessions(("a", "b"))
        self.token = self.sessions.issue("a")
        roots = provision(base, self.sessions)
        self.marker = roots["a"] / "writes.txt"
        self.model = DraftModel()

        class CrashStore(SQLiteWorkStore):
            def save(self, job: Job, event: Event) -> None:
                super().save(job, event)
                if crash == "verified" and event.name == "verified" and event.fields["step"] == 1:
                    os._exit(_CRASH)  # Child exits after the durable receipt, before continuation.

        async def draft(user: UserContext, args: Arguments, step_id: str) -> str:
            with (roots[user.uid] / "writes.txt").open("a", encoding="utf-8") as file:
                file.write(f"{step_id} {user.project} {args['label']}\n")
            if crash == "dispatched":
                os._exit(_CRASH)  # The effect happened but no receipt reached PRIME.
            if entered is not None:
                entered.set()
                await asyncio.Event().wait()
            return f"{args['label']} draft"

        tool = Tool(
            "draft",
            "Save a draft",
            {"label": str},
            draft,
            lambda args, result: result == f"{args['label']} draft",
            operation=Operation.DRAFT,
            confirmations=frozenset({"saved"}),
            side_effects="Save a test marker",
        )
        store = CrashStore(roots)
        memory = VaultMemory(roots)
        tools = (*project_tools(memory, store), tool)
        gateway = ActionGateway(tools, {"a": [Grant(t.name, t.scopes) for t in tools]})
        self.brain = PrimeBrain(
            BrainDependencies(self.sessions, store, memory, ModelRouter([self.model]), gateway)
        )

    async def propose(self) -> Job:
        response = await self.brain.handle(self.token, _REQUEST)
        return self.brain.inspect(self.token, response.task_id)


def _crash_during_approval(base: Path, point: str) -> None:
    async def run() -> None:
        host = Host(base, crash=point)
        pending = await host.propose()
        await host.brain.resume(host.token, pending.id, approval=pending.approval_id)

    asyncio.run(run())


class ConversationRecoveryTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        vault = self.base / "a/vault/Prime"
        vault.mkdir(parents=True)
        (vault / "color.md").write_text(
            "---\nid: color\ntype: fact\nproject: atlas\nsource: user\n---\namber",
            encoding="utf-8",
        )

    async def restart_after_crash(self, point: str) -> Host:
        child = multiprocessing.get_context("spawn").Process(
            target=_crash_during_approval, args=(self.base, point)
        )
        await asyncio.to_thread(child.start)
        try:
            await asyncio.to_thread(child.join, 10)
            self.assertEqual(child.exitcode, _CRASH)
        finally:
            if child.is_alive():
                child.kill()
                child.join()
            child.close()
        return Host(self.base)

    def assert_continuation(self, host: Host, task_id: str) -> None:
        (prompt,) = host.model.inputs
        self.assertEqual(prompt.pinned, host.model.name)
        job = host.brain.inspect(host.token, task_id)
        self.assertEqual(job.status, Status.SUCCEEDED)
        self.assertEqual(job.metrics.model_rounds, 3)
        self.assertEqual(job.metrics.tool_rounds, 2)
        self.assertEqual(
            prompt.messages[-5:],
            (
                Message("user", _REQUEST.text),
                Message("assistant", calls=(_READ,)),
                Message("tool", job.results[0], tool_name="read_note"),
                Message("assistant", calls=(_DRAFT,)),
                Message("tool", "amber draft", tool_name="draft"),
            ),
        )
        self.assertEqual(host.marker.read_text(), f"{task_id}/1 atlas amber\n")
        user = host.sessions.authenticate(host.token)
        events = host.brain.deps.store.events(user, task_id)
        for name in ("dispatch", "verified"):
            self.assertEqual([e.fields["step"] for e in events if e.name == name], [0, 1])

    async def test_reopened_session_needs_new_consent_for_the_original_proposal(self) -> None:
        first = Host(self.base)
        pending = await first.propose()
        self.assertEqual(pending.status, Status.AWAITING_APPROVAL)
        self.assertEqual(pending.dialogue.steps[1].call, _DRAFT)
        self.assertFalse(first.marker.exists())
        host = Host(self.base)
        with self.assertRaises(LookupError):
            await host.brain.resume(
                host.sessions.issue("b"), pending.id, approval=pending.approval_id
            )
        review = await host.brain.resume(host.token, pending.id, approval=pending.approval_id)
        self.assertEqual(review.status, Status.AWAITING_APPROVAL)
        fresh = host.brain.inspect(host.token, pending.id)
        self.assertNotEqual(fresh.approval_id, pending.approval_id)
        self.assertEqual(fresh.preview, pending.preview)
        self.assertEqual(fresh.dialogue, pending.dialogue)
        self.assertEqual(host.model.inputs, [])
        self.assertFalse(host.marker.exists())
        await host.brain.resume(host.token, pending.id, approval=fresh.approval_id)
        self.assert_continuation(host, pending.id)
        self.assertEqual(host.model.inputs[0].context, first.model.inputs[0].context)

    async def test_verified_write_continues_directly_with_the_model_after_process_death(
        self,
    ) -> None:
        host = await self.restart_after_crash("verified")
        (job,) = host.brain.board(host.token)
        self.assertEqual(job.status, Status.CHECKPOINTED)
        self.assertTrue(job.dialogue.steps[-1].complete)
        self.assertFalse(job.approval_id)
        await host.brain.resume(host.token, job.id)
        self.assert_continuation(host, job.id)

    async def assert_needs_reconciliation(self, host: Host) -> None:
        (job,) = host.brain.board(host.token)
        self.assertEqual(job.status, Status.BLOCKED)
        self.assertTrue(job.uncertain)
        self.assertEqual(job.in_flight, f"{job.id}/1")
        self.assertFalse(job.dialogue.steps[-1].complete)
        self.assertFalse(job.approval_id)
        with self.assertRaises(ValueError):
            await host.brain.resume(host.token, job.id)
        self.assertFalse(host.model.inputs)
        self.assertEqual(host.marker.read_text(), f"{job.id}/1 atlas amber\n")

    async def test_process_death_before_receipt_blocks_replay(self) -> None:
        await self.assert_needs_reconciliation(await self.restart_after_crash("dispatched"))

    async def test_cancel_during_approved_model_action_blocks_until_reconciled(self) -> None:
        entered = asyncio.Event()
        host = Host(self.base, entered=entered)
        pending = await host.propose()
        worker = asyncio.create_task(
            host.brain.resume(host.token, pending.id, approval=pending.approval_id)
        )
        await asyncio.wait_for(entered.wait(), timeout=3)
        response = await host.brain.cancel(host.token, pending.id)
        self.assertEqual(response.status, Status.BLOCKED)
        self.assertEqual(await worker, response)
        await self.assert_needs_reconciliation(Host(self.base))

    async def test_changed_correction_invalidates_the_saved_proposal_before_dispatch(self):
        host = Host(self.base)
        pending = await host.propose()
        (self.base / "a/vault/Prime/update.md").write_text(
            "---\nid: revised\ntype: fact\nproject: atlas\nsource: user\nsupersedes: color\n---\nblue",
            encoding="utf-8",
        )
        response = await host.brain.resume(host.token, pending.id, approval=pending.approval_id)
        self.assertEqual((response.error, response.status), ("context_revised", Status.BLOCKED))
        self.assertFalse(host.marker.exists())
        with self.assertRaises(ValueError):
            await host.brain.resume(host.token, pending.id, approval=pending.approval_id)
