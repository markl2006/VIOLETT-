import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from benchmarks.autonomous import demonstrate, publish, replay
from benchmarks.experiments import read


@unittest.skipUnless(sys.platform in {"linux", "darwin"}, "Needs a supported isolation profile")
class AutonomousDemoTests(unittest.IsolatedAsyncioTestCase):
    async def test_actual_sandbox_owner_gate_restart_and_replay(self) -> None:
        directory = Path(self.enterContext(TemporaryDirectory()))
        report = await demonstrate(263, "verified_first")
        key = publish(directory, report)
        original = read(directory, key)
        reproduced = await replay(directory, key)
        self.assertEqual(reproduced["evaluation"], original["report"]["evaluation"])
        self.assertEqual(reproduced["cost"]["worker_calls"], 3)
        self.assertEqual(reproduced["cost"]["model_rounds"], 0)
        self.assertEqual(reproduced["review"], "pending")
        self.assertEqual(reproduced["trace"][-1]["name"], "learned")
        self.assertNotIn("credential", str(original))
        report["trace"][-1]["data"]["proposal"]["deployment_permitted"] = True
        with self.assertRaises(ValueError):
            await replay(directory, publish(directory, report))

    async def test_unchanged_ranker_and_ablation(self) -> None:
        for candidate, reason in (
            ("null", "no_improvement"),
            ("lexical_only", "control_regression"),
        ):
            report = await demonstrate(263, candidate)
            self.assertEqual(report["stop"], reason)
            self.assertEqual(report["review"], "archived")
            self.assertEqual(report["cost"]["worker_calls"], 3)
