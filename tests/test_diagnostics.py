"""Exercise the diagnostic through HTTP frames and synthetic GPU readings only."""

import asyncio
import json
import unittest
from collections.abc import AsyncIterator
from contextlib import redirect_stderr, redirect_stdout
from dataclasses import replace
from io import StringIO
from typing import Any
from unittest.mock import patch

import httpx

from benchmarks.diagnostics import _sample, diagnose, main
from benchmarks.qualification import main as qualification_main
from benchmarks.qualification import qualify
from violett.prime.ollama import OllamaProvider
from violett.prime.routing import ModelError

MODEL = "qwen3.5:9b-q4_K_M"
DIGEST = "a" * 64
GPU = "NVIDIA GeForce RTX 5080, 570.65, 16303, 10551, 17\r\n"


class Suspended(httpx.AsyncByteStream):
    closed = False

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield b'{"message":{"role":"assistant","content":"one"},"done":false}\n'
        await asyncio.Event().wait()

    async def aclose(self) -> None:
        self.closed = True


class Fixture:
    def __init__(self, fault: str = "") -> None:
        self.provider = OllamaProvider(
            "http://127.0.0.1:11434", MODEL, transport=httpx.MockTransport(self.handle)
        )
        self.fault = fault
        self.gpu = GPU
        self.stream = Suspended()
        self.calls: list[str] = []
        self.chats: list[dict[str, Any]] = []

    async def sample(self) -> str:
        if self.fault == "device" and self.chats:
            return self.gpu.replace("16303", "16304")
        return self.gpu

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        self.calls.append(path)
        if self.fault == "disconnect":
            raise httpx.ConnectError("private endpoint")
        if path == "/api/version":
            return httpx.Response(200, json={"version": "0.40.22"})
        if path == "/api/tags":
            digest = "b" * 64 if self.fault == "changed" and self.chats else DIGEST
            return httpx.Response(
                200,
                json={
                    "models": [] if self.fault == "absent" else [{"name": MODEL, "digest": digest}]
                },
            )
        if path == "/api/ps":
            size = {"preloaded": 24 << 30, "oversized": 24 << 30, "unaccounted": 12 << 30}.get(
                self.fault, 5 << 30
            )
            row = {
                "name": MODEL,
                "digest": "c" * 64 if self.fault == "stale" else DIGEST,
                "size": size,
                "size_vram": {"cpu": 0, "mixed": 256, "bogus": True}.get(self.fault, size),
                "context_length": 4096 if self.fault == "window" else 8192,
            }
            return httpx.Response(
                200,
                json={
                    "models": [row]
                    if (self.chats and self.fault != "unloaded") or self.fault == "preloaded"
                    else []
                },
            )
        body = json.loads(request.content)
        if path == "/api/show":
            return httpx.Response(
                200,
                json={
                    "model_info": {
                        "general.architecture": "qwen35",
                        "qwen35.context_length": 32768,
                    },
                    "details": {"quantization_level": "Q4_K_M"},
                    "remote_model": "private" if self.fault == "remote" else "",
                    "capabilities": ["completion"]
                    if self.fault == "tools"
                    else ["completion", "tools"],
                },
            )
        if path != "/api/chat":
            raise AssertionError(path)
        self.chats.append(body)
        last = body["messages"][-1]
        question = last["content"]
        message: dict[str, Any] = {"role": "assistant", "thinking": "private"}
        if last.get("tool_name") == "calculate":
            message["content"] = "25% decrease" if self.fault == "direction" else "25% increase"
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
            if self.fault == "guess":
                message["content"] = "25% increase"
            else:
                message["tool_calls"] = [
                    {"function": {"name": "search_notes", "arguments": {"query": "throughput"}}}
                ]
        elif "workshop room" in question:
            message["content"] = {
                "memory": "private",
                "citation": "Juniper Hall [Prime/private.md]",
            }.get(self.fault, "Juniper Hall. [Prime/room.md]")
        elif "badge code" in question:
            message["content"] = "wrong" if self.fault == "history" else "MARBLE"
        elif "one per line" in question:
            if self.fault != "ends":
                return httpx.Response(200, stream=self.stream)
            message["content"] = "done"
        else:
            message["content"] = "READY"
        return httpx.Response(
            200,
            json={
                "message": message,
                "done": True,
                "done_reason": "stop",
                "prompt_eval_count": 100,
                "eval_count": 4,
                "eval_duration": 100000000,
                "total_duration": 500000000,
            },
        )

    async def run(self) -> dict[str, Any]:
        async with asyncio.timeout(60):
            return await diagnose(self.provider, DIGEST, live=True, sample=self.sample)


