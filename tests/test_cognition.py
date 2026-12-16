"""Profile selection, verified repair and foreground priority on actual host turns."""

import asyncio
import json
import tempfile
import unittest
from dataclasses import asdict, replace
from pathlib import Path

import httpx

from violett.prime.access import TestSessions, provision
from violett.prime.brain import BrainDependencies, PrimeBrain
from violett.prime.builtins import project_gateway
from violett.prime.demo import FixtureNotes
from violett.prime.memory import Note
from violett.prime.ollama import OllamaProvider
from violett.prime.routing import ModelRouter
from violett.prime.types import BrainRequest, Budget, EventKind, Finish, Mode, Status, ToolCall
from violett.prime.work import Job, SQLiteWorkStore


def multiply(a, b):
    return ToolCall("calculate", {"operation": "multiply", "left": a, "right": b})


class Model:
    name = "local"
    low_latency = True
    cloud = False
    supports_tools = True
    reserve_micros = 0

    def __init__(self, *script):
        self.script = iter(script)
        self.inputs = []

    async def stream(self, prompt, budget):
        self.inputs.append((prompt, budget))
        for chunk in next(self.script):
            yield chunk
        yield Finish("stop")


class CognitiveTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.sessions = TestSessions(("a", "b"))
        self.token = self.sessions.issue("a")
        self.user = self.sessions.authenticate(self.token)
        self.roots = provision(Path(tmp.name), self.sessions)
        self.store = SQLiteWorkStore(self.roots)
        memory = FixtureNotes({})
        self.deps = BrainDependencies(
            self.sessions,
            self.store,
            memory,
            ModelRouter([]),
            project_gateway(("a",), memory, self.store),
        )

    def host(self, model, **kwargs):
        return PrimeBrain(replace(self.deps, router=ModelRouter([model]), **kwargs))

    async def test_automatic_profiles_and_explicit_override_are_host_owned(self):
        model = Model(*[("Hi.",)] * 4)
        brain = self.host(model)
        for req, mode in (
            (BrainRequest("Hello!"), Mode.INSTANT),
            (BrainRequest("How should I prepare?"), Mode.THOUGHTFUL),
            (BrainRequest("What if I change deadlines?"), Mode.DEEP),
            (BrainRequest("Thanks.", mode="deep"), Mode.DEEP),
        ):
            reply = await brain.handle(self.token, req)
            state = brain.inspect(self.token, reply.task_id).cognition
            self.assertEqual(state.mode, mode)
            prompt, limit = model.inputs[-1]
            self.assertEqual(prompt.think, mode is Mode.DEEP)
            self.assertEqual(bool(prompt.definitions), mode is not Mode.INSTANT)
            self.assertLessEqual(limit.output_tokens, 384 if mode is Mode.INSTANT else 2048)
        with self.assertRaises(ValueError):
            BrainRequest("Hi", mode="unlimited")
        with self.assertRaises(ValueError):
            Budget(max_retries=-1)

    async def test_instant_cannot_dispatch_or_grant_itself_more_compute(self):
        model = Model((multiply(2, 3),))
        reply = await self.host(model, budget=Budget(output_tokens=128)).handle(
            self.token, BrainRequest("Multiply 2 by 3", mode="instant")
        )
        self.assertEqual(reply.error, "not_allowed")
        self.assertEqual(model.inputs[0][1].output_tokens, 128)
        self.assertFalse(self.store.get(self.user, reply.task_id).results)

    async def test_deep_rejects_wrong_answer_preserves_evidence_and_discards_draft(self):
        model = Model((multiply(6, 7),), ("Incorrect 45",), ("42",))
        brain = self.host(model)
        events = [
            e async for e in brain.stream(self.token, BrainRequest("Multiply 6 by 7", mode="deep"))
        ]
        self.assertEqual([e.text for e in events if e.kind is EventKind.DELTA], ["42"])
        job = brain.inspect(self.token, events[-1].task_id)
        self.assertEqual(job.status, Status.SUCCEEDED)
        self.assertEqual((job.cognition.candidates, job.cognition.repairs), (2, 1))
        self.assertEqual(job.cognition.completed, ("calculate", "answer"))
        self.assertEqual(len(job.results), 1)
        self.assertIn("unverified_calculation", model.inputs[-1][0].system)
        self.assertNotIn("Incorrect 45", repr((model.inputs, events, job)))
        self.assertLess(model.inputs[-1][1].output_tokens, model.inputs[-2][1].output_tokens)
        self.assertEqual(Job.decode(json.dumps(asdict(job))), job)

    async def test_candidate_stop_limits_and_no_profile_promotion(self):
        for mode, attempts, expected in (("deep", 0, 2), ("thoughtful", 1, 2), ("deep", 1, 3)):
            model = Model((multiply(6, 7),), ("45",), ("45",), ("42",))
            brain = self.host(model, budget=Budget(max_retries=attempts))
            reply = await brain.handle(self.token, BrainRequest("Multiply 6 by 7", mode=mode))
            self.assertEqual(
                (reply.status, reply.error), (Status.BLOCKED, "unverified_calculation")
            )
            self.assertEqual(len(model.inputs), expected)

    async def test_counterfactual_prices_require_both_totals_and_correct_choice(self):
        req = BrainRequest("Which is cheaper, 4 at $12 or 7 at $8?")
        model = Model(
            (multiply(4, 12), multiply(7, 8)), ("Option B. 48 and 56.",), ("Option A. 48 and 56.",)
        )
        brain = self.host(model)
        result = await brain.handle(self.token, req)
        job = brain.inspect(self.token, result.task_id)
        self.assertEqual((result.status, job.cognition.mode), (Status.SUCCEEDED, Mode.DEEP))
        self.assertEqual(job.cognition.stages[-1].requires, ("option_a", "option_b"))
        self.assertEqual(job.cognition.completed, ("option_a", "option_b", "answer"))
        self.assertIn("wrong_comparison", job.cognition.uncertainties)
        missing = Model((multiply(7, 8),), ("Option A. 48 and 56.",))
        failed = await self.host(missing, budget=Budget(max_retries=0)).handle(self.token, req)
        self.assertEqual(failed.error, "missing_comparison")

    async def test_unresolved_conflict_blocks_before_model_or_action(self):
        memory = FixtureNotes({"a": Note("item", "conflict", "Unresolved values", "review")})
        model = Model(("guessed",))
        reply = await self.host(model, memory=memory).handle(
            self.token, BrainRequest("Which value?")
        )
        self.assertEqual(reply.status, Status.BLOCKED)
        self.assertIn("Which source", reply.text)
        self.assertFalse(model.inputs)

    async def test_deletion_during_generation_cannot_republish_a_stale_answer(self):
        class Versioned(FixtureNotes):
            generation = "initial"

            async def revision(self, user, request):
                return self.generation

        memory = Versioned({"a": Note("item", "fact", "OLD_VALUE", "review")})

        class Deleting(Model):
            async def stream(self, prompt, budget):
                yield "OLD_VALUE"
                memory.generation = "changed"
                yield Finish("stop")

        reply = await self.host(Deleting(), memory=memory).handle(
            self.token, BrainRequest("Value?")
        )
        self.assertEqual(reply.error, "context_revised")
        self.assertNotIn("OLD_VALUE", reply.text)

    async def test_scoped_state_uses_observations_and_never_other_account_tasks(self):
        brain = self.host(Model((multiply(3, 7),), ("21",)))
        await brain.handle(self.token, BrainRequest("Multiply 3 by 7."))
        pending = await brain.handle(self.token, BrainRequest("Schedule a reminder."))
        owner = brain.self_model(self.token)
        self.assertEqual(owner.verified_steps, 1)
        self.assertEqual(owner.model_rounds, 2)
        self.assertIn((pending.task_id, Status.BLOCKED), owner.active)
        self.assertTrue(owner.permissions)
        peer = brain.self_model(self.sessions.issue("b"))
        self.assertFalse(peer.permissions)
        self.assertFalse(peer.active)
        self.assertEqual(peer.model_rounds, 0)
        await brain.shutdown()
        self.assertFalse(brain.self_model(self.token).accepting)

    async def test_foreground_preempts_experiment_closes_stream_and_releases_slot(self):
        started, closed = asyncio.Event(), asyncio.Event()

        class Slow(Model):
            async def stream(self, prompt, budget):
                started.set()
                try:
                    await asyncio.Event().wait()
                    yield "never"
                finally:
                    closed.set()

        research = self.host(Slow(), research=True)
        task = asyncio.create_task(research.handle(self.token, BrainRequest("Long experiment")))
        await asyncio.wait_for(started.wait(), timeout=2)
        owner = self.host(Model(("Ready.",)))
        result = await asyncio.wait_for(owner.handle(self.token, BrainRequest("Hello")), timeout=2)
        self.assertEqual(result.status, Status.SUCCEEDED)
        self.assertTrue(closed.is_set())
        self.assertEqual((await task).status, Status.CANCELLED)

    async def test_ollama_thinking_needs_policy_and_capability_and_charged_usage(self):
        for opt_in, mode, capable, usage in (
            (False, "deep", True, True),
            (True, "thoughtful", True, True),
            (True, "deep", False, True),
            (True, "deep", True, True),
            (True, "deep", True, False),
        ):
            bodies = []

            def respond(request, capable=capable, bodies=bodies, usage=usage):
                if request.url.path == "/api/show":
                    return httpx.Response(
                        200,
                        json={
                            "model_info": {"general.architecture": "fixture"},
                            "capabilities": ["thinking", "completion", "tools"],
                            "thinking": {"values": [False, capable]},
                        },
                    )
                bodies.append(json.loads(request.content))
                frame = {
                    "message": {"role": "assistant", "content": "OK", "thinking": "HIDDEN"},
                    "done": True,
                    "done_reason": "stop",
                    "prompt_eval_count": 80,
                }
                if usage:
                    frame["eval_count"] = 30
                return httpx.Response(200, json=frame)

            provider = OllamaProvider(
                "http://127.0.0.1:11434",
                "fixture",
                allow_thinking=opt_in,
                transport=httpx.MockTransport(respond),
            )
            brain = self.host(provider)
            result = await brain.handle(self.token, BrainRequest("Explain.", mode=mode))
            self.assertEqual(bodies[0]["think"], opt_in and mode == "deep" and capable)
            job = brain.inspect(self.token, result.task_id)
            self.assertNotIn("HIDDEN", repr((job, result, bodies)))
            if usage:
                self.assertEqual(result.status, Status.SUCCEEDED)
                self.assertEqual(job.metrics.output_tokens, 30)
            else:
                self.assertEqual(result.error, "missing_usage")

    async def test_direct_product_rejects_missing_or_unrelated_receipts(self):
        for script in [(("99",),), ((multiply(1, 42),), ("42",))]:
            model = Model(*script)
            reply = await self.host(model, budget=Budget(max_retries=0)).handle(
                self.token, BrainRequest("Multiply 6 by 7", mode="deep")
            )
            self.assertEqual(reply.error, "missing_calculation")

    async def test_context_dedup_retains_stricter_classification_in_both_orders(self):
        from violett.prime.types import Sensitivity

        note = Note("sample", "fact", "Test evidence", "source", sensitivity=Sensitivity.P0)
        for reverse in (False, True):
            records = [note, replace(note, sensitivity=Sensitivity.P2)]
            if reverse:
                records.reverse()
            memory = FixtureNotes({})

            async def retrieve(user, request, records=records):
                return tuple(records)

            memory.retrieve = retrieve
            cloud = Model(("unreachable",))
            cloud.cloud = True
            deps = replace(
                self.deps,
                memory=memory,
                classify_data=lambda *_: Sensitivity.P0,
                router=ModelRouter([cloud], cloud_allowlist={"a": {cloud.name}}),
            )
            result = await PrimeBrain(deps).handle(self.token, BrainRequest("Evidence?"))
            self.assertEqual(result.error, "provider_unavailable")
            self.assertFalse(cloud.inputs)

    async def test_stalled_post_turn_observer_cannot_hold_the_final_response(self):
        class Observer:
            async def suggest(self, user, request, tools):
                return Note("hint", "procedure", "Advisory", "procedure:test", inferred=True)

            async def revision(self, user, request):
                return "procedure:test"

            async def observe(self, user, job, source):
                await asyncio.Event().wait()

        brain = self.host(Model(("Ready.",)), procedures=Observer(), budget=Budget(seconds=0.3))
        with self.assertLogs("violett.prime.brain", level="WARNING"):
            response = await asyncio.wait_for(
                brain.handle(self.token, BrainRequest("Ready?")), timeout=2
            )
        self.assertEqual(response.status, Status.SUCCEEDED)
        self.assertEqual(response.text, "Ready.")

    async def test_reviewed_goal_and_retraction_invalidate_history_after_restart(self):
        from violett.prime.knowledge import KnowledgeMemory

        memory = KnowledgeMemory(self.roots)
        note = Note("goal", "goal", "Project SUNBIRD", "review", project="sample")
        await memory.propose(self.user, note)
        model = Model(("No approved goal.",), ("SUNBIRD",), ("No active goal.",))
        brain = self.host(model, memory=memory)
        request = BrainRequest("Which objective is current?", "sample")
        await brain.handle(self.token, request)
        self.assertNotIn("SUNBIRD", repr(model.inputs[-1]))
        await memory.approve(self.user, note.id)
        await brain.handle(self.token, request)
        self.assertIn("SUNBIRD", model.inputs[-1][0].context)
        await memory.delete(self.user, note.id)
        fresh = PrimeBrain(
            replace(
                brain.deps, memory=KnowledgeMemory(self.roots), store=SQLiteWorkStore(self.roots)
            )
        )
        await fresh.handle(self.token, request)
        self.assertNotIn("SUNBIRD", repr(model.inputs[-1]))
        self.assertFalse(model.inputs[-1][0].context)

    async def test_instant_greeting_does_not_scan_vault_or_retrieve_private_state(self):
        class FailingMemory:
            async def revision(self, *args):
                raise AssertionError

            async def retrieve(self, *args):
                raise AssertionError

        model = Model(("Hi.",))
        result = await self.host(model, memory=FailingMemory()).handle(
            self.token, BrainRequest("Hello!")
        )
        self.assertEqual(result.text, "Hi.")
        self.assertFalse(model.inputs[-1][0].definitions)

    async def test_old_snapshot_keeps_legacy_limits_and_resumes_without_new_policy(self):
        brain = self.host(Model(("Hello.",)))
        reply = await brain.handle(self.token, BrainRequest("How are you?"))
        data = asdict(brain.inspect(self.token, reply.task_id))
        del data["cognition"], data["request"]["mode"], data["budget"]["max_retries"]
        del data["dialogue"]["memory_revision"]
        recovered = Job.decode(json.dumps(data))
        self.assertIsNone(recovered.cognition)
        self.assertEqual(recovered.request.mode, Mode.AUTO)
        self.assertEqual(recovered.response(), reply)

    async def test_interactive_fixture_serves_current_and_paraphrased_records(self):
        from unittest.mock import patch

        from violett.prime.demo import demonstrate

        model = Model(("Four days.",), ("Pier eight.",))
        with (
            patch(
                "builtins.input", side_effect=["What is the delivery latency?", "Which pier?", ""]
            ),
            patch("builtins.print"),
        ):
            self.assertTrue(await demonstrate(model, Budget(), chat=True))
        self.assertIn("four days", model.inputs[0][0].context)
        self.assertIn("pier eight", model.inputs[1][0].context)
        self.assertNotIn("pier three", repr(model.inputs))
