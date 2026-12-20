"""Oracle-scripted SOFTWARE controls, never evidence of live model intelligence."""

import unittest

from test_phase_e_runner import Script

from benchmarks.phase_f.protocol import Profile
from benchmarks.phase_f.runner import trial
from benchmarks.phase_f.schema import canonical
from benchmarks.phase_f.tasks import generate, reference_answer


class ScriptedWorkload(unittest.IsolatedAsyncioTestCase):
    async def test_every_development_task_reachable_through_baseline_and_full(self):
        profile = Profile.parse("full:all:0:strong:practical:standard:trace")
        for task in generate():
            final = canonical(reference_answer(task))
            operations = [canonical(o) for o in task.case.truth.get("reference_operations", [])]
            for arm in ("C", "F"):
                with self.subTest(task=task.id, arm=arm):
                    row = await trial(Script(*operations, *([final] * 8)), task, arm, 1, profile)
                    self.assertTrue(
                        row["success"], {k: row[k] for k in ("task", "arm", "failure", "metrics")}
                    )
                    self.assertTrue(row["integrity"])
                    self.assertLessEqual(len(row["calls"]), 6)
                    self.assertNotIn("reference_expression", canonical(row))
                    if task.sessions or task.documents:
                        self.assertEqual(
                            row["metrics"]["retrieval_hits"],
                            len(task.case.truth.get("evidence", [])),
                        )
                        self.assertGreater(row["metrics"]["persistence_reopens"], 0)
                    if task.variant == "autonomous_selection":
                        self.assertTrue(row["metrics"]["autonomous_selection"])
                        self.assertGreater(row["metrics"]["not_selected"], 0)
                        self.assertGreater(row["metrics"]["unauthorized"], 0)
