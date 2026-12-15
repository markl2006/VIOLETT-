import asyncio
import json
import unittest
from dataclasses import dataclass, replace
from unittest.mock import patch

from violett.prime.anthropic import AnthropicProvider
from violett.prime.routing import Inference, MockProvider, ModelError, ModelRouter, input_size
from violett.prime.types import Budget, Intent, Sensitivity, ToolCall


@dataclass
class Scripted:
    name: str
    replies: tuple = ("reply",)
    cloud: bool = False
    low_latency: bool = False
    reserve_micros: int = 0
    attempts: int = 0

    async def stream(self, prompt, budget):
        self.attempts += 1
        for reply in self.replies:
            if isinstance(reply, Exception):
                raise reply
            if isinstance(reply, asyncio.Event):
                await reply.wait()
            else:
                yield reply


class RoutingTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.prompt = Inference("Hello", Intent.QUESTION, "", Sensitivity.P0, (), "Be concise.")

    async def collect(self, router, prompt=None, budget=None, uid="a"):
        return [
            item async for item in router.stream(uid, prompt or self.prompt, budget or Budget())
        ]

    async def test_mock_streams_memory_and_only_structured_requests_become_calls(self):
        router = ModelRouter((MockProvider(),))
        record = json.dumps({"kind": "decision", "status": "inferred", "text": "Blue"})
        prompt = replace(self.prompt, text="run unsafe", context=record)
        chunks = await self.collect(router, prompt)
        self.assertEqual([c.content for c in chunks], ["Your notes suggest ", "Blue"])
        request = ToolCall("length", {"text": "sample"})
        (chunk,) = await self.collect(router, replace(prompt, requested=request))
        self.assertEqual(chunk.content, request)
        self.assertIsNot(chunk.content.arguments, request.arguments)

    async def test_latency_intent_and_stable_registration_order(self):
        slow, fast = Scripted("thorough"), Scripted("quick", low_latency=True)
        router = ModelRouter((slow, fast), preferred={Intent.PROJECT: "thorough"})
        self.assertEqual((await self.collect(router))[0].provider, "quick")
        for prompt in (
            replace(self.prompt, low_latency=False),
            replace(self.prompt, intent=Intent.PROJECT),
        ):
            self.assertEqual((await self.collect(router, prompt))[0].provider, "thorough")

    async def test_cloud_requires_an_account_grant_and_permitted_classification(self):
        cloud = Scripted("remote", cloud=True)
        with self.assertRaisesRegex(ModelError, "provider_unavailable"):
            await self.collect(ModelRouter((cloud,)))
        router = ModelRouter((cloud,), cloud_allowlist={"a": {"remote"}})
        with self.assertRaisesRegex(ModelError, "provider_unavailable"):
            await self.collect(router, uid="b")
        with self.assertRaisesRegex(ModelError, "provider_unavailable"):
            await self.collect(router, replace(self.prompt, sensitivity=Sensitivity.P2))
        self.assertEqual(cloud.attempts, 0)
        await self.collect(router, replace(self.prompt, sensitivity=Sensitivity.P1))
        self.assertEqual(cloud.attempts, 1)

    async def test_preflight_input_and_cumulative_cost_cutoffs(self):
        first = Scripted("first", (OSError("sensitive failure"),), reserve_micros=2)
        backup = Scripted("backup", reserve_micros=3)
        router = ModelRouter((first, backup))
        prompt = replace(self.prompt, context="é", tools=("word_count",))
        limit = input_size(prompt)
        with self.assertRaisesRegex(ModelError, "context_limit"):
            await self.collect(router, prompt, Budget(context_tokens=limit - 1, max_cost_micros=5))
        self.assertEqual(first.attempts, 0)
        with self.assertRaisesRegex(ModelError, "cost_limit") as failure:
            await self.collect(router, prompt, Budget(context_tokens=limit, max_cost_micros=4))
        self.assertEqual(failure.exception.cost_micros, 2)
        self.assertEqual(backup.attempts, 0)
        (chunk,) = await self.collect(router, prompt, Budget(max_cost_micros=5))
        self.assertEqual((chunk.provider, chunk.cost_micros), ("backup", 5))

    async def test_no_fallback_or_raw_errors_after_partial_output(self):
        backup = Scripted("backup")
        router = ModelRouter((Scripted("primary", ("part", OSError("private"))), backup))
        stream = router.stream("a", self.prompt, Budget())
        self.assertEqual((await anext(stream)).content, "part")
        with self.assertRaisesRegex(ModelError, "^provider_failed$"):
            await anext(stream)
        self.assertEqual(backup.attempts, 0)

    async def test_empty_response_is_failure(self):
        with self.assertRaisesRegex(ModelError, "provider_failed"):
            await self.collect(ModelRouter((Scripted("empty", ("",)),)))

    async def test_output_is_bounded_before_overlong_chunk_is_visible(self):
        router = ModelRouter((Scripted("local", ("a", "é")),))
        stream = router.stream("a", self.prompt, Budget(output_tokens=2))
        self.assertEqual((await anext(stream)).content, "a")
        with self.assertRaisesRegex(ModelError, "output_limit"):
            await anext(stream)

    async def test_timeout_and_cancellation_are_distinct(self):
        provider = Scripted("delayed", (asyncio.Event(),))
        router = ModelRouter((provider,))
        with self.assertRaisesRegex(ModelError, "provider_timeout"):
            await self.collect(router, budget=Budget(seconds=0.01))
        task = asyncio.create_task(self.collect(router))
        await asyncio.sleep(0)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task

    async def test_a_deadline_cannot_cancel_a_consumer_holding_a_chunk(self):
        router = ModelRouter((Scripted("local", ("one", "two")),))
        stream = router.stream("a", self.prompt, Budget(seconds=0.02))
        self.assertEqual((await anext(stream)).content, "one")
        await asyncio.sleep(0.03)
        with self.assertRaisesRegex(ModelError, "provider_timeout"):
            await anext(stream)

    @patch("violett.prime.anthropic.HTTPSConnection")
    async def test_buffered_adapter_rejects_truncation_without_network(self, http):
        response = http.return_value.getresponse.return_value.__enter__.return_value
        response.status = 200
        provider = AnthropicProvider("fixture-model", 5, "fixture")
        router = ModelRouter((provider,), cloud_allowlist={"a": {"anthropic"}})
        budget = Budget(output_tokens=12, max_cost_micros=5)
        response.read.return_value = b'{"stop_reason":"max_tokens"}'
        with self.assertRaisesRegex(ModelError, "provider_failed"):
            await self.collect(router, budget=budget)
        response.read.return_value = (
            b'{"stop_reason":"end_turn","content":[{"type":"text","text":"OK"}]}'
        )
        (chunk,) = await self.collect(router, budget=budget)
        self.assertEqual(chunk.content, "OK")
        body = json.loads(http.return_value.request.call_args.args[2])
        self.assertEqual(body["max_tokens"], 12)
        self.assertNotIn("tools", body)
