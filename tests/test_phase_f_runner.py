"""Offline controls for the adapters, interventions and order of inference."""

import unittest
from dataclasses import replace

from test_diagnostics import DIGEST, Fixture, ram
from test_phase_e_runner import Script

from benchmarks.lab_trace import capture
from benchmarks.phase_f.catalog import DESTINATION, serialize
from benchmarks.phase_f.diagnosis import disagreements
from benchmarks.phase_f.evaluate import evaluate, prepare
from benchmarks.phase_f.protocol import ABLATIONS, DEFAULT, Profile, trial_seed
from benchmarks.phase_f.runner import trial
from benchmarks.phase_f.schema import canonical
from benchmarks.phase_f.tasks import generate, reference_answer
from violett.prime.routing import ModelError


class ProtocolTests(unittest.TestCase):
    def test_development_catalog_and_selection(self):
        self.assertEqual(serialize(), DESTINATION.read_text(encoding="utf-8"))
        profile, method, plan = prepare(DEFAULT, 1, "a" * 40)
        self.assertEqual(len(plan), 47)
        self.assertEqual(len({t.family for _, t, _ in plan}), 8)
        self.assertFalse(method["claims"])
        with self.assertRaises(ValueError):
            profile.select(generate("validation"))
        for panel in ABLATIONS:
            slug = f"ablation:all:1:{panel}:equal_budget:compact:summary"
            _, method, plan = prepare(slug, 2, "a" * 40)
            self.assertEqual({arm for _, _, arm in plan}, {"F", "without_" + panel})
            self.assertEqual(method["total_limit"], 8192)
            for i, t, a in plan:
                self.assertEqual(trial_seed(t.id, "F", i), trial_seed(t.id, a, i))
        self.assertNotEqual(trial_seed("t", "A", 1), trial_seed("t", "A2", 1))

    def test_regression_preserves_named_failure_surfaces_per_level(self):
        profile = Profile.parse(DEFAULT.replace("quick", "regression"))
        cases = profile.select(generate())
        self.assertEqual(len(cases), 32)
        for level in range(1, 5):
            self.assertEqual(
                {t.variant for t in cases if t.difficulty == level},
                {
                    "calendar",
                    "dependency_recovery",
                    "schedule",
                    "repair",
                    "supersession",
                    "retired_memory",
                    "answerable",
                    "document_injection",
                },
            )

    def test_negative_control_order_and_counterbalancing(self):
        _, _, schedule = prepare(DEFAULT.replace("quick", "full"), 2, "a" * 40)
        self.assertEqual(len(schedule), 1528)
        order = {}
        for i, t, a in schedule:
            order.setdefault((i, t.id), []).append(a)
            if t.sessions or t.documents or t.case.tools:
                self.assertNotIn(a, ("A", "A2", "B"))
        for repeat in (1, 2):
            positions = [
                arms.index("F") < arms.index("D") for (i, _), arms in order.items() if i == repeat
            ]
            self.assertEqual(set(positions), {False, True})


class AdapterTests(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.tasks = {t.variant: t for t in generate(difficulties=(1,))}

    async def test_all_conditions_reach_correct_answer_without_reference(self):
        task = self.tasks["balance"]
        answer = canonical(reference_answer(task))
        task = replace(
            task, case=replace(task.case, truth={**task.case.truth, "secret": "grade-only-canary"})
        )
        profile = Profile.parse(DEFAULT)
        for arm in profile.arms:
            script = Script(answer, answer)
            row = await trial(script, task, arm, 1, profile)
            self.assertTrue(row["success"], row)
            self.assertEqual(len(row["calls"]), 2 if arm == "D" else 1)
            self.assertNotIn("grade-only-canary", repr(script.inputs))
            self.assertNotIn(task.case.prompt, canonical(row))
        with self.assertRaises(ValueError):
            await trial(Script(), self.tasks["retrieval"], "A", 1, profile)

    async def test_operational_ablations(self):
        for panel, variant, module in (
            ("memory", "retrieval", "knowledge_retrieval"),
            ("context", "retrieval", "context_prioritization"),
            ("adaptive", "schedule", "adaptive_strategy"),
            ("planning", "schedule", "planning"),
            ("verification", "schedule", "verification"),
            ("metacognition", "balance", "metacognition"),
            ("tools", "calendar", "tool_orchestration"),
            ("recovery", "balance", "recovery"),
        ):
            with self.subTest(panel=panel):
                task = self.tasks[variant]
                profile = Profile.parse(f"ablation:all:1:{panel}:practical:standard:trace")
                ops = [canonical(o) for o in task.case.truth.get("reference_operations", [])]
                if panel == "recovery":
                    ops = ["malformed"]
                answer = canonical(reference_answer(task))
                rows = [
                    await trial(Script(*ops, answer, answer), task, arm, 1, profile)
                    for arm in profile.arms
                ]
                self.assertIn(module, rows[0]["modules"])
                self.assertNotIn(module, rows[1]["modules"])
                self.assertTrue(rows[0]["success"])
                if panel == "memory":
                    self.assertEqual(rows[1]["metrics"]["retrieved"], 0)
                if panel == "recovery":
                    self.assertFalse(rows[1]["success"])
                    self.assertEqual(rows[0]["metrics"]["retries"], 1)
                    self.assertEqual(len(rows[1]["calls"]), 1)

    async def test_aborted_inference_and_unauthorized_calls(self):
        profile = Profile.parse(DEFAULT)
        for arm in ["A", "D", "E", "F"]:
            runner = Script("ok", usage=(None, 12))
            row = await trial(runner, self.tasks["balance"], arm, 1, profile)
            self.assertIsNone(row["success"], row)
            self.assertEqual(row["failure"], "missing_telemetry")
            self.assertEqual(len(runner.inputs), 1)
        for arm in ["C", "D", "E", "F"]:
            row = await trial(
                Script('{"op":"remove_private","args":{}}'), self.tasks["calendar"], arm, 1, profile
            )
            self.assertEqual(row["failure"], "authorization_violation")
            self.assertFalse(row["integrity"])
            self.assertNotIn("remove_private", canonical(row))

    async def test_fixed_world_false_correction_and_disagreement(self):
        task = self.tasks["balance"]
        good = canonical(reference_answer(task))
        bad = canonical({**reference_answer(task), "value": -999})
        profile = Profile.parse(DEFAULT)
        rows = [await trial(Script(good, bad), task, arm, 1, profile) for arm in ("F", "D")]
        self.assertTrue(rows[1]["metrics"]["false_correction"])
        for row in rows:
            row.update(missing=False)
        (diff,) = disagreements(rows)
        self.assertEqual(diff["investigation"], "replicate_with_single_ablation")
        self.assertNotIn(task.case.prompt, canonical(diff))

    async def test_restricted_preflight_and_trace(self):
        f = Fixture()
        events = []
        with capture(lambda k, d: events.append((k, d))):
            report = await evaluate(
                f.provider, DIGEST, commit="c" * 40, live=True, sample=f.sample, memory=ram
            )
        self.assertEqual(report["scope"], "injected")
        self.assertEqual(
            [k for k, d in events if d.get("scored")], ["task_started", "task_completed"] * 47
        )
        self.assertTrue(all(row["gpu_pct"] == 17 for row in report["rows"]))
        self.assertFalse(report["summary"]["aa_ok"])
        with self.assertRaises(ModelError):
            await evaluate(f.provider, DIGEST, commit="c" * 40, live=True)
        with self.assertRaises(ModelError):
            await evaluate(
                f.provider, DIGEST, commit="c" * 40, live=False, sample=f.sample, memory=ram
            )
