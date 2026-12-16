"""Owner scope, live-worker exclusion and stale checkpoint regressions."""

import asyncio
import unittest
from contextlib import aclosing
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from violett.prime.access import TestSessions, provision
from violett.prime.actions import ActionGateway, Arguments, Grant, Tool
from violett.prime.brain import BrainDependencies, PrimeBrain
from violett.prime.memory import VaultMemory
from violett.prime.planning import Plan, Route
from violett.prime.routing import MockProvider, ModelRouter
from violett.prime.types import BrainRequest, Budget, Intent, Status, UserContext
from violett.prime.work import Event, Job, SQLiteWorkStore


class BoundSessions(TestSessions):
    project = ""

    def authenticate(self, credential: str) -> UserContext:
        return replace(super().authenticate(credential), project=self.project)


class RuntimeBoundaries(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.tmp = Path(self.enterContext(TemporaryDirectory()))
        self.sessions = BoundSessions(("one", "two"))
        self.roots = provision(self.tmp, self.sessions)
        self.key = self.sessions.issue("one")
        self.user = self.sessions.authenticate(self.key)
        self.store = SQLiteWorkStore(self.roots)
        self.started = asyncio.Event()
        self.finish = asyncio.Event()
        self.calls = []

        async def wait(user: UserContext, args: Arguments, step_id: str) -> str:
            self.calls.append(user.project)
            self.started.set()
            try:
                await self.finish.wait()
            except asyncio.CancelledError:
                # A poorly behaved adapter may suppress cancellation.
                return "ignored"
            return "ok"

        tools = [Tool("wait", "test", {}, wait, lambda *_: True)]
        self.brain = PrimeBrain(
            BrainDependencies(
                self.sessions,
                self.store,
                VaultMemory(self.roots),
                ModelRouter([MockProvider()]),
                ActionGateway(tools, {"one": [Grant("wait")]}),
            )
        )

    async def test_project_scope_is_an_upper_bound(self) -> None:
        old = await self.brain.handle(self.key, BrainRequest("hello", project="blue"))
        self.sessions.project = "green"
        with self.assertRaises(PermissionError):
            await self.brain.handle(self.key, BrainRequest("hello", project="blue"))
        with self.assertRaises(LookupError):
            self.brain.inspect(self.key, old.task_id)
        with self.assertRaises(LookupError):
            await self.brain.cancel(self.key, old.task_id)
        self.assertEqual(self.brain.board(self.key), [])
        self.assertEqual(self.brain.self_model(self.key).successful_turns, 0)
        self.assertFalse(self.store.events(self.sessions.authenticate(self.key), old.task_id))

    async def test_second_host_cannot_recover_live_job(self) -> None:
        stream = self.brain.stream(self.key, BrainRequest("/tool wait {}"))
        async with aclosing(stream):
            first = await anext(stream)
            await asyncio.wait_for(self.started.wait(), 2)
            with self.assertRaises(BlockingIOError):
                SQLiteWorkStore(self.roots)
            self.assertIs(self.brain.inspect(self.key, first.task_id).status, Status.RUNNING)
            self.finish.set()
            self.assertEqual(
                [e.response.status async for e in stream if e.response], [Status.SUCCEEDED]
            )
        self.assertEqual(
            SQLiteWorkStore(self.roots).get(self.user, first.task_id).status, Status.SUCCEEDED
        )

    async def test_suppressed_cancel_does_not_turn_into_success(self) -> None:
        async with aclosing(self.brain.stream(self.key, BrainRequest("/tool wait {}"))) as stream:
            first = await anext(stream)
            await asyncio.wait_for(self.started.wait(), 2)
            result = await self.brain.cancel(self.key, first.task_id)
            self.assertEqual(result.status, Status.CANCELLED)
            self.assertNotIn("ignored", result.text)

    def test_late_writer_cannot_resurrect_cancelled_task(self) -> None:
        job = Job(
            "one",
            BrainRequest("task"),
            Plan(Intent.TASK, Route.ANSWER, "ok"),
            Budget(),
            status=Status.CHECKPOINTED,
        )
        self.store.save(job, Event(job.id, "paused", {}))
        stale = self.store.get(self.user, job.id)
        job.status = Status.CANCELLED
        self.store.save(job, Event(job.id, "cancelled", {}))
        with self.assertRaises(ValueError):
            self.store.save(stale, Event(job.id, "running", {}))
        self.assertEqual(self.store.get(self.user, job.id).status, Status.CANCELLED)
        self.assertEqual(
            [e.name for e in self.store.events(self.user, job.id)], ["paused", "cancelled"]
        )

    def test_rebinding_owner_is_rejected(self) -> None:
        with self.assertRaises((PermissionError, ValueError)):
            SQLiteWorkStore({"two": self.roots["one"]})
