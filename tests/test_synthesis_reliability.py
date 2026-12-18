"""Replay proposals and candidate text through PRIME's actual note and calculation tools."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from violett.prime.access import TestSessions, provision
from violett.prime.brain import BrainDependencies, PrimeBrain
from violett.prime.builtins import project_gateway
from violett.prime.demo import FixtureNotes
from violett.prime.memory import Note
from violett.prime.metacognition import MetacognitivePolicy
from violett.prime.routing import ModelRouter
from violett.prime.types import BrainRequest, Budget, Finish, Status, ToolCall
from violett.prime.work import SQLiteWorkStore

QUESTION = "Find demand in my notes and calculate the percent change. "
SEARCH = ToolCall("search_notes", {"query": "demand"})


def change(before, after):
    return ToolCall("calculate", {"operation": "percent_change", "left": before, "right": after})


class Replay:
    name = "offline"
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


class SynthesisTests(unittest.IsolatedAsyncioTestCase):
    async def run_turn(
        self, before, after, *turns, instruction="Give percentage and direction.", retries=1
    ):
        sessions = TestSessions(("a", "b"))
        key = sessions.issue("a")
        roots = provision(Path(self.enterContext(TemporaryDirectory())), sessions)
        store = SQLiteWorkStore(roots)
        note = Note("d", "fact", f"Demand. Earlier {before}. Current {after}.", "demand.md")
        model = Replay(turns)
        brain = PrimeBrain(
            BrainDependencies(
                sessions,
                store,
                FixtureNotes({}),
                ModelRouter((model,)),
                project_gateway(("a",), FixtureNotes({"a": note}), store),
                controller=MetacognitivePolicy(),
                budget=Budget(max_retries=retries),
            )
        )
        self.addAsyncCleanup(brain.shutdown)
        response = await brain.handle(key, BrainRequest(QUESTION + instruction))
        return brain.inspect(key, response.task_id), model.inputs

    async def test_missing_or_contradictory_direction_repairs_from_the_same_receipts(self):
        for left, right, draft, corrected in (
            (10, 13, "30%", "30% increase"),
            (40, 32, "-20%", "20% decrease"),
            (7, 7, "0% decrease", "0% no change"),
        ):
            with self.subTest(draft=draft):
                job, prompts = await self.run_turn(
                    left, right, SEARCH, change(left, right), draft, corrected
                )
                self.assertEqual((job.status, job.reply), (Status.SUCCEEDED, corrected))
                self.assertEqual(job.sources, ("demand.md",))
                self.assertEqual((job.cognition.repairs, len(job.results)), (1, 2))
                self.assertEqual(prompts[-1].messages[-2:], prompts[-2].messages[-2:])
                self.assertNotIn("percentage units", prompts[1].system)
                self.assertIn("percentage units", prompts[2].system)
                self.assertIn("unverified_calculation", prompts[-1].system)

    async def test_repeated_omission_is_blocked_after_one_repair(self):
        job, prompts = await self.run_turn(
            6, 7, SEARCH, change(6, 7), "16.67%", "16.67%", instruction="Include the direction."
        )
        self.assertEqual((job.status, job.error), (Status.BLOCKED, "unverified_calculation"))
        self.assertEqual((len(prompts), job.cognition.repairs), (4, 1))

    async def test_percentage_alone_is_valid_when_no_direction_is_requested(self):
        job, prompts = await self.run_turn(
            6, 7, SEARCH, change(6, 7), "16.67%", instruction="Just the percentage."
        )
        self.assertEqual((job.status, job.reply), (Status.SUCCEEDED, "16.67%"))
        self.assertEqual(job.cognition.repairs, 0)
        self.assertNotIn("percentage units", prompts[-1].system)

    async def test_citations_negations_and_conflicting_signs_do_not_verify(self):
        for left, right, text in (
            (10, 13, "30% [Prime/increase.md]"),
            (10, 13, "Increase [Prime/30%.md]"),
            (10, 13, "30% not an increase"),
            (10, 13, "It isn't a 30% increase."),
            (40, 32, "+20% decrease"),
        ):
            with self.subTest(text=text):
                job, _ = await self.run_turn(
                    left, right, SEARCH, change(left, right), text, retries=0
                )
                self.assertEqual(
                    (job.status, job.error), (Status.BLOCKED, "unverified_calculation")
                )

    async def test_direction_cannot_replace_grounding_execution_or_correct_magnitude(self):
        for turns, error in (
            ((SEARCH, "30% increase"), "missing_calculation"),
            ((change(10, 13), "30% increase"), "ungrounded_inputs"),
            ((SEARCH, change(10, 13), "31% increase"), "unverified_calculation"),
            ((SEARCH, change(10, 13), "30% decrease"), "unverified_calculation"),
            ((SEARCH, change(10, 13), "30%"), "unverified_calculation"),
        ):
            with self.subTest(turns=turns):
                job, _ = await self.run_turn(10, 13, *turns, retries=0)
                self.assertEqual((job.status, job.error), (Status.BLOCKED, error))
                self.assertEqual(job.cognition.repairs, 0)
