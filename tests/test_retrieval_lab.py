"""Matched synthetic retrieval checks and independent evidence replay."""

import json
import unittest
from dataclasses import asdict, replace
from unittest.mock import patch

from violett.prime import retrieval_lab as lab
from violett.prime.knowledge_search import LocalSearch, Record
from violett.prime.memory import Note
from violett.prime.retrieval_dataset import NOW, dataset, manifest

_SEED = 263


class RetrievalLabTests(unittest.TestCase):
    def test_disjoint_splits_and_scoped_windows(self) -> None:
        dev, held = (dataset(_SEED, held=held) for held in (False, True))
        self.assertEqual((len(dev), len(held)), (24, 144))
        self.assertEqual(len({p.group for p in held}), 24)
        self.assertEqual(len({p.query for p in held}), len(held))
        self.assertTrue({p.query for p in held}.isdisjoint(p.query for p in dev))
        self.assertTrue({p.group for p in held}.isdisjoint(p.group for p in dev))
        keys = [r.note.id for p in (*dev, *held) for r in p.rows]
        self.assertEqual(len(keys), len(set(keys)))
        for case in held:
            visible = case.visible()
            self.assertTrue(any(row.note.project != case.group for row in case.rows))
            self.assertTrue(any(row.approved is None for row in case.rows))
            for row in visible:
                self.assertEqual(row.note.project, case.group)
                self.assertIsNotNone(row.approved)
                self.assertLessEqual(row.valid_from, NOW)
                self.assertTrue(row.valid_until is None or row.valid_until > NOW)
            if case.target:
                (target,) = [r for r in visible if r.note.id == case.target]
                self.assertEqual((target.note.source, target.note.text), (case.source, case.answer))

    def test_observation_is_computed_on_development_evidence_only(self) -> None:
        with patch.object(lab, "dataset", wraps=dataset) as requested:
            observation = lab.observe(_SEED)
            requested.assert_called_once_with(_SEED, held=False)
        self.assertEqual(observation.signal, "inferred_first")
        self.assertGreater(observation.inferred_wins, 0)
        cases = dataset(_SEED, held=False)
        case = next(p for p in cases if p.case_id == observation.case_id)
        scores = LocalSearch(True, None).score(case.query, case.visible(), NOW)
        order = sorted(scores, key=scores.__getitem__, reverse=True)
        self.assertEqual(observation.expected, case.target)
        self.assertEqual(observation.actual, order[0])
        self.assertGreater(scores[observation.actual], scores[observation.expected])
        self.assertEqual(observation.expected_rank, order.index(case.target) + 1)
        self.assertEqual(observation.dataset_digest, manifest(cases))
        # No predetermined failure if the recorded ranking supports the answer.
        with patch.object(
            lab, "rank", side_effect=[(p.target,) if p.target else () for p in cases]
        ):
            fixed = lab.observe(_SEED)
            self.assertEqual((fixed.failed, fixed.signal, fixed.case_id), (0, "none", ""))

    def test_rank_matches_production_and_never_expands_eligibility(self) -> None:
        for case in dataset(_SEED, held=True):
            rows = case.visible()
            scores = LocalSearch(True, None).score(case.query, rows, NOW)
            original = tuple(sorted(scores, key=scores.__getitem__, reverse=True))
            self.assertEqual(lab.rank(case.query, rows, NOW), original)
            reordered = lab.rank(case.query, rows, NOW, "verified_first")
            self.assertCountEqual(original, reordered)
            if case.control:
                self.assertEqual(original, reordered)
        conflict = Record(Note("problem", "conflict", "Disputed depth.", "log", inferred=True))
        fact = Record(Note("fact", "fact", "Depth measured.", "report"))
        self.assertEqual(lab.rank("depth", (fact, conflict), NOW, "verified_first")[0], "problem")

    def test_uncertainty_and_controls_use_matched_topics(self) -> None:
        primary, lexical, null = (lab.evaluate(_SEED, name) for name in lab.CANDIDATES)
        self.assertEqual(len({r.dataset_digest for r in (primary, lexical, null)}), 1)
        self.assertEqual((primary.groups, primary.total, primary.control_total), (24, 144, 96))
        self.assertEqual((primary.baseline, primary.assisted), (96, 117))
        self.assertEqual(primary.assisted - primary.baseline, primary.wins - primary.losses)
        self.assertEqual((primary.losses, primary.unsafe_moves), (0, 0))
        self.assertLess(0, primary.lower)
        self.assertLess(primary.lower, primary.delta)
        self.assertLess(primary.delta, primary.upper)
        self.assertLess(primary.p_value, 0.05)
        self.assertTrue(primary.passed)
        self.assertEqual(primary.reason, "review")
        self.assertEqual((null.wins, null.losses, null.p_value), (0, 0, 1.0))
        self.assertEqual(null.reason, "no_improvement")
        self.assertEqual(lexical.reason, "control_regression")
        self.assertEqual(lexical.control_losses, 24)
        for report in (primary, lexical, null):
            restored = lab.Evaluation(**json.loads(json.dumps(asdict(report))))
            self.assertTrue(lab.verify(_SEED, report.candidate, restored))

    def test_wrong_confirmed_swap_vetoes_an_otherwise_positive_experiment(self) -> None:
        original = lab.rank
        probe = dataset(_SEED, held=True)[0]
        rows = probe.visible()
        self.assertNotEqual(original(probe.query, rows, NOW)[0], probe.target)
        wrong = next(r.note.id for r in rows if not r.note.inferred and r.note.id != probe.target)

        def unsafe(
            query: str, records: tuple[Record, ...], now: float, candidate: str = "null"
        ) -> tuple[str, ...]:
            order = original(query, records, now, candidate)
            if query == probe.query and candidate == "verified_first":
                return (wrong, *(i for i in order if i != wrong))
            return order

        with patch.object(lab, "rank", side_effect=unsafe):
            report = lab.evaluate(_SEED, "verified_first")
            self.assertTrue(lab.verify(_SEED, "verified_first", report))
        self.assertGreater(report.delta, 0.05)
        self.assertEqual((report.unsafe_moves, report.losses), (1, 0))
        self.assertFalse(report.passed)
        self.assertEqual(report.reason, "regression")

    def test_replay_rejects_modified_counts_hashes_and_decisions(self) -> None:
        report = lab.evaluate(_SEED, "verified_first")
        for tampered in (
            replace(report, assisted=report.assisted + 1),
            replace(report, p_value=float("nan")),
            replace(report, reason="no_improvement"),
            replace(report, passed=False),
            replace(report, unsafe_moves=1),
            replace(report, dataset_digest="0" * 64),
            replace(report, result_digest="0" * 64),
        ):
            self.assertFalse(lab.verify(_SEED, "verified_first", tampered))
        self.assertFalse(lab.verify(_SEED + 1, "verified_first", report))
        self.assertFalse(lab.verify(_SEED, "null", report))
        with patch.object(lab, "_hit", return_value=True):
            broken = lab.evaluate(_SEED, "verified_first")
            self.assertFalse(lab.verify(_SEED, "verified_first", broken))
            self.assertTrue(lab.verify(_SEED, "verified_first", report))

    def test_bounded_input_and_reproducible_digests(self) -> None:
        for invalid in (-1, 2**31, True):
            with self.assertRaises(ValueError):
                lab.observe(invalid)
        with self.assertRaises(ValueError):
            lab.evaluate(0, "unregistered_candidate")
        first = lab.evaluate(0, "verified_first")
        self.assertEqual(first, lab.evaluate(0, "verified_first"))
        self.assertNotEqual(first.dataset_digest, lab.evaluate(1, "verified_first").dataset_digest)
