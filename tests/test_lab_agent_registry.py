"""Exercise the real agent dispatch with synthetic Ollama and GPU observations."""

import asyncio
import json
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import httpx
from test_diagnostics import Fixture
from test_lab_agent import CONFIG, DIAGNOSTIC, request

from benchmarks.phase_1_adapter import evaluate as adapter
from violett.prime.gate import load_fixtures

SERVICE = Path(__file__).resolve().parents[1] / "services/lab-agent"
with patch.object(sys, "path", [str(SERVICE), *sys.path]):
    import worker
    from lab_agent import Agent
    from lab_agent.contracts import SUITES, Fault, Settings, check_artifact
    from lab_agent.phase_1_adapter import run as run_adapter
    from lab_agent.supervisor import LIMIT_SECONDS

SUITE = "phase_1_adapter"
CANDIDATE = "violett-adapter-1"
CANDIDATE_DIGEST = "e" * 64


class PairedFixture(Fixture):
    """Stateful local inventory. A second model cannot be loaded until the first is gone."""

    def __init__(self, model, digest):
        super().__init__()
        self.tags = {model: digest, CANDIDATE + ":latest": CANDIDATE_DIGEST}
        self.resident = model
        self.operations = []
        self.answers = {}
        self.provider = replace(self.provider, model=model)

    def handle(self, request):
        path = request.url.path
        if path == "/api/tags":
            rows = [{"name": name, "digest": digest} for name, digest in self.tags.items()]
            return httpx.Response(200, json={"models": rows})
        if path == "/api/ps":
            rows = []
            if self.resident:
                rows.append(
                    {
                        "name": self.resident,
                        "digest": self.tags[self.resident],
                        "size": 5 << 30,
                        "size_vram": 5 << 30,
                        "context_length": 8192,
                    }
                )
            return httpx.Response(200, json={"models": rows})
        if path == "/api/generate":
            body = json.loads(request.content)
            assert body["model"] == self.resident
            assert body["keep_alive"] == 0 and not body.get("prompt")
            self.operations.append(("unload", self.resident))
            if self.fault == "eviction":
                return httpx.Response(500)
            if self.fault != "stuck":
                self.resident = None
            return httpx.Response(200, json={"done": True, "done_reason": "unload"})
        if path == "/api/chat":
            body = json.loads(request.content)
            tag = body["model"].removesuffix(":local")
            assert tag in self.tags and self.resident is None
            assert body["think"] is False
            self.resident = tag
            self.operations.append(("chat", tag))
            response = super().handle(request).json()
            if tag == CANDIDATE + ":latest":
                if self.fault == "changed":
                    self.tags[tag] = "0" * 64
                if self.answers:
                    response["message"]["content"] = self.answers[body["messages"][-1]["content"]]
            return httpx.Response(200, json=response)
        return super().handle(request)


