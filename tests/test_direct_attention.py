"""Exercise board selection independently of the model's willingness to call tools."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import AsyncMock, patch

from violett.prime.access import TestSessions, provision
from violett.prime.brain import BrainDependencies, PrimeBrain
from violett.prime.builtins import project_gateway
from violett.prime.cognition import CognitiveController
from violett.prime.demo import FixtureNotes
from violett.prime.metacognition import MetacognitivePolicy
from violett.prime.routing import ModelRouter
from violett.prime.types import BrainRequest, Finish, Mode, Status, ToolCall
from violett.prime.work import SQLiteWorkStore

DIRECT = (
    "I'm running late for a job interview. How can I steady myself?",
    "Any others?",
    "Make it one short sentence.",
)
BOARD = ("What's still waiting on me?", "Any others?", "List the task IDs.")
CONTROLLERS = (
    (MetacognitivePolicy(), Mode.AUTO),
    (CognitiveController(adaptive=False), Mode.DEEP),
)


class EagerProvider:
    """Prefer the board whenever advertised, even for a self-contained request."""

    name = "eager"
    supports_tools = True
    cloud = False
    low_latency = True
    reserve_micros = 0

    def __init__(self):
        self.prompts = []
        self.ignore_menu = False

    async def stream(self, prompt, budget):
        self.prompts.append(prompt)
        if prompt.requested:
            yield prompt.requested
        elif prompt.messages[-1].role == "user" and (
            self.ignore_menu or "project_state" in prompt.tools
        ):
            yield ToolCall("project_state", {})
        else:
            yield "Start with a slow breath."
        yield Finish("stop")


class DirectAttentionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.sessions = TestSessions(("a", "b"))
        self.key = self.sessions.issue("a")
        self.store = SQLiteWorkStore(
            provision(Path(self.enterContext(TemporaryDirectory())), self.sessions)
        )
        self.model = EagerProvider()
        self.memory = FixtureNotes({})

    def host(self, controller):
        return PrimeBrain(
            BrainDependencies(
                self.sessions,
                self.store,
                self.memory,
                ModelRouter((self.model,)),
                project_gateway(("a",), self.memory, self.store),
                controller=controller,
            )
        )

    async def ask(self, brain, text, *, thread="chat", mode=Mode.AUTO, project=""):
        self.model.prompts.clear()
        reply = await brain.handle(self.key, BrainRequest(text, project, thread, mode))
        self.assertEqual(reply.status, Status.SUCCEEDED, reply.error)
        first = self.model.prompts[0]
        self.assertEqual(first.tools, tuple(d["function"]["name"] for d in first.definitions))
        return brain.inspect(self.key, reply.task_id)

    async def test_direct_turns_keep_complete_history_and_omit_pending_work(self):
        for controller, mode in CONTROLLERS:
            brain = self.host(controller)
            with patch.object(self.store, "pending", wraps=self.store.pending) as pending:
                for text in DIRECT:
                    with self.subTest(mode=mode, text=text):
                        job = await self.ask(brain, text, mode=mode, thread=mode)
                        self.assertEqual(job.metrics.tool_rounds, 0)
                        self.assertEqual(job.metrics.model_rounds, 1)
                        self.assertIn("search_notes", self.model.prompts[0].tools)
                        self.assertIn("calculate", self.model.prompts[0].tools)
            pending.assert_not_called()
            self.assertIn(DIRECT[0], self.model.prompts[0].context)
            self.assertIn("Start with a slow breath.", self.model.prompts[0].context)

    async def test_mentioning_a_project_or_task_alone_is_not_a_status_request(self):
        brain = self.host(MetacognitivePolicy())
        for text in (
            "I'm nervous about presenting a project. How can I calm down?",
            "Can you explain task switching in a sentence?",
        ):
            job = await self.ask(brain, text)
            self.assertEqual(job.metrics.tool_rounds, 0)
        listing = await self.ask(brain, "Show me my projects.")
        self.assertEqual(listing.metrics.tool_rounds, 1)

    async def test_status_and_ambiguous_follow_up_keep_board_in_scope(self):
        for controller, mode in CONTROLLERS:
            brain = self.host(controller)
            with patch.object(self.store, "pending", wraps=self.store.pending) as pending:
                for text in BOARD:
                    with self.subTest(mode=mode, text=text):
                        job = await self.ask(brain, text, thread=mode, mode=mode)
                        self.assertEqual(
                            [s.call.name for s in job.dialogue.steps], ["project_state"]
                        )
                        self.assertTrue(job.dialogue.steps[0].result)
            self.assertEqual(pending.call_count, len(BOARD))

    async def test_board_follow_up_requires_current_history_and_keeps_the_saved_choice(self):
        brain = self.host(MetacognitivePolicy())
        revision = AsyncMock(return_value="first")
        with patch.object(self.memory, "revision", revision, create=True):
            await self.ask(brain, BOARD[0])
            follow_up = await self.ask(brain, BOARD[1])
            # A loaded snapshot needs no new history to justify its existing selection.
            self.assertTrue(follow_up.cognition.include_board(follow_up, ()))
            revision.return_value = "corrected"
            fresh = await self.ask(brain, BOARD[1])
            self.assertEqual(fresh.metrics.tool_rounds, 0)
            self.assertNotIn(BOARD[0], self.model.prompts[0].context)
            newer = await self.ask(brain, BOARD[2])
            self.assertFalse(fresh.cognition.include_board(fresh, (newer,)))

    async def test_omitted_tool_cannot_be_dispatched_or_added_by_a_model(self):
        brain = self.host(MetacognitivePolicy())
        self.model.ignore_menu = True
        reply = await brain.handle(self.key, BrainRequest("Explain a metaphor."))
        self.assertEqual(reply.error, "not_allowed")
        self.assertFalse(brain.inspect(self.key, reply.task_id).results)

    async def test_explicit_and_legacy_routes_keep_existing_grants(self):
        brain = self.host(MetacognitivePolicy())
        job = await self.ask(brain, "/tool project_state {}", project="work")
        self.assertEqual(len(job.results), 1)
        scoped = await self.ask(brain, "Recap.", project="work")
        self.assertEqual(scoped.metrics.tool_rounds, 1)
        legacy = await self.ask(self.host(None), "Explain a metaphor.")
        self.assertEqual(legacy.metrics.tool_rounds, 1)
        denied = await brain.handle(
            self.sessions.issue("b"), BrainRequest("/tool project_state {}")
        )
        self.assertEqual(denied.error, "not_allowed")
