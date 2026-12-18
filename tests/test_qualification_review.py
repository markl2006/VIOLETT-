"""Exercise the human review boundary without running inference or hardware checks."""

import json
import unittest
from contextlib import redirect_stderr, redirect_stdout
from copy import deepcopy
from dataclasses import asdict
from hashlib import sha256
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory

from benchmarks.qualification_holdout import HELDOUT, THREAD
from benchmarks.qualification_review import DIMENSIONS, blind, main, score
from benchmarks.qualification_tasks import ARMS, TASKS

# From the original seven tasks at 2907233. Old files omit suite and diagnostics.
ORIGINAL = "15834e96b196506950ecd0b36ba8a7787d80a195e983485e58f574f51c1c618d"


def experiment(*, heldout=False, repeats=1):
    report = {
        "complete": True,
        "scope": "injected",
        "arms": list(ARMS),
        "repeats": repeats,
        "prompts_sha256": ORIGINAL,
        "rows": [],
    }
    tasks = HELDOUT if heldout else TASKS
    if heldout:
        report["suite"] = "heldout"
        raw = json.dumps([asdict(t) for t in tasks], sort_keys=True)
        report["prompts_sha256"] = sha256(raw.encode()).hexdigest()
    for arm in ARMS:
        for i in range(1, repeats + 1):
            for task in tasks:
                row = {
                    "arm": arm,
                    "repeat": i,
                    "task": task.name,
                    "status": "succeeded",
                    "before": {"device": "PRIVATE"},
                }
                if task.name in THREAD:
                    row["review_text"] = f"Response {len(report['rows'])}"
                report["rows"].append(row)
    return report


class QualificationReview(unittest.TestCase):
    def test_old_report_cli_exports_separate_key_and_anonymous_sheet(self):
        base = Path(self.enterContext(TemporaryDirectory()))
        source, output = base / "old.json", base / "blind"
        source.write_text(json.dumps(experiment()), encoding="utf-8-sig")
        export = ["export", str(source), str(output)]
        with redirect_stdout(StringIO()) as log:
            main(export)
        self.assertEqual(json.loads(log.getvalue()), {"reviewable": 7, "excluded": 0})
        key, sheet = output / "private-key.json", output / "review.json"
        labels = json.loads(key.read_text(encoding="utf-8"))
        packet = json.loads(sheet.read_text(encoding="utf-8"))
        self.assertEqual({row["id"] for row in packet}, set(labels["mapping"]))
        self.assertNotIn("Response", json.dumps(labels))
        self.assertNotIn("PRIVATE", json.dumps([labels, packet]))
        for row in packet:
            self.assertEqual(set(row), {"id", "turns", "comments", "ratings"})
            self.assertRegex(row["id"], r"^[a-f0-9]{24}$")
            self.assertEqual(row["ratings"], dict.fromkeys(DIMENSIONS))
            self.assertEqual([turn["user"] for turn in row["turns"]], [t.prompt for t in TASKS[:2]])
            for turn in row["turns"]:
                self.assertEqual(set(turn), {"user", "assistant"})
        packet[0]["comments"] = "PRIVATE"
        sheet.write_text(json.dumps(packet), encoding="utf-8-sig")
        with redirect_stdout(StringIO()) as log:
            main(["score", str(key), str(sheet)])
        result = json.loads(log.getvalue())
        self.assertEqual(result["scope"], "injected")
        self.assertEqual(
            result["by_arm"]["full"]["continuity"], {"median": None, "rated": 0, "eligible": 1}
        )
        self.assertNotIn("PRIVATE", log.getvalue())
        self.assertNotIn("Response", log.getvalue())
        for args in (export, ["score", str(key), str(sheet), str(sheet)]):
            with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
                main(args)

    def test_heldout_turns_stay_with_the_same_arm_thread_and_repeat(self):
        report = experiment(heldout=True, repeats=2)
        report["rows"].reverse()
        packet, key = blind(report)
        self.assertEqual(len(packet), 28)
        for row in packet:
            label = key["mapping"][row["id"]]
            expected = [
                r["review_text"]
                for r in reversed(report["rows"])
                if r["arm"] == label["arm"]
                and r["repeat"] == label["repeat"]
                and THREAD.get(r["task"]) == label["thread"]
            ]
            self.assertEqual([turn["assistant"] for turn in row["turns"]], expected)

    def test_failed_or_unusable_turn_excludes_whole_thread_and_counts_it(self):
        for change in (
            {"status": "failed"},
            {"review_text": "  "},
            {"review_text": {"PRIVATE": 1}},
            {},
        ):
            with self.subTest(change=change):
                report = experiment()
                second = report["rows"][1]
                if not change:
                    del second["review_text"]
                second.update(change)
                packet, key = blind(report)
                self.assertEqual(len(packet), 6)
                self.assertEqual(
                    key["excluded"], [{"arm": "bare", "repeat": 1, "thread": "conversation"}]
                )
                outcome = score(key, [packet])
                self.assertEqual(outcome["excluded"], key["excluded"])
                self.assertEqual(outcome["by_arm"]["bare"]["continuity"]["eligible"], 0)

    def test_partial_unknown_and_duplicate_schedules_are_rejected(self):
        report = experiment()
        rows = report["rows"]
        for change in (
            {"complete": False},
            {"prompts_sha256": "wrong"},
            {"scope": "PRIVATE"},
            {"rows": rows[:-1]},
            {"rows": [*rows, rows[0]]},
            {"rows": [{**rows[0], "repeat": True}, *rows[1:]]},
            {"rows": [{**rows[0], "repeat": 1.0}, *rows[1:]]},
        ):
            with self.subTest(change=change.keys()), self.assertRaises(ValueError):
                blind({**report, **change})

    def test_scoring_rejects_missing_duplicate_foreign_and_changed_transcripts(self):
        packet, key = blind(experiment())
        changed = deepcopy(packet)
        changed[0]["turns"][1]["assistant"] = "rewritten"
        for sheet in (
            packet[1:],
            [packet[1], *packet[1:]],
            [{**packet[0], "id": "other"}, *packet[1:]],
            changed,
        ):
            with self.assertRaises(ValueError):
                score(key, [sheet])

    def test_invalid_rating_values_and_dimensions(self):
        packet, key = blind(experiment())
        for value in (False, True, 0, 6, 2.5, "3"):
            packet[0]["ratings"]["continuity"] = value
            with self.subTest(value=value), self.assertRaises(ValueError):
                score(key, [packet])
        packet[0]["ratings"].pop("continuity")
        with self.assertRaises(ValueError):
            score(key, [packet])

    def test_partial_and_complete_reviewers_keep_raw_ratings_and_denominators(self):
        first, key = blind(experiment(repeats=2))
        second = deepcopy(first[::-1])
        for item in first:
            item["ratings"] = dict.fromkeys(DIMENSIONS, key["mapping"][item["id"]]["repeat"])
        for item in second:
            if key["mapping"][item["id"]]["repeat"] == 2:
                item["ratings"]["usefulness"] = 5
        result = score(key, [first, second])
        self.assertEqual(result["reviewers"], 2)
        self.assertEqual(len(result["ratings"]), 28)
        self.assertEqual({r["reviewer"] for r in result["ratings"]}, {1, 2})
        for arm in ARMS:
            metrics = result["by_arm"][arm]
            self.assertEqual(set(metrics), set(DIMENSIONS))
            self.assertEqual(metrics["usefulness"], {"median": 2, "rated": 3, "eligible": 4})
            self.assertEqual(metrics["concision"], {"median": 1.5, "rated": 2, "eligible": 4})
