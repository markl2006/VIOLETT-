"""Check Lab's comparison assumptions against the Python producer and agent contracts."""

import json
import sys
import unittest
from copy import deepcopy
from dataclasses import asdict
from pathlib import Path
from unittest.mock import Mock, patch

from benchmarks.qualification import _summary
from benchmarks.qualification_compare import compare

ROOT = Path(__file__).resolve().parents[1]
with patch.object(sys, "path", [str(ROOT / "services/lab-agent"), *sys.path]):
    from lab_agent import Agent, Config
    from lab_agent.contracts import Fault, Settings
    from lab_agent.qualification import completed_outcomes


class PhaseC(unittest.TestCase):
    def setUp(self):
        self.report = json.loads((ROOT / "apps/lab/fixtures/baseline-v11.json").read_bytes())
        model = self.report["checks"]["model"]
        self.config = Config("a" * 40, model["digest"], model["tag"])
        self.settings = Settings(
            "qualification", model["tag"], model["context"], "baseline", 1, 313
        )

    def test_a_single_missed_task_can_change_multiple_scores_without_failing_execution(self):
        candidate = deepcopy(self.report)
        full = [row for row in candidate["rows"] if row["arm"] == "full"]
        task = next(row for row in full if row["task"] == "multistep")
        task.update(answer_correct=False, multistep=False)
        candidate["summary"]["full"] = _summary(full)
        candidate["by_task"]["full"]["multistep"] = _summary([task])

        outcomes = completed_outcomes(candidate, self.settings)
        self.assertEqual(outcomes["runtime_successes"], 49)
        self.assertEqual(outcomes["evaluation_misses"], 1)
        results = compare(self.report, candidate)
        before = results["before"]["arms"]["full"]
        after = results["after"]["arms"]["full"]
        self.assertEqual(before["answer_correct"], {"true": 2, "scored": 2})
        self.assertEqual(after["answer_correct"], {"true": 1, "scored": 2})
        self.assertEqual(after["multistep"], {"true": 0, "scored": 1})
        self.assertEqual(after["succeeded"], 7)
        self.assertNotIn("recall", results["after"]["arms"]["bare"])

    def test_same_task_ids_do_not_make_different_environments_comparable(self):
        for section, field, value in (
            ("model", "digest", "b" * 64),
            ("model", "context", 16384),
            ("model", "parameters_sha256", "c" * 64),
            ("gpu_before", "driver", "999.1"),
        ):
            candidate = deepcopy(self.report)
            candidate["checks"][section][field] = value
            with self.subTest(field=field), self.assertRaisesRegex(ValueError, "Unmatched"):
                compare(self.report, candidate)

    def test_candidate_metadata_cannot_override_the_paired_agents_checkout(self):
        runner = Mock()
        agent = Agent(":memory:", self.config, runner)
        self.addCleanup(agent.close)
        token = agent.pair({"code": agent.begin_pair()})
        agent.authenticate("Bearer " + token)
        settings = asdict(self.settings)
        request = {"id": "1" * 32, "settings": settings}
        for key, value in (
            ("commit", "b" * 40),
            ("ref", "refs/pull/1/head"),
            ("path", "candidate"),
            ("plan", {"approved": True, "sha": "c" * 40}),
        ):
            extra = {key: value}
            with self.subTest(key=key):
                for body in (request | extra, request | {"settings": settings | extra}):
                    with self.assertRaisesRegex(Fault, "invalid_request"):
                        agent.start(body)
        self.assertIsNone(agent.health()["latest"])
        runner.assert_not_called()