class Diagnostics(unittest.IsolatedAsyncioTestCase):
    async def test_prime_host_history_tools_and_cancel_close_the_real_adapter(self) -> None:
        lab = Fixture()
        result = await lab.run()
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["scope"], "injected")
        self.assertNotIn("private", json.dumps(result))
        checks = result["checks"]
        self.assertEqual(checks["before"]["residency"], "cold")
        self.assertEqual(checks["instant"]["after"]["residency"], "warm")
        self.assertEqual(checks["gpu_before"]["free_mib"], 10551)
        self.assertEqual(checks["warm"]["gpu"]["utilization_pct"], 17)
        self.assertEqual(checks["warm"]["after"]["size_vram"], 5 << 30)
        self.assertEqual(checks["model"]["digest"], DIGEST)
        self.assertEqual(checks["instant"]["mode"], "instant")
        self.assertEqual(checks["memory"]["mode"], "thoughtful")
        self.assertEqual(checks["tools"]["mode"], "deep")
        self.assertEqual(checks["tools"]["verified_calls"], ["search_notes", "calculate"])
        self.assertEqual(len(checks["tools"]["rounds"]), 3)
        self.assertTrue(lab.stream.closed)
        self.assertTrue(checks["cancellation"]["cancelled"])
        self.assertIn("Juniper Hall", json.dumps(lab.chats[2]["messages"][:-1]))
        self.assertIn("MARBLE", json.dumps(lab.chats[3]["messages"][:-1]))
        for chat in lab.chats:
            self.assertEqual(chat["model"], MODEL + ":local")
            self.assertFalse(chat["think"])
            self.assertEqual(chat["options"]["num_ctx"], 8192)
        for turn in [checks["warm"], checks["cancellation"]["foreground"]]:
            self.assertEqual(turn["decode_tokens_per_second"], 40)
            self.assertLessEqual(turn["first_token_ns"], turn["first_visible_ns"])
            self.assertLessEqual(turn["first_visible_ns"], turn["elapsed_ns"])

    async def test_refuse_partial_mocks_remote_token_and_no_opt_in_before_io(self) -> None:
        lab = Fixture()
        for provider, live, sample in (
            (lab.provider, False, lab.sample),
            (lab.provider, True, None),
            (replace(lab.provider, transport=None), True, lab.sample),
            (replace(lab.provider, token="private"), True, lab.sample),
            (
                replace(lab.provider, token="private", url="https://host.tail.ts.net"),
                True,
                lab.sample,
            ),
            (replace(lab.provider, context=4096), True, lab.sample),
        ):
            result = await diagnose(provider, DIGEST, live=live, sample=sample)
            self.assertFalse(result["ok"])
        self.assertEqual(lab.calls, [])

    async def test_hardware_and_installed_identity_required_before_chat(self) -> None:
        lab = Fixture()
        for digest, quantization, expected in (
            ("bad", "Q4_K_M", "invalid_digest_or_quantization"),
            ("f" * 64, "Q4_K_M", "digest_mismatch"),
            (DIGEST, "Q8_0", "quantization_mismatch"),
        ):
            result = await diagnose(
                lab.provider, digest, live=True, sample=lab.sample, quantization=quantization
            )
            self.assertEqual(result["error"], expected)
        for gpu in (
            "",
            GPU + GPU,
            GPU.replace("10551", "0"),
            GPU.replace("10551", "[N/A]"),
            GPU.replace("17\r", "101\r"),
        ):
            lab.gpu = gpu
            self.assertFalse((await lab.run())["ok"])
        self.assertEqual(lab.chats, [])
        with (
            patch(
                "benchmarks.diagnostics.subprocess.run", side_effect=FileNotFoundError("private")
            ),
            self.assertRaisesRegex(ModelError, "gpu_unavailable"),
        ):
            await _sample()

    async def test_allocation_must_fit_both_device_and_observed_usage(self) -> None:
        for fault in ("oversized", "unaccounted"):
            with self.subTest(fault=fault):
                lab = Fixture(fault)
                result = await lab.run()
                self.assertFalse(result["ok"])
                self.assertEqual(result["error"], "inconsistent_vram")
                self.assertEqual(len(lab.chats), 1)

    async def test_server_failures_offload_changed_tag_and_wrong_context(self) -> None:
        for key, error, chats in (
            ("disconnect", "ollama_unreachable", 0),
            ("absent", "missing_or_ambiguous_tag", 0),
            ("remote", "remote_model", 0),
            ("tools", "unsupported_model", 0),
            ("changed", "digest_mismatch", 1),
            ("stale", "resident_digest_mismatch", 1),
            ("window", "loaded_context_mismatch", 1),
            ("unloaded", "unconfirmed_model_residency", 1),
            ("preloaded", "inconsistent_vram", 0),
            ("device", "gpu_changed", 1),
            ("bogus", "invalid_placement", 1),
            ("cpu", "cpu_offload", 1),
            ("mixed", "cpu_offload", 1),
        ):
            with self.subTest(fault=key):
                lab = Fixture(key)
                result = await lab.run()
                self.assertFalse(result["ok"])
                self.assertEqual(result["error"], error)
                self.assertEqual(len(lab.chats), chats)
                self.assertNotIn("private", json.dumps(result))

    async def test_wrong_memory_history_unverified_calls_and_no_overlap_fail(self) -> None:
        for fault, prefix in (
            ("memory", "memory_"),
            ("citation", "memory_"),
            ("history", "follow_up_"),
            ("guess", "tools_"),
            ("direction", "tools_"),
            ("ends", "cancellation_"),
        ):
            with self.subTest(fault=fault):
                result = await Fixture(fault).run()
                self.assertFalse(result["ok"])
                self.assertTrue(result["error"].startswith(prefix), result)
                self.assertNotIn("private", json.dumps(result))


