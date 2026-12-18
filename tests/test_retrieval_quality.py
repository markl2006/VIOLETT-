"""Independent label, scoring and production fixture checks for the retrieval evaluation."""

import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from benchmarks import retrieval_fixture
from benchmarks.retrieval_fixture import SPLITS, Question, corpus, prepare
from benchmarks.retrieval_quality import ARMS, BUDGETS, Packed, Result, _run, summarize


class RetrievalQualityTests(unittest.TestCase):
    def test_windows_checkout_does_not_change_or_unfreeze_evaluation_labels(self) -> None:
        path = Path(retrieval_fixture.__file__).with_name("retrieval_cases.json")
        raw = path.read_bytes().replace(b"\r\n", b"\n")
        windows = raw.replace(b"\n", b"\r\n")
        expected = corpus("development")
        for copy in (raw, windows):
            with patch.object(Path, "read_bytes", return_value=copy):
                self.assertEqual(corpus("development"), expected)
        for changed in (
            windows.replace(b"\r\n", b"\n", 1),
            windows.replace(b'"a01"', b'"a02"', 1),
            windows + b" ",
            b"\xef\xbb\xbf" + raw,
        ):
            with (
                patch.object(Path, "read_bytes", return_value=changed),
                self.assertRaisesRegex(ValueError, "changed evaluation labels"),
            ):
                corpus("development")

    def test_frozen_projects_prompts_and_source_ids_are_disjoint(self) -> None:
        projects = [p for split in SPLITS for p in corpus(split)]
        self.assertEqual(len({p.name for p in projects}), len(projects))
        entries = [r.id for p in projects for r in p.entries]
        self.assertEqual(len(set(entries)), len(entries))
        prompts = [q.text.casefold() for p in projects for q in p.questions]
        self.assertEqual(len(set(prompts)), len(prompts))
        held = [q for p in corpus("final") for q in p.questions]
        self.assertEqual((len(held), sum(bool(q.targets) for q in held)), (150, 120))
        for p in projects:
            ids = {e.id for e in p.entries}
            for question in p.questions:
                self.assertTrue(set(question.ids.split()) <= ids)
            for entry in p.entries:
                if entry.kind in ("update", "edit"):
                    self.assertIn(entry.reference, ids)
        with patch.object(Path, "read_bytes", return_value=b"[]"), self.assertRaises(ValueError):
            corpus("development")

    def test_secondary_hits_cannot_leak_private_retired_or_changed_data(self) -> None:
        pottery, rowing = corpus("development")
        current = rowing.entries[1].note(rowing.name)
        self.assertEqual(rowing.evidence((current,)), (current.id,))
        for invalid in (
            pottery.entries[0].note(pottery.name),
            rowing.entries[0].note(rowing.name),
            replace(current, source="forged"),
            replace(current, text="altered"),
            replace(current, inferred=True),
        ):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                rowing.evidence((current, invalid))

    def test_counts_first_relevant_full_coverage_and_budget_losses_separately(self) -> None:
        def result(tag: str, wanted: str, ranked: str, packed: str) -> Result:
            return Result(
                "example",
                Question(tag, wanted, "?"),
                tuple(ranked.split()),
                {b: Packed(tuple(packed.split()), 1000, 0) for b in BUDGETS},
                0.2,
            )

        report = summarize(
            [
                result("multi", "a b", "b x", "b"),
                result("direct", "c", "x c", "x"),
                result("paraphrase", "d", "", ""),
                result("missing", "", "a", "a"),
                result("expired", "", "", ""),
            ]
        )
        self.assertEqual(report["first"], 1)
        self.assertEqual(report["recall"][1], 0.1667)
        self.assertEqual(report["recall"][3], 0.5)
        self.assertEqual(report["mrr"], 0.5)
        self.assertEqual(report["abstention_rate"], 0.5)
        self.assertEqual(report["outcomes"]["incomplete"], 1)
        for context in report["context"].values():
            self.assertEqual(context["retention"], 0.5)
            self.assertEqual(context["complete"], 0)


class LayeredTests(unittest.IsolatedAsyncioTestCase):
    async def test_real_adapters_keep_approvals_scope_and_history_under_all_strategies(
        self,
    ) -> None:
        pottery, rowing = corpus("development")
        projects = (
            replace(
                pottery,
                questions=(
                    Question("history", "a03", "Who signs packing slips?"),
                    next(q for q in pottery.questions if q.tag == "cross_user"),
                ),
            ),
            replace(
                rowing,
                questions=tuple(
                    q
                    for q in rowing.questions
                    if q.tag in ("correction", "denied", "injection", "conflict")
                ),
            ),
        )
        for arm in ARMS:
            with self.subTest(arm=arm), tempfile.TemporaryDirectory() as root:
                fixture = await prepare(Path(root), projects)
                rows = await _run(fixture, projects, arm)
                self.assertGreater(rows[0].packed[4096].history, 0)
                self.assertEqual(rows[1].outcome, "abstained")
                self.assertEqual(rows[-1].outcome, "denied")
                for r in rows[2:-1]:
                    self.assertTrue(r.question.targets.issubset(r.packed[4096].sources))
                    if r.question.tag == "correction":
                        self.assertTrue(r.question.targets.issubset(r.packed[1200].sources))
