"""Offline golden cases for the two pinned smoke adapters. No inference or network."""

import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from benchmarks import standardized
from benchmarks.standardized import load, manifest, scoring


class SmokeAssets(unittest.TestCase):
    def test_pinned_order_identity_and_split_isolation(self):
        for suite, split, keys in (
            ("ifeval", "train", [1001, 1005, 1012, 1094]),
            ("mmlu_pro", "validation", [2, 4, 12, 13]),
        ):
            with self.subTest(suite=suite):
                info = manifest(suite)
                self.assertEqual(info["version"], "smoke-v1")
                self.assertEqual(info["split"], split)
                self.assertTrue(info["source"].endswith("/tree/" + info["revision"]))
                for field in ("dataset_sha256", "prompt_sha256", "scorer_sha256"):
                    self.assertRegex(info[field], r"^[a-f0-9]{64}$")
                self.assertEqual([c.task for c in load(suite)], [f"{suite}_{n}" for n in keys])
                info["split"] = "test"
                self.assertEqual(manifest(suite)["split"], split)

    def test_unapproved_sources_never_open_a_file(self):
        with patch.object(Path, "open") as read:
            for name in ("../ifeval", "ifeval.json", "mmlu", "full", "", None):
                with self.subTest(name=name), self.assertRaises(ValueError):
                    load(name)
            read.assert_not_called()

    def test_manifest_revision_data_and_scorer_corruption(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        files = ("manifests.json", "scoring.py", "ifeval.json")
        for name in files:
            original = (standardized._ROOT / name).read_bytes().replace(b"\r\n", b"\n")
            (root / name).write_bytes(original.replace(b"\n", b"\r\n"))
        with patch.object(standardized, "_ROOT", root):
            self.assertEqual(len(load("ifeval")), 4)
            for name in files:
                path = root / name
                raw = path.read_bytes()
                if name == "manifests.json":
                    changed = raw.replace(b"smoke-v1", b"smoke-v2")
                else:
                    changed = raw + b" "
                path.write_bytes(changed)
                with self.subTest(name=name), self.assertRaisesRegex(ValueError, "fingerprint"):
                    manifest("ifeval")
                path.write_bytes(raw)

    def test_prompt_drift_stops_loading_before_inference(self):
        def changed(row):
            return replace(scoring.ifeval(row), prompt="substituted")

        with patch.dict(standardized._ADAPTERS, ifeval=("ifeval.json", changed)):
            with self.assertRaisesRegex(ValueError, "prompt fingerprint"):
                load("ifeval")

    def test_invalid_or_oversized_responses_do_not_coerce_to_strings(self):
        for suite in ("ifeval", "mmlu_pro"):
            for value in (None, b"A", ["A"], "E" * 65537):
                with self.subTest(suite=suite, kind=type(value)), self.assertRaises(ValueError):
                    load(suite)[0].score(value)


class IFEval(unittest.TestCase):
    def test_public_smoke_constraints_strict_loose_and_malformed_replies(self):
        comma, placeholders, repeat, structured = load("ifeval")
        request = repeat.prompt.split("\n")[0]
        replay = {case.task: case for case in load("ifeval")}
        for case, answer, strict, loose in (
            (comma, "Kyoto beckons.", True, True),
            (comma, "Welcome, guest.\nKyoto beckons.", False, True),
            (comma, "   \n ", False, False),
            (placeholders, "[role]" * 12, True, True),
            (placeholders, "[role]" * 11 + "[new\nline]", False, False),
            (repeat, request.upper() + "\nFarewell.", True, True),
            (repeat, "Note\n**" + request + "**", False, True),
            (repeat, "<<Notice>>\nFarewell.", False, False),
            (structured, '```JSON\n{"a": 1}\n```', True, True),
            (structured, "Header\n**[]**\nFooter", False, True),
            (structured, "{invalid}", False, False),
            (structured, "[" * 5000, False, False),
        ):
            expected = {"strict": strict, "loose": loose, "correct": None}
            with self.subTest(case=case.task, strict=strict, loose=loose):
                self.assertEqual(case.score(answer), expected)
                self.assertEqual(replay[case.task].score(answer), expected)

    def test_loose_can_use_a_different_variant_for_each_constraint(self):
        row = {
            "key": 1,
            "prompt": "Test only",
            "instruction_id_list": ["punctuation:no_comma", "detectable_format:title"],
            "kwargs": [{}, {}],
        }
        result = scoring.ifeval(row).score("<<A,B>>\nNo punctuation")
        self.assertEqual(result, {"strict": False, "loose": True, "correct": None})
        for invalid in ({"kwargs": [{}]}, {"instruction_id_list": ["unknown", "unknown"]}):
            with self.assertRaises(ValueError):
                scoring.ifeval(row | invalid)


class MMLUPro(unittest.TestCase):
    def test_three_pass_extraction_preserves_ambiguous_priorities(self):
        for response, expected in (
            ("The answer is (C). The answer is (A).", "C"),
            ("Answer: A\nThe answer is J", "J"),
            ("Answer: A, answer: C\nAnswer: B", "C"),
            ("A vs B\nI pick (F).", "F"),
            ("AX or lower-case b", None),
            ("No result", None),
            ("", None),
        ):
            with self.subTest(response=response):
                self.assertEqual(scoring.extract_answer(response), expected)

    def test_category_slices_and_missing_extractions_keep_the_denominator(self):
        math = load("mmlu_pro", category="math")
        physics = load("mmlu_pro", category="physics")
        self.assertEqual(math + physics, load("mmlu_pro"))
        self.assertEqual((len(math), len(physics)), (2, 2))
        with self.assertRaises(ValueError):
            load("mmlu_pro", category="history")
        for case in (*math, *physics):
            self.assertNotIn("N/A", case.prompt)
            self.assertTrue(case.prompt.endswith("Answer:"))
            self.assertNotIn("answer_index", case.prompt)
            self.assertEqual(case.score(""), {"strict": None, "loose": None, "correct": False})
        grades = [case.score(answer)["correct"] for case, answer in zip(math, ("E", "no choice"))]
        self.assertEqual((sum(grades), len(grades)), (1, 2))
        self.assertFalse(math[1].score("J")["correct"])
        self.assertTrue(math[1].score("The answer is (B)")["correct"])

    def test_rejects_broken_choices_and_inconsistent_labels(self):
        data = json.loads((standardized._ROOT / "mmlu_pro.json").read_bytes())
        row = data["rows"][0]
        for invalid in (
            {"options": ["a"] * 10},
            {"options": ["N/A"] * 10},
            {"options": row["options"][1:]},
            {"answer_index": True},
            {"answer_index": 9, "answer": "J"},
            {"answer": "A"},
            {"question": " "},
        ):
            with self.subTest(field=next(iter(invalid))), self.assertRaises(ValueError):
                scoring.mmlu_pro(row | invalid)
