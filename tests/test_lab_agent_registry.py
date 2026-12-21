"""Exercise the real agent dispatch with synthetic Ollama and GPU observations."""

import asyncio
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
    from lab_agent.contracts import SUITES, Fault, Settings, check_artifact
    from lab_agent.phase_1_adapter import run as run_adapter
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
            {"configuration": "../other"},
            {"configuration": "heldout", "seed": 72},
            {"configuration": "heldout", "repeats": 2},
            {"configuration": "train", "seed": 72},
            {"configuration": "train", "repeats": 2},
            {"suite": "qualification", "configuration": "train"},
            {"suite": "diagnostic", "configuration": "train"},
            {"repeats": 2},
        ):
            with self.subTest(override=override), self.assertRaises(Fault):
                Settings.parse(options | override, CONFIG)

    def test_agent_rejects_unapproved_paths_before_inference(self):
        fixture = Fixture()
        for path in (
            "../other",
            adapter.HELDOUT_FIXTURES_DIR + "/../other",
            adapter.TRAIN_FIXTURES_DIR + "/../fixtures_heldout",
        ):
            with self.subTest(path=path), self.assertRaisesRegex(Fault, "invalid_request"):
                asyncio.run(run_adapter(fixture.provider, CONFIG.digest, fixtures_dir=path))
        self.assertEqual(fixture.calls, [])

    def test_gate_scores_do_not_exempt_nested_results_or_private_content(self):
        scores = {"result": {"delta": 0.0}}
        check_artifact(scores, True, gate_report=True)
        with self.assertRaises(Fault):
            check_artifact(scores, True)
        for key in ("prompt", "response", "result", "messages"):
            with self.subTest(key=key), self.assertRaises(Fault):
                check_artifact({"result": {key: "private"}}, True, gate_report=True)

    def test_dispatches_to_adapter_and_archives_completed_aa(self):
        for configuration, directory in (
            ("baseline", "benchmarks/phase_1_adapter/fixtures"),
            ("heldout", "benchmarks/phase_1_adapter/fixtures_heldout"),
            ("train", "benchmarks/phase_1_adapter/fixtures_train"),
        ):
            with self.subTest(configuration=configuration):
                self._verify_adapter_run(configuration, directory)

    def _verify_adapter_run(self, configuration, directory):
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
        launch = request("2" * 32, suite=SUITE, configuration=configuration)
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
                "fixtures_dir": directory,
            },
        )
        result = agent.result(launch["id"])
        self.assertEqual(result["run"]["status"], "succeeded", result["run"])
        self.assertEqual(result["report"]["suite"], SUITE)
        self.assertEqual(result["report"]["config"]["fixtures_dir"], directory)
        self.assertEqual(
            [t["id"] for t in result["report"]["traces"]],
            sorted(path.stem for path in Path(directory).glob("*.json")),
        )
        self.assertFalse(result["report"]["result"]["passed"])
        self.assertEqual(len(fixture.chats), 20)
        self.assertEqual(fixture.calls.count("/api/tags"), 21)
