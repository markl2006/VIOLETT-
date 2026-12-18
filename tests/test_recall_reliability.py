"""Follow reviewed records into PRIME's real prompt and receipt with an offline reader."""

import json
import unittest
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory

import httpx
from test_diagnostics import Comparison

from benchmarks.cognitive_cases import ProbeModel
from benchmarks.qualification_tasks import TASKS, _grade, prepare
from violett.prime.access import TestSessions, provision
from violett.prime.actions import ActionGateway
from violett.prime.brain import BrainDependencies, PrimeBrain
from violett.prime.builtins import project_gateway
from violett.prime.knowledge import KnowledgeMemory
from violett.prime.memory import Note
from violett.prime.routing import ModelRouter
from violett.prime.types import BrainRequest, Budget, EventKind, Mode, Status
from violett.prime.work import SQLiteWorkStore


class RecallReliability(unittest.IsolatedAsyncioTestCase):
    async def test_original_recall_requires_current_source_and_constrained_answer(self):
        task = next(t for t in TASKS if t.name == "recall")
        request = BrainRequest(task.prompt, task.project, task.name)
        budget = Budget(context_tokens=6144, output_tokens=2048, seconds=180)
        for arm in ("memory", "full"):
            with self.subTest(arm=arm), TemporaryDirectory() as root:
                async with prepare(Path(root), arm, budget) as host:
                    reader = ProbeModel()
                    brain = PrimeBrain(replace(host.deps, router=ModelRouter((reader,))))
                    try:
                        reply = await brain.handle(host.key, request)
                        job = brain.inspect(host.key, reply.task_id)
                    finally:
                        await brain.shutdown()
                    self.assertEqual(reply.status, Status.SUCCEEDED, reply.error)
                    (prompt,) = reader.prompts
                    self.assertEqual((prompt.tools, prompt.definitions), ((), ()))
                    self.assertEqual(prompt.messages[-1].content, task.prompt)
                    self.assertFalse(prompt.messages[-1].background)
                    self.assertEqual(prompt.messages[0].role, "system")
                    self.assertEqual(prompt.messages[0].content, prompt.system)
                    self.assertIn("confirmed", prompt.system)
                    self.assertIn("supersedes", prompt.system)
                    self.assertNotIn("Pier eight", prompt.system)
                    self.assertNotIn("Prime/current.md", prompt.system)
                    record = prompt.messages[-2]
                    self.assertEqual((record.role, record.background), ("user", True))
                    self.assertEqual(
                        json.loads(record.content.split("\n", 1)[1]),
                        {
                            "kind": "fact",
                            "status": "confirmed",
                            "text": "Pier eight.",
                            "source": "Prime/current.md",
                            "supersedes": "earlier",
                        },
                    )
                    self.assertNotIn("Pier three", repr(prompt))
                    self.assertIn("Respect exact formats", prompt.system)
                    if arm == "full":
                        self.assertIn("Check the supplied evidence", prompt.system)
                        self.assertNotIn("Find relevant sourced evidence", prompt.system)
                    self.assertEqual(reply.sources, ("Prime/current.md",))
                    self.assertTrue(_grade(arm, task, reply, job)["recall"])
                    for invalid in (
                        replace(reply, sources=()),
                        replace(reply, text="Pier three"),
                        replace(reply, text="UNKNOWN"),
                        replace(reply, text="Pier eight (Prime/current.md)"),
                    ):
                        self.assertFalse(_grade(arm, task, invalid, job)["recall"])

    def setUp(self):
        self.sessions = TestSessions(("a", "b"))
        self.token = self.sessions.issue("a")
        self.user = self.sessions.authenticate(self.token)
        self.roots = provision(Path(self.enterContext(TemporaryDirectory())), self.sessions)
        self.memory = KnowledgeMemory(self.roots)
        self.request = BrainRequest("Which fabric is in our records?", "studio", mode=Mode.DEEP)
        self.record = Note("fabric", "decision", "Fabric is linen.", "choices.md", "studio")

    def host(self, model):
        brain = PrimeBrain(
            BrainDependencies(
                self.sessions,
                SQLiteWorkStore(self.roots),
                KnowledgeMemory(self.roots),
                ModelRouter((model,)),
                ActionGateway([], {}),
            )
        )
        self.addAsyncCleanup(brain.shutdown)
        return brain

    async def test_controllerless_no_tools_rejects_an_unadvertised_but_granted_lookup(self):
        class IgnoresRestriction(Comparison):
            def handle(self, request):
                response = super().handle(request)
                if request.url.path != "/api/chat":
                    return response
                data = response.json()
                call = {"name": "search_notes", "arguments": {"query": "fabric"}}
                data["message"] = {"role": "assistant", "tool_calls": [{"function": call}]}
                return httpx.Response(200, json=data)

        model = IgnoresRestriction()
        store = SQLiteWorkStore(self.roots)
        gateway = project_gateway(("a",), self.memory, store)
        self.assertIn("search_notes", gateway.describe(self.user))
        brain = PrimeBrain(
            BrainDependencies(
                self.sessions,
                store,
                self.memory,
                ModelRouter((model.provider,)),
                gateway,
                controller=None,
            )
        )
        self.addAsyncCleanup(brain.shutdown)
        request = BrainRequest("Tell me about the decision. Do not use tools.", "studio")
        reply = await brain.handle(self.token, request)
        self.assertEqual(reply.error, "not_allowed")
        (chat,) = model.chats
        self.assertEqual(chat["tools"], [])
        self.assertEqual(chat["messages"][-1], {"role": "user", "content": request.text})
        self.assertNotIn(self.token, repr(chat))
        self.assertNotIn(self.user.session_id, repr(chat))
        job = brain.inspect(self.token, reply.task_id)
        self.assertFalse(job.dialogue.steps)
        self.assertFalse(job.results)

    async def test_only_confirmed_visible_records_change_the_source_instruction(self):
        model = ProbeModel()
        await self.memory.propose(self.user, self.record, key="fabric")
        guess = replace(self.record, id="guess", text="Fabric is silk.", inferred=True)
        await self.memory.propose(self.user, guess, key="fabric")
        await self.memory.approve(self.user, guess.id)
        before = await self.host(model).handle(self.token, self.request)
        self.assertEqual(before.text, "Unknown.")
        self.assertNotIn("linen", repr(model.prompts[-1]))
        self.assertEqual(json.loads(model.prompts[-1].context)["status"], "inferred")
        self.assertNotIn("Check the supplied evidence", model.prompts[-1].system)

        await self.memory.approve(self.user, self.record.id)
        after = await self.host(model).handle(self.token, self.request)
        self.assertEqual((after.text, after.sources), ("Fabric is linen.", ("choices.md",)))
        self.assertNotIn("silk", repr(model.prompts[-1]))
        self.assertIn("Check the supplied evidence", model.prompts[-1].system)

    async def test_no_tools_instruction_does_not_turn_a_guess_into_a_confirmed_record(self):
        await self.memory.propose(self.user, self.record)
        guess = replace(
            self.record, id="guess", text="Fabric is silk.", source="guess.md", inferred=True
        )
        await self.memory.propose(self.user, guess)
        await self.memory.approve(self.user, guess.id)
        request = replace(self.request, text="Which fabric is in our records? Do not use tools.")
        model = ProbeModel()
        brain = self.host(model)
        reply = await brain.handle(self.token, request)
        self.assertEqual((reply.text, reply.sources), ("Unknown.", ("guess.md",)))
        (prompt,) = model.prompts
        self.assertEqual(json.loads(prompt.context)["status"], "inferred")
        self.assertNotIn("linen", repr(prompt))
        self.assertNotIn("silk", prompt.system)
        self.assertNotIn("Check the supplied evidence", prompt.system)
        job = brain.inspect(self.token, reply.task_id)
        self.assertNotIn("sources", job.cognition.completed)

    async def test_retraction_during_generation_suppresses_stale_text(self):
        await self.memory.propose(self.user, self.record)
        await self.memory.approve(self.user, self.record.id)
        memory, user = self.memory, self.user

        class Retract(ProbeModel):
            async def stream(self, prompt, budget):
                async for part in super().stream(prompt, budget):
                    yield part
                await memory.delete(user, "fabric")

        model = Retract()
        events = [e async for e in self.host(model).stream(self.token, self.request)]
        self.assertIn("linen", model.prompts[0].context)
        self.assertFalse(any(e.kind == EventKind.DELTA for e in events))
        self.assertEqual(events[-1].response.error, "context_revised")
        self.assertNotIn("linen", events[-1].response.text)
