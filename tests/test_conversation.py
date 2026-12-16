"""Host-level contracts with untrusted, deterministic generations and real account stores."""

import asyncio
import tempfile
import unittest
from pathlib import Path

from violett.prime.access import TestSessions, provision
from violett.prime.actions import ActionGateway, Grant, Operation, Tool
from violett.prime.brain import BrainDependencies, PrimeBrain
from violett.prime.builtins import project_gateway
from violett.prime.demo import FixtureNotes, SimulatedAnalyst
from violett.prime.memory import VaultMemory
from violett.prime.routing import ModelRouter, input_size
from violett.prime.types import BrainRequest, Budget, EventKind, Finish, Message, Status, ToolCall
from violett.prime.work import SQLiteWorkStore

ADD = ToolCall("add", {"a": 2, "b": 2})


def percent(left, right):
    return ToolCall("calculate", {"operation": "percent_change", "left": left, "right": right})


class Script:
    name = "local"
    cloud = False
    low_latency = True
    reserve_micros = 0
    supports_tools = True

    def __init__(self, *rounds):
        self.rounds = iter(rounds)
        self.prompts = []
        self.limits = []

    async def stream(self, prompt, budget):
        self.prompts.append(prompt)
        self.limits.append(budget)
        for item in next(self.rounds):
            if isinstance(item, Exception):
                raise item
            yield item


def done(*items):
    return (*items, Finish("stop"))


class ConversationTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.sessions = TestSessions(("a", "b"))
        self.token = self.sessions.issue("a")
        self.roots = provision(Path(tmp.name), self.sessions)
        self.store = SQLiteWorkStore(self.roots)
        self.memory = VaultMemory(self.roots)

    def host(self, *models, budget=None, actions=None):
        return PrimeBrain(
            BrainDependencies(
                self.sessions,
                self.store,
                self.memory,
                ModelRouter(models),
                actions or project_gateway(("a", "b"), self.memory, self.store),
                budget=budget or Budget(),
                personality="Use short sentences.",
            )
        )

    def note(self, uid, body, key="line", correction=""):
        path = self.roots[uid] / f"vault/Prime/{key}.md"
        path.write_text(
            f"---\nid: {key}\ntype: fact\nproject: mill\nsource: user\n{correction}---\n{body}",
            encoding="utf-8",
        )

    async def test_revision_retires_old_echoes_and_keeps_followups_after_restart(self):
        model = Script(done("Orange"), done("Teal"), done("The Teal label."), done("Indigo"))
        self.note("a", "Orange")
        brain = self.host(model)
        await brain.handle(self.token, BrainRequest("Which label?", "mill"))
        self.note("a", "Teal", "latest", "supersedes: line\n")
        await brain.handle(self.token, BrainRequest("Which label now?", "mill"))
        self.store = SQLiteWorkStore(self.roots)
        brain = self.host(model)
        await brain.handle(self.token, BrainRequest("Say that again", "mill"))
        prompt = model.prompts[-1]
        self.assertTrue(prompt.system.startswith("Use short sentences."))
        self.assertNotIn("Orange", repr(prompt))
        self.assertEqual(
            [m for m in prompt.messages if not m.background][1:],
            [
                Message("user", "Which label now?"),
                Message("assistant", "Teal"),
                Message("user", "Say that again"),
            ],
        )
        self.note("a", "Indigo", "latest", "supersedes: line\n")
        await brain.handle(self.token, BrainRequest("One more time", "mill"))
        self.assertNotIn("Teal", repr(model.prompts[-1]))
        self.assertIn("Indigo", model.prompts[-1].context)

    async def test_concurrent_calculations_and_evidence_remain_private_after_restart(self):
        for uid, values in (("a", (80, 100)), ("b", (200, 160))):
            self.note(uid, f"Throughput {uid}_ONLY. Earlier {values[0]}. Current {values[1]}.")
        brain = self.host(SimulatedAnalyst())
        tokens = self.token, self.sessions.issue("b")
        request = BrainRequest("How did our rate change, in percent?", "mill", "same")
        replies = await asyncio.gather(*(brain.handle(t, request) for t in tokens))
        self.store = SQLiteWorkStore(self.roots)
        for i, phrase in enumerate(("25% increase", "20% decrease")):
            reply, token = replies[i], tokens[i]
            self.assertEqual(reply.status, Status.SUCCEEDED)
            self.assertIn(phrase, reply.text)
            other = "b_ONLY" if i == 0 else "a_ONLY"
            model = Script(done("Yes."))
            reopened = self.host(model)
            await reopened.handle(token, BrainRequest("Can you see the source?", "mill", "same"))
            self.assertIn(phrase, repr(model.prompts))
            (record,) = reopened.learning(token)
            self.assertEqual(record.successful_actions, ("search_notes", "read_note", "calculate"))
            self.assertEqual(record.sources, ("Prime/line.md",))
            self.assertNotIn(other, repr((model.prompts, record, reopened.board(token))))
            with self.assertRaises(LookupError):
                reopened.inspect(tokens[1 - i], reply.task_id)

    async def test_batch_is_paired_and_metrics_and_limits_span_generations(self):
        second = ToolCall("add", {"a": 1, "b": 5})
        model = Script(
            ("discard me", ADD, second, Finish("stop", 120, 22, 30)),
            ("Four and 6.", Finish("stop", 150, 8, 50)),
        )
        brain = self.host(model)
        reply = await brain.handle(self.token, BrainRequest("Compare the two sums."))
        self.assertEqual(reply.text, "Four and 6.")
        self.assertEqual(
            model.prompts[1].messages[-3:],
            (
                Message("assistant", calls=(ADD, second)),
                Message("tool", "4", tool_name="add"),
                Message("tool", "6", tool_name="add"),
            ),
        )
        self.assertEqual(model.limits[1].output_tokens, model.limits[0].output_tokens - 22)
        usage = brain.inspect(self.token, reply.task_id).metrics
        self.assertEqual(
            (usage.input_tokens, usage.output_tokens, usage.provider_ns), (270, 30, 80)
        )
        self.assertEqual((usage.model_rounds, usage.tool_rounds, usage.reported_rounds), (2, 1, 2))

    async def test_compaction_evicts_whole_old_turn_before_splitting_a_pair(self):
        model = Script(done(ADD), done("4"), done(ADD), done("4"))
        brain = self.host(model)
        request = BrainRequest("Compare two sums.")
        await brain.handle(self.token, request)
        # Fit the second active round exactly, leaving no space for an old exchange.
        limit = input_size(model.prompts[1])
        model.context = limit + Budget().output_tokens
        result = await self.host(model).handle(self.token, request)
        self.assertEqual(result.status, Status.SUCCEEDED)
        self.assertEqual(model.prompts[-1].messages, model.prompts[1].messages)
        self.assertEqual(model.limits[-1].context_tokens, limit)
        truncated = Script(done(ADD))
        response = await self.host(truncated, budget=Budget(context_tokens=limit - 1)).handle(
            self.token, request
        )
        self.assertEqual((response.error, response.status), ("context_limit", Status.BLOCKED))
        self.assertEqual(len(truncated.prompts), 1)

    async def test_no_dispatch_without_a_clean_finish_or_for_unknown_batch_member(self):
        cases = (
            ((ADD,), "incomplete_response"),
            ((ADD, RuntimeError("private")), "provider_failed"),
            (done(ADD, ToolCall("shell", {})), "not_allowed"),
            (done(ADD, ToolCall("add", {"a": "2", "b": 3})), "invalid_arguments"),
            ((ADD, Finish("length")), "incomplete_response"),
        )
        for generation, code in cases:
            with self.subTest(code=code):
                brain = self.host(Script(generation))
                reply = await brain.handle(self.token, BrainRequest("Work it out."))
                self.assertEqual(reply.error, code)
                self.assertNotIn("private", reply.text)
                user = self.sessions.authenticate(self.token)
                self.assertNotIn(
                    "dispatch", [e.name for e in self.store.events(user, reply.task_id)]
                )

    async def test_mutation_after_yield_does_not_change_proposal(self):
        class Mutable(Script):
            async def stream(self, prompt, budget):
                if prompt.messages[-1].role == "user":
                    args = {"a": 2, "b": 2}
                    yield ToolCall("add", args)
                    args["a"] = 100
                else:
                    yield prompt.messages[-1].content
                yield Finish("stop")

        reply = await self.host(Mutable()).handle(self.token, BrainRequest("Total?"))
        self.assertEqual(reply.text, "4")

    async def test_pinned_continuation_and_cumulative_limits(self):
        for code, budget, cost, generation in (
            ("provider_failed", Budget(), 0, (RuntimeError(),)),
            ("cost_limit", Budget(max_cost_micros=3), 2, done("4")),
            ("output_limit", Budget(output_tokens=40), 0, done("x" * 40)),
            ("round_limit", Budget(max_rounds=1), 0, done(percent(80, 100))),
            ("repeated_call", Budget(), 0, done(ADD)),
        ):
            with self.subTest(code=code):
                model = Script(done(ADD), generation)
                model.reserve_micros = cost
                fallback = Script(done("4"))
                fallback.name = "backup"
                brain = self.host(model, fallback, budget=budget)
                reply = await brain.handle(self.token, BrainRequest("Check the sum."))
                self.assertEqual((reply.status, reply.error), (Status.BLOCKED, code))
                self.assertEqual(fallback.prompts, [])
                self.assertEqual(brain.inspect(self.token, reply.task_id).results, ["4"])

    async def test_refused_text_never_reaches_deltas_or_history(self):
        for generation, code in (
            (done("Safe start", "<thi", "nk>private"), "hidden_content"),
            (done("I sent it."), "unverified_action"),
            (done("The message was sent."), "unverified_action"),
            (done("The gain is 12%. Want a chart?"), "missing_calculation"),
        ):
            with self.subTest(code=code):
                model = Script(generation)
                model.supports_tools = False
                request = BrainRequest("What was the percentage change?")
                events = [e async for e in self.host(model).stream(self.token, request)]
                self.assertEqual(events[-1].response.error, code)
                self.assertFalse(any(e.kind is EventKind.DELTA for e in events))
                self.assertEqual(
                    self.store.history(self.sessions.authenticate(self.token), request), ()
                )

    async def test_draft_cannot_attest_to_delivery(self):
        async def draft(user, arguments, step_id):
            return "Draft created."

        tool = Tool(
            "email.draft",
            "Save draft",
            {},
            draft,
            lambda _, v: v == "Draft created.",
            operation=Operation.DRAFT,
            confirmations=frozenset({"saved"}),
        )
        model = Script(done(ToolCall(tool.name, {})), done("I emailed it."))
        brain = self.host(model, actions=ActionGateway([tool], {"a": [Grant(tool.name)]}))
        reply = await brain.handle(self.token, BrainRequest("Draft an invitation."))
        pending = brain.inspect(self.token, reply.task_id)
        self.assertEqual(pending.status, Status.AWAITING_APPROVAL)
        final = await brain.resume(self.token, reply.task_id, approval=pending.approval_id)
        self.assertEqual((final.status, final.error), (Status.BLOCKED, "unverified_action"))

    async def test_arithmetic_claims_need_the_right_result_direction_and_prior_evidence(self):
        self.note("a", "Throughput earlier 80 and now 100.")
        read = ToolCall("read_note", {"note_id": "line"})
        gateway = project_gateway(("a", "b"), self.memory, self.store)
        self.memory = FixtureNotes({})  # Only a prior tool round can supply the note.
        for request, batch, answer, error in (
            ("Check the sum.", (ADD,), "The sum is 9.", "unverified_calculation"),
            (
                "Percentage change from 80 to 100.",
                (percent(100, 80),),
                "A 20% decrease.",
                "ungrounded_inputs",
            ),
            (
                "Find the percentage change.",
                (read, percent(80, 100)),
                "Up 25%.",
                "ungrounded_inputs",
            ),
            (
                "Percentage change from 80 to 100.",
                (percent(80, 100),),
                "Down 25%.",
                "unverified_calculation",
            ),
            ("Percentage change from 3 to 4.", (percent(3, 4),), "Up about 33.33%.", None),
        ):
            with self.subTest(answer=answer):
                model = Script(done(*batch), done(answer))
                reply = await self.host(model, actions=gateway).handle(
                    self.token, BrainRequest(request, "mill")
                )
                self.assertEqual(reply.error, error)
                self.assertEqual(reply.status, Status.BLOCKED if error else Status.SUCCEEDED)

    async def test_percent_followup_can_use_prior_user_values_but_not_assistant_guesses(self):
        model = Script(
            done("Perhaps 80 and 100?"),
            done(percent(80, 100)),
            done("Up 25%."),
            done("Understood."),
            done(percent(80, 100)),
            done("Up 25%."),
        )
        brain = self.host(model)
        question = BrainRequest("What is the percentage change?")
        await brain.handle(self.token, BrainRequest("Guess two values."))
        self.assertEqual((await brain.handle(self.token, question)).error, "ungrounded_inputs")
        await brain.handle(self.token, BrainRequest("The original was 80 and the latest is 100."))
        self.assertEqual((await brain.handle(self.token, question)).text, "Up 25%.")

    async def test_shutdown_closes_stream_and_discards_pending_calls(self):
        waiting, closed = asyncio.Event(), asyncio.Event()

        class Waiting(Script):
            async def stream(self, prompt, budget):
                try:
                    yield ADD
                    waiting.set()
                    await asyncio.Event().wait()
                finally:
                    closed.set()

        brain = self.host(Waiting())
        request = BrainRequest("Check that.")
        task = asyncio.create_task(brain.handle(self.token, request))
        await asyncio.wait_for(waiting.wait(), timeout=2)
        await brain.shutdown()
        self.assertTrue(closed.is_set())
        reply = await task
        self.assertEqual(reply.status, Status.CANCELLED)
        self.assertFalse(brain.inspect(self.token, reply.task_id).results)
        with self.assertRaises(RuntimeError):
            await brain.handle(self.token, request)

    async def test_session_revoked_before_final_frame_prevents_dispatch(self):
        sessions, token = self.sessions, self.token

        class Revoking(Script):
            async def stream(self, prompt, budget):
                yield ADD
                sessions.revoke(token)
                yield Finish("stop")

        brain = self.host(Revoking())
        with self.assertRaises(PermissionError):
            await brain.handle(token, BrainRequest("What does it add up to?"))
        fresh = self.sessions.issue("a")
        (job,) = brain.board(fresh)
        self.assertFalse(job.results)
        self.assertFalse(job.dialogue.steps)
        self.assertNotEqual(job.status, Status.SUCCEEDED)

    async def test_previous_verified_note_is_evidence_for_followup_calculation(self):
        self.note("a", "Earlier 80 and now 100.")
        model = Script(
            done(ToolCall("read_note", {"note_id": "line"})),
            done("I found both rates."),
            done(percent(80, 100)),
            done("Up 25%."),
        )
        gateway = project_gateway(("a", "b"), self.memory, self.store)
        self.memory = FixtureNotes({})
        brain = self.host(model, actions=gateway)
        await brain.handle(self.token, BrainRequest("Check both rates.", "mill"))
        response = await brain.handle(
            self.token, BrainRequest("And the percentage change?", "mill")
        )
        self.assertEqual(response.text, "Up 25%.")
        self.assertEqual(response.sources, ("Prime/line.md",))
