"""Phase B observations over synthetic HTTP, PRIME and real local tool implementations."""

import asyncio
import json
import unittest
from unittest.mock import patch

import httpx
from test_diagnostics import DIGEST, Comparison, Fixture, ram
from test_qualification_v11 import Heldout
from test_tool_diagnostics import ToolFixture

from benchmarks.diagnostics import diagnose
from benchmarks.lab_trace import active, capture
from benchmarks.qualification import qualify
from violett.prime.demo import FixtureNotes


class TimedFixture(Fixture):
    def handle(self, request):
        response = super().handle(request)
        if request.url.path != "/api/chat" or response.stream is self.stream:
            return response
        frame = response.json()
        frame.update(load_duration=1000, prompt_eval_duration=2000)
        return httpx.Response(200, json=frame)


class RestrictedFixture(Comparison):
    def handle(self, request):
        response = super().handle(request)
        if request.url.path != "/api/chat" or response.stream is self.stream:
            return response
        message = self.chats[-1]["messages"][-1]["content"]
        frame = response.json()
        if "minutes before" in message:
            frame["message"]["content"] = "Bearer PRIVATE_ANSWER_CANARY"
        elif "throughput" in message and "tool_calls" in frame["message"]:
            for call in frame["message"]["tool_calls"]:
                if call["function"]["name"] == "search_notes":
                    call["function"]["arguments"]["query"] = "throughput PRIVATE_QUERY"
        return httpx.Response(200, json=frame)


