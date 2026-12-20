"""Scientific controls exercise real adapter frames and bounded failure paths."""

import json
import unittest

import httpx
from test_diagnostics import Fixture

from benchmarks.phase_e.runner import direct
from benchmarks.phase_f.accounting import Ledger
from benchmarks.phase_f.protocol import DEFAULT, Profile
from benchmarks.phase_f.statistics import summarize
from violett.prime.routing import ModelError
from violett.prime.types import Finish


class Attempts(unittest.IsolatedAsyncioTestCase):
    async def test_length_retains_real_usage_before_adapter_rejection(self):
        class Limit(Fixture):
            def handle(self, request):
                response = super().handle(request)
                if request.url.path != "/api/chat":
                    return response
                data = response.json()
                data.update(done_reason="length", load_duration=2, prompt_eval_duration=3)
                return httpx.Response(200, json=data)

        fixture = Limit()
        ledger = Ledger(fixture.provider)
        with self.assertRaisesRegex(ModelError, "output_limit"):
            await direct("ignored", ledger)
        (attempt,) = ledger.calls
        self.assertFalse(attempt["completed"])
        self.assertEqual(attempt["output_tokens"], 4)
        self.assertEqual(attempt["prompt_eval_ns"], 3)
        self.assertEqual(attempt["load_ns"], 2)
        self.assertEqual(attempt["error"], "output_limit")
        self.assertEqual(ledger.allowance(), 0)
        self.assertIsNone(fixture.provider.observe_usage)
        self.assertNotIn("ignored", json.dumps(attempt))

    async def test_partial_stream_failure_and_unknowns(self):
        class Partial:
            async def stream(self, *_):
                yield "π"
                raise ModelError("provider_disconnected")

        ledger = Ledger(Partial())
        with self.assertRaisesRegex(ModelError, "provider_disconnected"):
            await direct("ignored", ledger)
        (attempt,) = ledger.calls
        self.assertIsNone(attempt["output_tokens"])
        self.assertEqual(attempt["output_bytes"], 2)
        self.assertEqual(attempt["error"], "provider_disconnected")
        with self.assertRaisesRegex(ModelError, "generation_limit"):
            await direct("ignored", ledger)
        self.assertEqual(len(ledger.calls), 1)

    async def test_unknown_usage_invalidates_budget_and_retries(self):
        class Fake:
            async def stream(self, *_):
                yield "ok"
                yield finish

        for finish in (Finish("stop", 1, None), Finish("stop", True, 3), Finish("stop", 10, 2050)):
            ledger = Ledger(Fake())
            with self.assertRaises(ModelError):
                await direct("ignored", ledger)
            self.assertFalse(ledger.calls[0]["completed"])
            self.assertEqual(ledger.allowance(), 0)

    async def test_multiple_attempts_consume_remaining_budget(self):
        ledger = Ledger(Fixture().provider, compact=True, matched=True)
        self.assertEqual(await direct("ignored", ledger), "READY")
        self.assertEqual(await direct("ignored", ledger), "READY")
        self.assertEqual([c["output_cap"] for c in ledger.calls], [1024, 1020])
        self.assertEqual(ledger.allowance(7900), 0)


