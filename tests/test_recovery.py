"""Crash and cancellation coverage against real per-account SQLite files."""

import asyncio
import multiprocessing
import os
import tempfile
import unittest
from contextlib import aclosing
from pathlib import Path

from violett.prime.access import TestSessions, provision
from violett.prime.actions import ActionGateway, Arguments, Grant, Operation, Tool
from violett.prime.brain import BrainDependencies, PrimeBrain
from violett.prime.memory import VaultMemory
from violett.prime.routing import MockProvider, ModelRouter
from violett.prime.skills import Skill, SkillRegistry
from violett.prime.types import BrainRequest, Intent, Status, ToolCall, UserContext
from violett.prime.work import Event, Job, SQLiteWorkStore

_CRASH_EXIT = 72


def _host(base: Path, interrupt: str = "") -> tuple[PrimeBrain, str]:
    sessions = TestSessions(("a", "b"))
    roots = provision(base, sessions)

    class CheckpointStore(SQLiteWorkStore):
        def save(self, job: Job, event: Event) -> None:
            super().save(job, event)
            if interrupt == "checkpoint" and event.name == "verified":
                os._exit(_CRASH_EXIT)  # Child only, after SQLite committed, before the next step.

    async def draft(user: UserContext, args: Arguments, step_id: str) -> str:
        with (roots[user.uid] / "draft.txt").open("a", encoding="utf-8") as file:
            file.write(step_id + "\n")
        if interrupt == "in_flight" and args["part"] == "second":
            os._exit(_CRASH_EXIT)  # Side effect happened but PRIME never received the result.
        return str(args["part"])

    tool = Tool(
        "draft",
        "Write a test marker",
        {"part": str},
        draft,
        lambda args, result: args["part"] == result,
        operation=Operation.DRAFT,
        side_effects="Append one marker to the test draft.",
    )
    skill = Skill(
        "pair",
        "1.0.0",
        Intent.TASK,
        (
            ToolCall("draft", {"part": "first"}),
            ToolCall("draft", {"part": "second"}),
        ),
    )
    deps = BrainDependencies(
        sessions,
        CheckpointStore(roots),
        VaultMemory(roots),
        ModelRouter([MockProvider()]),
        ActionGateway([tool], {"a": [Grant("draft")]}),
        SkillRegistry({"a": [skill]}),
    )
    return PrimeBrain(deps), sessions.issue("a")


def _interrupted_turn(base: Path, interrupt: str) -> None:
    brain, token = _host(base, interrupt)
    asyncio.run(brain.handle(token, BrainRequest("/skill pair", project="demo")))


