"""Exercise the real HTTP/NDJSON adapter with in-process transports only."""

import asyncio
import io
import json
import unittest
from contextlib import redirect_stdout
from dataclasses import replace
from unittest.mock import patch

import httpx

from violett.prime.demo import demonstrate
from violett.prime.ollama import OllamaProvider
from violett.prime.routing import Inference, ModelError, ModelRouter, input_size
from violett.prime.types import Budget, Finish, Intent, Message, Sensitivity, ToolCall

URL = "http://127.0.0.1:11434"
MODEL = "qwen3.5:9b-q4_K_M"
GATEWAY = "https://fixture.example.ts.net"


def frame(text="", *, calls=(), reason="", **fields):
    message = {"role": "assistant", "content": text}
    if calls:
        message["tool_calls"] = calls
    data = {"message": message, "done": bool(reason), **fields}
    if reason:
        data["done_reason"] = reason
    return (json.dumps(data, ensure_ascii=False) + "\n").encode()


def proposal(index=0, **fields):
    return {"function": {"index": index, "name": "search", "arguments": {"q": "atlas"}, **fields}}


class Wire(httpx.AsyncByteStream):
    def __init__(self, *parts):
        self.parts = parts
        self.waiting = asyncio.Event()
        self.closed = False

    async def __aiter__(self):
        for part in self.parts:
            if isinstance(part, Exception):
                raise part
            if isinstance(part, asyncio.Event):
                self.waiting.set()
                await part.wait()
            else:
                yield part

    async def aclose(self):
        self.closed = True


class OllamaTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.requests = []
        self.metadata = {
            "model_info": {"general.architecture": "qwen35", "qwen35.context_length": 32768},
            "capabilities": ["completion", "tools", "thinking"],
            "thinking": {"values": [False, True]},
        }
        self.prompt = Inference(
            "Compare changes",
            Intent.TASK,
            "",
            Sensitivity.P2,
            ("search",),
            "Cite sources",
            messages=(
                Message("system", "Cite sources"),
                Message("user", "Find my notes"),
                Message("assistant", calls=(ToolCall("search", {"q": "atlas"}),)),
                Message("tool", "PRIVATE RESULT", tool_name="search"),
                Message("assistant", "Here they are."),
                Message("user", "Compare changes"),
            ),
            definitions=(
                {
                    "type": "function",
                    "function": {
                        "name": "search",
                        "parameters": {
                            "type": "object",
                            "properties": {"q": {"type": "string"}},
                            "required": ["q"],
                        },
                    },
                },
            ),
        )
        self.provider = OllamaProvider(URL, MODEL, transport=httpx.MockTransport(self.handle))
        self.budget = Budget()

    def handle(self, request):
        self.requests.append(request)
        if request.url.path == "/api/show":
            return httpx.Response(200, json=self.metadata)
        self.assertEqual(request.url.path, "/api/chat")
        return self.response

    async def collect(self, *parts):
        self.response = httpx.Response(200, stream=Wire(*parts))
        return [value async for value in self.provider.stream(self.prompt, self.budget)]

    def test_explicit_configuration_and_origin_validation(self):
        with patch("violett.prime.ollama.os.environ", {}) as environment:
            with self.assertRaises(ValueError):
                OllamaProvider.from_env()
            environment.update(
                VIOLETT_OLLAMA_URL=URL, VIOLETT_OLLAMA_MODEL=MODEL, VIOLETT_OLLAMA_CONTEXT="16384"
            )
            self.assertEqual(OllamaProvider.from_env().context, 16384)
        for origin in (
            "https://api.example.com",
            "http://example.ts.net",
            GATEWAY + ".example.com",
            "http://127.0.0.1@example.com",
            URL + "/path",
            URL + "?foo=1",
            URL + "#x",
            "http://127.0.0.1:65536",
            "https://a..ts.net",
            "https://b@fixture.example.ts.net",
        ):
            with self.subTest(origin=origin), self.assertRaises(ValueError):
                OllamaProvider(origin, MODEL, token="fixture")
        with self.assertRaises(ValueError):
            OllamaProvider(GATEWAY, MODEL)
        for model in (
            "",
            "name:cloud",
            "name:8b-cloud",
            "name:8b:CLOUD",
            "foo:cloud:local",
            "name:8b-cloud:local",
            "name:local:local",
        ):
            with self.subTest(model=model), self.assertRaises(ValueError):
                OllamaProvider(URL, model)

    async def test_structured_messages_settings_auth_and_utf8_stream(self):
        self.provider = replace(self.provider, url=GATEWAY, token="fixture-bearer")
        hidden = b'{"message":{"role":"assistant","thinking":"HIDDEN"},"done":false}\n'
        first = frame("Café")
        offset = first.index(b"\xc3") + 1
        last = frame("!", reason="stop", prompt_eval_count=138, eval_count=3, total_duration=499)
        items = await self.collect(hidden + first[:offset], first[offset:] + last.rstrip())
        self.assertEqual(items, ["Café", "!", Finish("stop", 138, 3, 499)])
        show, chat = self.requests
        self.assertNotIn(b"PRIVATE", show.content)
        self.assertNotIn("fixture-bearer", repr(self.provider))
        for req in self.requests:
            self.assertEqual(req.headers["Authorization"], "Bearer fixture-bearer")
            self.assertEqual(json.loads(req.content)["model"], MODEL)
        body = json.loads(chat.content)
        self.assertTrue(body["stream"])
        for key in ("think", "shift", "truncate"):
            self.assertIs(body[key], False)
        self.assertEqual(
            body["options"], {"num_ctx": 8192, "num_predict": self.budget.output_tokens}
        )
        self.assertEqual(body["tools"], list(self.prompt.definitions))
        messages = body["messages"]
        self.assertEqual([m["role"] for m in messages], [m.role for m in self.prompt.messages])
        self.assertEqual(messages[2]["tool_calls"], [proposal()])
        self.assertEqual(messages[3]["tool_name"], "search")
        self.assertEqual(messages[3]["content"], "PRIVATE RESULT")

    async def test_benchmark_preserves_exact_tags_and_overrides_model_defaults(self):
        self.metadata["thinking"] = {"values": [False, True], "default": True}
        for tag in ("qwen3.5:9b", "violett-adapter-1:latest"):
            with self.subTest(tag=tag):
                self.requests.clear()
                self.provider = replace(self.provider, model=tag, deterministic=True)
                self.prompt = replace(self.prompt, think=False)
                items = await self.collect(frame("DBAC", model=tag, reason="stop"))
                self.assertEqual(items, ["DBAC", Finish("stop")])
                show, chat = self.requests
                self.assertEqual((show.url.path, chat.url.path), ("/api/show", "/api/chat"))
                self.assertEqual(json.loads(show.content)["model"], tag)
                body = json.loads(chat.content)
                self.assertEqual(body["model"], tag)
                self.assertIs(body["think"], False)
                self.assertEqual(
                    body["options"],
                    {
                        "num_ctx": 8192,
                        "num_predict": self.budget.output_tokens,
                        "temperature": 0,
                        "seed": 42,
                        "top_p": 1,
                        "top_k": 1,
                    },
                )

    async def test_explicit_local_suffix_is_preserved_and_thinking_policy_wins(self):
        tag = "qwen3.5:9b:local"
        self.provider = replace(self.provider, model=tag, deterministic=True)
        self.prompt = replace(self.prompt, think=True)
        await self.collect(frame("ok", model=tag, reason="stop"))
        show, chat = self.requests
        self.assertEqual(json.loads(show.content)["model"], tag)
        self.assertEqual(json.loads(chat.content)["model"], tag)
        self.assertIs(json.loads(chat.content)["think"], False)

    async def test_rejects_a_different_reported_tag(self):
        for reported in (MODEL + ":local", "violett-adapter-1:latest"):
            with (
                self.subTest(reported=reported),
                self.assertRaisesRegex(ModelError, "provider_protocol"),
            ):
                await self.collect(frame("wrong model", model=reported, reason="stop"))

    async def test_tool_calls_wait_for_stop_and_clean_eof(self):
        gate = asyncio.Event()
        second = proposal(1, name="read", arguments={"page": 2})
        wire = Wire(frame(calls=[proposal()]), frame(calls=[second], reason="stop"), gate)
        self.response = httpx.Response(200, stream=wire)
        stream = self.provider.stream(self.prompt, self.budget)
        task = asyncio.create_task(anext(stream))
        await asyncio.wait_for(wire.waiting.wait(), timeout=1)
        self.assertFalse(task.done())
        gate.set()
        self.assertEqual(await task, ToolCall("search", {"q": "atlas"}))
        self.assertEqual([x async for x in stream], [ToolCall("read", {"page": 2}), Finish("stop")])
        self.assertTrue(wire.closed)

    async def test_no_calls_escape_on_invalid_tail_or_interruption(self):
        for tail, code in (
            (b"", "incomplete_response"),
            (b'{"done":true', "provider_protocol"),
            (b'{"error":"PRIVATE"}\n', "provider_failed"),
            (frame(reason="length"), "output_limit"),
            (frame(reason="load"), "incomplete_response"),
            (frame(reason="stop") + frame("late"), "provider_protocol"),
            (httpx.ReadError("PRIVATE"), "provider_disconnected"),
            (httpx.ReadTimeout("PRIVATE"), "provider_timeout"),
        ):
            with self.subTest(tail=tail):
                self.response = httpx.Response(200, stream=Wire(frame(calls=[proposal()]), tail))
                stream = self.provider.stream(self.prompt, self.budget)
                with self.assertRaisesRegex(ModelError, f"^{code}$"):
                    await anext(stream)

    async def test_incomplete_fragments_and_non_scalar_arguments_rejected(self):
        invalid = (
            {},
            {"function": {"name": "search"}},
            proposal(index=True),
            proposal(name=""),
            proposal(arguments='{"q":'),
            proposal(arguments=None),
            proposal(arguments={"q": []}),
            proposal(arguments={"q": 2.5}),
        )
        for value in invalid:
            with self.subTest(value=value), self.assertRaisesRegex(ModelError, "invalid_tool_call"):
                await self.collect(frame(calls=[value], reason="stop"))
        with self.assertRaisesRegex(ModelError, "invalid_tool_call"):
            await self.collect(frame(calls=[proposal()]), frame(calls=[proposal()], reason="stop"))
        with self.assertRaisesRegex(ModelError, "provider_protocol"):
            await self.collect(
                frame(calls=[proposal()], reason="stop").replace(b'"q":', b'"q":"duplicate","q":')
            )
        literal = '{"tool_calls":[{"function":{"name":"search"}}]}'
        self.assertEqual(
            await self.collect(frame(literal, reason="stop")), [literal, Finish("stop")]
        )

    async def test_chat_requires_locally_resolved_capable_model_each_round(self):
        await self.collect(frame("ready", reason="stop"))
        for change, code in (
            ({"remote_host": "remote"}, "remote_model"),
            ({"remote_model": "remote"}, "remote_model"),
            ({"capabilities": ["completion"]}, "unsupported_model"),
            ({"capabilities": []}, "unsupported_model"),
            ({"model_info": {}}, "unsupported_model"),
            ({"thinking": {"values": ["low", "high"]}}, "unsupported_model"),
            ({"serving_context_length": 256}, "context_limit"),
        ):
            self.requests.clear()
            with self.subTest(change=change), patch.dict(self.metadata, change):
                with self.assertRaisesRegex(ModelError, code):
                    await self.collect(frame("unsafe", reason="stop"))
                self.assertEqual([r.url.path for r in self.requests], ["/api/show"])
                self.assertNotIn(b"PRIVATE", self.requests[0].content)

    async def test_split_inline_thinking_is_rejected_before_it_becomes_visible(self):
        self.response = httpx.Response(200, stream=Wire(frame("<TH"), frame("INK>private")))
        with self.assertRaisesRegex(ModelError, "^provider_protocol$"):
            await anext(self.provider.stream(self.prompt, self.budget))
        self.assertEqual(
            await self.collect(frame("1 <"), frame(" 2", reason="stop")),
            ["1 ", "< 2", Finish("stop")],
        )

    async def test_window_and_reported_usage(self):
        size = input_size(self.prompt)
        self.provider = replace(self.provider, context=size + 16)
        self.budget = Budget(context_tokens=size, output_tokens=17)
        with self.assertRaisesRegex(ModelError, "context_limit"):
            await self.collect(frame("text", reason="stop"))
        self.assertFalse(self.requests)
        self.budget = replace(self.budget, output_tokens=16)
        with self.assertRaisesRegex(ModelError, "context_limit"):
            await self.collect(frame("text", reason="stop", prompt_eval_count=size + 1))
        with self.assertRaisesRegex(ModelError, "output_limit"):
            await self.collect(frame("text", reason="stop", eval_count=17))
        with self.assertRaisesRegex(ModelError, "output_limit"):
            await self.collect(frame("x" * 17, reason="stop"))
        with self.assertRaisesRegex(ModelError, "provider_protocol"):
            await self.collect(frame("text", reason="stop", eval_count=True))

    async def test_http_errors_and_redirects_never_forward_credentials(self):
        self.provider = replace(self.provider, url=GATEWAY, token="fixture")
        for code in (307, 401, 404, 503):
            self.requests.clear()
            self.response = httpx.Response(
                code, text="PRIVATE", headers={"Location": "https://example.com/"}
            )
            with self.subTest(code=code), self.assertRaisesRegex(ModelError, "^provider_failed$"):
                await anext(self.provider.stream(self.prompt, self.budget))
            self.assertEqual([r.url.host for r in self.requests], ["fixture.example.ts.net"] * 2)

    async def test_timeout_closes_connection(self):
        wire = Wire(asyncio.Event())
        self.response = httpx.Response(200, stream=wire)
        with self.assertRaisesRegex(ModelError, "provider_timeout"):
            await anext(self.provider.stream(self.prompt, Budget(seconds=0.05)))
        self.assertTrue(wire.closed)

    async def test_cancellation_after_first_delta_closes_transport(self):
        wire = Wire(frame("partial"), asyncio.Event())
        self.response = httpx.Response(200, stream=wire)
        stream = ModelRouter((self.provider,)).stream("a", self.prompt, self.budget)
        self.assertEqual((await anext(stream)).content, "partial")
        task = asyncio.create_task(anext(stream))
        await asyncio.wait_for(wire.waiting.wait(), timeout=1)
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertTrue(wire.closed)

    async def test_offline_http_conversation_uses_verified_results_in_later_requests(self):
        rounds = []

        def answer(request):
            if request.url.path == "/api/show":
                return httpx.Response(200, json=self.metadata)
            body = json.loads(request.content)
            messages = body["messages"]
            last = messages[-1]
            rounds.append(last["role"])
            if last["role"] == "user":
                self.assertNotIn("Earlier 80", last["content"])
                call = proposal(name="search_notes", arguments={"query": "throughput"})
                answer = frame(calls=[call], reason="stop")
            else:
                result = json.loads(last["content"])
                self.assertEqual(
                    messages[-2]["tool_calls"][0]["function"]["name"], last["tool_name"]
                )
                if last["tool_name"] == "search_notes":
                    text = result["notes"][0]["text"]
                    earlier = int(text.split("Earlier ")[1].split()[0])
                    current = int(text.split("Current ")[1].split()[0])
                    args = {"operation": "percent_change", "left": earlier, "right": current}
                    answer = frame(
                        calls=[proposal(name="calculate", arguments=args)], reason="stop"
                    )
                else:
                    self.assertEqual(last["tool_name"], "calculate")
                    percent = result["result"]
                    answer = frame(
                        f"Throughput grew by {percent:g}% according to the project note.",
                        reason="stop",
                    )
            return httpx.Response(200, stream=Wire(answer))

        provider = replace(self.provider, transport=httpx.MockTransport(answer))
        with redirect_stdout(io.StringIO()) as output:
            passed = await demonstrate(provider, Budget(context_tokens=6144, output_tokens=2048))
        self.assertTrue(passed, output.getvalue())
        self.assertEqual(rounds, ["user", "tool", "tool"])
