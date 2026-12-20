"""Test registration and combining batches with synthetic rows only, no held-out tasks."""

import unittest
from hashlib import sha256
from pathlib import Path

from benchmarks.phase_e.dataset import generate
from benchmarks.phase_e.runner import manifest, schedule
from benchmarks.phase_e.study import analyze


def mock_study():
    tasks = generate()
    method = manifest(tasks, "a" * 40, "practical")
    lock = {
        "mode": "practical",
        "revision": "a" * 40,
        "baseline": "D",
        "generator": method["generator"],
        "scorer": method["scorer"],
        "seed_hash": "d" * 64,
        "repeats": 2,
        "batches": 2,
        "digest": "c" * 64,
        "model": "qwen3.5:9b",
    }
    checks = {
        "version": "0.99",
        "gpu_before": {"driver": "fixture"},
        "model": {
            "tag": lock["model"],
            "digest": lock["digest"],
            "context": 8192,
            "quantization": "Q4_K_M",
        },
    }
    reports = []
    for batch in range(2):
        rows = []
        for repeat, task, arm in schedule(tasks, 2):
            success = arm == "F" or task.family == "F"
            rows.append(
                {
                    "task": f"{batch}-{task.id}",
                    "cluster": f"{batch}-{task.cluster}",
                    "family": task.family,
                    "arm": arm,
                    "repeat": repeat,
                    "success": success,
                    "calls": [{"input_tokens": 4, "output_tokens": 1}],
                    "metrics": {},
                    "gpu_pct": 10,
                    "vram_mib": 6000,
                    "failure": None if success else "incorrect_answer",
                }
            )
        reports.append(
            {
                "rows": rows,
                "scope": "live",
                "suite": "assistant_final",
                "platform": "win32",
                "complete": True,
                "checks": checks,
                "seed": 313,
                "repeats": 2,
                "manifest": {
                    **method,
                    "batch": batch,
                    "batches": 2,
                    "stage": "final",
                    "dataset": str(batch) * 64,
                    "split": "heldout",
                    "seed_hash": lock["seed_hash"],
                },
            }
        )
    return reports, lock


class Study(unittest.TestCase):
    def test_registered_comparison_requires_all_batches_and_evidence(self):
        reports, lock = mock_study()
        result = analyze(reports, lock)
        self.assertTrue(result["thresholds_met"])
        self.assertTrue(result["summary"]["locked"])
        self.assertEqual(result["summary"]["contrasts"]["D"]["clusters"], 104)
        self.assertEqual(result["summary"]["baseline"], "D")
        reports[1]["rows"][0]["gpu_pct"] = None
        self.assertFalse(analyze(reports, lock)["thresholds_met"])
        reports[1]["rows"][0]["gpu_pct"] = 10
        reports[0]["rows"][1]["calls"][0]["output_tokens"] = 9999
        self.assertFalse(analyze(reports, lock)["evidence_complete"])

    def test_reject_duplicates_incomplete_mixed_or_missing(self):
        reports, lock = mock_study()
        for group in (reports[:1], reports[::-1], [reports[0], reports[0]]):
            with self.assertRaises(ValueError):
                analyze(group, lock)
        reports[0]["manifest"]["mode"] = "equal_budget"
        with self.assertRaises(ValueError):
            analyze(reports, lock)
        reports[0]["manifest"]["mode"] = "practical"
        reports[1]["rows"].pop()
        with self.assertRaises(ValueError):
            analyze(reports, lock)

    def test_mac_pins_match_pilot_method_and_order(self):
        validator = (
            Path(__file__).resolve().parents[1] / "apps/lab/src-tauri/src/report/research.rs"
        ).read_text(encoding="utf-8")
        tasks = generate()
        method = manifest(tasks, "a" * 40, "practical")
        order = sha256(
            "".join(f"{r}:{t.id}:{a}\n" for r, t, a in schedule(tasks, 2)).encode()
        ).hexdigest()
        for digest in (method["dataset"], method["instructions"], order):
            self.assertIn(digest, validator, "Update the cross-platform schema together")
