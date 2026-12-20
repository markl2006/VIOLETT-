"""The evaluation boundary is exercised only with injected Ollama, GPU and RAM."""

import json
import unittest
from dataclasses import replace
from unittest.mock import patch

import httpx
from test_diagnostics import DIGEST, Fixture, ram

from benchmarks import lab_trace
from benchmarks.phase_e import evaluate as pilot
from benchmarks.phase_e.dataset import generate, sanity
from benchmarks.phase_e.runner import schedule
from violett.prime.routing import ModelError

COMMIT = "c" * 40


async def injected(fixture, **changes):
    options = {"commit": COMMIT, "live": True, "sample": fixture.sample, "memory": ram}
    with patch.object(pilot, "generate", return_value=sanity()[:1]):
        return await pilot.evaluate(fixture.provider, DIGEST, **{**options, **changes})


class PilotBoundary(unittest.IsolatedAsyncioTestCase):
    async def test_real_runner_injected_inventory_both_presets_and_compact_trace(self):
        for mode, suite in (
            ("practical", "assistant_pilot"),
            ("equal_budget", "assistant_matched"),
        ):
            fixture = Fixture()
            events = []
            original = fixture.provider.transport
            with lab_trace.capture(lambda kind, data, log=events: log.append((kind, data))):
                result = await injected(fixture, mode=mode)
            self.assertIs(original, fixture.provider.transport)
            self.assertTrue(result["complete"])
            self.assertEqual(result["scope"], "injected")
            self.assertEqual(result["suite"], suite)
            self.assertEqual(result["manifest"]["mode"], mode)
            self.assertEqual(result["checks"]["model"]["digest"], DIGEST)
            self.assertEqual(result["checks"]["resident"]["provider"]["placement"], "gpu")
            rows = result["rows"]
            expected = [(t.id, a, i) for i, t, a in schedule(sanity()[:1], 2)]
            observed = [(r["task"], r["arm"], r["repeat"]) for r in rows]
            self.assertEqual(observed, expected)
            self.assertEqual(result["summary"]["aa"]["pairs"], 2)
            # The script says READY to every input, including the scored questions.
            self.assertTrue(all(not row["success"] for row in rows))
            self.assertEqual(fixture.calls.count("/api/tags"), len(rows) * 2 + 2)
            self.assertTrue(all(r["gpu_pct"] == 17 and r["vram_mib"] == 5752 for r in rows))
            completed = [d for kind, d in events if kind == "task_completed" and d["scored"]]
            self.assertEqual([(e["task"], e["arm"], e["repeat"]) for e in completed], expected)
            self.assertEqual([e["error"] for e in completed], [r["failure"] for r in rows])
            self.assertEqual(sum(kind == "generation_completed" for kind, _ in events), 1)
            public = json.dumps((events, result))
            for forbidden in ("private", "Four trays", "messages", "authorization"):
                self.assertNotIn(forbidden, public)
            self.assertNotIn("seed", fixture.chats[0]["options"])
            seeded = fixture.chats[1:]
            self.assertEqual(
                [q["options"]["seed"] for q in seeded],
                [pilot._seed(t, a, i) for t, a, i in expected for _ in range(2 if a == "D" else 1)],
            )
            for body in seeded:
                self.assertFalse(body["think"])
                options = body["options"]
                self.assertEqual(options["num_ctx"], 8192)
                self.assertLessEqual(options["num_predict"], 2048)
                self.assertEqual((options["temperature"], options["top_p"]), (0.2, 0.9))

    async def test_injected_correct_answers_pass_across_all_arms_and_repeats(self):
        class Correct(Fixture):
            def handle(self, request):
                response = super().handle(request)
                if request.url.path == "/api/chat" and len(self.chats) > 1:
                    record = response.json()
                    record["message"]["content"] = '{"decision":"answer","value":24,"evidence":[]}'
                    return httpx.Response(200, json=record)
                return response

        result = await injected(Correct())
        self.assertEqual(len(result["rows"]), 14)
        self.assertTrue(all(row["success"] for row in result["rows"]))
        self.assertTrue(result["summary"]["aa_ok"])
        self.assertFalse(result["manifest"]["claims"])

    def test_seeds_unique_for_all_planned_trials_and_stable_across_order(self):
        plan = schedule(generate(), 2)

        def values(trials):
            return [pilot._seed(t.id, a, i) for i, t, a in trials]

        seeds = values(plan)
        self.assertEqual(len(set(seeds)), len(plan))
        self.assertEqual(values(reversed(plan)), seeds[::-1])

    async def test_missing_gpu_load_is_unknown_and_model_drift_aborts(self):
        fixture = Fixture()
        fixture.gpu = fixture.gpu.split(", 17")[0]
        result = await injected(fixture)
        self.assertTrue(all(r["gpu_pct"] is None for r in result["rows"]))
        for fault, reason in [
            ("changed", "digest_mismatch"),
            ("device", "gpu_changed"),
            ("cpu", "cpu_offload"),
        ]:
            with self.assertRaisesRegex(ModelError, reason):
                await injected(Fixture(fault))

    async def test_invalid_controls_and_partial_fixtures_never_touch_host(self):
        fixture = Fixture()
        for invalid in (
            {"sample": None},
            {"memory": None},
            {"live": False},
            {"commit": "branch"},
            {"mode": "other"},
            {"repeats": True},
            {"repeats": 1},
        ):
            with self.assertRaises(ModelError):
                await injected(fixture, **invalid)
        for settings in (
            {"transport": None},
            {"context": 16384},
            {"model": "foreign:9b"},
            {"allow_thinking": True},
        ):
            replaced = Fixture()
            replaced.provider = replace(replaced.provider, **settings)
            with self.assertRaises(ModelError):
                await injected(replaced)
            self.assertEqual(replaced.calls, [])
        self.assertEqual(fixture.calls, [])