class RecoveryTests(unittest.IsolatedAsyncioTestCase):
    async def restart(self, interrupt: str) -> tuple[PrimeBrain, str, Job]:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name)
        process = multiprocessing.get_context("spawn").Process(
            target=_interrupted_turn, args=(self.base, interrupt)
        )
        await asyncio.to_thread(process.start)
        try:
            await asyncio.to_thread(process.join, 10)
            self.assertEqual(process.exitcode, _CRASH_EXIT)
        finally:
            if process.is_alive():
                process.kill()
                process.join()
            process.close()
        brain, token = _host(self.base)
        (job,) = brain.board(token)
        self.assertEqual(job.results, ["first"])
        self.assertEqual(job.plan.skill, "pair@1.0.0")
        self.assertEqual(job.request.project, "demo")
        return brain, token, job

    def markers(self) -> list[str]:
        return (self.base / "a" / "draft.txt").read_text(encoding="utf-8").splitlines()

    async def test_resume_only_the_remaining_step_after_committed_checkpoint(self) -> None:
        brain, token, job = await self.restart("checkpoint")
        self.assertEqual(job.status, Status.CHECKPOINTED)
        self.assertEqual(self.markers(), [f"{job.id}/0"])
        result = await brain.resume(token, job.id)
        self.assertEqual(result.status, Status.SUCCEEDED)
        self.assertEqual(self.markers(), [f"{job.id}/0", f"{job.id}/1"])

        brain, token = _host(self.base)
        self.assertEqual(brain.inspect(token, job.id).response(), result)
        self.assertEqual(brain.learning(token)[0].evidence, ("first", "second"))
        user = brain.deps.sessions.authenticate(token)
        events = brain.deps.store.events(user, job.id)
        self.assertEqual([e.fields["step"] for e in events if e.name == "verified"], [0, 1])
        self.assertIn(result.text, brain.deps.store.history(user, job.request)[0])
        with self.assertRaises(ValueError):
            await brain.resume(token, job.id)

    async def test_unacknowledged_side_effect_is_blocked_across_restarts(self) -> None:
        brain, token, job = await self.restart("in_flight")
        self.assertEqual(job.status, Status.BLOCKED)
        self.assertEqual(job.in_flight, f"{job.id}/1")
        with self.assertRaises(ValueError):
            await brain.resume(token, job.id)
        self.assertEqual((await brain.cancel(token, job.id)).status, Status.CANCELLED)
        brain, token = _host(self.base)
        self.assertEqual(brain.inspect(token, job.id).status, Status.CANCELLED)
        self.assertEqual(self.markers(), [f"{job.id}/0", f"{job.id}/1"])
        user = brain.deps.sessions.authenticate(token)
        events = brain.deps.store.events(user, job.id)
        self.assertEqual([e.name for e in events].count("recovered"), 1)
        self.assertFalse(brain.deps.store.history(user, job.request))


class InterruptionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.sessions = TestSessions(("a", "b"))
        self.token = self.sessions.issue("a")
        self.roots = provision(Path(directory.name), self.sessions)
        self.entered = asyncio.Event()
        self.stopped = asyncio.Event()

        async def wait(user: UserContext, args: Arguments, step_id: str) -> str:
            self.entered.set()
            try:
                await asyncio.Event().wait()
            finally:
                self.stopped.set()
            return "finished"

        tool = Tool("wait", "Pause", {}, wait, lambda args, result: result == "finished")
        self.brain = PrimeBrain(
            BrainDependencies(
                self.sessions,
                SQLiteWorkStore(self.roots),
                VaultMemory(self.roots),
                ModelRouter([MockProvider()]),
                ActionGateway([tool], {"a": [Grant("wait")]}),
            )
        )
        self.request = BrainRequest("/tool wait {}")

    async def test_cancel_active_tool_and_restore_cancelled_state(self) -> None:
        async with aclosing(self.brain.stream(self.token, self.request)) as stream:
            first = await anext(stream)
            await asyncio.wait_for(self.entered.wait(), timeout=2)
            result = await self.brain.cancel(self.token, first.task_id)
            self.assertEqual(result.status, Status.CANCELLED)
            self.assertTrue(self.stopped.is_set())
            self.assertEqual([event.response async for event in stream if event.response], [result])
        user = self.sessions.authenticate(self.token)
        store = SQLiteWorkStore(self.roots)
        self.assertEqual(store.get(user, first.task_id).response(), result)
        names = [event.name for event in store.events(user, first.task_id)]
        self.assertEqual(names.count("cancelled"), 1)
        self.assertNotIn("verified", names)
        self.assertFalse(store.history(user, self.request))

    async def test_revocation_prevents_receiving_buffered_events_and_stops_the_worker(self) -> None:
        async with aclosing(self.brain.stream(self.token, self.request)) as stream:
            first = await anext(stream)
            await asyncio.wait_for(self.entered.wait(), timeout=2)
            self.sessions.revoke(self.token)
            with self.assertRaises(PermissionError):
                await anext(stream)
        self.assertTrue(self.stopped.is_set())
        with self.assertRaises(PermissionError):
            self.brain.inspect(self.token, first.task_id)
        fresh = self.sessions.issue("a")
        self.assertEqual(self.brain.inspect(fresh, first.task_id).status, Status.CANCELLED)
