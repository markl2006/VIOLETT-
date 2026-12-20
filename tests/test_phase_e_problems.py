"""Independent arithmetic witnesses, scheduling controls, and invalid model replies."""

import json
import math
import random
import unittest
from itertools import product

from benchmarks.phase_e.problems import cases, score
from benchmarks.phase_e.schema import Case


def grade(case, value, decision="answer"):
    return score(case, {"decision": decision, "value": value, "evidence": []}, {}, [])


class Problems(unittest.TestCase):
    def test_deterministic(self):
        for family in "CD":
            a = cases(family, random.Random(5), "development")
            self.assertEqual(len(a), 10)
            self.assertEqual(a, cases(family, random.Random(5), "development"))
            self.assertNotEqual(a, cases(family, random.Random(6), "development"))
            self.assertNotEqual(a, cases(family, random.Random(5), "validation"))
            for case in a:
                self.assertFalse(case.tools)
                self.assertFalse(grade(case, None).success)
                self.assertFalse(score(case, {}, {}, []).success)

    def test_hand_solved_plan(self):
        task = Case(
            "schedule",
            "",
            {
                "jobs": {"a": [1, 0, 4, "red"], "b": [2, 0, 4, "red"], "c": [1, 1, 4, "blue"]},
                "edges": [("a", "c")],
                "optimum": 3,
            },
        )
        plan = {"a": 0, "b": 1, "c": 1}
        self.assertTrue(grade(task, plan).success)
        for invalid in ({"b": 1}, None, [], True, "9", 10**300):
            self.assertFalse(grade(task, invalid).success)
        for bad_start in (False, None, 1.5, -1, 2, 4):
            self.assertFalse(grade(task, dict(plan, a=bad_start)).success)
        suboptimal = grade(task, dict(plan, b=2))
        self.assertFalse(suboptimal.success)
        self.assertTrue(suboptimal.metrics["feasible"])
        self.assertEqual(suboptimal.metrics["objective_ratio"], 0.75)
        self.assertFalse(grade(task, None, "impossible").success)

    def test_solve_visible_prompts_without_hidden_data(self):
        for split in ("development", "validation"):
            impossible = 0
            for case in cases("C", random.Random(17), split):
                text, _, data = case.prompt.partition("{")
                table = json.loads("{" + data)
                jobs = table["jobs"]
                if "Change request" in text:
                    name, _, _, _, _, finish = text.split(": ")[-1].split()
                    jobs[name][2] = int(finish.rstrip("."))
                options = []
                for starts in product(range(10), repeat=3):
                    plan = dict(zip(jobs, starts, strict=True))
                    end = {k: t + jobs[k][0] for k, t in plan.items()}
                    if any(plan[k] < r or end[k] > d for k, (_, r, d, _) in jobs.items()):
                        continue
                    if any(end[a] > plan[b] for a, b in table["edges"]):
                        continue
                    if any(
                        a != b
                        and jobs[a][3] == jobs[b][3]
                        and max(plan[a], plan[b]) < min(end[a], end[b])
                        for a, b in product(jobs, repeat=2)
                    ):
                        continue
                    options.append((max(end.values()), plan))
                if options:
                    self.assertTrue(grade(case, min(options, key=lambda row: row[0])[1]).success)
                else:
                    self.assertTrue(grade(case, None, "impossible").success)
                    impossible += 1
            self.assertEqual(impossible, 3)

    def test_hand_checked_engineering(self):
        prompts = cases("D", random.Random(19), "development")
        # 4 kN/19 mm²; 4 * 19 * 10 / .06; 4 * .19; 4000/60; (4+38+6)*5.
        for case, value in zip(prompts[:5], (210.53, 12666.67, 0.76, 66.67, 240), strict=True):
            self.assertTrue(grade(case, value).success)
            self.assertFalse(grade(case, value + 0.01).success)
            for bad in (math.inf, math.nan, True, 10**1000, {}, [value], str(value)):
                self.assertFalse(grade(case, bad).success)
        for case, field in zip(prompts[5:7], ("mass", "area"), strict=True):
            self.assertTrue(grade(case, field, "clarify").success)
            self.assertFalse(grade(case, field).success)
            self.assertFalse(grade(case, None, "clarify").success)
        for case, expr in zip(
            prompts[7:], ("(x+y-1)//y*12", "(x-y)*(x-y)*5", "x*(x+1)//2*y*20"), strict=True
        ):
            self.assertTrue(grade(case, expr).success)
            self.assertNotIn(expr, case.prompt)
            self.assertNotIn("tests", case.prompt)
            for bad in (
                None,
                "",
                [],
                "x//y",
                "x/0",
                "x//0",
                "__import__('os')",
                "x**999",
                "x*100*100*100*100",
                "x+" * 65 + "y",
                "x(y)",
                "x.x",
            ):
                self.assertFalse(grade(case, bad).success)

    def test_other_expressions(self):
        prompts = cases("D", random.Random(9), "validation")
        for case, expr in zip(prompts[7:], ("x%y*16", "x*(x-1)*y//2*11", "(-x)%y*15"), strict=True):
            self.assertTrue(grade(case, expr).success)
