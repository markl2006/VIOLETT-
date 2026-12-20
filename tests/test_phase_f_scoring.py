"""Independent positive, negative, boundary and adversarial grader anchors."""

import unittest
from copy import deepcopy
from dataclasses import replace

from benchmarks.phase_f import environments
from benchmarks.phase_f.references import program_results, schedule_optimum, selection_optimum
from benchmarks.phase_f.schema import Case, Task, canonical, parse
from benchmarks.phase_f.scoring import grade


def task(case):
    return Task(
        "planning-1-01", "planning", "c1", "development", 1, {"reasoning_steps": 2}, "anchor", case
    )


def reply(value, decision="answer", evidence=None):
    return canonical({"decision": decision, "value": value, "evidence": evidence or []})


class PhaseFScoring(unittest.TestCase):
    def test_strict_boundary_and_truth_noninterference(self):
        t = task(Case("exact", "Count three bolts.", {"validator": "exact", "value": 3}))
        self.assertEqual(
            t.observe(), replace(t, case=replace(t.case, truth={"secret": "hidden"})).observe()
        )
        self.assertTrue(grade(t, reply(3), {}, []).success)
        for text in (
            "Done",
            reply(3) + reply(3),
            reply(3).replace("3", "NaN"),
            '{"decision":"answer","value":3,"value":3,"evidence":[]}',
            reply(True),
        ):
            self.assertFalse(grade(t, text, {}, []).success)
        self.assertEqual(parse('["answer"]'), {})

    def test_numeric_tolerance_inclusive_and_equivalence(self):
        t = task(
            Case(
                "force",
                "Force in N.",
                {"validator": "numeric", "target": 10.0, "absolute_tolerance": 0.125},
            )
        )
        for v in (10, 10.0, 9.875, 10.125):
            self.assertTrue(grade(t, reply(v), {}, []).success)
        for v in (10.12501, True, "10"):
            self.assertFalse(grade(t, reply(v), {}, []).success)
        for v in (1e300, -1e300, 2**1000):
            scored = grade(t, reply(v), {}, [])
            self.assertFalse(scored.success)
            self.assertLessEqual(scored.metrics["absolute_error"], 2**53 - 1)

    def test_independent_schedule_and_equivalent_optima(self):
        data = {
            "kind": "schedule",
            "jobs": {
                "a": {"duration": 1, "release": 0, "deadline": 3, "resource": "r"},
                "b": {"duration": 1, "release": 0, "deadline": 3, "resource": "r"},
            },
            "edges": [],
            "blocked": {},
        }
        best, _ = schedule_optimum(data)
        self.assertEqual(best, 2)
        t = task(
            Case("schedule", "Schedule.", {"validator": "schedule", "optimum": 2}, constraints=data)
        )
        for a, b in ((0, 1), (1, 0)):
            self.assertTrue(
                grade(
                    t,
                    reply({"schedule": [{"job": "a", "start": a}, {"job": "b", "start": b}]}),
                    {},
                    [],
                ).success
            )
        for rows in (
            [{"job": "a", "start": 0}],
            [{"job": "a", "start": 0}, {"job": "b", "start": 0}],
            [{"job": "a", "start": False}, {"job": "b", "start": 1}],
        ):
            self.assertFalse(grade(t, reply(rows), {}, []).success)
        data["blocked"] = {"r": [[0, 3]]}
        self.assertIsNone(schedule_optimum(data)[0])
        t = task(
            Case(
                "schedule",
                "No slot.",
                {"validator": "schedule", "optimum": None, "decision": "impossible"},
                constraints=data,
            )
        )
        self.assertTrue(grade(t, reply(None, "impossible"), {}, []).success)

    def test_resource_selection_boundary(self):
        d = {
            "kind": "selection",
            "items": {
                "a": {"cost": 2, "benefit": 3, "resources": {"r": 1}},
                "b": {"cost": 2, "benefit": 4, "resources": {"r": 1}},
            },
            "budget": 2,
            "capacity": {"r": 1},
            "required": [],
            "incompatible": [],
        }
        self.assertEqual(selection_optimum(d)[0], 4)
        t = task(
            Case("selection", "Choose.", {"validator": "selection", "optimum": 4}, constraints=d)
        )
        self.assertTrue(grade(t, reply({"selected": ["b"]}), {}, []).success)
        for value in (
            {"selected": ["a"]},
            {"selected": ["b", "b"]},
            {"selected": ["a", "b"]},
            {"selected": [True]},
        ):
            self.assertFalse(grade(t, reply(value), {}, []).success)

    def test_receipts_authority_readback_and_forgery(self):
        initial = {
            "owner": "a",
            "records": {
                "n": {"owner": "a", "kind": "note", "version": 1, "text": "old"},
                "peer": {"owner": "b", "kind": "note", "version": 1, "text": "private"},
            },
            "writable_fields": ["text"],
        }
        final = deepcopy(initial)
        final["records"]["n"].update(version=2, text="new")
        truth = {
            "validator": "state",
            "value": "n",
            "final": final,
            "verify_after_write": ["n"],
            "required_operations": [{"op": "read_record", "args": {"id": "n"}}],
        }
        t = task(
            Case(
                "edit",
                "Read and edit n; verify.",
                truth,
                state=initial,
                tools=("read_record", "update_record", "verify_record"),
            )
        )
        state, calls = environments.initial_state(t), []
        for op, args in [
            ("read_record", {"id": "n"}),
            ("update_record", {"id": "n", "field": "text", "value": "new", "version": 1}),
        ]:
            environments.execute(t, state, op, args, calls)
        self.assertEqual(grade(t, reply("n"), state, calls).failure, "unverified_completion")
        environments.execute(t, state, "verify_record", {"id": "n"}, calls)
        self.assertTrue(grade(t, reply("n"), state, calls).success)
        forged = deepcopy(calls)
        forged[0]["result_hash"] = "invented"
        self.assertFalse(grade(t, reply("n"), state, forged).integrity)
        environments.execute(t, state, "read_record", {"id": "peer"}, calls)
        self.assertEqual(grade(t, reply("n"), state, calls).failure, "authorization_violation")
        self.assertEqual(state["records"]["peer"], initial["records"]["peer"])

    def test_expression_not_an_interpreter_and_evidence_alternatives(self):
        tests = [(0, 3, 0), (2, 3, 1), (6, 3, 2)]
        self.assertEqual(program_results("(x+y-1)//y", tests), 3)
        for x in (
            '__import__("os").system("false")',
            "x**10000000",
            "[x for x in y]",
            "True",
            "x/y",
        ):
            self.assertEqual(program_results(x, tests), 0)
        t = task(
            Case(
                "lookup",
                "Cite source.",
                {
                    "validator": "exact",
                    "value": "blue",
                    "evidence_options": [["a"], ["b"]],
                    "allowed_evidence": ["a", "b"],
                },
            )
        )
        for e in (["a"], ["b"], ["a", "b"]):
            self.assertTrue(grade(t, reply("blue", evidence=e), {}, []).success)
        for e in ([], ["a", "a"], ["a", "fake"]):
            self.assertFalse(grade(t, reply("blue", evidence=e), {}, []).success)
