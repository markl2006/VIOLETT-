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
from benchmarks.phase_1_adapter import full
from violett.prime.gate import load_fixtures

SERVICE = Path(__file__).resolve().parents[1] / "services/lab-agent"
with patch.object(sys, "path", [str(SERVICE), *sys.path]):
    import worker
    from lab_agent import Agent
    from lab_agent.adapter_preflight import identity_status
    from lab_agent.contracts import SUITES, Fault, Settings, check_artifact
    from lab_agent.phase_1_adapter import check_full_artifact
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
        self.baseline_answers = {}
        self.answers = {}
        self.probes = []
        self.provider = replace(self.provider, model=model)

    def handle(self, request):
        path = request.url.path
        if path == "/api/show":
            tag = json.loads(request.content)["model"]
            assert tag in self.tags
            self.probes.append(tag)
            info = super().handle(request).json()
            info["model_info"]["qwen35.context_length"] = 65536
            info["capabilities"].append("thinking")
            info["thinking"] = {"values": [False, True], "default": True}
            if self.fault == "mandatory":
                info["thinking"]["values"] = [True]
            elif self.fault == "legacy":
                del info["thinking"]
            elif self.fault == "disabled":
                info["thinking"] = {"values": [False], "default": False}
            # A real Ollama instance can reorder parameters without changing the digest.
            info["parameters"] = f"volatile snapshot {len(self.probes)}"
            info["template"] = "stable template"
            if (self.fault == "template" and len(self.chats) >= 10) or (
                self.fault == "warm_template" and self.resident
            ):
                info["template"] = "changed template"
            if self.fault == "context" and len(self.chats) >= 10:
                info["model_info"]["qwen35.context_length"] = 16384
            if tag != self.provider.model:
                if self.fault == "candidate_template":
                    info["template"] = "different template"
                if self.fault == "candidate_window":
                    info["model_info"]["qwen35.context_length"] = 4096
                if self.fault == "candidate_quantization":
                    info["details"]["quantization_level"] = "Q8_0"
            return httpx.Response(200, json=info)
        if path == "/api/tags":
            self.calls.append(path)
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
                        "context_length": 65536,
                    }
                )
            return httpx.Response(200, json={"models": rows})
        if path == "/api/generate":
            body = json.loads(request.content)
            assert body["model"] in self.tags
            assert body["think"] is False
            assert body["keep_alive"] == 0 and not body.get("prompt")
            self.operations.append(("unload", body["model"]))
            if self.fault == "eviction":
                return httpx.Response(500)
            if (
                body["model"] == self.resident
                and self.fault != "stuck"
                and not (self.fault == "switch" and self.chats)
            ):
                self.resident = None
            return httpx.Response(200, json={"done": True, "done_reason": "unload"})
        if path == "/api/chat":
            body = json.loads(request.content)
            tag = body["model"]
            assert tag == self.probes[-1] and self.resident in (None, tag)
            assert body["think"] is True
            self.resident = tag
            self.operations.append(("chat", tag))
            response = super().handle(request).json()
            if self.fault == "ignored_think":
                response["message"]["content"] = ""
                response["done_reason"] = "length"
                return httpx.Response(200, json=response)
            if tag == CANDIDATE + ":latest" and self.fault == "changed":
                self.tags[tag] = "0" * 64
            answers = self.baseline_answers if tag == self.provider.model else self.answers
            if answers:
                response["message"]["content"] = answers[body["messages"][-1]["content"]]
            return httpx.Response(200, json=response)
        return super().handle(request)


