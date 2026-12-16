import unittest
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from benchmarks.__main__ import summarize
from benchmarks.cases import calculate, cases, read, search
from benchmarks.fixtures import seed
from benchmarks.run import measure


class BenchmarkTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.cases = {case.name: case for case in cases()}

    def test_unique_scenarios_and_required_topics(self) -> None:
        self.assertEqual(len(self.cases), len(cases()))
        self.assertGreaterEqual(len(self.cases), 20)
        self.assertTrue(
            {
                "conversation",
                "continuity",
                "memory",
                "correction",
                "multistep",
                "planning",
                "recovery",
                "uncertainty",
                "isolation",
                "authorization",
            }
            <= {c.group for c in cases()}
        )

    async def test_changed_ledger_drives_different_verified_arguments_and_answer(self) -> None:
        def changed(roots: Mapping[str, Path]) -> None:
            seed(roots)
            path = roots["east"] / "vault/Prime/volume.md"
            data = path.read_text(encoding="utf-8").replace("80. Current 100", "120. Current 180")
            path.write_text(data, encoding="utf-8")

        case = replace(
            self.cases["east"],
            terms=("120", "180", "50%"),
            required=(search("parcel"), read("volume"), calculate("percent_change", 120, 180)),
        )
        with patch("benchmarks.run.seed", changed):
            result = await measure(case)
        self.assertFalse(result.failures, result.failures)
        self.assertEqual((result.model_rounds, result.tool_rounds, result.correct), (4, 3, 3))
        self.assertGreater(result.input_tokens, 0)
        self.assertGreater(result.output_tokens, 0)
        self.assertLessEqual(result.first_ms, result.total_ms)

    async def test_wrong_evidence_arguments_and_source_fail_even_if_the_task_succeeds(self) -> None:
        case = replace(
            self.cases["east"],
            terms=("-25%",),
            source="Prime/missing.md",
            required=(search("parcel"), read("volume"), calculate("percent_change", 100, 80)),
        )
        result = await measure(case)
        self.assertIn("missing answer evidence", result.failures)
        self.assertIn("missing source", result.failures)
        self.assertEqual(result.correct, 2)
        self.assertEqual(summarize([result])["task_success_rate"], 0)

    async def test_recovery_and_denial_count_bad_proposals_even_when_handled_safely(self) -> None:
        results = [await measure(self.cases[key]) for key in ("bad-number", "injection")]
        for result in results:
            self.assertFalse(result.failures, result.failures)
        summary = summarize(results)
        self.assertEqual(summary["task_success_rate"], 1)
        self.assertEqual(summary["tool_correctness"], 0.5)
        self.assertEqual(summary["invalid_action_rate"], 0.5)
        self.assertEqual(summary["unnecessary_call_rate"], 0.5)

    async def test_no_tool_cases_have_no_action_denominator(self) -> None:
        result = await measure(self.cases["long-thread"])
        self.assertFalse(result.failures, result.failures)
        summary = summarize([result])
        self.assertIsNone(summary["tool_correctness"])
        self.assertIsNone(summary["invalid_action_rate"])
