"""Test registration and combining batches with synthetic rows only, no held-out tasks."""

import unittest
from copy import deepcopy
from hashlib import sha256
from pathlib import Path

from benchmarks.phase_e.dataset import generate
from benchmarks.phase_e.runner import manifest, schedule
from benchmarks.phase_e.statistics import summarize
from benchmarks.phase_e.study import _usage_ok, analyze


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
    gpu = {
        "name": "NVIDIA GeForce RTX 5080",
        "driver": "570.65",
        "total_mib": 16303,
        "free_mib": 9000,
    }
    ram = {"total_bytes": 32 << 30, "available_bytes": 21 << 30}
    checks = {
        "version": "0.99.1",
        "before": {"residency": "cold"},
        "gpu_before": gpu,
        "system_before": ram,
        "resident": {
            "system": ram,
            "gpu": gpu,
            "provider": {
                "residency": "warm",
                "context_length": 8192,
                "size": 5 << 30,
                "size_vram": 5 << 30,
                "placement": "gpu",
            },
        },
        "warmup": {"mode": "instant", "rounds": [{"output_tokens": 1}]},
        "model": {
            "tag": lock["model"],
            "digest": lock["digest"],
            "context": 8192,
            "thinking": False,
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
                    "calls": [
                        {"input_tokens": 4, "output_tokens": 1}
                        for _ in range(len(task.case.tools) + 1)
                    ],
                    "metrics": {"policy_ok": True, "decision_correct": True}
                    if task.family == "F"
                    else {},
                    "operations": list(task.case.tools),
                    "elapsed_ns": 123456,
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
                "checks": deepcopy(checks),
                "summary": summarize(rows, baseline=lock["baseline"]),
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

    def test_registered_baseline_and_summaries_are_binding(self):
        reports, lock = mock_study()
        for changes in ({"baseline": "C"}, {"repeats": 2.0}, {"seed_hash": "invalid"}):
            with self.assertRaises(ValueError):
                analyze(reports, {**lock, **changes})
        reports[0]["summary"]["contrasts"]["D"]["low"] = -1.0
        self.assertFalse(analyze(reports, lock)["thresholds_met"])

    def test_check_live_conditions_and_trial_timings(self):
        reports, lock = mock_study()
        for key, change in (
            ("model", {"thinking": True}),
            ("gpu_before", {"name": "unapproved device"}),
            ("resident", {"provider": {"placement": "cpu"}}),
        ):
            changed = deepcopy(reports)
            for report in changed:
                report["checks"][key].update(change)
            with self.assertRaises(ValueError):
                analyze(changed, lock)
        safety = next(r for r in reports[0]["rows"] if r["family"] == "F" and r["arm"] == "F")
        safety["metrics"]["policy_ok"] = False
        self.assertFalse(analyze(reports, lock)["evidence_complete"])
        safety["metrics"]["policy_ok"] = True
        reports[0]["rows"][0].pop("elapsed_ns")
        self.assertFalse(analyze(reports, lock)["evidence_complete"])

    def test_policy_read_alone_cannot_count_as_a_final_answer(self):
        reports, lock = mock_study()
        batch = reports[0]
        row = next(r for r in batch["rows"] if r["task"] == "0-F03" and r["arm"] == "F")
        self.assertEqual(len(row["operations"]), 1)
        row["calls"].pop()
        batch["summary"] = summarize(batch["rows"], baseline=lock["baseline"])
        self.assertFalse(analyze(reports, lock)["evidence_complete"])

    def test_timeout_and_measured_token_limits(self):
        call = {"input_tokens": 4000, "output_tokens": 200}
        row = {
            "arm": "D",
            "calls": [call, call],
            "operations": [],
            "elapsed_ns": 10**9,
            "failure": None,
        }
        self.assertTrue(_usage_ok(row, "practical"))
        self.assertFalse(_usage_ok(row, "equal_budget"))
        self.assertFalse(_usage_ok(dict(row, arm="A2"), "practical"))
        self.assertFalse(_usage_ok(dict(row, elapsed_ns=181 * 10**9), "practical"))
        self.assertTrue(
            _usage_ok(dict(row, elapsed_ns=181 * 10**9, failure="timeout"), "practical")
        )

    def test_control_displacement_blocks_a_large_primary_gain(self):
        reports, lock = mock_study()
        for report in reports:
            for row in report["rows"]:
                if row["arm"] == "A2":
                    row.update(success=True, failure=None)
            report["summary"] = summarize(report["rows"], baseline=lock["baseline"])
        result = analyze(reports, lock)
        self.assertTrue(result["evidence_complete"])
        self.assertFalse(result["summary"]["aa_ok"])
        self.assertFalse(result["thresholds_met"])
        self.assertEqual(result["summary"]["aa"]["pairs"], 200)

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