class RegistryTests(unittest.TestCase):
    def _paired_agent(self, fixture, *, tamper=None):
        approved = replace(CONFIG, candidate_model=CANDIDATE, candidate_digest=CANDIDATE_DIGEST)
        client = httpx.AsyncClient

        def offline(**kwargs):
            return client(**{**kwargs, "transport": fixture.provider.transport})

        def run(config, settings, emit, stop):
            if settings.suite == "diagnostic":
                return DIAGNOSTIC
            with (
                patch("httpx.AsyncClient", offline),
                patch("benchmarks.diagnostics._sample", fixture.sample),
                patch("test_diagnostics.MODEL", CONFIG.model),
                patch("test_diagnostics.DIGEST", CONFIG.digest),
            ):
                report = worker.dispatch(config, settings, emit)
            if tamper:
                tamper(report)
            return {**report, "platform": "win32"}

        agent = Agent(":memory:", approved, runner=run)
        self.addCleanup(agent.close)
        agent.pair({"code": agent.begin_pair()})
        agent.start(request())
        agent.worker.join(5)
        return agent

    def _measure(self, agent, **changes):
        launch = request("2" * 32, suite=SUITE, **changes)
        launch["expected"] = {"commit": CONFIG.commit, "digest": CONFIG.digest}
        agent.start(launch)
        agent.worker.join(5)
        self.assertFalse(agent.worker.is_alive())
        return agent.result(launch["id"])

    def test_approved_candidate_is_opt_in_and_same_model_uses_original_aa(self):
        for choice in ({}, {"candidate_model": CONFIG.model, "candidate_digest": CONFIG.digest}):
            with self.subTest(choice=choice):
                fixture = Fixture()
                agent = self._paired_agent(fixture)
                result = self._measure(agent, **choice)
                self.assertEqual(result["run"]["status"], "succeeded")
                self.assertEqual(result["run"]["settings"], request(suite=SUITE)["settings"])
                self.assertEqual(result["report"]["result"]["delta"], 0.0)
                self.assertFalse(result["report"]["result"]["passed"])
                self.assertNotIn("/api/generate", fixture.calls)
                self.assertEqual(fixture.calls.count("/api/tags"), 21)

    def test_distinct_arms_unload_and_verify_each_model(self):
        fixture = PairedFixture(CONFIG.model, CONFIG.digest)
        fixture.tags["previous:latest"] = "4" * 64
        fixture.resident = "previous:latest"
        fixture.answers = {f.task: f.expected for f in load_fixtures(adapter.HELDOUT_FIXTURES_DIR)}
        agent = self._paired_agent(fixture)
        result = self._measure(agent, configuration="heldout", candidate_model=CANDIDATE)
        self.assertEqual(result["run"]["status"], "succeeded", result["run"])
        self.assertEqual(result["run"]["settings"]["candidate_digest"], CANDIDATE_DIGEST)
        report = result["report"]
        self.assertEqual(report["baseline_model"], CONFIG.model)
        self.assertEqual(report["candidate_model"], CANDIDATE)
        self.assertEqual(report["checks"]["model"]["digest"], CONFIG.digest)
        self.assertEqual(report["checks"]["candidate_model"]["digest"], CANDIDATE_DIGEST)
        self.assertEqual(report["result"]["delta"], 1.0)
        self.assertTrue(report["result"]["passed"])
        self.assertEqual(
            fixture.operations,
            [("unload", "previous:latest")]
            + [
                ("chat", CONFIG.model),
                ("unload", CONFIG.model),
                ("chat", CANDIDATE + ":latest"),
                ("unload", CANDIDATE + ":latest"),
            ]
            * 10,
        )
        self.assertIsNone(fixture.resident)
        events = agent.events(result["run"]["id"], 0)["events"]
        self.assertEqual(events[0]["data"]["candidate_digest"], CANDIDATE_DIGEST)
        self.assertEqual(
            [e["data"]["digest"] for e in events if e["kind"] == "model_identity"],
            [CONFIG.digest, CANDIDATE_DIGEST] * 10,
        )
        with self.assertRaisesRegex(Fault, "request_conflict"):
            agent.start(request(result["run"]["id"], suite=SUITE, configuration="heldout"))

    def test_client_cannot_approve_or_repin_a_model(self):
        fixture = PairedFixture(CONFIG.model, CONFIG.digest)
        agent = self._paired_agent(fixture)
        for model, digest in (
            ("unknown", CANDIDATE_DIGEST),
            (CANDIDATE, CONFIG.digest),
            (CONFIG.model, CANDIDATE_DIGEST),
        ):
            with self.subTest(model=model), self.assertRaises(Fault):
                self._measure(agent, candidate_model=model, candidate_digest=digest)
        self.assertEqual(fixture.operations, [])

    def test_inventory_failures_do_not_produce_a_report(self):
        for fault, calls in (("baseline", 0), ("candidate", 0), ("eviction", 0), ("changed", 2)):
            with self.subTest(fault=fault):
                fixture = PairedFixture(CONFIG.model, CONFIG.digest)
                if fault in ("baseline", "candidate"):
                    tag = CONFIG.model if fault == "baseline" else CANDIDATE + ":latest"
                    fixture.tags[tag] = "0" * 64
                fixture.fault = fault
                result = self._measure(self._paired_agent(fixture), candidate_model=CANDIDATE)
                self.assertEqual(result["run"]["status"], "failed")
                self.assertIsNone(result["report"])
                self.assertEqual(len(fixture.chats), calls)

    def test_unload_acknowledgement_requires_empty_inventory(self):
        fixture = PairedFixture(CONFIG.model, CONFIG.digest)
        fixture.fault = "stuck"
        agent = self._paired_agent(fixture)
        with patch("lab_agent.phase_1_adapter.asyncio.sleep") as sleep:
            result = self._measure(agent, candidate_model=CANDIDATE)
        sleep.assert_awaited()
        self.assertEqual(result["run"]["status"], "failed")
        self.assertIsNone(result["report"])
        self.assertEqual(fixture.operations, [("unload", CONFIG.model)])

    def test_reject_mismatched_candidate_evidence(self):
        def tamper(report):
            report["checks"]["candidate_model"]["digest"] = CONFIG.digest

        agent = self._paired_agent(PairedFixture(CONFIG.model, CONFIG.digest), tamper=tamper)
        result = self._measure(agent, candidate_model=CANDIDATE)
        self.assertEqual(result["run"]["error"], "invalid_model")
        self.assertIsNone(result["report"])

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
