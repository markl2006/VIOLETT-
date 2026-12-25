"""Verify the procedural corpus and solve sample task formats from the text alone."""

import json
import re
import unittest
from collections import Counter
from datetime import datetime, timedelta
from hashlib import sha256
from itertools import permutations
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from benchmarks.phase_1_adapter import generate_train_v7 as writer
from benchmarks.phase_1_adapter import generators
from violett.prime.gate import load_fixtures

ROOT = generators.ROOT
V7 = ROOT / "fixtures_train_v7"


class GenerationTests(unittest.TestCase):
    def test_reproduce_v7_with_separate_explanations(self):
        fixtures, thinking, manifest = writer.build()
        self.assertEqual(
            manifest, json.loads((ROOT / "fixtures_train_v7_manifest.json").read_text())
        )
        self.assertEqual(manifest["seed"], 711000)
        self.assertEqual(manifest["generator_sha256"], writer.V7_GENERATOR_SHA256)
        self.assertEqual(
            generators.generator_sha256(), sha256((ROOT / "generators.py").read_bytes()).hexdigest()
        )
        self.assertTrue(manifest["dedup_passed"])
        self.assertEqual(manifest["total"], 750)
        rows = load_fixtures(V7)
        self.assertEqual(len(rows), 750)
        self.assertEqual(Counter(f.family for f in rows), dict.fromkeys(generators.FAMILIES, 150))
        self.assertEqual(Counter(f.family for f in rows), manifest["counts"])
        self.assertEqual(
            thinking, json.loads((ROOT / "fixtures_train_v7.thinking.json").read_text())
        )
        self.assertEqual(fixtures.keys(), thinking.keys())
        for path in V7.glob("*.json"):
            row = json.loads(path.read_text(encoding="utf-8"))
            self.assertEqual(row, fixtures[path.stem])
            self.assertEqual(set(row), {"id", "family", "task", "expected"})
            self.assertEqual(row["id"], path.stem)
            self.assertRegex(path.stem, rf"^train-v7-{row['family']}-[1-9][0-9]*$")
            self.assertTrue(row["task"].endswith(generators.INSTRUCTION))
            self.assertRegex(row["expected"], r"^\S+$")
            self.assertTrue(thinking[path.stem].endswith(row["expected"]))
            self.assertGreater(len(thinking[path.stem]), len(row["expected"]))

        unique = {row.task for row in rows}
        self.assertEqual(len(unique), 750)
        self.assertTrue(unique.isdisjoint(generators.existing_tasks(exclude_dir=V7.name)))

    def test_v7_provenance_requires_exact_replay(self):
        with (
            patch.object(writer, "TRAIN_V7_SEED", 711100),
            self.assertRaisesRegex(ValueError, "v7 release"),
        ):
            writer.build()

    def test_repeatable_and_balanced_across_all_families(self):
        excluded = generators.existing_tasks()
        for family in generators.FAMILIES:
            rows = generators.generate(family, 120, seed=812)
            self.assertEqual(
                rows,
                generators.generate(family, 120, 812, dict.fromkeys(generators.DIFFICULTIES, 40)),
            )
            self.assertEqual(
                Counter(row["difficulty"] for row in rows), {"easy": 40, "medium": 40, "hard": 40}
            )
            self.assertNotEqual(rows, generators.generate(family, 120, seed=813))
            self.assertEqual(len({row["task"] for row in rows}), 120)
            self.assertTrue(excluded.isdisjoint(row["task"] for row in rows))
            self.assertTrue(all(row["family"] == family for row in rows))

    def test_weights_and_bad_arguments(self):
        cases = generators.generate("memory", 9, 0, {"easy": 0.25, "hard": 0.75})
        self.assertEqual(Counter(row["difficulty"] for row in cases), {"easy": 2, "hard": 7})
        self.assertEqual(generators.generate("tools", 0, 42), [])
        for args in (
            ("other", 10, 0),
            ("tools", -1, 0),
            ("memory", 1, 0, {"bad": 1}),
            ("memory", 1, 0, {"easy": -1}),
            ("memory", 1, 0, {}),
        ):
            with self.assertRaises(ValueError):
                generators.generate(*args)

    def test_collision_regenerates_candidate(self):
        with TemporaryDirectory() as folder, patch.object(generators, "ROOT", Path(folder)):
            args = ("memory", 1, 5)
            [first] = generators.generate(*args)
            current = Path(folder) / "fixtures_heldout_calibrated"
            current.mkdir()
            (current / "example.json").write_text(json.dumps(first))
            [replacement] = generators.generate(*args)
            self.assertNotEqual(first["task"], replacement["task"])
            self.assertEqual(generators.generate(*args, exclude_dir=current.name), [first])

    def test_tool_inventory_answers_from_printed_records(self):
        rows = generators.generate("tools", 80, 811400, {"medium": 1, "hard": 1})
        queries = Counter()
        for row in rows:
            task = row["task"]
            records = re.findall(r"\(([a-zA-Z]\d+),(\d+),([A-Za-z]+)\)", task)
            hard = row["difficulty"] == "hard"
            self.assertIn(len(records), range(13, 16) if hard else range(8, 11))
            self.assertEqual(len(set(records)), len(records))
            self.assertEqual("last row for each exact ID" in task, hard)
            owner, minimum, blocked = re.search(
                r"Keep owner (\w+) with size at least (\d+)\. Exclude ID (\w+)\.", task
            ).groups()
            seen, files = set(), []
            # Read backwards, even when the newest record fails a filter.
            for code, size, user in reversed(records):
                if code in seen:
                    continue
                seen.add(code)
                if user == owner and code != blocked and int(size) >= int(minimum):
                    files.append((int(size), code))
            self.assertEqual(len(records) - len(seen), 2 if hard else 0)
            self.assertIn(blocked, seen)
            self.assertIn(blocked[0] + blocked[2:], seen)
            self.assertTrue(any(code.swapcase() in seen for code in seen))
            self.assertGreaterEqual(len(files), 3)
            self.assertEqual(len({size for size, _ in files}), len(files))
            if "copy(" in task:
                queries[row["difficulty"], "copy"] += 1
                (a, first), (b, second) = sorted(files, reverse=True)[:2]
                expected = f"copy({first},{second},{a + b})"
            else:
                self.assertIn("sum of all remaining file sizes", task)
                queries[row["difficulty"], "sum"] += 1
                expected = str(sum(size for size, _ in files))
            self.assertEqual(row["expected"], expected)
            self.assertTrue(row["thinking"].endswith(f"The answer is {expected}"))
        self.assertEqual(queries, {(d, q): 20 for d in ("medium", "hard") for q in ("copy", "sum")})


class AnswerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixtures = load_fixtures(V7)

    def matching(self, prefix):
        tasks = [f for f in self.fixtures if f.task.startswith(prefix)]
        self.assertGreater(len(tasks), 40)
        return tasks

    def test_recency_lists(self):
        for f in self.matching("A display"):
            size = int(re.search(r"last (\d+)", f.task)[1])
            log = f.task.split("earliest to latest are ")[1].split(".")[0].split()
            self.assertEqual(f.expected, "".join(dict.fromkeys(reversed(log)))[:size])

    def test_lineups_have_unique_solutions(self):
        for f in self.matching("Schedule the"):
            intro, *clues = f.task.split(". Give the letters")[0].split(". ")
            letters = re.findall(r"\b[A-Z]\b", intro)
            orders = list(permutations(letters))
            for clue in clues:
                a, b = re.findall(r"\b[A-Z]\b", clue)
                if "immediately" in clue:
                    orders = [order for order in orders if a + b in "".join(order)]
                elif "earlier" in clue:
                    orders = [order for order in orders if order.index(a) < order.index(b)]
                elif "not adjacent" in clue:
                    orders = [
                        order for order in orders if abs(order.index(a) - order.index(b)) != 1
                    ]
                else:
                    gap = int(clue.split()[-1])
                    orders = [
                        order for order in orders if abs(order.index(a) - order.index(b)) == gap
                    ]
            self.assertEqual(orders, [tuple(f.expected)], f.id)

    def test_forward_arithmetic(self):
        for f in self.matching("Start with a positive integer"):
            value = int(f.expected)
            for op, arg in re.findall(r"(add|subtract|multiply by) (\d+)", f.task):
                number = int(arg)
                value = {
                    "add": value + number,
                    "subtract": value - number,
                    "multiply by": value * number,
                }[op]
            self.assertEqual(value, int(re.search(r"output is (\d+)", f.task)[1]))

    def test_serials(self):
        for f in self.matching("Read "):
            raw = f.task.split('"')[1]
            data = re.sub(r"\{[^}]+\}", "", raw)
            parity = 1 if "odd positions" in f.task else 0
            kept = "".join(c for i, c in enumerate(data, 1) if i % 2 == parity)
            if "Reverse" in f.task:
                kept = kept[::-1]
            if match := re.search(r"Move the first (\d+)", f.task):
                for _ in range(int(match[1])):
                    kept = kept[1:] + kept[0]
            self.assertEqual(kept, f.expected)

    def test_calendar_tool(self):
        days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
        for f in self.matching("A calendar"):
            day = f.task.split("start at ")[1][:3]
            (_, hour, minute), (_, offset_hours, offset_minutes) = re.findall(
                r"((\d\d):(\d\d))", f.task
            )
            start = datetime(2024, 1, 1 + days.index(day), int(hour), int(minute))
            offset = timedelta(hours=int(offset_hours), minutes=int(offset_minutes))
            end = start - offset if "behind" in f.task else start + offset
            end += timedelta(minutes=sum(map(int, re.findall(r"(\d+) minutes", f.task))))
            self.assertEqual(f.expected, days[end.weekday()] + end.strftime("-%H:%M"))