class Trace(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.events = []

    def receive(self, kind, data):
        self.events.append((kind, data))

    def select(self, kind, **fields):
        return [
            d
            for key, d in self.events
            if kind == key and all(d.get(k) == v for k, v in fields.items())
        ]

    async def diagnostic(self, fixture):
        with capture(self.receive):
            return await diagnose(
                fixture.provider, DIGEST, live=True, sample=fixture.sample, tool_diagnostics=True
            )

    async def comparison(self, fixture, suite="baseline"):
        with capture(self.receive):
            return await qualify(
                fixture.provider, DIGEST, live=True, sample=fixture.sample, memory=ram, suite=suite
            )

    async def test_actual_rounds_verified_receipts_and_cancellation_are_ordered(self):
        report = await self.diagnostic(TimedFixture())
        self.assertTrue(report["ok"])
        self.assertFalse(active())
        self.assertNotIn("load_ns", json.dumps(report))
        self.assertNotIn("private", json.dumps(self.events))
        (identity,) = self.select("model_identity")
        self.assertEqual((identity["context"], identity["advertised_context"]), (8192, 32768))
        self.assertEqual(identity["digest"], DIGEST)
        tasks = self.select("task_completed")
        self.assertEqual(
            [e["task"] for e in tasks],
            ["instant", "warm", "memory", "follow_up", "tools", "cancellation"],
        )
        self.assertEqual([e["residency"] for e in tasks[:2]], ["cold", "warm"])
        self.assertIn("MARBLE", json.dumps(self.select("prompt_submitted", task="follow_up")))
        self.assertEqual(self.select("response", task="tools")[0]["response"], "25% increase")
        events = [k for k, d in self.events if d.get("task") == "tools"]
        self.assertEqual(
            events[:4],
            [
                "task_started",
                "profile_selected",
                "prompt_submitted",
                "generation_started",
            ],
        )
        self.assertEqual(events[-4:], ["response", "resources", "evaluation", "task_completed"])
        self.assertEqual(
            [k for k in events if k.startswith("tool_")],
            ["tool_proposed", "tool_executed", "tool_verified"] * 2,
        )
        search, calculation = self.select("tool_executed")
        self.assertEqual(search["arguments"], {"query": "throughput"})
        self.assertEqual(
            calculation["arguments"],
            {
                "operation": "percent_change",
                "left": 80,
                "right": 100,
            },
        )
        result = self.select("tool_verified", name="calculate")[0]
        self.assertTrue(result["verified"])
        self.assertEqual(json.loads(result["result"])["result"], 25)
        tools = tasks[-2]
        self.assertEqual((tools["input_tokens"], tools["output_tokens"]), (300, 12))
        self.assertEqual((tools["total_tokens"], tools["intermediate_tokens"]), (312, 208))
        self.assertEqual((tools["load_ns"], tools["prompt_eval_ns"]), (3000, 6000))
        self.assertEqual(tools["eval_ns"], 300_000_000)
        self.assertEqual(tools["peak_context_tokens"], 104)
        for key in (
            "tool_ns",
            "verification_ns",
            "retrieval_ns",
            "first_token_ns",
            "first_visible_ns",
        ):
            self.assertGreater(tools[key], 0)
        self.assertEqual(len(self.select("generation_started", lane="background")), 1)
        self.assertFalse(self.select("generation_completed", lane="background"))
        self.assertIsNone(tasks[-1]["total_tokens"])
        self.assertGreater(tasks[-1]["workflow_ns"], tasks[-1]["elapsed_ns"])
        self.assertEqual(
            tasks[-1]["background_first_token_ns"],
            report["checks"]["cancellation"]["background_first_token_ns"],
        )
        self.assertEqual(self.select("resources", task="tools")[0]["provider"]["placement"], "gpu")

    async def test_wrong_answer_invalid_args_unknown_usage_and_failure_labels(self):
        for fault, source in (
            ("private_answer", "model"),
            ("parser", "model"),
            ("disconnect", "runtime"),
            ("changed", "runtime"),
            ("citation", "model"),
        ):
            with self.subTest(fault=fault):
                self.events.clear()
                report = await self.diagnostic(ToolFixture(fault))
                self.assertFalse(report["ok"])
                self.assertNotIn("private", json.dumps(self.events).lower())
                (error,) = self.select("error")
                self.assertEqual(error["failure_source"], source)
                if fault == "changed":
                    self.assertEqual(
                        (error["task"], error["error"]), ("instant", "digest_mismatch")
                    )
                self.assertFalse(self.select("evaluation", correct=True, task="tools"))
        self.events.clear()
        with patch("violett.prime.builtins._verify_calculation", return_value=False):
            report = await self.diagnostic(Fixture())
        self.assertFalse(report["ok"])
        (failure,) = self.select("tool_verified", verified=False)
        self.assertNotIn("result", failure)
        self.assertEqual(self.select("task_completed", task="tools")[0]["failure_source"], "tool")

    async def test_missing_retrieval_is_distinct_from_rejected_answer_and_repair(self):
        with patch("benchmarks.qualification_tasks._memory", return_value=FixtureNotes({})):
            report = await self.comparison(Comparison("direction"))
        self.assertTrue(report["complete"], report.get("error"))
        (recall,) = self.select("evaluation", task="recall", arm="memory")
        self.assertEqual(recall["failure_source"], "retrieval")
        self.assertEqual(recall["failure_category"], "missing_prompt_evidence")
        (result,) = self.select("task_completed", task="multistep", arm="full")
        self.assertEqual(result["status"], "blocked")
        self.assertEqual(result["failure_source"], "model")
        self.assertEqual((result["total_tokens"], result["repair_tokens"]), (416, 104))
        self.assertFalse(self.select("response", task="multistep", arm="full"))
        (repair,) = self.select("generation_started", task="multistep", arm="full", repair=True)
        self.assertEqual(repair["model_round"], 4)
        profiles = self.select("profile_selected", task="multistep", arm="full")
        self.assertGreater(profiles[0]["planning_stages"], 0)
        self.assertEqual(profiles[-1]["repairs"], 1)
        self.assertEqual(profiles[-1]["evicted_blocks"], 0)

    async def test_protected_text_and_arbitrary_tool_args_do_not_cross_either_channel(self):
        report = await self.comparison(RestrictedFixture())
        self.assertTrue(report["complete"], report.get("error"))
        self.assertNotIn("private", json.dumps([self.events, report]).lower())
        self.assertTrue(self.select("response", task="conversation", restricted=True))
        for item in self.select("tool_executed", name="search_notes"):
            self.assertTrue(item["execution"])
            self.assertNotIn("arguments", item)
        completed = self.select("task_completed", scored=True)
        self.assertEqual(len(completed), 49)
        self.assertEqual(sum(t["correct"] is True for t in completed), 35)
        self.assertEqual(sum(t["correct"] is None for t in completed), 14)

    async def test_main_trial_telemetry_matches_rounds_and_hardware_checkpoints(self):
        for fault in ("", "quality"):
            self.events.clear()
            report = await self.comparison(Comparison(fault))
            self.assertTrue(report["complete"])
            turns = self.select("task_completed", scored=True)
            self.assertEqual(len(turns), 49)
            for row, turn in zip(report["rows"], turns, strict=True):
                coords = {k: row[k] for k in ("arm", "task", "repeat")}
                for key in (*coords, "status", "elapsed_ns", "first_visible_ns", "first_token_ns"):
                    self.assertEqual(row[key], turn[key])
                rounds = self.select("generation_completed", **coords)
                self.assertEqual(len(rounds), len(row["rounds"]))
                for key in ("input_tokens", "output_tokens"):
                    values = [r[key] for r in row["rounds"]]
                    self.assertEqual([e[key] for e in rounds], values)
                    known = (
                        values and len(values) == len(row["input_bounds"]) and None not in values
                    )
                    self.assertEqual(turn[key], sum(values) if known else None)
                if turn["input_tokens"] is None or turn["output_tokens"] is None:
                    self.assertIsNone(turn["total_tokens"])
                    self.assertIsNone(turn["peak_context_tokens"])
                    self.assertIsNone(row["max_context_fraction"])
                else:
                    totals = [r["input_tokens"] + r["output_tokens"] for r in rounds]
                    self.assertEqual(turn["total_tokens"], sum(totals))
                    self.assertEqual(turn["peak_context_tokens"], max(totals))
                    self.assertEqual(row["max_context_fraction"], max(totals) / 8192)
                self.assertEqual(turn["tool_calls"], len(self.select("tool_executed", **coords)))
                self.assertEqual(
                    row["verified_calls"],
                    [e["name"] for e in self.select("tool_verified", verified=True, **coords)],
                )
                before, after = self.select("resources", **coords)
                for label, event in (("before", before), ("after", after)):
                    self.assertEqual(event["gpu"], row[label]["gpu"])
                    self.assertEqual(event["provider"], row[label]["provider"])
                    self.assertEqual(event["provider"]["context_length"], 8192)
                    self.assertEqual(event["gpu"]["utilization_pct"], 17)
                    self.assertEqual(event["gpu"]["total_mib"] - event["gpu"]["free_mib"], 5752)

    async def test_heldout_restricts_even_warmup_and_retains_independent_checks(self):
        report = await self.comparison(Heldout(), "heldout")
        self.assertTrue(report["complete"])
        self.assertEqual(len(self.select("task_completed", scored=True)), 63)
        for blocked in ("Willow Hall", "Clove", "20% decrease", "Birch", "PRIVATE"):
            self.assertNotIn(blocked, json.dumps([report, self.events]))
        for _, fields in self.events:
            for key in ("prompt", "response", "arguments", "result", "review_text", "messages"):
                self.assertNotIn(key, fields)
        self.assertNotIn('"verified_result"', json.dumps(report))
        self.assertNotIn('"review_text"', json.dumps(report))
        self.assertEqual(report["summary"]["full"]["reviewable_turns"], 0)
        self.assertEqual(len(self.select("tool_verified", name="calculate", verified=True)), 6)
        self.assertTrue(self.select("evaluation", task="decrease", arm="full")[0]["correct"])

    async def test_evaluator_exception_is_distinct_and_only_public_code_leaves(self):
        with patch("benchmarks.qualification_tasks._grade", side_effect=ValueError("PRIVATE_KEY")):
            report = await self.comparison(Comparison())
        self.assertFalse(report["complete"])
        self.assertNotIn("PRIVATE", json.dumps([report, self.events]))
        (error,) = self.select("error")
        self.assertEqual(
            (error["failure_source"], error["error"]), ("evaluator", "evaluator_failed")
        )

    async def test_captures_are_isolated_and_broken_capture_cannot_report_success(self):
        traced, other = await asyncio.gather(self.diagnostic(Fixture()), Fixture().run())
        self.assertTrue(traced["ok"] and other["ok"])
        self.assertEqual(len(self.select("task_completed")), 6)
        self.assertFalse(active())

        def fail(kind, _):
            if kind == "generation_started":
                raise ValueError("unavailable")

        with self.assertRaisesRegex(RuntimeError, "lab_trace_unavailable"), capture(fail):
            await Fixture().run()
        self.assertFalse(active())
