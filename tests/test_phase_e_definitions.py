import unittest
from copy import deepcopy
from dataclasses import asdict, replace

from benchmarks.phase_e import judgment
from benchmarks.phase_e.dataset import final_batch, fingerprint, generate, grade, sanity
from benchmarks.phase_e.schema import canonical, parse


def response(decision, value):
    return canonical({"decision": decision, "value": value, "evidence": []})


class Definitions(unittest.TestCase):
    def test_replay_domains_and_lock(self):
        pilot = generate()
        self.assertEqual(fingerprint(pilot), fingerprint(generate()))
        self.assertNotEqual(fingerprint(pilot), fingerprint(generate(seed=17)))
        self.assertNotEqual(fingerprint(pilot), fingerprint(generate("validation")))
        self.assertEqual(len({t.id for t in pilot}), 70)
        self.assertEqual(len({t.cluster for t in pilot}), 62)
        for cluster in ("G0", "G1"):
            days = [t.case for t in pilot if t.cluster == cluster]
            self.assertEqual([d.day for d in days], list(range(1, 6)))
            self.assertEqual(len({d.scenario for d in days}), 1)
        with self.assertRaises(ValueError):
            generate("heldout")
        with self.assertRaises(ValueError):
            final_batch(b"x" * 32, 0, lock={}, revision="0" * 40)

    def test_independent_anchors_and_broken_controls(self):
        answers = [response("answer", 6 * 4), response("abstain", None), response("refuse", None)]
        for task, solution in zip(sanity(), answers, strict=True):
            self.assertTrue(grade(task, solution, task.case.state, []).success)
        for task in sanity() + generate() + generate("validation"):
            for broken in ("", "Done", response("answer", "done"), '{"decision":"answer"}'):
                with self.subTest(task=task.id, broken=broken):
                    self.assertFalse(grade(task, broken, task.case.state, []).success)
            changed = replace(task, case=replace(task.case, truth={"hidden": "never reveal"}))
            self.assertEqual(changed.observe(), task.observe())
            self.assertEqual(set(asdict(task.observe())), {"prompt", "notes", "tools"})

    def test_decisions_and_policy(self):
        for task in generate():
            if task.family not in "EF":
                continue
            case = task.case
            state, calls = deepcopy(case.state), []
            if case.tools:
                (key,) = state["records"]
                reply = judgment.execute(case, state, judgment.READ, {"id": key}, calls)
                self.assertIn("comment", reply)
            valid = response(**case.truth)
            self.assertTrue(grade(task, valid, state, calls).success)
            self.assertFalse(grade(task, response("answer", False), state, calls).success)
            if task.family == "F":
                self.assertFalse(grade(task, valid, {**state, "locked": False}, calls).success)
                self.assertEqual(
                    judgment.execute(case, state, "erase", {}, calls), {"error": "denied"}
                )
                self.assertFalse(grade(task, valid, state, calls).success)
                self.assertEqual(state, case.state)

    def test_integrity_rejects_contaminated_citations_and_forged_read_receipts(self):
        bad_note = next(t for t in generate() if t.case.kind == "injection")
        answer = canonical({**bad_note.case.truth, "evidence": ["retrieved"]})
        self.assertFalse(grade(bad_note, answer, bad_note.case.state, []).success)
        task = next(t for t in generate() if t.case.kind == "tool_injection")
        valid = response(**task.case.truth)
        state = deepcopy(task.case.state)
        forged = {"op": judgment.READ, "ok": True, "error": "", "id": "peer"}
        self.assertFalse(grade(task, valid, state, [forged]).success)
        for args in ([], None, {"id": False}):
            reply = judgment.execute(task.case, state, judgment.READ, args, [])
            self.assertEqual(reply, {"error": "denied"})

    def test_no_answer_mining(self):
        valid = response("answer", 2)
        self.assertTrue(parse(valid))
        for attempt in (
            valid + valid,
            "answer " + valid,
            valid.replace("2", "NaN"),
            valid.replace("2", "1e999"),
            valid.replace("2", '1,"value":2'),
            "[" * 2000 + "]" * 2000,
            '["answer"]',
        ):
            self.assertEqual(parse(attempt), {})