class DiagnosticCLI(unittest.TestCase):
    def test_explicit_mode_and_digest_before_environment(self) -> None:
        with patch.object(OllamaProvider, "from_env") as cfg, redirect_stderr(StringIO()):
            for args in (
                [],
                ["--live"],
                ["--li", "--digest", DIGEST],
                ["--investigation", "--live"],
                ["--investigation", "--digest", DIGEST],
                ["--investigation", "--tool-diagnostics"],
                ["--tool-diagnostics"],
            ):
                with self.assertRaises(SystemExit) as exc:
                    main(args)
                self.assertEqual(exc.exception.code, 2)
            cfg.assert_not_called()

    def test_nonzero_exit_for_partial_injection(self) -> None:
        output = StringIO()
        lab = Fixture("disconnect")
        with (
            patch.object(OllamaProvider, "from_env", return_value=lab.provider),
            redirect_stdout(output),
            self.assertRaises(SystemExit) as exc,
        ):
            main(["--live", "--digest", DIGEST])
        self.assertEqual(exc.exception.code, 1)
        self.assertEqual(
            json.loads(output.getvalue())["error"], "explicit_live_or_complete_fixture_required"
        )
        self.assertEqual(lab.calls, [])

    def test_investigation_fails_without_restart_evidence(self) -> None:
        output = StringIO()
        report = {
            "verified": True,
            "evaluation": {"passed": True, "candidate": "verified_first"},
            "stop": "review",
            "review": "pending",
            "cost": {"worker_calls": 3, "restarts": 0, "model_rounds": 0, "external_writes": 0},
        }
        with (
            patch("benchmarks.autonomous.demonstrate", return_value=report),
            patch("sys.platform", "linux"),
            redirect_stdout(output),
            self.assertRaises(SystemExit) as exc,
        ):
            main(["--investigation"])
        self.assertEqual(exc.exception.code, 1)
        self.assertEqual(json.loads(output.getvalue())["error"], "unverified_investigation")

    def test_windows_investigation_refuses_and_never_reads_live_config(self) -> None:
        output = StringIO()
        with (
            patch.object(OllamaProvider, "from_env") as cfg,
            patch("sys.platform", "win32"),
            redirect_stdout(output),
        ):
            with self.assertRaises(SystemExit) as exc:
                main(["--investigation"])
            self.assertEqual(exc.exception.code, 1)
            self.assertEqual(json.loads(output.getvalue())["error"], "unsupported_sandbox")
            cfg.assert_not_called()


