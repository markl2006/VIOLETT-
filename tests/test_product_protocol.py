"""Direct products require the requested multiplication receipt in every PRIME arm."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from violett.prime.access import TestSessions, provision
from violett.prime.actions import ActionGateway
from violett.prime.brain import BrainDependencies, PrimeBrain
from violett.prime.builtins import project_gateway
from violett.prime.cognition import CognitiveController
from violett.prime.demo import FixtureNotes
from violett.prime.metacognition import MetacognitivePolicy
from violett.prime.routing import ModelRouter
from violett.prime.types import BrainRequest, Finish, Status, ToolCall
from violett.prime.work import SQLiteWorkStore

QUESTION = "What is the product of 23 and 7? Reply with only the integer."
ADD = ToolCall("add", {"a": 23, "b": 7})


def calculate(a, b, operation="multiply"):
    return ToolCall("calculate", {"operation": operation, "left": a, "right": b})


class Script:
    name = "product-test"
    cloud = False
    low_latency = True
    reserve_micros = 0
    supports_tools = True

    def __init__(self, turns):
        self.turns = iter(turns)
        self.inputs = []

    async def stream(self, prompt, budget):
        self.inputs.append(prompt)
        yield next(self.turns)
        yield Finish("stop")


class ProductTests(unittest.IsolatedAsyncioTestCase):
    async def replay(self, *turns, text=QUESTION, controller=None, grants=True, mode="auto"):
        sessions = TestSessions(("a", "b"))
        token = sessions.issue("a")
        store = SQLiteWorkStore(provision(Path(self.enterContext(TemporaryDirectory())), sessions))
        memory = FixtureNotes({})
        actions = project_gateway(("a",), memory, store) if grants else ActionGateway([], {})
        model = Script(turns)
        brain = PrimeBrain(
            BrainDependencies(
                sessions, store, memory, ModelRouter([model]), actions, controller=controller
            )
        )
        self.addAsyncCleanup(brain.shutdown)
        response = await brain.handle(token, BrainRequest(text, mode=mode))
        return brain.inspect(token, response.task_id), model.inputs

    async def test_legacy_correct_number_or_unrelated_receipt_is_insufficient(self):
        for script in (
            ("161",),
            (calculate(1, 161), "161"),
            (calculate(154, 7, "add"), "161"),
        ):
            with self.subTest(script=script):
                job, _ = await self.replay(*script)
                status = Status.BLOCKED if len(script) > 1 else Status.FAILED
                self.assertEqual((job.status, job.error), (status, "missing_calculation"))

    async def test_add_is_not_offered_and_a_forced_proposal_never_executes(self):
        for controller in (None, MetacognitivePolicy(), CognitiveController(adaptive=False)):
            with self.subTest(controller=controller):
                job, prompts = await self.replay(ADD, controller=controller)
                prompt = prompts[0]
                self.assertNotIn("add", prompt.tools)
                self.assertNotIn("add", [d["function"]["name"] for d in prompt.definitions])
                self.assertIn("calculate", prompt.tools)
                self.assertIn("operation multiply", prompt.system)
                self.assertNotIn("161", prompt.system)
                self.assertEqual((job.status, job.error), (Status.FAILED, "not_allowed"))
                self.assertEqual(job.results, [])

    async def test_deep_retry_must_obtain_the_missing_receipt_before_success(self):
        job, prompts = await self.replay(
            "161",
            calculate(23, 7),
            "161",
            controller=CognitiveController(adaptive=False),
            mode="deep",
        )
        self.assertEqual((job.status, job.reply), (Status.SUCCEEDED, "161"))
        self.assertEqual((job.cognition.repairs, len(job.results)), (1, 1))
        self.assertIn("operation multiply", prompts[1].system)
        self.assertIn("verified product", prompts[2].system)
        self.assertNotIn("operation multiply", prompts[2].system)

    async def test_legacy_verified_product_works_for_other_signed_inputs(self):
        job, _ = await self.replay(calculate(-9, 12), "-108", text="Multiply -9 by 12.")
        self.assertEqual((job.status, job.reply), (Status.SUCCEEDED, "-108"))

    async def test_no_calculator_grant_cannot_be_invented(self):
        for text, expected in (("161", Status.FAILED), ("UNKNOWN", Status.SUCCEEDED)):
            job, prompts = await self.replay(text, grants=False)
            self.assertEqual(job.status, expected)
            self.assertEqual(prompts[0].tools, ())
            self.assertNotIn("operation multiply", prompts[0].system)

    async def test_disabled_tools_allow_legacy_clarification_but_never_a_numeric_claim(self):
        request = "Multiply 17 by 3. Do not use tools."
        for answer, expected in (
            ("May I use a calculator?", Status.SUCCEEDED),
            ("51", Status.FAILED),
        ):
            with self.subTest(answer=answer):
                job, prompts = await self.replay(answer, text=request)
                self.assertEqual(job.status, expected)
                self.assertEqual(prompts[0].tools, ())
                self.assertEqual(prompts[0].definitions, ())
        job, _ = await self.replay("UNKNOWN", text=request, controller=MetacognitivePolicy())
        self.assertEqual(job.error, "missing_calculation")

    async def test_ambiguous_requests_and_addition_keep_the_existing_menu(self):
        for text in (
            "Multiply 23 by 7 and add the tax.",
            "Multiply 23 by 7, then check my task list.",
            "Explain how to multiply 23 by 7.",
            "What is the product of 3 and 4 and 5?",
            "What is the sum of 23 and 7?",
        ):
            with self.subTest(text=text):
                _, prompts = await self.replay("Can you clarify?", text=text)
                self.assertIn("add", prompts[0].tools)
                self.assertNotIn("operation multiply", prompts[0].system)