class Evidence(unittest.TestCase):
    def test_profiles_fail_closed(self):
        self.assertEqual(Profile.parse(DEFAULT).slug, DEFAULT)
        for profile in (
            DEFAULT + ":extra",
            DEFAULT.replace("all", "heldout"),
            DEFAULT.replace("quick", "ablation"),
            DEFAULT.replace(":0:", ":5:"),
        ):
            with self.assertRaises(ValueError):
                Profile.parse(profile)
        for repeats in (0, True, 3):
            with self.assertRaises(ValueError):
                Profile.parse(DEFAULT, repeats)

    def test_pairing_missingness_integrity_order_and_degenerate_aa(self):
        def row(i, arm, ok):
            return {
                "task": str(i),
                "cluster": str(i // 2),
                "family": "reasoning",
                "difficulty": 1,
                "arm": arm,
                "repeat": 1,
                "success": ok,
                "failure": None if ok else "incorrect_reasoning",
                "elapsed_ns": 1000,
                "integrity": True,
                "missing": False,
                "calls": [{"input_tokens": 1, "output_tokens": 1}],
            }

        rows = [row(i, arm, arm != "D") for i in range(4) for arm in ("D", "F", "A", "A2")]
        rows.append(dict(row(10, "F", False), family="robustness", integrity=False))
        stats = summarize(rows)
        self.assertEqual(stats["contrasts"]["D"]["wins"], 4)
        self.assertEqual(stats["contrasts"]["D"]["clusters"], 2)
        self.assertEqual(stats["order"]["full_last"]["pairs"], 4)
        self.assertFalse(stats["aa_ok"])
        self.assertFalse(stats["integrity"]["F"])
        self.assertEqual(stats["by_arm"]["F"]["planned"], 4)
        self.assertEqual(stats["matched"]["pairs"], 4)
        rows[0].update(success=None, failure="inference_failure", missing=True)
        stats = summarize(rows)
        self.assertFalse(stats["comparable"])
        self.assertIsNone(stats["contrasts"]["D"]["adjusted_p"])
        self.assertEqual(stats["contrasts"]["D"]["excluded"], 1)
        self.assertEqual(stats["unknown_outcomes"], 1)
        self.assertEqual(stats["by_arm"]["D"]["outcomes"], 3)
        self.assertEqual(stats["by_arm"]["F"]["outcomes"], 4)
        with self.assertRaises(ValueError):
            summarize(rows + [rows[1]])

    def test_aa_requires_equivalence_and_precision_not_merely_a_zero_crossing(self):
        def control(size, displaced=False):
            rows = []
            for i in range(size):
                for arm in ("A", "A2"):
                    passed = i % 2 == 0
                    if arm == "A2" and (i < 2 or displaced and i % 4 == 0):
                        passed = not passed
                    rows.append(
                        {
                            "task": str(i),
                            "cluster": str(i),
                            "family": "reasoning",
                            "difficulty": 2,
                            "arm": arm,
                            "repeat": 1,
                            "success": passed,
                            "integrity": True,
                            "elapsed_ns": 1,
                            "failure": None if passed else "incorrect_reasoning",
                            "missing": False,
                            "calls": [{"input_tokens": 1, "output_tokens": 1}],
                        }
                    )
            return summarize(rows)

        wide = control(32)
        self.assertLess(wide["aa"]["low"], 0)
        self.assertGreater(wide["aa"]["high"], 0)
        self.assertFalse(wide["aa_ok"])
        self.assertTrue(control(120)["aa_ok"])
        self.assertFalse(control(120, displaced=True)["aa_ok"])


class ScorerBoundary(unittest.TestCase):
    def test_refuse_fabricated_receipts_and_duplicate_keys(self):
        from benchmarks.phase_f.diagnosis import classify
        from benchmarks.phase_f.environments import execute, initial_state, replay
        from benchmarks.phase_f.schema import Case, Task, parse

        task = Task(
            "tools-1-01",
            "tools",
            "c",
            "development",
            1,
            {},
            "versioned",
            Case(
                "write",
                "Simulated edit",
                {},
                state={
                    "owner": "a",
                    "records": {"file": {"owner": "a", "version": 1, "text": "old"}},
                },
                tools=("replace_text",),
            ),
        )
        state, calls = initial_state(task), []
        args = {"id": "file", "old": "old", "new": "new", "version": 1}
        execute(task, state, "replace_text", args, calls)
        self.assertTrue(replay(task, state, calls)[0])
        state["records"]["file"]["text"] = "fabricated"
        self.assertFalse(replay(task, state, calls)[0])
        self.assertEqual(task.case.state["records"]["file"]["text"], "old")
        self.assertEqual(parse('{"op":"a","op":"b","args":{}}'), {})
        self.assertEqual(classify("provider_disconnected"), "infrastructure_interruption")
        self.assertEqual(classify("unseen_cause"), "unknown")

    def test_schedule_witness_and_infeasible_control(self):
        from benchmarks.phase_f.references import schedule_feasible, schedule_optimum

        data = {
            "jobs": {
                name: {"resource": "x", "release": 0, "deadline": 4, "duration": 2}
                for name in ("a", "b")
            },
            "edges": [("b", "a")],
        }
        self.assertEqual(schedule_optimum(data), (4, {"a": 2, "b": 0}))
        self.assertFalse(schedule_feasible(data, {"a": 0, "b": 0}))
        data["blocked"] = {"x": [(1, 2)]}
        self.assertEqual(schedule_optimum(data), (None, None))