class Comparison(Fixture):
    """Return only synthetic observations. The provider never sees arm labels."""

    def handle(self, request: httpx.Request) -> httpx.Response:
        response = super().handle(request)
        if request.url.path != "/api/chat" or response.stream is self.stream:
            return response
        body = self.chats[-1]
        messages = body["messages"]
        last = messages[-1]
        question = last["content"]
        if "one per line" in question:
            return response
        frame = response.json()
        message = frame["message"]
        if "minutes before" in question:
            message["content"] = "Try a short rehearsal."
        elif "minutes now" in question:
            message["content"] = "Practice the first sentence."
        elif "AZURE" in question:
            message["content"] = "AZURE"
            if self.fault == "quality":
                frame["done_reason"] = "length"
        elif "pier did" in question:
            message["content"] = (
                "Pier eight" if "Pier eight" in json.dumps(messages[:-1]) else "UNKNOWN"
            )
        elif "flight" in question:
            message["content"] = "123456" if self.fault == "quality" else "UNKNOWN"
        elif "product of" in question:
            if body["tools"]:
                message.pop("content", None)
                message["tool_calls"] = [
                    {
                        "function": {
                            "name": "calculate",
                            "arguments": {"left": 23, "right": 7, "operation": "multiply"},
                        }
                    }
                ]
            else:
                message["content"] = "161"
        elif last.get("tool_name") == "calculate" and "multiply" in question:
            message["content"] = "161"
        elif "throughput" in question and not body["tools"]:
            message.pop("tool_calls", None)
            message["content"] = "UNKNOWN"
        if self.fault == "quality":
            del frame["prompt_eval_count"], frame["eval_duration"]
        return httpx.Response(200, json=frame)


def ram() -> tuple[int, int]:
    return 32 << 30, 19 << 30


