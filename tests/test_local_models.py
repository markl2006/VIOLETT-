"""Transport-level benchmark contract. No inference server, GPU, weights or credentials."""

import json
import unittest
from contextlib import redirect_stderr
from dataclasses import replace
from io import StringIO
from typing import Any
from unittest.mock import patch

import httpx

from benchmarks.local_models import compare, main
from violett.prime.ollama import OllamaProvider


class Lab:
    model = "qwen3.5:9b-q4_K_M"
    digest = "a" * 64
    loaded = 0
    remote = False
    report_rate = True
    wrong_answer = False

    def __init__(self) -> None:
        self.calls: list[str] = []
        self.chats: list[dict[str, Any]] = []
        self.local = OllamaProvider(
            "http://127.0.0.1:11434", self.model, transport=httpx.MockTransport(self.handle)
        )

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.calls.append(path)
        if path == "/api/version":
            return httpx.Response(200, json={"version": "lab"})
        if path == "/api/tags":
            return httpx.Response(
                200, json={"models": [{"name": self.model, "digest": self.digest}]}
            )
        if path == "/api/ps":
            state = {
                "size": 30,
                "size_vram": 24,
                "context_length": self.loaded,
                "digest": self.digest,
            }
            return httpx.Response(200, json={"models": [state] if self.loaded else []})
        body = json.loads(request.content)
        if path == "/api/show":
            assert body["model"] == self.model
            return httpx.Response(
                200,
                json={
                    "capabilities": ["completion", "tools"],
                    "model_info": {
                        "general.architecture": "qwen35",
                        "qwen35.context_length": 32768,
                    },
                    "remote_host": "redacted" if self.remote else "",
                    "template": "private template",
                    "parameters": "private defaults",
                    "details": {"quantization_level": "Q4_K_M", "parameter_size": "9B"},
                },
            )
        if path != "/api/chat":
            raise AssertionError(path)
        self.chats.append(body)
        self.loaded = body["options"]["num_ctx"]
        last = body["messages"][-1]
        question = last["content"]
        message: dict[str, Any] = {"role": "assistant", "thinking": "private reasoning"}
        if last.get("tool_name") == "calculate":
            message["content"] = "Throughput rose by 25%."
        elif last.get("tool_name") == "search_notes":
            message["tool_calls"] = [
                {
                    "function": {
                        "name": "calculate",
                        "arguments": {"left": 80, "right": 100, "operation": "percent_change"},
                    }
                }
            ]
        elif "throughput" in question:
            message["tool_calls"] = [
                {"function": {"name": "search_notes", "arguments": {"query": "throughput"}}}
            ]
        elif "location" in question:
            message["content"] = "Juniper Hall"
        elif "crew" in question:
            message["content"] = "Coral and Cedar"
        elif "boxes" in question:
            message["content"] = "204"
        elif "Python" in question:
            message["content"] = "19 or 27" if self.wrong_answer else "19"
        else:
            message["content"] = "Try a slow breath."
        frame = {
            "message": message,
            "done": True,
            "done_reason": "stop",
            "eval_count": 5,
            "eval_duration": 100_000_000,
            "total_duration": 500_000_000,
            "prompt_eval_count": 901,
        }
        if not self.report_rate:
            del frame["eval_duration"]
        return httpx.Response(200, json=frame)


class TestLocalModels(unittest.IsolatedAsyncioTestCase):
    async def test_explicit_opt_in_and_loopback_before_any_traffic(self) -> None:
        with patch.object(OllamaProvider, "from_env") as configure, redirect_stderr(StringIO()):
            with self.assertRaises(SystemExit):
                main([])
            configure.assert_not_called()
        lab = Lab()
        for live, provider in (
            (False, lab.local),
            (True, replace(lab.local, url="https://lab.example.ts.net", token="test")),
            (True, replace(lab.local, token="test")),
        ):
            with self.assertRaises(ValueError):
                await anext(compare(provider, live=live, contexts=[8192], repeats=1))
        self.assertEqual(lab.calls, [])

    async def test_matched_tasks_real_prime_tools_windows_and_separate_timings(self) -> None:
        lab = Lab()
        rows = [r async for r in compare(lab.local, live=True, contexts=[8192, 16384], repeats=1)]
        measured = [r for r in rows if "skip" not in r]
        self.assertEqual(len(measured), 20)
        self.assertEqual(rows[-1]["skip"], "not_installed")
        self.assertEqual(rows[-1]["model"], "qwen3.5:27b-q4_K_M")
        self.assertEqual(measured[0]["repeat"], 0)
        self.assertEqual(measured[0]["before"], {})
        self.assertEqual(measured[0]["residency"], "cold")
        self.assertEqual(measured[1]["residency"], "warm")
        self.assertEqual(measured[10]["residency"], "other_context")
        self.assertEqual(measured[0]["after"]["size_vram"], 24)
        self.assertEqual(measured[1]["before"]["context_length"], 8192)
        for row in measured:
            self.assertEqual(row["digest"], lab.digest)
            self.assertEqual(row["transport"], "injected")
            self.assertEqual(row["status"], "succeeded", row)
            self.assertEqual(row["budget"]["output_tokens"], 2048)
            self.assertEqual(row["budget"]["context_tokens"], row["context"] - 2048)
            self.assertEqual(row["decode_tokens_per_second"], 50)
            self.assertLessEqual(row["first_token_ns"], row["first_visible_ns"])
            self.assertLessEqual(row["first_visible_ns"], row["elapsed_ns"])
            if row["case"] == "conversation":
                self.assertIsNone(row["correct"])
                self.assertEqual(row["review"], "Try a slow breath.")
            else:
                self.assertTrue(row["correct"], row)
            if row["case"] == "multistep":
                self.assertEqual(len(row["rounds"]), 3)
                self.assertEqual(row["verified_calls"], ["search_notes", "calculate"])
                self.assertTrue(row["tools_correct"])
        sizes = [r["input_bounds"][0] for r in measured if r["case"] == "context"]
        self.assertGreater(sizes[1], sizes[0] + 7500)
        for chat in lab.chats:
            self.assertEqual(chat["model"], lab.model)
            self.assertFalse(chat["think"])
            if "Which crew" in chat["messages"][-1]["content"]:
                self.assertIn("Crew Coral", json.dumps(chat))
                self.assertIn("Route Cedar", json.dumps(chat))
        self.assertNotIn("private", json.dumps(rows))
        self.assertEqual(
            set(lab.calls), {"/api/version", "/api/tags", "/api/show", "/api/chat", "/api/ps"}
        )

    async def test_no_estimated_rates_or_partial_credit_for_wrong_code(self) -> None:
        lab = Lab()
        lab.report_rate = False
        lab.wrong_answer = True
        rows = [
            r
            async for r in compare(
                lab.local, live=True, contexts=[8192], repeats=1, candidate="configured"
            )
        ]
        self.assertTrue(all(r["decode_tokens_per_second"] is None for r in rows))
        self.assertEqual([r["lane"] for r in rows if r["correct"] is False], ["bare", "prime"])

    async def test_remote_alias_never_reaches_chat(self) -> None:
        lab = Lab()
        lab.remote = True
        rows = [r async for r in compare(lab.local, live=True, contexts=[8192], repeats=1)]
        self.assertEqual([r["skip"] for r in rows], ["remote_model", "not_installed"])
        self.assertEqual(lab.chats, [])
