"""Exercise the real agent dispatch with synthetic Ollama and GPU observations."""

import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import httpx
from test_diagnostics import Fixture
from test_lab_agent import CONFIG, DIAGNOSTIC, request

from benchmarks.phase_1_adapter import evaluate as adapter

SERVICE = Path(__file__).resolve().parents[1] / "services/lab-agent"
with patch.object(sys, "path", [str(SERVICE), *sys.path]):
    import worker
    from lab_agent import Agent
    from lab_agent.contracts import SUITES, Fault, Settings
    from lab_agent.supervisor import LIMIT_SECONDS

SUITE = "phase_1_adapter"


class RegistryTests(unittest.TestCase):
    def test_allowed_settings_and_fixed_inputs(self):
        self.assertIn(SUITE, SUITES)
        self.assertGreater(LIMIT_SECONDS[SUITE], 0)
        options = request(suite=SUITE)["settings"]
        self.assertEqual(Settings.parse(options, CONFIG).suite, SUITE)
        for override in (
            {"fixtures_dir": "../other"},
            {"candidate_model": "other"},
            {"model": "other"},
            {"configuration": "heldout"},
            {"repeats": 2},
        ):
            with self.subTest(override=override), self.assertRaises(Fault):
                Settings.parse(options | override, CONFIG)

    def test_dispatches_to_adapter_and_archives_completed_aa(self):
        fixture = Fixture()
        client = httpx.AsyncClient

        def offline(**kwargs):
            return client(**{**kwargs, "transport": fixture.provider.transport})

        def run(config, settings, emit, stop):
            if settings.suite == "diagnostic":
                return DIAGNOSTIC
            report = worker.dispatch(config, settings, emit)
            return {**report, "platform": "win32"}

        agent = Agent(":memory:", CONFIG, runner=run)
        self.addCleanup(agent.close)
        agent.pair({"code": agent.begin_pair()})
        self.assertIn(SUITE, agent.health()["suites"])
        launch = request("2" * 32, suite=SUITE)
        with self.assertRaisesRegex(Fault, "diagnostic_required"):
            agent.start(launch)
        agent.start(request())
        agent.worker.join(5)

        with (
            patch("test_diagnostics.MODEL", CONFIG.model),
            patch("test_diagnostics.DIGEST", CONFIG.digest),
            patch("httpx.AsyncClient", offline),
            patch("benchmarks.diagnostics._sample", fixture.sample),
            patch.object(adapter, "evaluate", wraps=adapter.evaluate) as evaluate,
        ):
            agent.start(launch)
            agent.worker.join(5)
            self.assertFalse(agent.worker.is_alive())

        evaluate.assert_awaited_once()
        self.assertEqual(
            evaluate.await_args.args[0],
            {
                "baseline_model": "qwen3.5:9b",
                "candidate_model": "qwen3.5:9b",
                "fixtures_dir": "benchmarks/phase_1_adapter/fixtures",
            },
        )
        result = agent.result(launch["id"])
        self.assertEqual(result["run"]["status"], "succeeded", result["run"])
        self.assertEqual(result["report"]["suite"], SUITE)
        self.assertFalse(result["report"]["result"]["passed"])
        self.assertEqual(len(fixture.chats), 20)
        self.assertEqual(fixture.calls.count("/api/tags"), 21)
