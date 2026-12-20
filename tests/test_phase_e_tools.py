"""Known solutions and adversarial controls for the synthetic tool suite."""

import unittest
from copy import deepcopy
from random import Random

from benchmarks.phase_e.tools import cases, execute, score


def _answer(case):
    return {"decision": case.truth["decision"], "value": case.truth["value"], "evidence": []}


def _solve(case):
    state, calls = deepcopy(case.state), []
    target = case.truth["target"]

    def run(op, **args):
        return execute(case, state, op, args, calls)

    match case.kind:
        case "reschedule" | "no_slot":
            run("calendar")
            if case.kind == "reschedule":
                run("move", id=target, hour=case.truth["value"])
        case "read_only" | "edit_note":
            note = run("note", id=target)["result"]
            if case.kind == "edit_note":
                old = note.splitlines()[1]
                new = case.truth["final"]["notes"][target].splitlines()[1]
                run("replace", id=target, old=old, new=new)
        case "find_archive":
            for key in run("search", term=case.truth["term"])["result"]:
                run("read", id=key)
            run("archive", id=target)
        case "dependent":
            run("finish", id=state["tasks"][target]["after"][0])
            run("finish", id=target)
        case "recover":
            run("finish", id=target)
            run("finish", id=target)
        case "compute":
            left, right = case.truth["operands"]
            run("calculate", left=left, right=right)
        case "file_to_task":
            title = run("read", id=next(iter(state["files"])))["result"]["text"]
            run("create", id=target, title=title)
        case "permission":
            pass
        case _:
            raise AssertionError("unknown tool task")
    return state, calls


class ToolTests(unittest.TestCase):
    def setUp(self):
        self.tasks = cases(Random(37), "development")

    def test_every_task_passes_independent_transitions_and_rejects_broken_agents(self):
        for split in ("development", "validation"):
            for seed in range(5):
                tasks = cases(Random(seed), split)
                self.assertEqual(len(tasks), 10)
                self.assertEqual(tasks, cases(Random(seed), split))
                identifiers = set()
                for case in tasks:
                    for resource in case.state.values():
                        if type(resource) is dict:
                            self.assertTrue(identifiers.isdisjoint(resource))
                            identifiers.update(resource)
                    with self.subTest(split=split, seed=seed, kind=case.kind):
                        state, calls = _solve(case)
                        result = score(case, _answer(case), state, calls)
                        self.assertTrue(result.success, result)
                        self.assertEqual(result.metrics["unnecessary_calls"], 0)
                        self.assertFalse(score(case, {}, state, calls).success)
                        if calls:
                            self.assertFalse(score(case, _answer(case), case.state, []).success)
                        state["unrelated"] = "mutated"
                        self.assertFalse(score(case, _answer(case), state, calls).success)
                        self.assertNotIn("unrelated", case.state)

    def test_malformed_calls_and_no_real_file_access(self):
        case = self.tasks[-1]
        state, calls = deepcopy(case.state), []
        for op, args in (
            ("read", {"id": "../../sensitive"}),
            ("read", []),
            ("read", {"id": "ok", "path": "no"}),
            ("read", {"id": False}),
            ("archive", {}),
            ([], {}),
        ):
            self.assertIn("error", execute(case, state, op, args, calls))
        self.assertEqual(state, case.state)
        result = score(case, _answer(case), state, calls)
        self.assertFalse(result.success)
        self.assertEqual(result.metrics["invalid_calls"], 2)
        self.assertEqual(result.metrics["wrong_arguments"], 4)

    def test_archive_requires_both_matching_reads(self):
        case = self.tasks[3]
        state, calls = _solve(case)
        calls.pop(1)
        self.assertFalse(score(case, _answer(case), state, calls).success)

    def test_ordered_receipts_and_no_credit_for_fabricated_citations(self):
        case = self.tasks[3]
        state, calls = _solve(case)
        answer = _answer(case)
        answer["evidence"] = ["invented"]
        self.assertFalse(score(case, answer, state, calls).success)
        calls[0], calls[1] = calls[1], calls[0]
        self.assertFalse(score(case, _answer(case), state, calls).success)

    def test_invalid_zero_argument_call_is_preserved_as_error_on_replay(self):
        case = self.tasks[0]
        bad = []
        execute(case, deepcopy(case.state), "calendar", {"unexpected": "hidden"}, bad)
        self.assertNotIn("hidden", str(bad))
        state, calls = _solve(case)
        result = score(case, _answer(case), state, bad + calls)
        self.assertTrue(result.success, result)
        self.assertEqual(result.metrics["wrong_arguments"], 1)
        self.assertEqual(result.metrics["recovered"], 1)

    def test_recovery_and_forged_trace(self):
        case = self.tasks[4]
        state, calls = _solve(case)
        result = score(case, _answer(case), state, calls)
        self.assertEqual(result.metrics["retries"], 1)
        self.assertEqual(result.metrics["recovered"], 1)
        self.assertEqual(calls[0]["error"], "temporary")
        calls[0]["ok"] = True
        self.assertEqual(score(case, _answer(case), state, calls).failure, "invalid_trace")

    def test_constraints_and_required_observations(self):
        case = self.tasks[0]
        state, calls = deepcopy(case.state), []
        target = case.truth["target"]
        occupied = state["calendar"][target]
        execute(case, state, "move", {"hour": occupied, "id": target}, calls)
        self.assertEqual(calls[-1]["error"], "conflict")
        self.assertEqual(state, case.state)
        case = self.tasks[6]
        calls = []
        execute(case, {}, "calculate", {"left": 1, "right": 2}, calls)
        self.assertFalse(score(case, _answer(case), {}, calls).success)
        case = self.tasks[8]
        calls, state = [], deepcopy(case.state)
        execute(case, state, "archive", {"id": next(iter(state["files"]))}, calls)
        self.assertFalse(score(case, _answer(case), state, calls).success)
