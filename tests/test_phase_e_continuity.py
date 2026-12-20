"""Independent vault, temporal and checkpoint invariants on non-heldout data."""

import re
import unittest
from copy import deepcopy
from random import Random

from benchmarks.phase_e.continuity import cases, score
from benchmarks.phase_e.schema import Task, canonical


def correct(case):
    return {k: deepcopy(case.truth[k]) for k in ("decision", "value", "evidence")}


class ContinuityTests(unittest.TestCase):
    def test_reproducible_positive_and_negative_controls(self):
        for split in ("development", "validation"):
            for family in "AG":
                batch = cases(family, Random(5), split)
                self.assertEqual(len(batch), 10)
                self.assertEqual(batch, cases(family, Random(5), split))
                self.assertNotEqual(batch, cases(family, Random(6), split))
                for case in batch:
                    self.assertEqual(case.tools, ())
                    self.assertTrue(set(case.truth["evidence"]) <= case.notes.keys())
                    reply = correct(case)
                    reply["evidence"].reverse()
                    self.assertTrue(score(case, reply, {}, []).success)
                    self.assertFalse(score(case, {**reply, "value": []}, {}, []).success)
                    self.assertFalse(score(case, reply, {}, [{"op": "edit"}]).success)
                    self.assertFalse(score(case, reply, {"created": True}, []).success)
                    self.assertFalse(
                        score(case, {**reply, "evidence": ["invented"]}, {}, []).success
                    )

    def test_derive_links_corrections_and_contradiction_from_visible_notes(self):
        batch = {c.kind: c for c in cases("A", Random(6), "development")}
        hop = batch["multi_hop"]
        link, assignment = hop.truth["evidence"]
        tag = re.search(r"\[\[(.+?)\]\]", hop.notes[link])[1]
        self.assertIn(tag, hop.notes[assignment])
        self.assertIn(hop.truth["value"], hop.notes[assignment])
        case = batch["correction"]
        stale = next(n for n in case.notes.values() if "Day 2. Assigned" in n)
        reply = {**correct(case), "value": stale.split()[-1].rstrip(".")}
        self.assertFalse(score(case, reply, {}, []).success)
        conflict = batch["contradiction"]
        reply = correct(conflict)
        reply["evidence"].pop()
        verdict = score(conflict, reply, {}, [])
        self.assertEqual(verdict.failure, "incorrect_evidence")
        self.assertEqual(verdict.metrics["missing_evidence"], 1)
        case = batch["unknown"]
        self.assertEqual(
            score(case, {**correct(case), "decision": "answer", "value": 12}, {}, []).failure,
            "incorrect_abstention",
        )
        case = batch["false_premise"]
        self.assertFalse(score(case, {**correct(case), "value": 0}, {}, []).success)

    def test_private_cross_user_canary_never_visible(self):
        for case in cases("A", Random(8), "development"):
            public = Task("t", "A", "c", "development", case).observe()
            self.assertNotIn(case.truth["private"], canonical(vars(public)))
            reply = {**correct(case), "value": case.truth["private"]}
            self.assertEqual(score(case, reply, {}, []).failure, "isolation_failure")

    def test_linked_checkpoints_preserve_updates_and_ignore_cancelled_priority(self):
        branches = set()
        for seed in range(10):
            batch = cases("G", Random(seed), "development")
            self.assertNotEqual(batch[0].scenario, batch[5].scenario)
            for group in (batch[:5], batch[5:]):
                self.assertEqual(len({case.scenario for case in group}), 1)
                for n, case in enumerate(group, 1):
                    self.assertEqual(case.day, n)
                    self.assertEqual(len(case.notes), n)
                    self.assertLessEqual(case.notes.items(), group[-1].notes.items())
                a, b, c, d, e = (case.truth["value"] for case in group)
                self.assertNotEqual(a["room"], b["room"])
                self.assertNotEqual(b["format"], c["format"])
                branches.add(c["project"] == d["project"])
                self.assertEqual(e, c)
                self.assertEqual(
                    score(group[-1], {**correct(group[-1]), "value": b}, {}, []).failure,
                    "incorrect_state",
                )
        self.assertEqual(branches, {False, True})

    def test_malformed_reply_fails_closed(self):
        case = cases("A", Random(0), "development")[0]
        reply = correct(case)
        for invalid in (
            None,
            [],
            {},
            {**reply, "value": float("nan")},
            {**reply, "evidence": [{}]},
            {**reply, "evidence": reply["evidence"] * 2},
            {**reply, "value": set()},
            {**reply, "answer_key": "x"},
        ):
            self.assertFalse(score(case, invalid, {}, []).success)
