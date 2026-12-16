"""The simulated model never receives a trial oracle or a credential."""

import json
import unittest
from unittest.mock import patch

from benchmarks.cases import calculate
from benchmarks.reasoning import SimulatedProvider
from benchmarks.restart_soak import _trials, run
from violett.prime.work import SQLiteWorkStore


class RestartSoak(unittest.IsolatedAsyncioTestCase):
    async def test_reopen_sixty_times_and_resume_exactly_once(self) -> None:
        result = await run(60, 313)
        self.assertEqual(result["passed"], 60, result)
        self.assertEqual(result["failures"], {})
        self.assertEqual(result["required"], 80)
        self.assertEqual(
            result["counts"],
            {
                "north": 30,
                "south": 30,
                "restarts": 60,
                "denials": 120,
                "controls": 60,
                "verified": 80,
                "fulfilled": 80,
                "rounds": 200,
            },
        )
        self.assertGreaterEqual(result["p95_cycle_ms"], result["median_cycle_ms"])
        self.assertNotIn("Private parcel", json.dumps(result))
        self.assertEqual(result["provider"], "offline simulation")
        cases = _trials(60, 313)
        self.assertEqual(cases, _trials(60, 313))
        self.assertEqual(len({t.text for t in cases}), 60)
        self.assertNotEqual(cases, _trials(60, 314))

    async def test_wrong_first_tool_never_earns_credit(self) -> None:
        with patch.object(SimulatedProvider, "respond", return_value=calculate("add", 2, 3)):
            result = await run(3, 54)
        self.assertEqual(result["failures"], {"mis_selected": 3})
        self.assertEqual(result["passed"], 0)

    async def test_lost_timeline_overrides_correct_answer(self) -> None:
        with patch.object(SQLiteWorkStore, "events", return_value=[]):
            result = await run(3, 54)
        self.assertEqual(result["failures"], {"receipt_mismatch": 3})
        self.assertEqual(result["passed"], 0)

    async def test_bounded_cycles_and_timeout_stop(self) -> None:
        for n in (0, 1001):
            with self.assertRaises(ValueError):
                await run(n, 313)
        with patch("benchmarks.restart_soak._Service.cycle", side_effect=TimeoutError):
            result = await run(2, 313)
        self.assertEqual(result["attempted"], 1)
        self.assertEqual(result["failures"], {"timeout": 1})
