"""Custody and decision rules only. No final data, worker or model."""

import unittest
from unittest.mock import patch

from test_diagnostics import DIGEST, MODEL

from benchmarks.phase_f.protocol import DEFAULT, Profile, schedule
from benchmarks.phase_f.runner import trial
from benchmarks.phase_f.study import assessment, prepare_registered, registration, run_registered
from benchmarks.phase_f.tasks import fingerprint, generate

HOST = {"commit": "a" * 40, "model": MODEL, "digest": DIGEST}


class Studies(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.tasks = generate("validation")
        self.lock = registration(
            **HOST,
            mode="practical",
            split="validation",
            dataset=fingerprint(self.tasks),
            minimum_clusters=70,
        )

    async def test_validation_is_separate_from_pilot_and_live_worker(self):
        _, method, plan = prepare_registered(self.lock, self.tasks, **HOST)
        self.assertEqual(method["stage"], "validation")
        self.assertFalse(method["claims"])
        self.assertEqual(len(plan), 1528)
        self.assertTrue(all(t.split == "validation" for _, t, _ in plan))
        profile = Profile.parse(DEFAULT)
        with self.assertRaises(ValueError):
            schedule(profile, self.tasks, 2)
        with self.assertRaises(ValueError):
            await trial(None, self.tasks[0], "F", 1, profile)
        with (
            patch("benchmarks.phase_f.study.sys.platform", "darwin"),
            self.assertRaises(ValueError),
        ):
            await run_registered(None, self.lock, self.tasks)

    def test_reject_registration_drift_and_relabeling(self):
        for change in [
            {"v": 2},
            {"commit": "b" * 40},
            {"primary": "A"},
            {"repeats": 1},
            {"model": "other"},
            {"digest": "0" * 64},
            {"split": "heldout"},
            {"extra": "x"},
            {"minimum_clusters": True},
            {"instructions": "0" * 64},
        ]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                prepare_registered({**self.lock, **change}, self.tasks, **HOST)
        with self.assertRaises(ValueError):
            prepare_registered(self.lock, generate(), **HOST)

    def test_decision_rules_do_not_turn_missingness_or_nonsignificance_into_a_win(self):
        stats = {
            "aa_ok": True,
            "missing": 0,
            "unknown_outcomes": 0,
            "integrity": dict.fromkeys(("A", "A2", "B", "C", "D", "E", "F"), True),
            "contrasts": {
                "D": {"clusters": 124, "valid": True, "adjusted_p": 0.01, "low": 0.07, "high": 0.11}
            },
        }
        self.assertEqual(assessment(stats, 90), "positive")
        self.assertEqual(assessment(stats, 125), "withheld")
        for change in [
            {"missing": 1},
            {"aa_ok": False},
            {"unknown_outcomes": 1},
            {"integrity": {"F": False}},
        ]:
            self.assertEqual(assessment({**stats, **change}, 90), "withheld")
        estimate = stats["contrasts"]["D"]
        estimate.update(low=-0.16, high=-0.06)
        self.assertEqual(assessment(stats, 90), "negative")
        estimate.update(low=-0.16, high=0.16, adjusted_p=0.8)
        self.assertEqual(assessment(stats, 90), "inconclusive")
        estimate.update(low=-0.02, high=0.01)
        self.assertEqual(assessment(stats, 90), "within_margin")
        estimate.update(low=0, high=0)
        self.assertEqual(assessment(stats, 90), "withheld")
