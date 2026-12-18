import json
import unittest
from pathlib import Path

from benchmarks.landscape_catalog import PLANNED, Plan, catalog
from benchmarks.standardized import load


class CatalogTests(unittest.TestCase):
    def test_desktop_matches_verified_prompts_without_releasing_labels(self):
        path = Path(__file__).resolve().parents[1] / "apps/lab/fixtures/smoke-catalog.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(catalog(), data)
        for suite in data["suites"].values():
            for task in suite["tasks"]:
                self.assertEqual(set(task), {"task", "prompt", "category"})

    def test_plans_are_disabled(self):
        with self.assertRaises(ValueError):
            Plan("example", "review", "pending", "")
        for plan in PLANNED:
            with self.assertRaises(ValueError):
                load(plan.name)
