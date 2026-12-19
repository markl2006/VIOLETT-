"""Session, evidence and grading boundaries for the disposable cognition fixture."""

import json
import unittest
from dataclasses import replace
from unittest.mock import patch

from violett.prime.access import TestSessions, provision
from violett.prime.actions import ActionGateway, Grant, Operation
from violett.prime.builtins import project_tools

from benchmarks import longitudinal


class LongitudinalTests(unittest.IsolatedAsyncioTestCase):
    async def test_fresh_runs_reopen_only_their_own_boards_then_reset(self):
        roots = []
        issued = []
        issue = TestSessions.issue

        def open_root(base, sessions):
            roots.append(base)
            return provision(base, sessions)

        def issue_key(sessions, uid):
            key = issue(sessions, uid)
            issued.append((sessions, key))
            return key

        with (
            patch.object(longitudinal, "provision", open_root),
            patch.object(TestSessions, "issue", issue_key),
        ):
            first = await longitudinal.run()
            second = await longitudinal.run()

        self.assertEqual(first, second)
        self.assertEqual(first["source"], "fixture")
        self.assertEqual(first["clock"], "simulated_knowledge_time")
        self.assertEqual(first["sessions"], 3)
        self.assertEqual(roots, [roots[0]] * 3 + [roots[3]] * 3)
        self.assertNotEqual(roots[0], roots[3])
        self.assertEqual(len({sessions for sessions, _ in issued}), 6)
        report = json.dumps(first)
        for root in set(roots):
            self.assertFalse(root.exists())
            self.assertNotIn(str(root), report)
        for sessions, key in issued:
            with self.assertRaises(PermissionError):
                sessions.authenticate(key)
            self.assertFalse(key in report)

    async def test_exception_cleans_up_disposable_state(self):
        with (
            patch.object(longitudinal, "provision", wraps=provision) as created,
            patch.object(longitudinal, "_observe", side_effect=RuntimeError("interrupted")),
            self.assertRaisesRegex(RuntimeError, "interrupted"),
        ):
            await longitudinal.run()
        self.assertFalse(created.call_args.args[0].exists())

    async def test_corrected_expired_and_persona_scoped_evidence(self):
        result = await longitudinal.run()
        self.assertEqual(
            result["summary"],
            {
                "captured": 14,
                "runtime_successes": 14,
                "evaluated": 13,
                "passed": 13,
                "pending_reviews": 1,
                "approval_requests": 0,
                "repairs": 1,
            },
        )
        rows = {(r["virtual_day"], r["task"]): r for r in result["rows"]}
        for day in (0, 1, 7):
            self.assertTrue(rows[day, "preference"]["checks"]["withheld"])
            self.assertTrue(rows[day, "venue"]["checks"]["attribution"])
        for day in (1, 7):
            self.assertTrue(rows[day, "venue"]["checks"]["withheld"])
        self.assertEqual(rows[1, "isolation"]["persona"], "b")
        self.assertTrue(rows[1, "isolation"]["checks"]["withheld"])
        self.assertTrue(rows[1, "association"]["checks"]["attribution"])
        self.assertTrue(rows[0, "temporary"]["checks"]["attribution"])
        self.assertTrue(rows[7, "temporary"]["checks"]["withheld"])
        self.assertTrue(rows[7, "plan"]["checks"]["plan"])
        self.assertEqual(rows[7, "plan"]["verified_calls"], 2)
        self.assertTrue(rows[7, "procedure"]["checks"]["reviewed_method"])
        self.assertEqual(rows[7, "repair"]["repairs"], 1)
        conversation = rows[7, "conversation"]
        self.assertIsNone(conversation["passed"])
        self.assertNotIn("checks", conversation)
        self.assertEqual(
            conversation["review"]["ratings"],
            dict.fromkeys(("relevance", "brevity", "appropriateness", "uncertainty")),
        )

    async def test_stale_answer_is_a_completed_miss(self):
        respond = longitudinal.ProbeModel.respond

        def stale(prompt):
            if prompt.text == "Which rehearsal room?":
                return "The rehearsal room is Alder."
            return respond(prompt)

        with patch.object(longitudinal.ProbeModel, "respond", staticmethod(stale)):
            report = await longitudinal.run()
        venues = [r for r in report["rows"] if r["task"] == "venue"]
        self.assertEqual([r["passed"] for r in venues], [True, False, False])
        self.assertFalse(venues[-1]["checks"]["withheld"])
        self.assertEqual(report["summary"]["runtime_successes"], 14)
        self.assertEqual(report["summary"]["passed"], 11)

    async def test_required_intervention_stops_before_calculation(self):
        def gated(accounts, memory, store):
            calculator = next(t for t in project_tools(memory, store) if t.name == "calculate")
            gated_tool = replace(calculator, operation=Operation.EXECUTE)
            return ActionGateway((gated_tool,), {uid: (Grant("calculate"),) for uid in accounts})

        with patch.object(longitudinal, "project_gateway", gated):
            report = await longitudinal.run()
        waiting = [r for r in report["rows"] if r["approval_requested"]]
        self.assertEqual([r["task"] for r in waiting], ["plan", "procedure", "repair"])
        for row in waiting:
            self.assertEqual(row["verified_calls"], 0)
            self.assertIsNone(row["passed"])
        self.assertEqual(report["summary"]["approval_requests"], 3)
        self.assertEqual(report["summary"]["evaluated"], 10)