class RegistryTests(unittest.TestCase):
    def _paired_agent(self, fixture, *, tamper=None, candidate=CANDIDATE):
        approved = replace(CONFIG, candidate_model=candidate, candidate_digest=CANDIDATE_DIGEST)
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
            for child in report.get("suites", {}).values():
                child["platform"] = "win32"
            if tamper:
                tamper(report)
            return {**report, "platform": "win32"}

        agent = Agent(":memory:", approved, runner=run)
        self.addCleanup(agent.close)
        agent.pair({"code": agent.begin_pair()})
        agent.start(request())
        agent.worker.join(5)
        return agent

    def _measure(self, agent, suite=SUITE, **changes):
        launch = request("2" * 32, suite=suite, **changes)
        launch["expected"] = {"commit": CONFIG.commit, "digest": CONFIG.digest}
        agent.start(launch)
        agent.worker.join(15 if suite == full.SUITE else 5)
        self.assertFalse(agent.worker.is_alive())
        return agent.result(launch["id"])

    def test_full_settings_require_the_approved_pair(self):
        self.assertIn(full.SUITE, SUITES)
        self.assertIn(full.SUITE, LIMIT_SECONDS)
        approved = replace(CONFIG, candidate_model=CANDIDATE, candidate_digest=CANDIDATE_DIGEST)
        options = request(suite=full.SUITE)["settings"]
        with self.assertRaisesRegex(Fault, "unapproved_candidate"):
            Settings.parse(options, CONFIG)
        settings = Settings.parse(options, approved)
        self.assertEqual(settings.candidate_model, CANDIDATE)
        self.assertEqual(settings.candidate_digest, CANDIDATE_DIGEST)
        for override in (
            {"candidate_model": CONFIG.model},
            {"candidate_model": "unapproved:latest"},
            {"candidate_model": CANDIDATE, "candidate_digest": "0" * 64},
            {"configuration": "heldout"},
            {"repeats": 2},
            {"seed": 0},
        ):
            with self.subTest(override=override), self.assertRaises(Fault):
                Settings.parse(options | override, approved)

    def test_full_two_batches_nine_standalone_reports_and_one_decision(self):
        fixture = PairedFixture(CONFIG.model, CONFIG.digest)
        groups = full.load_sets()
        tasks = [f for group in groups.values() for f in group]
        # Eight diagnostic wins must not override a tie on the primary set.
        fixture.answers = {f.task: f.expected for f in tasks}
        fixture.baseline_answers = {
            f.task: f.expected if f in groups["heldout_ext"] else "incorrect" for f in tasks
        }
        agent = self._paired_agent(fixture)
        result = self._measure(agent, suite=full.SUITE, candidate_model=CANDIDATE)
        self.assertEqual(result["run"]["status"], "succeeded", result["run"])
        report = result["report"]
        self.assertEqual(report["suite"], "phase_1_adapter_full")
        self.assertIs(report["complete"], True)
        self.assertEqual(
            report["primary"],
            {"suite": "heldout_ext", "n": 30, "delta": 0.0, "passed": False, "p_value": 1.0},
        )
        self.assertIs(report["passed"], report["primary"]["passed"])
        self.assertNotIn("p_value", report)
        self.assertEqual(
            list(report["suites"]),
            [
                "heldout_ext",
                "heldout",
                "baseline",
                "train",
                "train_v2",
                "train_v3",
                "train_v4",
                "train_v5",
                "train_v6",
            ],
        )
        self.assertNotIn("gpu_before", json.dumps(report))
        self.assertEqual(report["checks"]["before"], {"residency": "cold"})
        self.assertEqual(report["checks"]["candidate_model"]["digest"], CANDIDATE_DIGEST)
        self.assertEqual(report["checks"]["model"]["digest"], CONFIG.digest)
        for name, child in report["suites"].items():
            self.assertEqual(
                child.keys(),
                {
                    "suite",
                    "scope",
                    "platform",
                    "utc",
                    "checks",
                    "complete",
                    "execution_order",
                    "config",
                    "baseline_model",
                    "candidate_model",
                    "result",
                    "traces",
                },
            )
            self.assertEqual(child["checks"], report["checks"])
            self.assertEqual(child["suite"], SUITE)
            self.assertEqual(child["config"]["fixtures_dir"], full.SETS[name][0])
            self.assertEqual(child["result"]["passed"], name != "heldout_ext")
            self.assertEqual(child["result"]["n_fixtures"], len(groups[name]))
            for rows in (child["traces"], child["result"]["per_fixture"]):
                self.assertEqual([row["id"] for row in rows], [f.id for f in groups[name]])
            check_artifact(child, True, gate_report=True)
        self.assertEqual(
            report["family_summary"],
            {
                family: {
                    "baseline_rate": 6 / 56,
                    "candidate_rate": 1,
                    "wins": 50,
                    "losses": 0,
                    "ties": 6,
                }
                for family in full.FAMILIES
            },
        )
        candidate = CANDIDATE + ":latest"
        self.assertEqual(
            fixture.operations,
            [("unload", CONFIG.model), ("unload", candidate)]
            + [("chat", CONFIG.model)] * 280
            + [("unload", CONFIG.model)]
            + [("chat", candidate)] * 280
            + [("unload", candidate)],
        )
        self.assertEqual(
            [body["messages"][0]["content"] for body in fixture.chats], [f.task for f in tasks] * 2
        )
        for body in fixture.chats:
            self.assertIs(body["think"], True)
            self.assertEqual(
                body["options"],
                {
                    "num_ctx": 65536,
                    "num_predict": 49152,
                    "temperature": 0,
                    "seed": 42,
                    "top_p": 1,
                    "top_k": 1,
                },
            )
        self.assertIsNone(fixture.resident)
        report["suites"]["baseline"]["result"]["response"] = "private"
        with self.assertRaisesRegex(Fault, "restricted_artifact"):
            check_full_artifact(report)
        del report["suites"]["baseline"]["result"]["response"]
        report["family_summary"]["reasoning"]["wins"] = "private"
        with self.assertRaisesRegex(Fault, "restricted_artifact"):
            check_full_artifact(report)

    def test_full_primary_passes_without_diagnostic_gains(self):
        fixture = PairedFixture(CONFIG.model, CONFIG.digest)
        groups = full.load_sets()
        fixture.answers = {
            f.task: f.expected if name == "heldout_ext" else "incorrect"
            for name, group in groups.items()
            for f in group
        }
        fixture.baseline_answers = dict.fromkeys(fixture.answers, "incorrect")
        result = self._measure(self._paired_agent(fixture), suite=full.SUITE)
        self.assertEqual(result["run"]["status"], "succeeded", result["run"])
        report = result["report"]
        self.assertIs(report["passed"], True)
        self.assertIs(report["primary"]["passed"], True)
        self.assertEqual(report["primary"]["delta"], 1.0)
        self.assertLess(report["primary"]["p_value"], 0.05)
        self.assertFalse(report["suites"]["train_v6"]["result"]["passed"])

    def test_full_identity_probe_is_read_only_and_rechecked_before_first_task(self):
        client = httpx.AsyncClient
        for fault in (
            "digest",
            "tag",
            "candidate_template",
            "candidate_quantization",
            "candidate_window",
        ):
            with self.subTest(fault=fault):
                fixture = PairedFixture(CONFIG.model, CONFIG.digest)
                agent = self._paired_agent(fixture)
                with patch(
                    "httpx.AsyncClient",
                    lambda fixture=fixture, **kwargs: client(
                        **kwargs, transport=fixture.provider.transport
                    ),
                ):
                    self.assertEqual(identity_status(agent.config), "verified")
                    fixture.fault = fault
                    if fault == "digest":
                        fixture.tags[CANDIDATE + ":latest"] = "0" * 64
                    if fault == "tag":
                        fixture.tags["other:latest"] = fixture.tags.pop(CANDIDATE + ":latest")
                    self.assertEqual(identity_status(agent.config), "model_identity_mismatch")
                    self.assertEqual(fixture.operations, [])
                result = self._measure(agent, suite=full.SUITE)
                self.assertEqual(result["run"]["error"], "model_identity_mismatch")
                self.assertIsNone(result["report"])
                self.assertEqual(fixture.chats, [])

    def test_full_refuses_uncleared_residency_at_start_or_between_arms(self):
        for fault, expected_chats in (("stuck", 0), ("other", 0), ("switch", 280)):
            with self.subTest(fault=fault), patch("lab_agent.adapter_preflight.asyncio.sleep"):
                fixture = PairedFixture(CONFIG.model, CONFIG.digest)
                fixture.fault = fault
                if fault == "other":
                    fixture.tags["other:latest"] = "0" * 64
                    fixture.resident = "other:latest"
                result = self._measure(self._paired_agent(fixture), suite=full.SUITE)
                self.assertEqual(result["run"]["error"], "residency_not_cleared")
                self.assertIsNone(result["report"])
                self.assertEqual(len(fixture.chats), expected_chats)
                self.assertNotIn(("unload", "other:latest"), fixture.operations)

    def test_approved_candidate_is_opt_in_and_aa_uses_two_cold_batches(self):
        for choice in ({}, {"candidate_model": CONFIG.model, "candidate_digest": CONFIG.digest}):
            with self.subTest(choice=choice):
                fixture = PairedFixture(CONFIG.model, CONFIG.digest)
                agent = self._paired_agent(fixture)
                result = self._measure(agent, **choice)
                self.assertEqual(result["run"]["status"], "succeeded")
                self.assertEqual(result["run"]["settings"], request(suite=SUITE)["settings"])
                self.assertEqual(result["report"]["result"]["delta"], 0.0)
                self.assertFalse(result["report"]["result"]["passed"])
                self.assertEqual(
                    fixture.operations,
                    [("unload", CONFIG.model)]
                    + ([("chat", CONFIG.model)] * 10 + [("unload", CONFIG.model)]) * 2,
                )
                events = agent.events(result["run"]["id"], 0)["events"]
                first, second = [e["data"] for e in events if e["kind"] == "model_identity"]
                self.assertNotEqual(first["parameters_sha256"], second["parameters_sha256"])
                self.assertEqual(first["template_sha256"], second["template_sha256"])
                self.assertEqual(first["advertised_context"], 65536)

    def test_probe_separates_ollama_capability_and_default_from_requested_mode(self):
        for fault, capable, default in (
            ("", True, True),
            ("legacy", True, None),
            ("mandatory", True, True),
        ):
            with self.subTest(fault=fault):
                fixture = PairedFixture(CONFIG.model, CONFIG.digest)
                fixture.fault = fault
                agent = self._paired_agent(fixture)
                result = self._measure(agent, candidate_model=CANDIDATE)
                self.assertEqual(result["run"]["status"], "succeeded")
                checks = result["report"]["checks"]
                events = agent.events(result["run"]["id"], 0)["events"]
                probes = [e["data"] for e in events if e["kind"] == "model_identity"]
                self.assertEqual(len(probes), 2)
                for model in [*probes, checks["model"], checks["candidate_model"]]:
                    self.assertIs(model["thinking_capable"], capable)
                    self.assertIs(model["thinking_default"], default)
                    self.assertIs(model["thinking"], True)
                self.assertEqual([body["think"] for body in fixture.chats], [True] * 20)

    def test_no_result_when_thinking_is_disabled(self):
        fixture = PairedFixture(CONFIG.model, CONFIG.digest)
        fixture.fault = "disabled"
        agent = self._paired_agent(fixture)
        result = self._measure(agent, candidate_model=CANDIDATE)
        self.assertEqual(result["run"]["error"], "unsupported_model")
        self.assertIsNone(result["report"])
        self.assertFalse(fixture.chats)
        events = agent.events(result["run"]["id"], 0)["events"]
        self.assertEqual(events[-2]["data"]["error"], "unsupported_model")
        self.assertNotIn("private", json.dumps(events))
        self.assertNotIn("model_identity", [e["kind"] for e in events])

    def test_generation_limit_records_misses_and_keeps_the_paired_report(self):
        fixture = PairedFixture(CONFIG.model, CONFIG.digest)
        fixture.fault = "ignored_think"
        agent = self._paired_agent(fixture)
        result = self._measure(agent, candidate_model=CANDIDATE)
        self.assertEqual(result["run"]["status"], "succeeded", result["run"])
        self.assertEqual(len(fixture.chats), 20)
        self.assertEqual(result["report"]["result"]["delta"], 0.0)
        for row in result["report"]["traces"]:
            for arm in ("baseline", "candidate"):
                self.assertEqual(row[f"{arm}_error"], "model_error:output_limit")
                self.assertEqual(row[f"{arm}_score"], 0.0)
        events = agent.events(result["run"]["id"], 0)["events"]
        self.assertNotIn("private", json.dumps(events))
        errors = [e["data"]["error"] for e in events if e["kind"] == "task_completed"]
        self.assertEqual(errors, ["model_error:output_limit"] * 20)

    def test_distinct_arms_unload_and_verify_each_model(self):
        for configuration, directory in (
            ("heldout", adapter.HELDOUT_FIXTURES_DIR),
            ("heldout_ext", adapter.HELDOUT_EXT_FIXTURES_DIR),
            ("train_v4", adapter.TRAIN_V4_FIXTURES_DIR),
            ("train_v5", adapter.TRAIN_V5_FIXTURES_DIR),
            ("train_v6", adapter.TRAIN_V6_FIXTURES_DIR),
        ):
            with self.subTest(configuration=configuration):
                self._verify_distinct_arms(configuration, directory)

    def _verify_distinct_arms(self, configuration, directory):
        fixture = PairedFixture(CONFIG.model, CONFIG.digest)
        fixture.tags["previous:latest"] = "4" * 64
        fixture.resident = "previous:latest"
        fixtures = load_fixtures(directory)
        fixture.answers = {f.task: f.expected for f in fixtures}
        agent = self._paired_agent(fixture)
        result = self._measure(agent, configuration=configuration, candidate_model=CANDIDATE)
        self.assertEqual(result["run"]["status"], "succeeded", result["run"])
        self.assertEqual(result["run"]["settings"]["candidate_digest"], CANDIDATE_DIGEST)
        report = result["report"]
        self.assertEqual(report["config"]["fixtures_dir"], directory)
        self.assertEqual(report["baseline_model"], CONFIG.model)
        self.assertEqual(report["candidate_model"], CANDIDATE)
        self.assertEqual(report["checks"]["model"]["digest"], CONFIG.digest)
        self.assertEqual(report["checks"]["candidate_model"]["digest"], CANDIDATE_DIGEST)
        self.assertEqual(report["result"]["delta"], 1.0)
        self.assertTrue(report["result"]["passed"])
        self.assertEqual(
            fixture.operations,
            [("unload", "previous:latest")]
            + [("chat", CONFIG.model)] * len(fixtures)
            + [("unload", CONFIG.model)]
            + [("chat", CANDIDATE + ":latest")] * len(fixtures)
            + [("unload", CANDIDATE + ":latest")],
        )
        self.assertEqual(report["execution_order"], "batched")
        prompts = [[{"role": "user", "content": task}] for task in fixture.answers]
        self.assertEqual([body["messages"] for body in fixture.chats], prompts * 2)
        for body in fixture.chats:
            self.assertIs(body["think"], True)
            self.assertEqual(
                body["options"],
                {
                    "num_ctx": 65536,
                    "num_predict": 49152,
                    "temperature": 0,
                    "seed": 42,
                    "top_p": 1,
                    "top_k": 1,
                },
            )
        self.assertEqual([row["id"] for row in report["traces"]], [f.id for f in fixtures])
        self.assertTrue(
            all(
                row["baseline_score"] == 0 and row["candidate_score"] == 1
                for row in report["traces"]
            )
        )
        self.assertIsNone(fixture.resident)
        events = agent.events(result["run"]["id"], 0)["events"]
        self.assertEqual(events[0]["data"]["candidate_digest"], CANDIDATE_DIGEST)
        self.assertEqual(
            [e["data"]["digest"] for e in events if e["kind"] == "model_identity"],
            [CONFIG.digest, CANDIDATE_DIGEST],
        )
        with self.assertRaisesRegex(Fault, "request_conflict"):
            agent.start(request(result["run"]["id"], suite=SUITE, configuration=configuration))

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

    def test_exact_tags_keep_heldout_scores_on_the_correct_arm(self):
        tagged = CANDIDATE + ":latest"
        fixture = PairedFixture(CONFIG.model, CONFIG.digest)
        tasks = load_fixtures(adapter.HELDOUT_FIXTURES_DIR)
        # Synthetic wins for each arm, a shared hit and shared misses.
        scores = {
            "heldout-memory-1": (0, 1),
            "heldout-planning-1": (0, 1),
            "heldout-reasoning-2": (0, 1),
            "heldout-tools-1": (1, 0),
            "heldout-memory-2": (1, 1),
        }
        expected = []
        for task in tasks:
            baseline, candidate = scores.get(task.id, (0, 0))
            fixture.baseline_answers[task.task] = task.expected if baseline else "wrong"
            fixture.answers[task.task] = task.expected if candidate else "wrong"
            expected.append((task.id, baseline, candidate))

        agent = self._paired_agent(fixture, candidate=tagged)
        result = self._measure(
            agent,
            configuration="heldout",
            candidate_model=tagged,
            candidate_digest=CANDIDATE_DIGEST,
        )
        self.assertEqual(result["run"]["status"], "succeeded", result["run"])
        report = result["report"]
        self.assertEqual(report["baseline_model"], "qwen3.5:9b")
        self.assertEqual(report["checks"]["model"]["tag"], "qwen3.5:9b")
        self.assertEqual(report["candidate_model"], tagged)
        self.assertEqual(report["checks"]["candidate_model"]["tag"], tagged)
        # A cold probe precedes the ten per-request checks on each arm.
        self.assertEqual(fixture.probes, [CONFIG.model] * 11 + [tagged] * 11)
        self.assertEqual(
            [body["model"] for body in fixture.chats], [CONFIG.model] * 10 + [tagged] * 10
        )
        self.assertEqual(
            [(r["id"], r["baseline_score"], r["candidate_score"]) for r in report["traces"]],
            expected,
        )
        self.assertEqual(
            [(r["id"], r["baseline"], r["candidate"]) for r in report["result"]["per_fixture"]],
            expected,
        )
        self.assertEqual(report["result"]["score_baseline"], 0.2)
        self.assertEqual(report["result"]["score_candidate"], 0.4)
        self.assertAlmostEqual(report["result"]["delta"], 0.2)

    def test_inventory_failures_do_not_produce_a_report(self):
        for fault, calls in (("baseline", 0), ("candidate", 0), ("eviction", 0), ("changed", 11)):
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
        with patch("benchmarks.phase_1_adapter.evaluate.asyncio.sleep") as sleep:
            result = self._measure(agent, candidate_model=CANDIDATE)
        sleep.assert_awaited()
        self.assertEqual(result["run"]["status"], "failed")
        self.assertIsNone(result["report"])
        self.assertEqual(fixture.operations, [("unload", CONFIG.model)])

    def test_stuck_baseline_prevents_candidate_probe_and_decoding(self):
        fixture = PairedFixture(CONFIG.model, CONFIG.digest)
        fixture.fault = "switch"
        agent = self._paired_agent(fixture)
        with patch("benchmarks.phase_1_adapter.evaluate.asyncio.sleep"):
            result = self._measure(agent, candidate_model=CANDIDATE)
        self.assertEqual(result["run"]["error"], "unload_failed")
        self.assertIsNone(result["report"])
        self.assertEqual(len(fixture.chats), 10)
        events = agent.events(result["run"]["id"], 0)["events"]
        self.assertEqual(
            [e["data"]["tag"] for e in events if e["kind"] == "model_identity"], [CONFIG.model]
        )

    def test_warm_template_change_stops_inference_before_next_chat(self):
        fixture = PairedFixture(CONFIG.model, CONFIG.digest)
        fixture.fault = "warm_template"
        result = self._measure(self._paired_agent(fixture), candidate_model=CANDIDATE)
        self.assertEqual(result["run"]["error"], "invalid_model")
        self.assertIsNone(result["report"])
        self.assertEqual(len(fixture.chats), 1)
        self.assertIsNone(fixture.resident)

    def test_reject_stable_identity_changes_between_aa_batches(self):
        for fault in ("template", "context"):
            with self.subTest(fault=fault):
                fixture = PairedFixture(CONFIG.model, CONFIG.digest)
                fixture.fault = fault
                result = self._measure(self._paired_agent(fixture))
                self.assertEqual(
                    result["run"]["error"],
                    "unsupported_context" if fault == "context" else "invalid_model",
                )
                self.assertIsNone(result["report"])
                self.assertEqual(len(fixture.chats), 10)

    def test_reject_mismatched_evidence_on_either_arm(self):
        for key in ("model", "candidate_model"):
            for field, value in (
                ("digest", "0" * 64),
                ("tag", "other:latest"),
                ("template_sha256", "1" * 64),
                ("advertised_context", 16384),
                ("thinking_default", False),
                ("thinking_capable", False),
            ):
                with self.subTest(key=key, field=field):

                    def tamper(report, key=key, field=field, value=value):
                        report["checks"][key][field] = value

                    agent = self._paired_agent(
                        PairedFixture(CONFIG.model, CONFIG.digest), tamper=tamper
                    )
                    result = self._measure(agent, candidate_model=CANDIDATE)
                    self.assertEqual(result["run"]["error"], "invalid_model")
                    self.assertIsNone(result["report"])
                    events = agent.events(result["run"]["id"], 0)["events"]
                    self.assertEqual(events[-2]["kind"], "error")
                    self.assertEqual(events[-2]["data"]["reason"], "validation")
                    self.assertEqual(events[-2]["data"]["error"], "invalid_model")

    def test_only_informational_parameters_may_drift_in_candidate_report(self):
        def tamper(report):
            report["checks"]["candidate_model"]["parameters_sha256"] = "2" * 64

        agent = self._paired_agent(PairedFixture(CONFIG.model, CONFIG.digest), tamper=tamper)
        result = self._measure(agent, candidate_model=CANDIDATE)
        self.assertEqual(result["run"]["status"], "succeeded")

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
            {"repeats": 2},
        ):
            with self.subTest(override=override), self.assertRaises(Fault):
                Settings.parse(options | override, CONFIG)

    def test_adapter_only_sets_keep_fixed_settings(self):
        for configuration in (
            "heldout_ext",
            "train",
            "train_v2",
            "train_v3",
            "train_v4",
            "train_v5",
            "train_v6",
        ):
            options = request(suite=SUITE, configuration=configuration)["settings"]
            for override in (
                {"seed": 72},
                {"repeats": 2},
                {"suite": "qualification"},
                {"suite": "diagnostic"},
            ):
                with (
                    self.subTest(configuration=configuration, override=override),
                    self.assertRaises(Fault),
                ):
                    Settings.parse(options | override, CONFIG)

    def test_agent_rejects_unapproved_paths_before_inference(self):
        fixture = Fixture()
        for path in (
            "../other",
            adapter.HELDOUT_FIXTURES_DIR + "/../other",
            adapter.HELDOUT_EXT_FIXTURES_DIR + "/../fixtures_train",
            adapter.TRAIN_FIXTURES_DIR + "/../fixtures_heldout",
            adapter.TRAIN_V2_FIXTURES_DIR + "/../fixtures_heldout",
            adapter.TRAIN_V4_FIXTURES_DIR + "/../fixtures_heldout_ext",
            adapter.TRAIN_V5_FIXTURES_DIR + "/../fixtures_heldout_ext",
            adapter.TRAIN_V6_FIXTURES_DIR + "/../fixtures_heldout",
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
        for configuration, directory, count in (
            ("baseline", "benchmarks/phase_1_adapter/fixtures", 10),
            ("heldout", "benchmarks/phase_1_adapter/fixtures_heldout", 10),
            ("heldout_ext", "benchmarks/phase_1_adapter/fixtures_heldout_ext", 30),
            ("train", "benchmarks/phase_1_adapter/fixtures_train", 10),
            ("train_v2", "benchmarks/phase_1_adapter/fixtures_train_v2", 30),
            ("train_v3", "benchmarks/phase_1_adapter/fixtures_train_v3", 40),
            ("train_v4", "benchmarks/phase_1_adapter/fixtures_train_v4", 40),
            ("train_v5", "benchmarks/phase_1_adapter/fixtures_train_v5", 60),
            ("train_v6", "benchmarks/phase_1_adapter/fixtures_train_v6", 50),
        ):
            with self.subTest(configuration=configuration):
                self._verify_adapter_run(configuration, directory, count)

    def _verify_adapter_run(self, configuration, directory, count):
        fixture = PairedFixture(CONFIG.model, CONFIG.digest)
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
        self.assertEqual(result["report"]["result"]["n_fixtures"], count)
        self.assertEqual(
            [t["id"] for t in result["report"]["traces"]],
            sorted(path.stem for path in Path(directory).glob("*.json")),
        )
        self.assertFalse(result["report"]["result"]["passed"])
        self.assertEqual(len(fixture.chats), 2 * count)
        # Installed pins, two cold probes, then one check after every inference.
        self.assertEqual(fixture.calls.count("/api/tags"), 3 + 2 * count)
