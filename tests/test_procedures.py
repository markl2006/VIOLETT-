"""Exercise the real executive and receipt store with a controlled arithmetic provider."""

import asyncio
import json
import re
import tempfile
import unittest
from collections.abc import AsyncGenerator
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock

from violett.prime.access import TestSessions, provision
from violett.prime.brain import BrainDependencies, PrimeBrain
from violett.prime.builtins import project_gateway
from violett.prime.memory import Note
from violett.prime.procedures import Procedure, ProcedureLibrary, Trial, _verified
from violett.prime.routing import Inference, ModelRouter
from violett.prime.types import (
    BrainRequest,
    BrainResponse,
    Budget,
    Finish,
    Status,
    ToolCall,
    UserContext,
)
from violett.prime.work import SQLiteWorkStore, WorkStore


class Arithmetic:
    """The fixture needs a method cue on unfamiliar tasks. Only real tools produce answers."""

    name = "arithmetic-test"
    cloud = False
    low_latency = True
    reserve_micros = 0
    supports_tools = True

    def __init__(self, behavior: str):
        self.behavior = behavior

    async def stream(
        self, prompt: Inference, budget: Budget
    ) -> AsyncGenerator[str | ToolCall | Finish, None]:
        last = prompt.messages[-1]
        if self.behavior == "invalid":
            yield ToolCall("unregistered", {})
        elif self.behavior == "unverified":
            a, b = map(int, re.findall(r"\d+", prompt.text))
            yield str(a * b)
        elif self.behavior == "notes" and last.role != "tool":
            yield ToolCall("read_note", {"note_id": "counts"})
        elif self.behavior == "notes" and last.tool_name == "read_note":
            yield ToolCall("calculate", {"operation": "multiply", "left": 22, "right": 4})
        elif last.role == "tool":
            yield str(json.loads(last.content)["result"])
        elif self.behavior == "capable" or (
            self.behavior == "needs_hint" and "method for multiply" in prompt.context
        ):
            a, b = map(int, re.findall(r"\d+", prompt.text))
            yield ToolCall("calculate", {"operation": "multiply", "left": a, "right": b})
        else:
            yield "I need more information."
        yield Finish("stop")


class TrialMemory:
    def __init__(self, hint: Note | None):
        self.hint = hint

    async def retrieve(self, user: UserContext, request: BrainRequest) -> tuple[Note, ...]:
        return (self.hint,) if self.hint else ()


def request(n: int) -> BrainRequest:
    return BrainRequest(
        f"Multiply {n} by 7 for a shipment.", project="packing", conversation=str(n)
    )


CASES = (Trial(request(8), "56"), Trial(request(9), "63"))


class ProcedureTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.sessions = TestSessions(("a", "b"))
        self.token = self.sessions.issue("a")
        self.a = self.sessions.authenticate(self.token)
        self.b = self.sessions.authenticate(self.sessions.issue("b"))
        self.roots = provision(self.base / "owner", self.sessions)
        self.store = SQLiteWorkStore(self.roots)
        self.now = 1000.0
        self.library = ProcedureLibrary(self.roots, self.store, clock=lambda: self.now)
        self.arms = 0

    def host(self, store: WorkStore, behavior: str, hint: Note | None = None) -> PrimeBrain:
        memory = TrialMemory(hint)
        return PrimeBrain(
            BrainDependencies(
                self.sessions,
                store,
                memory,
                ModelRouter([Arithmetic(behavior)]),
                project_gateway(("a", "b"), memory, store),
                procedures=self.library if store is self.store else None,
            )
        )

    async def examples(self) -> tuple[str, ...]:
        host = self.host(self.store, "capable")
        keys = [(await host.handle(self.token, request(n))).task_id for n in (101, 202, 303)]
        failed = await self.host(self.store, "invalid").handle(self.token, request(404))
        return (*keys, failed.task_id)

    async def run_trial(
        self, case: BrainRequest, hint: Note | None, behavior: str = "needs_hint"
    ) -> tuple[BrainResponse, WorkStore]:
        self.arms += 1
        store = SQLiteWorkStore(provision(self.base / f"trial-{self.arms}", self.sessions))
        return await self.host(store, behavior, hint).handle(self.token, case), store

    async def activate(self, lifetime: float = 300) -> Procedure:
        item = await self.library.propose(self.a, await self.examples())
        await self.library.evaluate(self.a, item.source, CASES, self.run_trial)
        return await self.library.approve(self.a, item.source, ttl_seconds=lifetime)

    async def test_receipts_to_held_out_improvement_to_approved_assistance(self) -> None:
        keys = await self.examples()
        item = await self.library.propose(self.a, keys)
        self.assertEqual(item.tools, ("calculate",))
        self.assertEqual(item.examples, keys[:3])
        self.assertEqual(item.failed_tasks, keys[3:])
        self.assertEqual(
            await self.library.failed_approaches(self.a, item.source),
            {keys[-1]: ("not_allowed",)},
        )
        self.assertNotIn("101", item.hint().text)
        self.assertNotIn("shipment", item.hint().text)
        with self.assertRaises(PermissionError):
            await self.library.approve(self.a, item.source)
        report = await self.library.evaluate(self.a, item.source, CASES, self.run_trial)
        self.assertEqual((report.baseline, report.assisted, report.total), (0, 2, 2))
        self.assertTrue(report.passed)
        self.assertIsNone(await self.library.suggest(self.a, request(10), item.tools))
        await self.library.approve(self.a, item.source)
        self.library = ProcedureLibrary(self.roots, self.store, clock=lambda: self.now)
        answer = await self.host(self.store, "needs_hint").handle(self.token, request(10))
        self.assertEqual(answer.text, "70")
        self.assertIn(item.source, answer.sources)
        saved = await self.library.inspect(self.a, item.source)
        self.assertEqual(saved.report, report)
        self.assertEqual((saved.uses, saved.failures), (1, 0))
        self.assertEqual(await self.library.revision(self.a, request(10)), item.source)

    async def test_owner_project_operation_and_grants_all_required(self) -> None:
        item = await self.activate()
        for owner, query, tools in (
            (self.b, request(11), item.tools),
            (self.a, replace(request(11), project="other"), item.tools),
            (self.a, BrainRequest("Divide 40 by 2", project="packing"), item.tools),
            (self.a, BrainRequest("Review the product launch.", project="packing"), item.tools),
            (self.a, request(11), ("add",)),
        ):
            self.assertIsNone(await self.library.suggest(owner, query, tools))
        with self.assertRaises(LookupError):
            await self.library.inspect(self.b, item.source)
        with self.assertRaises(LookupError):
            await self.library.rollback(self.b, item.source)
        with self.assertRaises(LookupError):
            await self.library.propose(self.b, item.examples)
        with self.assertRaises(ValueError):
            ProcedureLibrary({"a": self.roots["a"], "b": self.roots["a"]}, self.store)

    async def test_rejects_repeats_overlap_and_unverified_solutions(self) -> None:
        keys = await self.examples()
        with self.assertRaises(ValueError):
            await self.library.propose(self.a, (keys[0], keys[0], keys[1]))
        item = await self.library.propose(self.a, keys)
        for cases in ((CASES[0], CASES[0]), (CASES[0], Trial(request(101), "707"))):
            with self.assertRaises(ValueError):
                await self.library.evaluate(self.a, item.source, cases, self.run_trial)
        self.assertEqual(self.arms, 0)
        fake = AsyncMock(return_value=(BrainResponse("forged", Status.SUCCEEDED, "56"), self.store))
        with self.assertRaises(LookupError):
            await self.library.evaluate(self.a, item.source, CASES, fake)
        with self.assertRaises(PermissionError):
            await self.library.approve(self.a, item.source)

    async def test_rephrased_or_commuted_operands_are_the_same_task(self) -> None:
        keys = await self.examples()
        repeat = BrainRequest("What is the product of 7 and 101?", project="packing")
        answer = await self.host(self.store, "capable").handle(self.token, repeat)
        self.assertEqual(answer.status, Status.SUCCEEDED)
        with self.assertRaises(ValueError):
            await self.library.propose(self.a, (*keys, answer.task_id))
        item = await self.library.propose(self.a, keys)
        with self.assertRaises(ValueError):
            await self.library.evaluate(
                self.a, item.source, (*CASES, Trial(repeat, "707")), self.run_trial
            )
        self.assertEqual(self.arms, 0)

    async def test_verified_calculation_must_use_the_requested_operands(self) -> None:
        host = self.host(self.store, "capable")
        answer = await host.handle(self.token, BrainRequest("Multiply 1 by 1."))
        job = host.inspect(self.token, answer.task_id)
        self.assertEqual(_verified(self.store, self.a, job), ("calculate",))
        for text in ("Multiply 22 by 4.", "Multiply 1 by 4.", "Multiply -1 by 1."):
            with self.assertRaisesRegex(ValueError, "Operands"):
                _verified(self.store, self.a, replace(job, request=BrainRequest(text)))

    async def test_only_prior_confirmed_note_receipts_supply_operands(self) -> None:
        for inferred in (False, True):
            note = Note("counts", "fact", "22 cases with 4 units.", "counts.md", inferred=inferred)
            host = self.host(self.store, "notes", note)
            answer = await host.handle(self.token, BrainRequest("Multiply the values in my notes."))
            job = host.inspect(self.token, answer.task_id)
            if not inferred:
                self.assertEqual(_verified(self.store, self.a, job), ("read_note", "calculate"))
                job.dialogue.steps[0].round = job.dialogue.steps[1].round
            with self.assertRaisesRegex(ValueError, "Operands"):
                _verified(self.store, self.a, job)

    async def test_trial_cannot_reopen_and_share_the_examples_database(self) -> None:
        item = await self.library.propose(self.a, await self.examples())

        async def overlap(case: BrainRequest, hint: Note | None) -> tuple[BrainResponse, WorkStore]:
            shared = SQLiteWorkStore(self.roots)
            return await self.host(shared, "needs_hint", hint).handle(self.token, case), shared

        with self.assertRaisesRegex(ValueError, "replayed"):
            await self.library.evaluate(self.a, item.source, CASES, overlap)

    async def test_tie_and_regression_block_owner_activation(self) -> None:
        keys = await self.examples()
        for regression in (False, True):
            item = await self.library.propose(self.a, keys)

            async def compare(
                case: BrainRequest, hint: Note | None, regression: bool = regression
            ) -> tuple[BrainResponse, WorkStore]:
                fail = regression and hint is not None and case == CASES[1].request
                return await self.run_trial(case, hint, "abstain" if fail else "capable")

            report = await self.library.evaluate(self.a, item.source, CASES, compare)
            self.assertFalse(report.passed)
            self.assertEqual(report.assisted, 1 if regression else 2)
            with self.assertRaises(PermissionError):
                await self.library.approve(self.a, item.source)
            with self.assertRaises(ValueError):
                await self.library.evaluate(self.a, item.source, CASES, self.run_trial)

    async def test_exact_assisted_answer_without_a_receipt_does_not_count(self) -> None:
        item = await self.library.propose(self.a, await self.examples())

        async def compare(case: BrainRequest, hint: Note | None) -> tuple[BrainResponse, WorkStore]:
            return await self.run_trial(case, hint, "unverified" if hint else "abstain")

        report = await self.library.evaluate(self.a, item.source, CASES, compare)
        self.assertEqual((report.baseline, report.assisted), (0, 0))
        self.assertEqual((await self.library.inspect(self.a, item.source)).status, "rejected")

    async def test_expiry_and_rollback_preserve_original_deadline(self) -> None:
        first = await self.activate(10)
        self.now += 2
        second = await self.activate()
        self.assertEqual((first.version, second.version), (1, 2))
        previous = await self.library.rollback(self.a, second.source)
        self.assertIsNotNone(previous)
        assert previous is not None
        self.assertEqual((previous.source, previous.expires), (first.source, first.expires))
        self.assertEqual(await self.library.revision(self.a, request(10)), first.source)
        self.now += 8
        self.assertIsNone(await self.library.suggest(self.a, request(10), first.tools))
        self.assertEqual((await self.library.inspect(self.a, first.source)).status, "expired")
        self.assertFalse(await self.library.revision(self.a, request(10)))

    async def test_delayed_approval_cannot_supersede_newer_approved_version(self) -> None:
        old = await self.library.propose(self.a, await self.examples())
        await self.library.evaluate(self.a, old.source, CASES, self.run_trial)
        current = await self.activate()
        with self.assertRaises(PermissionError):
            await self.library.approve(self.a, old.source)
        self.assertEqual(await self.library.revision(self.a, request(10)), current.source)

    async def test_failure_observation_is_idempotent_and_suspends_without_promotion(self) -> None:
        await self.activate()
        active = await self.activate()
        host = self.host(self.store, "invalid")
        for n in range(10, 13):
            result = await host.handle(self.token, request(n))
            self.assertEqual(result.status, Status.FAILED)
            job = host.inspect(self.token, result.task_id)
            await self.library.observe(self.a, job, active.source)
            with self.assertRaises(PermissionError):
                await self.library.observe(self.b, job, active.source)
        record = await self.library.inspect(self.a, active.source)
        self.assertEqual((record.uses, record.failures, record.status), (3, 3, "suspended"))
        self.assertFalse(await self.library.revision(self.a, request(18)))

    async def test_cancelled_trial_cannot_validate_a_version(self) -> None:
        item = await self.library.propose(self.a, await self.examples())
        with self.assertRaises(asyncio.CancelledError):
            await self.library.evaluate(
                self.a, item.source, CASES, AsyncMock(side_effect=asyncio.CancelledError)
            )
        self.assertEqual((await self.library.inspect(self.a, item.source)).status, "proposed")

    async def test_late_failures_prevent_rollback_to_retired_method(self) -> None:
        previous = await self.activate()
        active = await self.activate()
        for key in previous.examples:
            late = replace(
                self.store.get(self.a, key), status=Status.FAILED, sources=(previous.source,)
            )
            await self.library.observe(self.a, late, previous.source)
        self.assertEqual((await self.library.inspect(self.a, previous.source)).status, "suspended")
        self.assertIsNone(await self.library.rollback(self.a, active.source))
        self.assertFalse(await self.library.revision(self.a, request(12)))
