"""Bounded simulated service life. Includes one real, ungraceful child exit."""

import asyncio
import unittest

from benchmarks.lifecycle import exercise


class LifecycleTests(unittest.IsolatedAsyncioTestCase):
    async def test_restart_recovers_receipts_and_never_reissues_an_uncertain_effect(self):
        async with asyncio.timeout(45):
            report = await exercise()
        self.assertEqual(report["simulated_hours"], 72)
        self.assertEqual((report["idle_wakes"], report["idle_model_rounds"]), (24, 0))
        # One foreground pause and one crash consume the two remaining reservations.
        self.assertEqual((report["reservations"], report["receipts"]), (5, 3))
        self.assertEqual(report["exhausted_goal_calls"], 1)
        self.assertEqual(report["unacknowledged_effects"], 1)
