"""Distinguish verified transport, usable evidence and an answer that needs a tool."""

import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

from violett.prime.access import TestSessions, provision
from violett.prime.actions import ActionGateway
from violett.prime.brain import BrainDependencies, PrimeBrain
from violett.prime.builtins import project_gateway
from violett.prime.cognition import CognitiveController
from violett.prime.demo import FixtureNotes
from violett.prime.memory import Note
from violett.prime.metacognition import MetacognitivePolicy
from violett.prime.routing import ModelRouter
from violett.prime.types import BrainRequest, Budget, Finish, Mode, Status, ToolCall
from violett.prime.work import SQLiteWorkStore


class Script:
    name = "offline"
    low_latency = True
    cloud = False
    reserve_micros = 0
    supports_tools = True

    def __init__(self, *steps):
        self.steps = iter(steps)

    async def stream(self, prompt, budget):
        yield next(self.steps)
        yield Finish("stop")


class VerifiedProgress(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        sessions = TestSessions(("visiting", "local"))
        self.token = sessions.issue("local")
        roots = provision(Path(self.enterContext(TemporaryDirectory())), sessions)
        self.store = SQLiteWorkStore(roots)
        self.deps = BrainDependencies(
            sessions, self.store, FixtureNotes({}), ModelRouter([]), ActionGateway([], {})
        )

    async def test_verified_search_can_be_empty_or_tentative(self):
        for controller in (CognitiveController(), MetacognitivePolicy()):
            for kind in ("empty", "tentative", "confirmed"):
                with self.subTest(policy=controller.policy_id, kind=kind):
                    note = Note(
                        "shop",
                        "fact",
                        "Workshop gate is open.",
                        "log",
                        inferred=kind == "tentative",
                    )
                    memory = FixtureNotes({} if kind == "empty" else {"local": note})
                    model = Script(
                        ToolCall("search_notes", {"query": "gate"}), "Please confirm the gate."
                    )
                    host = PrimeBrain(
                        replace(
                            self.deps,
                            router=ModelRouter([model]),
                            controller=controller,
                            actions=project_gateway(("local",), memory, self.store),
                        )
                    )
                    response = await host.handle(
                        self.token, BrainRequest("Find the gate in my notes.", conversation=kind)
                    )
                    job = host.inspect(self.token, response.task_id)
                    self.assertEqual(job.status, Status.SUCCEEDED)
                    self.assertEqual(len(job.results), 1)
                    self.assertEqual("sources" in job.cognition.completed, kind == "confirmed")
                    if isinstance(controller, MetacognitivePolicy):
                        self.assertEqual(
                            "source_observed" in job.cognition.decisions, kind == "confirmed"
                        )

    async def test_confirmed_background_survives_progress_but_is_cleared_on_completion(self):
        for inferred in (False, True):
            note = Note("shop", "fact", "Workshop gate is open.", "log", inferred=inferred)
            host = PrimeBrain(
                replace(
                    self.deps,
                    memory=FixtureNotes({"local": note}),
                    router=ModelRouter([Script("Please confirm the gate.")]),
                )
            )
            response = await host.handle(self.token, BrainRequest("Check my notes."))
            job = host.inspect(self.token, response.task_id)
            self.assertEqual(job.status, Status.SUCCEEDED)
            self.assertEqual("sources" in job.cognition.completed, not inferred)
            self.assertEqual(job.dialogue.background, [])

    async def test_no_retry_can_create_an_ungranted_receipt(self):
        model = Script("42", "42")
        host = PrimeBrain(replace(self.deps, router=ModelRouter([model])))
        response = await host.handle(self.token, BrainRequest("Multiply 6 by 7", mode=Mode.DEEP))
        job = host.inspect(self.token, response.task_id)
        self.assertEqual(response.error, "missing_calculation")
        self.assertEqual((job.metrics.model_rounds, job.cognition.repairs), (1, 0))
        self.assertEqual(job.results, [])

    async def test_no_retry_after_exhausting_steps_for_a_required_product(self):
        model = Script(ToolCall("search_notes", {"query": "cost"}), "42", "42")
        host = PrimeBrain(
            replace(
                self.deps,
                router=ModelRouter([model]),
                budget=Budget(max_steps=1),
                actions=project_gateway(("local",), self.deps.memory, self.store),
            )
        )
        response = await host.handle(self.token, BrainRequest("Multiply 6 by 7", mode=Mode.DEEP))
        job = host.inspect(self.token, response.task_id)
        self.assertEqual(response.error, "missing_calculation")
        self.assertEqual((job.metrics.model_rounds, job.cognition.repairs), (2, 0))
        self.assertEqual(job.status, Status.BLOCKED)
