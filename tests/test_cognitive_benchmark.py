"""Regression gates for controlled component comparisons. No inference server."""

import unittest

from benchmarks.cognitive import ARMS, dataset_digest, evaluate, summarize
from benchmarks.cognitive_cases import probes


class AblationTests(unittest.IsolatedAsyncioTestCase):
    def test_distinct_tasks_and_dataset_fingerprints(self):
        fixed, held = (probes(split, 83) for split in (False, True))
        self.assertEqual(len({p.track for p in fixed}), 12)
        self.assertEqual({p.track for p in fixed}, {p.track for p in held})
        self.assertFalse({p.request.text for p in fixed} & {p.request.text for p in held})
        self.assertNotEqual(dataset_digest(83), dataset_digest(84))
        self.assertEqual(dataset_digest(83), dataset_digest(83))

    async def test_same_provider_uses_only_components_enabled_for_the_arm(self):
        rows = {arm.name: await evaluate(arm, 83) for arm in ARMS}
        full = summarize(rows["full"])
        self.assertEqual(full["passed"], 24)
        self.assertEqual(full["source_recall"], 1)
        self.assertEqual(full["invalid_calls"], 0)
        for arm, track in (
            ("prime", "repair"),
            ("lexical", "recall"),
            ("no_graph", "association"),
            ("adaptive", "procedure"),
            ("memory", "efficiency"),
        ):
            failures = [r for r in rows[arm] if r.track == track and r.failures]
            self.assertEqual(len(failures), 2, (arm, track))
        for name, scores in rows.items():
            self.assertFalse(any("obsolete or private data" in s.failures for s in scores), name)
