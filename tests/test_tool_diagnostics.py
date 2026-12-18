"""Synthetic Ollama frames exercise unchanged execution gates and safe diagnostic output."""

import json
import unittest
from unittest.mock import patch

import httpx
from test_diagnostics import DIGEST, Fixture

from benchmarks.diagnostics import diagnose
from benchmarks.diagnostics_tools import ToolDiagnostics
from violett.prime.actions import ActionError
from violett.prime.dialogue import Step
from violett.prime.planning import Plan, Route
from violett.prime.types import BrainRequest, Budget, Intent, ToolCall
from violett.prime.work import Job


class ToolFixture(Fixture):
    def handle(self, request):
        response = super().handle(request)
        if request.url.path != "/api/chat":
            return response
        message = json.loads(request.content)["messages"][-1]
        if self.fault == "no_source" and "throughput" in message["content"]:
            data = response.json()
            data["message"]["tool_calls"] = [
                {
                    "function": {
                        "name": "calculate",
                        "arguments": {"operation": "percent_change", "left": 80, "right": 100},
                    }
                }
            ]
            return httpx.Response(200, json=data)
        if message.get("tool_name") == "calculate" and self.fault == "private_answer":
            data = response.json()
            data["message"]["content"] = "25% increase PRIVATE_ANSWER_CANARY"
            return httpx.Response(200, json=data)
        if message.get("tool_name") != "search_notes":
            return response
        data = response.json()
        call = data["message"]["tool_calls"][0]["function"]
        if self.fault == "operation":
            call["arguments"]["operation"] = "divide"
        elif self.fault == "schema":
            call["arguments"]["left"] = "80"
        elif self.fault == "parser":
            call["arguments"] = "PRIVATE_ARGUMENTS"
        return httpx.Response(200, json=data)


class ToolDiagnosticTests(unittest.IsolatedAsyncioTestCase):
    async def run_trace(self, lab):
        return await diagnose(
            lab.provider, DIGEST, live=True, sample=lab.sample, tool_diagnostics=True
        )

    async def test_trace_is_opt_in_and_does_not_change_success(self):
        default = await Fixture().run()
        self.assertNotIn("tool_diagnostics", default)
        traced = await self.run_trace(Fixture())
        self.assertTrue(traced["ok"], traced)
        trace = traced["tool_diagnostics"]
        self.assertIsNone(trace["failure_category"])
        self.assertTrue(trace["fixture_source_present"])
        calculation = trace["steps"][-1]
        self.assertEqual(calculation["operation"], "percent_change")
        self.assertEqual(calculation["verified_result"], 25)
        self.assertTrue(calculation["expected_operands_match"])
        self.assertTrue(calculation["schema_validation"])
        self.assertTrue(calculation["execution"])
        self.assertTrue(calculation["result_verification"])
        self.assertEqual(traced["checks"]["tools"]["verified_calls"], ["search_notes", "calculate"])

    async def test_wrong_direction_and_wrong_operation_remain_rejected(self):
        for fault in ("direction", "operation"):
            with self.subTest(fault=fault):
                result = await self.run_trace(ToolFixture(fault))
                self.assertFalse(result["ok"])
                self.assertEqual(
                    result["error"],
                    "tools_missing_calculation"
                    if fault == "operation"
                    else "tools_unverified_calculation",
                )
                trace = result["tool_diagnostics"]
                self.assertEqual(trace["failure_category"], "answer_verification")
                step = trace["steps"][-1]
                self.assertTrue(step["result_verification"])
                self.assertEqual(
                    step["operation"], "divide" if fault == "operation" else "percent_change"
                )
                self.assertEqual(step["verified_result"], 0.8 if fault == "operation" else 25)
                self.assertEqual(
                    trace["candidate_checks"][-1]["percent_claim_matches_expected"],
                    fault == "operation",
                )
                self.assertNotIn("private", json.dumps(result).lower())

    async def test_parser_schema_execution_and_verifier_failures_stay_distinct(self):
        for fault, error in (("parser", "invalid_tool_call"), ("schema", "invalid_arguments")):
            with self.subTest(fault=fault):
                result = await self.run_trace(ToolFixture(fault))
                self.assertFalse(result["ok"])
                self.assertEqual(result["error"], "tools_" + error)
                self.assertEqual(
                    result["tool_diagnostics"]["failure_category"],
                    "parser_or_model" if fault == "parser" else "tool_validation",
                )
                self.assertNotIn("PRIVATE_ARGUMENTS", json.dumps(result))
        for target, kwargs, error in (
            ("_calculate", {"side_effect": ActionError("private")}, "tool_failed"),
            ("_verify_calculation", {"return_value": False}, "verification_failed"),
        ):
            with patch("violett.prime.builtins." + target, **kwargs):
                result = await self.run_trace(Fixture())
            self.assertFalse(result["ok"])
            self.assertEqual(result["error"], "tools_" + error)
            self.assertEqual(
                result["tool_diagnostics"]["failure_category"],
                "tool_execution" if error == "tool_failed" else "tool_result_verification",
            )
            self.assertNotIn("private", json.dumps(result).lower())

    async def test_model_arithmetic_without_a_calculation_still_fails(self):
        result = await self.run_trace(Fixture("guess"))
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "tools_missing_calculation")

    async def test_executed_calculation_without_source_is_still_rejected(self):
        result = await self.run_trace(ToolFixture("no_source"))
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "tools_ungrounded_inputs")
        trace = result["tool_diagnostics"]
        self.assertFalse(trace["fixture_source_present"])
        self.assertEqual(trace["steps"][0]["verified_result"], 25)

    async def test_private_candidate_text_is_never_emitted(self):
        result = await self.run_trace(ToolFixture("private_answer"))
        self.assertFalse(result["ok"])
        self.assertEqual(result["error"], "tools_unexpected_answer")
        self.assertNotIn("PRIVATE_ANSWER_CANARY", json.dumps(result))


class TracePrivacyTests(unittest.TestCase):
    def test_untrusted_names_arguments_errors_and_results_are_not_reported(self):
        job = Job(
            "PRIVATE_OWNER",
            BrainRequest("PRIVATE_PROMPT"),
            Plan(Intent.QUESTION, Route.ANSWER, "PRIVATE_CRITERIA"),
            Budget(),
        )
        job.sources = ("PRIVATE_SOURCE",)
        job.dialogue.steps = [
            Step(ToolCall("PRIVATE_TOOL", {"query": "PRIVATE_QUERY"}), 1, result="PRIVATE_RESULT"),
            Step(
                ToolCall("calculate", {"operation": "divide", "left": 123456789, "right": 7}),
                2,
                result='{"result":"PRIVATE_RESULT"}',
            ),
            Step(
                ToolCall("calculate", {"operation": "PRIVATE_OPERATION", "left": 80, "right": 100}),
                3,
                error="PRIVATE_ERROR",
            ),
        ]
        trace = ToolDiagnostics(Fixture().provider).finish(job, "PRIVATE_CODE")
        encoded = json.dumps(trace)
        self.assertNotIn("PRIVATE_", encoded)
        self.assertNotIn("123456789", encoded)
        self.assertEqual(trace["steps"][0]["name"], "unregistered")
        self.assertNotIn("verified_result", trace["steps"][1])
        self.assertNotIn("verified_result", trace["steps"][2])
        self.assertEqual(trace["failure_code"], "unrecognized")