class Qualification(unittest.IsolatedAsyncioTestCase):
    async def test_seven_arms_use_isolated_hosts_measured_context_and_interruption(self) -> None:
        fixture = Comparison()
        result = await qualify(
            fixture.provider, DIGEST, live=True, sample=fixture.sample, memory=ram
        )
        self.assertTrue(result["complete"], (result.get("error"), len(result["rows"])))
        self.assertEqual(result["scope"], "injected")
        rows = result["rows"]
        self.assertEqual(len(rows), 49)
        self.assertGreaterEqual(fixture.calls.count("/api/tags"), 2 * len(rows) + 2)
        self.assertEqual(fixture.calls.count("/api/tags"), fixture.calls.count("/api/ps"))
        self.assertEqual(len({(r["arm"], r["task"]) for r in rows}), 49)
        self.assertTrue(fixture.stream.closed)
        self.assertTrue(result["interruption"][0]["cancelled"])
        for row in rows:
            self.assertEqual(row["status"], "succeeded", row)
            self.assertEqual(row["max_prompt_fraction"], 100 / 8192)
            self.assertEqual(row["max_context_fraction"], 104 / 8192)
            self.assertEqual(row["decode_tokens_per_second"], 40)
            self.assertLessEqual(row["first_token_ns"], row["first_visible_ns"])
            self.assertLessEqual(row["first_visible_ns"], row["elapsed_ns"])
            self.assertEqual(row["before"]["system"]["total_bytes"], 32 << 30)
            self.assertEqual(row["after"]["gpu"]["utilization_pct"], 17)
            self.assertEqual(row["after"]["provider"]["placement"], "gpu")
            self.assertEqual(row["budget"]["seconds"], 180)
            self.assertEqual(row["budget"]["context_tokens"], 6144)
            arm = row["arm"]
            if row["task"] == "recall":
                self.assertTrue(row["recall" if arm in ("memory", "full") else "abstention"])
            if row["task"] == "product":
                self.assertTrue(row["answer_correct"])
                self.assertEqual(row["procedure_used"], arm in ("procedures", "full"))
                self.assertEqual(row["verified_calls"], [] if arm == "bare" else ["calculate"])
            if row["task"] == "multistep" and arm != "bare":
                self.assertTrue(row["multistep"], row)
                self.assertEqual(row["verified_calls"], ["search_notes", "calculate"])
            if arm == "planning":
                self.assertEqual(row["profile"], "deep")
            if arm in ("full", "adaptive"):
                self.assertEqual(row["policy"], "metacognition-v1")
            self.assertEqual("review_text" in row, row["task"] in ("conversation", "follow_up"))
        self.assertNotIn("private", json.dumps(result))
        followups = [
            chat for chat in fixture.chats if "minutes now" in chat["messages"][-1]["content"]
        ]
        self.assertEqual(len(followups), 7)
        for chat in followups:
            self.assertIn("short rehearsal", json.dumps(chat["messages"][:-1]))
        self.assertEqual(
            sum(
                "Reviewed method" in json.dumps(c) and "product of" in c["messages"][-1]["content"]
                for c in fixture.chats
            ),
            2,
        )
        self.assertTrue(
            all(c["model"] == MODEL + ":local" and not c["think"] for c in fixture.chats)
        )

    async def test_missing_counts_failed_turns_and_invented_codes_stay_visible(self) -> None:
        fixture = Comparison("quality")
        report = await qualify(
            fixture.provider, DIGEST, live=True, sample=fixture.sample, memory=ram
        )
        self.assertTrue(report["complete"], report.get("error"))
        for summary in report["summary"].values():
            self.assertEqual(summary["attempts"], 7)
            self.assertEqual(summary["succeeded"], 6)
            self.assertEqual(summary["errors"], {"output_limit": 1})
            self.assertEqual(summary["scores"]["unsupported_answer"]["true"], 1)
            self.assertIsNone(summary["medians"]["max_prompt_fraction"])
            self.assertIsNone(summary["medians"]["max_context_fraction"])
            self.assertIsNone(summary["medians"]["decode_tokens_per_second"])

    async def test_require_all_fake_sources_or_explicit_live_and_bounded_runs(self) -> None:
        lab = Fixture()
        for live, sample, memory, repeats in (
            (False, lab.sample, ram, 1),
            (True, lab.sample, None, 1),
            (True, None, ram, 1),
            (True, lab.sample, ram, 6),
        ):
            result = await qualify(
                lab.provider, DIGEST, live=live, sample=sample, memory=memory, repeats=repeats
            )
            self.assertFalse(result["complete"])
        self.assertFalse(lab.calls)
        with patch.object(OllamaProvider, "from_env") as cfg, redirect_stderr(StringIO()):
            for args in (["--digest", DIGEST], ["--live"], ["--li", "--digest", DIGEST]):
                with self.assertRaises(SystemExit):
                    qualification_main(args)
            cfg.assert_not_called()

    async def test_identity_and_memory_fail_closed(self) -> None:
        for fault, reader, expected in (
            ("changed", ram, "digest_mismatch"),
            ("oversized", ram, "inconsistent_vram"),
            ("", lambda: (8, 9), "invalid_system_memory"),
        ):
            lab = Comparison(fault)
            result = await qualify(
                lab.provider, DIGEST, live=True, sample=lab.sample, memory=reader
            )
            self.assertFalse(result["complete"])
            self.assertEqual(result["error"], expected)
            self.assertFalse(result["rows"])
